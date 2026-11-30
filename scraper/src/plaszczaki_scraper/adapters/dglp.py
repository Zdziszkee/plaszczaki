"""DGLP (Lasy Państwowe) art. 40a sale lists.

The DGLP publication index links yearly pages, which in turn link one PDF
*wykaz* per RDLP/nadleśnictwo.  Only the Katowice and Kraków regional
directorates can hold Małopolskie/Śląskie property, so the adapter filters to
those, downloads every current wykaz and parses the property table.

Two table layouts occur in the published documents: four columns, and the same
four columns behind an ``Lp.`` ordinal.  Both name the same fields, so the
parser locates the columns from the header row instead of assuming an offset.
Scanned documents (no text layer) are logged and skipped rather than guessed.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from lxml import html as lxml_html

from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.adapters.common import street_name, text
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing, PropertyType
from plaszczaki_scraper.normalize import normalize_text, parse_area
from plaszczaki_scraper.pdf import PdfError, extract_pdf, fetch_pdf

logger = logging.getLogger(__name__)

SITE_ROOT = "https://www.gov.pl"
INDEX_PATH = "/web/dglp/nieruchomosci-przeznaczone-do-sprzedazy"
WARSAW = ZoneInfo("Europe/Warsaw")
MAX_PDFS = 80
# A wykaz stays valid for two years, so the current and previous year pages are
# both in scope; older lists only repeat already-expired announcements.
YEAR_PAGE_RE = re.compile(r"^rok\s+(\d{4})$", re.IGNORECASE)
PUBLISHED_RE = re.compile(
    r"opublikowano\s+w\s+dniu\s+(\d{1,2})\s+([a-ząćęłńóśźż]+)\s+(\d{4})",
    re.IGNORECASE,
)
PDF_DATE_RE = re.compile(
    r"(?:Warszawa,\s*dnia|dnia)\s+(\d{1,2})\s+([a-ząćęłńóśźż]+)\s+(\d{4})",
    re.IGNORECASE,
)
POSTAL_RE = re.compile(r"\b(\d{2})-(\d{3})\b")
PLOT_RE = re.compile(r"^\d[\d/]*[A-Za-z]?$")
KW_RE = re.compile(r"^[A-ZĄĆĘŁŃÓŚŻŹ]{2}\d?[A-Z]?/\d{4,}/\d+$")
PLOT_LINE_RE = re.compile(r"^[\d\s\u00a0]+$")
STREET_PREFIX_RE = re.compile(r"^(?:ul|al|os|pl|rondo)\.?\s+", re.IGNORECASE)
MONTHS = {
    "stycznia": 1,
    "lutego": 2,
    "marca": 3,
    "kwietnia": 4,
    "maja": 5,
    "czerwca": 6,
    "lipca": 7,
    "sierpnia": 8,
    "wrzesnia": 9,
    "września": 9,
    "pazdziernika": 10,
    "października": 10,
    "listopada": 11,
    "grudnia": 12,
}
REGIONAL_DIRECTORATES = (("rdlp katowice", "Katowice"), ("rdlp krakow", "Kraków"))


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
        self.stats: dict[str, int] = {
            "year_pages": 0,
            "pdfs": 0,
            "skipped_scanned": 0,
            "skipped_region": 0,
            "unparsed": 0,
            "failed": 0,
            "listings": 0,
        }

    def with_page(self, query: Query, page: int) -> Query:
        # Every year page is followed from the index; the query itself is one page.
        return replace(query, page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        document = lxml_html.fromstring(html)
        current_year = datetime.now(WARSAW).year
        year_urls: list[str] = []
        for anchor in document.xpath("//a[@href]"):
            label = text(anchor) or ""
            match = YEAR_PAGE_RE.fullmatch(" ".join(label.split()))
            if match is None or int(match.group(1)) < current_year - 1:
                continue
            absolute = urljoin(query.url, anchor.get("href"))
            if absolute not in year_urls:
                year_urls.append(absolute)

        self.stats = {
            "year_pages": 0,
            "pdfs": 0,
            "skipped_scanned": 0,
            "skipped_region": 0,
            "unparsed": 0,
            "failed": 0,
            "listings": 0,
        }
        attachments: list[tuple[str, str, str]] = []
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
                lowered = normalize_text(label)
                if "wykaz" not in lowered:
                    continue
                directorate = next(
                    (name for marker, name in REGIONAL_DIRECTORATES if marker in lowered),
                    None,
                )
                if directorate is None:
                    continue
                absolute = urljoin(year_url, anchor.get("href"))
                if absolute in seen:
                    continue
                seen.add(absolute)
                attachments.append((absolute, label, directorate))
                if len(attachments) >= MAX_PDFS:
                    break
            if len(attachments) >= MAX_PDFS:
                break

        items: list[Listing] = []
        for url, label, rdlp in attachments:
            try:
                document_pdf = extract_pdf(fetch_pdf(self._http(), url, cache_dir=self.cache_dir))
            except PdfError as exc:
                self.stats["failed"] += 1
                logger.warning("dglp: cannot read %s: %s", url, exc)
                continue
            self.stats["pdfs"] += 1
            if document_pdf.needs_ocr:
                self.stats["skipped_scanned"] += 1
                logger.warning(
                    "dglp: %s has no text layer (%s chars/page); skipping scanned PDF",
                    url,
                    round(document_pdf.chars_per_page, 1),
                )
                continue
            rows, candidates = self._listings(url, label, rdlp, document_pdf)
            if rows:
                items.extend(rows)
            elif candidates == 0:
                self.stats["unparsed"] += 1
                logger.warning("dglp: no property rows found in %s", url)

        self.stats["listings"] = len(items)
        return SearchPage(items=items, current_page=1, total_pages=1, total_items=len(items))

    def _listings(
        self,
        url: str,
        label: str,
        rdlp: str,
        document: Any,
    ) -> tuple[list[Listing], int]:
        published_at = _published_at(label) or _published_at(document.text)
        listings: list[Listing] = []
        candidates = 0
        for page in document.pages:
            for table_index, rows in enumerate(page.tables):
                offset = _layout_offset(rows)
                if offset is None:
                    continue
                for row_index, row in enumerate(rows[1:]):
                    if len(row) < offset + 4 or not all(
                        _lines(row[offset + index]) for index in (0, 1, 2)
                    ):
                        continue
                    candidates += 1
                    listing = self._row(
                        row,
                        offset=offset,
                        url=url,
                        label=label,
                        rdlp=rdlp,
                        published_at=published_at,
                        row_key=f"{table_index}:{row_index}",
                    )
                    if listing is not None:
                        listings.append(listing)
        return listings, candidates

    def _row(
        self,
        row: list[str | None],
        *,
        offset: int,
        url: str,
        label: str,
        rdlp: str,
        published_at: int | None,
        row_key: str,
    ) -> Listing | None:
        if len(row) < offset + 4:
            return None
        a_lines = _lines(row[offset])
        b_lines = _lines(row[offset + 1])
        c_lines = _lines(row[offset + 2])
        description = text(row[offset + 3])
        if not a_lines or not b_lines or not c_lines:
            return None
        if "nadles" in normalize_text(a_lines[0]):
            return None  # repeated header on a continued page

        nadlesnictwo = a_lines[0].strip(" ,")
        obreb_lesny = a_lines[1] if len(a_lines) > 1 else None
        oddzial = a_lines[2] if len(a_lines) > 2 else None
        obreb_ewidencyjny = b_lines[0]
        gmina = b_lines[1] if len(b_lines) > 1 else None
        postal, city, street, address_line = _address_parts(b_lines[2:])
        city = city or gmina or obreb_ewidencyjny
        plot, kw, area = _plot_kw_area(c_lines)
        kind = _property_type(description or "", label)
        area_m2 = None
        land_area_m2 = area
        if kind == "plot":
            area_m2, land_area_m2 = None, area
        region = self._region(rdlp, postal, city, gmina)
        if region is None:
            self.stats["skipped_region"] += 1
            return None

        digest = hashlib.sha256(
            "|".join(
                part or "" for part in (rdlp, nadlesnictwo, obreb_lesny, oddzial, plot, kw, row_key)
            ).encode(),
        ).hexdigest()[:20]
        address = _address_text(city, street, address_line)
        return Listing(
            source_id=self.source_id,
            external_id=digest,
            url=url,
            title=f"Lasy Państwowe - {nadlesnictwo}, {city}",
            description=description,
            offer_type="sale",
            property_type=kind,
            market="secondary",
            price_kind="call",
            area_m2=area_m2,
            land_area_m2=land_area_m2,
            voivodeship=region,
            city=city,
            street=street_name(street) if street else None,
            address_text=address,
            lat=None,
            lng=None,
            geo_source=None,
            seller_type="government",
            seller_name=f"Lasy Państwowe - RDLP {rdlp}",
            published_at=published_at,
            extra={
                "dglp": {
                    "rdlp": rdlp,
                    "nadlesnictwo": nadlesnictwo,
                    "obreb_lesny": obreb_lesny,
                    "oddzial": oddzial,
                    "obreb_ewidencyjny": obreb_ewidencyjny,
                    "gmina": gmina,
                    "plot": plot,
                    "kw": kw,
                    "attachment": url,
                }
            },
        )

    def _region(
        self,
        rdlp: str,
        postal: str | None,
        city: str | None,
        gmina: str | None,
    ) -> str | None:
        for candidate in (city, gmina):
            region = self.regions.match_city(candidate)
            if region is not None:
                return region
        postal_region = _postal_region(postal)
        if postal_region is not None:
            return postal_region if postal_region in {"malopolskie", "slaskie"} else None
        if "katowice" in normalize_text(rdlp):
            return "slaskie"
        if "krakow" in normalize_text(rdlp):
            return "malopolskie"
        return None

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        # Everything comes from the wykaz PDF parsed during discovery.
        return summary

    def _http(self) -> Any:
        if self._client is None:
            from plaszczaki_scraper.http import HttpClient, user_agent

            self._client = HttpClient(rps=0.3, ua=user_agent())
        return self._client


def _html(response: Any) -> str:
    body = getattr(response, "body", b"") or b""
    return body.decode("utf-8", "ignore") if isinstance(body, bytes) else str(body)


def _lines(value: str | None) -> list[str]:
    return [line.strip() for line in (value or "").splitlines() if line.strip()]


def _layout_offset(rows: list[list[str | None]]) -> int | None:
    """Return the index of the first property column, or None for a non-table."""
    if not rows:
        return None
    header = [normalize_text(cell or "") for cell in rows[0]]
    if not header:
        return None
    offset = 1 if header[0].startswith("lp") else 0
    if len(header) < offset + 4:
        return None
    if "rodzaj" not in header[offset + 3]:
        return None
    return offset


def _address_parts(lines: list[str]) -> tuple[str | None, str | None, str | None, str | None]:
    """Split the address column into postal code, city, street and bare line."""
    postal: str | None = None
    city: str | None = None
    street: str | None = None
    address_line: str | None = None
    for line in lines:
        match = POSTAL_RE.search(line)
        if match is not None:
            postal = match.group(0)
            remainder = text(line[: match.start()] + " " + line[match.end() :])
            if remainder:
                city = remainder
            continue
        if STREET_PREFIX_RE.match(line):
            street = line
            continue
        if address_line is None:
            address_line = line
    if city is None and address_line is not None:
        match = re.match(r"^([A-ZŻŹĆĄŚĘŁÓŃ][\wąćęłńóśźż.\- ]+?)(?:\s+\d+[A-Za-z]?)?$", address_line)
        if match is not None:
            city = text(match.group(1))
    return postal, city, street, address_line


def _plot_kw_area(lines: list[str]) -> tuple[str | None, str | None, float | None]:
    plot: str | None = None
    kw: str | None = None
    area: float | None = None
    for line in lines:
        if kw is None and KW_RE.match(line):
            kw = line
            continue
        if plot is None and PLOT_RE.match(line):
            plot = line
            continue
        if PLOT_LINE_RE.fullmatch(line):
            area = parse_area(line)
    return plot, kw, area


def _address_text(city: str | None, street: str | None, address_line: str | None) -> str | None:
    if street is not None and city is not None:
        return f"{street}, {city}"
    if address_line is not None:
        return address_line
    return city


def _property_type(description: str, label: str) -> PropertyType:
    lowered = normalize_text(f"{description} {label}")
    if "lokal mieszkalny" in lowered:
        return "flat"
    if "budynek mieszkalny" in lowered:
        return "house"
    if any(marker in lowered for marker in ("hala", "produkcyjn", "uslugow", "biurow", "komercyj")):
        return "commercial"
    if any(marker in lowered for marker in ("dzialka", "grunt", "nieruchomosc gruntowa")):
        return "plot"
    if "mieszkan" in lowered:
        return "flat"
    return "other"


def _postal_region(postal: str | None) -> str | None:
    """Map a Polish postal code to a voivodeship id.

    Postal codes are not administrative boundaries, but the ranges are stable
    enough to filter the DGLP documents: 34-1xx/2xx is Wadowice/Sucha (małopolskie)
    while 34-3xx+ is the Żywiec area (śląskie).
    """
    if postal is None or POSTAL_RE.fullmatch(postal) is None:
        return None
    prefix = int(postal[:2])
    suffix = int(postal[3:])
    if 30 <= prefix <= 33 or (prefix == 34 and suffix < 300):
        return "malopolskie"
    if prefix == 34:
        return "slaskie"
    if 40 <= prefix <= 44:
        return "slaskie"
    if 45 <= prefix <= 49:
        return "opolskie"
    if 35 <= prefix <= 39:
        return "podkarpackie"
    if 25 <= prefix <= 28:
        return "swietokrzyskie"
    return None


def _published_at(value: str) -> int | None:
    text_value = " ".join(value.split())
    match = PUBLISHED_RE.search(text_value) or PDF_DATE_RE.search(text_value)
    if match is None:
        return None
    day, month_name, year = match.groups()
    month = MONTHS.get(month_name.lower())
    if month is None:
        return None
    try:
        parsed = datetime(int(year), month, int(day), tzinfo=WARSAW)
    except ValueError:
        return None
    return int(parsed.timestamp() * 1000)
