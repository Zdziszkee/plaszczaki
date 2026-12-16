"""ULDK point-to-parcel lookup (GUGiK)."""

from __future__ import annotations

from dataclasses import dataclass

from pyproj import Transformer

from plaszczaki_scraper.parcels.client import ParcelClient, ParcelFetchError
from plaszczaki_scraper.parcels.config import ParcelConfig

_RESULT_FIELDS = ("id", "parcel", "region", "commune", "county", "voivodeship", "datasource")


@dataclass(frozen=True, slots=True)
class ParcelIdentity:
    parcel_id: str
    parcel_number: str | None
    region: str | None
    commune: str | None
    county: str | None
    voivodeship: str | None
    datasource: str | None

    @property
    def teryt(self) -> str | None:
        """Six-digit gmina prefix, the key used by the plan registry."""
        prefix = self.parcel_id.split("_", 1)[0]
        return prefix if len(prefix) >= 6 else None


# always_xy keeps the target coordinate order (X, Y), which is what ULDK expects.
_TO_2180 = Transformer.from_crs("EPSG:4326", "EPSG:2180", always_xy=True)


def point_to_2180(lat: float, lng: float) -> tuple[float, float]:
    return _TO_2180.transform(lng, lat)


def _identity_from_line(line: str) -> ParcelIdentity | None:
    values = [value.strip() for value in line.split("|")]
    values += [""] * (len(_RESULT_FIELDS) - len(values))
    record = dict(zip(_RESULT_FIELDS, values, strict=False))
    parcel_id = record["id"]
    if not parcel_id:
        return None
    return ParcelIdentity(
        parcel_id=parcel_id,
        parcel_number=record["parcel"] or None,
        region=record["region"] or None,
        commune=record["commune"] or None,
        county=record["county"] or None,
        voivodeship=record["voivodeship"] or None,
        datasource=record["datasource"] or None,
    )


def lookup_parcel(
    client: ParcelClient,
    config: ParcelConfig,
    lat: float,
    lng: float,
) -> ParcelIdentity | None:
    """Resolve WGS84 coordinates to the cadastral parcel that contains them."""
    x, y = point_to_2180(lat, lng)
    payload = client.get_text(
        config.uldk_url,
        params={
            "request": "GetParcelByXY",
            "xy": f"{x:.2f},{y:.2f},2180",
            "srid": 2180,
            "result": ",".join(_RESULT_FIELDS),
        },
    )
    lines = [line for line in payload.splitlines() if line.strip()]
    if not lines:
        return None
    if not lines[0].lstrip("\ufeff").strip().startswith("0"):
        return None
    if len(lines) < 2:
        raise ParcelFetchError("ULDK returned a status without a result line")
    return _identity_from_line(lines[1])


def lookup_parcel_wkt(
    client: ParcelClient,
    config: ParcelConfig,
    parcel_id: str,
) -> str | None:
    """Parcel boundary as WKT (EPSG:2180), when ULDK publishes it."""
    if not parcel_id:
        return None
    payload = client.get_text(
        config.uldk_url,
        params={
            "request": "GetParcelById",
            "id": parcel_id,
            "result": "id,geom_wkt",
        },
    )
    lines = [line for line in payload.splitlines() if line.strip()]
    if not lines or not lines[0].lstrip("\ufeff").strip().startswith("0"):
        return None
    if len(lines) < 2:
        return None
    values = lines[1].split("|", 1)
    if len(values) != 2:
        return None
    wkt = values[1].strip()
    if wkt.upper().startswith("SRID=") and ";" in wkt:
        wkt = wkt.split(";", 1)[1].strip()
    return wkt or None


def lookup_parcels_by_number(
    client: ParcelClient,
    config: ParcelConfig,
    region: str,
    number: str,
) -> list[ParcelIdentity]:
    """Resolve ``obręb name + parcel number`` to every matching parcel.

    ULDK answers with the number of parcels on the first line and one
    ``|``-separated parcel per following line. The same obręb name exists in
    many gminas, so callers must disambiguate the rows (gmina, distance).
    """
    name = " ".join(region.split())
    if not name or not number:
        return []
    payload = client.get_text(
        config.uldk_url,
        params={
            "request": "GetParcelByIdOrNr",
            "id": f"{name} {number}",
            "result": ",".join(_RESULT_FIELDS),
        },
    )
    lines = [line for line in payload.splitlines() if line.strip()]
    if not lines:
        return []
    header = lines[0].lstrip("\ufeff").strip()
    if not header.isdigit():
        # ULDK reports errors as a negative status with a message.
        return []
    count = int(header)
    if count <= 0:
        return []
    identities = [
        identity
        for identity in (_identity_from_line(line) for line in lines[1 : 1 + count])
        if identity is not None
    ]
    return identities
