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
    values = [value.strip() for value in lines[1].split("|")]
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
