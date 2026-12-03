"""Syndyk Sprzeda property pages.

The site is a Wix SPA, but every published property is a hand-built page whose
content *is* server-rendered: the listing index links current offers and each
page carries the address, starting price, area and przetarg text.  The adapter
follows the index only up to the ``ARCHIWUM`` section, then fetches each active
property page and keeps the ones located in Małopolskie/Śląskie.

Only the municipal/registry province signal is trusted (city, county, gmina).
The site's own "woj." mentions are not used: at least one page labels a
Podkarpackie property as Małopolskie.
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from lxml import html as lxml_html

from plaszczaki_scraper.adapters.base import ParseError, Query, SearchPage
from plaszczaki_scraper.adapters.common import find_city, find_price, street_name, text
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing, PropertyType
from plaszczaki_scraper.normalize import normalize_text, parse_area

logger = logging.getLogger(__name__)

SITE_ROOT = "https://www.syndyksprzeda.com"
INDEX_PATH = "/nieruchomosci"
MAX_PAGES = 50
ACTIVE_SECTIONS = {"domy i mieszkania", "dzialki i nieruchomosci inwestycyjne"}
STOP_SECTIONS = {"archiwum", "wkrotce w ofercie"}
LOCATION_RE = re.compile(
    r"położon\w*\s+w\s+([^.]{0,90})",
    re.IGNORECASE,
)
STREET_RE = re.compile(
    r"przy\s+ul(?:\.|icy)\s+([A-ZŻŹĆĄŚĘŁÓŃ][^,.;]{2,60})",
    re.IGNORECASE,
)
AREA_M2_RE = re.compile(
    r"(?:powierzchni[ae]?|pow\.)[^.]{0,40}?(\d[\d\s\u00a0.,]*)\s*m\s*2",
    re.IGNORECASE,
)
AREA_HA_RE = re.compile(r"(\d[\d\s\u00a0.,]*)\s*ha\b", re.IGNORECASE)
GMINA_RE = re.compile(r"gmina\s+([A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż-]+)")
COUNTY_RE = re.compile(r"powiat\s+([a-ząćęłńóśźż-]+)", re.IGNORECASE)


class SyndyksprzedaAdapter(HtmlSourceAdapter):
    id = "syndyksprzeda"
    site_root = SITE_ROOT
    specs = (QuerySpec("nieruchomosci", INDEX_PATH, "auction", "other"),)
    detail_pattern = re.compile(r"$^")
    content_selectors = ()

    def __init__(
        self,
        *,
        source_id: str,
        regions: Any,
        client: Any | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        super().__init__(source_id=source_id, regions=regions)
        self._client = client
        self.cache_dir = cache_dir
        self.stats: dict[str, int] = {
            "pages": 0,
            "fetched": 0,
            "skipped_region": 0,
            "failed": 0,
            "listings": 0,
        }

    def with_page(self, query: Query, page: int) -> Query:
        # The index is a single page, split into sections in the markup.
        return replace(query, page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        tree = lxml_html.fromstring(html)
        title = _title(tree)
        if "404" in (title or ""):
            raise ParseError("syndyksprzeda index page is missing")
        pages = _active_links(tree)
        self.stats = {
            "pages": 0,
            "fetched": 0,
            "skipped_region": 0,
            "failed": 0,
            "listings": 0,
        }
        items: list[Listing] = []
        for url, label in pages[:MAX_PAGES]:
            if url == SITE_ROOT + INDEX_PATH or url == SITE_ROOT + "/":
                continue
            self.stats["fetched"] += 1
            try:
                page_html = _html(self._http().get(url))
            except Exception as exc:
                self.stats["failed"] += 1
                logger.warning("syndyksprzeda: cannot read %s: %s", url, exc)
                continue
            self.stats["pages"] += 1
            listing = self._listing(url, page_html, label or "")
            if listing is None:
                self.stats["skipped_region"] += 1
                continue
            items.append(listing)
        self.stats["listings"] = len(items)
        return SearchPage(items=items, current_page=1, total_pages=1, total_items=len(items))

    def _listing(self, url: str, html: str, fallback_title: str) -> Listing | None:
        tree = lxml_html.fromstring(html)
        if "404" in (_title(tree) or ""):
            return None
        body = _visible_text(tree)
        if len(body) < 200:
            return None
        title = fallback_title or _title(tree) or "Oferta syndyka"
        location = _location(body)
        city, region = self._scope(title, fallback_title, location, body)
        if region is None:
            return None
        street = _street(body)
        area_m2, land_area_m2 = _areas(body)
        kind = _property_type(title, body)
        if kind == "plot" and land_area_m2 is None and area_m2 is not None:
            land_area_m2 = area_m2
            area_m2 = None
        offer_type = "auction" if re.search(r"przetarg|licytacj", body, re.I) else "sale"
        price = find_price(body)
        price_kind = "call"
        if price is not None:
            price_kind = "starting" if re.search(r"wywoławcz|przetarg", body, re.I) else "asking"
        slug = urlsplit(url).path.strip("/").rsplit("/", 1)[-1] or url
        return Listing(
            source_id=self.source_id,
            external_id=slug,
            url=url,
            title=text(title) or fallback_title,
            description=body[:2000],
            offer_type=offer_type,
            property_type=kind,
            market="secondary",
            price_kind=price_kind,
            price_pln=price,
            area_m2=area_m2,
            land_area_m2=land_area_m2,
            voivodeship=region,
            city=city,
            street=street_name(street) if street else None,
            address_text=f"{street}, {city}" if street and city else (street or city),
            lat=None,
            lng=None,
            geo_source=None,
            seller_type="private",
            seller_name="Syndyk",
            extra={"syndyksprzeda": {"location": location, "page": url}},
        )

    def _scope(
        self,
        title: str,
        fallback_title: str,
        location: str | None,
        body: str,
    ) -> tuple[str | None, str | None]:
        for raw in (location, title, fallback_title):
            if not raw:
                continue
            city = find_city(raw, self.regions) or _city_in_text(raw, self.regions)
            if city is not None:
                region = self.regions.match_city(city)
                if region is not None:
                    return city, region
        if location:
            county = COUNTY_RE.search(location)
            if county is not None:
                region = self.regions.match_county(county.group(1))
                if region is not None:
                    gmina = GMINA_RE.search(location)
                    return (text(gmina.group(1)) if gmina else None), region
            gmina = GMINA_RE.search(location)
            if gmina is not None:
                region = self.regions.match_city(gmina.group(1))
                if region is not None:
                    return text(gmina.group(1)), region
        return None, None

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        return summary

    def _http(self) -> Any:
        if self._client is None:
            from plaszczaki_scraper.http import HttpClient, user_agent

            self._client = HttpClient(rps=1.0, ua=user_agent())
        return self._client


def _html(response: Any) -> str:
    body = getattr(response, "body", b"") or b""
    return body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)


def _title(tree: lxml_html.HtmlElement) -> str | None:
    for xpath in ('//meta[@property="og:title"]/@content', "//title/text()"):
        values = tree.xpath(xpath)
        if values:
            value = " ".join(str(values[0]).split())
            if value:
                return value
    return None


def _visible_text(tree: lxml_html.HtmlElement) -> str:
    for xpath in ("//main", '//*[@id="PAGES_CONTAINER"]', "//body"):
        nodes = tree.xpath(xpath)
        if not nodes:
            continue
        node = nodes[0]
        for bad in node.xpath(".//script|.//style|.//noscript"):
            parent = bad.getparent()
            if parent is not None:
                parent.remove(bad)
        value = " ".join(node.text_content().split())
        if value:
            return value
    return ""


def _active_links(tree: lxml_html.HtmlElement) -> list[tuple[str, str | None]]:
    """Current property links, stopping at the archive/upcoming sections."""
    links: list[tuple[str, str | None]] = []
    started = False
    stopped = False
    seen: set[str] = set()
    for element in tree.iter():
        if not isinstance(element.tag, str):
            continue
        if element.tag in {"p", "span", "h1", "h2", "h3", "h4"}:
            label = normalize_text(element.text_content())
            if label in ACTIVE_SECTIONS:
                started = True
            elif label in STOP_SECTIONS:
                stopped = True
        if element.tag != "a" or not started or stopped:
            continue
        href = element.get("href")
        if not href:
            continue
        url = urljoin(SITE_ROOT, href).split("#", 1)[0]
        if not url.startswith(SITE_ROOT) or url in seen:
            continue
        seen.add(url)
        links.append((url, text(element)))
    return links


def _location(body: str) -> str | None:
    match = LOCATION_RE.search(body)
    return text(match.group(1)) if match else None


def _street(body: str) -> str | None:
    for match in STREET_RE.finditer(body):
        candidate = match.group(1)
        candidate = re.split(r"Biuro|ul\.|,", candidate, maxsplit=1)[0]
        candidate = re.split(
            r"\s+(?:Biuro|w|z|na|o|i|objęt|stanowi|dla|przy)\b",
            candidate,
            maxsplit=1,
        )[0]
        cleaned = text(candidate.strip(" ,."))
        if cleaned:
            return cleaned
    return None


def _areas(body: str) -> tuple[float | None, float | None]:
    area_m2 = None
    land_area_m2 = None
    match = AREA_HA_RE.search(body)
    if match is not None:
        try:
            hectares = float(
                match.group(1).replace(" ", "").replace("\u00a0", "").replace(",", ".")
            )
        except ValueError:
            hectares = None
        if hectares is not None:
            land_area_m2 = round(hectares * 10_000, 2)
    match = AREA_M2_RE.search(body)
    if match is not None:
        area_m2 = parse_area(match.group(1))
    return area_m2, land_area_m2


def _property_type(title: str, body: str) -> PropertyType:
    heading = normalize_text(title)
    if any(marker in heading for marker in ("hala", "komercyj", "biurow", "karczm", "sanator")):
        return "commercial"
    if any(marker in heading for marker in ("mieszkan", "lokal mieszkalny")):
        return "flat"
    if any(marker in heading for marker in ("dom", "szereg")):
        return "house"
    if any(marker in heading for marker in ("dzialk", "grunt")):
        return "plot"
    lowered = normalize_text(body[:1500])
    if any(
        marker in lowered
        for marker in ("hala", "komercyj", "biurow", "karczm", "sanator", "hotel", "pensjonat")
    ):
        return "commercial"
    if "lokal mieszkalny" in lowered or "mieszkan" in lowered:
        return "flat"
    if "budynek mieszkalny" in lowered or "szeregow" in lowered:
        return "house"
    if "dzialk" in lowered or "grunt" in lowered:
        return "plot"
    return "other"


_FINAL_VOWELS = "aąeęioóuy"


def _city_in_text(raw: str, regions: Any) -> str | None:
    """Tolerant configured-city matcher for inflected Polish names.

    ``find_city`` deliberately rejects ambiguous stems; the syndyk pages use the
    locative almost everywhere ("w Bytomiu", "w Wieliczce", "w Kętach"), so the
    adapter allows a short inflection suffix instead of skipping those offers.
    """
    normalized = normalize_text(raw)
    candidates: list[tuple[int, int, str]] = []
    for region in regions.config.regions.values():
        for city in region.cities:
            key = normalize_text(city)
            words = key.split()
            parts: list[str] = []
            for word in words:
                stem = word[:-1] if word[-1] in _FINAL_VOWELS else word
                if len(stem) >= 4:
                    parts.append(
                        re.escape(stem)
                        + r"(?!(?:kie|kim|kiego|kiem|kich|kimi|kiej|ski|ska|skie|skich|skim|skiego|skiem|skimi)\b)\w{0,3}"
                    )
                elif len(stem) == 3:
                    parts.append(
                        re.escape(stem) + r"(?:y|ym|ego|emu|ach|u|iem|im|i|a|e|ow|om|ami)?"
                    )
                else:
                    parts = []
                    break
            if not parts:
                continue
            pattern = re.compile(rf"\b{r'\s+'.join(parts)}\b")
            match = pattern.search(normalized)
            if match is not None:
                candidates.append((match.start(), -len(key), city))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]
