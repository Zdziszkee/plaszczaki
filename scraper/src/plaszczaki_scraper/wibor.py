"""GPW Benchmark WIBOR fixings for the web analytics page.

GPW Benchmark resets plain HTTP clients on gpwbenchmark.pl from some egress
paths, so this goes through the scraper's stealth browser client (Patchright
Chromium via Scrapling), which the production container ships with browsers
installed.

Two sources feed the history:

* the delayed-data HTML table (current year, about 240 fixings);
* the yearly fixing PDFs listed on gpwbenchmark.pl/roczne -- daily fixings for
  2000-2005 (``FIXINGI_YYYY.pdf``) and monthly averages from 2006 on
  (``WIBID_WIBOR_Fixing_YYYY.pdf``). Chromium renders PDFs in its viewer, so
  the documents are fetched through the stealth session's request context,
  which shares the browser cookies and returns the raw bytes.

The parsed WIBOR 3M values are written as JSON into the shared cache
directory; the web macro payload merges them with Finwire's most recent
fixings (GPW delayed data lags the fixing day by about five business days,
Finwire carries the freshest ones).
"""

from __future__ import annotations

import calendar
import io
import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pdfplumber
from scrapling.fetchers import Fetcher

from plaszczaki_scraper.http import HttpClient
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

GPW_WIBOR_BASE_URL = "https://gpwbenchmark.pl"
GPW_WIBOR_URL = f"{GPW_WIBOR_BASE_URL}/dane-opoznione"
GPW_WIBOR_YEARLY_DIR = "/pub/BENCHMARK/files/WIBID_WIBOR/roczne/Fixing"
# Bankier embeds the full daily WIBOR 3M series in the page's chart data.
BANKIER_WIBOR_URL = (
    "https://www.bankier.pl/mieszkaniowe/stopy-procentowe/wibor?rateDate=&rateChartType=3m"
)
WIBOR_HISTORY_FILE = "wibor-history.json"

# FIXINGI_YYYY.pdf carries daily fixings, WIBID_WIBOR_Fixing_YYYY.pdf monthly
# averages; the split year is where GPW changed the archive format.
FIRST_ARCHIVE_YEAR = 2000
FIRST_MONTHLY_YEAR = 2006
# Position of WIBOR 3M among the 18 tenor values (WIBID ON..1Y, then WIBOR).
DEFAULT_WIBOR_3M_COLUMN = 11

POLISH_MONTHS = {
    "styczeń": 1,
    "luty": 2,
    "marzec": 3,
    "kwiecień": 4,
    "maj": 5,
    "czerwiec": 6,
    "lipiec": 7,
    "sierpień": 8,
    "wrzesień": 9,
    "październik": 10,
    "listopad": 11,
    "grudzień": 12,
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR_RE = re.compile(r"^\d{4}$")
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")
_BANKIER_SERIES_RE = re.compile(r"dane_nazwa\s*=\s*(\[.*?\]);", re.S)


def _cell_text(cell: str) -> str:
    text = _TAG_RE.sub(" ", cell).replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", text).strip()


def _parse_number(text: str) -> float | None:
    normalized = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if normalized in ("", "-", "\u2013"):
        return None
    try:
        value = float(normalized)
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def parse_wibor_delayed(html: str) -> list[tuple[str, float]]:
    """Extract (date, WIBOR 3M) fixings from the GPW delayed-data table.

    The tenor header row repeats ON/TN/2W/1M/3M/... twice (WIBID tenors, then
    WIBOR tenors), so the WIBOR 3M column is the second ``3M`` cell. Cells are
    kept positionally (including empties) so column indexes stay aligned.
    """
    rows = [[_cell_text(cell) for cell in _CELL_RE.findall(row)] for row in _ROW_RE.findall(html)]
    column: int | None = None
    for row in rows:
        threes = [index for index, cell in enumerate(row) if cell == "3M"]
        if len(threes) >= 2:
            column = threes[1]
            break
    if column is None:
        column = 13

    by_date: dict[str, float] = {}
    for row in rows:
        if not row or not _DATE_RE.match(row[0]) or column >= len(row):
            continue
        value = _parse_number(row[column])
        if value is not None:
            by_date[row[0]] = value
    return sorted(by_date.items())


def yearly_pdf_urls(now: datetime | None = None) -> list[str]:
    """Yearly fixing PDF URLs, oldest first, skipping the current year.

    The current year's archive is published after year end and the delayed
    HTML table already covers it.
    """
    year = (now or datetime.now(UTC)).year
    daily = [
        f"{GPW_WIBOR_BASE_URL}{GPW_WIBOR_YEARLY_DIR}/FIXINGI_{archive_year}.pdf"
        for archive_year in range(FIRST_ARCHIVE_YEAR, FIRST_MONTHLY_YEAR)
    ]
    monthly = [
        f"{GPW_WIBOR_BASE_URL}{GPW_WIBOR_YEARLY_DIR}/WIBID_WIBOR_Fixing_{archive_year}.pdf"
        for archive_year in range(FIRST_MONTHLY_YEAR, year)
    ]
    return daily + monthly


def _wibor_3m_column(tokens: list[str]) -> int | None:
    """Index of WIBOR 3M among the tenor tokens (the second ``3M``)."""
    threes = [index for index, token in enumerate(tokens) if token == "3M"]
    return threes[1] if len(threes) >= 2 else None


def _row_period(tokens: list[str]) -> tuple[str, int] | None:
    """Return (ISO period, first value index) for a daily or monthly PDF row."""
    if tokens and _DATE_RE.match(tokens[0]):
        return tokens[0], 1
    if len(tokens) >= 2 and _YEAR_RE.match(tokens[1]):
        month = POLISH_MONTHS.get(tokens[0].lower())
        if month is not None:
            year = int(tokens[1])
            last_day = calendar.monthrange(year, month)[1]
            return f"{year:04d}-{month:02d}-{last_day:02d}", 2
    return None


def parse_wibor_pdf_text(text: str) -> list[tuple[str, float]]:
    """Parse WIBOR 3M values out of the text layer of a GPW fixing PDF.

    Rows are ``YYYY-MM-DD value...`` in the daily archives or ``miesiąc rok
    value...`` in the monthly ones; monthly averages are anchored to the last
    day of their month so they can share the fixing series. The header repeats
    the tenors for WIBID and WIBOR, so WIBOR 3M is the column of the second
    ``3M`` token.
    """
    column: int | None = None
    by_period: dict[str, float] = {}
    for line in text.splitlines():
        tokens = line.split()
        if not tokens:
            continue
        header_column = _wibor_3m_column(tokens)
        if header_column is not None:
            column = header_column
            continue
        row = _row_period(tokens)
        if row is None:
            continue
        period, offset = row
        index = offset + (column if column is not None else DEFAULT_WIBOR_3M_COLUMN)
        if index >= len(tokens):
            continue
        value = _parse_number(tokens[index])
        if value is not None:
            by_period[period] = value
    return sorted(by_period.items())


def parse_wibor_pdf(data: bytes) -> list[tuple[str, float]]:
    """Extract WIBOR 3M points from a GPW yearly fixing PDF."""
    if not data:
        return []
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
    except Exception as exc:  # pdfminer raises several document-specific errors
        raise ValueError(f"cannot decode PDF: {exc}") from exc
    return parse_wibor_pdf_text(text)


def parse_bankier_wibor(html: str) -> list[tuple[str, float]]:
    """Extract the daily WIBOR 3M series embedded in Bankier's chart data.

    The page renders the chart from ``dane_nazwa = [{"x": <epoch ms>, "y":
    <percent>}, ...]`` in an inline script; ``rateChartType=3m`` selects the
    WIBOR 3M series, which reaches back to 2001. The script first initializes
    ``dane_nazwa=[]``, so the longest parsed assignment wins.
    """
    rows: list[object] = []
    for match in _BANKIER_SERIES_RE.finditer(html):
        try:
            candidate = json.loads(match.group(1))
        except ValueError:
            continue
        if isinstance(candidate, list) and len(candidate) > len(rows):
            rows = candidate
    by_date: dict[str, float] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        stamp = row.get("x")
        value = row.get("y")
        if not isinstance(stamp, (int, float)) or not isinstance(value, (int, float)):
            continue
        # Bankier stamps local midnight; +12 h lands mid-day local for both
        # CET and CEST, so the UTC date is the fixing date without tzdata.
        local = datetime.fromtimestamp((stamp + 12 * 60 * 60 * 1000) / 1000, UTC)
        by_date[local.date().isoformat()] = float(value)
    return sorted(by_date.items())


def merge_wibor_points(
    html_points: list[tuple[str, float]],
    pdf_points: list[tuple[str, float]],
    bankier_points: list[tuple[str, float]] | None = None,
) -> list[tuple[str, float]]:
    """Merge by date: PDFs first, then Bankier daily, then the delayed HTML.

    Bankier's daily series is denser than the yearly PDFs' monthly averages
    (and fills the scanned 2021-2022 gap), while the delayed HTML table is the
    freshest official fixing.
    """
    by_date = dict(pdf_points)
    by_date.update(bankier_points or [])
    by_date.update(html_points)
    return sorted(by_date.items())


def wibor_history_path() -> Path:
    return default_cache_dir() / WIBOR_HISTORY_FILE


def fetch_wibor_history(client: HttpClient) -> list[tuple[str, float]]:
    response = client.get(GPW_WIBOR_URL)
    status = getattr(response, "status", None)
    if status != 200:
        raise ValueError(f"GPW WIBOR page returned HTTP {status}")
    body = response.body
    html = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
    points = parse_wibor_delayed(html)
    if not points:
        raise ValueError("no WIBOR 3M fixings parsed from GPW delayed data page")
    return points


def fetch_bankier_wibor(client: HttpClient) -> list[tuple[str, float]]:
    """Daily WIBOR 3M history from Bankier; raises when the page has no series.

    Bankier does not need the stealth browser, and the browser-rendered variant
    of the page drops the inline chart data, so this always uses plain HTTP
    (still gated by robots.txt and the shared host rate limiter).
    """
    if not client.robots.can_fetch(BANKIER_WIBOR_URL):
        raise ValueError(f"robots.txt disallows {BANKIER_WIBOR_URL}")
    client.limiter.wait(BANKIER_WIBOR_URL, rps=client.rps)
    response = Fetcher.get(
        BANKIER_WIBOR_URL,
        headers=client.headers,
        timeout=client.timeout,
        retries=0,
        follow_redirects=True,
        stealthy_headers=False,
    )
    status = getattr(response, "status", None)
    if status != 200:
        raise ValueError(f"Bankier WIBOR page returned HTTP {status}")
    body = response.body
    html = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
    points = parse_bankier_wibor(html)
    if not points:
        raise ValueError("no WIBOR 3M series embedded in the Bankier page")
    return points


def _fetch_pdf_bytes(client: HttpClient, url: str) -> bytes:
    """Download a PDF through the client's stealth browser session.

    Chromium renders PDFs in a viewer, so ``HttpClient.get`` would return the
    viewer HTML instead of the document. The browser context's request API
    shares the session cookies (GPW resets clients without them) while handing
    back the raw response body. The plain HTTP mode is kept for tests and
    clients that return the document directly.
    """
    if not client.robots.can_fetch(url):
        raise ValueError(f"robots.txt disallows {url}")

    if client.fetch_mode == "stealth":
        context = _stealth_context(client)
        if context is not None:
            client.limiter.wait(url, rps=client.rps)
            response = context.request.get(url)
            status = int(response.status or 0)
            body = bytes(response.body())
            if status != 200:
                raise ValueError(f"HTTP {status} for {url}")
            if not body.startswith(b"%PDF"):
                raise ValueError(f"response for {url} is not a PDF")
            return body

    response = client.get(url)
    status = int(getattr(response, "status", 0) or 0)
    body = getattr(response, "body", b"")
    if isinstance(body, str):
        body = body.encode("latin-1")
    body = bytes(body or b"")
    if status != 200:
        raise ValueError(f"HTTP {status} for {url}")
    if not body.startswith(b"%PDF"):
        raise ValueError(f"response for {url} is not a PDF")
    return body


def _stealth_context(client: HttpClient) -> Any:
    session = client._stealth_session()
    return session.context


def fetch_wibor_pdf_history(client: HttpClient) -> list[tuple[str, float]]:
    """Download and parse the yearly fixing PDFs; each document is best-effort."""
    points: list[tuple[str, float]] = []
    for url in yearly_pdf_urls():
        try:
            document = _fetch_pdf_bytes(client, url)
            parsed = parse_wibor_pdf(document)
        except Exception as exc:
            logger.warning("cannot read WIBOR PDF %s: %s", url, exc)
            continue
        if not parsed:
            logger.warning("no WIBOR 3M rows in %s", url)
            continue
        logger.info("WIBOR PDF %s: %d points", url.rsplit("/", 1)[-1], len(parsed))
        points.extend(parsed)
    return points


def write_wibor_history(points: list[tuple[str, float]], path: Path | None = None) -> Path:
    target = path or wibor_history_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updatedAt": datetime.now(UTC).isoformat(),
        "source": GPW_WIBOR_URL,
        "points": [{"period": period, "value": value} for period, value in points],
    }
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return target


def run_wibor_history(client: HttpClient | None = None) -> Path:
    own_client = client is None
    http = client or HttpClient(rps=0.5, fetch_mode="stealth", browser_wait_ms=3000)
    try:
        html_points = fetch_wibor_history(http)
        pdf_points = fetch_wibor_pdf_history(http)
        try:
            bankier_points = fetch_bankier_wibor(http)
        except Exception as exc:  # one source must not block the others
            logger.warning("cannot read Bankier WIBOR history: %s", exc)
            bankier_points = []
        points = merge_wibor_points(html_points, pdf_points, bankier_points)
    finally:
        if own_client:
            http.close()
    path = write_wibor_history(points)
    logger.info("wrote %d WIBOR fixings to %s", len(points), path)
    return path
