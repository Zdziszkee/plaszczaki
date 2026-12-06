"""LuxuryEstate.pl / luxuryestate.com Poland listing pages.

The page is server-rendered but keeps the cards in a ``tracking-hydration``
JSON block; each property already carries its coordinates, price and area, so
only the detail page is hydrated for the description.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import replace
from typing import Any

from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.adapters.common import (
    detail_facts,
    find_city,
    json_ld_nodes,
    property_type_from_text,
    safe_float,
    text,
    tree,
)
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing, OfferType, PropertyType
from plaszczaki_scraper.normalize import parse_area, parse_price, parse_rooms

_TYPE_MAP: tuple[tuple[str, PropertyType], ...] = (
    ("apartment", "flat"),
    ("penthouse", "flat"),
    ("loft", "flat"),
    ("mansion", "house"),
    ("villa", "house"),
    ("house", "house"),
    ("townhouse", "house"),
    ("farm", "house"),
    ("land", "plot"),
    ("plot", "plot"),
    ("office", "commercial"),
    ("commercial", "commercial"),
    ("building", "commercial"),
)


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


_REGION_MAP = {
    "lesser poland voivodeship": "malopolskie",
    "silesian voivodeship": "slaskie",
    "masovian voivodeship": "mazowieckie",
    "pomeranian voivodeship": "pomorskie",
    "greater poland voivodeship": "wielkopolskie",
    "lower silesian voivodeship": "dolnoslaskie",
}


class LuxuryEstateAdapter(HtmlSourceAdapter):
    id = "luxuryestate"
    site_root = "https://www.luxuryestate.com"
    specs = (QuerySpec("poland", "/pl/poland", "sale", "other"),)
    detail_pattern = re.compile(r"^/pl/p\d+")
    pagination_style = "query"
    pagination_param = "page"
    page_pattern = re.compile(r"[?&]page=(\d+)")
    content_selectors = (
        "//*[contains(@class,'description')]",
        "//main",
    )
    hydrate_details = True

    def newest(self, query: Query) -> Query:
        """The search page's newest-first sort (``?sort=creation-time-desc``).

        The hydration payload exposes the same enum (``relevance`` by default,
        ``creation-time-desc`` for publication date descending); the page keeps
        the parameter when ``?page=N`` is appended.
        """
        return query.with_param("sort", "creation-time-desc")

    def parse_search(self, html: str, query: Query) -> SearchPage:
        document = tree(html)
        properties = self._properties(document)
        items = [self._listing(item, query) for item in properties]
        items = [item for item in items if item is not None]
        total_pages = self._total_pages(document, len(items), query.page)
        return SearchPage(
            items=items,
            current_page=query.page,
            total_pages=total_pages,
            total_items=None,
        )

    def _properties(self, document: Any) -> list[dict[str, Any]]:
        for script in document.xpath("//script[@type='application/json']"):
            if script.get("id") not in {"tracking-hydration", "properties-hydration"}:
                continue
            raw = script.text or ""
            if not raw.strip():
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, list):
                return [item for item in payload if isinstance(item, dict)]
            if isinstance(payload, dict):
                for key in ("propertiesList", "properties"):
                    value = payload.get(key)
                    if isinstance(value, list):
                        return [item for item in value if isinstance(item, dict)]
        return []

    def _total_pages(self, document: Any, page_size: int, current: int) -> int:
        total_items = None
        for node in json_ld_nodes(document):
            if node.get("@type") == "ItemList" and isinstance(node.get("numberOfItems"), int):
                total_items = node["numberOfItems"]
                break
        if total_items and page_size:
            return min(max(math.ceil(total_items / page_size), current), 200)
        return current

    def _listing(self, data: dict[str, Any], query: Query) -> Listing | None:
        url = text(data.get("url"))
        if not url:
            return None
        title = text(data.get("title")) or url
        geo_info = _as_dict(data.get("geoInfo"))
        plot = _as_dict(data.get("plotData"))
        area = _as_dict(data.get("area"))
        price = _as_dict(data.get("price"))
        transaction = text(data.get("transaction")) or "sale"
        offer_type: OfferType = "rent" if transaction in {"rent", "rental"} else "sale"
        kind = self._property_type(text(data.get("type")), text(data.get("label")))
        city = text(geo_info.get("city")) or find_city(f"{title} {url}", self.regions)
        region = text(geo_info.get("region"))
        voivodeship = _REGION_MAP.get((region or "").lower())
        if voivodeship is None:
            from plaszczaki_scraper.adapters.common import find_voivodeship

            voivodeship = find_voivodeship(f"{title} {region or ''}", self.regions)
        area_m2 = None
        land_area_m2 = None
        internal = _as_dict(area.get("internal"))
        external = _as_dict(area.get("external"))
        area_m2 = parse_area(internal.get("amount"))
        land_area_m2 = parse_area(external.get("amount"))
        if kind == "plot" and land_area_m2 is None:
            land_area_m2 = area_m2
            area_m2 = None
        price_value = price.get("raw") if price.get("raw") is not None else price.get("amount")
        lat = safe_float(plot.get("latitude"))
        lng = safe_float(plot.get("longitude"))
        if (
            lat is not None
            and lng is not None
            and not (49.0 <= lat <= 55.0 and 14.0 <= lng <= 24.5)
        ):
            lat = lng = None
        external_id = self.external_id(url) or text(data.get("id"))
        return Listing(
            source_id=self.source_id,
            external_id=external_id or url,
            url=url if url.startswith("http") else self.site_root + url,
            title=title,
            offer_type=offer_type,
            property_type=kind,
            market="unknown",
            price_kind="asking" if price_value is not None else "call",
            price_unit="monthly" if offer_type == "rent" else "total",
            price_pln=parse_price(price_value),
            area_m2=area_m2,
            land_area_m2=land_area_m2,
            rooms=parse_rooms(data.get("rooms")),
            voivodeship=voivodeship,
            city=city,
            address_text=city,
            lat=lat,
            lng=lng,
            geo_source="source" if lat is not None and lng is not None else None,
            description=text(data.get("description")),
            extra={"luxuryestate": {"type": text(data.get("type")), "region": region}},
        )

    @staticmethod
    def _property_type(type_label: str | None, fallback_text: str | None) -> PropertyType:
        normalized = f"{type_label or ''} {fallback_text or ''}".lower()
        for marker, kind in _TYPE_MAP:
            if marker in normalized:
                return kind
        return property_type_from_text(fallback_text or "", "other")

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        document = tree(html)
        facts = detail_facts(
            document,
            base_url=summary.url,
            regions=self.regions,
            content_selectors=self.content_selectors,
        )
        return replace(
            summary,
            description=facts.description or summary.description,
            city=facts.city or summary.city,
            street=facts.street or summary.street,
            address_text=facts.address_text or summary.address_text,
            price_pln=facts.price_pln or summary.price_pln,
            area_m2=facts.area_m2 or summary.area_m2,
            rooms=facts.rooms or summary.rooms,
            lat=facts.lat if facts.lat is not None else summary.lat,
            lng=facts.lng if facts.lng is not None else summary.lng,
            images=facts.images or summary.images,
        )
