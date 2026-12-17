"""Address building and matching for street-level geocoding.

Pure helpers: they turn listing fields into Nominatim queries and decide
whether a Nominatim answer names the requested street. No database or network
access happens here.
"""

from __future__ import annotations

import logging
import math
import re
import time
from dataclasses import dataclass
from datetime import UTC
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.normalize import normalize_text
from plaszczaki_scraper.regions import RegionRegistry
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

# Backoff bounds for retried Nominatim requests.
RETRY_BACKOFF_SECONDS = 0.5
RETRY_BACKOFF_MAX_SECONDS = 60.0

ACCEPTED_ADDRESS_TYPES = frozenset({"house", "building", "road", "street", "residential"})
# Settlement-level answers are only used when the listing has no street at all.
LOCALITY_ADDRESS_TYPES = frozenset({"city", "town", "village", "hamlet", "municipality"})
REJECTED_ADDRESS_TYPES = frozenset(
    {
        "city",
        "town",
        "village",
        "hamlet",
        "municipality",
        "county",
        "state",
        "postcode",
        "country",
        "administrative",
        "province",
        "region",
        "district",
        "borough",
        "suburb",
        "neighbourhood",
    }
)
_STREET_TOKENS = frozenset(
    {"ul", "ulica", "al", "aleja", "aleje", "os", "osiedle", "pl", "plac", "rondo"},
)
# Abbreviations whose expansion is not a plain prefix (dr -> doktora, not "d...").
_ROAD_ABBREVIATIONS = {
    "dr": ("doktora",),
    "bp": ("biskupa",),
    "mb": ("matki", "bozej"),
}
_STREET_DESCRIPTION_PREFIXES = frozenset(
    {
        "mieszkanie",
        "mieszkania",
        "dom",
        "dzialka",
        "lokal",
        "oferta",
        "sprzedam",
        "wynajem",
        "opis",
    },
)
_STREET_PREFIX_PATTERN = r"(?:(?:ul\.|ulica|al\.|aleja|aleje|os\.|osiedle|pl\.|plac|rondo)\s+)?"
POSTAL_CODE_RE = re.compile(r"(?<![\d-])\d{2}-\d{3}(?![\d-])")
_HOUSE_SUFFIX_RE = re.compile(r"\s+(\d+[A-Za-z]?)$")
_FLAT_SUFFIX_RE = re.compile(r"(?<=[0-9A-Za-z])\s*/\s*\d+[A-Za-z]?$|(?<=\d)\s*/\s*[A-Za-z]$")
_SUPERSCRIPT_JUNK_RE = re.compile(r"[\u00b9\u00b2\u00b3\u2070-\u2079]+\s*$")
_STREET_JUNK_RE = re.compile(
    r"(?:https?://|www\.|\bopis\b|\bdescription\b|\bcena\b|\bprice\b|\bpln\b|"
    r"\bpowierzchnia\b|\bm2\b|\btelefon\b|\btel\b|\bkontakt\b|\bsprzedam\b|"
    r"\bwynajem\b|\boferta\b|@)",
    re.IGNORECASE,
)
# A fall-through variant only makes sense while the address is still incomplete.
_FINAL_REASON_PREFIXES = ("outside", "state ", "region mismatch")


def default_geocode_db_path() -> Path:
    """Return the geocoding queue/cache database path."""
    return default_cache_dir() / "geocode.db"


def normalize_query(query: str) -> str:
    """Return the stable cache/deduplication key for a human-readable query."""
    return normalize_text(query)


def _valid_coordinates(lat: Any, lng: Any) -> bool:
    return (
        isinstance(lat, int | float)
        and not isinstance(lat, bool)
        and isinstance(lng, int | float)
        and not isinstance(lng, bool)
        and math.isfinite(lat)
        and math.isfinite(lng)
        and -90 <= lat <= 90
        and -180 <= lng <= 180
    )


def _distance_km(lat_a: float, lng_a: float, lat_b: float, lng_b: float) -> float:
    radius = 6371.0088
    phi_a, phi_b = math.radians(lat_a), math.radians(lat_b)
    delta_phi = phi_b - phi_a
    delta_lambda = math.radians(lng_b - lng_a)
    haversine = (
        math.sin(delta_phi / 2) ** 2
        + math.cos(phi_a) * math.cos(phi_b) * math.sin(delta_lambda / 2) ** 2
    )
    return radius * 2 * math.asin(min(1.0, math.sqrt(haversine)))


def _clean(value: str | None) -> str | None:
    if not value:
        return None
    text = " ".join(str(value).split())
    return text or None


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def _street_input(
    value: str | None,
    *,
    city: str | None = None,
    voivodeship: str | None = None,
) -> str | None:
    """Validate a dedicated street field before it reaches the geocoder.

    Feed extraction sometimes puts a title, description, coordinate dump or a
    second address line in ``street``. Collapsing whitespace first would hide
    that contamination, so reject multi-line values and description markers
    while the original input is still available.
    """
    if value is None:
        return None
    raw = str(value)
    if "\n" in raw or "\r" in raw:
        return None
    street = _clean(raw)
    if street is None:
        return None

    normalized = normalize_text(street)
    if not normalized or not re.search(r"[^\W\d_]", street):
        return None
    if normalized in {
        normalize_text(city or ""),
        normalize_text(voivodeship or ""),
    }:
        return None
    if POSTAL_CODE_RE.fullmatch(street) or _STREET_JUNK_RE.search(street):
        return None

    tokens = normalized.split()
    if len(tokens) > 8:
        return None
    if tokens[0] in _STREET_DESCRIPTION_PREFIXES:
        return None
    has_prefix = bool(tokens and tokens[0] in _STREET_TOKENS)
    if not has_prefix and len(tokens) > 4:
        return None
    return street


def build_address(listing: Listing) -> str | None:
    """Build a human-readable query for a listing, or ``None`` when impossible.

    A listing with a street always yields a query, enriched with the building
    number kept in ``address_text`` when ``street`` carries none. Otherwise
    ``address_text`` is only used when it carries something more specific than
    the city, and only when it looks like a street (a house number or a
    ``ul.``/``al.`` style token).
    """
    city = _clean(listing.city)
    voivodeship = _clean(listing.voivodeship)
    street = _street_input(listing.street, city=city, voivodeship=voivodeship)
    raw_address_text = str(listing.address_text) if listing.address_text else None
    address_text = _clean(listing.address_text)

    if street is not None:
        street = _with_house_number(street, address_text)
        parts: list[str] = []
        seen: set[str] = set()
        for part in (street, city, voivodeship):
            if part is None:
                continue
            key = normalize_text(part)
            if not key or key in seen:
                continue
            seen.add(key)
            parts.append(part)
        return ", ".join(parts)

    street_line = _street_from_address_text(raw_address_text, city, voivodeship)
    if street_line is not None:
        return street_line
    if not _locality_fallback_allowed(listing):
        return None
    return build_locality(listing)


def _locality_fallback_allowed(listing: Listing) -> bool:
    """Only a missing street, or the settlement itself in the street field.

    A rejected street-like value (a description, a URL) must not silently
    become a settlement-level query.
    """
    street = _clean(listing.street)
    if street is None:
        return True
    city = _clean(listing.city)
    return city is not None and normalize_text(street) == normalize_text(city)


def _street_looks_like_locality(listing: Listing) -> bool:
    """True when the street field is probably a misspelling of the settlement."""
    street = normalize_text(listing.street or "")
    if not street:
        return False
    return any(
        SequenceMatcher(None, street, normalize_text(name)).ratio() >= 0.8
        for name in _locality_names(listing)
    )


def build_locality(listing: Listing) -> str | None:
    """A settlement-level query for a listing without a usable street."""
    locality = build_locality_query(listing)
    if locality is None or locality.city is None:
        return None
    parts = [locality.city]
    if locality.postalcode:
        parts.append(locality.postalcode)
    voivodeship = _clean(listing.voivodeship)
    if voivodeship:
        parts.append(voivodeship)
    return ", ".join(parts)


def _locality_names(listing: Listing) -> list[str]:
    """Settlement spellings a locality query may use, best first.

    Sources disagree about a village's name (``Krzczonów`` vs ``Krzczowów``),
    so the dedicated city, the first part of ``address_text`` and the street
    field (often a locality for land auctions) are all worth trying.
    """
    head: str | None = None
    if listing.address_text:
        head = re.split(r"[,;]", str(listing.address_text), maxsplit=1)[0]

    names: list[str] = []
    voivodeship = normalize_text(listing.voivodeship or "")
    for value in (listing.city, head, listing.street):
        cleaned = _clean(value)
        if cleaned is None or POSTAL_CODE_RE.fullmatch(cleaned):
            continue
        if re.search(r"\d", cleaned) or _STREET_JUNK_RE.search(cleaned):
            continue
        normalized = normalize_text(cleaned)
        if not normalized or normalized == voivodeship or cleaned in names:
            continue
        names.append(cleaned)
    return names[:3]


@dataclass(frozen=True, slots=True)
class AddressQuery:
    """Structured Nominatim address parameters for one listing."""

    street: str | None = None
    city: str | None = None
    postalcode: str | None = None
    state: str | None = None
    locality_aliases: tuple[str, ...] = ()


def build_address_query(
    listing: Listing,
    regions: RegionRegistry | None = None,
) -> AddressQuery | None:
    """Build structured address parameters, or ``None`` when impossible.

    ``street`` keeps the building number from ``address_text`` (flats are
    dropped, they do not change the coordinates); the state is the human
    readable region name when the registry knows the voivodeship. Listings
    without a street fall back to their settlement, so a plot in a village
    still gets a point on the map.
    """
    raw_address_text = str(listing.address_text) if listing.address_text else None
    address_text = _clean(listing.address_text)
    city = _clean(listing.city)
    voivodeship = _clean(listing.voivodeship)
    street = _street_input(listing.street, city=city, voivodeship=voivodeship)

    if street is not None:
        street_line = _without_flat(_with_house_number(street, address_text))
    else:
        street_line = _street_from_address_text(raw_address_text, city, voivodeship)

    postalcode = _postal_code(address_text, listing.extra or {})
    state = _state_name(voivodeship, regions)
    if street_line is None:
        if not _locality_fallback_allowed(listing):
            return None
        return build_locality_query(listing, regions)

    return AddressQuery(
        street=street_line,
        city=city,
        postalcode=postalcode,
        state=state,
    )


def build_locality_query(
    listing: Listing,
    regions: RegionRegistry | None = None,
) -> AddressQuery | None:
    """Structured settlement-level parameters, or ``None`` without a name."""
    names = _locality_names(listing)
    if not names:
        return None
    return AddressQuery(
        city=names[0],
        postalcode=_postal_code(_clean(listing.address_text), listing.extra or {}),
        state=_state_name(_clean(listing.voivodeship), regions),
        locality_aliases=tuple(names[1:]),
    )


def _street_from_address_text(
    address_text: str | None,
    city: str | None,
    voivodeship: str | None,
) -> str | None:
    """Extract one street-like line, never an arbitrary description with digits."""
    if address_text is None:
        return None

    city_key = normalize_text(city or "")
    voivodeship_key = normalize_text(voivodeship or "")
    matches: list[str] = []
    for raw_line in re.split(r"[\r\n]+", str(address_text)):
        line = _clean(raw_line)
        if line is None or _STREET_JUNK_RE.search(line):
            continue
        normalized = normalize_text(line)
        if not normalized or normalized.split()[0] in _STREET_DESCRIPTION_PREFIXES:
            continue

        remainder = normalized
        if city_key:
            remainder = re.sub(rf"\b{re.escape(city_key)}\b", " ", normalized, count=1)
            remainder = " ".join(remainder.split())
        if not remainder or remainder == voivodeship_key:
            continue

        tokens = set(normalized.split())
        looks_like_street = bool(tokens & _STREET_TOKENS) or (
            _HOUSE_SUFFIX_RE.search(line) is not None
        )
        if not looks_like_street or len(normalized.split()) > 8:
            continue

        # A bare postcode (or a postcode plus the city) is not a street.
        stripped = " ".join(POSTAL_CODE_RE.sub(" ", remainder).split())
        if re.search(r"[^\W\d_]", stripped):
            matches.append(line)

    return matches[0] if len(matches) == 1 else None


def _with_house_number(street: str, address_text: str | None) -> str:
    """Append the building number kept in ``address_text`` to a bare street."""
    street = " ".join(street.split())
    if _split_street(street)[1] is not None or not address_text:
        return street

    pattern = re.compile(
        rf"{_STREET_PREFIX_PATTERN}{re.escape(street)}\s*(\d+[A-Za-z]?)",
        re.IGNORECASE,
    )
    match = pattern.search(address_text)
    if match is None:
        return street
    return f"{street} {match.group(1)}"


def _without_flat(street: str) -> str:
    """Drop a trailing ``/flat`` number: flats share the building's point."""
    return _FLAT_SUFFIX_RE.sub("", street).strip() or street


def _split_street(street: str) -> tuple[str, str | None]:
    """Split ``"Partyzantów 24"`` into ``("Partyzantów", "24")``."""
    street = _SUPERSCRIPT_JUNK_RE.sub("", street).strip()
    match = _HOUSE_SUFFIX_RE.search(street)
    if match is None:
        return street.strip(), None
    return street[: match.start()].strip(), match.group(1)


def _postal_code(address_text: str | None, extra: dict[str, Any]) -> str | None:
    if address_text:
        match = POSTAL_CODE_RE.search(address_text)
        if match is not None:
            return match.group(0)

    raw = _clean(str(extra.get("postal_code"))) if extra.get("postal_code") else None
    if raw is not None and POSTAL_CODE_RE.fullmatch(raw):
        return raw
    return None


def _state_name(voivodeship: str | None, regions: RegionRegistry | None = None) -> str | None:
    if voivodeship is None:
        return None
    registry = regions if regions is not None else _default_registry()
    if registry is not None:
        region_id = registry.canonical_voivodeship(voivodeship)
        if region_id is not None and registry.has_region(region_id):
            return registry.region(region_id).name
    return voivodeship


_REGISTRY: RegionRegistry | None = None
_REGISTRY_RESOLVED = False


def _default_registry() -> RegionRegistry | None:
    """Lazily load the region registry; geocoding works without it."""
    global _REGISTRY, _REGISTRY_RESOLVED
    if not _REGISTRY_RESOLVED:
        _REGISTRY_RESOLVED = True
        try:
            _REGISTRY = RegionRegistry.load()
        except Exception:  # no config in this environment: fall back to raw names
            logger.debug("regions config unavailable for geocoding", exc_info=True)
            _REGISTRY = None
    return _REGISTRY


def _query_variants(
    address: AddressQuery,
    bbox: tuple[float, float, float, float] | None = None,
) -> list[dict[str, Any]]:
    """Most specific first: house number + postcode, then road level."""
    city = _clean(address.city)
    postalcode = _clean(address.postalcode)
    state = _clean(address.state)

    street = _clean(address.street)
    if street is None:
        variants: list[dict[str, Any]] = []
        for name in (city, *address.locality_aliases):
            if name is None:
                continue
            for variant_postalcode in (postalcode, None):
                params = _nominatim_params(
                    street=None,
                    city=name,
                    postalcode=variant_postalcode,
                    state=state,
                    bbox=bbox,
                )
                if params not in variants:
                    variants.append(params)
        return variants

    street = _without_flat(street)
    road, _number = _split_street(street)

    street_values: list[str] = []
    for value in (street, road, *_road_query_variants(road)):
        if value and value not in street_values:
            street_values.append(value)

    variants: list[dict[str, Any]] = []
    for street_value in street_values:
        for variant_postalcode in (postalcode, None):
            params = _nominatim_params(
                street=street_value,
                city=city,
                postalcode=variant_postalcode,
                state=state,
                bbox=bbox,
            )
            if params not in variants:
                variants.append(params)
    return variants


def _road_query_variants(road: str) -> list[str]:
    """Alternative spellings of a road that Nominatim may index better."""
    variants: list[str] = []
    stripped = _strip_street_prefix(road)
    if stripped and stripped != road:
        variants.append(stripped)

    parts = [part.strip() for part in (stripped or road).split("/") if part.strip()]
    if len(parts) > 1:
        for part in parts:
            value = _strip_street_prefix(part)
            if value:
                variants.append(value)
    return variants


def _strip_street_prefix(value: str) -> str:
    words = value.split()
    while words and normalize_text(words[0]) in _STREET_TOKENS:
        words.pop(0)
    return " ".join(words)


def _nominatim_params(
    *,
    street: str | None,
    city: str | None,
    postalcode: str | None,
    state: str | None,
    bbox: tuple[float, float, float, float] | None = None,
) -> dict[str, Any]:
    params: dict[str, Any] = {
        "format": "jsonv2",
        "addressdetails": 1,
        "limit": 5,
        "countrycodes": "pl",
        "country": "Polska",
    }
    if street:
        params["street"] = street
    if city:
        params["city"] = city
    if postalcode:
        params["postalcode"] = postalcode
    if state:
        params["state"] = state
    if bbox is not None:
        min_lon, min_lat, max_lon, max_lat = bbox
        params["viewbox"] = f"{min_lon},{min_lat},{max_lon},{max_lat}"
        params["bounded"] = 1
    return params


def _candidate_score(
    address_type: str,
    house_number: str | None,
    road: str | None,
    details: dict[str, Any],
    address: AddressQuery | None,
) -> int:
    """Rank candidates: exact house number, road, city and postcode win."""
    score = 1 if address_type in ACCEPTED_ADDRESS_TYPES else 0
    if house_number is not None:
        score += 2
    if road is not None:
        score += 1
    if address is None:
        return score

    requested_road, requested_number = _split_street(address.street or "")
    if (
        house_number is not None
        and requested_number is not None
        and normalize_text(house_number) == normalize_text(requested_number)
    ):
        score += 3
    if road is not None and requested_road and _road_matches(road, requested_road):
        score += 3
    if address.city and _address_city(details) == normalize_text(address.city):
        score += 3
    if address.postalcode and normalize_text(str(details.get("postcode") or "")) == (
        normalize_text(address.postalcode)
    ):
        score += 2
    return score


def _address_city(details: dict[str, Any]) -> str:
    """The settlement name Nominatim uses for the result."""
    for key in ("city", "town", "village", "municipality", "hamlet"):
        value = _clean(str(details.get(key) or ""))
        if value is not None:
            return normalize_text(value)
    return ""


def _locality_matches(details: dict[str, Any], requested: str) -> bool:
    """True when the requested name is one of the result's settlement fields.

    Some listings put an estate or village name in the street field
    (``os. Piastów``, ``Przydonica``); Nominatim then answers with a
    neighbourhood or village and no road at all.
    """
    for key in (
        "suburb",
        "neighbourhood",
        "village",
        "town",
        "hamlet",
        "city",
        "municipality",
    ):
        value = _clean(str(details.get(key) or ""))
        if value is not None and _road_matches(value, requested):
            return True
    return False


def _locality_address_matches(details: dict[str, Any], address: AddressQuery) -> bool:
    """Accept a settlement alias or an exact postcode for a locality query."""
    settlement = _address_city(details)
    for name in address.locality_aliases:
        if _city_matches(settlement, name):
            return True
    postcode = normalize_text(str(details.get("postcode") or ""))
    return bool(postcode) and postcode == normalize_text(address.postalcode or "")


def _city_matches(result_city: str, requested_city: str) -> bool:
    """Match a settlement name, tolerating truncated or composite names.

    Listings often carry ``Bielsko-`` or ``Knurów - Szczygłowice`` while OSM
    returns ``Bielsko-Biała`` or ``Knurów``, so one name may be a token prefix
    of the other.
    """
    requested = normalize_text(requested_city).split()
    result = result_city.split()
    if not requested or not result:
        return False
    if requested == result:
        return True
    shorter, longer = (requested, result) if len(requested) <= len(result) else (result, requested)
    return longer[: len(shorter)] == shorter


def _road_tokens(value: str | None) -> list[tuple[str, bool]]:
    """Normalized road tokens, flagged when the source token was an abbreviation."""
    if not value:
        return []
    tokens: list[tuple[str, bool]] = []
    for raw in str(value).split():
        abbreviated = raw.endswith(".")
        for normalized in normalize_text(raw).split():
            for expanded in _ROAD_ABBREVIATIONS.get(normalized, (normalized,)):
                tokens.append((expanded, abbreviated))
    while tokens and tokens[0][0] in _STREET_TOKENS:
        tokens.pop(0)
    return tokens


def _road_token_matches(
    left: tuple[str, bool],
    right: tuple[str, bool],
) -> bool:
    """One token matches exactly, or a dotted abbreviation matches a full word."""
    (left_word, left_abbrev), (right_word, right_abbrev) = left, right
    if left_word == right_word:
        return True
    if left_abbrev and right_word.startswith(left_word):
        return True
    return right_abbrev and left_word.startswith(right_word)


def _road_matches(result_road: str | None, requested_road: str | None) -> bool:
    """Compare road names, tolerating OSM's longer, more formal names.

    OSM often stores a street's full patronymic name (``Józefa Ignacego
    Kraszewskiego``) while a listing uses a shorter form (``Kraszewskiego``),
    and either side may abbreviate (``Bł.``/``Błogosławionej``). Accept the
    shorter token sequence when it appears in order inside the longer one.
    """
    result = _road_tokens(result_road)
    requested = _road_tokens(requested_road)
    if not result or not requested:
        return False
    if sorted(word for word, _ in result) == sorted(word for word, _ in requested):
        return True
    shorter, longer = (result, requested) if len(result) <= len(requested) else (requested, result)
    index = 0
    for token in shorter:
        while index < len(longer) and not _road_token_matches(token, longer[index]):
            index += 1
        if index == len(longer):
            return False
        index += 1
    return True


def _try_next_variant(reason: str) -> bool:
    """Only incomplete or non-street answers justify a weaker variant."""
    return not reason.startswith(_FINAL_REASON_PREFIXES)


def _summarise_reasons(reasons: list[str]) -> str:
    unique: list[str] = []
    for reason in reasons:
        if reason not in unique:
            unique.append(reason)
    return "; ".join(unique) or "no result"


def _retry_after_seconds(response: Any) -> float | None:
    headers = getattr(response, "headers", None) or {}
    value = headers.get("Retry-After") or headers.get("retry-after")
    if value is None:
        return None
    try:
        return max(0.0, float(str(value).strip()))
    except ValueError:
        pass
    try:
        parsed = parsedate_to_datetime(str(value))
    except TypeError, ValueError, OverflowError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return max(0.0, parsed.timestamp() - time.time())


def _backoff(attempt: int, retry_after: float | None = None) -> float:
    exponent = min(max(attempt - 1, 0), 6)
    delay = min(RETRY_BACKOFF_MAX_SECONDS, RETRY_BACKOFF_SECONDS * (2**exponent))
    if retry_after is not None:
        delay = max(delay, retry_after)
    if delay > 0:
        time.sleep(delay)
    return delay
