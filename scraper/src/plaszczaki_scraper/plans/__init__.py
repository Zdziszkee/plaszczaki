"""Plan source registry and resolver.

Three plan families are tracked for a plot:

* ``mpzp`` - the binding local plan (and its changes),
* ``pog`` - the general plan of the gmina, including projects in preparation,
* ``suikzp`` - the study of conditions and directions, still published as
  archival rasters for gminas that predate the general plan.

Source discovery comes from the national EZiUDP registry, generated into
``scraper/config/plans.json`` by ``plaszczaki-scraper plans sync-sources``; the
resolver then uses the gmina WFS/WMS (or a raster plan drawing) to decide which
acts cover a parcel and, where vector zones exist, which zone applies.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.1.0"
