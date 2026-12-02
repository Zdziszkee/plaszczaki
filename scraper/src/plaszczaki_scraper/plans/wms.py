"""Best-effort plan identities from gmina WMS GetFeatureInfo.

Whenever a gmina publishes only a rendered map service, the only machine-readable
answer left is the attribute table behind the plan layer. This module asks the
WMS for its capabilities, picks the layers that look like planning acts and
queries the point with ``GetFeatureInfo``. It deliberately refuses to invent an
act: a row is returned only when the response carries an identity such as a
uchwała number, a title or a plan identifier.

Blank raster answers ("brak szczegółowych informacji", "not queryable", ...) and
transport errors produce an empty list plus a :class:`PlanSourceDiagnostic`, and
never a fabricated plan.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any, Literal, cast
from urllib.parse import quote, urlencode

import httpx
from lxml import etree, html  # ty: ignore[missing-module-member]
from pyproj import Transformer

from plaszczaki_scraper.http import user_agent
from plaszczaki_scraper.plans.gison import PlanAct, PlanKind
from plaszczaki_scraper.plans.http import request_with_tls_fallback

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT = 30.0

DiagnosticStatus = Literal["ok", "empty", "error"]

#: Case-insensitive fragments that mark a layer as a planning act or zone.
_LAYER_TOKENS = ("mpzp", "plan", "stref", "akt")

#: CRS tried in order when capabilities advertise more than one. EPSG:3857 has
#: an unambiguous axis order; EPSG:2180/2177 are the native Polish grids and
#: EPSG:4326 is the universal last resort.
_CRS_PREFERENCE = ("EPSG:3857", "EPSG:2180", "EPSG:2177", "EPSG:4326", "CRS:84")

#: Projected CRS whose authority axis order is northing, easting. WMS 1.3.0
#: follows the authority order, WMS 1.1.1 always uses easting, northing.
_NORTHING_FIRST_CRS = frozenset({"EPSG:2176", "EPSG:2177", "EPSG:2178", "EPSG:2179", "EPSG:2180"})

#: Technical layer id embedded in an ArcGIS/Geopard layer Abstract, e.g.
#: ``[id=geopard.tereny]``.
_ABSTRACT_ID = re.compile(r"\[id\s*=\s*([^\]\s]+)\]", re.IGNORECASE)

#: GetFeatureInfo formats tried in order, most structured first.
_INFO_FORMATS = ("text/xml", "text/html", "text/plain")

_BLANK_MARKERS = (
    "brak szczegółowych informacji",
    "brak szczegolowych informacji",
    "brak danych",
    "brak informacji",
    "brak wynik",
    "no features were found",
    "no matching features",
    "no feature was found",
    "not queryable",
    "nie jest zapytywalna",
    "nie jest zapytywalny",
)

_IDENTITY_TOKENS = ("ServiceException", "ExceptionReport", "ExceptionText")

_NON_KEY_CHARS = re.compile(r"[^a-z0-9]+")
_PLAIN_PAIR = re.compile(r"^\s*([^:=]{1,80}?)\s*[:=]\s*(.+?)\s*$")
_DIACRITICS = str.maketrans("ąćęłńóśźż", "acelnoszz")

#: ArcGIS writes missing attributes as the literal string ``Null``.
_NULL_VALUES = frozenset({"null", "none"})

#: A resolution date (``datauchwalenia``) must never be read as a number.
_DATE_ONLY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

#: Generic response-page titles that are not plan names.
_WRAPPER_TITLES = frozenset(
    {
        "geoserver getfeatureinfo output",
        "getfeatureinfo results",
        "wms getfeatureinfo",
        "featureinfo",
        "mapserver getfeatureinfo",
    }
)


@dataclass(frozen=True, slots=True)
class PlanSourceDiagnostic:
    """The outcome of one plan source attempt, safe to aggregate in a report."""

    provider: str
    url: str
    status: DiagnosticStatus
    reason: str = ""


@dataclass(frozen=True, slots=True)
class _WmsLayer:
    """A candidate layer plus identifiers a server may prefer over its Name."""

    name: str
    title: str
    alternatives: tuple[str, ...] = ()


def resolve_wms_plans(
    client: httpx.Client,
    wms_url: str,
    *,
    lat: float,
    lng: float,
    kind: str,
    timeout: float = DEFAULT_TIMEOUT,
    provider: str = "wms",
    diagnostics: list[PlanSourceDiagnostic] | None = None,
    cache: Any = None,
) -> list[PlanAct]:
    """Return plan acts whose layer attributes can be read at one point.

    ``kind`` is carried through to :class:`PlanAct`; the WMS itself does not
    distinguish MPZP from POG. The function is intentionally forgiving: a
    broken endpoint yields ``[]`` and an ``error`` diagnostic instead of
    aborting a multi-source backfill. ``cache`` is an optional
    :class:`~plaszczaki_scraper.plans.generic_wfs.CapabilitiesCache`; WMS
    capabilities are large and change rarely, so a shared cache avoids
    re-downloading them for every listing in a gmina.
    """
    sink = diagnostics if diagnostics is not None else []

    try:
        version, layers, crs_candidates = _fetch_capabilities(
            client, wms_url, timeout=timeout, cache=cache
        )
    except Exception as exc:
        reason = _short_error(exc)
        logger.warning("WMS capabilities failed for %s: %s", wms_url, reason)
        sink.append(PlanSourceDiagnostic(provider, wms_url, "error", reason))
        return []

    if not layers:
        reason = "no mpzp/plan/stref/akt layer in capabilities"
        logger.debug("WMS %s: %s", wms_url, reason)
        sink.append(PlanSourceDiagnostic(provider, wms_url, "empty", reason))
        return []

    acts: list[PlanAct] = []
    answered = False
    errors = 0
    blanks = 0

    for layer in layers[:5]:
        # Some servers advertise a display name and only accept the technical
        # id from the Abstract (or the leaf layer name) in GetFeatureInfo.
        identifiers = (layer.name, *layer.alternatives)
        stop_layer = False
        for identifier in identifiers:
            if stop_layer:
                break
            for crs in crs_candidates:
                if stop_layer:
                    break
                understood = False
                for info_format in _INFO_FORMATS:
                    try:
                        response = _request_wms(
                            client,
                            wms_url,
                            _feature_info_params(
                                version=version,
                                crs=crs,
                                lat=lat,
                                lng=lng,
                                layer=identifier,
                                info_format=info_format,
                            ),
                            timeout=timeout,
                            headers={
                                "User-Agent": user_agent(),
                                "Accept": (
                                    "text/xml, text/html;q=0.8, text/plain;q=0.5, */*;q=0.1"
                                ),
                            },
                        )
                    except Exception as exc:
                        errors += 1
                        logger.debug("WMS GetFeatureInfo failed for %s: %s", wms_url, exc)
                        continue
                    if response.status_code >= 400:
                        errors += 1
                        logger.debug(
                            "WMS GetFeatureInfo %s returned HTTP %s",
                            wms_url,
                            response.status_code,
                        )
                        continue

                    text = response.text
                    if not text.strip():
                        continue

                    if _is_service_exception(text):
                        errors += 1
                        logger.debug(
                            "WMS %s rejected layer %r with a service exception",
                            wms_url,
                            identifier,
                        )
                        # The exception is independent of INFO_FORMAT, so a
                        # different CRS or layer identifier is the only useful
                        # next attempt.
                        break

                    understood = True
                    answered = True
                    if _is_blank(text):
                        blanks += 1
                        stop_layer = True
                        break
                    found = _acts_from_payload(
                        text,
                        content_type=response.headers.get("content-type", ""),
                        kind=kind,
                        layer_name=layer.name,
                        layer_title=layer.title,
                        source_url=wms_url,
                    )
                    if found:
                        acts.extend(found)
                        stop_layer = True
                        break
                    if _is_blank(text):
                        blanks += 1
                        stop_layer = True
                        break

                if understood:
                    # The server accepted this identifier and CRS; an empty or
                    # opaque answer is a real answer, not a reason to retry.
                    stop_layer = True

    acts = _dedupe_acts(acts)
    if acts:
        reason = f"{len(acts)} plan act(s) from {len(layers)} candidate layer(s)"
        logger.debug("WMS %s: %s", wms_url, reason)
        sink.append(PlanSourceDiagnostic(provider, wms_url, "ok", reason))
        return acts

    if not answered and errors:
        reason = "GetFeatureInfo failed for every candidate layer"
        logger.warning("WMS %s: %s", wms_url, reason)
        sink.append(PlanSourceDiagnostic(provider, wms_url, "error", reason))
        return []

    reason = "no plan identity in GetFeatureInfo"
    if blanks:
        reason = "blank or opaque answer from GetFeatureInfo"
    logger.debug("WMS %s: %s", wms_url, reason)
    sink.append(PlanSourceDiagnostic(provider, wms_url, "empty", reason))
    return []


def _fetch_capabilities(
    client: httpx.Client,
    wms_url: str,
    *,
    timeout: float,
    cache: Any = None,
) -> tuple[str, tuple[_WmsLayer, ...], tuple[str, ...]]:
    payload = cache.get(wms_url) if cache is not None else None
    if payload is None:
        response = _request_wms(
            client,
            wms_url,
            {"SERVICE": "WMS", "REQUEST": "GetCapabilities"},
            timeout=timeout,
            headers={
                "User-Agent": user_agent(),
                "Accept": "text/xml, application/xml;q=0.9, */*;q=0.1",
            },
        )
        response.raise_for_status()
        payload = response.content
        if cache is not None and payload.strip():
            cache.put(wms_url, payload)
    return _parse_capabilities(payload)


def _parse_capabilities(
    payload: bytes,
) -> tuple[str, tuple[_WmsLayer, ...], tuple[str, ...]]:
    root = etree.fromstring(payload)
    version = (root.get("version") or "1.3.0").strip()
    layers: list[_WmsLayer] = []
    seen: set[str] = set()
    crs_values: list[str] = []
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        name = _local_name(element.tag)
        if name in {"CRS", "SRS"} and (element.text or "").strip():
            crs_values.append((element.text or "").strip())
        if name != "Layer":
            continue
        layer_name = _direct_text(element, "Name")
        if not layer_name or layer_name in seen:
            continue
        title = _direct_text(element, "Title") or ""
        abstract = _direct_text(element, "Abstract") or ""
        haystack = f"{layer_name} {title} {abstract}".casefold()
        if not any(token in haystack for token in _LAYER_TOKENS):
            continue
        seen.add(layer_name)
        alternatives = (*_abstract_ids(abstract), *_child_layer_names(element))
        layers.append(
            _WmsLayer(
                name=layer_name,
                title=title,
                alternatives=tuple(
                    dict.fromkeys(
                        alternative
                        for alternative in alternatives
                        if alternative and alternative != layer_name
                    )
                ),
            )
        )
    return version, tuple(layers), _crs_candidates(crs_values)


def _abstract_ids(abstract: str) -> tuple[str, ...]:
    """Return the technical ids embedded in a Geopard/ArcGIS Abstract."""
    return tuple(match.group(1).strip() for match in _ABSTRACT_ID.finditer(abstract))


def _child_layer_names(element: etree._Element) -> tuple[str, ...]:
    """Return direct child layer names, i.e. the leaves of a group layer."""
    names: list[str] = []
    for child in element:
        if not isinstance(child.tag, str) or _local_name(child.tag) != "Layer":
            continue
        name = _direct_text(child, "Name")
        if name:
            names.append(name)
    return tuple(names)


def _crs_candidates(values: list[str]) -> tuple[str, ...]:
    """Order advertised CRS from most to least suitable for a point query."""
    normalized: list[str] = []
    for value in values:
        code = _canonical_crs(value)
        if code and code not in normalized:
            normalized.append(code)
    ordered = [code for code in _CRS_PREFERENCE if code in normalized]
    ordered.extend(code for code in normalized if code not in ordered)
    return tuple(ordered) or ("EPSG:3857",)


def _canonical_crs(value: str) -> str | None:
    text = value.strip()
    if not text:
        return None
    upper = text.upper()
    if upper == "CRS:84":
        return "CRS:84"
    if "EPSG" in upper:
        digits = re.findall(r"\d{4,6}", upper)
        if digits:
            return f"EPSG:{digits[-1]}"
    return text


def _request_wms(
    client: httpx.Client,
    url: str,
    params: dict[str, str],
    *,
    timeout: float,
    headers: dict[str, str],
) -> httpx.Response:
    """Send one WMS GET, keeping spaces as ``%20`` and never as ``+``.

    httpx encodes query spaces as ``+`` (form encoding), which ArcGIS/Geopard
    WMS facades reject with ``LayerNotDefined`` even though the advertised layer
    name is correct. OGC expects ``%20``, so values that need a space go through
    a pre-encoded query string; values without spaces keep the plain ``params``
    mapping (also what transport-level tests inspect).
    """
    if any(" " in value for value in params.values()):
        return request_with_tls_fallback(
            client,
            "GET",
            _build_url(url, params),
            headers=headers,
            timeout=timeout,
        )
    return request_with_tls_fallback(
        client,
        "GET",
        url,
        params=params,
        headers=headers,
        timeout=timeout,
    )


def _build_url(url: str, params: dict[str, str]) -> str:
    # Keep the delimiters WMS servers expect verbatim; only spaces (and other
    # unsafe characters) need encoding, and spaces must become %20, not '+'.
    query = urlencode(params, quote_via=quote, safe=",:/")
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{query}"


def _feature_info_params(
    *,
    version: str,
    crs: str,
    lat: float,
    lng: float,
    layer: str,
    info_format: str,
) -> dict[str, str]:
    bbox = _point_bbox(lat, lng, crs=crs, version=version)
    params = {
        "SERVICE": "WMS",
        "VERSION": version,
        "REQUEST": "GetFeatureInfo",
        "LAYERS": layer,
        "QUERY_LAYERS": layer,
        "STYLES": "",
        "WIDTH": "101",
        "HEIGHT": "101",
        "BBOX": ",".join(f"{value:.6f}" for value in bbox),
        "INFO_FORMAT": info_format,
        "FORMAT": "image/png",
        "FEATURE_COUNT": "10",
    }
    if version.startswith("1.3"):
        params["CRS"] = crs
        # WMS 1.3.0 renamed X/Y to I/J. ArcGIS accepts both, while a few older
        # 1.3.0 implementations still only read X/Y, so send both.
        params["I"] = "50"
        params["J"] = "50"
        params["X"] = "50"
        params["Y"] = "50"
    else:
        params["SRS"] = crs
        params["X"] = "50"
        params["Y"] = "50"
    return params


def _point_bbox(
    lat: float,
    lng: float,
    *,
    crs: str,
    version: str,
) -> tuple[float, float, float, float]:
    if crs == "CRS:84":
        half = 0.0005
        return lng - half, lat - half, lng + half, lat + half
    easting, northing = _transform(lat, lng, crs)
    if crs == "EPSG:4326":
        half = 0.0005
        if version.startswith("1.3"):
            return lat - half, lng - half, lat + half, lng + half
        return lng - half, lat - half, lng + half, lat + half
    half = 25.0
    if version.startswith("1.3") and crs in _NORTHING_FIRST_CRS:
        # WMS 1.3.0 uses the CRS authority axis order: northing, easting.
        return northing - half, easting - half, northing + half, easting + half
    return easting - half, northing - half, easting + half, northing + half


def _transform(lat: float, lng: float, crs: str) -> tuple[float, float]:
    transformer = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    return transformer.transform(lng, lat)


def _acts_from_payload(
    text: str,
    *,
    content_type: str,
    kind: str,
    layer_name: str,
    layer_title: str,
    source_url: str,
) -> list[PlanAct]:
    acts: list[PlanAct] = []
    for pairs in _attribute_groups(text, content_type=content_type):
        act = _act_from_pairs(
            pairs,
            kind=kind,
            layer_name=layer_name,
            layer_title=layer_title,
            source_url=source_url,
        )
        if act is not None:
            acts.append(act)
    return acts


def _act_from_pairs(
    pairs: dict[str, str],
    *,
    kind: str,
    layer_name: str,
    layer_title: str,
    source_url: str,
) -> PlanAct | None:
    if not pairs:
        return None

    uchwala = _pick_uchwala(pairs)
    title = _pick(pairs, ("tytul", "title"))
    if not title:
        title = _pick(pairs, ("nazwapelnaplanu",)) or _pick(
            pairs, ("nazwaskroconaplanu", "nazwaplanu", "nazwaplan")
        )
    act_id = _pick(
        pairs,
        ("identyfikator", "idii", "iip", "planid", "idplanu", "numerplanu"),
    )
    if not act_id:
        act_id = _pick_exact(pairs, ("id", "numer", "kod"))
    status = _pick(pairs, ("status", "stan", "obowiaz")) or ""
    valid_from = _pick(pairs, ("obowiazujeod", "dataod", "validfrom")) or _pick_exact(
        pairs, ("od",)
    )
    if not valid_from:
        valid_from = _pick(pairs, ("datawejsciawzyciewplanu", "datawejsciawzyciaplanu"))
    valid_to = _pick(pairs, ("obowiazujedo", "datado", "validto")) or _pick_exact(pairs, ("do",))
    if not valid_to:
        valid_to = _pick(pairs, ("datawygasnieciaplanu",))

    if title and _is_wrapper_title(title):
        title = None

    if not any((uchwala, title, act_id)):
        return None

    identity = act_id or uchwala or title
    assert identity is not None  # guarded by the check above
    return PlanAct(
        id=identity,
        title=title or layer_title or layer_name,
        uchwala=uchwala,
        status=status,
        valid_from=valid_from,
        valid_to=valid_to,
        kind=cast("PlanKind", kind),
        source_url=source_url,
    )


def _attribute_groups(text: str, *, content_type: str) -> list[dict[str, str]]:
    """Split a GetFeatureInfo answer into one attribute dict per feature.

    MapServer/GML emits repeated ``*_feature`` elements, while ArcGIS/Geopard
    emits repeated ``<FIELDS>`` elements or ``<FeatureInfo>`` field collections.
    HTML and plain-text answers carry a single record.
    """
    lowered_type = content_type.casefold()
    stripped = text.lstrip()
    if "html" in lowered_type or (stripped[:1] == "<" and "xml" not in lowered_type):
        try:
            html_pairs = _html_pairs(text)
        except Exception:
            html_pairs = {}
        if html_pairs:
            return [html_pairs]
    if stripped.startswith("<"):
        try:
            groups = _xml_groups(text)
        except Exception:
            groups = []
        if groups:
            return groups
    plain_pairs = _plain_pairs(text)
    return [plain_pairs] if plain_pairs else []


def _xml_groups(text: str) -> list[dict[str, str]]:
    root = etree.fromstring(text.encode("utf-8"))
    groups: list[dict[str, str]] = []
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        name = _local_name(element.tag)
        folded = _fold_key(name)
        if folded == "fields":
            attributes = {
                key.strip(): value.strip() for key, value in element.attrib.items() if value.strip()
            }
            if attributes:
                groups.append(attributes)
        elif folded == "featureinfo":
            fields = _esri_field_pairs(element)
            if fields:
                groups.append(fields)
        elif name.casefold().endswith("_feature") or folded == "feature":
            feature = _subtree_pairs(element)
            if feature:
                groups.append(feature)
    if groups:
        return groups
    fallback = _xml_pairs(text)
    return [fallback] if fallback else []


def _esri_field_pairs(element: etree._Element) -> dict[str, str]:
    """Read ArcGIS raw-XML ``<FeatureInfo><Field><FieldName/FieldValue>``."""
    pairs: dict[str, str] = {}
    for field in element:
        if not isinstance(field.tag, str) or _fold_key(_local_name(field.tag)) != "field":
            continue
        key = _direct_text(field, "FieldName") or field.get("name")
        value = _direct_text(field, "FieldValue") or field.get("value")
        if key and value:
            pairs.setdefault(key.strip(), value.strip())
    return pairs


def _subtree_pairs(element: etree._Element) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for child in element.iterdescendants():
        if not isinstance(child.tag, str) or len(child):
            continue
        value = (child.text or "").strip()
        if value:
            pairs.setdefault(_local_name(child.tag), value)
    return pairs


def _xml_pairs(text: str) -> dict[str, str]:
    """Flatten an XML answer when no repeated feature element is present."""
    root = etree.fromstring(text.encode("utf-8"))
    pairs: dict[str, str] = {}
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        name = _local_name(element.tag)
        folded = _fold_key(name)
        if folded == "fields":
            for key, value in element.attrib.items():
                if value.strip():
                    pairs.setdefault(key.strip(), value.strip())
            continue
        if folded == "field":
            key = _direct_text(element, "FieldName") or element.get("name")
            value = _direct_text(element, "FieldValue") or element.get("value")
            if key and value:
                pairs.setdefault(key.strip(), value.strip())
            continue
        if folded in {"attribute", "property", "item"}:
            key = element.get("name") or element.get("key")
            if not key:
                continue
            value = element.get("value")
            if value is None:
                value = " ".join(part.strip() for part in element.itertext() if part.strip())
            if value:
                pairs.setdefault(key.strip(), value.strip())
        if len(element) == 0:
            value = (element.text or "").strip()
            if value and name:
                pairs.setdefault(name, value)
    return pairs


def _html_pairs(text: str) -> dict[str, str]:
    document = html.fromstring(text)
    pairs: dict[str, str] = {}
    for row in document.iter():
        if _local_name(row.tag) != "tr":
            continue
        cells = [
            " ".join(part.strip() for part in cell.itertext() if part.strip())
            for cell in row
            if isinstance(cell.tag, str) and _local_name(cell.tag) in {"td", "th"}
        ]
        cells = [cell for cell in cells if cell]
        if len(cells) >= 2:
            pairs.setdefault(cells[0], cells[1])
    for element in document.iter():
        if not isinstance(element.tag, str):
            continue
        folded = _fold_key(_local_name(element.tag))
        if folded in {"attribute", "field"}:
            key = element.get("name") or element.get("key")
            if key:
                value = element.get("value") or " ".join(
                    part.strip() for part in element.itertext() if part.strip()
                )
                if value:
                    pairs.setdefault(key.strip(), value.strip())
    return pairs


def _plain_pairs(text: str) -> dict[str, str]:
    pairs: dict[str, str] = {}
    for line in text.splitlines():
        match = _PLAIN_PAIR.match(line)
        if match:
            pairs.setdefault(match.group(1).strip(), match.group(2).strip())
    return pairs


def _pick(pairs: dict[str, str], fragments: tuple[str, ...]) -> str | None:
    for key, value in pairs.items():
        if not value or _is_nullish(value):
            continue
        folded = _fold_key(key)
        if any(fragment in folded for fragment in fragments):
            return value.strip()
    return None


def _pick_exact(pairs: dict[str, str], names: tuple[str, ...]) -> str | None:
    for key, value in pairs.items():
        if value and not _is_nullish(value) and _fold_key(key) in names:
            return value.strip()
    return None


def _pick_uchwala(pairs: dict[str, str]) -> str | None:
    """Pick a resolution number, never its publication or adoption date."""
    for key, value in pairs.items():
        if not value or _is_nullish(value):
            continue
        folded = _fold_key(key)
        if "uchwal" not in folded:
            continue
        if any(token in folded for token in ("data", "dziennik", "link", "www", "url")):
            continue
        candidate = value.strip()
        if _DATE_ONLY.match(candidate):
            continue
        return candidate
    return None


def _is_wrapper_title(value: str) -> bool:
    return re.sub(r"\s+", " ", value).strip().casefold() in _WRAPPER_TITLES


def _is_nullish(value: str) -> bool:
    return value.strip().casefold() in _NULL_VALUES


def _is_blank(text: str) -> bool:
    folded = text.casefold()
    return any(marker in folded for marker in _BLANK_MARKERS)


def _is_service_exception(text: str) -> bool:
    head = text[:2000]
    return any(token in head for token in _IDENTITY_TOKENS)


def _dedupe_acts(acts: list[PlanAct]) -> list[PlanAct]:
    seen: set[tuple[str, str, str]] = set()
    result: list[PlanAct] = []
    for act in acts:
        key = (
            _fold_key(act.uchwala or ""),
            _fold_key(act.title),
            _fold_key(act.id),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(act)
    return result


def _direct_text(element: etree._Element, name: str) -> str | None:
    for child in element:
        if not isinstance(child.tag, str) or _local_name(child.tag) != name:
            continue
        value = (child.text or "").strip()
        if value:
            return value
    return None


def _local_name(tag: object) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].rsplit(":", 1)[-1]


def _fold_key(value: str) -> str:
    folded = value.casefold().translate(_DIACRITICS)
    return _NON_KEY_CHARS.sub("", folded)


def _short_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]


__all__ = [
    "DEFAULT_TIMEOUT",
    "PlanSourceDiagnostic",
    "resolve_wms_plans",
]
