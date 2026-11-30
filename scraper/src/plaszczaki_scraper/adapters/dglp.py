"""DGLP (Lasy Państwowe) art. 40a sale lists.

The DGLP publication index links yearly pages, which in turn link one PDF
*wykaz* per RDLP/nadleśnictwo.  Only the Katowice and Kraków regional
directorates can hold Małopolskie/Śląskie property, so the adapter filters to
those and parses the address, area and price out of each PDF's text layer.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from lxml import html as lxml_html

from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.adapters.common import (
    find_city,
    find_price,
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

SITE_ROOT = "https://www.gov.pl"
INDEX_PATH = "/web/dglp/nieruchomosci-przeznaczone-do-sprzedazy"
REGIONAL_DIRECTORATES = ("rdlp katowice", "rdlp krakow", "rdlp kraków")
MAX_PDFS = 60
AREA_M2_RE = re.compile(r"(\d[\d\s\u00a0.,]*)\s*m\s*2\b", re.I)
AREA_HA_RE = re.compile(r"(\d[\d\s\u00a0.,]*)\s*ha\b", re.I)
GMINA_RE = re.compile(r"\bgmina\s+([A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż-]+)", re.I)


class DglpAdapter(HtmlSourceAdapter):
    id = "dglp"
    site_root = SITE_ROOT
    specs = (QuerySpec("wykazy", INDEX_PATH, "sale", "plot"),)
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
        self.stats = {"year_pages": 0, "pdfs": 0, "failed": 0, "listings": 0}

    def with_page(self, query: Query, page: int) -> Query:
        return replace(query, page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        document = lxml_html.fromstring(html)
        year_urls: list[str] = []
        for anchor in document.xpath("//a[@href]"):
            label = text(anchor) or ""
            if not label.lower().startswith("rok "):
                continue
            absolute = urljoin(query.url, anchor.get("href"))
            if absolute not in year_urls:
                year_urls.append(absolute)

        self.stats = {"year_pages": 0, "pdfs": 0, "failed": 0, "listings": 0}
        attachments: list[tuple[str, str]] = []
        seen: set[str] = set()
        for year_url in year_urls:
            try:
                year_html = _html(self._http().get(year_url))
            except Exception as exc:  # a missing year page must not fail the run
                logger.warning("dglp: cannot read %s: %s", year_url, exc)
                continue
            self.stats["year_pages"] += 1
            year_tree = lxml_html.fromstring(year_html)
            for anchor in year_tree.xpath("//a[@href]"):
                label = text(anchor) or ""
                lowered = label.lower()
                if "wykaz" not in lowered:
                    continue
                if not any(name in lowered for name in REGIONAL_DIRECTORATES):
                    continue
                absolute = urljoin(year_url, anchor.get("href"))
                if absolute in seen:
                    continue
                seen.add(absolute)
                attachments.append((absolute, label))
                if len(attachments) >= MAX_PDFS:
                    break
            if len(attachments) >= MAX_PDFS:
                break

        items: list[Listing] = []
        for url, label in attachments:
            try:
                document_pdf = extract_pdf(fetch_pdf(self._http(), url, cache_dir=self.cache_dir))
            except PdfError as exc:
                self.stats["failed"] += 1
                logger.warning("dglp: cannot read %s: %s", url, exc)
                continue
            self.stats["pdfs"] += 1
            rows = self._rows(url, label, document_pdf, query)
            if rows:
                items.extend(rows)
            else:
                listing = self._listing(url, label, document_pdf.text, query)
                if listing is not None:
                    items.append(listing)
        self.stats["listings"] = len(items)
        return SearchPage(items=items, current_page=1, total_pages=1, total_items=len(items))

    def _rows(self, url: str, label: str, document: Any, query: Query) -> list[Listing]:
        """Parse one listing per numeric table row (Lp., gmina, area, type)."""
        listings: list[Listing] = []
        body = document.text
        address = find_street(body)
        voivodeship = find_voivodeship(body, self.regions)
        for page in document.pages:
            for table in page.tables:
                for row in table:
                    if len(row) < 5 or not re.fullmatch(r"\d+", (row[0] or "").strip()):
                        continue
                    city = _place(row[2])
                    area_raw = _last_number(row[3])
                    kind_text = row[4] or ""
                    kind: PropertyType = "plot"
                    if "budynek mieszkalny" in kind_text.lower():
                        kind = "house"
                    elif "budynek" in kind_text.lower():
                        kind = "commercial"
                    area = parse_area(area_raw) if area_raw else None
                    digest = hashlib.sha256(
                        f"{url}|{row[0]}|{city}|{area_raw}".encode(),
                    ).hexdigest()[:16]
                    row_text = " ".join(str(cell) for cell in row if cell)
                    listings.append(
                        Listing(
                            source_id=self.source_id,
                            external_id=digest,
                            url=url,
                            title=f"{label} - {city}" if city else label,
                            description=row_text[:2000],
                            offer_type="sale",
                            property_type=kind,
                            market="secondary",
                            price_kind="call",
                            price_pln=find_price(row_text),
                            area_m2=area if kind in {"house", "commercial"} else None,
                            land_area_m2=area if kind == "plot" else None,
                            voivodeship=voivodeship,
                            city=city,
                            street=street_name(address),
                            address_text=address or city,
                            seller_type="government",
                            seller_name="Lasy Państwowe",
                            extra={"dglp": {"attachment": url, "row": list(row)}},
                        ),
                    )
        return listings

    def _listing(self, url: str, label: str, body: str, query: Query) -> Listing | None:
        combined = f"{label} {body}"
        street_full = find_street(combined)
        city = _gmina(body) or find_city(body, self.regions) or find_city(label, self.regions)
        voivodeship = find_voivodeship(combined, self.regions)
        if street_full is None and city is None and voivodeship is None:
            return None
        kind: PropertyType = "plot"
        lowered = combined.lower()
        if "budynek mieszkalny" in lowered or "budynku mieszkalnego" in lowered:
            kind = "house"
        elif "budynek usługowy" in lowered or "budynek uslugowy" in lowered:
            kind = "commercial"
        area_m2 = None
        land_area_m2 = None
        if kind in {"house", "commercial"}:
            match = AREA_M2_RE.search(body)
            if match:
                area_m2 = parse_area(match.group(1))
        match = AREA_HA_RE.search(body)
        if match:
            land = parse_area(match.group(1))
            if land is not None:
                land_area_m2 = land * 10_000 if land < 100 else land
        if land_area_m2 is None and kind == "plot":
            match = AREA_M2_RE.search(body)
            if match:
                land_area_m2 = parse_area(match.group(1))
        digest = hashlib.sha256(url.encode()).hexdigest()[:16]
        return Listing(
            source_id=self.source_id,
            external_id=digest,
            url=url,
            title=label or "Wykaz nieruchomości Lasy Państwowe",
            description=" ".join(body.split())[:2000] or label,
            offer_type="sale",
            property_type=kind,
            market="secondary",
            price_kind="call",
            price_pln=find_price(body),
            area_m2=area_m2,
            land_area_m2=land_area_m2,
            voivodeship=voivodeship,
            city=city,
            street=street_name(street_full),
            address_text=label or None,
            seller_type="government",
            seller_name="Lasy Państwowe",
            extra={"dglp": {"attachment": url, "label": label, "region": query.region}},
        )

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        return summary

    def _http(self) -> Any:
        if self._client is None:
            from plaszczaki_scraper.http import HttpClient, user_agent

            self._client = HttpClient(rps=0.3, ua=user_agent())
        return self._client


def _html(response: Any) -> str:
    body = getattr(response, "body", b"") or b""
    return body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)


def _gmina(raw: str) -> str | None:
    match = GMINA_RE.search(raw)
    return text(match.group(1)) if match else None


def _place(cell: str | None) -> str | None:
    raw = text(cell)
    if not raw:
        return None
    first = raw.split()[0].strip(" ,.")
    if first.lower() in {"gmina", "numer", "nazwa", "obręb", "obręb"}:
        return None
    return first or None


def _last_number(value: str | None) -> str | None:
    if not value:
        return None
    matches = re.findall(r"\d[\d\s]*", value)
    return matches[-1].strip() if matches else None
