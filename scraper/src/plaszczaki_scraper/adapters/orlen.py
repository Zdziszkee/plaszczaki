"""ORLEN S.A. property sale (PDF tables).

The sale page links one announcement PDF per property category.  Every PDF is
a table with the location, voivodeship, area, starting price and deposit, so
the adapter parses the tables directly and does not need the HTML detail page.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.adapters.common import (
    find_voivodeship,
    street_name,
    text,
    tree,
    whole_price,
)
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing, PropertyType
from plaszczaki_scraper.normalize import parse_area
from plaszczaki_scraper.pdf import PdfError, extract_pdf, fetch_pdf

logger = logging.getLogger(__name__)

SITE_ROOT = "https://www.orlen.pl"
PAGE_URL = f"{SITE_ROOT}/pl/dla-biznesu/przetargi-i-dostawy/przetargi/zbycie-nieruchomosci"
RPS = 0.4
_LOCATION_RE = re.compile(
    r"^(?P<city>.+?)\s+(?P<street>(?:ul\.|al\.|aleja|os\.|pl\.|plac|ulica|rondo|skwer)\s*.+)$",
    re.I,
)
_KIND_BY_FILE: tuple[tuple[str, PropertyType], ...] = (
    ("lokal", "commercial"),
    ("zabudowan", "commercial"),
    ("grunt", "plot"),
    ("niezabudowan", "plot"),
)


class OrlenAdapter(HtmlSourceAdapter):
    id = "orlen"
    site_root = SITE_ROOT
    specs = (
        QuerySpec(
            "zbycie",
            "/pl/dla-biznesu/przetargi-i-dostawy/przetargi/zbycie-nieruchomosci",
            "sale",
            "other",
        ),
    )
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
        self.stats = {"pdfs": 0, "failed": 0, "listings": 0}

    def with_page(self, query: Query, page: int) -> Query:
        return replace(query, page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        document = tree(html)
        pdf_urls: list[str] = []
        for anchor in document.xpath("//a[@href]"):
            href = anchor.get("href") or ""
            if ".pdf" not in href.lower():
                continue
            absolute = urljoin(query.url, href)
            if urlsplit(absolute).netloc != urlsplit(SITE_ROOT).netloc:
                continue
            if "zbycie-nieruchomo" not in absolute.lower() and "nieruchom" not in absolute.lower():
                continue
            if absolute not in pdf_urls:
                pdf_urls.append(absolute)

        self.stats = {"pdfs": 0, "failed": 0, "listings": 0}
        items: list[Listing] = []
        seen: set[str] = set()
        for pdf_url in pdf_urls:
            try:
                document_pdf = extract_pdf(
                    fetch_pdf(self._http(), pdf_url, cache_dir=self.cache_dir)
                )
            except PdfError as exc:
                self.stats["failed"] += 1
                logger.warning("orlen: cannot read %s: %s", pdf_url, exc)
                continue
            self.stats["pdfs"] += 1
            kind = _kind_from_url(pdf_url)
            for listing in self._rows(document_pdf, pdf_url, kind):
                if listing.external_id in seen:
                    continue
                seen.add(listing.external_id)
                items.append(listing)
        self.stats["listings"] = len(items)
        return SearchPage(items=items, current_page=1, total_pages=1, total_items=len(items))

    def _rows(self, document: Any, pdf_url: str, kind: PropertyType) -> list[Listing]:
        listings: list[Listing] = []
        for page in document.pages:
            for table in page.tables:
                for row in table:
                    if len(row) < 10 or not re.fullmatch(r"\d+", (row[0] or "").strip()):
                        continue
                    location = text(row[1])
                    voivodeship_raw = text(row[2])
                    area_raw = text(row[7])
                    price_raw = text(row[8])
                    deposit_raw = text(row[9])
                    if not location:
                        continue
                    city, street = _split_location(location)
                    voivodeship = find_voivodeship(voivodeship_raw or "", self.regions)
                    price = whole_price(price_raw)
                    area = parse_area(area_raw)
                    digest = hashlib.sha256(
                        f"{pdf_url}|{location}|{area_raw}|{price_raw}".encode(),
                    ).hexdigest()[:16]
                    listings.append(
                        Listing(
                            source_id=self.source_id,
                            external_id=digest,
                            url=pdf_url,
                            title=f"Sprzedaż nieruchomości - {location}",
                            description=f"{location} ({voivodeship_raw}). Cena wywoławcza: {price_raw}.",
                            offer_type="sale",
                            property_type=kind,
                            market="secondary",
                            price_kind="starting" if price is not None else "call",
                            price_pln=price,
                            area_m2=area if kind != "plot" else None,
                            land_area_m2=area if kind == "plot" else None,
                            voivodeship=voivodeship,
                            city=city,
                            street=street_name(street),
                            address_text=location,
                            seller_name="ORLEN S.A.",
                            extra={
                                "orlen": {
                                    "pdf": pdf_url,
                                    "voivodeship": voivodeship_raw,
                                    "deposit_pln": whole_price(deposit_raw),
                                },
                            },
                        ),
                    )
        return listings

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        return summary

    def _http(self) -> Any:
        if self._client is None:
            from plaszczaki_scraper.http import HttpClient, user_agent

            self._client = HttpClient(rps=RPS, ua=user_agent())
        return self._client


def _kind_from_url(url: str) -> PropertyType:
    lowered = url.lower()
    for marker, kind in _KIND_BY_FILE:
        if marker in lowered:
            return kind
    return "commercial"


def _split_location(value: str) -> tuple[str | None, str | None]:
    match = _LOCATION_RE.match(value)
    if match:
        return text(match.group("city")), text(match.group("street"))
    if "," in value:
        city, street = value.split(",", 1)
        return text(city), text(street)
    return text(value), None
