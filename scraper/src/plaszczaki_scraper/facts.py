"""Objective listing fact extraction for stored listings.

The scraper extracts neutral, verifiable facts and local price evidence. It does
not assign profile weights, penalties, eligibility or ordering, and it never
persists normalized scoring factors. The web application owns any presentation
or ordering built on top of ``listing.listing_facts``.
"""

from __future__ import annotations

import calendar
import json
import logging
import math
import re
import sqlite3
import time
import unicodedata
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, ClassVar

from plaszczaki_scraper.config import FACTS_RELATIVE_PATH, load_json_config
from plaszczaki_scraper.db import PRICE_MODEL_COLUMNS
from plaszczaki_scraper.geodata import GeoContext, haversine_km
from plaszczaki_scraper.normalize import normalize_text

logger = logging.getLogger(__name__)

FACTS_VERSION = "facts-v1"


# ---------------------------------------------------------------------------
# Input helpers
# ---------------------------------------------------------------------------


def _json(row: sqlite3.Row, column: str) -> Any:
    value = row[column]
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return None
    return value


def _text(row: sqlite3.Row, column: str) -> str:
    value = row[column]
    return str(value or "").strip()


def _number(row: sqlite3.Row, column: str) -> float | None:
    value = row[column]
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except TypeError, ValueError:
        return None
    return result if math.isfinite(result) else None


def _area(row: sqlite3.Row) -> float | None:
    area = _number(row, "area_m2")
    if area is None and _text(row, "property_type") == "plot":
        area = _number(row, "land_area_m2")
    return area if area is not None and area > 0 else None


def _price(row: sqlite3.Row) -> float | None:
    price = _number(row, "price_pln")
    if price is None and _text(row, "offer_type") == "rent":
        price = _number(row, "rent_pln")
    return price if price is not None and price > 0 else None


def _ppm(row: sqlite3.Row) -> float | None:
    value = _number(row, "price_per_m2_pln")
    if value is not None and value > 0:
        return value
    price, area = _price(row), _area(row)
    return price / area if price is not None and area is not None else None


def _sale(row: sqlite3.Row) -> bool:
    return _text(row, "offer_type") in {"sale", "auction"}


def _building_type(row: sqlite3.Row) -> str:
    value = _text(row, "building_type")
    normalized = normalize_text(value)
    aliases = {
        "blok": "block",
        "niski blok": "block",
        "blok mieszkalny": "block",
        "dom wielorodzinny": "apartment_building",
        "apartment building": "apartment_building",
        "inny": "other",
    }
    return aliases.get(normalized, value or normalized)


def _windows(row: sqlite3.Row) -> str:
    raw = _text(row, "windows_type")
    value = normalize_text(raw)
    return {
        "nowe wymienione": "new",
        "czesciowo wymienione": "partially_new",
        "nowe": "new",
    }.get(value, raw or value)


def _description(row: sqlite3.Row) -> str:
    return normalize_text(f"{_text(row, 'title')} {_text(row, 'description')}")


def _matches(text: str, keyword: str | list[str]) -> bool:
    if isinstance(keyword, list):
        return all(part in text for part in keyword)
    return keyword in text


def _has(text: str, keywords: list[Any]) -> bool:
    return any(_matches(text, keyword) for keyword in keywords)


def _city(row: sqlite3.Row) -> str:
    return _text(row, "city") or _text(row, "commune") or ""


def _district(row: sqlite3.Row) -> str:
    return _text(row, "district") or _text(row, "city")


def _extra_features(row: sqlite3.Row) -> dict[str, Any]:
    extra = _json(row, "extra") or {}
    if not isinstance(extra, dict):
        return {}
    features = extra.get("extracted_facts")
    return features if isinstance(features, dict) else {}


# ---------------------------------------------------------------------------
# Baseline and comparable-sales pricing
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Comparable:
    key: str
    lat: float
    lng: float
    area: float
    ppm: float
    building_type: str
    market: str | None = None
    rooms: int | None = None


@dataclass(frozen=True, slots=True)
class RcnComparable:
    key: str
    lat: float
    lng: float
    area: float
    ppm: float
    market: str | None
    rooms: int | None
    document_date: date


@dataclass(frozen=True, slots=True)
class ComparableSummary:
    median: float
    p25: float
    p75: float
    count: int
    radius_km: float
    confidence: str


@dataclass(slots=True)
class PriceBaseline:
    low: float
    median: float
    high: float
    count: int
    level: str


@dataclass(frozen=True, slots=True)
class PriceEvidence:
    listing: ComparableSummary | None
    rcn: ComparableSummary | None
    baseline: PriceBaseline | None
    benchmark: float | None
    benchmark_source: str | None
    discount: float | None
    effective_discount: float | None
    confidence: str | None
    overpriced: bool

    def as_json(self) -> dict[str, Any]:
        return {
            "listing": _summary_json(self.listing),
            "rcn": _summary_json(self.rcn),
            "baseline": (
                {
                    "low": self.baseline.low,
                    "median": self.baseline.median,
                    "high": self.baseline.high,
                    "count": self.baseline.count,
                    "level": self.baseline.level,
                }
                if self.baseline is not None
                else None
            ),
            "benchmark": self.benchmark,
            "benchmarkSource": self.benchmark_source,
            "discount": self.discount,
            "effectiveDiscount": self.effective_discount,
            "confidence": self.confidence,
            "overpriced": self.overpriced,
        }


def _summary_json(summary: ComparableSummary | None) -> dict[str, Any] | None:
    if summary is None:
        return None
    return {
        "median": summary.median,
        "p25": summary.p25,
        "p75": summary.p75,
        "count": summary.count,
        "radiusKm": summary.radius_km,
        "confidence": summary.confidence,
    }


def _quantile(values: list[float], fraction: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def _months_ago(months: int) -> str:
    today = date.today()
    year, month_zero = divmod(today.year * 12 + today.month - 1 - months, 12)
    month = month_zero + 1
    day = min(today.day, calendar.monthrange(year, month)[1])
    return date(year, month, day).isoformat()


def _quantile_entries(
    entries: list[tuple[float, str]], fraction: float, skip_index: int | None = None
) -> float:
    count = len(entries) - (1 if skip_index is not None else 0)
    if count <= 0:
        return 0.0
    position = (count - 1) * fraction
    low = math.floor(position)
    high = math.ceil(position)

    def value_at(index: int) -> float:
        if skip_index is not None and index >= skip_index:
            index += 1
        return entries[index][0]

    if low == high:
        return value_at(low)
    weight = position - low
    return value_at(low) * (1.0 - weight) + value_at(high) * weight


def _weighted_median(candidates: list[tuple[float, float, float]]) -> float | None:
    weighted = sorted(((ppm, weight) for _, ppm, weight in candidates), key=lambda item: item[0])
    total = sum(weight for _, weight in weighted)
    if total <= 0:
        return None
    cumulative = 0.0
    for ppm, weight in weighted:
        cumulative += weight
        if cumulative >= total / 2:
            return ppm
    return weighted[-1][0]


def _remove_price_outliers(
    candidates: list[tuple[float, float, float]],
) -> list[tuple[float, float, float]]:
    if len(candidates) < 8:
        return candidates
    values = [ppm for _, ppm, _ in candidates]
    q1 = _quantile(values, 0.25)
    q3 = _quantile(values, 0.75)
    spread = q3 - q1
    if spread <= 0:
        return candidates
    lower = q1 - spread * 1.5
    upper = q3 + spread * 1.5
    return [candidate for candidate in candidates if lower <= candidate[1] <= upper]


def _market(row: sqlite3.Row) -> str | None:
    value = _text(row, "market")
    return value if value in {"primary", "secondary"} else None


def _rooms(row: sqlite3.Row, column: str = "rooms") -> int | None:
    value = _number(row, column)
    return round(value) if value is not None else None


def _area_ratio(property_type: str, config: dict[str, Any]) -> tuple[float, float]:
    key = "plot_area_ratio" if property_type == "plot" else "area_ratio"
    low, high = config.get(key, [0.7, 1.4])
    return float(low), float(high)


def _confidence(count: int, radius_km: float, minimum_count: int) -> str:
    if count >= 10 and radius_km <= 2.5:
        return "high"
    return "medium" if count >= minimum_count else "low"


class PriceModel:
    """Hierarchical baselines plus matched nearby asks and RCN transactions."""

    COMP_CELL = 0.02  # ~2.2 km; avoids scanning whole city blocks for every offer.
    CONFIDENCE_RANK: ClassVar[dict[str, int]] = {"low": 1, "medium": 2, "high": 3}

    def __init__(self, rows: list[sqlite3.Row]) -> None:
        self.groups: dict[tuple[str, str, str], list[tuple[float, str]]] = defaultdict(list)
        self.comps: dict[str, list[Comparable]] = defaultdict(list)
        self.comp_index: dict[str, dict[tuple[int, int], list[int]]] = defaultdict(
            lambda: defaultdict(list)
        )
        self.rcn_comps: dict[str, list[RcnComparable]] = defaultdict(list)
        self.rcn_index: dict[str, dict[tuple[int, int], list[int]]] = defaultdict(
            lambda: defaultdict(list)
        )
        self._evidence_cache: dict[str, PriceEvidence] = {}
        self._today = date.today()
        seen: set[str] = set()
        for row in rows:
            value = _ppm(row)
            property_type = _text(row, "property_type")
            if (
                not _sale(row)
                or property_type not in {"flat", "house", "plot"}
                or value is None
                or value <= 0
            ):
                continue
            key = row["canonical_key"] or f"{row['source_id']}:{row['external_id']}"
            dedupe_key = f"{property_type}:{key}"
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            city = normalize_text(_city(row))
            district = normalize_text(_text(row, "district"))
            county = normalize_text(_text(row, "county"))
            voivodeship = normalize_text(_text(row, "voivodeship"))
            group_keys = {(property_type, "", "")}
            if voivodeship:
                group_keys.add((property_type, voivodeship, ""))
            if county:
                group_keys.add((property_type, county, ""))
            if city:
                group_keys.add((property_type, city, ""))
                if district and district != city:
                    group_keys.add((property_type, city, district))
            for group in group_keys:
                self.groups[group].append((value, dedupe_key))
            lat, lng, area = _number(row, "lat"), _number(row, "lng"), _area(row)
            if lat is not None and lng is not None and area is not None:
                index = len(self.comps[property_type])
                self.comps[property_type].append(
                    Comparable(
                        key,
                        lat,
                        lng,
                        area,
                        value,
                        _building_type(row),
                        _market(row),
                        _rooms(row),
                    )
                )
                cell = (int(lat // self.COMP_CELL), int(lng // self.COMP_CELL))
                self.comp_index[property_type][cell].append(index)

        self.group_entries = {key: sorted(values) for key, values in self.groups.items()}
        self.group_positions = {
            key: {member: index for index, (_, member) in enumerate(values)}
            for key, values in self.group_entries.items()
        }
        self.quantiles: dict[tuple[str, str, str], tuple[float, float, float, int]] = {}
        for key, values in self.group_entries.items():
            plain = [value for value, _ in values]
            self.quantiles[key] = (
                _quantile(plain, 0.25),
                _quantile(plain, 0.5),
                _quantile(plain, 0.75),
                len(plain),
            )

    def load_rcn(self, rows: Iterable[sqlite3.Row]) -> int:
        loaded = 0
        for row in rows:
            kind = _text(row, "kind")
            lat, lng = _number(row, "lat"), _number(row, "lng")
            area, ppm = _number(row, "area"), _number(row, "ppm")
            try:
                document_date = date.fromisoformat(_text(row, "document_date"))
            except ValueError:
                continue
            if (
                kind not in {"flat", "building", "plot"}
                or lat is None
                or lng is None
                or area is None
                or area <= 0
                or ppm is None
                or ppm <= 0
            ):
                continue
            index = len(self.rcn_comps[kind])
            self.rcn_comps[kind].append(
                RcnComparable(
                    _text(row, "key"),
                    lat,
                    lng,
                    area,
                    ppm,
                    _market(row),
                    _rooms(row),
                    document_date,
                )
            )
            cell = (int(lat // self.COMP_CELL), int(lng // self.COMP_CELL))
            self.rcn_index[kind][cell].append(index)
            loaded += 1
        self._evidence_cache.clear()
        return loaded

    def baseline(self, row: sqlite3.Row) -> PriceBaseline | None:
        property_type = _text(row, "property_type")
        city = normalize_text(_city(row))
        district = normalize_text(_text(row, "district"))
        county = normalize_text(_text(row, "county"))
        voivodeship = normalize_text(_text(row, "voivodeship"))
        source_key = row["canonical_key"] or f"{row['source_id']}:{row['external_id']}"
        member = f"{property_type}:{source_key}"
        candidates: list[tuple[tuple[str, str, str], int, str]] = []
        if city and district and district != city:
            candidates.append(((property_type, city, district), 8, "dzielnica"))
        if city:
            candidates.append(((property_type, city, ""), 15, "miasto"))
        if county:
            candidates.append(((property_type, county, ""), 12, "powiat"))
        if voivodeship:
            candidates.append(((property_type, voivodeship, ""), 25, "województwo"))
        candidates.append(((property_type, "", ""), 20, "kraj"))
        for key, minimum, level in candidates:
            entries = self.group_entries.get(key)
            if entries is None:
                continue
            skip = self.group_positions[key].get(member)
            count = len(entries) - (1 if skip is not None else 0)
            if count < minimum:
                continue
            return PriceBaseline(
                _quantile_entries(entries, 0.25, skip),
                _quantile_entries(entries, 0.5, skip),
                _quantile_entries(entries, 0.75, skip),
                count,
                level,
            )
        return None

    def _listing_candidates(
        self, row: sqlite3.Row, radius_km: float, config: dict[str, Any]
    ) -> list[tuple[float, float, float]]:
        property_type = _text(row, "property_type")
        lat, lng, area = _number(row, "lat"), _number(row, "lng"), _area(row)
        if lat is None or lng is None or area is None:
            return []
        ratio_low, ratio_high = _area_ratio(property_type, config)
        candidates: list[tuple[float, float, float]] = []
        cx, cy = int(lat // self.COMP_CELL), int(lng // self.COMP_CELL)
        cells = self.comp_index[property_type]
        source_key = row["canonical_key"] or f"{row['source_id']}:{row['external_id']}"
        own_type = _building_type(row)
        own_market = _market(row)
        own_rooms = _rooms(row)
        span = max(1, math.ceil(radius_km / (self.COMP_CELL * 111.0)))
        for dx in range(-span, span + 1):
            for dy in range(-span, span + 1):
                for index in cells.get((cx + dx, cy + dy), []):
                    candidate = self.comps[property_type][index]
                    if candidate.key == source_key:
                        continue
                    if own_market is not None and candidate.market != own_market:
                        continue
                    ratio = candidate.area / area
                    if not (ratio_low <= ratio <= ratio_high):
                        continue
                    distance = haversine_km(lat, lng, candidate.lat, candidate.lng)
                    if distance > radius_km:
                        continue
                    similarity = 1.0 - min(0.25, abs(ratio - 1.0) * 0.5)
                    if own_type and candidate.building_type and own_type != candidate.building_type:
                        similarity *= 0.75
                    if property_type == "flat" and own_rooms is not None:
                        if candidate.rooms is None:
                            similarity *= 0.85
                        elif abs(candidate.rooms - own_rooms) > 1:
                            continue
                    weight = (1.0 / (1.0 + distance)) * similarity
                    candidates.append((distance, candidate.ppm, weight))
        return candidates

    def _rcn_candidates(
        self, row: sqlite3.Row, radius_km: float, config: dict[str, Any]
    ) -> list[tuple[float, float, float]]:
        property_type = _text(row, "property_type")
        kind = {"flat": "flat", "house": "building", "plot": "plot"}.get(property_type)
        lat, lng, area = _number(row, "lat"), _number(row, "lng"), _area(row)
        if kind is None or lat is None or lng is None or area is None:
            return []
        ratio_low, ratio_high = _area_ratio(property_type, config)
        candidates: list[tuple[float, float, float]] = []
        cx, cy = int(lat // self.COMP_CELL), int(lng // self.COMP_CELL)
        cells = self.rcn_index[kind]
        own_market = _market(row)
        own_rooms = _rooms(row)
        span = max(1, math.ceil(radius_km / (self.COMP_CELL * 111.0)))
        for dx in range(-span, span + 1):
            for dy in range(-span, span + 1):
                for index in cells.get((cx + dx, cy + dy), []):
                    candidate = self.rcn_comps[kind][index]
                    if own_market is not None and candidate.market != own_market:
                        continue
                    ratio = candidate.area / area
                    if not (ratio_low <= ratio <= ratio_high):
                        continue
                    distance = haversine_km(lat, lng, candidate.lat, candidate.lng)
                    if distance > radius_km:
                        continue
                    similarity = 1.0 - min(0.25, abs(ratio - 1.0) * 0.5)
                    if kind == "flat" and own_rooms is not None:
                        if candidate.rooms is None:
                            similarity *= 0.85
                        elif abs(candidate.rooms - own_rooms) > int(config.get("rooms_delta", 1)):
                            continue
                    age_days = max(0, (self._today - candidate.document_date).days)
                    recency = math.exp(-age_days / 730.0)
                    weight = (1.0 / (1.0 + distance)) * similarity * recency
                    candidates.append((distance, candidate.ppm, weight))
        return candidates

    @staticmethod
    def _summary(
        candidates: list[tuple[float, float, float]],
        *,
        radius_km: float,
        minimum_count: int,
        maximum_count: int,
    ) -> ComparableSummary | None:
        candidates = _remove_price_outliers(candidates)
        if len(candidates) < minimum_count:
            return None
        selected = sorted(candidates, key=lambda item: item[2], reverse=True)[:maximum_count]
        median = _weighted_median(selected)
        if median is None:
            return None
        values = [ppm for _, ppm, _ in selected]
        return ComparableSummary(
            median,
            _quantile(values, 0.25),
            _quantile(values, 0.75),
            len(selected),
            radius_km,
            _confidence(len(selected), radius_km, minimum_count),
        )

    def listing_summary(self, row: sqlite3.Row, config: dict[str, Any]) -> ComparableSummary | None:
        minimum_count = int(config.get("min_count", 5))
        maximum_count = int(config.get("max_count", 30))
        radii = config.get("radii_km", [1.0, float(config.get("radius_km", 2.5)), 5.0])
        for radius in radii:
            summary = self._summary(
                self._listing_candidates(row, float(radius), config),
                radius_km=float(radius),
                minimum_count=minimum_count,
                maximum_count=maximum_count,
            )
            if summary is not None:
                return summary
        return None

    def rcn_summary(self, row: sqlite3.Row, config: dict[str, Any]) -> ComparableSummary | None:
        kind = {"flat": "flat", "house": "building", "plot": "plot"}.get(
            _text(row, "property_type")
        )
        if kind is None:
            return None
        minimum_count = int(config.get("min_count", 5))
        maximum_count = int(config.get("max_count", 30))
        radii = config.get("radii_km", {}).get(kind, [1.0, 2.5, 5.0])
        for radius in radii:
            summary = self._summary(
                self._rcn_candidates(row, float(radius), config),
                radius_km=float(radius),
                minimum_count=minimum_count,
                maximum_count=maximum_count,
            )
            if summary is not None:
                return summary
        return None

    def comparable(self, row: sqlite3.Row, config: dict[str, Any]) -> tuple[float | None, int]:
        candidates = self._listing_candidates(row, float(config.get("radius_km", 2.5)), config)
        minimum_count = int(config.get("min_count", 5))
        if len(candidates) < minimum_count:
            return None, len(candidates)
        selected = sorted(candidates, key=lambda item: item[2], reverse=True)[
            : int(config.get("max_count", 30))
        ]
        return _weighted_median(selected), len(selected)

    def evidence(
        self,
        row: sqlite3.Row,
        comps_config: dict[str, Any],
        rcn_config: dict[str, Any],
        value_config: dict[str, Any],
    ) -> PriceEvidence:
        source_key = row["canonical_key"] or f"{row['source_id']}:{row['external_id']}"
        cache_key = f"{_text(row, 'property_type')}:{source_key}"
        cached = self._evidence_cache.get(cache_key)
        if cached is not None:
            return cached
        listing = self.listing_summary(row, comps_config)
        rcn = self.rcn_summary(row, rcn_config)
        baseline = self.baseline(row)
        value = _ppm(row)
        listing_discount = (
            (listing.median - value) / listing.median
            if listing is not None and value is not None
            else None
        )
        rcn_discount = (
            (rcn.median - value) / rcn.median if rcn is not None and value is not None else None
        )
        discounts = [item for item in (listing_discount, rcn_discount) if item is not None]
        effective_discount = min(discounts) if discounts else None
        if rcn is not None:
            benchmark, source = rcn.median, "rcn"
        elif listing is not None:
            benchmark, source = listing.median, "listings"
        elif baseline is not None:
            benchmark, source = baseline.median, "baseline"
        else:
            benchmark, source = None, None
        discount = (
            (benchmark - value) / benchmark if benchmark is not None and value is not None else None
        )
        confidences = [item.confidence for item in (rcn, listing) if item is not None]
        confidence = (
            min(confidences, key=lambda item: self.CONFIDENCE_RANK[item])
            if len(confidences) == 2
            else max(confidences, key=lambda item: self.CONFIDENCE_RANK[item])
            if confidences
            else None
        )
        overpriced = effective_discount is not None and effective_discount < -float(
            value_config["overpriced_threshold"]
        )
        evidence = PriceEvidence(
            listing,
            rcn,
            baseline,
            benchmark,
            source,
            discount,
            effective_discount,
            confidence,
            overpriced,
        )
        self._evidence_cache[cache_key] = evidence
        return evidence


# ---------------------------------------------------------------------------
# Geo facts
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class GeoFacts:
    rail_station_km: float | None = None
    rail_station_name: str | None = None
    tram_stop_km: float | None = None
    tram_stop_name: str | None = None
    forest_km: float | None = None
    lake_km: float | None = None
    river_km: float | None = None
    mountain: str | None = None
    tourist: bool | None = None


def _geo_facts(row: sqlite3.Row, config: dict[str, Any], geo: GeoContext) -> GeoFacts:
    result = GeoFacts()
    property_type = _text(row, "property_type")
    if property_type not in {"flat", "house", "plot"}:
        return result
    lat, lng = _number(row, "lat"), _number(row, "lng")
    if lat is None or lng is None:
        return result

    rail_radius = float(config["rail"]["distance_zero_km"])
    rail_station = geo.nearest_station(lat, lng, radius_km=rail_radius)
    nearest_rail_distance = rail_station[1] if rail_station is not None else None
    if rail_station is not None:
        result.rail_station_km = round(rail_station[1], 2)
        result.rail_station_name = rail_station[0].get("name")
    rail_poi = geo.nearest_poi(lat, lng, rail_radius, categories=("rail_station",))
    if rail_poi is not None and (
        nearest_rail_distance is None or rail_poi[1] < nearest_rail_distance
    ):
        result.rail_station_km = round(rail_poi[1], 2)
        result.rail_station_name = rail_poi[0].get("name")

    tram_radius = float(config["tram"]["distance_zero_km"])
    tram_stop = geo.nearest_poi(lat, lng, tram_radius, categories=("tram_stop",))
    if tram_stop is not None:
        result.tram_stop_km = round(tram_stop[1], 2)
        result.tram_stop_name = tram_stop[0].get("name")

    if property_type in {"house", "plot"}:
        nature = config["nature"]
        for kind in ("forest", "lake", "river"):
            settings = nature[kind]
            distance = geo.nature_distance_km(
                lat, lng, kind, radius_km=float(settings["zero_m"]) / 1000
            )
            setattr(result, f"{kind}_km", round(distance, 2) if distance is not None else None)

        for region in config["mountain_regions"]:
            min_lng, min_lat, max_lng, max_lat = region["bbox"]
            if min_lng <= lng <= max_lng and min_lat <= lat <= max_lat:
                result.mountain = region["name"]
                break
        location = normalize_text(f"{_city(row)} {_district(row)} {_text(row, 'commune')}")
        result.tourist = (
            any(normalize_text(city) in location for city in config["tourist_cities"])
            if location
            else None
        )
    return result


# ---------------------------------------------------------------------------
# Text and structured facts
# ---------------------------------------------------------------------------


_STRONG_LARGE_WINDOW_PATTERNS = (
    re.compile(r"\bbardzo du(?:ze|zych) ok(?:na|ien)\b"),
    re.compile(r"\bokna od podlogi\b"),
    re.compile(r"\bportfenetr\w*"),
    re.compile(r"\bpanoramiczn\w* okna\b"),
    re.compile(r"\bwysok\w* okna\b"),
)
_PLAIN_LARGE_WINDOW_PATTERN = re.compile(r"\bdu(?:ze|zych) ok(?:na|ien)\b")
_ORDINARY_WINDOW_PATTERNS = (
    re.compile(r"\b(?:standardowe|zwykle|male|niewielkie|waskie) okna\b"),
    re.compile(r"\bokna (?:standardowe|zwykle|male|niewielkie|waskie)\b"),
    re.compile(r"\bnie duze okna\b"),
)


def _large_windows(text: str) -> bool | None:
    if any(pattern.search(text) for pattern in _STRONG_LARGE_WINDOW_PATTERNS):
        return True
    if _PLAIN_LARGE_WINDOW_PATTERN.search(text):
        return True
    if any(pattern.search(text) for pattern in _ORDINARY_WINDOW_PATTERNS):
        return False
    return None


_POLISH_FOLD = str.maketrans(
    {
        "ą": "a",
        "ć": "c",
        "ę": "e",
        "ł": "l",
        "ń": "n",
        "ó": "o",
        "ś": "s",
        "ź": "z",
        "ż": "z",
    }
)
_DIMENSION = r"(\d{1,2}(?:[.,]\d+)?)"
_CEILING_PATTERNS = (
    re.compile(
        rf"\bwysokosc\s+sufit(?:ow|y)?\s*(?:wynosi|to|sa)?\s*\(?\s*{_DIMENSION}\s*(m|cm)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bsufity\s+o\s+wysokosci\s*\(?\s*{_DIMENSION}\s*(m|cm)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\bwysokie\s+sufity\s*(?:o\s+wysokosci\s*)?\(?\s*{_DIMENSION}\s*(m|cm)?\)?",
        re.IGNORECASE,
    ),
)


def _fold_dimensions(value: str) -> str:
    translated = value.translate(_POLISH_FOLD)
    decomposed = unicodedata.normalize("NFKD", translated)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _parse_ceiling_height(title: str | None, description: str | None) -> float | None:
    text = _fold_dimensions(f"{title or ''} {description or ''}")
    for pattern in _CEILING_PATTERNS:
        match = pattern.search(text)
        if match is None:
            continue
        value = float(match.group(1).replace(",", "."))
        if match.group(2) == "cm":
            value /= 100
        if 2.0 <= value <= 6.0:
            return round(value, 2)
    return None


def _ceiling_height(row: sqlite3.Row) -> float | None:
    height = _number(row, "ceiling_height_m")
    if height is not None and height > 0:
        return round(height, 2)
    return _parse_ceiling_height(_text(row, "title"), _text(row, "description"))


def _fact_flag(features: dict[str, Any], key: str, text_match: bool) -> bool | None:
    if text_match or features.get(key) is True:
        return True
    if features.get(key) is False:
        return False
    return None


def _new_windows_fact(
    row: sqlite3.Row, text: str, features: dict[str, Any], config: dict[str, Any]
) -> bool | None:
    windows = _windows(row)
    if windows in {"new", "partially_new"}:
        return True
    if _has(text, config["keywords"]["new_windows"]) or features.get("new_windows") is True:
        return True
    if features.get("new_windows") is False:
        return False
    if windows:
        return False
    return None


def _building_plot_fact(row: sqlite3.Row, text: str, config: dict[str, Any]) -> bool | None:
    if _text(row, "property_type") != "plot":
        return None
    features = _extra_features(row)
    confirmed = (
        _has(text, config["keywords"]["plot_building"]) or features.get("building_plot") is True
    )
    if confirmed:
        return True
    if _has(text, config["keywords"]["plot_negative"]) or features.get("building_plot") is False:
        return False
    return None


def _utilities_fact(text: str) -> bool:
    return bool(re.search(r"\b(?:media|prad|woda|wodociag|gaz)\b", text))


def _mountains_fact(row: sqlite3.Row, text: str, geo_facts: GeoFacts, config: dict[str, Any]):
    if _text(row, "property_type") not in {"house", "plot"}:
        return None
    if geo_facts.mountain or _has(text, config["keywords"]["nature_mountains"]):
        return True
    has_coordinates = _number(row, "lat") is not None and _number(row, "lng") is not None
    return False if has_coordinates else None


def _facts_payload(
    *,
    geo: GeoFacts | None,
    metrics: dict[str, Any],
    features: dict[str, Any],
    evidence: PriceEvidence | None,
) -> dict[str, Any]:
    geo_payload = {
        "rail_station": None,
        "rail_station_name": None,
        "tram_stop": None,
        "tram_stop_name": None,
        "lake": None,
        "river": None,
        "forest": None,
    }
    if geo is not None:
        geo_payload = {
            "rail_station": geo.rail_station_km,
            "rail_station_name": geo.rail_station_name,
            "tram_stop": geo.tram_stop_km,
            "tram_stop_name": geo.tram_stop_name,
            "lake": geo.lake_km,
            "river": geo.river_km,
            "forest": geo.forest_km,
        }
    return {
        "version": FACTS_VERSION,
        "geo": geo_payload,
        "metrics": metrics,
        "features": features,
        "priceEvidence": evidence.as_json() if evidence is not None else None,
    }


# ---------------------------------------------------------------------------
# Public extraction API
# ---------------------------------------------------------------------------


def load_facts_config(root: Path | None = None) -> dict[str, Any]:
    return load_json_config(FACTS_RELATIVE_PATH, root=root)


def extract_facts_row(
    row: sqlite3.Row,
    config: dict[str, Any],
    geo: GeoContext,
    prices: PriceModel,
) -> dict[str, Any]:
    """Extract one versioned objective-facts payload."""
    text = _description(row)
    property_type = _text(row, "property_type")
    metrics = {
        "ceiling_height_m": _ceiling_height(row),
        "large_windows": _large_windows(text),
    }
    empty_features = {
        "insulation": None,
        "new_windows": None,
        "charm": None,
        "building_plot": None,
        "utilities": None,
        "mountains": None,
        "tourist_area": None,
    }
    if property_type not in {"flat", "house", "plot"}:
        return _facts_payload(
            geo=None,
            metrics=metrics,
            features=empty_features,
            evidence=None,
        )

    features_source = _extra_features(row)
    keywords = config["keywords"]
    geo_facts = _geo_facts(row, config, geo)
    features = {
        "insulation": _fact_flag(features_source, "insulation", _has(text, keywords["insulation"])),
        "new_windows": _new_windows_fact(row, text, features_source, config),
        "charm": _fact_flag(features_source, "charm", _has(text, keywords["charm"])),
        "building_plot": _building_plot_fact(row, text, config),
        "utilities": _utilities_fact(text) if property_type == "plot" else None,
        "mountains": _mountains_fact(row, text, geo_facts, config),
        "tourist_area": (geo_facts.tourist if property_type in {"house", "plot"} else None),
    }
    evidence = (
        prices.evidence(row, config["comps"], config["rcn"], config["value"])
        if _sale(row)
        else None
    )
    return _facts_payload(
        geo=geo_facts,
        metrics=metrics,
        features=features,
        evidence=evidence,
    )


def extract_facts_database(
    db: Any,
    *,
    source_id: str | None = None,
    pending_only: bool = True,
    limit: int | None = None,
    dry_run: bool = False,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract objective facts for stored listings and persist the fact columns."""
    config = config or load_facts_config()
    rows = list(
        db.iter_fact_rows(
            source_id=source_id,
            limit=limit,
            pending_only=pending_only,
            facts_version=FACTS_VERSION,
        )
    )
    empty_report = {
        "version": FACTS_VERSION,
        "processed": 0,
        "updated": 0,
        "dry_run": dry_run,
        "priceEvidence": {"listing": 0, "rcn": 0, "both": 0, "overpriced": 0},
    }
    if not rows:
        return empty_report

    geo = GeoContext.load()
    price_rows = list(db.iter_fact_rows(columns=PRICE_MODEL_COLUMNS))
    prices = PriceModel(price_rows)
    regions = {_text(row, "voivodeship") for row in price_rows} - {""}
    object_kinds = {
        {"flat": "flat", "house": "building", "plot": "plot"}[kind]
        for row in price_rows
        if (kind := _text(row, "property_type")) in {"flat", "house", "plot"}
    }
    prices.load_rcn(
        db.iter_rcn_fact_rows(
            document_date_cutoff=_months_ago(int(config["rcn"]["months"])),
            regions=regions or None,
            object_kinds=object_kinds or None,
        )
    )
    updates: list[tuple[str, str, int, int]] = []
    evidence_counts: dict[str, int] = defaultdict(int)
    updated = 0
    now = int(time.time() * 1000)
    for index, row in enumerate(rows, start=1):
        payload = extract_facts_row(row, config, geo, prices)
        evidence = payload["priceEvidence"] or {}
        if evidence.get("listing") is not None:
            evidence_counts["listing"] += 1
        if evidence.get("rcn") is not None:
            evidence_counts["rcn"] += 1
        if evidence.get("listing") is not None and evidence.get("rcn") is not None:
            evidence_counts["both"] += 1
        if evidence.get("overpriced"):
            evidence_counts["overpriced"] += 1
        updates.append(
            (
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                FACTS_VERSION,
                now,
                int(row["id"]),
            )
        )
        if len(updates) >= 5000:
            if not dry_run:
                updated += db.update_facts(updates)
            updates.clear()
        if index % 5000 == 0:
            logger.info("extracted facts for %s/%s listings", index, len(rows))
    if updates and not dry_run:
        updated += db.update_facts(updates)
    return {
        "version": FACTS_VERSION,
        "processed": len(rows),
        "updated": updated,
        "dry_run": dry_run,
        "priceEvidence": {
            key: evidence_counts[key] for key in ("listing", "rcn", "both", "overpriced")
        },
    }
