"""Shared helpers for the server-rendered HTML adapters.

Most of the smaller sources publish the same facts in slightly different
markup: a card with a title and a price, and a detail page with a street
address, an area and a description.  The helpers in this module keep that
extraction in one place so each adapter only has to describe its URLs and the
handful of source-specific quirks.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from lxml import html as lxml_html

from plaszczaki_scraper.models import OfferType, PropertyType
from plaszczaki_scraper.normalize import (
    normalize_text,
    parse_area,
    parse_floor,
    parse_price,
    parse_rooms,
    safe_float,
    strip_html,
)
from plaszczaki_scraper.regions import RegionRegistry

WARSAW = ZoneInfo("Europe/Warsaw")

_MONTHS = {
    "stycznia": 1,
    "lutego": 2,
    "marca": 3,
    "kwietnia": 4,
    "maja": 5,
    "czerwca": 6,
    "lipca": 7,
    "sierpnia": 8,
    "wrzesnia": 9,
    "pazdziernika": 10,
    "listopada": 11,
    "grudnia": 12,
}

STREET_RE = re.compile(
    r"\b(?:ul\.|ulica|al\.|aleja|os\.|pl\.|plac)\s*"
    r"[A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż.\- ]{1,45}?\s+\d+[A-Za-z]?"
    r"(?:\s*/\s*\d+[A-Za-z]?)?",
    re.I,
)
STREET_PREFIX_RE = re.compile(r"^(?:ul\.|ulica|al\.|aleja|os\.|pl\.|plac)\s*", re.I)
STREET_NUMBER_RE = re.compile(r"^(?P<name>.+?)\s+\d+[A-Za-z]?(?:/\d+[A-Za-z]?)?$")
POSTAL_RE = re.compile(r"\b\d{2}-\d{3}\b")
PRICE_RE = re.compile(
    r"(?:cena(?:\s+wywoławcza)?|ceny|za\s+cenę|kwota)[^0-9]{0,24}"
    r"(\d[\d\s\u00a0.,]*)\s*(?:zł|pln)",
    re.I,
)
ANY_PRICE_RE = re.compile(r"(\d[\d\s\u00a0.,]{2,})\s*(?:zł|pln)", re.I)
AREA_RE = re.compile(
    r"(\d[\d\s\u00a0.,]*)\s*(?:m2|m²|m\s*2|mkw|metr[oów]{0,2}\s+kwadratow\w*)",
    re.I,
)
ROOMS_RE = re.compile(r"(\d+)\s*(?:pokoi|pokoje|pok[oó]j|pokoju)", re.I)
FLOOR_RE = re.compile(r"(\d+)\s*(?:pi[eę]tr[oae]|pi[eę]trze)", re.I)
DATE_RE = re.compile(
    r"(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{4})|"
    r"(\d{1,2})\s+([a-ząćęłńóśźż]+)\s+(\d{4})",
    re.I,
)
CASE_RE = re.compile(
    r"(?:sygn(?:atura)?\.?\s*(?:akt)?\.?\s*:?\s*)([A-Z0-9][A-Z0-9/\-.]{4,})",
    re.I,
)
LD_RE = re.compile(r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", re.S | re.I)
LAT_LON_RE = re.compile(
    r'"(?:latitude|lat)"\s*:\s*"?(-?\d{1,2}\.\d+)"?.{0,80}?'
    r'"(?:longitude|lng|lon)"\s*:\s*"?(-?\d{1,2}\.\d+)"?',
    re.S | re.I,
)
DATA_LAT_RE = re.compile(r'data-(?:lat|latitude)="(-?\d{1,2}\.\d+)"', re.I)
DATA_LNG_RE = re.compile(r'data-(?:lng|lon|longitude)="(-?\d{1,2}\.\d+)"', re.I)
GOOGLE_MAP_RE = re.compile(r"!3d(-?\d{1,2}\.\d+)!4d(-?\d{1,2}\.\d+)")
OSM_MAP_RE = re.compile(r"mlat=(-?\d{1,2}\.\d+).*?mlon=(-?\d{1,2}\.\d+)", re.I | re.S)

PROPERTY_MARKERS: tuple[tuple[str, str], ...] = (
    ("garaz", "garage"),
    ("miejsca postojowe", "garage"),
    ("kawalerka", "flat"),
    ("mieszkan", "flat"),
    ("lokal mieszkalny", "flat"),
    ("lokalu mieszkaln", "flat"),
    ("lokal mieszkaln", "flat"),
    ("lokal użytkow", "commercial"),
    ("lokal uzytkow", "commercial"),
    ("lokal usługow", "commercial"),
    ("lokal uslugow", "commercial"),
    ("biurow", "commercial"),
    ("magazyn", "commercial"),
    ("hala", "commercial"),
    ("sklep", "commercial"),
    ("restauracj", "commercial"),
    ("gastronom", "commercial"),
    ("usług", "commercial"),
    ("uslug", "commercial"),
    ("przemysł", "commercial"),
    ("przemysl", "commercial"),
    ("dom", "house"),
    ("budynek mieszkaln", "house"),
    ("kamienic", "house"),
    ("działk", "plot"),
    ("dzialk", "plot"),
    ("grunt", "plot"),
    ("ziemi", "plot"),
    ("nieruchom", "other"),
)

OFFER_MARKERS: tuple[tuple[str, str], ...] = (
    ("licytacj", "auction"),
    ("przetarg", "auction"),
    ("aukcj", "auction"),
    ("wynajem", "rent"),
    ("najem", "rent"),
    ("dzierżaw", "lease"),
    ("dzierzaw", "lease"),
    ("sprzeda", "sale"),
)

NON_PROPERTY_MARKERS = (
    "maszyn",
    "samochod",
    "pojazd",
    "ruchomosci",
    "prawo autorskie",
    "wierzytelno",
    "wierzytelnos",
    "udzialy w spolce",
    "akcje",
    "meble",
)

POLAND_LAT = (49.0, 55.0)
POLAND_LON = (14.0, 24.5)


def text(value: Any) -> str | None:
    """Collapse whitespace in a node, string or number."""
    if value is None:
        return None
    if hasattr(value, "text_content"):
        value = value.text_content()
    if isinstance(value, list):
        for item in value:
            parsed = text(item)
            if parsed:
                return parsed
        return None
    cleaned = " ".join(str(value).split())
    return cleaned or None


def tree(html: str) -> lxml_html.HtmlElement:
    return lxml_html.fromstring(html)


def visible_text(node: Any) -> str:
    """Return the node's text without script/style/noscript content."""
    parts: list[str] = []
    for raw in node.xpath(
        ".//text()[not(ancestor::script or ancestor::style or ancestor::noscript)]"
    ):
        cleaned = " ".join(str(raw).split())
        if cleaned:
            parts.append(cleaned)
    return " ".join(parts)


def json_ld_nodes(node: Any) -> list[dict[str, Any]]:
    nodes: list[dict[str, Any]] = []
    for script in node.xpath('//script[contains(@type, "ld+json")]'):
        raw = script.text or ""
        if not raw.strip():
            continue
        try:
            payload = json.loads(raw, strict=False)
        except json.JSONDecodeError, TypeError:
            continue
        nodes.extend(_flatten(payload))
    return nodes


def _flatten(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for child in payload for item in _flatten(child)]
    if not isinstance(payload, dict):
        return []
    result = [payload]
    graph = payload.get("@graph")
    if isinstance(graph, list):
        result.extend(item for child in graph for item in _flatten(child))
    return result


def node_types(node: dict[str, Any]) -> set[str]:
    value = node.get("@type")
    if isinstance(value, str):
        return {value}
    if isinstance(value, list):
        return {str(item) for item in value}
    return set()


def find_node(nodes: Sequence[dict[str, Any]], *names: str) -> dict[str, Any] | None:
    for node in nodes:
        if node_types(node) & set(names):
            return node
    return None


def _address_dict(node: Any) -> dict[str, Any]:
    if isinstance(node, dict):
        return node
    return {}


def address_from_json(nodes: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Return street/city/region/postal/lat/lng/price/area from JSON-LD."""
    result: dict[str, Any] = {}
    for node in nodes:
        address = _address_dict(node.get("address"))
        if address and not result.get("street"):
            street = text(address.get("streetAddress"))
            city = text(address.get("addressLocality"))
            region = text(address.get("addressRegion"))
            postal = text(address.get("postalCode"))
            if street or city:
                result.update(
                    {
                        "street": street,
                        "city": city,
                        "voivodeship": region,
                        "postal": postal,
                    },
                )
        geo = _address_dict(node.get("geo"))
        if geo and result.get("lat") is None:
            result["lat"] = safe_float(geo.get("latitude"))
            result["lng"] = safe_float(geo.get("longitude"))
        for key in ("price", "lowPrice", "highPrice"):
            if result.get("price_pln") is None:
                value = node.get(key)
                if isinstance(value, dict):
                    value = value.get("value") or value.get("price")
                parsed = _whole_price(value)
                if parsed is not None:
                    result["price_pln"] = parsed
        if result.get("area_m2") is None:
            size = node.get("floorSize")
            if isinstance(size, dict):
                size = size.get("value")
            parsed_area = parse_area(size)
            if parsed_area is not None:
                result["area_m2"] = parsed_area
        if result.get("rooms") is None:
            result["rooms"] = parse_rooms(node.get("numberOfRooms"))
        for key, field in (("datePosted", "published_at"), ("dateModified", "modified_at")):
            value = node.get(key)
            if value and result.get(field) is None:
                result[field] = parse_date_ms(value)
    return result


def coords_from_html(node: Any) -> tuple[float | None, float | None]:
    """Extract Poland-plausible coordinates from attributes, JSON and maps."""
    raw = node.text_content() if hasattr(node, "text_content") else str(node)
    for match in LAT_LON_RE.finditer(raw):
        lat, lng = _plausible(match.group(1), match.group(2))
        if lat is not None:
            return lat, lng
    lat_match = DATA_LAT_RE.search(raw)
    lng_match = DATA_LNG_RE.search(raw)
    if lat_match and lng_match:
        lat, lng = _plausible(lat_match.group(1), lng_match.group(1))
        if lat is not None:
            return lat, lng
    for match in GOOGLE_MAP_RE.finditer(raw):
        lat, lng = _plausible(match.group(1), match.group(2))
        if lat is not None:
            return lat, lng
    for match in OSM_MAP_RE.finditer(raw):
        lat, lng = _plausible(match.group(1), match.group(2))
        if lat is not None:
            return lat, lng
    return None, None


def _plausible(lat_value: Any, lng_value: Any) -> tuple[float | None, float | None]:
    lat = safe_float(lat_value)
    lng = safe_float(lng_value)
    if lat is None or lng is None:
        return None, None
    if POLAND_LAT[0] <= lat <= POLAND_LAT[1] and POLAND_LON[0] <= lng <= POLAND_LON[1]:
        return lat, lng
    return None, None


def find_street(raw: str) -> str | None:
    match = STREET_RE.search(raw)
    return text(match.group(0)) if match else None


def street_name(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = STREET_PREFIX_RE.sub("", raw)
    cleaned = re.sub(r"\s*/\s*\d+[A-Za-z]?$", "", cleaned)
    match = STREET_NUMBER_RE.match(cleaned)
    return text(match.group("name")) if match else text(cleaned)


def find_postal(raw: str) -> str | None:
    match = POSTAL_RE.search(raw)
    return match.group(0) if match else None


def whole_price(value: Any) -> int | None:
    """Parse a price, dropping the ",00" grosze suffix first."""
    if value is None:
        return None
    if isinstance(value, int | float):
        return parse_price(value)
    cleaned = re.sub(r",\d{2}(?!\d)", "", str(value))
    return parse_price(cleaned)


_whole_price = whole_price


def find_price(raw: str) -> int | None:
    for pattern in (PRICE_RE, ANY_PRICE_RE):
        for match in pattern.finditer(raw):
            parsed = whole_price(match.group(1))
            if parsed is not None and parsed >= 1000:
                return parsed
    return None


def find_area(raw: str) -> float | None:
    for match in AREA_RE.finditer(raw):
        parsed = parse_area(match.group(1))
        if parsed is not None:
            return parsed
    return None


def find_rooms(raw: str) -> int | None:
    match = ROOMS_RE.search(raw)
    return parse_rooms(match.group(1)) if match else None


def find_floor(raw: str) -> tuple[int | None, str | None]:
    if re.search(r"\bparter\b", raw, re.I):
        return 0, "parter"
    match = FLOOR_RE.search(raw)
    if match:
        return parse_floor(match.group(1))
    return None, None


def parse_date_ms(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int | float):
        number = int(value)
        return number * 1000 if number < 10_000_000_000 else number
    raw = str(value)
    match = DATE_RE.search(raw)
    if match is None:
        return None
    if match.group(1):
        day, month, year = int(match.group(1)), int(match.group(2)), int(match.group(3))
    else:
        day = int(match.group(4))
        month = _MONTHS.get(normalize_text(match.group(5)))
        year = int(match.group(6))
        if month is None:
            return None
    try:
        return int(datetime(year, month, day, tzinfo=WARSAW).timestamp() * 1000)
    except ValueError:
        return None


def find_case_number(raw: str) -> str | None:
    match = CASE_RE.search(raw)
    if match is None:
        return None
    return text(match.group(1))


_CITY_SUFFIX = r"(?:u|a|e|em|ie|owi|ach|ow|om|ami|ę|ą|y|i|ego|emu|ym|im|ich|ymi|imi)?"
_FINAL_VOWELS = "aąeęioóuy"


def find_city(raw: str, regions: RegionRegistry) -> str | None:
    """Find a configured city name in free text, tolerating inflection.

    ``Krakowie`` matches ``Kraków`` via a stem without the final vowel, but the
    suffix must be one of the Polish locative endings.  That keeps
    ``Tarnowskie Góry`` from matching ``Tarnów`` and ``nad Wisłą`` from matching
    the town of ``Wisła``.
    """
    normalized = normalize_text(raw)
    candidates: list[tuple[int, int, str]] = []
    for region in regions.config.regions.values():
        for city in region.cities:
            key = normalize_text(city)
            if len(key) < 4:
                continue
            stem = key[:-1] if key[-1] in _FINAL_VOWELS else key
            alternatives = [re.escape(key)]
            if len(key) >= 5:
                alternatives.append(f"{re.escape(stem)}{_CITY_SUFFIX}")
            pattern = re.compile(rf"(?<!nad )\b(?:{'|'.join(alternatives)})\b")
            match = pattern.search(normalized)
            if match is not None:
                candidates.append((match.start(), -len(city), city))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]


def find_voivodeship(raw: str, regions: RegionRegistry) -> str | None:
    normalized = normalize_text(raw)
    for region in regions.config.regions.values():
        names = {normalize_text(region.id), normalize_text(region.name)}
        names.update(normalize_text(alias) for alias in region.aliases)
        for name in names:
            if name and re.search(rf"\b{re.escape(name)}\b", normalized):
                return region.id
    return None


def property_type_from_text(raw: str, fallback: PropertyType = "other") -> PropertyType:
    normalized = normalize_text(raw)
    for marker, kind in PROPERTY_MARKERS:
        if normalize_text(marker) in normalized:
            return cast(PropertyType, kind)
    return fallback


def offer_type_from_text(raw: str, fallback: OfferType = "other") -> OfferType:
    normalized = normalize_text(raw)
    for marker, kind in OFFER_MARKERS:
        if normalize_text(marker) in normalized:
            return cast(OfferType, kind)
    return fallback


def is_property_listing(raw: str) -> bool:
    normalized = normalize_text(raw)
    if any(marker in normalized for marker in NON_PROPERTY_MARKERS):
        return False
    return any(normalize_text(marker) in normalized for marker, _ in PROPERTY_MARKERS)


def description_from(node: Any, selectors: Sequence[str] = ()) -> str | None:
    candidates: list[str] = []
    for selector in selectors:
        for element in node.xpath(selector):
            blocks = [
                value for block in element.xpath(".//p | .//li | .//div") if (value := text(block))
            ]
            joined = "\n\n".join(dict.fromkeys(blocks))
            if joined:
                candidates.append(joined)
    if not candidates:
        return None
    best = max(candidates, key=len)
    return strip_html(best) if best else None


def images_from(node: Any, base_url: str, selectors: Sequence[str] = ()) -> list[str]:
    images: list[str] = []
    for selector in ("//meta[@property='og:image']/@content", *selectors, "//img/@src"):
        for value in node.xpath(selector):
            url = text(value)
            if not url or url.startswith("data:"):
                continue
            absolute = urljoin(base_url, url)
            if absolute.lower().endswith((".svg", ".gif")):
                continue
            if absolute not in images:
                images.append(absolute)
    return images[:20]


@dataclass(slots=True)
class DetailFacts:
    """Facts pulled from a detail page before region canonicalisation."""

    street_full: str | None = None
    street: str | None = None
    postal: str | None = None
    city: str | None = None
    voivodeship: str | None = None
    lat: float | None = None
    lng: float | None = None
    price_pln: int | None = None
    area_m2: float | None = None
    rooms: int | None = None
    floor: int | None = None
    floor_label: str | None = None
    published_at: int | None = None
    modified_at: int | None = None
    auction_date: int | None = None
    case_number: str | None = None
    description: str | None = None
    images: list[str] | None = None

    @property
    def address_text(self) -> str | None:
        parts = [part for part in (self.street_full or self.street, self.city) if part]
        return ", ".join(parts) or None


def detail_facts(
    node: Any,
    *,
    base_url: str,
    regions: RegionRegistry,
    content_selectors: Sequence[str] = (),
    image_selectors: Sequence[str] = (),
) -> DetailFacts:
    """Extract the common location and price facts from a detail page."""
    raw = visible_text(node)
    nodes = json_ld_nodes(node)
    from_json = address_from_json(nodes)

    lat, lng = coords_from_html(node)
    if lat is None:
        lat = safe_float(from_json.get("lat"))
        lng = safe_float(from_json.get("lng"))

    street_full = text(from_json.get("street")) or find_street(raw)
    postal = text(from_json.get("postal")) or find_postal(raw)
    city = text(from_json.get("city")) or find_city(raw, regions)
    if city is None and postal:
        city = find_city(raw, regions)
    voivodeship = find_voivodeship(raw, regions)
    price_pln = from_json.get("price_pln") or find_price(raw)
    area_m2 = from_json.get("area_m2") or find_area(raw)
    rooms = from_json.get("rooms") or find_rooms(raw)
    floor, floor_label = find_floor(raw)
    auction_date = None
    for match in re.finditer(
        r"(?:przetarg|licytacj\w*|aukcj\w*|rozstrzygni[eę]cie)[^.]{0,80}?"
        r"(\d{1,2}[.\-/]\d{1,2}[.\-/]\d{4}|\d{1,2}\s+[a-ząćęłńóśźż]+\s+\d{4})",
        raw,
        re.I,
    ):
        auction_date = parse_date_ms(match.group(1))
        if auction_date is not None:
            break

    return DetailFacts(
        street_full=street_full,
        street=street_name(street_full),
        postal=postal,
        city=city,
        voivodeship=voivodeship,
        lat=lat,
        lng=lng,
        price_pln=price_pln,
        area_m2=area_m2,
        rooms=rooms,
        floor=floor,
        floor_label=floor_label,
        published_at=parse_date_ms(from_json.get("published_at")),
        modified_at=parse_date_ms(from_json.get("modified_at")),
        auction_date=auction_date,
        case_number=find_case_number(raw),
        description=description_from(node, content_selectors),
        images=images_from(node, base_url, image_selectors),
    )


def iter_pages_urls(url: str, page: int, style: str, param: str = "page") -> str:
    """Return the URL for a page in the common pagination styles."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    if page <= 1 and style != "path":
        return url
    parts = urlsplit(url)
    if style == "path":
        path = re.sub(r"/page/\d+/?$", "", parts.path).rstrip("/")
        suffix = "" if page <= 1 else f"/page/{page}"
        return urlunsplit(
            (parts.scheme, parts.netloc, f"{path}{suffix}", parts.query, parts.fragment)
        )
    name = "strona" if style == "strona" else param
    query = [
        (key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != name
    ]
    if page > 1:
        query.append((name, str(page)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def max_page_from_links(node: Any, pattern: re.Pattern[str]) -> int | None:
    pages = [
        int(match.group(1))
        for href in node.xpath("//a/@href")
        if isinstance(href, str) and (match := pattern.search(href))
    ]
    return max(pages) if pages else None


def unique_by_external_id(items: Iterable[Any]) -> list[Any]:
    seen: set[str] = set()
    result = []
    for item in items:
        if item.external_id in seen:
            continue
        seen.add(item.external_id)
        result.append(item)
    return result
