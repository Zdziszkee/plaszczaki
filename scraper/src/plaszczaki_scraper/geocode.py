"""Street-level geocoding queue and cache backed by Nominatim.

The queue and cache live in their own SQLite file under the scraper cache
directory. Keeping them out of the listing database means the web app remains
the single owner of the listing schema.

Only street/house-level answers are accepted: a city, village, county or
voivodeship match is never written back as a listing coordinate.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Literal

import httpx

from plaszczaki_scraper.canonical import canonical_key
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.normalize import normalize_text
from plaszczaki_scraper.ratelimit import HostRateLimiter
from plaszczaki_scraper.regions import RegionRegistry
from plaszczaki_scraper.robots import default_cache_dir

logger = logging.getLogger(__name__)

NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
# Regular/bulk scripts on the public service are restricted to four requests a
# minute, which is stricter than the general one-request-per-second ceiling.
PUBLIC_NOMINATIM_BULK_RPS = 4.0 / 60.0
USER_AGENT = "plaszczaki-scraper/0.1 (+https://github.com/zdziszkee/plaszczaki)"
TIMEOUT_SECONDS = 30.0
GEO_SOURCE = "geocoded_address"
PROVIDER = "nominatim"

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

Fetcher = Callable[..., Any]
Evaluation = tuple[float, float, str, dict[str, Any]] | str
# score, lat, lng, precision, item
Candidate = tuple[int, float, float, str, dict[str, Any]]

REQUEST_ATTEMPTS = 2
RETRY_BACKOFF_SECONDS = 0.5
RETRY_BACKOFF_MAX_SECONDS = 60.0
NEGATIVE_CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
NEGATIVE_CACHE_MAX_ROWS = 10_000
MAX_SOURCE_DISTANCE_KM = 5.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    query TEXT PRIMARY KEY,
    lat REAL,
    lng REAL,
    provider TEXT,
    precision TEXT,
    display_name TEXT,
    result_json TEXT,
    created_at INT,
    updated_at INT
);

CREATE INDEX IF NOT EXISTS cache_updated_idx ON cache (updated_at);

CREATE TABLE IF NOT EXISTS negative_cache (
    query TEXT PRIMARY KEY,
    reason TEXT,
    created_at INT,
    updated_at INT
);

CREATE INDEX IF NOT EXISTS negative_cache_updated_idx ON negative_cache (updated_at);

CREATE TABLE IF NOT EXISTS job (
    id INTEGER PRIMARY KEY,
    source_id TEXT,
    external_id TEXT,
    address TEXT,
    query TEXT,
    query_key TEXT,
    status TEXT,
    attempts INT DEFAULT 0,
    error TEXT,
    auction_date INT,
    created_at INT,
    updated_at INT,
    UNIQUE(source_id, external_id)
);

CREATE INDEX IF NOT EXISTS job_status_idx ON job (status);
"""

# Auctions are time sensitive, so pending work is drained earliest-auction first.
_PENDING_INDEX = "CREATE INDEX IF NOT EXISTS job_pending_idx ON job (status, auction_date, id)"
_PENDING_QUERY_INDEX = (
    "CREATE INDEX IF NOT EXISTS job_pending_query_idx ON job (status, query_key, auction_date, id)"
)


def default_geocode_db_path() -> Path:
    """Return the geocoding queue/cache database path."""
    return default_cache_dir() / "geocode.db"


def _now_ms() -> int:
    return int(time.time() * 1000)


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


class GeocodeStore:
    """SQLite-backed geocoding cache and job queue."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_geocode_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 30000")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        self.conn.executescript(_SCHEMA)
        self._migrate_schema()
        self.conn.commit()

    def _migrate_schema(self) -> None:
        """Add columns shipped after the queue database was first created."""
        columns = {
            str(row["name"]) for row in self.conn.execute("PRAGMA table_info(job)").fetchall()
        }
        if "auction_date" not in columns:
            self.conn.execute("ALTER TABLE job ADD COLUMN auction_date INT")
        if "query_key" not in columns:
            self.conn.execute("ALTER TABLE job ADD COLUMN query_key TEXT")
        self.conn.executemany(
            "UPDATE job SET query_key = ? WHERE id = ?",
            [
                (normalize_query(str(row["query"] or "")), row["id"])
                for row in self.conn.execute(
                    "SELECT id, query FROM job WHERE query_key IS NULL OR query_key = ''"
                ).fetchall()
            ],
        )

        # Older caches used the display query as the key. Fold those entries in
        # place so punctuation/diacritic variants share one positive result.
        for row in self.conn.execute(
            "SELECT rowid AS row_id, query, updated_at FROM cache ORDER BY updated_at"
        ).fetchall():
            query = str(row["query"] or "")
            key = normalize_query(query)
            if not key or key == query:
                continue
            existing = self.conn.execute(
                "SELECT rowid AS row_id, updated_at FROM cache WHERE query = ?",
                (key,),
            ).fetchone()
            if existing is not None and int(existing["updated_at"] or 0) > int(
                row["updated_at"] or 0
            ):
                self.conn.execute("DELETE FROM cache WHERE rowid = ?", (row["row_id"],))
                continue
            if existing is not None:
                self.conn.execute("DELETE FROM cache WHERE rowid = ?", (existing["row_id"],))
            self.conn.execute(
                "UPDATE cache SET query = ? WHERE rowid = ?",
                (key, row["row_id"]),
            )

        self.conn.execute(_PENDING_INDEX)
        self.conn.execute(_PENDING_QUERY_INDEX)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> GeocodeStore:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def enqueue(self, listing: Listing) -> bool:
        """Queue a listing for geocoding. Return ``True`` for a new job."""
        if listing.lat is not None and listing.lng is not None:
            return False

        address = build_address(listing)
        if address is None:
            return False

        now = _now_ms()
        query_key = normalize_query(address)
        with self.conn:
            cursor = self.conn.execute(
                """
                INSERT OR IGNORE INTO job
                    (source_id, external_id, address, query, query_key, status, attempts,
                     auction_date, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?)
                """,
                (
                    listing.source_id,
                    listing.external_id,
                    address,
                    address,
                    query_key,
                    listing.auction_date,
                    now,
                    now,
                ),
            )
            inserted = cursor.rowcount > 0
            if not inserted and listing.auction_date is not None:
                # Backfill the priority of jobs queued before the column existed.
                self.conn.execute(
                    """
                    UPDATE job
                    SET auction_date = ?
                    WHERE source_id = ? AND external_id = ?
                      AND auction_date IS NULL
                    """,
                    (listing.auction_date, listing.source_id, listing.external_id),
                )
        return inserted

    def pending(self, limit: int = 100) -> list[dict[str, Any]]:
        """Return one pending job per normalized query, earliest auction first."""
        if limit <= 0:
            return []
        rows = self.conn.execute(
            """
            WITH ranked AS (
                SELECT id, source_id, external_id, address, query, query_key,
                       status, attempts, error, auction_date,
                       ROW_NUMBER() OVER (
                           PARTITION BY query_key
                           ORDER BY auction_date IS NULL, auction_date, id
                       ) AS query_rank
                FROM job
                WHERE status = 'pending'
            )
            SELECT id, source_id, external_id, address, query, query_key,
                   status, attempts, error, auction_date
            FROM ranked
            WHERE query_rank = 1
            ORDER BY auction_date IS NULL, auction_date, id
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]

    def pending_for_query(
        self, query: str, *, exclude_job_id: int | None = None
    ) -> list[dict[str, Any]]:
        """Return every pending listing sharing a normalized query."""
        rows = self.conn.execute(
            """
            SELECT id, source_id, external_id, address, query, query_key,
                   status, attempts, error, auction_date
            FROM job
            WHERE status = 'pending' AND query_key = ?
              AND (? IS NULL OR id != ?)
            ORDER BY auction_date IS NULL, auction_date, id
            """,
            (normalize_query(query), exclude_job_id, exclude_job_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def update_query(self, job_id: int, query: str) -> None:
        """Store the query rebuilt from the current listing."""
        with self.conn:
            self.conn.execute(
                """
                UPDATE job
                SET address = ?, query = ?, query_key = ?, updated_at = ?
                WHERE id = ?
                """,
                (query, query, normalize_query(query), _now_ms(), job_id),
            )

    def requeue_rejected(self) -> int:
        """Move every rejected job back to the pending queue and bypass its cache."""
        with self.conn:
            keys = [
                (str(row["query_key"]),)
                for row in self.conn.execute(
                    "SELECT DISTINCT query_key FROM job WHERE status = 'rejected'"
                ).fetchall()
            ]
            cursor = self.conn.execute(
                """
                UPDATE job
                SET status = 'pending', attempts = 0, error = NULL, updated_at = ?
                WHERE status = 'rejected'
                """,
                (_now_ms(),),
            )
            self.conn.executemany("DELETE FROM negative_cache WHERE query = ?", keys)
        return cursor.rowcount

    def cache_get(self, query: str) -> dict[str, Any] | None:
        key = normalize_query(query)
        if not key:
            return None
        row = self.conn.execute(
            "SELECT * FROM cache WHERE query = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None

        result: Any = None
        if row["result_json"]:
            try:
                result = json.loads(row["result_json"])
            except json.JSONDecodeError:
                result = None

        return {
            "query": row["query"],
            "lat": row["lat"],
            "lng": row["lng"],
            "provider": row["provider"],
            "precision": row["precision"],
            "display_name": row["display_name"],
            "result": result,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def cache_put(self, query: str, result: dict[str, Any]) -> None:
        key = normalize_query(query)
        if not key:
            raise ValueError("cache query must contain a street address")
        raw = result.get("result_json", result.get("raw", result.get("result")))
        if isinstance(raw, str):
            result_json = raw
        else:
            payload = raw if raw is not None else result
            result_json = json.dumps(payload, ensure_ascii=False, sort_keys=True)

        now = _now_ms()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO cache
                    (query, lat, lng, provider, precision, display_name,
                     result_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(query) DO UPDATE SET
                    lat = excluded.lat,
                    lng = excluded.lng,
                    provider = excluded.provider,
                    precision = excluded.precision,
                    display_name = excluded.display_name,
                    result_json = excluded.result_json,
                    updated_at = excluded.updated_at
                """,
                (
                    key,
                    _to_float(result.get("lat")),
                    _to_float(result.get("lng", result.get("lon"))),
                    result.get("provider", PROVIDER),
                    result.get("precision"),
                    result.get("display_name"),
                    result_json,
                    now,
                    now,
                ),
            )

    def cache_get_rejection(self, query: str) -> dict[str, Any] | None:
        """Return an unexpired deterministic rejection for a normalized query."""
        key = normalize_query(query)
        if not key:
            return None
        row = self.conn.execute(
            "SELECT query, reason, created_at, updated_at FROM negative_cache WHERE query = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        cutoff = _now_ms() - NEGATIVE_CACHE_TTL_SECONDS * 1000
        if int(row["updated_at"] or 0) < cutoff:
            return None
        return dict(row)

    def cache_put_rejection(self, query: str, reason: str) -> None:
        """Cache a rejected address briefly and keep the table bounded."""
        key = normalize_query(query)
        if not key:
            return
        now = _now_ms()
        cutoff = now - NEGATIVE_CACHE_TTL_SECONDS * 1000
        with self.conn:
            self.conn.execute("DELETE FROM negative_cache WHERE updated_at < ?", (cutoff,))
            self.conn.execute(
                """
                INSERT INTO negative_cache (query, reason, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(query) DO UPDATE SET
                    reason = excluded.reason,
                    updated_at = excluded.updated_at
                """,
                (key, reason[:1000], now, now),
            )
            self.conn.execute(
                """
                DELETE FROM negative_cache
                WHERE query NOT IN (
                    SELECT query FROM negative_cache
                    ORDER BY updated_at DESC, rowid DESC
                    LIMIT ?
                )
                """,
                (NEGATIVE_CACHE_MAX_ROWS,),
            )

    def mark_done(self, job_id: int) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE job
                SET status = 'done', error = NULL, updated_at = ?
                WHERE id = ?
                """,
                (_now_ms(), job_id),
            )

    def mark_failed(self, job_id: int, error: str, retryable: bool = True) -> None:
        """Record a failure. Retryable failures stay queued for the next run."""
        status = "pending" if retryable else "failed"
        with self.conn:
            self.conn.execute(
                """
                UPDATE job
                SET status = ?, attempts = attempts + 1, error = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, error, _now_ms(), job_id),
            )

    def mark_rejected(self, job_id: int, reason: str) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE job
                SET status = 'rejected', error = ?, updated_at = ?
                WHERE id = ?
                """,
                (reason, _now_ms(), job_id),
            )


def _default_fetch(
    url: str,
    *,
    params: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> Any:
    return httpx.get(
        url,
        params=params,
        headers=headers,
        timeout=timeout,
        follow_redirects=True,
    )


@dataclass(frozen=True, slots=True)
class GeocodeOutcome:
    """Result of one Nominatim lookup before it is persisted."""

    status: Literal["ok", "rejected", "failed"]
    lat: float | None = None
    lng: float | None = None
    precision: str | None = None
    item: dict[str, Any] | None = None
    error: str | None = None
    retryable: bool = True
    requests: int = 0


class GeocodeResolver:
    """Deterministically validate and choose among Nominatim candidates."""

    def __init__(
        self,
        regions: RegionRegistry,
        *,
        source_lat: float | None = None,
        source_lng: float | None = None,
    ) -> None:
        self.regions = regions
        self.source_lat = source_lat
        self.source_lng = source_lng

    def evaluate(
        self,
        listing: Listing,
        payload: Any,
        address: AddressQuery | None = None,
        *,
        require_house_number: bool = False,
        source_lat: float | None = None,
        source_lng: float | None = None,
    ) -> Evaluation:
        """Pick one agreed street point, or explain why none is safe to use."""
        if not isinstance(payload, list) or not payload:
            return "no result"

        candidates: list[Candidate] = []
        reasons: list[str] = []
        for item in payload:
            candidate = self.candidate(
                listing,
                item,
                address,
                require_house_number=require_house_number,
            )
            if isinstance(candidate, str):
                reasons.append(candidate)
            else:
                candidates.append(candidate)

        if not candidates:
            return _summarise_reasons(reasons)

        best = max(candidate[0] for candidate in candidates)
        winners = [candidate for candidate in candidates if candidate[0] == best]
        # Several OSM objects for the same spot (building + road) are not ambiguous.
        points = {(round(lat, 5), round(lng, 5)) for _, lat, lng, _, _ in winners}
        if len(points) == 1:
            _, lat, lng, precision, item = winners[0]
            return lat, lng, precision, item

        source = self._source_point(listing, source_lat, source_lng)
        if source is not None:
            source_lat_value, source_lng_value = source
            ranked = sorted(
                (
                    _distance_km(source_lat_value, source_lng_value, candidate[1], candidate[2]),
                    index,
                    candidate,
                )
                for index, candidate in enumerate(winners)
            )
            nearest_distance = ranked[0][0]
            uniquely_nearest = len(ranked) == 1 or (ranked[1][0] - nearest_distance > 0.05)
            if nearest_distance <= MAX_SOURCE_DISTANCE_KM and uniquely_nearest:
                _, _, winner = ranked[0]
                _, lat, lng, precision, item = winner
                return lat, lng, precision, item

        if self._same_road(winners):
            _, lat, lng, precision, item = winners[0]
            return lat, lng, precision, item

        return f"ambiguous: {len(winners)} similar results"

    @staticmethod
    def _same_road(winners: list[Candidate]) -> bool:
        """True when every winner is the same named road in the same city.

        Multiple OSM ways for one street are not a real ambiguity: any of the
        returned points lies on the requested street, so the first
        (relevance-ranked) one is safe to use.
        """
        roads: list[str] = []
        cities: list[str] = []
        for _, _, _, _, item in winners:
            details = item.get("address") if isinstance(item, dict) else None
            details = details if isinstance(details, dict) else {}
            road = _clean(str(details.get("road") or ""))
            if road is None:
                return False
            roads.append(road)
            cities.append(_address_city(details))
        return all(_road_matches(roads[0], road) for road in roads[1:]) and all(
            _city_matches(cities[0], city) for city in cities[1:]
        )

    def candidate(
        self,
        listing: Listing,
        item: Any,
        address: AddressQuery | None,
        *,
        require_house_number: bool = False,
    ) -> Candidate | str:
        """Validate one result against every requested address component."""
        if not isinstance(item, dict):
            return "malformed result"

        lat = _to_float(item.get("lat"))
        lng = _to_float(item.get("lon", item.get("lng")))
        if lat is None or lng is None or not _valid_coordinates(lat, lng):
            return "result without valid coordinates"

        raw_address = item.get("address")
        details = raw_address if isinstance(raw_address, dict) else {}

        country_code = str(details.get("country_code") or "").lower()
        if country_code and country_code != "pl":
            return f"outside Poland ({country_code})"

        locality = address is not None and address.street is None
        address_type = str(item.get("addresstype") or item.get("type") or "").lower()
        if address_type in REJECTED_ADDRESS_TYPES and not (
            locality and address_type in LOCALITY_ADDRESS_TYPES
        ):
            return f"not street-level ({address_type})"

        house_number = _clean(str(details.get("house_number") or ""))
        road = _clean(str(details.get("road") or ""))
        if (
            address_type not in ACCEPTED_ADDRESS_TYPES
            and house_number is None
            and road is None
            and not (locality and address_type in LOCALITY_ADDRESS_TYPES)
        ):
            return f"not street-level ({address_type or 'unknown'})"

        containing = self._regions_for_point(lat, lng)
        if not containing:
            return "outside Małopolskie/Śląskie bbox"

        state_region = self._state_region(details.get("state"))
        if state_region is not None and state_region not in containing:
            return f"state {state_region} outside its bbox"

        expected = self.regions.canonical_voivodeship(listing.voivodeship)
        if expected is not None:
            if state_region is not None and state_region != expected:
                return f"region mismatch ({state_region} != {expected})"
            if expected not in containing:
                return f"outside {expected} bbox"

        if address is not None:
            requested_road, requested_number = _split_street(address.street or "")
            if requested_road:
                if road is None:
                    if not _locality_matches(details, requested_road):
                        return "road missing"
                elif not _road_matches(road, requested_road):
                    return f"road mismatch ({road} != {requested_road})"
            if address.city:
                result_city = _address_city(details)
                if not result_city:
                    return "city missing"
                if not _city_matches(result_city, address.city) and not (
                    locality and _locality_address_matches(details, address)
                ):
                    return f"city mismatch ({result_city} != {normalize_text(address.city)})"
            if requested_number is not None:
                if house_number is None:
                    if require_house_number:
                        return "house number missing"
                elif normalize_text(house_number) != normalize_text(requested_number):
                    return f"house number mismatch ({house_number} != {requested_number})"

        score = _candidate_score(address_type, house_number, road, details, address)
        precision = (
            "locality" if locality else ("house" if house_number else (address_type or "street"))
        )
        return score, lat, lng, precision, item

    def bbox_for(
        self,
        listing: Listing,
        address: AddressQuery | None = None,
    ) -> tuple[float, float, float, float] | None:
        region_id = self.regions.canonical_voivodeship(
            listing.voivodeship or (address.state if address is not None else None)
        )
        if region_id is None or not self.regions.has_region(region_id):
            return None
        return self.regions.region(region_id).bbox

    def _source_point(
        self,
        listing: Listing,
        source_lat: float | None,
        source_lng: float | None,
    ) -> tuple[float, float] | None:
        lat = _to_float(source_lat if source_lat is not None else self.source_lat)
        lng = _to_float(source_lng if source_lng is not None else self.source_lng)
        if lat is not None and lng is not None and _valid_coordinates(lat, lng):
            return float(lat), float(lng)

        extra = listing.extra if isinstance(listing.extra, dict) else {}
        containers = [extra]
        for key in ("source", "coordinates", "geo"):
            value = extra.get(key)
            if isinstance(value, dict):
                containers.append(value)
        for container in containers:
            lat = _to_float(container.get("source_lat", container.get("lat")))
            lng = _to_float(container.get("source_lng", container.get("lng", container.get("lon"))))
            if lat is not None and lng is not None and _valid_coordinates(lat, lng):
                return float(lat), float(lng)
        if (
            listing.lat is not None
            and listing.lng is not None
            and _valid_coordinates(listing.lat, listing.lng)
        ):
            return float(listing.lat), float(listing.lng)
        return None

    def _regions_for_point(self, lat: float, lng: float) -> set[str]:
        matches: set[str] = set()
        for region in self.regions.config.regions.values():
            min_lon, min_lat, max_lon, max_lat = region.bbox
            if min_lon <= lng <= max_lon and min_lat <= lat <= max_lat:
                matches.add(region.id)
        return matches

    def _state_region(self, value: Any) -> str | None:
        if not value:
            return None
        text = " ".join(str(value).split())
        normalized = normalize_text(text)
        for prefix in ("wojewodztwo ", "woj "):
            if normalized.startswith(prefix) and " " in text:
                text = text.split(maxsplit=1)[1]
                break
        return self.regions.canonical_voivodeship(text)


class GeocodeWorker:
    """Drain the geocoding queue with Nominatim, one request per second."""

    def __init__(
        self,
        db: Database,
        store: GeocodeStore,
        regions: RegionRegistry,
        fetcher: Fetcher | None = None,
        rps: float | None = None,
    ) -> None:
        self.db = db
        self.store = store
        self.regions = regions
        self.fetcher: Fetcher = fetcher or _default_fetch
        # The CLI may still pass its historical --rps=1.0 default. Enforce the
        # stricter public bulk policy at this boundary so postprocess and the
        # standalone command are safe without requiring a CLI change. Injected
        # fetchers retain their explicit rate for tests/private deployments.
        requested_rps = PUBLIC_NOMINATIM_BULK_RPS if rps is None else rps
        effective_rps = (
            min(requested_rps, PUBLIC_NOMINATIM_BULK_RPS) if fetcher is None else requested_rps
        )
        self.limiter = HostRateLimiter(effective_rps)
        self.resolver = GeocodeResolver(regions)

    def run(self, limit: int = 100, dry_run: bool = False) -> dict[str, Any]:
        """Process up to ``limit`` pending jobs and return counters."""
        jobs = self.store.pending(limit)
        counts: dict[str, Any] = {
            "jobs": len(jobs),
            "cached": 0,
            "negative_cached": 0,
            "duplicates": 0,
            "geocoded": 0,
            "rejected": 0,
            "failed": 0,
            "skipped_existing": 0,
            "missing_listing": 0,
            "requests": 0,
            "dry_run": dry_run,
        }

        for job in jobs:
            try:
                self._process(job, counts, dry_run)
            except Exception as exc:  # defensive: one bad job must not stop the batch
                logger.exception("geocode job %s failed unexpectedly", job.get("id"))
                if not dry_run:
                    self.store.mark_failed(
                        int(job["id"]),
                        f"{type(exc).__name__}: {exc}",
                        retryable=True,
                    )
                counts["failed"] += 1
        return counts

    def _process(
        self,
        job: dict[str, Any],
        counts: dict[str, Any],
        dry_run: bool,
    ) -> None:
        job_id = int(job["id"])
        listing = self.db.get_listing(str(job["source_id"]), str(job["external_id"]))
        if listing is None:
            if not dry_run:
                self.store.mark_rejected(job_id, "listing not found")
            counts["missing_listing"] += 1
            return

        if listing.lat is not None and listing.lng is not None:
            if not dry_run:
                self.store.mark_done(job_id)
            counts["skipped_existing"] += 1
            return

        # Rebuild from the current listing: the stored query is only a snapshot
        # from the moment the job was queued.
        address = build_address_query(listing, self.regions)
        query = build_address(listing)
        if address is None or query is None:
            if not dry_run:
                self.store.mark_rejected(job_id, "no street-level address")
            counts["rejected"] += 1
            return

        if not dry_run and _clean(job.get("query")) != query:
            self.store.update_query(job_id, query)

        cached = self.store.cache_get(query)
        cached_lat = _to_float(cached.get("lat")) if cached is not None else None
        cached_lng = _to_float(cached.get("lng")) if cached is not None else None
        if (
            cached is not None
            and cached_lat is not None
            and cached_lng is not None
            and _valid_coordinates(cached_lat, cached_lng)
        ):
            counts["cached"] += 1
            if not dry_run:
                self._apply(listing, float(cached_lat), float(cached_lng))
                self.store.mark_done(job_id)
                self._apply_to_duplicates(
                    query, job_id, float(cached_lat), float(cached_lng), counts
                )
            return

        rejected = self.store.cache_get_rejection(query)
        if rejected is not None:
            reason = str(rejected.get("reason") or "rejected")
            counts["negative_cached"] += 1
            self._reject_query(query, job_id, reason, counts, dry_run, cache_reason=False)
            return

        outcome = self._lookup(
            listing,
            query,
            address,
            attempt_offset=int(job.get("attempts") or 0),
        )
        counts["requests"] += outcome.requests
        if outcome.status == "failed":
            if not dry_run:
                self.store.mark_failed(
                    job_id,
                    outcome.error or "geocoding failed",
                    retryable=outcome.retryable,
                )
            counts["failed"] += 1
            return

        if outcome.status == "rejected":
            self._reject_query(
                query,
                job_id,
                outcome.error or "rejected",
                counts,
                dry_run,
            )
            return

        if (
            outcome.lat is None
            or outcome.lng is None
            or outcome.item is None
            or not _valid_coordinates(outcome.lat, outcome.lng)
        ):
            self._reject_query(query, job_id, "malformed result", counts, dry_run)
            return

        counts["geocoded"] += 1
        if dry_run:
            return
        item = outcome.item
        self._apply(listing, outcome.lat, outcome.lng)
        self.store.cache_put(
            query,
            {
                "lat": outcome.lat,
                "lng": outcome.lng,
                "provider": PROVIDER,
                "precision": outcome.precision or "street",
                "display_name": item.get("display_name"),
                "raw": item,
            },
        )
        self.store.mark_done(job_id)
        self._apply_to_duplicates(query, job_id, outcome.lat, outcome.lng, counts)

    def _apply_to_duplicates(
        self,
        query: str,
        job_id: int,
        lat: float,
        lng: float,
        counts: dict[str, Any],
    ) -> None:
        """Apply one resolved query to every listing that shared its pending job."""
        for duplicate in self.store.pending_for_query(query, exclude_job_id=job_id):
            listing = self.db.get_listing(
                str(duplicate["source_id"]),
                str(duplicate["external_id"]),
            )
            duplicate_id = int(duplicate["id"])
            if listing is None:
                self.store.mark_rejected(duplicate_id, "listing not found")
                counts["missing_listing"] += 1
            else:
                if listing.lat is None or listing.lng is None:
                    self._apply(listing, lat, lng)
                else:
                    counts["skipped_existing"] += 1
                self.store.mark_done(duplicate_id)
            counts["duplicates"] += 1

    def _reject_query(
        self,
        query: str,
        job_id: int,
        reason: str,
        counts: dict[str, Any],
        dry_run: bool,
        *,
        cache_reason: bool = True,
    ) -> None:
        counts["rejected"] += 1
        if dry_run:
            return
        if cache_reason:
            self.store.cache_put_rejection(query, reason)
        self.store.mark_rejected(job_id, reason)
        for duplicate in self.store.pending_for_query(query, exclude_job_id=job_id):
            listing = self.db.get_listing(
                str(duplicate["source_id"]),
                str(duplicate["external_id"]),
            )
            self.store.mark_rejected(
                int(duplicate["id"]),
                reason if listing is not None else "listing not found",
            )
            if listing is None:
                counts["missing_listing"] += 1
            counts["duplicates"] += 1

    def _lookup(
        self,
        listing: Listing,
        query: str,
        address: AddressQuery | None = None,
        *,
        attempt_offset: int = 0,
    ) -> GeocodeOutcome:
        """Try the structured query variants until one yields a point."""
        if address is None:
            address = build_address_query(listing, self.regions) or AddressQuery(street=query)

        queries = [address]
        if address.street is not None and _street_looks_like_locality(listing):
            locality = build_locality_query(listing, self.regions)
            if locality is not None and locality != address:
                queries.append(locality)

        requests = 0
        reasons: list[str] = []
        for current in queries:
            variants = _query_variants(current, self.resolver.bbox_for(listing, current))
            stop = False
            for params in variants:
                payload, failure, attempts = self._request(params, attempt_offset=attempt_offset)
                requests += attempts
                if failure is not None:
                    return replace(failure, requests=requests)

                evaluation = self._evaluate(
                    listing,
                    payload,
                    current,
                    require_house_number=(
                        _split_street(str(params.get("street") or ""))[1] is not None
                    ),
                )
                if not isinstance(evaluation, str):
                    lat, lng, precision, item = evaluation
                    return GeocodeOutcome(
                        status="ok",
                        lat=lat,
                        lng=lng,
                        precision=precision,
                        item=item,
                        requests=requests,
                    )

                reasons.append(evaluation)
                if not _try_next_variant(evaluation):
                    stop = True
                    break
            if stop:
                break

        reason = _summarise_reasons(reasons)
        logger.info("geocode rejected %r: %s", query, reason)
        return GeocodeOutcome(status="rejected", error=reason, requests=requests)

    def _request(
        self,
        params: dict[str, Any],
        *,
        attempt_offset: int = 0,
    ) -> tuple[Any, GeocodeOutcome | None, int]:
        """Fetch one variant, retrying transient transport/HTTP failures."""
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Language": "pl-PL,pl;q=0.9",
        }

        failure: GeocodeOutcome | None = None
        for attempt in range(1, REQUEST_ATTEMPTS + 1):
            self.limiter.wait(NOMINATIM_URL)
            try:
                response = self.fetcher(
                    NOMINATIM_URL,
                    params=params,
                    headers=headers,
                    timeout=TIMEOUT_SECONDS,
                )
            except Exception as exc:
                failure = GeocodeOutcome(
                    status="failed",
                    error=f"{type(exc).__name__}: {exc}",
                    retryable=True,
                )
                logger.warning("geocode request failed: %s", failure.error)
                if attempt < REQUEST_ATTEMPTS:
                    _backoff(attempt_offset + attempt)
                continue

            status = int(getattr(response, "status_code", 200) or 200)
            if status >= 400:
                retryable = status == 429 or status >= 500
                failure = GeocodeOutcome(
                    status="failed",
                    error=f"HTTP {status}",
                    retryable=retryable,
                )
                logger.warning("geocode HTTP %s for %s", status, params.get("street"))
                if not retryable:
                    return None, failure, attempt
                if attempt < REQUEST_ATTEMPTS:
                    _backoff(
                        attempt_offset + attempt,
                        _retry_after_seconds(response),
                    )
                continue

            try:
                return response.json(), None, attempt
            except Exception as exc:
                failure = GeocodeOutcome(
                    status="failed",
                    error=f"invalid JSON: {exc}",
                    retryable=True,
                )
                logger.warning("geocode %s", failure.error)
                if attempt < REQUEST_ATTEMPTS:
                    _backoff(attempt_offset + attempt)

        return None, failure, REQUEST_ATTEMPTS

    def _evaluate(
        self,
        listing: Listing,
        payload: Any,
        address: AddressQuery | None = None,
        *,
        require_house_number: bool = False,
    ) -> Evaluation:
        """Compatibility wrapper around the deterministic resolver."""
        return self.resolver.evaluate(
            listing,
            payload,
            address,
            require_house_number=require_house_number,
        )

    def _candidate(
        self,
        listing: Listing,
        item: Any,
        address: AddressQuery | None,
        *,
        require_house_number: bool = False,
    ) -> Candidate | str:
        return self.resolver.candidate(
            listing,
            item,
            address,
            require_house_number=require_house_number,
        )

    def _regions_for_point(self, lat: float, lng: float) -> set[str]:
        matches: set[str] = set()
        for region in self.regions.config.regions.values():
            min_lon, min_lat, max_lon, max_lat = region.bbox
            if min_lon <= lng <= max_lon and min_lat <= lat <= max_lat:
                matches.add(region.id)
        return matches

    def _state_region(self, value: Any) -> str | None:
        if not value:
            return None
        text = " ".join(str(value).split())
        normalized = normalize_text(text)
        for prefix in ("wojewodztwo ", "woj "):
            if normalized.startswith(prefix) and " " in text:
                text = text.split(maxsplit=1)[1]
                break
        return self.regions.canonical_voivodeship(text)

    def _apply(self, listing: Listing, lat: float, lng: float) -> None:
        located = replace(listing, lat=lat, lng=lng, geo_source=GEO_SOURCE)
        self.db.update_listing_geo(
            source_id=listing.source_id,
            external_id=listing.external_id,
            lat=lat,
            lng=lng,
            geo_source=GEO_SOURCE,
            canonical_key=canonical_key(located),
        )
