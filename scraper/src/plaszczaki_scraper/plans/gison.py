"""GISon gmina WFS: MPZP/POG acts and vector planning zones.

Many gminas publish their planning acts through GISon's hosted MapServer at
``administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/<gmina>``. The service speaks
WFS 2.0 with GML 3.2 only and is the fallback used when the national Rejestr
Urbanistyczny / KIMP has no plan for a plot.

Example::

    with httpx.Client(timeout=30) as client:
        acts = covering_plans_for_point(client, WFS_URL, lat=50.13, lng=19.63)

The ``app.StrefaPlanistyczna`` layer carries the vector zones of an act, but
most gminas (Krzeszowice included) publish no features there, so the raster
plan drawings (``rysunek``) remain the usable fallback for zone-level detail.

Coordinates are EPSG:3857 throughout, which is the service's default CRS and
what its GetFeature BBOX parameter expects (minx,miny,maxx,maxy).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

import httpx
from lxml import etree  # ty: ignore[missing-module-member]
from pyproj import Transformer

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.ratelimit import HostRateLimiter

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30.0
DEFAULT_RADIUS_M = 250.0

MPZP_LAYER = "ms:app.AktPlanowaniaPrzestrzennego.MPZP"
POG_LAYER = "ms:app.AktPlanowaniaPrzestrzennego.POG"
ZONE_LAYER = "ms:app.StrefaPlanistyczna"

PlanKind = Literal["mpzp", "pog"]

ACT_LAYERS: dict[str, str] = {
    "mpzp": MPZP_LAYER,
    "pog": POG_LAYER,
}

#: A (minx, miny, maxx, maxy) box in EPSG:3857 metres.
BBox = tuple[float, float, float, float]
Ring = tuple[tuple[float, float], ...]
Geometry = tuple[Ring, ...]

_MEMBER_TAGS = frozenset({"member", "featureMember"})
_GEOMETRY_FIELDS = frozenset({"msGeometry", "boundedBy", "geometry", "the_geom"})
_UCHWALA = re.compile(r"uchwa[łl]a\s+nr\s+([^\s,;()]+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class PlanAct:
    """A binding MPZP or a general-plan (POG) act covering the queried area.

    ``ms:zasiegPrzestrzenny`` carries the act footprint as WKB hex, but it is
    not decoded: the WFS already filters by bbox, and ``raster_urls`` points at
    the scanned plan drawings for display.
    """

    id: str
    title: str
    uchwala: str | None
    status: str
    valid_from: str | None
    valid_to: str | None
    kind: PlanKind
    source_url: str
    raster_urls: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanZone:
    """A vector planning zone from ``app.StrefaPlanistyczna``.

    ``geometry`` holds polygon rings in EPSG:3857 (exterior and interior rings,
    flattened across MultiPolygon parts); it is ``None`` when the feature only
    carries attributes.
    """

    symbol: str | None
    designation: str | None
    geometry: Geometry | None
    properties: dict[str, str]


def get_feature_params(
    type_name: str,
    *,
    bbox_3857: BBox,
    limit: int,
) -> dict[str, str]:
    """Build the WFS 2.0 GetFeature parameters GISon accepts."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    minx, miny, maxx, maxy = bbox_3857
    if minx >= maxx or miny >= maxy:
        raise ValueError(f"invalid bbox: {bbox_3857!r}")
    bbox = f"{minx:.3f},{miny:.3f},{maxx:.3f},{maxy:.3f},EPSG:3857"
    return {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": type_name,
        "COUNT": str(limit),
        "SRSNAME": "EPSG:3857",
        "BBOX": bbox,
    }


def resolve_plans(
    client: httpx.Client,
    wfs_url: str,
    *,
    bbox_3857: BBox,
    kind: PlanKind = "mpzp",
    limit: int = 50,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[PlanAct]:
    """Return the MPZP or POG acts intersecting ``bbox_3857``.

    ``client`` is any ``httpx.Client``-compatible client (injectable transport
    keeps this testable). ``limiter`` is optional shared per-host pacing.
    """
    layer = ACT_LAYERS.get(kind)
    if layer is None:
        raise ValueError(f"unsupported plan kind: {kind!r}")

    body = _fetch(
        client,
        wfs_url,
        type_name=layer,
        bbox_3857=bbox_3857,
        limit=limit,
        limiter=limiter,
        rps=rps,
        timeout=timeout,
    )
    if body is None:
        return []

    acts: list[PlanAct] = []
    for feature in _features(body, type_name=layer):
        act = _plan_act(feature, kind=kind, wfs_url=wfs_url)
        if act is not None:
            acts.append(act)
    return acts


def resolve_zones(
    client: httpx.Client,
    wfs_url: str,
    *,
    bbox_3857: BBox,
    limit: int = 200,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[PlanZone]:
    """Return vector planning zones intersecting ``bbox_3857``.

    An empty list is the normal answer: the layer exists but most gminas have
    no vector zone data behind it.
    """
    body = _fetch(
        client,
        wfs_url,
        type_name=ZONE_LAYER,
        bbox_3857=bbox_3857,
        limit=limit,
        limiter=limiter,
        rps=rps,
        timeout=timeout,
    )
    if body is None:
        return []

    zones: list[PlanZone] = []
    for feature in _features(body, type_name=ZONE_LAYER):
        zone = _plan_zone(feature)
        if zone is not None:
            zones.append(zone)
    return zones


def covering_plans_for_point(
    client: httpx.Client,
    wfs_url: str,
    lat: float,
    lng: float,
    *,
    kind: PlanKind = "mpzp",
    radius_m: float = DEFAULT_RADIUS_M,
    limit: int = 50,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> list[PlanAct]:
    """Resolve WGS84 coordinates to the plan acts covering a ~radius_m box."""
    if radius_m <= 0:
        raise ValueError("radius_m must be positive")
    x, y = point_to_3857(lat, lng)
    bbox = (x - radius_m, y - radius_m, x + radius_m, y + radius_m)
    return resolve_plans(
        client,
        wfs_url,
        bbox_3857=bbox,
        kind=kind,
        limit=limit,
        limiter=limiter,
        rps=rps,
        timeout=timeout,
    )


_TO_3857 = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True)


def point_to_3857(lat: float, lng: float) -> tuple[float, float]:
    """Transform WGS84 (lat, lng) to EPSG:3857 (x, y)."""
    return _TO_3857.transform(lng, lat)


def _fetch(
    client: httpx.Client,
    wfs_url: str,
    *,
    type_name: str,
    bbox_3857: BBox,
    limit: int,
    limiter: HostRateLimiter | None,
    rps: float | None,
    timeout: float,
) -> bytes | None:
    if limiter is not None:
        limiter.wait(wfs_url, rps)
    response = client.get(
        wfs_url,
        params=get_feature_params(type_name, bbox_3857=bbox_3857, limit=limit),
        headers={
            "User-Agent": user_agent(),
            "Accept": "application/gml+xml; version=3.2, text/xml;q=0.9, */*;q=0.1",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.content
    if not body.strip():
        logger.debug("empty WFS response from %s for %s", wfs_url, type_name)
        return None
    return body


def _parse_gml(body: bytes) -> etree._Element | None:
    try:
        return etree.fromstring(body)
    except etree.XMLSyntaxError:
        logger.warning("malformed GML from WFS (%d bytes)", len(body))
        return None


def _features(body: bytes, *, type_name: str) -> Iterator[etree._Element]:
    root = _parse_gml(body)
    if root is None:
        return
    expected = _type_local_name(type_name)
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if _local_name(element.tag) not in _MEMBER_TAGS:
            continue
        feature = next((child for child in element if isinstance(child.tag, str)), None)
        if feature is None or not _is_type(feature, expected):
            continue
        yield feature


def _type_local_name(type_name: str) -> str:
    return type_name.rsplit(":", 1)[-1]


def _is_type(feature: etree._Element, expected: str) -> bool:
    name = _local_name(feature.tag)
    return name == expected or name == expected.rsplit(".", 1)[-1]


def _local_name(tag: str) -> str:
    """Strip the ``{namespace}`` and any literal prefix from an XML name."""
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _fields(feature: etree._Element) -> dict[str, str]:
    """Direct text children of a feature, keyed by local name, geometry excluded."""
    values: dict[str, str] = {}
    for child in feature:
        if not isinstance(child.tag, str):
            continue
        name = _local_name(child.tag)
        if name in _GEOMETRY_FIELDS:
            continue
        text = (child.text or "").strip()
        if text:
            values.setdefault(name, text)
    return values


def _gml_id(feature: etree._Element) -> str | None:
    for key, value in feature.attrib.items():
        if _local_name(key) == "id" and value.strip():
            return value.strip()
    return None


def _field(fields: dict[str, str], *names: str) -> str | None:
    """Look a field up by local name, tolerating the server's letter case."""
    for name in names:
        if name in fields:
            return fields[name]
    wanted = {name.casefold() for name in names}
    for key, value in fields.items():
        if key.casefold() in wanted:
            return value
    return None


def _plan_act(feature: etree._Element, *, kind: PlanKind, wfs_url: str) -> PlanAct | None:
    fields = _fields(feature)
    act_id = _field(fields, "idIIP") or _gml_id(feature)
    if not act_id:
        return None
    title = _field(fields, "tytul", "tytulAlternatywny") or ""
    document = _field(fields, "dokumentUchwalajacy")
    source_url = document.split(",", 1)[0].strip() if document else ""
    return PlanAct(
        id=act_id,
        title=title,
        uchwala=_uchwala_from(title),
        status=_field(fields, "status") or "",
        valid_from=_field(fields, "obowiazujeOd"),
        valid_to=_field(fields, "obowiazujeDo"),
        kind=kind,
        source_url=source_url or wfs_url,
        raster_urls=_url_list(_field(fields, "rysunek")),
    )


def _uchwala_from(title: str) -> str | None:
    match = _UCHWALA.search(title)
    return match.group(1).strip() if match else None


def _url_list(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(url for url in (part.strip() for part in value.split(",")) if url)


def _plan_zone(feature: etree._Element) -> PlanZone | None:
    fields = _fields(feature)
    if not fields:
        return None
    symbol = _field(fields, "symbol") or _field(fields, "oznaczenie")
    designation = _field(fields, "oznaczenie") or _field(fields, "nazwa")
    return PlanZone(
        symbol=symbol,
        designation=designation,
        geometry=_zone_geometry(feature),
        properties=fields,
    )


def _zone_geometry(feature: etree._Element) -> Geometry | None:
    geometry = next(
        (
            child
            for child in feature
            if isinstance(child.tag, str) and _local_name(child.tag) in _GEOMETRY_FIELDS
        ),
        None,
    )
    if geometry is None:
        return None
    rings = _pos_list_rings(geometry)
    if rings:
        return rings
    rings = _pos_rings(geometry)
    return rings or None


def _pos_list_rings(geometry: etree._Element) -> Geometry:
    rings: list[Ring] = []
    for node in geometry.iter():
        if not isinstance(node.tag, str) or _local_name(node.tag) != "posList":
            continue
        points = _coordinates(node.text or "", _dimension(node))
        if len(points) >= 2:
            rings.append(tuple(points))
    return tuple(rings)


def _pos_rings(geometry: etree._Element) -> Geometry:
    rings: list[Ring] = []
    for node in geometry.iter():
        if not isinstance(node.tag, str):
            continue
        points: list[tuple[float, float]] = []
        for child in node:
            if not isinstance(child.tag, str) or _local_name(child.tag) != "pos":
                continue
            coordinates = _coordinates(child.text or "", _dimension(child))
            if coordinates:
                points.append(coordinates[0])
        if len(points) >= 2:
            rings.append(tuple(points))
    return tuple(rings)


def _dimension(node: etree._Element) -> int:
    raw = node.get("srsDimension")
    if raw and raw.isdigit():
        return max(2, int(raw))
    return 2


def _coordinates(text: str, dimension: int) -> list[tuple[float, float]]:
    values: list[float] = []
    for token in text.replace(",", " ").split():
        try:
            values.append(float(token))
        except ValueError:
            return []
    return [
        (values[index], values[index + 1])
        for index in range(0, len(values) - dimension + 1, dimension)
    ]
