"""General-plan (POG) status from the public e-mapa directory.

``https://e-mapa.net/plan_ogolny`` lists every gmina that publishes a plan
ogólny through the e-mapa platform together with its stage:

* ``obowiazujacy`` - adopted and in force,
* ``opublikowane`` - adopted and published in the voivodeship journal,
* ``projekt`` - draft/project still in procedure.

The directory is one page, so a single cached fetch answers the POG status for
all gminas. It complements the national POG WMS (which only carries adopted
plans with spatial data) and the curated declared-source registry.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

EMAPA_POG_URL = "https://e-mapa.net/plan_ogolny"
CACHE_TTL_SECONDS = 7 * 86400
DEFAULT_TIMEOUT = 30.0

_STATUS_ROLE = {
    "obowiazujacy": ("binding", "uchwalony"),
    "opublikowane": ("binding", "opublikowany"),
    "projekt": ("project", "w opracowaniu"),
}

_ENTRY = re.compile(r"<a class='button ([^']+)' title='([^']*)' href='(\d{6})-([^']+)'>(.*?)</a>")
_TAG = re.compile(r"<[^>]+>")


@dataclass(frozen=True, slots=True)
class PogEntry:
    """One gmina entry from the e-mapa plan-ogólny directory."""

    teryt: str
    slug: str
    status: str
    title: str

    @property
    def role(self) -> str:
        return _STATUS_ROLE.get(self.status, ("project", "w opracowaniu"))[0]

    @property
    def status_text(self) -> str:
        return _STATUS_ROLE.get(self.status, ("project", "w opracowaniu"))[1]

    @property
    def url(self) -> str:
        return f"{EMAPA_POG_URL}/{self.teryt}-{self.slug}"

    @property
    def plan_key(self) -> str:
        return f"emapa-pog:{self.teryt}"


def default_cache_path() -> Path:
    return default_cache_dir() / "plans" / "emapa-pog.json"


def parse_directory(html: str) -> dict[str, PogEntry]:
    """Parse the directory page into ``teryt -> PogEntry``."""
    entries: dict[str, PogEntry] = {}
    for match in _ENTRY.finditer(html):
        classes, title, teryt, slug, label = match.groups()
        status = classes.split()[0]
        if status not in _STATUS_ROLE:
            continue
        clean_title = _TAG.sub(" ", label)
        clean_title = re.sub(r"\s+", " ", clean_title).strip() or title.strip()
        entries.setdefault(
            teryt,
            PogEntry(
                teryt=teryt,
                slug=slug,
                status=status,
                title=clean_title or f"Plan ogólny gminy {title.strip()}",
            ),
        )
    return entries


def _read_cache(path: Path, *, now: float) -> dict[str, PogEntry] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    fetched_at = float(payload.get("fetched_at") or 0)
    if fetched_at + CACHE_TTL_SECONDS <= now:
        return None
    raw = payload.get("entries")
    if not isinstance(raw, list):
        return None
    entries: dict[str, PogEntry] = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            entry = PogEntry(
                teryt=str(item["teryt"]),
                slug=str(item["slug"]),
                status=str(item["status"]),
                title=str(item["title"]),
            )
        except KeyError, TypeError:
            continue
        if entry.status in _STATUS_ROLE:
            entries[entry.teryt] = entry
    return entries


def _write_cache(path: Path, entries: dict[str, PogEntry], *, now: float) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "fetched_at": now,
                    "entries": [asdict(entry) for entry in entries.values()],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.replace(path)
    except OSError:
        logger.debug("could not persist the e-mapa POG directory", exc_info=True)


_lock = threading.Lock()
_memory: dict[str, PogEntry] | None = None


def reset_cache() -> None:
    """Forget the in-process directory (tests and forced refreshes)."""
    global _memory
    with _lock:
        _memory = None


def load_pog_directory(
    *,
    client: httpx.Client | None = None,
    cache_path: Path | None = None,
    refresh: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, PogEntry]:
    """Return the cached directory, fetching it once when stale."""
    global _memory
    path = Path(cache_path) if cache_path is not None else default_cache_path()
    now = time.time()
    with _lock:
        if not refresh and _memory is not None:
            return _memory
        cached = None if refresh else _read_cache(path, now=now)
        if cached is not None:
            _memory = cached
            return cached

        def fetch(http: httpx.Client) -> str:
            response = http.get(
                EMAPA_POG_URL,
                headers={"User-Agent": user_agent()},
                timeout=timeout,
            )
            response.raise_for_status()
            return response.text

        try:
            if client is not None:
                html = fetch(client)
            else:
                with httpx.Client(follow_redirects=True) as http:
                    html = fetch(http)
        except Exception as exc:
            logger.warning("e-mapa POG directory unavailable: %s", exc)
            return _memory or {}

        entries = parse_directory(html)
        if entries:
            _memory = entries
            _write_cache(path, entries, now=now)
        return entries
