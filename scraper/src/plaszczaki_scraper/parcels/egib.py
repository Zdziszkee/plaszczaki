"""EGiB land-use lookups: national WFS first, KIEG WMS as the fallback."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree

from pyproj import Transformer

from plaszczaki_scraper.parcels.client import ParcelClient
from plaszczaki_scraper.parcels.codes import normalize_land_use
from plaszczaki_scraper.parcels.config import ParcelConfig
from plaszczaki_scraper.parcels.uldk import lookup_parcel, lookup_parcel_wkt, point_to_2180

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LandObservation:
    """What a public register says about a parcel's land-use class."""

    land_use: str | None
    source: str
    source_date: str | None = None
    area_ha: float | None = None
    parcel_id: str | None = None
    region: str | None = None
    commune: str | None = None
    raw: dict[str, str] = field(default_factory=dict)


# EGiB publishes a parcel's classes as a list, e.g. "RV,RVI,ŁV,Br/RV".
# Composite classes use a slash ("Br/RV"), so both characters separate entries.
_CLASS_LIST_SEPARATOR = re.compile(r"[,;/]")


def _first_land_use(raw: object) -> str | None:
    """Return the first published land-use class from an EGiB class list.

    ``KLASOUZYTKI_EGIB`` (WFS) and ``Oznaczenie użytku`` / ``Oznaczenie
    konturu`` (KIEG) carry every class of the parcel: ``"RV,RVI,ŁV,Br/RV"``
    or ``"W/ŁIV,ŁIV"``. Older values are a single class. The first entry is
    recorded; the complete list stays in ``LandObservation.raw``. Nothing is
    inferred when the value is empty or explicitly unavailable.
    """
    text = str(raw or "").strip()
    if not text:
        return None
    for part in _CLASS_LIST_SEPARATOR.split(text):
        code = normalize_land_use(part)
        if code is not None:
            return code
    return None


def _number(value: object) -> float | None:
    text = str(value or "").strip().replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return parsed if parsed > 0 else None


def lookup_land_use_wfs(
    client: ParcelClient,
    config: ParcelConfig,
    parcel_id: str,
) -> LandObservation | None:
    """Read ``KLASOUZYTKI_EGIB`` from the national EGiB WFS for one parcel."""
    features = _wfs_features(client, config, _parcel_id_filter(parcel_id), count=1)
    if not features:
        return None
    properties = features[0].get("properties") or {}
    land_use = _first_land_use(properties.get("KLASOUZYTKI_EGIB"))
    if land_use is None:
        logger.debug(
            "EGiB WFS has the parcel %s but no land-use class (raw=%r)",
            parcel_id,
            properties.get("KLASOUZYTKI_EGIB"),
        )
        return None
    return LandObservation(
        land_use=land_use,
        source="egib_wfs",
        source_date=str(properties.get("DATA") or "") or None,
        area_ha=_number(properties.get("POLE_EWIDENYJNE")),
        parcel_id=str(properties.get("ID_DZIALKI") or "") or None,
        region=str(properties.get("NAZWA_OBREBU") or "") or None,
        commune=str(properties.get("NAZWA_GMINY") or "") or None,
        raw={str(key): str(value) for key, value in properties.items()},
    )


def _parcel_id_filter(parcel_id: str) -> str:
    return (
        "<Filter><PropertyIsEqualTo>"
        "<PropertyName>ID_DZIALKI</PropertyName>"
        f"<Literal>{parcel_id}</Literal>"
        "</PropertyIsEqualTo></Filter>"
    )


def _wfs_features(
    client: ParcelClient,
    config: ParcelConfig,
    filter_xml: str,
    *,
    count: int,
) -> list[dict[str, Any]]:
    """Query the national EGiB WFS, keeping only feature objects."""
    data = client.get_json(
        config.egib_url,
        params={
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": config.egib_type_name,
            "COUNT": count,
            "OUTPUTFORMAT": "application/json",
            "FILTER": filter_xml,
        },
    )
    features = data.get("features") if isinstance(data, dict) else None
    if not isinstance(features, list):
        return []
    return [feature for feature in features if isinstance(feature, dict)]


# --- exact parcel points --------------------------------------------------

# The EGiB WFS answers in the Polish national grid (EPSG:2180).
_FROM_2180 = Transformer.from_crs("EPSG:2180", "EPSG:4326", always_xy=True)

# Parcel reference text is free-form Polish. Numbers are collected as
# candidates (``446/3``, ``dziala 1034``, bare ``591/27``) and only later
# validated against the registry, so wording alone never decides. Context
# only ranks or drops the obvious non-parcels (shares, units, dates).
_PARCEL_NUMBER_ONLY = re.compile(r"\d{1,4}(?:/\d{1,4})?")
_NUMBER_TOKEN = re.compile(r"(?<![\d/])(\d{1,4}(?:/\d{1,4})?)(?![\d/])")
_PARCEL_KEYWORDS = re.compile(
    r"(?i)\b(?:dzia[łl]\w*|dz\.|parcel\w*|grunt\w*|nieruchomo[śs][ćc]\w*|"
    r"obr(?:ęb|eb)\w*|ewidenc\w*)\b"
)
_NUMBER_WORD = re.compile(r"(?i)(?:\bnumer\w*|\bnr\b\.?)")
_STREET_CONTEXT = re.compile(
    r"(?i)(?:\bul\b\.?|\bulic\w*|\blokal\w*|\bmieszk\w*|\bksi[ęe]g\w*|\bkw\b|"
    r"\bsygn\w*|\brepert\w*|\btel\b\.?|\btelefon\w*|\bfaks\b|\bkm\b)"
)
_SHARE_BEFORE = re.compile(
    r"(?i)(?:\budzia[łl]\w*|\budzial\w*|\bcz[ęe][śs][ćc]\w*)\s*[:\-]?\s*"
    r"(?:wynosz\w*\s*)?(?:w\s+)?(?:wysoko[śs]ci\s*)?$"
)
_UNIT_AFTER = re.compile(
    r"^\s*(?:%|z[łl]\.?|\bpln\b|\bm2\b|m²|m\^2|\bha\b|\bar\b|\btys\b\.?|"
    r"\bmln\b|\bkm\b|\bmkw\b|\bpunkt\w*|\bos\.|\brok\b|\br\.(?:\s|$))"
)
_OBREB_FORWARD = re.compile(
    r"(?i:\bobr(?:ęb|eb)\w*|\bobr\b\.?)\s*"
    r"(?i:(?:ewidencyjn\w*)\s*)?"
    r"[:\-]?\s*"
    r"([A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]*(?:[ \-][A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]*){0,3})"
)
_OBREB_BACKWARD = re.compile(
    r"([A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]*(?:[ \-][A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż]*){0,2})"
    r"\s*\(?\s*(?i:\b(?:obr(?:ęb|eb)\w*|obr\.))"
)


@dataclass(frozen=True, slots=True)
class ParcelReference:
    """Parcel numbers and obręb named (or implied) by listing text."""

    numbers: tuple[str, ...]
    obreb: str | None
    obreb_variants: tuple[str, ...] = ()


def normalize_parcel_number(value: object) -> str:
    text = "".join(str(value or "").split())
    return "/".join(part.lstrip("0") or "0" for part in text.split("/"))


def obreb_variants(name: str | None) -> tuple[str, ...]:
    """Candidate obręb names from a captured phrase, longest first."""
    if not name:
        return ()
    cleaned = " ".join(name.replace(",", " ").split()).strip(" .;:-")
    if not cleaned:
        return ()
    words = cleaned.split(" ")
    variants: list[str] = []
    for count in range(len(words), 0, -1):
        candidate = " ".join(words[:count])
        if candidate not in variants:
            variants.append(candidate)
    return tuple(variants)


def _has_foreign_neighbours(text: str, start: int, end: int) -> bool:
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    if before in ".," and start >= 2 and text[start - 2].isdigit():
        return True
    if after in ".," and end + 1 < len(text) and text[end + 1].isdigit():
        return True
    if before == "-" and start >= 2 and text[start - 2].isdigit():
        return True
    return after == "-" and end + 1 < len(text) and text[end + 1].isdigit()


def _number_score(text: str, start: int, end: int, token: str) -> int | None:
    if _has_foreign_neighbours(text, start, end):
        return None
    before = text[max(0, start - 48) : start]
    after = text[end : end + 24]
    if _SHARE_BEFORE.search(before) or _UNIT_AFTER.match(after):
        return None
    score = 2 if "/" in token else 0
    near_before = before[-24:]
    has_parcel_context = _PARCEL_KEYWORDS.search(near_before) is not None
    if has_parcel_context:
        score += 4
    elif _PARCEL_KEYWORDS.search(before):
        score += 2
    if _NUMBER_WORD.search(before[-16:]):
        score += 2 if re.search(r"(?i)\bnumer", before[-16:]) else 1
    if _STREET_CONTEXT.search(before[-16:]):
        score -= 2
    if (
        len(token) == 4
        and token.isdigit()
        and 1900 <= int(token) <= 2099
        and not has_parcel_context
    ):
        return None
    return score


def _number_candidates(text: str) -> list[str]:
    best: dict[str, int] = {}
    order: dict[str, int] = {}
    for match in _NUMBER_TOKEN.finditer(text):
        token = match.group(1)
        score = _number_score(text, match.start(1), match.end(1), token)
        if score is None or score < 2:
            continue
        normalized = normalize_parcel_number(token)
        previous = best.get(normalized)
        if previous is None:
            best[normalized] = score
            order[normalized] = match.start()
        elif score > previous:
            best[normalized] = score
    ranked = sorted(best, key=lambda token: (-best[token], order[token]))
    return ranked[:5]


def _obreb_from_text(text: str) -> str | None:
    match = _OBREB_FORWARD.search(text) or _OBREB_BACKWARD.search(text)
    if match is None:
        return None
    variants = obreb_variants(match.group(1))
    return variants[0] if variants else None


def _llm_reference(extracted_facts: Any) -> tuple[list[str], str | None]:
    if not isinstance(extracted_facts, dict):
        return [], None
    parcel = extracted_facts.get("parcel")
    if not isinstance(parcel, dict):
        return [], None
    numbers: list[str] = []
    raw_numbers = parcel.get("numbers")
    if isinstance(raw_numbers, list):
        for item in raw_numbers[:6]:
            text = "".join(str(item or "").split())
            if _PARCEL_NUMBER_ONLY.fullmatch(text):
                numbers.append(normalize_parcel_number(text))
    raw_obreb = parcel.get("obreb")
    obreb = raw_obreb.strip() if isinstance(raw_obreb, str) and raw_obreb.strip() else None
    return numbers, obreb


def parcel_references(
    *texts: str | None,
    extracted_facts: dict[str, Any] | None = None,
) -> ParcelReference:
    """Extract parcel number candidates and an obręb from listing text.

    Keywords are hints, never requirements: bare ``591/27`` or ``dziala
    1034`` are candidates too. LLM-extracted parcel fields are merged in as
    another source and the registry lookup validates every number.
    """
    joined = " \n ".join(text for text in texts if text)
    numbers = _number_candidates(joined)
    obreb = _obreb_from_text(joined)
    llm_numbers, llm_obreb = _llm_reference(extracted_facts)
    for number in llm_numbers:
        if number not in numbers:
            numbers.append(number)
    numbers = numbers[:5]
    if obreb is None:
        obreb = llm_obreb
    return ParcelReference(
        numbers=tuple(numbers),
        obreb=obreb,
        obreb_variants=obreb_variants(obreb),
    )


def parcel_number_from_title(title: str | None) -> str | None:
    """The first parcel number a title like ``Działka nr 90`` refers to."""
    if not title:
        return None
    reference = parcel_references(title)
    return reference.numbers[0] if reference.numbers else None


def _ring_centroid(ring: list[Any]) -> tuple[float, float, float]:
    """Absolute area and centroid of one ring in EPSG:2180."""
    area = 0.0
    cx = 0.0
    cy = 0.0
    count = len(ring)
    for index in range(count):
        x1, y1 = ring[index][:2]
        x2, y2 = ring[(index + 1) % count][:2]
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    area /= 2.0
    if area == 0.0:
        return 0.0, 0.0, 0.0
    return abs(area), cx / (6.0 * area), cy / (6.0 * area)


def _centroid(geometry: dict[str, Any]) -> tuple[float, float] | None:
    """Area-weighted centroid of a GeoJSON Polygon/MultiPolygon in EPSG:2180."""
    kind = str(geometry.get("type") or "")
    coordinates = geometry.get("coordinates")
    if not isinstance(coordinates, list):
        return None
    if kind == "Polygon":
        polygons = [coordinates]
    elif kind == "MultiPolygon":
        polygons = coordinates
    else:
        return None

    total = 0.0
    cx = 0.0
    cy = 0.0
    for polygon in polygons:
        if not isinstance(polygon, list) or not polygon or not isinstance(polygon[0], list):
            continue
        weight, x, y = _ring_centroid(polygon[0])
        total += weight
        cx += weight * x
        cy += weight * y
    if total <= 0.0:
        return None
    return cx / total, cy / total


def _feature_point(feature: dict[str, Any]) -> tuple[float, float] | None:
    geometry = feature.get("geometry")
    if not isinstance(geometry, dict):
        return None
    point = _centroid(geometry)
    if point is None:
        return None
    lng, lat = _FROM_2180.transform(*point)
    return float(lat), float(lng)


_WKT_PREFIX = re.compile(r"^\s*SRID=\d+\s*;\s*", re.IGNORECASE)
_WKT_HEADER = re.compile(r"^\s*(MULTI)?POLYGON\s*(?=\()", re.IGNORECASE)
_WKT_TOKEN = re.compile(r"[(),]|[^\s(),]+")


def _wkt_polygons(wkt: str) -> list[list[list[float]]]:
    """Parse a WKT (Multi)Polygon into polygons of rings of x,y floats."""
    text = _WKT_PREFIX.sub("", wkt, count=1)
    header = _WKT_HEADER.match(text)
    if header is None:
        return []
    is_multi = header.group(1) is not None
    root: list[object] = []
    stack: list[list[object]] = [root]
    for token in _WKT_TOKEN.findall(text[header.end() :]):
        if token == "(":
            child: list[object] = []
            stack[-1].append(child)
            stack.append(child)
        elif token == ")":
            if len(stack) == 1:
                return []
            stack.pop()
        elif token == ",":
            continue
        else:
            try:
                stack[-1].append(float(token))
            except ValueError:
                return []
    if not root or not isinstance(root[0], list):
        return []
    raw = root[0]
    candidates: list[object] = raw if is_multi else [raw]
    polygons: list[list[list[float]]] = []
    for polygon in candidates:
        if not isinstance(polygon, list):
            continue
        rings: list[list[float]] = []
        for ring in polygon:
            if not isinstance(ring, list):
                rings = []
                break
            values: list[float] = []
            for value in ring:
                if not isinstance(value, float):
                    values = []
                    break
                values.append(value)
            if not values:
                rings = []
                break
            rings.append(values)
        if rings:
            polygons.append(rings)
    return polygons


def _ring_points(ring: list[float]) -> list[tuple[float, float]] | None:
    if len(ring) < 6 or len(ring) % 2:
        return None
    return [(ring[index], ring[index + 1]) for index in range(0, len(ring), 2)]


def _wkt_centroid(wkt: str) -> tuple[float, float] | None:
    """Area-weighted centroid in EPSG:2180 of a WKT (Multi)Polygon."""
    total = 0.0
    cx = 0.0
    cy = 0.0
    for polygon in _wkt_polygons(wkt):
        exterior = _ring_points(polygon[0])
        if exterior is None:
            continue
        outer_weight, ox, oy = _ring_centroid(exterior)
        if outer_weight <= 0.0:
            continue
        holes_weight = 0.0
        holes_cx = 0.0
        holes_cy = 0.0
        for hole_ring in polygon[1:]:
            hole = _ring_points(hole_ring)
            if hole is None:
                continue
            weight, hx, hy = _ring_centroid(hole)
            holes_weight += weight
            holes_cx += weight * hx
            holes_cy += weight * hy
        weight = outer_weight - holes_weight
        if weight <= 0.0:
            continue
        total += weight
        cx += outer_weight * ox - holes_cx
        cy += outer_weight * oy - holes_cy
    if total <= 0.0:
        return None
    return cx / total, cy / total


def lookup_parcel_point(
    client: ParcelClient,
    config: ParcelConfig,
    parcel_id: str,
) -> tuple[float, float] | None:
    """Exact WGS84 point (parcel centroid) for one EGiB parcel id."""
    for feature in _wfs_features(client, config, _parcel_id_filter(parcel_id), count=1):
        point = _feature_point(feature)
        if point is not None:
            return point
    # Some powiats publish polygons in ULDK but omit geometry in the national
    # EGiB WFS (or vice versa), so use ULDK's WKT as a fallback.
    wkt = lookup_parcel_wkt(client, config, parcel_id)
    centroid = _wkt_centroid(wkt) if wkt else None
    if centroid is None:
        return None
    lng, lat = _FROM_2180.transform(*centroid)
    return float(lat), float(lng)


def lookup_parcel_point_by_number(
    client: ParcelClient,
    config: ParcelConfig,
    lat: float,
    lng: float,
    number: str,
) -> tuple[float, float] | None:
    """Exact WGS84 point of ``działka nr N`` near a known point.

    The obręb comes from the parcel that contains the point (ULDK), then the
    national EGiB WFS is asked for parcels of that obręb whose id starts with
    N. Only one unambiguous exact number (``90``, not ``90/1``) is used.
    """
    identity = lookup_parcel(client, config, lat, lng)
    if identity is None:
        return None
    parts = identity.parcel_id.split(".")
    if len(parts) < 3:
        return None
    obreb = ".".join(parts[:2])
    wanted = normalize_parcel_number(number)
    filter_xml = (
        '<Filter><PropertyIsLike wildCard="*" singleChar="?" escapeChar="!">'
        "<PropertyName>ID_DZIALKI</PropertyName>"
        f"<Literal>{obreb}.{number}*</Literal>"
        "</PropertyIsLike></Filter>"
    )
    matches = [
        feature
        for feature in _wfs_features(client, config, filter_xml, count=100)
        if normalize_parcel_number((feature.get("properties") or {}).get("NUMER_DZIALKI")) == wanted
    ]
    if len(matches) != 1:
        return None
    return _feature_point(matches[0])


def _layer_attributes(layer: ElementTree.Element) -> dict[str, str]:
    attributes: dict[str, str] = {}
    for node in layer.iter():
        if not node.tag.endswith("Attribute"):
            continue
        name = (node.get("Name") or "").strip()
        if name:
            attributes[name] = (node.text or "").strip()
    return attributes


def _normalize_parcel_id(value: object) -> str:
    return "".join(str(value or "").split()).strip()


def lookup_land_use_kieg(
    client: ParcelClient,
    config: ParcelConfig,
    lat: float,
    lng: float,
    *,
    parcel_id: str | None = None,
) -> LandObservation | None:
    """Ask KIEG what land-use class (or classification contour) sits at a point."""
    x, y = point_to_2180(lat, lng)
    half = 25.0
    layers = ",".join(config.kieg_layers)
    payload = client.get_text(
        config.kieg_url,
        params={
            "SERVICE": "WMS",
            "VERSION": "1.1.1",
            "REQUEST": "GetFeatureInfo",
            "LAYERS": layers,
            "QUERY_LAYERS": layers,
            "SRS": "EPSG:2180",
            "BBOX": f"{x - half:.2f},{y - half:.2f},{x + half:.2f},{y + half:.2f}",
            "WIDTH": 50,
            "HEIGHT": 50,
            "X": 25,
            "Y": 25,
            "INFO_FORMAT": "text/xml",
            "FORMAT": "image/png",
        },
    )
    try:
        root = ElementTree.fromstring(payload)
    except ElementTree.ParseError:
        logger.debug("KIEG returned non-XML for %.5f,%.5f", lat, lng)
        return None

    for layer in root.iter():
        if not layer.tag.endswith("Layer"):
            continue
        attributes = _layer_attributes(layer)
        found_id = _normalize_parcel_id(attributes.get("Identyfikator działki"))
        if parcel_id and found_id and found_id != _normalize_parcel_id(parcel_id):
            continue
        land_use = _first_land_use(attributes.get("Oznaczenie użytku")) or _first_land_use(
            attributes.get("Oznaczenie konturu")
        )
        if land_use is None:
            continue
        return LandObservation(
            land_use=land_use,
            source="kieg_wms",
            source_date=attributes.get("Data publikacji danych") or None,
            area_ha=_number(attributes.get("Pole pow. w ewidencji gruntów (ha)")),
            parcel_id=found_id or None,
            region=attributes.get("Nazwa obrębu") or None,
            commune=attributes.get("Nazwa gminy") or None,
            raw=attributes,
        )
    return None


def resolve_land_use(
    client: ParcelClient,
    config: ParcelConfig,
    *,
    parcel_id: str | None,
    lat: float,
    lng: float,
) -> LandObservation | None:
    """Try the national WFS, then KIEG when the attribute is not published."""
    if parcel_id:
        try:
            observation = lookup_land_use_wfs(client, config, parcel_id)
        except Exception:
            logger.warning("EGiB WFS lookup failed for %s", parcel_id, exc_info=True)
        else:
            if observation is not None:
                return observation
    try:
        observation = lookup_land_use_kieg(client, config, lat, lng, parcel_id=parcel_id)
    except Exception:
        logger.warning("KIEG lookup failed for %.5f,%.5f", lat, lng, exc_info=True)
        observation = None
    if observation is not None or not parcel_id:
        return observation
    # Some starostwa publish the class only in their own EGiB WMS.
    try:
        from plaszczaki_scraper.parcels.egib_powiat import lookup_land_use_powiat

        return lookup_land_use_powiat(
            client,
            parcel_id=parcel_id,
            lat=lat,
            lng=lng,
        )
    except Exception:
        logger.warning("powiat EGiB WMS lookup failed for %s", parcel_id, exc_info=True)
        return None
