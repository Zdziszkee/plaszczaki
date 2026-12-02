"""Plan ogólny gminy (POG) zones from the public Rejestr Urbanistyczny WFS.

The RU WFS ``app-pog`` publishes the adopted general plan's planning zones and
the areas that matter for development decisions (OUZ). One bbox query returns
the zones covering a plot, with their symbols and planning parameters, which is
faster and more precise than downloading the 5 MB GML per gmina.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import httpx
from lxml import etree  # ty: ignore[missing-module-member]

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.parcels.uldk import point_to_2180

logger = logging.getLogger(__name__)

RU_POG_WFS_URL = "https://rejestr-urbanistyczny.gov.pl/uslugi-sieciowe/app-pog/wfs"
DEFAULT_TIMEOUT = 30.0
DEFAULT_RADIUS_M = 80.0

_ZONE_TYPE = "app-pog:StrefaPlanistyczna"
_OUZ_TYPE = "app-pog:ObszarUzupelnieniaZabudowy"

_PARAM_FIELDS = {
    "maksUdzialPowierzchniZabudowy": "maxCoveragePct",
    "maksNadziemnaIntensywnoscZabudowy": "maxIntensity",
    "maksWysokoscZabudowy": "maxHeightM",
    "minUdzialPowierzchniBiologicznieCzynnej": "minBioPct",
}


@dataclass(frozen=True, slots=True)
class PogZone:
    symbol: str
    oznaczenie: str
    params: dict[str, float | None]
    containing: bool
    geometry: tuple[tuple[float, float], ...] = ()


@dataclass(slots=True)
class PogObservation:
    zones: tuple[PogZone, ...] = ()
    ouz: bool = False
    status: str | None = None
    valid_from: str | None = None
    version: str | None = None

    @property
    def dominant(self) -> PogZone | None:
        containing = [zone for zone in self.zones if zone.containing]
        if containing:
            return containing[0]
        return self.zones[0] if len(self.zones) == 1 else None

    def as_details(self) -> dict[str, Any]:
        return {
            "zones": [
                {
                    "symbol": zone.symbol,
                    "oznaczenie": zone.oznaczenie,
                    "containing": zone.containing,
                    **zone.params,
                }
                for zone in self.zones
            ],
            "ouz": self.ouz,
            "status": self.status,
            "version": self.version,
            "validFrom": self.valid_from,
        }


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _float(value: str | None) -> float | None:
    text = (value or "").strip().replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _polygons(
    feature: etree._Element,
) -> list[tuple[tuple[tuple[float, float], ...], list[tuple[tuple[float, float], ...]]]]:
    """Return (exterior, interiors) pairs for every ``gml:Polygon``."""
    polygons: list[tuple[tuple[tuple[float, float], ...], list[tuple[tuple[float, float], ...]]]]
    polygons = []
    for node in feature.iter():
        if not isinstance(node.tag, str) or _local(node.tag) != "Polygon":
            continue
        exterior: tuple[tuple[float, float], ...] = ()
        interiors: list[tuple[tuple[float, float], ...]] = []
        for part in node:
            if not isinstance(part.tag, str):
                continue
            name = _local(part.tag)
            if name not in {"exterior", "interior"}:
                continue
            ring = next(
                (
                    child
                    for child in part.iter()
                    if isinstance(child.tag, str) and _local(child.tag) == "posList"
                ),
                None,
            )
            if ring is None:
                continue
            values = [float(value) for value in (ring.text or "").split()]
            points = tuple(
                (values[index], values[index + 1]) for index in range(0, len(values) - 1, 2)
            )
            if len(points) < 3:
                continue
            if name == "exterior":
                exterior = points
            else:
                interiors.append(points)
        if exterior:
            polygons.append((exterior, interiors))
    return polygons


def _inside_polygons(
    polygons: list[tuple[tuple[tuple[float, float], ...], list[tuple[tuple[float, float], ...]]]],
    x: float,
    y: float,
) -> bool:
    for exterior, interiors in polygons:
        if _contains(exterior, x, y) and not any(_contains(hole, x, y) for hole in interiors):
            return True
    return False


def _contains(ring: tuple[tuple[float, float], ...], x: float, y: float) -> bool:
    """Even-odd containment; ring points are (northing, easting)."""
    inside = False
    for index in range(len(ring)):
        x1, y1 = ring[index - 1]
        x2, y2 = ring[index]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _status_title(element: etree._Element) -> str | None:
    for child in element:
        if isinstance(child.tag, str) and _local(child.tag) == "status":
            title = child.get("{http://www.w3.org/1999/xlink}title")
            if title:
                return title.strip()
    return None


def _bbox(lat: float, lng: float, radius_m: float) -> str:
    x, y = point_to_2180(lat, lng)
    return f"{x - radius_m:.2f},{y - radius_m:.2f},{x + radius_m:.2f},{y + radius_m:.2f},EPSG:2180"


def _query(
    client: httpx.Client,
    *,
    type_name: str,
    bbox: str,
    timeout: float,
    count: int = 50,
) -> list[etree._Element]:
    response = client.get(
        RU_POG_WFS_URL,
        params={
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": type_name,
            "BBOX": bbox,
            "COUNT": str(count),
        },
        headers={"User-Agent": user_agent()},
        timeout=timeout,
    )
    response.raise_for_status()
    root = etree.fromstring(response.content)
    if _local(root.tag) == "ExceptionReport" or any(
        isinstance(node.tag, str) and _local(node.tag) == "ExceptionReport" for node in root.iter()
    ):
        raise RuntimeError(f"RU WFS exception: {response.text[:200]}")
    features: list[etree._Element] = []
    for member in root.iter():
        if not isinstance(member.tag, str) or _local(member.tag) != "member":
            continue
        feature = next((child for child in member if isinstance(child.tag, str)), None)
        if feature is not None:
            features.append(feature)
    return features


def parse_zones(
    features: list[etree._Element],
    *,
    lat: float,
    lng: float,
) -> tuple[PogZone, ...]:
    x, y = point_to_2180(lat, lng)
    # Geometry is EPSG:2180 in authority order (northing, easting).
    px, py = y, x
    zones: list[PogZone] = []
    for feature in features:
        fields: dict[str, str] = {}
        for child in feature:
            if not isinstance(child.tag, str):
                continue
            name = _local(child.tag)
            text = (child.text or "").strip()
            if text and name not in {"posList"}:
                fields[name] = text
        polygons = _polygons(feature)
        symbol = fields.get("symbol") or ""
        oznaczenie = fields.get("oznaczenie") or symbol
        if not symbol and not oznaczenie:
            continue
        params = {key: _float(fields.get(name)) for name, key in _PARAM_FIELDS.items()}
        containing = _inside_polygons(polygons, px, py)
        zones.append(
            PogZone(
                symbol=symbol,
                oznaczenie=oznaczenie,
                params=params,
                containing=containing,
                geometry=polygons[0][0] if polygons else (),
            )
        )
    return tuple(zones)


def parse_ouz(features: list[etree._Element], *, lat: float, lng: float) -> bool:
    x, y = point_to_2180(lat, lng)
    px, py = y, x
    return any(_inside_polygons(_polygons(feature), px, py) for feature in features)


def resolve_pog(
    client: httpx.Client,
    *,
    lat: float,
    lng: float,
    timeout: float = DEFAULT_TIMEOUT,
    radius_m: float = DEFAULT_RADIUS_M,
) -> PogObservation:
    """Return the POG zones and the OUZ flag for one point."""
    bbox = _bbox(lat, lng, radius_m)
    features = _query(client, type_name=_ZONE_TYPE, bbox=bbox, timeout=timeout)
    zones = parse_zones(features, lat=lat, lng=lng)
    ouz = False
    if zones:
        ouz_features = _query(client, type_name=_OUZ_TYPE, bbox=bbox, timeout=timeout, count=10)
        ouz = parse_ouz(ouz_features, lat=lat, lng=lng)
    # Metadata belongs to the plan that actually covers the point; member
    # order is not guaranteed.
    x, y = point_to_2180(lat, lng)
    containing = next(
        (feature for feature in features if _inside_polygons(_polygons(feature), y, x)),
        None,
    )
    first = containing if containing is not None else (features[0] if features else None)
    status = _status_title(first) if first is not None else None
    valid_from = None
    version = None
    if first is not None:
        for child in first:
            if not isinstance(child.tag, str):
                continue
            name = _local(child.tag)
            text = (child.text or "").strip()
            if name == "obowiazujeOd" and text:
                valid_from = text[:10]
            elif name == "poczatekWersjiObiektu" and text:
                version = text
    return PogObservation(
        zones=zones,
        ouz=ouz,
        status=status,
        valid_from=valid_from,
        version=version,
    )
