"""NBP reference rate archive for the web analytics page.

nbp.pl sits behind Incapsula and answers plain HTTP clients with a JS
challenge, so the archive is fetched through the scraper's stealth browser
client (Patchright Chromium via Scrapling), like the GPW WIBOR fixings. The
parsed rate-change points are written as JSON into the shared cache directory;
the web macro payload merges them with Finwire's ten-year series.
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

NBP_RATES_URL = "https://nbp.pl/podstawowe-stopy-procentowe-archiwum/"
NBP_RATES_FILE = "nbp-rates.json"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _cell_text(cell: str) -> str:
    text = _TAG_RE.sub(" ", cell).replace("&nbsp;", " ")
    return re.sub(r"\s+", " ", text).strip()


def _parse_number(text: str) -> float | None:
    normalized = text.replace("\u00a0", "").replace(" ", "").replace(",", ".")
    if normalized in ("", "-", "\u2013", "*"):
        return None
    try:
        value = float(normalized)
    except ValueError:
        return None
    return value if value == value else None


def parse_nbp_rates(html: str) -> list[tuple[str, float]]:
    """Extract (effective date, reference rate) pairs from the archive table.

    The table has one row per rate change with the effective date in the first
    cell and the reference rate in the second; year separator rows are skipped.
    """
    points: dict[str, float] = {}
    for row in _ROW_RE.findall(html):
        cells = [_cell_text(cell) for cell in _CELL_RE.findall(row)]
        if len(cells) < 2 or not _DATE_RE.match(cells[0]):
            continue
        value = _parse_number(cells[1])
        if value is not None:
            points[cells[0]] = value
    return sorted(points.items())


def nbp_rates_path() -> Path:
    return default_cache_dir() / NBP_RATES_FILE


def fetch_nbp_rates(client: HttpClient) -> list[tuple[str, float]]:
    response = client.get(NBP_RATES_URL)
    status = getattr(response, "status", None)
    if status != 200:
        raise ValueError(f"NBP rates archive returned HTTP {status}")
    body = response.body
    html = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body)
    points = parse_nbp_rates(html)
    if not points:
        raise ValueError("no reference rate points parsed from the NBP archive")
    return points


def write_nbp_rates(points: list[tuple[str, float]], path: Path | None = None) -> Path:
    target = path or nbp_rates_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "updatedAt": datetime.now(UTC).isoformat(),
        "source": NBP_RATES_URL,
        "points": [{"period": period, "value": value} for period, value in points],
    }
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
    return target


def run_nbp_rates(client: HttpClient | None = None) -> Path:
    own_client = client is None
    http = client or HttpClient(rps=0.5, fetch_mode="stealth", browser_wait_ms=3000)
    try:
        points = fetch_nbp_rates(http)
    finally:
        if own_client:
            http.close()
    path = write_nbp_rates(points)
    logger.info("wrote %d NBP rate points to %s", len(points), path)
    return path
