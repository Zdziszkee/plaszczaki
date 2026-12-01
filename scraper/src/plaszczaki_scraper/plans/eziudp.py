"""Client for the national EZiUDP registry API.

The API lists every spatial data set a gmina has published, including the three
plan families the resolver needs: MPZP, POG and SUiKZP. One request returns one
page for one voivodeship and one set name; the caller walks the pages until the
API returns fewer rows than the requested page size.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

BASE_URL = "https://integracja.gugik.gov.pl/eziudp/api.php"
USER_AGENT = "plaszczaki-scraper/0.1 (+https://github.com/zdziszkee/plaszczaki)"
DEFAULT_PAGE_SIZE = 1000
DEFAULT_TIMEOUT_SECONDS = 60.0
DEFAULT_RPS = 1.0
MAX_PAGES = 25

# Full registry names, matched by their trailing marker. The API's ``zbior``
# filter is fuzzy (a POG query can return a BDOT500 row), so callers must keep
# only entries whose name actually carries the requested marker.
PLAN_SETS: dict[str, str] = {
    "mpzp": (
        "Zbiór danych przestrzennych dla miejscowych planów zagospodarowania przestrzennego (MPZP)"
    ),
    "pog": "Zbiór danych przestrzennych dla planu ogólnego gminy (POG)",
    "suikzp": (
        "Zbiór danych przestrzennych dla studium uwarunkowań i kierunków "
        "zagospodarowania przestrzennego (SUiKZP)"
    ),
}

PLAN_KIND_MARKERS: dict[str, str] = {
    "(MPZP)": "mpzp",
    "(POG)": "pog",
    "(SUiKZP)": "suikzp",
}

SERVICE_BUCKETS: tuple[str, ...] = (
    "wyszukiwania",
    "przegladania",
    "pobierania",
    "przeksztalcania",
    "uruchamiania",
)


def kind_from_zbior(zbior: str) -> str | None:
    """Map a registry set name to a plan kind, or ``None`` for other data sets."""
    for marker, kind in PLAN_KIND_MARKERS.items():
        if marker in zbior:
            return kind
    return None


def _text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    return str(value).strip() if value is not None else ""


def _optional_text(payload: Mapping[str, Any], key: str) -> str | None:
    value = _text(payload, key)
    return value or None


def _text_list(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = payload.get(key)
    if not isinstance(value, list):
        return ()
    items = (str(item).strip() for item in value if item is not None)
    return tuple(item for item in items if item)


@dataclass(frozen=True, slots=True)
class EziudpEntry:
    """One spatial data set record from the registry."""

    numer: str
    idiip: str
    teryt: str
    zbior: str
    organ: str
    jednostka: str
    regon: str
    obszar: str
    kody: tuple[str, ...]
    tematy: tuple[str, ...]
    data_zgloszenia: str | None
    data_dodania: str | None
    uslugi: dict[str, tuple[str, ...]]

    @property
    def kind(self) -> str | None:
        return kind_from_zbior(self.zbior)

    @property
    def gmina_teryt(self) -> str:
        return self.teryt.split("_", 1)[0]


@dataclass(frozen=True, slots=True)
class EziudpPage:
    """One page of registry entries plus the API's own counters."""

    metadata: dict[str, int]
    data: tuple[EziudpEntry, ...]


def parse_services(raw: Any) -> dict[str, tuple[str, ...]]:
    """Return every service bucket, keeping empty buckets for predictable shape."""
    if not isinstance(raw, Mapping):
        return {bucket: () for bucket in SERVICE_BUCKETS}
    return {bucket: _text_list(raw, bucket) for bucket in SERVICE_BUCKETS}


def parse_entry(payload: Mapping[str, Any]) -> EziudpEntry:
    """Parse one raw ``data`` object into an immutable entry."""
    return EziudpEntry(
        numer=_text(payload, "numer"),
        idiip=_text(payload, "idiip"),
        teryt=_text(payload, "teryt"),
        zbior=_text(payload, "zbior"),
        organ=_text(payload, "organ"),
        jednostka=_text(payload, "jednostka"),
        regon=_text(payload, "regon"),
        obszar=_text(payload, "obszar"),
        kody=_text_list(payload, "kody"),
        tematy=_text_list(payload, "tematy"),
        data_zgloszenia=_optional_text(payload, "data_zgloszenia"),
        data_dodania=_optional_text(payload, "data_dodania"),
        uslugi=parse_services(payload.get("uslugi")),
    )


def _parse_metadata(raw: Any) -> dict[str, int]:
    if not isinstance(raw, Mapping):
        return {}
    return {
        str(key): value
        for key, value in raw.items()
        if isinstance(value, int) and not isinstance(value, bool)
    }


class EziudpClient:
    """Polite, paginating HTTP client for the EZiUDP API."""

    def __init__(
        self,
        *,
        base_url: str = BASE_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        count: int = DEFAULT_PAGE_SIZE,
        rps: float = DEFAULT_RPS,
        user_agent: str = USER_AGENT,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url
        self.count = max(1, count)
        self.rps = max(0.0, rps)
        self._last_request = 0.0
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
            headers={"User-Agent": user_agent, "Accept": "application/json"},
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EziudpClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _throttle(self) -> None:
        if self.rps <= 0:
            return
        wait = self._last_request + (1.0 / self.rps) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    def fetch_page(
        self,
        *,
        teryt: str,
        zbior: str,
        index: int = 0,
        count: int | None = None,
    ) -> EziudpPage:
        """Request one page for ``teryt`` and a set-name filter."""
        page_size = max(1, count or self.count)
        params = {
            "rodzaj": "gminy",
            "teryt": teryt,
            "zbior": zbior,
            "format": "json",
            "count": page_size,
            "index": max(0, index),
        }
        self._throttle()
        response = self._client.get(self.base_url, params=params)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping):
            raise ValueError(f"EZiUDP returned a non-object payload for teryt={teryt}")

        raw_data = payload.get("data")
        entries = (
            tuple(parse_entry(item) for item in raw_data if isinstance(item, Mapping))
            if isinstance(raw_data, list)
            else ()
        )
        return EziudpPage(metadata=_parse_metadata(payload.get("metadata")), data=entries)

    def fetch_all(self, *, teryt: str, zbior: str) -> tuple[EziudpEntry, ...]:
        """Walk pages until a short page, deduplicating by ``idiip``."""
        entries: list[EziudpEntry] = []
        seen: set[str] = set()
        index = 0
        for _ in range(MAX_PAGES):
            page = self.fetch_page(teryt=teryt, zbior=zbior, index=index)
            added = 0
            for entry in page.data:
                key = entry.idiip or f"{entry.teryt}:{entry.zbior}:{entry.numer}"
                if key in seen:
                    continue
                seen.add(key)
                entries.append(entry)
                added += 1
            if len(page.data) < self.count:
                break
            if added == 0:
                # A full page of already-seen rows means the API is not
                # advancing; stop instead of looping until MAX_PAGES.
                break
            index += self.count
        return tuple(entries)


def registry_host(base_url: str = BASE_URL) -> str:
    """Return the API host, useful for diagnostics and tests."""
    return urlsplit(base_url).hostname or ""
