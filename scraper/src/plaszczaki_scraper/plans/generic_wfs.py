"""Generic WFS adapter for the gmina planning-act providers.

Only GISon publishes a predictable layer set; the other providers in
``config/plans.json`` expose the same INSPIRE planning acts under different
layer names (MapServer, GeoServer, QGIS Server, ArcGIS). This module discovers
the layers from ``GetCapabilities`` and selects the acts and zones by name, so
one adapter covers igeomap, inspire-hub, voxly, geodp, hyperview, jocgis and
universemapmaker.

Capabilities are cached in memory (and optionally on disk under
``data/cache/plans``). Queries are EPSG:3857 throughout and tolerate GML 3.1,
GML 3.2 and the GeoServer/QGIS namespaces.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

import httpx
from lxml import etree  # ty: ignore[missing-module-member]

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.plans.gison import (
    BBox,
    Geometry,
    PlanAct,
    PlanZone,
    _pos_list_rings,
    _pos_rings,
)
from plaszczaki_scraper.plans.gison import PlanKind as GisonPlanKind
from plaszczaki_scraper.plans.http import request_with_tls_fallback
from plaszczaki_scraper.ratelimit import HostRateLimiter
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30.0
DEFAULT_TYPE_BATCH = 20

PlanKind = Literal["mpzp", "pog", "suikzp"]
PLAN_KINDS = frozenset({"mpzp", "pog", "suikzp"})

_MEMBER_TAGS = frozenset({"member", "featureMember"})
_GEOMETRY_FIELDS = frozenset(
    {
        "boundedBy",
        "geom",
        "geometry",
        "msGeometry",
        "shape",
        "the_geom",
        "wkb_geometry",
        "wkbGeometry",
        "zasiegPrzestrzenny",
    }
)
_GEOMETRY_NAMES = frozenset(name.casefold() for name in _GEOMETRY_FIELDS)

_EXCLUDED_ACT_TOKENS = (
    "dokument",
    "rysunek",
    "metadane",
    "meta",
    "legenda",
    "strefa",
    "strefy",
    "obszar",
    # Designation/zone layers are not acts; they are read by ``resolve_zones``.
    "przezn",
    # Geometry helpers published next to the register.
    "linie",
    "punkty",
    "uwagi",
    "wnioski",
    "docs",
    "hilucs",
    "raster",
    # Archived/withdrawn registers duplicate the binding act.
    "uchylony",
    "przystapienie",
)
_ACT_TOKENS = ("aktplanowania", "akt_planowania", "zbior_app")
_KIND_TOKENS: dict[str, tuple[str, ...]] = {
    "mpzp": ("mpzp",),
    "pog": ("pog",),
    "suikzp": ("suikzp",),
}

_URL = re.compile(r"https?://[^\s,;\"'\]\[{}]+")
_UCHWALA = re.compile(r"uchwa[łl]a\s+nr\s+([^\s,;()]+)", re.IGNORECASE)

_CAPABILITIES_PARAMS = {
    "SERVICE": "WFS",
    "REQUEST": "GetCapabilities",
    "VERSION": "2.0.0",
}
_FEATURE_HEADERS = {
    "Accept": (
        "application/gml+xml; version=3.2, "
        "application/gml+xml; version=3.1, text/xml;q=0.9, */*;q=0.1"
    )
}


@dataclass(frozen=True, slots=True)
class FeatureType:
    """One WFS feature type advertised by ``GetCapabilities``."""

    name: str
    title: str = ""

    @property
    def local_name(self) -> str:
        """The layer name without its namespace prefix."""
        return self.name.rsplit(":", 1)[-1]


def default_capabilities_cache_dir() -> Path:
    """Return the on-disk capabilities cache directory.

    ``PLASZCZAKI_CACHE_DIR`` wins, which keeps the container cache on its
    writable volume instead of the read-only image checkout.
    """
    return default_cache_dir() / "plans"


class CapabilitiesCache:
    """An in-memory capabilities cache with an optional disk layer.

    ``cache_dir=None`` keeps everything in memory only. Pass
    :func:`default_capabilities_cache_dir` (or any directory) to persist
    responses between runs.
    """

    def __init__(self, cache_dir: Path | None = None, *, prefix: str = "wfs") -> None:
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.prefix = prefix
        self._memory: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def get(self, wfs_url: str) -> bytes | None:
        with self._lock:
            cached = self._memory.get(wfs_url)
        if cached is not None:
            return cached
        if self.cache_dir is None:
            return None
        try:
            payload = self._path(wfs_url).read_bytes()
        except OSError:
            return None
        if not payload.strip():
            return None
        with self._lock:
            self._memory[wfs_url] = payload
        return payload

    def put(self, wfs_url: str, payload: bytes) -> None:
        if not payload.strip():
            return
        with self._lock:
            self._memory[wfs_url] = payload
        if self.cache_dir is None:
            return
        path = self._path(wfs_url)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(path.suffix + ".tmp")
            temporary.write_bytes(payload)
            temporary.replace(path)
        except OSError:
            logger.warning("could not persist WFS capabilities for %s", wfs_url, exc_info=True)

    def clear(self) -> None:
        with self._lock:
            self._memory.clear()

    def _path(self, wfs_url: str) -> Path:
        if self.cache_dir is None:  # pragma: no cover - guarded by callers
            raise RuntimeError("disk cache is disabled")
        digest = hashlib.sha256(wfs_url.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{self.prefix}-{digest}.xml"


def fetch_capabilities(
    client: httpx.Client,
    wfs_url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    cache: CapabilitiesCache | None = None,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
) -> list[FeatureType]:
    """Fetch and parse a WFS ``GetCapabilities`` document."""
    payload = _load_capabilities(
        client,
        wfs_url,
        timeout=timeout,
        cache=cache,
        limiter=limiter,
        rps=rps,
    )
    return parse_feature_types(payload)


def parse_feature_types(xml_bytes: bytes) -> list[FeatureType]:
    """Return the feature types advertised by a WFS 1.0/1.1/2.0 document.

    Only ``FeatureType/Name`` and ``FeatureType/Title`` are read, by local name,
    so MapServer, GeoServer, QGIS Server and default-namespace documents all
    parse the same way.
    """
    root = _parse_xml(xml_bytes)
    if root is None:
        return []

    types: list[FeatureType] = []
    seen: set[str] = set()
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if _local_name(element.tag).casefold() != "featuretype":
            continue

        name = ""
        title = ""
        for child in element:
            if not isinstance(child.tag, str):
                continue
            child_name = _local_name(child.tag).casefold()
            text = (child.text or "").strip()
            if child_name == "name" and text:
                name = text
            elif child_name == "title" and text:
                title = text
        if not name:
            continue
        key = name.casefold()
        if key in seen:
            continue
        seen.add(key)
        types.append(FeatureType(name=name, title=title))
    return types


def select_act_types(types: Iterable[FeatureType], kind: str) -> list[FeatureType]:
    """Pick the act layers for ``kind`` from a capabilities list.

    The provider layer sets differ, so selection is name-based: INSPIRE act
    layers carry ``AktPlanowaniaPrzestrzennego`` (or ``Zbior_APP``), while the
    universemapmaker service publishes one ``aktplanowaniaprzestrzennego_id_*``
    layer per act. Documents, drawings, metadata and zone layers are skipped.
    """
    if kind not in PLAN_KINDS:
        raise ValueError(f"unsupported plan kind: {kind!r}")

    selected: list[FeatureType] = []
    for feature_type in types:
        name = feature_type.name.casefold()
        if any(token in name for token in _EXCLUDED_ACT_TOKENS):
            continue

        present_kinds = {
            plan_kind
            for plan_kind, tokens in _KIND_TOKENS.items()
            if any(token in name for token in tokens)
        }
        if present_kinds and kind not in present_kinds:
            continue

        includes = any(token in name for token in _ACT_TOKENS) or any(
            token in name for token in _KIND_TOKENS[kind]
        )
        if not includes:
            # jocgis/voxly expose a generic layer when the service is already
            # per-kind; its name still carries AktPlanowaniaPrzestrzennego.
            includes = "aktplanowaniaprzestrzennego" in name
        if includes:
            selected.append(feature_type)

    if not selected:
        # Some geoportal2 gminas name their only plan layer ``ewns:plan`` (or
        # ``ewns:studium``), without the MPZP/POG tokens used above.
        fallback_tokens = {
            "mpzp": ("plan",),
            "pog": ("plan ogolny", "plan ogólny", "pog"),
            "suikzp": ("studium",),
        }[kind]
        selected = [
            feature_type
            for feature_type in types
            if any(token in feature_type.name.casefold() for token in fallback_tokens)
            and not any(token in feature_type.name.casefold() for token in _EXCLUDED_ACT_TOKENS)
        ]

    # A bare ``mpzp``/``pog`` layer is usually a geometry boundary, not the
    # act attribute table. Prefer the explicit act layers when they exist, but
    # keep the bare layer for providers that publish nothing else.
    specific = [item for item in selected if _is_specific_act_type(item.name)]
    return specific or selected


def select_zone_types(types: Iterable[FeatureType]) -> list[FeatureType]:
    """Pick planning-zone layers (``StrefaPlanistyczna``, ``POG_Strefy...``)."""
    selected: list[FeatureType] = []
    for feature_type in types:
        name = feature_type.name.casefold()
        if not any(token in name for token in ("strefa", "strefy", "przeznacz")):
            continue
        if any(
            token in name
            for token in ("dokument", "rysunek", "metadane", "meta", "legenda", "raster")
        ):
            continue
        selected.append(feature_type)
    return selected


def resolve_plans(
    client: httpx.Client,
    wfs_url: str,
    *,
    bbox_3857: BBox,
    kind: PlanKind,
    limit: int = 100,
    cache: CapabilitiesCache | None = None,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    batch_size: int = DEFAULT_TYPE_BATCH,
) -> list[PlanAct]:
    """Return MPZP, POG or SUiKZP acts intersecting ``bbox_3857``.

    The capabilities document decides which layers exist; every selected layer
    is queried with a comma-separated ``TYPENAMES`` (batched when a provider
    publishes one layer per act). ``[]`` means "no acts here", not an error.
    """
    if kind not in PLAN_KINDS:
        raise ValueError(f"unsupported plan kind: {kind!r}")
    if limit < 1:
        raise ValueError("limit must be at least 1")

    payload = _load_capabilities(
        client,
        wfs_url,
        timeout=timeout,
        cache=cache,
        limiter=limiter,
        rps=rps,
    )
    version = _capabilities_version(payload)
    selected = select_act_types(parse_feature_types(payload), kind)
    if not selected:
        return []

    status_by_type = {
        feature_type.local_name.casefold(): _status_from_type_name(feature_type.name)
        for feature_type in selected
    }
    acts: list[PlanAct] = []
    failures: list[Exception] = []
    for batch in _batches(selected, batch_size):
        remaining = limit - len(acts)
        if remaining <= 0:
            break
        bodies = _fetch_batch_bodies(
            client,
            wfs_url,
            batch,
            bbox_3857=bbox_3857,
            limit=remaining,
            version=version,
            limiter=limiter,
            rps=rps,
            timeout=timeout,
            failures=failures,
        )
        for body in bodies:
            acts.extend(
                _acts_from_body(body, kind=kind, wfs_url=wfs_url, status_by_type=status_by_type)
            )
            if len(acts) >= limit:
                break
        if len(acts) >= limit:
            break
    if not acts and failures:
        raise failures[0]
    return acts[:limit]


def _acts_from_body(
    body: bytes,
    *,
    kind: PlanKind,
    wfs_url: str,
    status_by_type: dict[str, str],
) -> list[PlanAct]:
    acts: list[PlanAct] = []
    for feature in _iter_features(body):
        act = _plan_act(
            feature,
            kind=kind,
            wfs_url=wfs_url,
            status_by_type=status_by_type,
        )
        if act is not None:
            acts.append(act)
    return acts


def _fetch_batch_bodies(
    client: httpx.Client,
    wfs_url: str,
    batch: Sequence[FeatureType],
    *,
    bbox_3857: BBox,
    limit: int,
    version: str,
    limiter: HostRateLimiter | None,
    rps: float | None,
    timeout: float,
    failures: list[Exception] | None = None,
) -> list[bytes]:
    """Fetch one batch, splitting it when a server rejects the type list.

    GeoServer gminas often advertise a mix of view and stale layers; asking for
    all of them in one ``TYPENAMES`` yields ``400 Bad Request`` and loses the
    whole answer. Splitting the batch isolates the rejected layer.
    """
    try:
        body = _fetch_feature_body(
            client,
            wfs_url,
            type_names=[feature_type.name for feature_type in batch],
            bbox_3857=bbox_3857,
            limit=limit,
            version=version,
            limiter=limiter,
            rps=rps,
            timeout=timeout,
        )
    except httpx.HTTPStatusError as exc:
        if len(batch) <= 1:
            logger.debug("WFS type %s rejected: %s", batch[0].name, exc)
            if failures is not None:
                failures.append(exc)
            return []
        middle = len(batch) // 2
        return _fetch_batch_bodies(
            client,
            wfs_url,
            batch[:middle],
            bbox_3857=bbox_3857,
            limit=limit,
            version=version,
            limiter=limiter,
            rps=rps,
            timeout=timeout,
            failures=failures,
        ) + _fetch_batch_bodies(
            client,
            wfs_url,
            batch[middle:],
            bbox_3857=bbox_3857,
            limit=limit,
            version=version,
            limiter=limiter,
            rps=rps,
            timeout=timeout,
            failures=failures,
        )
    return [body] if body is not None else []


def resolve_zones(
    client: httpx.Client,
    wfs_url: str,
    *,
    bbox_3857: BBox,
    limit: int = 200,
    cache: CapabilitiesCache | None = None,
    limiter: HostRateLimiter | None = None,
    rps: float | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    batch_size: int = DEFAULT_TYPE_BATCH,
) -> list[PlanZone]:
    """Return vector planning zones intersecting ``bbox_3857``.

    An empty list is the normal answer: many gminas only publish raster plan
    drawings, even when a zone layer exists in their capabilities.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")

    payload = _load_capabilities(
        client,
        wfs_url,
        timeout=timeout,
        cache=cache,
        limiter=limiter,
        rps=rps,
    )
    version = _capabilities_version(payload)
    selected = select_zone_types(parse_feature_types(payload))
    if not selected:
        return []

    zones: list[PlanZone] = []
    for batch in _batches(selected, batch_size):
        remaining = limit - len(zones)
        if remaining <= 0:
            break
        bodies = _fetch_batch_bodies(
            client,
            wfs_url,
            batch,
            bbox_3857=bbox_3857,
            limit=remaining,
            version=version,
            limiter=limiter,
            rps=rps,
            timeout=timeout,
        )
        for body in bodies:
            for feature in _iter_features(body):
                zone = _plan_zone(feature)
                if zone is not None:
                    zones.append(zone)
        if len(zones) >= limit:
            break
    return zones[:limit]


def get_feature_params(
    type_names: Sequence[str],
    *,
    bbox_3857: BBox,
    limit: int,
    version: str = "2.0.0",
) -> dict[str, str]:
    """Build the WFS GetFeature parameters for one batch of layers."""
    if limit < 1:
        raise ValueError("limit must be at least 1")
    if not type_names:
        raise ValueError("at least one type name is required")
    minx, miny, maxx, maxy = bbox_3857
    if minx >= maxx or miny >= maxy:
        raise ValueError(f"invalid bbox: {bbox_3857!r}")

    bbox = f"{minx:.3f},{miny:.3f},{maxx:.3f},{maxy:.3f},EPSG:3857"
    params = {
        "SERVICE": "WFS",
        "VERSION": version,
        "REQUEST": "GetFeature",
        "COUNT": str(limit),
        "SRSNAME": "EPSG:3857",
        "BBOX": bbox,
    }
    # WFS 2.0 renamed TYPENAME to TYPENAMES; Lizmap/GeoServer 1.1 still reject
    # the plural spelling, so follow the capabilities version.
    key = "TYPENAMES" if version.startswith("2.") else "TYPENAME"
    params[key] = ",".join(type_names)
    return params


def _load_capabilities(
    client: httpx.Client,
    wfs_url: str,
    *,
    timeout: float,
    cache: CapabilitiesCache | None,
    limiter: HostRateLimiter | None,
    rps: float | None,
) -> bytes:
    if cache is not None:
        cached = cache.get(wfs_url)
        if cached is not None:
            return cached

    _wait(limiter, wfs_url, rps)
    response = request_with_tls_fallback(
        client,
        "GET",
        wfs_url,
        params=_CAPABILITIES_PARAMS,
        headers={
            "User-Agent": user_agent(),
            "Accept": "text/xml, application/xml;q=0.9, */*;q=0.1",
        },
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.content
    if cache is not None:
        cache.put(wfs_url, payload)
    return payload


def _fetch_feature_body(
    client: httpx.Client,
    wfs_url: str,
    *,
    type_names: Sequence[str],
    bbox_3857: BBox,
    limit: int,
    version: str,
    limiter: HostRateLimiter | None,
    rps: float | None,
    timeout: float,
) -> bytes | None:
    _wait(limiter, wfs_url, rps)
    response = request_with_tls_fallback(
        client,
        "GET",
        wfs_url,
        params=get_feature_params(type_names, bbox_3857=bbox_3857, limit=limit, version=version),
        headers={"User-Agent": user_agent(), **_FEATURE_HEADERS},
        timeout=timeout,
    )
    response.raise_for_status()
    body = response.content
    if not body.strip():
        logger.debug("empty WFS response from %s for %s", wfs_url, ",".join(type_names))
        return None
    return body


def _wait(limiter: HostRateLimiter | None, url: str, rps: float | None) -> None:
    if limiter is not None:
        limiter.wait(url, rps)


def _batches(
    items: Sequence[FeatureType],
    size: int,
) -> Iterator[Sequence[FeatureType]]:
    if size < 1:
        raise ValueError("batch_size must be at least 1")
    for index in range(0, len(items), size):
        yield items[index : index + size]


def _capabilities_version(xml_bytes: bytes) -> str:
    root = _parse_xml(xml_bytes)
    if root is None:
        return "2.0.0"
    version = (root.get("version") or "").strip()
    if version:
        return version
    namespace = _namespace(root.tag)
    if namespace.endswith("/wfs/2.0"):
        return "2.0.0"
    if namespace.endswith("/wfs/1.1"):
        return "1.1.0"
    if namespace == "http://www.opengis.net/wfs":
        return "1.1.0"
    return "2.0.0"


def _parse_xml(body: bytes) -> etree._Element | None:
    if not body.strip():
        return None
    try:
        return etree.fromstring(body)
    except etree.XMLSyntaxError:
        logger.warning("malformed WFS XML (%d bytes)", len(body))
        return None


def _iter_features(body: bytes) -> Iterator[etree._Element]:
    root = _parse_xml(body)
    if root is None:
        return
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        if _local_name(element.tag) not in _MEMBER_TAGS:
            continue
        feature = next((child for child in element if isinstance(child.tag, str)), None)
        if feature is not None:
            yield feature


def _plan_act(
    feature: etree._Element,
    *,
    kind: PlanKind,
    wfs_url: str,
    status_by_type: dict[str, str],
) -> PlanAct | None:
    fields = _fields(feature)
    act_id = _act_id(fields, feature)
    if not act_id:
        return None

    title = _field(fields, "tytul", "title", "name", "nazwa", "nazwa_skr") or ""
    document = _field(
        fields,
        "dokumentUchwalajacy",
        "dokumentuchwalajacy",
        "dokumentUchwalajacy_href",
        "dokumentuchwalajacy_href",
    )
    status = _field(fields, "status", "status_title", "state", "stan") or _status_for_feature(
        feature, status_by_type
    )
    document_urls = _urls(document)
    explicit = _field(
        fields,
        "numeruchwaly",
        "numerUchwaly",
        "nr_uch",
        "nrUch",
        "uchwala",
        "uchwała",
    )
    valid_from = _field(fields, "obowiazujeOd", "obowiazujeod")
    valid_to = _field(fields, "obowiazujeDo", "obowiazujedo")
    if _is_bare_kind_layer(feature.tag) and not any(
        (title, document, explicit, status, valid_from, valid_to)
    ):
        return None
    uchwala = _uchwala_from(title) or _uchwala_from(document)
    if explicit and not _URL.search(explicit):
        uchwala = _uchwala_from(explicit) or explicit.strip() or uchwala
    if not title and not uchwala:
        # A feature id alone is not a plan identity.
        return None

    return PlanAct(
        id=act_id,
        title=title,
        uchwala=uchwala,
        status=status,
        valid_from=valid_from,
        valid_to=valid_to,
        # gison.PlanAct predates SUiKZP in its type alias; the shape is
        # identical, so keep one shared dataclass across both adapters.
        kind=cast("GisonPlanKind", kind),
        source_url=document_urls[0] if document_urls else wfs_url,
        raster_urls=_urls(
            _field(
                fields,
                "rysunek",
                "rysunek_href",
                "rysunek_lacze",
                "rysunekLacze",
                "raster",
            )
        ),
    )


def _plan_zone(feature: etree._Element) -> PlanZone | None:
    fields = _fields(feature)
    geometry = _zone_geometry(feature)
    if not fields and geometry is None:
        return None
    symbol = _field(fields, "symbol", "oznaczenie", "ust", "kod")
    designation = _field(
        fields,
        "przezn",
        "przeznaczenie",
        "oznaczenie",
        "nazwa",
        "designation",
        "name",
    )
    return PlanZone(
        symbol=symbol,
        designation=designation,
        geometry=geometry,
        properties=fields,
    )


def _zone_geometry(feature: etree._Element) -> Geometry | None:
    geometry = next(
        (
            child
            for child in feature
            if isinstance(child.tag, str) and _local_name(child.tag).casefold() in _GEOMETRY_NAMES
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


def _act_id(fields: dict[str, str], feature: etree._Element) -> str | None:
    direct = _field(fields, "idIIP", "idiipp", "id_iip")
    if direct:
        return direct

    for name in ("gml_id", "gmlid"):
        value = _field(fields, name)
        if value:
            return value

    identifier = _field(fields, "identifier")
    if identifier:
        return identifier

    parts = (
        _field(fields, "przestrzenNazw", "przestrzennazw"),
        _field(fields, "lokalnyId", "lokalnyid"),
        _field(fields, "wersjaId", "wersjaid"),
    )
    combined = "/".join(part.strip("/") for part in parts if part)
    if combined:
        return combined

    title = _field(fields, "nazwa", "tytul", "title", "name")
    date = _field(fields, "data_uch", "obowiazujeOd", "obowiazujeod", "od")
    number = _field(fields, "nr_uch", "numeruchwaly", "numerUchwaly")
    if title and (date or number):
        # GeoServer register layers expose one feature per row and a synthetic
        # ``layer.fid`` id; the plan itself is identified by its title and
        # adoption date/number, so use that as the stable key.
        return "|".join(
            part for part in (title.strip(), (date or "").strip(), (number or "").strip()) if part
        )

    attribute_id = _gml_id(feature)
    if attribute_id:
        return attribute_id
    return _field(fields, "id")


def _is_specific_act_type(type_name: str) -> bool:
    name = type_name.casefold()
    return any(token in name for token in _ACT_TOKENS) or ("aktplanowaniaprzestrzennego" in name)


def _is_bare_kind_layer(tag: str) -> bool:
    return _local_name(tag).casefold() in PLAN_KINDS


def _status_for_feature(
    feature: etree._Element,
    status_by_type: dict[str, str],
) -> str:
    local_name = _local_name(feature.tag).casefold()
    status = status_by_type.get(local_name)
    if status is None:
        status = _status_from_type_name(local_name)
    return status or ""


def _status_from_type_name(type_name: str) -> str:
    """Map a layer-name suffix such as ``legalForce`` to a plan status label."""
    name = type_name.casefold()
    if any(token in name for token in ("obsolete", "nieaktualn", "archiwal")):
        return "nieaktualny"
    if any(token in name for token in ("adoption", "przyjmow")):
        return "w trakcie przyjmowania"
    if any(token in name for token in ("elaboration", "opracow", "projekt", "sporzadzan")):
        return "w opracowaniu"
    if any(token in name for token in ("legalforce", "obowiazujac", "obowiązując", "uchwalon")):
        return "prawnie wiążący lub realizowany"
    return ""


def _uchwala_from(text: str | None) -> str | None:
    if not text:
        return None
    match = _UCHWALA.search(text)
    return match.group(1).strip() if match else None


def _urls(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    urls: list[str] = []
    for match in _URL.finditer(value):
        url = match.group(0).rstrip(".,;)")
        if url and url not in urls:
            urls.append(url)
    return tuple(urls)


def _fields(feature: etree._Element) -> dict[str, str]:
    """Direct text children of a feature, keyed by local name, geometry excluded."""
    values: dict[str, str] = {}
    for child in feature:
        if not isinstance(child.tag, str):
            continue
        name = _local_name(child.tag)
        if name.casefold() in _GEOMETRY_NAMES:
            continue
        text = (child.text or "").strip()
        if text:
            values.setdefault(name, text)
    return values


def _gml_id(feature: etree._Element) -> str | None:
    for key, value in feature.attrib.items():
        if _local_name(key).casefold() == "id" and value.strip():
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


def _local_name(tag: str) -> str:
    """Strip the ``{namespace}`` and any literal prefix from an XML name."""
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _namespace(tag: str) -> str:
    if tag.startswith("{") and "}" in tag:
        return tag[1:].split("}", 1)[0]
    return ""


__all__ = [
    "DEFAULT_TIMEOUT",
    "DEFAULT_TYPE_BATCH",
    "PLAN_KINDS",
    "CapabilitiesCache",
    "FeatureType",
    "PlanKind",
    "default_capabilities_cache_dir",
    "fetch_capabilities",
    "get_feature_params",
    "parse_feature_types",
    "resolve_plans",
    "resolve_zones",
    "select_act_types",
    "select_zone_types",
]
