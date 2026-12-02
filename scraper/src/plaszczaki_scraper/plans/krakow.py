"""Kraków MSIP plan resolver.

Kraków publishes its MPZP in a MapServer WFS whose schema differs from the
INSPIRE act layers: one feature per *plan designation* (``MN.1``, ``MW/U`` …),
with the designation symbol, its generic kind and the human description in
separate attributes. The city also publishes the plan drawing/act in the same
service.

The city TERYT is ``126101`` while parcels are published under district codes
``126102``-``126118``; :func:`plan_teryt` folds them onto the city so the plan
registry lookup finds the city's sources.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import httpx
from lxml import etree  # ty: ignore[missing-module-member]

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.plans.gison import _pos_list_rings, point_to_3857
from plaszczaki_scraper.plans.http import request_with_tls_fallback
from plaszczaki_scraper.ratelimit import HostRateLimiter

KRAKOW_WFS_URL = (
    "https://msip3.um.krakow.pl/server/services/Pobieranie/BP_MPZP_POBIERANIE/MapServer/WFSServer"
)
KRAKOW_WFS_TYPE = "BP_MPZP_POBIERANIE:Przeznaczenia_MPZP"
KRAKOW_TERYT = "126101"

DEFAULT_TIMEOUT = 25.0

_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True, slots=True)
class KrakowPlan:
    """One binding Kraków plan designation covering the queried point."""

    plan_key: str
    title: str
    zone_symbol: str | None
    zone_label: str | None
    valid_from: str | None
    source_url: str


def plan_teryt(teryt: str) -> str:
    """Map Kraków district TERYTs (``1261xx``) onto the city (``126101``)."""
    if teryt.startswith("1261"):
        return KRAKOW_TERYT
    return teryt


def is_krakow(teryt: str) -> bool:
    return plan_teryt(teryt) == KRAKOW_TERYT


def _slug(value: str) -> str:
    return _SLUG.sub("-", value.casefold()).strip("-")


def _local_name(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _contains(rings: tuple[tuple[tuple[float, float], ...], ...], x: float, y: float) -> bool:
    """Even-odd point-in-polygon across every ring (holes cancel out)."""
    inside = False
    for ring in rings:
        if len(ring) < 3:
            continue
        for index in range(len(ring)):
            x1, y1 = ring[index - 1]
            x2, y2 = ring[index]
            if (y1 > y) != (y2 > y):
                cross = (x2 - x1) * (y - y1) / (y2 - y1) + x1
                if x < cross:
                    inside = not inside
    return inside


def parse_krakow_plans(payload: bytes, *, lat: float, lng: float) -> list[KrakowPlan]:
    """Parse ``Przeznaczenia_MPZP`` features and keep the ones covering the point."""
    root = etree.fromstring(payload)
    x, y = point_to_3857(lat, lng)
    features: dict[str, list[tuple[bool, bool, dict[str, str]]]] = {}

    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if _local_name(element.tag) != "Przeznaczenia_MPZP":
            continue
        fields = {
            _local_name(child.tag).casefold(): (child.text or "").strip()
            for child in element
            if isinstance(child.tag, str) and (child.text or "").strip()
        }
        geometry = next(
            (
                child
                for child in element
                if isinstance(child.tag, str) and _local_name(child.tag).casefold() == "geom"
            ),
            None,
        )
        rings = _pos_list_rings(geometry) if geometry is not None else ()
        title = fields.get("nazwa_mpzp") or fields.get("nazwa") or "MPZP Kraków"
        hit = bool(rings) and _contains(rings, x, y)
        features.setdefault(title, []).append((hit, bool(rings), fields))

    plans: list[KrakowPlan] = []
    for title, rows in features.items():
        covering = [fields for hit, _geom, fields in rows if hit]
        if covering:
            chosen = covering[0]
        else:
            # An attribute-only feature (no polygon) is still usable; a polygon
            # that does not contain the point is an adjacent zone, not this plot.
            attribute_only = [fields for _hit, geom, fields in rows if not geom]
            if not attribute_only:
                continue
            chosen = attribute_only[0]
        designation = chosen.get("oznaczenie") or ""
        kind = chosen.get("rodzaj_oznaczenia") or ""
        description = chosen.get("opis_oznaczenia") or ""
        valid_from = (chosen.get("data_obowiazywania") or "")[:10] or None
        plans.append(
            KrakowPlan(
                plan_key=f"krakow:{_slug(title)}",
                title=title,
                zone_symbol=designation or kind or None,
                zone_label=description or None,
                valid_from=valid_from,
                source_url=KRAKOW_WFS_URL,
            )
        )
    return plans


def resolve_krakow_plans(
    client: httpx.Client,
    *,
    lat: float,
    lng: float,
    kind: str,
    timeout: float = DEFAULT_TIMEOUT,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
) -> list[KrakowPlan]:
    """Return the Kraków plan designation covering one point, if any."""
    if kind != "mpzp":
        return []
    x, y = point_to_3857(lat, lng)
    half = 25.0
    params = {
        "SERVICE": "WFS",
        "VERSION": "1.1.0",
        "REQUEST": "GetFeature",
        "TYPENAME": KRAKOW_WFS_TYPE,
        "SRSNAME": "EPSG:3857",
        "BBOX": f"{x - half},{y - half},{x + half},{y + half}",
        "MAXFEATURES": "20",
    }
    if limiter is not None:
        limiter.wait(KRAKOW_WFS_URL, rps)
    response = request_with_tls_fallback(
        client,
        "GET",
        KRAKOW_WFS_URL,
        params=params,
        headers={"User-Agent": user_agent()},
        timeout=timeout,
    )
    response.raise_for_status()
    return parse_krakow_plans(response.content, lat=lat, lng=lng)
