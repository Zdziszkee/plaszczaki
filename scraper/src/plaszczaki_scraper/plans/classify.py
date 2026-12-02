"""Interpret plan symbols for the popup: building, open, or unknown.

The lists are deliberately conservative: an unknown symbol stays ``unknown``
instead of being promoted to "buildable".
"""

from __future__ import annotations

#: MPZP symbols that designate building land.
MPZP_BUILDING = frozenset(
    {
        "MN",
        "MNW",
        "MW",
        "MWN",
        "MNU",
        "MU",
        "U",
        "US",
        "UC",
        "UK",
        "P",
        "B",
        "S",
    }
)

#: MPZP symbols that exclude building.
MPZP_OPEN = frozenset({"R", "RM", "ZL", "ZN", "WS", "W", "KD", "KDG", "KDD", "KDL", "KDZ", "NO"})

#: POG zones with development potential (SZ is farmstead-only).
POG_BUILDING = frozenset({"SW", "SJ", "SZ", "SU", "SH", "SP", "SI"})
POG_OPEN = frozenset({"SO", "SR", "SN", "SC", "SK", "SG"})

POG_ZONE_LABELS = {
    "SW": "strefa wielofunkcyjna z zabudową mieszkaniową wielorodzinną",
    "SJ": "strefa wielofunkcyjna z zabudową mieszkaniową jednorodzinną",
    "SZ": "strefa wielofunkcyjna z zabudową zagrodową",
    "SU": "strefa usługowa",
    "SH": "strefa handlu wielkopowierzchniowego",
    "SP": "strefa gospodarcza",
    "SR": "strefa produkcji rolniczej",
    "SI": "strefa infrastrukturalna",
    "SN": "strefa zieleni i rekreacji",
    "SC": "strefa cmentarzy",
    "SO": "strefa otwarta",
    "SK": "strefa komunikacyjna",
    "SG": "strefa górnicza",
}

MPZP_ZONE_LABELS = {
    "MN": "zabudowa mieszkaniowa jednorodzinna",
    "MNW": "zabudowa mieszkaniowa jednorodzinna wolnostojąca",
    "MW": "zabudowa mieszkaniowa wielorodzinna",
    "MNU": "zabudowa mieszkaniowo-usługowa",
    "U": "zabudowa usługowa",
    "R": "tereny rolnicze",
    "RM": "zabudowa zagrodowa",
    "ZL": "lasy",
    "ZN": "zieleń nieurządzona",
    "KD": "tereny komunikacji",
}


def _symbol(value: str | None) -> str:
    """``9MNW`` -> ``MNW``; ``217SO`` -> ``SO``; ``MN.1`` -> ``MN``."""
    text = (value or "").strip().upper()
    index = 0
    while index < len(text) and not text[index].isalpha():
        index += 1
    text = text[index:] or text
    return text.split(".", 1)[0]


def _category(code: str, building: frozenset[str], open_: frozenset[str]) -> str:
    parts = [part for part in code.replace("+", "/").split("/") if part]
    if any(part in building for part in parts):
        return "building"
    if parts and all(part in open_ for part in parts):
        return "open"
    return "unknown"


def classify_mpzp(symbol: str | None) -> str:
    return _category(_symbol(symbol), MPZP_BUILDING, MPZP_OPEN)


def classify_pog(symbol: str | None) -> str:
    return _category(_symbol(symbol), POG_BUILDING, POG_OPEN)


def pog_zone_label(symbol: str | None) -> str | None:
    code = _symbol(symbol)
    return POG_ZONE_LABELS.get(code) or POG_ZONE_LABELS.get(code.split("/", 1)[0])


def mpzp_zone_label(symbol: str | None) -> str | None:
    code = _symbol(symbol)
    return MPZP_ZONE_LABELS.get(code) or MPZP_ZONE_LABELS.get(code.split("/", 1)[0])


def conflict(mpzp_symbol: str | None, pog_symbol: str | None) -> dict[str, str] | None:
    """Return a warning when the current MPZP and the POG disagree."""
    mpzp = classify_mpzp(mpzp_symbol)
    pog = classify_pog(pog_symbol)
    if mpzp == "building" and pog == "open":
        return {
            "type": "mpzp_building_pog_open",
            "message": (
                "MPZP dopuszcza zabudowę, ale plan ogólny wyznacza tu strefę otwartą; "
                "przy zmianie planu miejscowego zabudowa może zostać ograniczona."
            ),
        }
    if mpzp == "open" and pog == "building":
        return {
            "type": "mpzp_open_pog_building",
            "message": (
                "MPZP wyznacza teren otwarty, ale plan ogólny dopuszcza zabudowę; "
                "rozwój będzie możliwy po zmianie planu miejscowego."
            ),
        }
    return None
