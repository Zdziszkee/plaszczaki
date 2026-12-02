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


@dataclass(frozen=True, slots=True)
class PlanSourceDiagnostic:
    """The outcome of one plan source attempt, safe to aggregate in a report."""

    provider: str
    url: str
    status: DiagnosticStatus
    reason: str = ""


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
        version, layers, crs = _fetch_capabilities(client, wms_url, timeout=timeout, cache=cache)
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

    for layer_name, layer_title in layers[:5]:
        for info_format in _INFO_FORMATS:
            try:
                response = request_with_tls_fallback(
                    client,
                    "GET",
                    wms_url,
                    params=_feature_info_params(
                        version=version,
                        crs=crs,
                        lat=lat,
                        lng=lng,
                        layer=layer_name,
                        info_format=info_format,
                    ),
                    headers={
                        "User-Agent": user_agent(),
                        "Accept": "text/xml, text/html;q=0.8, text/plain;q=0.5, */*;q=0.1",
                    },
                    timeout=timeout,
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
                logger.debug("WMS %s returned a service exception", wms_url)
                break
            answered = True

            found = _acts_from_payload(
                text,
                content_type=response.headers.get("content-type", ""),
                kind=kind,
                layer_name=layer_name,
                layer_title=layer_title,
                source_url=wms_url,
            )
            if found:
                acts.extend(found)
                break
            if _is_blank(text):
                blanks += 1
                break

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
) -> tuple[str, tuple[tuple[str, str], ...], str]:
    payload = cache.get(wms_url) if cache is not None else None
    if payload is None:
        response = request_with_tls_fallback(
            client,
            "GET",
            wms_url,
            params={"SERVICE": "WMS", "REQUEST": "GetCapabilities"},
            headers={
                "User-Agent": user_agent(),
                "Accept": "text/xml, application/xml;q=0.9, */*;q=0.1",
            },
            timeout=timeout,
        )
        response.raise_for_status()
        payload = response.content
        if cache is not None and payload.strip():
            cache.put(wms_url, payload)
    return _parse_capabilities(payload)


def _parse_capabilities(payload: bytes) -> tuple[str, tuple[tuple[str, str], ...], str]:
    root = etree.fromstring(payload)
    version = (root.get("version") or "1.3.0").strip()
    layers: dict[str, str] = {}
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
        if not layer_name:
            continue
        title = _direct_text(element, "Title") or ""
        abstract = _direct_text(element, "Abstract") or ""
        haystack = f"{layer_name} {title} {abstract}".casefold()
        if any(token in haystack for token in _LAYER_TOKENS):
            layers.setdefault(layer_name, title)
    return version, tuple(layers.items()), _preferred_crs(crs_values)


def _preferred_crs(values: list[str]) -> str:
    """Pick the CRS with the least ambiguous axis order for a point query."""
    joined = " ".join(values).upper()
    for code in ("3857", "2180", "4326"):
        if code in joined:
            return f"EPSG:{code}"
    if "CRS:84" in joined:
        return "CRS:84"
    return "EPSG:3857"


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
        "X": "50",
        "Y": "50",
        "BBOX": ",".join(f"{value:.6f}" for value in bbox),
        "INFO_FORMAT": info_format,
        "FORMAT": "image/png",
        "FEATURE_COUNT": "10",
    }
    if version.startswith("1.3"):
        params["CRS"] = crs
    else:
        params["SRS"] = crs
    return params


def _point_bbox(
    lat: float,
    lng: float,
    *,
    crs: str,
    version: str,
) -> tuple[float, float, float, float]:
    if crs in {"EPSG:3857", "EPSG:2180"}:
        x, y = _transform(lat, lng, crs)
        half = 25.0
        return x - half, y - half, x + half, y + half
    half = 0.0005
    if crs == "EPSG:4326" and version.startswith("1.3"):
        return lat - half, lng - half, lat + half, lng + half
    return lng - half, lat - half, lng + half, lat + half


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
    pairs = _attribute_pairs(text, content_type=content_type)
    if not pairs:
        return []

    uchwala = _pick(pairs, ("uchwal", "nruchwaly"))
    title = _pick(pairs, ("tytul", "title")) or _pick(pairs, ("nazwaplan", "nazwaplanu"))
    act_id = _pick(pairs, ("identyfikator", "idii", "iip", "planid", "idplanu"))
    if not act_id:
        act_id = _pick_exact(pairs, ("id", "numer", "kod"))
    status = _pick(pairs, ("status", "stan", "obowiaz")) or ""
    valid_from = _pick(pairs, ("obowiazujeod", "dataod", "validfrom")) or _pick_exact(
        pairs, ("od",)
    )
    valid_to = _pick(pairs, ("obowiazujedo", "datado", "validto")) or _pick_exact(pairs, ("do",))

    if not any((uchwala, title, act_id)):
        return []

    identity = act_id or uchwala or title
    assert identity is not None  # guarded by the check above
    return [
        PlanAct(
            id=identity,
            title=title or layer_title or layer_name,
            uchwala=uchwala,
            status=status,
            valid_from=valid_from,
            valid_to=valid_to,
            kind=cast("PlanKind", kind),
            source_url=source_url,
        )
    ]


def _attribute_pairs(text: str, *, content_type: str) -> dict[str, str]:
    lowered_type = content_type.casefold()
    stripped = text.lstrip()
    pairs: dict[str, str] = {}
    if "html" in lowered_type or (stripped[:1] == "<" and "xml" not in lowered_type):
        try:
            pairs = _html_pairs(text)
        except Exception:
            pairs = {}
    if not pairs and stripped.startswith("<"):
        try:
            pairs = _xml_pairs(text)
        except Exception:
            pairs = {}
    if not pairs:
        pairs = _plain_pairs(text)
    return pairs


def _xml_pairs(text: str) -> dict[str, str]:
    root = etree.fromstring(text.encode("utf-8"))
    pairs: dict[str, str] = {}
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        name = _local_name(element.tag)
        folded = _fold_key(name)
        if folded in {"attribute", "field", "property", "item"}:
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
        if not value:
            continue
        folded = _fold_key(key)
        if any(fragment in folded for fragment in fragments):
            return value.strip()
    return None


def _pick_exact(pairs: dict[str, str], names: tuple[str, ...]) -> str | None:
    for key, value in pairs.items():
        if value and _fold_key(key) in names:
            return value.strip()
    return None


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
