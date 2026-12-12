"""GPW Benchmark WIBOR delayed fixings for the web analytics page.

GPW Benchmark resets plain HTTP clients on gpwbenchmark.pl from some egress
paths, so this goes through the scraper's stealth browser client (Patchright
Chromium via Scrapling), which the production container ships with browsers
installed. The parsed WIBOR 3M fixings are written as JSON into the shared
cache directory; the web macro payload merges them with Finwire's most
recent fixings (GPW delayed data lags the fixing day by about five business
days, Finwire carries the freshest ones).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from pathlib import Path

from plaszczaki_scraper.http import HttpClient
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

GPW_WIBOR_URL = "https://gpwbenchmark.pl/dane-opoznione"
WIBOR_HISTORY_FILE = "wibor-history.json"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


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
        points = fetch_wibor_history(http)
    finally:
        if own_client:
            http.close()
    path = write_wibor_history(points)
    logger.info("wrote %d WIBOR fixings to %s", len(points), path)
    return path
