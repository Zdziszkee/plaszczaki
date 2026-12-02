"""National WMS fallbacks for plan data.

Two GUGiK services answer by coordinates for the whole country:

* **KIMPZP** (`Krajowa Integracja Miejscowych Planów Zagospodarowania
  Przestrzennego`) exposes every gmina MPZP through one cascading WMS. Its
  ``plany`` layer returns the act identity and the designation of the zone
  covering the queried point when the gmina's service is a single cascade.
* **Plany Ogólne Gmin** exposes the *adopted* general plans with their planning
  zones (``strefaPlanistyczna``) and the act itself.

Neither service invents a plan: when a point is outside every plan they answer
``brak wyniku``/``brak serwisu`` and this module returns an empty list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.plans.gison import point_to_3857
from plaszczaki_scraper.plans.http import request_with_tls_fallback
from plaszczaki_scraper.ratelimit import HostRateLimiter

KIMPZP_WMS_URL = (
    "https://mapy.geoportal.gov.pl/wss/ext/"
    "KrajowaIntegracjaMiejscowychPlanowZagospodarowaniaPrzestrzennego"
)
POG_WMS_URL = "https://mapy.geoportal.gov.pl/wss/ext/PlanyOgolneGmin"

DEFAULT_TIMEOUT = 25.0

_SLUG = re.compile(r"[^a-z0-9]+")
_SYMBOL = re.compile(r"Symbol\s+([A-Za-z0-9._-]+)")
_DESIGNATION = re.compile(r"Oznaczenie\s+([A-Za-z0-9._-]+)")
_GML_ID = re.compile(r"gml id\s+([A-Za-z0-9._:\-]+)")
_VALID_FROM = re.compile(r"Obowiązuje od\s+(\d{4}/\d{2}/\d{2})")
_POG_TITLE = re.compile(
    r"Informacje o planie ogólnym\s+(?:Tytuł\s+)?(.+?)\s+"
    r"(?:Przestrzeń nazw|Uchwała|Pozostałe|Identifier|▼)"
)
_KIMPZP_HEADER = re.compile(r"(id_pg;gdb_id;Uchwalenie;.*?Data zasilenia;)", re.S)


@dataclass(frozen=True, slots=True)
class NationalPlan:
    """One act/zone returned by a national WMS."""

    kind: str
    plan_key: str
    title: str
    zone_symbol: str | None
    zone_label: str | None
    valid_from: str | None
    source_url: str
    uchwala: str | None = None


def _slug(value: str) -> str:
    return _SLUG.sub("-", value.casefold()).strip("-")[:80]


def _gfi_params(*, lat: float, lng: float, layer: str, info_format: str) -> dict[str, str]:
    x, y = point_to_3857(lat, lng)
    half = 60.0
    return {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetFeatureInfo",
        "LAYERS": layer,
        "QUERY_LAYERS": layer,
        "CRS": "EPSG:3857",
        "BBOX": f"{x - half},{y - half},{x + half},{y + half}",
        "WIDTH": "101",
        "HEIGHT": "101",
        "I": "50",
        "J": "50",
        "INFO_FORMAT": info_format,
    }


def _gfi(
    client: httpx.Client,
    url: str,
    *,
    lat: float,
    lng: float,
    layer: str,
    info_format: str,
    timeout: float,
    limiter: HostRateLimiter | None,
    rps: float | None,
) -> str:
    if limiter is not None:
        limiter.wait(url, rps)
    response = request_with_tls_fallback(
        client,
        "GET",
        url,
        params=_gfi_params(lat=lat, lng=lng, layer=layer, info_format=info_format),
        headers={"User-Agent": user_agent()},
        timeout=timeout,
    )
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError:
        return ""
    return response.text


def text_of(html: str) -> str:
    """Flatten a WMS HTML feature-info document to its visible text."""
    body = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    body = re.sub(r"<[^>]+>", " ", body)
    return re.sub(r"\s+", " ", body).strip()


def _iso_date(value: str | None) -> str | None:
    """Normalize ``13.11.2021`` / ``2021-11-13`` to an ISO date."""
    text = (value or "").strip()
    match = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", text)
    if match:
        day, month, year = match.groups()
        return f"{year}-{int(month):02d}-{int(day):02d}"
    return text[:10] or None


def parse_kimpzp(body: str) -> list[NationalPlan]:
    """Pair every repeated KIMPZP header with the values that follow it."""
    if "id_pg;" not in body or "Oznaczenie" not in body:
        return []
    plans: list[NationalPlan] = []
    seen: set[tuple[str, str]] = set()
    for match in _KIMPZP_HEADER.finditer(body):
        headers = [token.strip() for token in match.group(1).rstrip(";").split(";")]
        rest = body[match.end() :]
        stop = rest.find("@")
        values_text = rest if stop < 0 else rest[:stop]
        values = [value.strip() for value in values_text.strip().rstrip(";").split(";")]
        if len(values) < len(headers):
            continue
        fields = dict(zip(headers, values, strict=False))
        title = fields.get("Nazwa MPZP") or fields.get("Nazwa") or ""
        designation = fields.get("Oznaczenie") or ""
        uchwala = fields.get("Uchwalenie") or ""
        if not (title or designation):
            continue
        key = (title, uchwala)
        if key in seen:
            continue
        seen.add(key)
        plans.append(
            NationalPlan(
                kind="mpzp",
                plan_key=f"kimpzp:{_slug(uchwala or title)}",
                title=title or "MPZP",
                zone_symbol=designation or fields.get("Rodzaj oznaczenia") or None,
                zone_label=fields.get("opis_oznac") or None,
                valid_from=_iso_date(fields.get("Data obowiązywania")),
                source_url=fields.get("WWW") or KIMPZP_WMS_URL,
                uchwala=uchwala or None,
            )
        )
    return plans


def resolve_kimpzp(
    client: httpx.Client,
    *,
    lat: float,
    lng: float,
    kind: str,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
) -> list[NationalPlan]:
    """Return MPZP acts/designations from the national integration."""
    if kind != "mpzp":
        return []
    body = _gfi(
        client,
        KIMPZP_WMS_URL,
        lat=lat,
        lng=lng,
        layer="plany",
        info_format="text/plain",
        timeout=timeout,
        limiter=limiter,
        rps=rps,
    )
    return parse_kimpzp(body)


def parse_pog(zone_html: str, act_html: str) -> list[NationalPlan]:
    """Combine the POG zone answer with the general-plan act title."""
    zone = text_of(zone_html)
    act = text_of(act_html)
    if "Informacje o planie ogólnym" not in zone and "Oznaczenie" not in zone:
        return []

    symbol = _SYMBOL.search(zone)
    designation = _DESIGNATION.search(zone)
    gml_id = _GML_ID.search(zone)
    valid_from = _VALID_FROM.search(zone)
    title_match = _POG_TITLE.search(act)
    title = title_match.group(1).strip() if title_match else "Plan ogólny gminy"
    if not title.startswith("Plan"):
        title = f"Plan ogólny: {title}"

    if not (symbol or designation):
        return []
    key = (gml_id.group(1) if gml_id else _slug(title)).strip()
    return [
        NationalPlan(
            kind="pog",
            plan_key=f"pogwms:{key}",
            title=title,
            zone_symbol=(designation.group(1) if designation else None)
            or (symbol.group(1) if symbol else None),
            zone_label=f"POG {symbol.group(1)}" if symbol else None,
            valid_from=valid_from.group(1).replace("/", "-") if valid_from else None,
            source_url=POG_WMS_URL,
        )
    ]


def resolve_pog(
    client: httpx.Client,
    *,
    lat: float,
    lng: float,
    kind: str,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
) -> list[NationalPlan]:
    """Return the adopted general-plan zone covering one point."""
    if kind != "pog":
        return []
    zone_html = _gfi(
        client,
        POG_WMS_URL,
        lat=lat,
        lng=lng,
        layer="strefaPlanistyczna",
        info_format="text/html",
        timeout=timeout,
        limiter=limiter,
        rps=rps,
    )
    if "Oznaczenie" not in zone_html:
        return []
    act_html = _gfi(
        client,
        POG_WMS_URL,
        lat=lat,
        lng=lng,
        layer="aktPlanowaniaprzestrzennego",
        info_format="text/html",
        timeout=timeout,
        limiter=limiter,
        rps=rps,
    )
    return parse_pog(zone_html, act_html)
