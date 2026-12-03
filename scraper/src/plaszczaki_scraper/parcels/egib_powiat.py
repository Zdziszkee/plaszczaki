"""Land-use class from the powiat EGiB WMS.

The national EGiB WFS and KIEG expose the land-use class only for powiats that
fill the attribute; several starostwa publish it solely in their own EGiB WMS,
on the ``uzytki`` (land-use) layer. EZiUDP lists those services per powiat, so
one cached catalogue plus a GetFeatureInfo query reads the class where the
aggregated services stay empty.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.parcels.codes import normalize_land_use
from plaszczaki_scraper.parcels.egib import LandObservation, _first_land_use
from plaszczaki_scraper.parcels.uldk import point_to_2180
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

EZIUDP_URL = "https://integracja.gugik.gov.pl/eziudp/api.php"
CACHE_TTL_SECONDS = 30 * 86400
DEFAULT_TIMEOUT = 30.0

_OZNACZENIE = re.compile(r"<OZNACZENIE>([^<]*)</OZNACZENIE>", re.IGNORECASE)


class TextClient(Protocol):
    """Minimal HTTP surface used by the lookup (``ParcelClient`` or a fake)."""

    def get_text(self, url: str, params: dict[str, Any] | None = None) -> str: ...


@dataclass(frozen=True, slots=True)
class PowiatService:
    teryt: str
    name: str
    wms: str | None
    wfs: str | None


def default_cache_path() -> Path:
    return default_cache_dir() / "egib-powiat-services.json"


def _api_url(voivodeship: str) -> str:
    query = urllib.parse.urlencode(
        {
            "rodzaj": "powiaty",
            "teryt": voivodeship,
            "zbior": "EGiB",
            "format": "json",
            "count": "1000",
        }
    )
    return f"{EZIUDP_URL}?{query}"


def parse_services(payload: dict) -> dict[str, PowiatService]:
    services: dict[str, PowiatService] = {}
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        teryt = str(item.get("teryt") or "")
        if len(teryt) != 4:
            continue
        uslugi = item.get("uslugi") or {}
        wms = (uslugi.get("przegladania") or [None])[0]
        wfs = (uslugi.get("pobierania") or [None])[0]
        services.setdefault(
            teryt,
            PowiatService(
                teryt=teryt,
                name=str(item.get("obszar") or ""),
                wms=wms,
                wfs=wfs,
            ),
        )
    return services


def _read_cache(path: Path, *, now: float) -> dict[str, PowiatService] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError, json.JSONDecodeError:
        return None
    if float(payload.get("fetched_at") or 0) + CACHE_TTL_SECONDS <= now:
        return None
    entries = payload.get("services")
    if not isinstance(entries, dict):
        return None
    return {
        str(teryt): PowiatService(
            teryt=str(teryt),
            name=str(item.get("name") or ""),
            wms=item.get("wms"),
            wfs=item.get("wfs"),
        )
        for teryt, item in entries.items()
        if isinstance(item, dict)
    }


def _write_cache(path: Path, services: dict[str, PowiatService], *, now: float) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(
                {
                    "fetched_at": now,
                    "services": {
                        teryt: {"name": service.name, "wms": service.wms, "wfs": service.wfs}
                        for teryt, service in services.items()
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        temporary.replace(path)
    except OSError:
        logger.debug("could not persist the powiat EGiB catalogue", exc_info=True)


_lock = threading.Lock()
_memory: dict[str, PowiatService] | None = None


def reset_cache() -> None:
    global _memory
    with _lock:
        _memory = None


def default_voivodeships() -> tuple[str, ...]:
    """TERYT codes of the voivodeships in the scrape scope.

    Derived from ``regions.json`` so the EGiB catalogue cannot drift away from
    the regions listings are actually collected for.
    """
    config = load_regions_config()
    return tuple(config.regions[region].teryt for region in config.default)


def load_powiat_services(
    *,
    client: httpx.Client | None = None,
    cache_path: Path | None = None,
    refresh: bool = False,
    voivodeships: tuple[str, ...] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, PowiatService]:
    """Return the cached EZiUDP EGiB service catalogue for the powiats."""
    global _memory
    if voivodeships is None:
        voivodeships = default_voivodeships()
    path = Path(cache_path) if cache_path is not None else default_cache_path()
    now = time.time()
    with _lock:
        if not refresh and _memory is not None:
            return _memory
        cached = None if refresh else _read_cache(path, now=now)
        if cached is not None:
            _memory = cached
            return cached

        def fetch(http: httpx.Client, voivodeship: str) -> dict:
            response = http.get(
                _api_url(voivodeship),
                headers={"User-Agent": user_agent()},
                timeout=timeout,
            )
            response.raise_for_status()
            return response.json()

        services: dict[str, PowiatService] = {}
        try:
            if client is not None:
                for voivodeship in voivodeships:
                    services.update(parse_services(fetch(client, voivodeship)))
            else:
                with httpx.Client(follow_redirects=True) as http:
                    for voivodeship in voivodeships:
                        services.update(parse_services(fetch(http, voivodeship)))
        except Exception as exc:
            logger.warning("powiat EGiB catalogue unavailable: %s", exc)
            return _memory or {}

        if services:
            _memory = services
            _write_cache(path, services, now=now)
        return services


def _gfi(client: TextClient, url: str, layer: str, lat: float, lng: float) -> str:
    x, y = point_to_2180(lat, lng)
    half = 20.0
    return client.get_text(
        url,
        params={
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetFeatureInfo",
            "LAYERS": layer,
            "QUERY_LAYERS": layer,
            "SRS": "EPSG:2180",
            "BBOX": f"{x - half:.2f},{y - half:.2f},{x + half:.2f},{y + half:.2f}",
            "WIDTH": "101",
            "HEIGHT": "101",
            "X": "50",
            "Y": "50",
            "INFO_FORMAT": "text/xml",
            "STYLES": "",
            "FORMAT": "image/png",
            "FEATURE_COUNT": "5",
        },
    )


def lookup_land_use_powiat(
    client: TextClient,
    *,
    parcel_id: str,
    lat: float,
    lng: float,
    services: dict[str, PowiatService] | None = None,
) -> LandObservation | None:
    """Read ``OZNACZENIE`` from the powiat's own EGiB WMS ``uzytki`` layer."""
    powiat = parcel_id[:4]
    catalogue = services if services is not None else load_powiat_services()
    service = catalogue.get(powiat)
    if service is None or not service.wms:
        return None
    for layer in ("uzytki", "kontury_klasyfikacyjne"):
        try:
            payload = _gfi(client, service.wms, layer, lat, lng)
        except Exception:
            logger.debug("powiat EGiB WMS %s failed for %s", service.wms, parcel_id)
            continue
        codes = [code for code in _OZNACZENIE.findall(payload) if code.strip()]
        for code in codes:
            land_use = _first_land_use(code) or normalize_land_use(code)
            if land_use is not None:
                return LandObservation(
                    land_use=land_use,
                    source="egib_powiat_wms",
                    source_date=None,
                    parcel_id=parcel_id,
                    raw={"oznaczenie": code, "url": service.wms, "layer": layer},
                )
    return None
