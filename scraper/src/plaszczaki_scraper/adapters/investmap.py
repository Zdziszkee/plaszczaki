"""Investmap.pl adapter (new-home investment catalogue).

The catalogue pages are server-rendered Next.js documents.  Every card in the
investment list carries the city, the price/area/room ranges and a
``/mapa.html#lat,lng`` link with the exact coordinates.  The streamed payload
repeats the list, so only the last ``<ol>`` is authoritative (on page 2 the
first copy still shows page 1).  Detail pages expose the street address, the
district, the parameter tables, the participants and the description.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from urllib.parse import urljoin

from lxml import html as lxml_html

from plaszczaki_scraper.adapters.base import BaseAdapter, ParseError, Query, SearchPage
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.normalize import (
    parse_area,
    parse_price,
    parse_rooms,
    safe_int,
    strip_html,
)

BASE_URL = "https://investmap.pl"

REGION_SLUGS: dict[str, str] = {
    "malopolskie": "malopolskie",
    "slaskie": "slaskie",
}

_PAGE_SIZE = 30
_INVESTMENT_ID_RE = re.compile(r",(\d+)\.html(?:$|[?#])")
_TOTAL_RE = re.compile(r"Znaleziono inwestycji:\s*(\d+)")
_OFFERS_RE = re.compile(r"Pokaż\s*(\d+)\s*ogłosze")


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    return " ".join(value.replace("\u00a0", " ").split()) or None


def _range(value: str | None) -> tuple[float | None, float | None]:
    """Split ``"28.5-60.34"`` or ``"10 987-15 098"`` into its bounds."""
    if not value:
        return None, None
    numbers = re.findall(r"\d[\d\s\u00a0]*(?:[.,]\d+)?", value)
    parsed: list[float] = []
    for number in numbers:
        compact = number.replace(" ", "").replace("\u00a0", "").replace(",", ".")
        try:
            parsed.append(float(compact))
        except ValueError:
            continue
    if not parsed:
        return None, None
    return min(parsed), max(parsed)


class InvestmapAdapter(BaseAdapter):
    """Parse investmap.pl new-home investment listings."""

    id = "investmap"

    def queries(self, regions: Sequence[str]) -> list[Query]:
        queries: list[Query] = []
        for region in regions:
            slug = REGION_SLUGS.get(region)
            if slug is None:
                continue
            queries.append(
                Query(
                    key=f"{region}:rynek-pierwotny",
                    url=f"{BASE_URL}/rynek-pierwotny/mieszkania/{slug}",
                    region=region,
                    offer_type="sale",
                    property_type="flat",
                ),
            )
        return queries

    def with_page(self, query: Query, page: int) -> Query:
        if page <= 1:
            return replace(query, url=query.url, page=1)
        return replace(query, url=f"{query.url}?strona={page}", page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        tree = lxml_html.fromstring(html)
        lists = tree.xpath('//ol[contains(@class, "space-y-2")]')
        if not lists:
            raise ParseError("Investmap search page is missing the investment list")

        cards = lists[-1].xpath("./li")
        items = [self._summary(card, query) for card in cards]

        total_items = self._total_items(tree)
        total_pages = None
        if total_items is not None:
            # Always 30 cards per page, even when the last page is short.
            total_pages = max(1, math.ceil(total_items / _PAGE_SIZE))

        return SearchPage(
            items=items,
            current_page=query.page,
            total_pages=total_pages,
            total_items=total_items,
        )

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        tree = lxml_html.fromstring(html)
        heading = tree.xpath("//h1")
        title = _clean(heading[0].text_content()) if heading else None

        street, city = self._address(tree, heading[0] if heading else None)
        district = self._district(tree, city)
        status = self._status(tree)
        stats = self._stats(tree)
        params = self._parameters(tree)

        price_low, price_high = _range(_first_text(tree.xpath('//b[contains(@class, "text-lg")]')))
        area_low, area_high = _range(stats.get("Powierzchnia"))
        rooms_low, rooms_high = _range(stats.get("Liczba pokoi"))
        price_m2_low, price_m2_high = _range(stats.get("Cena za m²"))

        completion = (
            stats.get("Termin oddania") or stats.get("Termin zakończenia") or stats.get("Termin")
        )
        build_year = self._build_year(completion)

        offers_count = safe_int(stats.get("Dostępne oferty"))
        if offers_count is None:
            offers_count = self._offers_count(tree)

        participants = self._participants(tree)
        description = self._description(tree)
        images = self._images(tree)

        voivodeship = (
            self.regions.canonical_voivodeship(city) if city else None
        ) or summary.voivodeship

        lat, lng = self._coordinates(tree)
        if lat is None or lng is None:
            lat, lng = summary.lat, summary.lng

        address_text = ", ".join(part for part in (street, city) if part) or None

        extra = dict(summary.extra)
        extra["investmap"] = {
            "investment_id": safe_int(summary.external_id),
            "status": status,
            "offers_count": offers_count,
            "price_min": price_low,
            "price_max": price_high,
            "price_m2_min": price_m2_low,
            "price_m2_max": price_m2_high,
            "area_min": area_low,
            "area_max": area_high,
            "rooms_min": rooms_low,
            "rooms_max": rooms_high,
            "floors": stats.get("Piętra"),
            "construction_start": params.get("Początek budowy"),
            "completion": completion,
            "map_url": f"{BASE_URL}/mapa.html#{lat},{lng}"
            if lat is not None and lng is not None
            else None,
        }

        return replace(
            summary,
            title=title or summary.title,
            description=description or summary.description,
            offer_type="sale",
            property_type="flat",
            market="primary",
            price_kind="starting" if summary.price_pln is not None else "unknown",
            price_unit="total",
            price_per_m2_pln=(
                int(price_m2_low) if price_m2_low is not None else summary.price_per_m2_pln
            ),
            area_m2=summary.area_m2 or (area_low if area_low is not None else None),
            rooms=summary.rooms or (int(rooms_low) if rooms_low is not None else None),
            build_year=build_year,
            voivodeship=voivodeship or summary.voivodeship,
            city=city or summary.city,
            district=district or summary.district,
            street=street or summary.street,
            address_text=address_text or summary.address_text,
            lat=lat,
            lng=lng,
            geo_source="source" if lat is not None and lng is not None else None,
            images=images[:20] or summary.images,
            seller_type="developer",
            seller_name=self._seller(tree, participants) or summary.seller_name,
            extra=extra,
        )

    def _summary(self, card: Any, query: Query) -> Listing:
        link = card.xpath(".//h3//a[@href]")
        if not link:
            raise ParseError("Investmap investment card has no link")
        href = link[0].get("href")
        match = _INVESTMENT_ID_RE.search(href)
        if match is None:
            raise ParseError(f"Investmap investment URL has no id: {href}")
        external_id = match.group(1)

        title = _clean(link[0].text_content())
        city_links = card.xpath('.//p[contains(@class, "text-brand")]//a')
        city = _clean(city_links[0].text_content()) if city_links else None

        price: int | None = None
        price_per_m2: int | None = None
        area: float | None = None
        rooms: int | None = None
        for chip in card.xpath('.//div[contains(@class, "mt-2")]/span'):
            text = _clean(chip.text_content())
            if not text:
                continue
            if "zł/m²" in text:
                price_per_m2 = parse_price(text)
            elif "pok." in text:
                rooms = parse_rooms(text)
            elif "m²" in text:
                area = parse_area(text)
            elif "zł" in text:
                price = parse_price(text)

        lat: float | None = None
        lng: float | None = None
        map_links = card.xpath('.//a[starts-with(@href, "/mapa.html#")]/@href')
        if map_links:
            lat, lng = self._fragment_coordinates(map_links[0])

        images: list[str] = []
        for src in card.xpath(".//img/@src"):
            image_url = _text(src)
            if image_url and image_url not in images:
                images.append(urljoin(BASE_URL, image_url))

        developer = card.xpath('.//a[starts-with(@href, "/firma/")]')
        seller_name = _clean(developer[0].text_content()) if developer else None

        address_text = ", ".join(part for part in (city,) if part) or None

        return Listing(
            source_id=self.source_id,
            external_id=external_id,
            url=urljoin(BASE_URL, href),
            title=title,
            offer_type="sale",
            property_type="flat",
            market="primary",
            price_kind="starting" if price is not None else "unknown",
            price_unit="total",
            price_pln=price,
            price_per_m2_pln=price_per_m2,
            area_m2=area,
            rooms=rooms,
            voivodeship=query.region,
            city=city,
            address_text=address_text,
            lat=lat,
            lng=lng,
            geo_source="source" if lat is not None and lng is not None else None,
            images=images[:20],
            seller_type="developer",
            seller_name=seller_name,
            extra={
                "investmap": {
                    "region_query": query.region,
                    "offers_count": self._offers_count(card),
                },
            },
        )

    @staticmethod
    def _total_items(tree: Any) -> int | None:
        nodes = tree.xpath('//p[contains(., "Znaleziono inwestycji")]')
        for node in nodes:
            bold = node.xpath("./b")
            if bold:
                total = safe_int(bold[0].text_content())
                if total is not None:
                    return total
            match = _TOTAL_RE.search(node.text_content())
            if match:
                return safe_int(match.group(1))
        return None

    @staticmethod
    def _offers_count(node: Any) -> int | None:
        text = node.text_content()
        match = _OFFERS_RE.search(text)
        return safe_int(match.group(1)) if match else None

    @staticmethod
    def _fragment_coordinates(href: str) -> tuple[float | None, float | None]:
        fragment = href.partition("#")[2]
        parts = fragment.split(",")
        if len(parts) != 2:
            return None, None
        try:
            return float(parts[0]), float(parts[1])
        except ValueError:
            return None, None

    @classmethod
    def _coordinates(cls, tree: Any) -> tuple[float | None, float | None]:
        for href in tree.xpath('.//a[starts-with(@href, "/mapa.html#")]/@href'):
            lat, lng = cls._fragment_coordinates(href)
            if lat is not None and lng is not None:
                return lat, lng
        return None, None

    @staticmethod
    def _address(tree: Any, heading: Any) -> tuple[str | None, str | None]:
        if heading is None:
            return None, None
        paragraphs = heading.getparent().xpath("./p")
        if not paragraphs:
            return None, None
        raw = paragraphs[0].text_content()
        first = raw.split("·", 1)[0].strip()
        if "," not in first:
            return None, _clean(first)
        street, _, city = first.rpartition(",")
        return _clean(street), _clean(city)

    @staticmethod
    def _district(tree: Any, city: str | None) -> str | None:
        for link in tree.xpath(
            '//a[starts-with(@href, "/rynek-pierwotny/mieszkania/")]',
        ):
            href = link.get("href") or ""
            parts = [part for part in href.split("/") if part]
            # /rynek-pierwotny/mieszkania/<city>/<district>
            if len(parts) != 4:
                continue
            label = _clean(link.text_content())
            if label:
                label = label.removeprefix("Nowe mieszkania ").strip()
            if label and (city is None or label != city):
                return label
        return None

    @staticmethod
    def _status(tree: Any) -> str | None:
        known = {"w budowie", "zrealizowana", "planowana", "w przygotowaniu"}
        for span in tree.xpath('//span[contains(@class, "rounded-full")]'):
            text = _clean(span.text_content())
            if text and text.lower() in known:
                return text.lower()
        return None

    @staticmethod
    def _stats(tree: Any) -> dict[str, str]:
        stats: dict[str, str] = {}
        for row in tree.xpath("//dl/div[dt and dd]"):
            key = _clean(row.xpath("./dt")[0].text_content())
            value = _clean(row.xpath("./dd")[0].text_content())
            if key and value and key not in stats:
                stats[key] = value
        return stats

    @staticmethod
    def _parameters(tree: Any) -> dict[str, str]:
        params: dict[str, str] = {}
        headings = tree.xpath('//h2[normalize-space()="Parametry"]')
        if not headings:
            return params
        for row in headings[0].xpath("following::dl[1]/div[dt and dd]"):
            key = _clean(row.xpath("./dt")[0].text_content())
            value = _clean(row.xpath("./dd")[0].text_content())
            if key and value and key not in params:
                params[key] = value
        return params

    @staticmethod
    def _participants(tree: Any) -> dict[str, str]:
        participants: dict[str, str] = {}
        headings = tree.xpath('//h2[normalize-space()="Uczestnicy procesu"]')
        if not headings:
            return participants
        for item in headings[0].xpath("following::ul[1]/li"):
            spans = item.xpath("./span")
            if len(spans) < 2:
                continue
            role = _clean(spans[0].text_content())
            name = _clean(spans[1].text_content())
            if not role or not name or name == "brak danych":
                continue
            name = re.sub(r"\s*\(z GUNB\)\s*$", "", name)
            participants.setdefault(role.lower(), name)
        return participants

    @staticmethod
    def _seller(tree: Any, participants: dict[str, str]) -> str | None:
        links = tree.xpath('//a[starts-with(@href, "/firma/")]')
        if links:
            name = _clean(links[0].text_content())
            if name:
                return name
        return participants.get("inwestor") or participants.get("deweloper")

    @staticmethod
    def _description(tree: Any) -> str | None:
        headings = tree.xpath('//h2[normalize-space()="O inwestycji"]')
        if not headings:
            return None
        paragraphs = headings[0].xpath(
            'ancestor::div[1]/following-sibling::p[contains(@class, "whitespace-pre-line")]',
        )
        text = "\n\n".join(
            cleaned for paragraph in paragraphs if (cleaned := strip_html(paragraph.text_content()))
        )
        return text or None

    @staticmethod
    def _images(tree: Any) -> list[str]:
        """Full-size gallery images only; w=256 thumbnails are other investments."""
        images: list[str] = []
        for src in tree.xpath("//img/@src"):
            image_url = _text(src)
            if not image_url or not image_url.startswith("/api/zdjecie"):
                continue
            if not re.search(r"[?&]w=(?:1080|1920)\b", image_url):
                continue
            absolute = urljoin(BASE_URL, image_url)
            if absolute not in images:
                images.append(absolute)
        return images

    @staticmethod
    def _build_year(completion: str | None) -> int | None:
        if not completion:
            return None
        match = re.search(r"\b(19|20)\d{2}\b", completion)
        return int(match.group(0)) if match else None


def _first_text(nodes: list[Any]) -> str | None:
    for node in nodes:
        text = _clean(node.text_content())
        if text:
            return text
    return None
