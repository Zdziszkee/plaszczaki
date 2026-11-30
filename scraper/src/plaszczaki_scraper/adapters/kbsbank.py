"""Krakowski Bank Spółdzielczy property sale/lease (PDF regulations).

The page lists a handful of properties as prose and links a PDF regulation per
property.  The PDF carries the address, usable area and land area; the sale
price is often only in the announcement, so it stays ``call`` when absent.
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
    find_city,
    find_street,
    find_voivodeship,
    street_name,
    text,
)
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing, PropertyType
from plaszczaki_scraper.normalize import parse_area
from plaszczaki_scraper.pdf import PdfError, extract_pdf, fetch_pdf

logger = logging.getLogger(__name__)

SITE_ROOT = "https://www.kbsbank.com.pl"
PAGE_PATH = "/nasz-bank/nieruchomosci-i-wierzytelnosci-na-sprzedaz"
EVIDENCE = re.compile(r"(ul\.|al\.|aleja|os\.|pl\.)", re.I)
USABLE_AREA_RE = re.compile(
    r"o\s+powierzchni\s+u[żz]ytkowej\s+(\d[\d\s.,]*)\s*m\s*2",
    re.I,
)
LAND_AREA_RE = re.compile(r"o\s+powierzchni\s+(\d[\d\s.,]*)\s*ha", re.I)
GMINA_RE = re.compile(r"\bgmina\s+([A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż-]+)", re.I)
LOCATION_RE = re.compile(r"po[łl]o[żz]onej\s+w\s+([A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż-]+)")


class KbsbankAdapter(HtmlSourceAdapter):
    id = "kbsbank"
    site_root = SITE_ROOT
    specs = (QuerySpec("nieruchomosci", PAGE_PATH, "sale", "other"),)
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
        from lxml import html as lxml_html

        document = lxml_html.fromstring(html)
        links: list[tuple[str, str]] = []
        seen: set[str] = set()
        for anchor in document.xpath("//a[@href]"):
            href = anchor.get("href") or ""
            if ".pdf" not in href.lower():
                continue
            absolute = urljoin(query.url, href)
            if urlsplit(absolute).netloc != urlsplit(SITE_ROOT).netloc or absolute in seen:
                continue
            label = text(anchor) or ""
            if "nieruchomo" not in label.lower():
                continue
            seen.add(absolute)
            links.append((absolute, label))

        self.stats = {"pdfs": 0, "failed": 0, "listings": 0}
        items: list[Listing] = []
        for url, label in links:
            body = ""
            try:
                document_pdf = extract_pdf(fetch_pdf(self._http(), url, cache_dir=self.cache_dir))
                body = document_pdf.text
                self.stats["pdfs"] += 1
            except PdfError as exc:
                self.stats["failed"] += 1
                logger.warning("kbsbank: cannot read %s: %s", url, exc)
            listing = self._listing(url, label, body)
            if listing is not None:
                items.append(listing)
        self.stats["listings"] = len(items)
        return SearchPage(items=items, current_page=1, total_pages=1, total_items=len(items))

    def _listing(self, url: str, label: str, body: str) -> Listing | None:
        combined = f"{label} {body}"
        street_full = find_street(combined)
        city = _gmina(combined) or find_city(label, self.regions) or _label_city(label)
        voivodeship = find_voivodeship(combined, self.regions)
        if street_full is None and city is None:
            return None
        kind: PropertyType = "commercial" if "usługow" in combined.lower() else "other"
        if "gruntow" in combined.lower() and "budynk" not in combined.lower():
            kind = "plot"
        area_m2 = None
        land_area_m2 = None
        match = USABLE_AREA_RE.search(body)
        if match:
            area_m2 = parse_area(match.group(1))
        match = LAND_AREA_RE.search(body)
        if match:
            land = parse_area(match.group(1))
            if land is not None:
                land_area_m2 = land * 10_000 if land < 100 else land
        digest = hashlib.sha256(url.encode()).hexdigest()[:16]
        return Listing(
            source_id=self.source_id,
            external_id=digest,
            url=url,
            title=label or "Nieruchomość Krakowskiego Banku Spółdzielczego",
            description=" ".join(body.split())[:2000] or label,
            offer_type="sale",
            property_type=kind,
            market="secondary",
            price_kind="call",
            price_pln=None,
            area_m2=area_m2,
            land_area_m2=land_area_m2,
            voivodeship=voivodeship,
            city=city,
            street=street_name(street_full),
            address_text=label or None,
            seller_name="Krakowski Bank Spółdzielczy",
            extra={"kbsbank": {"pdf": url, "label": label}},
        )

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        return summary

    def _http(self) -> Any:
        if self._client is None:
            from plaszczaki_scraper.http import HttpClient, user_agent

            self._client = HttpClient(rps=0.4, ua=user_agent())
        return self._client


def _gmina(raw: str) -> str | None:
    match = GMINA_RE.search(raw)
    return text(match.group(1)) if match else None


def _label_city(label: str) -> str | None:
    match = LOCATION_RE.search(label)
    return text(match.group(1)) if match else None
