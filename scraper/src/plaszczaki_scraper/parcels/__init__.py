"""Parcel identity, land-use class and local-plan lookups for plot listings.

The module talks to three public services:

* ULDK (GUGiK) resolves a point to a cadastral parcel identifier and geometry.
* EGiB WFS/KIEG resolves that parcel to its land-use class (``OFU``).
* the Rejestr Urbanistyczny resolves a parcel to the local plans covering it.

Nothing here decides whether a plot is buildable. It records what the public
registers say, with the observation date, so the web app can present it.
"""

from plaszczaki_scraper.parcels.enrich import (
    PARCELS_VERSION,
    ParcelProfile,
    enrich_parcel,
    place_parcels,
    refresh_parcels,
    watch_plans,
)

__all__ = [
    "PARCELS_VERSION",
    "ParcelProfile",
    "enrich_parcel",
    "place_parcels",
    "refresh_parcels",
    "watch_plans",
]
