"""EGiB land-use lookups: national WFS first, KIEG WMS as the fallback."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from xml.etree import ElementTree

from plaszczaki_scraper.parcels.client import ParcelClient
from plaszczaki_scraper.parcels.codes import normalize_land_use
from plaszczaki_scraper.parcels.config import ParcelConfig
from plaszczaki_scraper.parcels.uldk import point_to_2180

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
    filter_xml = (
        "<Filter><PropertyIsEqualTo>"
        "<PropertyName>ID_DZIALKI</PropertyName>"
        f"<Literal>{parcel_id}</Literal>"
        "</PropertyIsEqualTo></Filter>"
    )
    data = client.get_json(
        config.egib_url,
        params={
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": config.egib_type_name,
            "COUNT": 1,
            "OUTPUTFORMAT": "application/json",
            "FILTER": filter_xml,
        },
    )
    features = data.get("features") if isinstance(data, dict) else None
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
