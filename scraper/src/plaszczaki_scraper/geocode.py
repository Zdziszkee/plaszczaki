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
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

import httpx

from plaszczaki_scraper.canonical import canonical_key
from plaszczaki_scraper.db import Database

# Address building and matching live in their own pure module; re-export
# them so this module keeps its public surface.
from plaszczaki_scraper.geocode_address import (  # noqa: F401 - re-exported surface
    _FINAL_REASON_PREFIXES,
    _FLAT_SUFFIX_RE,
    _HOUSE_SUFFIX_RE,
    _REGISTRY,
    _REGISTRY_RESOLVED,
    _ROAD_ABBREVIATIONS,
    _STREET_DESCRIPTION_PREFIXES,
    _STREET_JUNK_RE,
    _STREET_PREFIX_PATTERN,
    _STREET_TOKENS,
    _SUPERSCRIPT_JUNK_RE,
    ACCEPTED_ADDRESS_TYPES,
    LOCALITY_ADDRESS_TYPES,
    POSTAL_CODE_RE,
    REJECTED_ADDRESS_TYPES,
    RETRY_BACKOFF_MAX_SECONDS,
    RETRY_BACKOFF_SECONDS,
    AddressQuery,
    _address_city,
    _backoff,
    _candidate_score,
    _city_matches,
    _clean,
    _default_registry,
    _distance_km,
    _locality_address_matches,
    _locality_fallback_allowed,
    _locality_matches,
    _locality_names,
    _nominatim_params,
    _postal_code,
    _query_variants,
    _retry_after_seconds,
    _road_matches,
    _road_query_variants,
    _road_token_matches,
    _road_tokens,
    _split_street,
    _state_name,
    _street_from_address_text,
    _street_input,
    _street_looks_like_locality,
    _strip_street_prefix,
    _summarise_reasons,
    _to_float,
    _try_next_variant,
    _valid_coordinates,
    _with_house_number,
    _without_flat,
    build_address,
    build_address_query,
    build_locality,
    build_locality_query,
    default_geocode_db_path,
    normalize_query,
)
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.normalize import normalize_text
from plaszczaki_scraper.ratelimit import HostRateLimiter
from plaszczaki_scraper.regions import RegionRegistry

logger = logging.getLogger(__name__)


NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
# Regular/bulk scripts on the public service are restricted to four requests a
# minute, which is stricter than the general one-request-per-second ceiling.
PUBLIC_NOMINATIM_BULK_RPS = 4.0 / 60.0
USER_AGENT = "plaszczaki-scraper/0.1 (+https://github.com/zdziszkee/plaszczaki)"
TIMEOUT_SECONDS = 30.0
GEO_SOURCE = "geocoded_address"
PROVIDER = "nominatim"


Fetcher = Callable[..., Any]
Evaluation = tuple[float, float, str, dict[str, Any]] | str
# score, lat, lng, precision, item
Candidate = tuple[int, float, float, str, dict[str, Any]]

REQUEST_ATTEMPTS = 2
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


def _now_ms() -> int:
    return int(time.time() * 1000)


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
