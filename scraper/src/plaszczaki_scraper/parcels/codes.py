"""EGiB land-use codes and plan statuses.

The land-use group follows the 2021 EGiB regulation (Dz.U. 2021 poz. 1390):
``OFU`` is the *oznaczenie użytku gruntowego*, for example ``R``, ``Ls``,
``Br`` or ``B``. A parcel can carry several classes; the public services
expose the dominant one, which is what we record.
"""

from __future__ import annotations

import re
from typing import Literal

LandCategory = Literal["agricultural", "forest", "built_up", "water", "other", "unknown"]
MpzpStatus = Literal[
    "binding",
    "adoption",
    "in_progress",
    "obsolete",
    "none",
    "unknown",
]

# Land-use code -> category. Codes are case sensitive in EGiB.
LAND_USE_CATEGORIES: dict[str, LandCategory] = {
    # Grunty rolne
    "R": "agricultural",
    "S": "agricultural",
    "Ł": "agricultural",
    "Ps": "agricultural",
    # "Grunty rolne zabudowane": a farmstead (siedlisko), i.e. land that is
    # already built up, so it counts as building land in our categories.
    "Br": "built_up",
    "Wsr": "agricultural",
    "W": "agricultural",
    "Lzr": "agricultural",
    # Grunty leśne oraz zadrzewione i zakrzewione
    "Ls": "forest",
    "Lz": "forest",
    # Grunty zabudowane i zurbanizowane
    "B": "built_up",
    "Ba": "built_up",
    "Bi": "built_up",
    "Bp": "built_up",
    "Bz": "built_up",
    "K": "built_up",
    "dr": "built_up",
    "Tk": "built_up",
    "Ti": "built_up",
    "Tp": "built_up",
    # Grunty pod wodami
    "Wm": "water",
    "Wp": "water",
    "Ws": "water",
    # Tereny różne i nieużytki
    "N": "other",
    "Tr": "other",
}

_CASEFOLD_CODES = {code.casefold(): code for code in LAND_USE_CATEGORIES}

PLAN_STATUS_LABELS: dict[MpzpStatus, str] = {
    "binding": "obowiązuje",
    "adoption": "w trakcie przyjmowania",
    "in_progress": "w opracowaniu",
    "obsolete": "nieaktualny",
    "none": "brak planu",
    "unknown": "brak danych",
}

_PLAN_STATUS_BY_LABEL: dict[str, MpzpStatus] = {
    "prawnie wiążący lub realizowany": "binding",
    "w trakcie przyjmowania": "adoption",
    "w opracowaniu": "in_progress",
    "nieaktualny": "obsolete",
}

_PLAN_STATUS_VALUES: dict[str, MpzpStatus] = {
    "binding": "binding",
    "adoption": "adoption",
    "in_progress": "in_progress",
    "obsolete": "obsolete",
    "none": "none",
    "unknown": "unknown",
}

_UNUSABLE_ATTRIBUTE_VALUES = {"", "brak", "brak danych", "brak uprawnień", "brak_uprawnień"}

# Soil-quality class appended to an agricultural/forest code, e.g. "RIVa", "LsIII".
_CLASS_SUFFIX = re.compile(r"^(?:I|II|III|IV|V|VI|IIIa|IIIb|IVa|IVb|VIz)?$")


def normalize_land_use(raw: object) -> str | None:
    """Return the canonical EGiB land-use code, or ``None`` for missing values."""
    text = str(raw or "").strip()
    if text.casefold() in _UNUSABLE_ATTRIBUTE_VALUES:
        return None
    # Services occasionally append the soil class, e.g. "RIVa" or "LsIII".
    for code in sorted(LAND_USE_CATEGORIES, key=len, reverse=True):
        if text == code:
            return code
        if text.startswith(code) and _CLASS_SUFFIX.match(text[len(code) :].replace(".", "")):
            return code
    return _CASEFOLD_CODES.get(text.casefold())


def land_category(raw: object) -> LandCategory:
    """Map a raw EGiB land-use value to a coarse category."""
    code = normalize_land_use(raw)
    if code is None:
        return "unknown"
    return LAND_USE_CATEGORIES.get(code, "unknown")


def plan_status(raw: object) -> MpzpStatus:
    """Map a Rejestr Urbanistyczny status label or enum value to a stable value."""
    text = str(raw or "").strip().casefold()
    if not text:
        return "unknown"
    return _PLAN_STATUS_VALUES.get(text) or _PLAN_STATUS_BY_LABEL.get(text, "unknown")


def plan_status_label(status: MpzpStatus | None) -> str:
    return PLAN_STATUS_LABELS.get(status or "unknown", PLAN_STATUS_LABELS["unknown"])
