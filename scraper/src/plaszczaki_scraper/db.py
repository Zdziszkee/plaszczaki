"""SQLite persistence for scraped listings.

The schema is owned by the web app (Drizzle). This module verifies the expected
tables/columns and then reads and writes with plain ``sqlite3``.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import time
import uuid
from collections.abc import Generator, Iterable, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from plaszczaki_scraper.attributes import (
    ATTRIBUTE_COLUMNS,
    BOOLEAN_ATTRIBUTE_COLUMNS,
    normalize_attributes,
)
from plaszczaki_scraper.canonical import canonical_key
from plaszczaki_scraper.config import SourceConfig, SourcesConfig, repo_root
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.plans.buildability import plot_buildability

LISTING_COLUMNS = (
    "source_id",
    "external_id",
    "url",
    "title",
    "description",
    "offer_type",
    "property_type",
    "market",
    "price_kind",
    "price_unit",
    "price_pln",
    "rent_pln",
    "deposit_pln",
    "price_per_m2_pln",
    "area_m2",
    "land_area_m2",
    "rooms",
    "floor",
    "floor_label",
    "build_year",
    *ATTRIBUTE_COLUMNS,
    "voivodeship",
    "county",
    "commune",
    "city",
    "district",
    "street",
    "address_text",
    "lat",
    "lng",
    "geo_source",
    "images",
    "seller_type",
    "seller_name",
    "published_at",
    "modified_at",
    "auction_date",
    "auction_round",
    "case_number",
    "extraction_method",
    "extraction_model",
    "extra",
    "canonical_key",
)

TRACKED_COLUMNS = tuple(
    column for column in LISTING_COLUMNS if column not in {"source_id", "external_id"}
)

# Parcel enrichment columns. They are written by the parcels stage, never by
# source adapters, so they stay out of LISTING_COLUMNS/TRACKED_COLUMNS.
PARCEL_COLUMNS = (
    "parcel_id",
    "parcel_region",
    "parcel_land_use",
    "parcel_land_category",
    "parcel_mpzp_status",
    "parcel_mpzp_ref",
    "parcel_mpzp_changed_at",
    "parcel_pog_status",
    "parcel_pog_ref",
    "parcel_pog_changed_at",
    "parcel_checked_at",
    "parcel_source_updated_at",
    "parcel_facts",
)

# Explicit projection for objective-fact extraction. Obsolete offer statistics
# are deliberately excluded so new code cannot read or write them.
FACT_INPUT_COLUMNS = (
    "id",
    *LISTING_COLUMNS,
    "first_seen_at",
    "listing_facts",
    "listing_facts_version",
    "listing_facts_at",
)

#: Columns ``facts.PriceModel`` reads to build its comparable-price baseline.
#: The baseline is built from every listing on every postprocess run, so it
#: selects these instead of the full 71-column fact input set.
PRICE_MODEL_COLUMNS = (
    "id",
    "canonical_key",
    "source_id",
    "external_id",
    "property_type",
    "offer_type",
    "price_pln",
    "rent_pln",
    "price_per_m2_pln",
    "area_m2",
    "land_area_m2",
    "lat",
    "lng",
    "city",
    "commune",
    "district",
    "county",
    "voivodeship",
    "building_type",
    "market",
    "rooms",
)

MINUTE_MS = 60_000
DEFAULT_REFRESH_MINUTES = 30
DEFAULT_STALE_RUN_MS = 15 * MINUTE_MS
RUN_STATUSES = frozenset({"ok", "partial", "failed", "blocked", "empty", "deferred", "interrupted"})

# ``listing_plan`` enums shared with the web app (``web/src/lib/listing-types``).
PLAN_KINDS = frozenset({"mpzp", "pog", "suikzp"})
PLAN_ROLES = frozenset({"binding", "project", "study", "archived"})
PLAN_METHODS = frozenset({"vector", "raster", "declared", "coverage_only"})
PLAN_CONFIDENCES = frozenset({"low", "medium", "high"})

EXPECTED_SCHEMA: dict[str, set[str]] = {
    "source": {"id", "label", "homepage_url", "adapter", "enabled", "created_at"},
    "source_catalog": {
        "id",
        "label",
        "homepage_url",
        "adapter",
        "kind",
        "tier",
        "catalog_status",
        "config_enabled",
        "config_refresh_minutes",
        "incremental",
        "notes",
        "blocker",
        "last_verified",
        "recheck_days",
        "config_hash",
        "config_synced_at",
        "catalog_present",
        "period_minutes_override",
        "next_run_at_override",
        "schedule_version",
        "schedule_updated_at",
        "schedule_updated_by_user_id",
    },
    "source_schedule": {
        "source_id",
        "mode",
        "next_run_at",
        "is_override",
        "updated_at",
    },
    "source_schedule_audit": {
        "id",
        "source_id",
        "actor_user_id",
        "actor_email_snapshot",
        "action",
        "before_json",
        "after_json",
        "reason",
        "request_id",
        "created_at",
    },
    "scraper_source_state": {
        "source_id",
        "recrawl_minutes",
        "next_run_at",
        "paused_until",
        "last_run_at",
        "last_finished_at",
        "last_status",
        "consecutive_failures",
        "version",
        "updated_at",
        "updated_by_user_id",
    },
    "scraper_worker": {
        "kind",
        "worker_id",
        "hostname",
        "status",
        "started_at",
        "finished_at",
        "heartbeat_at",
        "report",
    },
    "scraper_audit": {
        "id",
        "source_id",
        "actor_user_id",
        "actor_email_snapshot",
        "action",
        "before_json",
        "after_json",
        "reason",
        "request_id",
        "created_at",
    },
    "listing": {
        "id",
        *LISTING_COLUMNS,
        "first_seen_at",
        "last_seen_at",
        "status",
        "gone_at",
        "last_checked_at",
        "recheck_misses",
        "last_price_change_at",
        "listing_facts",
        "listing_facts_version",
        "listing_facts_at",
        "plot_buildability",
        *PARCEL_COLUMNS,
    },
    "listing_snapshot": {
        "id",
        "listing_id",
        "observed_at",
        "price_pln",
        "changed",
    },
    "listing_event": {
        "id",
        "listing_id",
        "kind",
        "observed_at",
        "old_price_pln",
        "new_price_pln",
        "old_rent_pln",
        "new_rent_pln",
        "changed",
        "meta",
    },
    "listing_plan": {
        "id",
        "listing_id",
        "plan_key",
        "kind",
        "role",
        "status",
        "zone_symbol",
        "zone_label",
        "buildable_pct",
        "method",
        "confidence",
        "source",
        "source_url",
        "valid_from",
        "valid_to",
        "details",
        "observed_at",
        "created_at",
    },
    "scraper_run": {
        "id",
        "source_id",
        "mode",
        "lane",
        "region_ids",
        "offer_types",
        "worker_id",
        "heartbeat_at",
        "started_at",
        "finished_at",
        "status",
        "stats",
        "error",
        "trace",
    },
    "scraper_checkpoint": {
        "source_id",
        "query_key",
        "cursor",
        "etag",
        "updated_at",
    },
    "llm_job": {
        "id",
        "source_id",
        "url",
        "kind",
        "input_hash",
        "model",
        "prompt_version",
        "status",
        "attempts",
        "cost_usd",
        "input_tokens",
        "output_tokens",
        "response_json",
        "error",
        "created_at",
        "updated_at",
    },
    "rcn_import": {
        "id",
        "region_id",
        "object_kind",
        "source_url",
        "etag",
        "last_modified",
        "file_sha256",
        "status",
        "started_at",
        "finished_at",
        "source_rows",
        "imported_rows",
        "skipped_rows",
        "error",
    },
    "rcn_transaction": {
        "id",
        "transaction_key",
        "county_teryt",
        "region_id",
        "iip_namespace",
        "local_id",
        "version_at",
        "designation",
        "transaction_type",
        "market",
        "seller_type",
        "buyer_type",
        "gross_price_pln",
        "vat_pln",
        "document_ref",
        "document_date",
        "document_creator",
        "property_kind",
        "right_kind",
        "share_raw",
        "share_fraction",
        "land_area_m2",
        "property_price_pln",
        "property_vat_pln",
        "description",
        "source_url",
        "record_hash",
        "first_seen_at",
        "last_seen_at",
    },
    "rcn_transaction_object": {
        "id",
        "transaction_id",
        "object_key",
        "region_id",
        "object_kind",
        "object_id",
        "object_number",
        "address_text",
        "city",
        "street",
        "function_raw",
        "rooms",
        "floor",
        "usable_area_m2",
        "ancillary_area_m2",
        "plot_area_m2",
        "mpzp_purpose",
        "land_use",
        "building_type_raw",
        "object_price_pln",
        "object_vat_pln",
        "info",
        "lat",
        "lng",
        "geo_cell_lat",
        "geo_cell_lng",
        "source_layer",
        "source_gid",
        "comparable_price_pln",
        "comparable_area_m2",
        "price_per_m2_pln",
        "exclusion_reason",
        "record_hash",
        "last_seen_import_id",
        "first_seen_at",
        "last_seen_at",
    },
}


class SchemaError(RuntimeError):
    """Raised when the SQLite schema does not match the web app's migrations."""


class ScheduleConflict(RuntimeError):
    """Raised when a user edits a schedule after another actor changed it."""


class UpsertResult(StrEnum):
    INSERTED = "inserted"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class RunSummary:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    details_ok: int = 0
    details_failed: int = 0
    removed: int = 0
    out_of_scope: int = 0
    skipped_region: int = 0
    skipped_robots: int = 0
    http_errors: int = 0


def default_database_path() -> Path:
    override = os.environ.get("DATABASE_URL")
    if override:
        path = Path(override).expanduser()
        return path if path.is_absolute() else (repo_root() / path).resolve()
    return repo_root() / "data" / "plaszczaki.db"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _parcel_signature(facts: dict[str, Any] | None) -> tuple[Any, ...] | None:
    if not facts:
        return None
    groups = facts.get("plans") or {}
    plan_groups = tuple(
        sorted(
            (
                str(key),
                str((group or {}).get("status") or ""),
                tuple(
                    sorted(
                        (
                            str(plan.get("id") or ""),
                            str(plan.get("status") or ""),
                            str(plan.get("publishDate") or ""),
                        )
                        for plan in ((group or {}).get("plans") or [])
                        if isinstance(plan, dict)
                    )
                ),
            )
            for key, group in groups.items()
        )
    )
    return (
        facts.get("landUse"),
        facts.get("landCategory"),
        plan_groups,
    )


def _parcel_summary(facts: dict[str, Any] | None) -> dict[str, Any] | None:
    if not facts:
        return None
    groups = facts.get("plans") or {}
    return {
        "landUse": facts.get("landUse"),
        "landCategory": facts.get("landCategory"),
        "plans": {
            str(key): {
                "status": (group or {}).get("status"),
                "plans": [
                    {
                        "id": plan.get("id"),
                        "status": plan.get("status"),
                        "publishDate": plan.get("publishDate"),
                    }
                    for plan in ((group or {}).get("plans") or [])
                    if isinstance(plan, dict)
                ],
            }
            for key, group in groups.items()
        },
    }


def _preferred_plan_ref(group: dict[str, Any] | None) -> str | None:
    plans = (group or {}).get("plans") or []
    for status in ("binding", "adoption", "in_progress", "obsolete"):
        for plan in plans:
            if isinstance(plan, dict) and plan.get("status") == status:
                return str(plan.get("url") or "") or None
    if plans and isinstance(plans[0], dict):
        return str(plans[0].get("url") or "") or None
    return None


def _scope_values(
    *,
    lane: str,
    region_ids: Iterable[str],
    offer_types: Iterable[str],
) -> tuple[str, str, str]:
    return (
        lane,
        _json(sorted(set(region_ids))),
        _json(sorted(set(offer_types))),
    )


def _stats(row: sqlite3.Row) -> dict[str, Any]:
    try:
        value = json.loads(row["stats"] or "{}")
    except TypeError, json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _source_hash(source: SourceConfig) -> str:
    payload = _json(asdict(source)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _schedule_snapshot(
    catalog: sqlite3.Row | None,
    schedule: sqlite3.Row | None,
) -> dict[str, Any]:
    return {
        "period_minutes_override": (
            catalog["period_minutes_override"] if catalog is not None else None
        ),
        "next_run_at_override": (catalog["next_run_at_override"] if catalog is not None else None),
        "schedule_version": catalog["schedule_version"] if catalog is not None else None,
        "schedule": dict(schedule) if schedule is not None else None,
    }


class _UnsetType:
    __slots__ = ()


_UNSET = _UnsetType()


def _listing_values(listing: Listing) -> dict[str, Any]:
    normalize_attributes(listing)
    values = {
        "source_id": listing.source_id,
        "external_id": listing.external_id,
        "canonical_key": canonical_key(listing),
        "url": listing.url,
        "title": listing.title,
        "description": listing.description,
        "offer_type": listing.offer_type,
        "property_type": listing.property_type,
        "market": listing.market,
        "price_kind": listing.price_kind,
        "price_unit": listing.price_unit,
        "price_pln": listing.price_pln,
        "rent_pln": listing.rent_pln,
        "deposit_pln": listing.deposit_pln,
        "price_per_m2_pln": listing.price_per_m2_pln,
        "area_m2": listing.area_m2,
        "land_area_m2": listing.land_area_m2,
        "rooms": listing.rooms,
        "floor": listing.floor,
        "floor_label": listing.floor_label,
        "build_year": listing.build_year,
        "voivodeship": listing.voivodeship,
        "county": listing.county,
        "commune": listing.commune,
        "city": listing.city,
        "district": listing.district,
        "street": listing.street,
        "address_text": listing.address_text,
        "lat": listing.lat,
        "lng": listing.lng,
        "geo_source": listing.geo_source,
        "images": _json(listing.images),
        "seller_type": listing.seller_type,
        "seller_name": listing.seller_name,
        "published_at": listing.published_at,
        "modified_at": listing.modified_at,
        "auction_date": listing.auction_date,
        "auction_round": listing.auction_round,
        "case_number": listing.case_number,
        "extraction_method": listing.extraction_method,
        "extraction_model": listing.extraction_model,
        "extra": _json(listing.extra),
    }
    values.update({column: getattr(listing, column) for column in ATTRIBUTE_COLUMNS})
    return values


_ENRICHMENT_KEYS = (
    "extracted_facts",
    "extracted_facts_model",
    "extracted_attributes",
    "attribute_extraction",
)


_ADDRESS_COLUMNS = ("voivodeship", "city", "street", "address_text")


def _preserve_enrichment(listing: Listing, row: sqlite3.Row) -> None:
    """Keep geocoded coordinates and cached LLM output across rescrapes."""
    if (listing.lat is None or listing.lng is None) and (
        row["lat"] is not None and row["lng"] is not None
    ):
        unchanged_address = all(
            row[column] == getattr(listing, column) for column in _ADDRESS_COLUMNS
        )
        if unchanged_address:
            listing.lat = row["lat"]
            listing.lng = row["lng"]
            listing.geo_source = listing.geo_source or row["geo_source"]

    if row["title"] != listing.title or row["description"] != listing.description:
        return
    raw = row["extra"]
    if not raw:
        return
    try:
        old = json.loads(raw)
    except json.JSONDecodeError:
        return
    if not isinstance(old, dict):
        return
    for key in _ENRICHMENT_KEYS:
        if key in old and key not in listing.extra:
            listing.extra[key] = old[key]


def _attribute_row_values(row: sqlite3.Row) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for column in ATTRIBUTE_COLUMNS:
        value = row[column]
        if column in BOOLEAN_ATTRIBUTE_COLUMNS and value is not None:
            value = bool(value)
        values[column] = value
    return values


def _row_to_listing(row: sqlite3.Row) -> Listing:
    images = json.loads(row["images"]) if row["images"] else []
    extra = json.loads(row["extra"]) if row["extra"] else {}
    return Listing(
        source_id=row["source_id"],
        external_id=row["external_id"],
        url=row["url"],
        title=row["title"],
        description=row["description"],
        offer_type=row["offer_type"],
        property_type=row["property_type"],
        market=row["market"] or "unknown",
        price_kind=row["price_kind"] or "asking",
        price_unit=row["price_unit"] or "total",
        price_pln=row["price_pln"],
        rent_pln=row["rent_pln"],
        deposit_pln=row["deposit_pln"],
        price_per_m2_pln=row["price_per_m2_pln"],
        area_m2=row["area_m2"],
        land_area_m2=row["land_area_m2"],
        rooms=row["rooms"],
        floor=row["floor"],
        floor_label=row["floor_label"],
        build_year=row["build_year"],
        **_attribute_row_values(row),
        voivodeship=row["voivodeship"],
        county=row["county"],
        commune=row["commune"],
        city=row["city"],
        district=row["district"],
        street=row["street"],
        address_text=row["address_text"],
        lat=row["lat"],
        lng=row["lng"],
        geo_source=row["geo_source"],
        images=images,
        seller_type=row["seller_type"],
        seller_name=row["seller_name"],
        published_at=row["published_at"],
        modified_at=row["modified_at"],
        auction_date=row["auction_date"],
        auction_round=row["auction_round"],
        case_number=row["case_number"],
        extraction_method=row["extraction_method"] or "adapter",
        extraction_model=row["extraction_model"],
        extra=extra,
    )


def _price_event_kind(old: dict[str, Any], values: dict[str, Any]) -> str:
    """Classify a price/rent change for the lifecycle journal."""
    old_price = old["price_pln"] if old["price_pln"] is not None else old["rent_pln"]
    new_price = values["price_pln"] if values["price_pln"] is not None else values["rent_pln"]
    if old_price is None or new_price is None or new_price == old_price:
        return "price_changed"
    return "price_up" if new_price > old_price else "price_down"


class Database:
    """Small, explicit SQLite gateway used by the runner."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA busy_timeout = 30000")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA synchronous = NORMAL")
        # Keep the write-ahead log bounded: with a long-lived reader SQLite
        # cannot reset the WAL, and without a size limit it grows without bound.
        self.conn.execute("PRAGMA journal_size_limit = 67108864")

    def close(self) -> None:
        # Passive: never blocks other readers/writers, just merges what it can.
        with suppress(sqlite3.Error):
            self.conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
        self.conn.close()

    def __enter__(self) -> Database:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Generator[None]:
        """Serialize a read/check/write sequence against other SQLite workers."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.rollback()
            raise
        else:
            self.conn.commit()

    def verify_schema(self) -> None:
        for table, expected in EXPECTED_SCHEMA.items():
            row = self.conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = ?",
                (table,),
            ).fetchone()
            if row is None:
                raise SchemaError(
                    f"missing table '{table}'; run `bun run db:migrate` first",
                )
            actual = {
                str(column["name"])
                for column in self.conn.execute(f"PRAGMA table_info({table})").fetchall()
            }
            missing = expected - actual
            if missing:
                raise SchemaError(
                    f"table '{table}' is missing columns {sorted(missing)}; "
                    "run `bun run db:migrate` first",
                )

    def upsert_source(
        self,
        *,
        source_id: str,
        label: str,
        homepage_url: str,
        adapter: str,
        enabled: bool = True,
    ) -> None:
        now = _now_ms()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO source (id, label, homepage_url, adapter, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    label = excluded.label,
                    homepage_url = excluded.homepage_url,
                    adapter = excluded.adapter,
                    enabled = excluded.enabled
                """,
                (source_id, label, homepage_url, adapter, int(enabled), now),
            )

    def sync_source_catalog(
        self,
        catalog: SourcesConfig | Iterable[SourceConfig],
        *,
        now_ms: int | None = None,
        prune_missing: bool = True,
    ) -> dict[str, int]:
        """Mirror config without overwriting user-owned schedule overrides.

        Rows absent from the config remain available for audit/history, but are
        marked ``catalog_present = 0`` so no scheduler can select them.
        """
        sources = list(catalog.sources.values() if isinstance(catalog, SourcesConfig) else catalog)
        ids = [source.id for source in sources]
        if len(ids) != len(set(ids)):
            raise ValueError("source catalog contains duplicate ids")
        now = _now_ms() if now_ms is None else now_ms

        with self.transaction():
            existing = {
                str(row["id"]): dict(row)
                for row in self.conn.execute("SELECT * FROM source_catalog").fetchall()
            }
            pruned = 0
            if prune_missing:
                if ids:
                    cursor = self.conn.execute(
                        "UPDATE source_catalog SET catalog_present = 0 "
                        "WHERE catalog_present != 0 AND id NOT IN "
                        f"({','.join('?' for _ in ids)})",
                        ids,
                    )
                else:
                    cursor = self.conn.execute(
                        "UPDATE source_catalog SET catalog_present = 0 WHERE catalog_present != 0"
                    )
                pruned = max(cursor.rowcount, 0)

            for source in sources:
                self.conn.execute(
                    """
                    INSERT INTO source_catalog (
                        id, label, homepage_url, adapter, kind, tier,
                        catalog_status, config_enabled, config_refresh_minutes,
                        incremental, notes, blocker, last_verified, recheck_days,
                        config_hash, config_synced_at, catalog_present,
                        schedule_version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    ON CONFLICT(id) DO UPDATE SET
                        label = excluded.label,
                        homepage_url = excluded.homepage_url,
                        adapter = excluded.adapter,
                        kind = excluded.kind,
                        tier = excluded.tier,
                        catalog_status = excluded.catalog_status,
                        config_enabled = excluded.config_enabled,
                        config_refresh_minutes = excluded.config_refresh_minutes,
                        incremental = excluded.incremental,
                        notes = excluded.notes,
                        blocker = excluded.blocker,
                        last_verified = excluded.last_verified,
                        recheck_days = excluded.recheck_days,
                        config_hash = excluded.config_hash,
                        config_synced_at = excluded.config_synced_at,
                        catalog_present = 1
                    """,
                    (
                        source.id,
                        source.label,
                        source.urls[0],
                        source.adapter,
                        source.kind,
                        source.tier,
                        source.status,
                        int(source.enabled),
                        source.refresh_minutes,
                        int(source.incremental),
                        source.notes,
                        source.blocker or "",
                        source.last_verified or "",
                        source.recheck_days,
                        _source_hash(source),
                        now,
                        1,
                    ),
                )
                previous = existing.get(source.id)
                if (
                    previous is not None
                    and previous["config_refresh_minutes"] != source.refresh_minutes
                    and previous["period_minutes_override"] is None
                    and previous["next_run_at_override"] is None
                ):
                    period = source.refresh_minutes or DEFAULT_REFRESH_MINUTES
                    self.conn.execute(
                        """
                        UPDATE source_schedule
                        SET next_run_at = coalesce(
                            (
                                SELECT started_at FROM scraper_run
                                WHERE source_id = ? AND mode = source_schedule.mode
                                ORDER BY started_at DESC LIMIT 1
                            ),
                            updated_at
                        ) + ?, updated_at = ?
                        WHERE source_id = ? AND is_override = 0
                        """,
                        (source.id, period * MINUTE_MS, now, source.id),
                    )
                if source.incremental and source.adapter is not None:
                    self._ensure_schedule_row(source.id, "incremental", now)
                if source.adapter is not None:
                    state = self._ensure_scraper_source_state_row(source.id, now)
                    self._reconcile_scraper_source_state(
                        source.id,
                        state,
                        source.refresh_minutes or DEFAULT_REFRESH_MINUTES,
                        now,
                    )

        return {
            "present": len(sources),
            "inserted": sum(source.id not in existing for source in sources),
            "updated": sum(source.id in existing for source in sources),
            "pruned": pruned,
        }

    def _ensure_schedule_row(
        self,
        source_id: str,
        mode: str,
        now_ms: int,
    ) -> sqlite3.Row | None:
        row = self.conn.execute(
            "SELECT * FROM source_schedule WHERE source_id = ? AND mode = ?",
            (source_id, mode),
        ).fetchone()
        if row is not None:
            return row
        catalog = self.conn.execute(
            "SELECT * FROM source_catalog WHERE id = ?",
            (source_id,),
        ).fetchone()
        if catalog is None:
            return None
        period = self._period_minutes(catalog)
        last_run = self.conn.execute(
            """
            SELECT started_at FROM scraper_run
            WHERE source_id = ? AND mode = ?
            ORDER BY started_at DESC LIMIT 1
            """,
            (source_id, mode),
        ).fetchone()
        next_run = catalog["next_run_at_override"]
        if next_run is None:
            next_run = (
                int(last_run["started_at"]) + period * MINUTE_MS if last_run is not None else now_ms
            )
        self.conn.execute(
            """
            INSERT INTO source_schedule (source_id, mode, next_run_at, is_override, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                source_id,
                mode,
                next_run,
                int(
                    catalog["period_minutes_override"] is not None
                    or catalog["next_run_at_override"] is not None
                ),
                now_ms,
            ),
        )
        return self.conn.execute(
            "SELECT * FROM source_schedule WHERE source_id = ? AND mode = ?",
            (source_id, mode),
        ).fetchone()

    def ensure_source_schedules(
        self,
        source_id: str,
        modes: Iterable[str],
        *,
        now_ms: int | None = None,
    ) -> list[dict[str, Any]]:
        """Create missing schedule keys for a source without resetting due times."""
        now = _now_ms() if now_ms is None else now_ms
        normalized = (modes,) if isinstance(modes, str) else tuple(modes)
        rows: list[dict[str, Any]] = []
        with self.transaction():
            for mode in normalized:
                self._validate_mode(mode)
                row = self._ensure_schedule_row(source_id, mode, now)
                if row is not None:
                    rows.append(dict(row))
        return rows

    @staticmethod
    def _period_minutes(catalog: sqlite3.Row) -> int:
        period = catalog["period_minutes_override"] or catalog["config_refresh_minutes"]
        return int(period or DEFAULT_REFRESH_MINUTES)

    @staticmethod
    def _validate_mode(mode: str) -> None:
        if not mode:
            raise ValueError("schedule mode must not be empty")

    def get_source_schedule(
        self, source_id: str, mode: str = "incremental"
    ) -> dict[str, Any] | None:
        self._validate_mode(mode)
        row = self.conn.execute(
            "SELECT * FROM source_schedule WHERE source_id = ? AND mode = ?",
            (source_id, mode),
        ).fetchone()
        return dict(row) if row is not None else None

    def source_schedule(self, source_id: str, mode: str = "incremental") -> dict[str, Any] | None:
        """Compatibility name used by the scheduler's schedule-state adapter."""
        return self.get_source_schedule(source_id, mode)

    def list_source_schedules(
        self,
        *,
        source_ids: Iterable[str] | None = None,
        mode: str | None = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if source_ids is not None:
            ids = sorted(set(source_ids))
            if not ids:
                return []
            conditions.append(f"s.source_id IN ({','.join('?' for _ in ids)})")
            params.extend(ids)
        if mode is not None:
            self._validate_mode(mode)
            conditions.append("s.mode = ?")
            params.append(mode)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        rows = self.conn.execute(
            f"""
            SELECT s.*, c.period_minutes_override, c.next_run_at_override,
                   c.config_refresh_minutes, c.config_enabled, c.incremental,
                   c.catalog_present, c.catalog_status
            FROM source_schedule AS s
            JOIN source_catalog AS c ON c.id = s.source_id
            {where}
            ORDER BY s.source_id, s.mode
            """,
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def due_source_ids(
        self,
        *,
        mode: str = "incremental",
        now_ms: int | None = None,
        source_ids: Iterable[str] | None = None,
    ) -> list[str]:
        """Return enabled, present, incremental sources due for one mode."""
        self._validate_mode(mode)
        now = _now_ms() if now_ms is None else now_ms
        params: list[Any] = []
        filter_sql = ""
        if source_ids is not None:
            ids = sorted(set(source_ids))
            if not ids:
                return []
            filter_sql = f" AND c.id IN ({','.join('?' for _ in ids)})"
            params.extend(ids)
        rows = self.conn.execute(
            f"""
            SELECT c.id, c.next_run_at_override, s.next_run_at
            FROM source_catalog AS c
            LEFT JOIN source_schedule AS s ON s.source_id = c.id AND s.mode = ?
            WHERE c.catalog_present = 1
              AND c.config_enabled = 1
              AND c.incremental = 1
              AND c.adapter IS NOT NULL
              AND c.catalog_status = 'implemented'
              AND coalesce(s.next_run_at, c.next_run_at_override, ?) <= ?
              {filter_sql}
            ORDER BY c.id
            """,
            (mode, now, now, *params),
        ).fetchall()
        return [str(row["id"]) for row in rows]

    def claim_source_schedule(
        self,
        source_id: str,
        mode: str = "incremental",
        *,
        worker_id: str | None = None,
        force: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim a due source and move its next run into the future."""
        self._validate_mode(mode)
        now = _now_ms() if now_ms is None else now_ms
        with self.transaction():
            catalog = self.conn.execute(
                "SELECT * FROM source_catalog WHERE id = ?",
                (source_id,),
            ).fetchone()
            if (
                catalog is None
                or not catalog["catalog_present"]
                or not catalog["config_enabled"]
                or catalog["adapter"] is None
                or catalog["catalog_status"] != "implemented"
            ):
                return None
            schedule = self._ensure_schedule_row(source_id, mode, now)
            if schedule is None or (not force and int(schedule["next_run_at"]) > now):
                return None
            period = self._period_minutes(catalog)
            next_run = now + period * MINUTE_MS
            self.conn.execute(
                """
                UPDATE source_schedule
                SET next_run_at = ?, updated_at = ?
                WHERE source_id = ? AND mode = ?
                """,
                (next_run, now, source_id, mode),
            )
        return {
            "source_id": source_id,
            "mode": mode,
            "worker_id": worker_id,
            "claimed_at": now,
            "previous_next_run_at": int(schedule["next_run_at"]),
            "next_run_at": next_run,
            "period_minutes": period,
        }

    # ------------------------------------------------------------------
    # Source-level scraper state
    # ------------------------------------------------------------------

    def _reconcile_scraper_source_state(
        self,
        source_id: str,
        state: sqlite3.Row,
        configured_minutes: int,
        now_ms: int,
    ) -> None:
        """Align an existing state row with the configured recrawl interval.

        The config catalog is the source of truth for the interval, but a state
        row written by an older config keeps its old ``recrawl_minutes`` and a
        stale ``next_run_at``. Rewriting both keeps existing deployments from
        waiting out a previous 3h/24h cadence. A cycle that is currently running
        owns its claimed ``next_run_at``, so only the interval is updated there.
        """
        current_minutes = state["recrawl_minutes"]
        if current_minutes is not None and int(current_minutes) == configured_minutes:
            return

        active_run = self.conn.execute(
            "SELECT 1 FROM scraper_run WHERE source_id = ? AND status = 'running' LIMIT 1",
            (source_id,),
        ).fetchone()
        if active_run is not None:
            self.conn.execute(
                """
                UPDATE scraper_source_state
                SET recrawl_minutes = ?, updated_at = ?
                WHERE source_id = ?
                """,
                (configured_minutes, now_ms, source_id),
            )
            return

        base = state["last_finished_at"] or state["last_run_at"]
        if base is None:
            self.conn.execute(
                """
                UPDATE scraper_source_state
                SET recrawl_minutes = ?, updated_at = ?
                WHERE source_id = ?
                """,
                (configured_minutes, now_ms, source_id),
            )
            return

        next_run_at = max(now_ms, int(base) + configured_minutes * MINUTE_MS)
        self.conn.execute(
            """
            UPDATE scraper_source_state
            SET recrawl_minutes = ?, next_run_at = ?, updated_at = ?
            WHERE source_id = ?
            """,
            (configured_minutes, next_run_at, now_ms, source_id),
        )

    def _ensure_scraper_source_state_row(
        self,
        source_id: str,
        now_ms: int,
        recrawl_minutes: int | None = None,
    ) -> sqlite3.Row:
        row = self.conn.execute(
            "SELECT * FROM scraper_source_state WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        if row is not None:
            return row

        catalog = self.conn.execute(
            "SELECT * FROM source_catalog WHERE id = ?",
            (source_id,),
        ).fetchone()
        if catalog is None:
            raise ValueError(f"unknown source '{source_id}'")

        configured = recrawl_minutes or self._period_minutes(catalog)
        last_run = self.conn.execute(
            "SELECT max(started_at) AS started_at FROM scraper_run WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        legacy = self.conn.execute(
            "SELECT min(next_run_at) AS next_run_at FROM source_schedule WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        next_run = now_ms
        if legacy is not None and legacy["next_run_at"] is not None:
            next_run = int(legacy["next_run_at"])
        elif last_run is not None and last_run["started_at"] is not None:
            next_run = int(last_run["started_at"]) + configured * MINUTE_MS

        self.conn.execute(
            """
            INSERT INTO scraper_source_state (
                source_id, recrawl_minutes, next_run_at, consecutive_failures,
                version, updated_at
            ) VALUES (?, ?, ?, 0, 1, ?)
            """,
            (source_id, configured, next_run, now_ms),
        )
        created = self.conn.execute(
            "SELECT * FROM scraper_source_state WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        assert created is not None
        return created

    def ensure_scraper_source_state(
        self,
        source_id: str,
        *,
        recrawl_minutes: int | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        now = _now_ms() if now_ms is None else now_ms
        with self.transaction():
            row = self._ensure_scraper_source_state_row(
                source_id,
                now,
                recrawl_minutes=recrawl_minutes,
            )
        return dict(row)

    def get_scraper_source_state(self, source_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM scraper_source_state WHERE source_id = ?",
            (source_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def list_scraper_source_states(
        self,
        *,
        source_ids: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        conditions: list[str] = []
        params: list[Any] = []
        if source_ids is not None:
            ids = sorted(set(source_ids))
            if not ids:
                return []
            conditions.append(f"source_id IN ({','.join('?' for _ in ids)})")
            params.extend(ids)
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        rows = self.conn.execute(
            f"SELECT * FROM scraper_source_state{where} ORDER BY source_id",
            params,
        ).fetchall()
        return [dict(row) for row in rows]

    def claim_scraper_source(
        self,
        source_id: str,
        *,
        force: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim a due source for one full recrawl cycle.

        Pausing always wins unless ``force`` is explicitly requested by an
        operator. The claimed row stays due only until the cycle finishes; the
        runner rewrites ``next_run_at`` from the finish time.
        """
        now = _now_ms() if now_ms is None else now_ms
        with self.transaction():
            catalog = self.conn.execute(
                "SELECT * FROM source_catalog WHERE id = ?",
                (source_id,),
            ).fetchone()
            if (
                catalog is None
                or not catalog["catalog_present"]
                or not catalog["config_enabled"]
                or catalog["adapter"] is None
                or catalog["catalog_status"] != "implemented"
            ):
                return None
            state = self._ensure_scraper_source_state_row(source_id, now)
            paused_until = state["paused_until"]
            if not force and paused_until is not None and int(paused_until) > now:
                return None
            if not force and int(state["next_run_at"]) > now:
                return None

            recrawl = int(state["recrawl_minutes"] or self._period_minutes(catalog))
            if recrawl < 1:
                recrawl = self._period_minutes(catalog)
            # Keep the source claimed while the (potentially long) cycle runs.
            self.conn.execute(
                """
                UPDATE scraper_source_state
                SET next_run_at = ?, last_run_at = ?, updated_at = ?
                WHERE source_id = ?
                """,
                (now + recrawl * MINUTE_MS, now, now, source_id),
            )
        return {
            "source_id": source_id,
            "claimed_at": now,
            "previous_next_run_at": int(state["next_run_at"]),
            "recrawl_minutes": recrawl,
            "paused_until": paused_until,
        }

    def finish_scraper_source(
        self,
        source_id: str,
        *,
        status: str,
        finished_at: int | None = None,
        retry_immediately: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Record the cycle outcome and schedule the next source-level recrawl."""
        now = _now_ms() if now_ms is None else now_ms
        finished = now if finished_at is None else finished_at
        with self.transaction():
            state = self.conn.execute(
                "SELECT * FROM scraper_source_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
            if state is None:
                return None
            recrawl = int(state["recrawl_minutes"] or DEFAULT_REFRESH_MINUTES)
            if recrawl < 1:
                recrawl = DEFAULT_REFRESH_MINUTES
            failures = int(state["consecutive_failures"] or 0)
            if status in {"failed", "blocked", "interrupted"}:
                failures += 1
            elif status in {"ok", "empty", "partial", "deferred"}:
                failures = 0
            next_run = now if retry_immediately else finished + recrawl * MINUTE_MS
            self.conn.execute(
                """
                UPDATE scraper_source_state
                SET next_run_at = ?, last_finished_at = ?, last_status = ?,
                    consecutive_failures = ?, updated_at = ?
                WHERE source_id = ?
                """,
                (next_run, finished, status, failures, now, source_id),
            )
            updated = self.conn.execute(
                "SELECT * FROM scraper_source_state WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        return dict(updated) if updated is not None else None

    def upsert_scraper_worker(
        self,
        *,
        kind: str,
        status: str,
        started_at: int,
        finished_at: int | None = None,
        report: dict[str, Any] | None = None,
        worker_id: str | None = None,
        hostname: str | None = None,
        now_ms: int | None = None,
    ) -> None:
        """Keep one heartbeat row per job kind (cycle, full, postprocess, rcn)."""
        now = _now_ms() if now_ms is None else now_ms
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO scraper_worker (
                    kind, worker_id, hostname, status, started_at, finished_at,
                    heartbeat_at, report
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(kind) DO UPDATE SET
                    worker_id = excluded.worker_id,
                    hostname = excluded.hostname,
                    status = excluded.status,
                    started_at = excluded.started_at,
                    finished_at = excluded.finished_at,
                    heartbeat_at = excluded.heartbeat_at,
                    report = excluded.report
                """,
                (
                    kind,
                    worker_id or f"{kind}-{uuid.uuid4().hex}",
                    hostname or socket.gethostname(),
                    status,
                    started_at,
                    finished_at,
                    now,
                    _json(report or {}),
                ),
            )

    def set_source_schedule(
        self,
        source_id: str,
        mode: str = "incremental",
        *,
        next_run_at: int | _UnsetType | None = _UNSET,
        period_minutes: int | _UnsetType | None = _UNSET,
        actor_user_id: str,
        actor_email_snapshot: str | None = None,
        action: str = "update",
        reason: str | None = None,
        request_id: str | None = None,
        expected_version: int | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Change an authenticated user's schedule and append an immutable audit row."""
        self._validate_mode(mode)
        if not actor_user_id:
            raise ValueError("actor_user_id is required for schedule edits")
        if not action:
            raise ValueError("schedule action must not be empty")
        if (
            not isinstance(period_minutes, _UnsetType)
            and period_minutes is not None
            and (not isinstance(period_minutes, int) or period_minutes <= 0)
        ):
            raise ValueError("period_minutes must be positive or null")
        if (
            not isinstance(next_run_at, _UnsetType)
            and next_run_at is not None
            and (not isinstance(next_run_at, int) or next_run_at < 0)
        ):
            raise ValueError("next_run_at must be a non-negative timestamp or null")
        now = _now_ms() if now_ms is None else now_ms
        with self.transaction():
            actor = self.conn.execute(
                "SELECT email FROM user WHERE id = ?",
                (actor_user_id,),
            ).fetchone()
            if actor is None:
                raise ValueError(f"unknown schedule actor '{actor_user_id}'")
            email_snapshot = actor_email_snapshot or str(actor["email"])
            catalog = self.conn.execute(
                "SELECT * FROM source_catalog WHERE id = ?",
                (source_id,),
            ).fetchone()
            if catalog is None:
                raise ValueError(f"unknown source '{source_id}'")
            if (
                expected_version is not None
                and int(catalog["schedule_version"]) != expected_version
            ):
                raise ScheduleConflict(
                    f"source '{source_id}' schedule changed from version {expected_version}"
                )
            schedule = self.conn.execute(
                "SELECT * FROM source_schedule WHERE source_id = ? AND mode = ?",
                (source_id, mode),
            ).fetchone()
            before = _schedule_snapshot(catalog, schedule)
            assignments: list[str] = []
            params: list[Any] = []
            if not isinstance(period_minutes, _UnsetType):
                assignments.append("period_minutes_override = ?")
                params.append(period_minutes)
            if not isinstance(next_run_at, _UnsetType):
                assignments.append("next_run_at_override = ?")
                params.append(next_run_at)
            version = int(catalog["schedule_version"]) + 1
            assignments.extend(
                (
                    "schedule_version = ?",
                    "schedule_updated_at = ?",
                    "schedule_updated_by_user_id = ?",
                )
            )
            params.extend((version, now, actor_user_id))
            self.conn.execute(
                f"UPDATE source_catalog SET {', '.join(assignments)} WHERE id = ?",
                (*params, source_id),
            )
            catalog = self.conn.execute(
                "SELECT * FROM source_catalog WHERE id = ?",
                (source_id,),
            ).fetchone()
            assert catalog is not None
            period = self._period_minutes(catalog)
            if not isinstance(next_run_at, _UnsetType):
                scheduled_at = next_run_at
            elif catalog["next_run_at_override"] is not None:
                scheduled_at = catalog["next_run_at_override"]
            else:
                last_run = self.conn.execute(
                    """
                    SELECT started_at FROM scraper_run
                    WHERE source_id = ? AND mode = ?
                    ORDER BY started_at DESC LIMIT 1
                    """,
                    (source_id, mode),
                ).fetchone()
                scheduled_at = (int(last_run["started_at"]) if last_run is not None else now) + (
                    period * MINUTE_MS
                )
            is_override = int(
                catalog["period_minutes_override"] is not None
                or catalog["next_run_at_override"] is not None
            )
            self.conn.execute(
                """
                INSERT INTO source_schedule (source_id, mode, next_run_at, is_override, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source_id, mode) DO UPDATE SET
                    next_run_at = excluded.next_run_at,
                    is_override = excluded.is_override,
                    updated_at = excluded.updated_at
                """,
                (source_id, mode, scheduled_at, is_override, now),
            )
            schedule = self.conn.execute(
                "SELECT * FROM source_schedule WHERE source_id = ? AND mode = ?",
                (source_id, mode),
            ).fetchone()
            after = _schedule_snapshot(catalog, schedule)
            self.conn.execute(
                """
                INSERT INTO source_schedule_audit (
                    source_id, actor_user_id, actor_email_snapshot, action,
                    before_json, after_json, reason, request_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    actor_user_id,
                    email_snapshot,
                    action,
                    _json(before),
                    _json(after),
                    reason or "",
                    request_id or "",
                    now,
                ),
            )
        return after

    def reschedule_source(
        self,
        source_id: str,
        mode: str = "incremental",
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Schedule the next periodic run after a worker releases its claim."""
        self._validate_mode(mode)
        now = _now_ms() if now_ms is None else now_ms
        with self.transaction():
            catalog = self.conn.execute(
                "SELECT * FROM source_catalog WHERE id = ?",
                (source_id,),
            ).fetchone()
            if catalog is None:
                return None
            schedule = self._ensure_schedule_row(source_id, mode, now)
            if schedule is None:
                return None
            next_run = catalog["next_run_at_override"]
            if next_run is None:
                next_run = now + self._period_minutes(catalog) * MINUTE_MS
            self.conn.execute(
                """
                UPDATE source_schedule SET next_run_at = ?, updated_at = ?
                WHERE source_id = ? AND mode = ?
                """,
                (next_run, now, source_id, mode),
            )
            schedule = self.conn.execute(
                "SELECT * FROM source_schedule WHERE source_id = ? AND mode = ?",
                (source_id, mode),
            ).fetchone()
        return dict(schedule) if schedule is not None else None

    def get_listing(self, source_id: str, external_id: str) -> Listing | None:
        row = self.conn.execute(
            "SELECT * FROM listing WHERE source_id = ? AND external_id = ?",
            (source_id, external_id),
        ).fetchone()
        return _row_to_listing(row) if row is not None else None

    def iter_listings(
        self,
        *,
        source_id: str | None = None,
        missing_district: bool = False,
    ) -> Iterable[Listing]:
        """Read stored listings for maintenance commands without touching run state."""
        conditions: list[str] = []
        params: list[Any] = []
        if source_id is not None:
            conditions.append("source_id = ?")
            params.append(source_id)
        if missing_district:
            conditions.append("nullif(trim(district), '') IS NULL")
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        rows = self.conn.execute(f"SELECT * FROM listing{where} ORDER BY id", params).fetchall()
        for row in rows:
            yield _row_to_listing(row)

    def update_listing_backfill(
        self,
        listing: Listing,
        *,
        include_extra: bool = False,
        dry_run: bool = False,
    ) -> bool:
        """Update normalized attributes without faking a scrape observation."""
        normalize_attributes(listing, overwrite_attributes=True)
        columns = [
            *ATTRIBUTE_COLUMNS,
            "market",
            "price_per_m2_pln",
            "rent_pln",
            "deposit_pln",
            "district",
        ]
        if include_extra:
            columns.append("extra")
        values: list[Any] = []
        for column in columns:
            value = _json(listing.extra) if column == "extra" else getattr(listing, column)
            values.append(value)
        current = self.conn.execute(
            f"SELECT {', '.join(columns)} FROM listing WHERE source_id = ? AND external_id = ?",
            (listing.source_id, listing.external_id),
        ).fetchone()
        if current is None:
            return False
        if all(current[column] == value for column, value in zip(columns, values, strict=True)):
            return False
        if dry_run:
            return True
        assignments = ", ".join(f"{column} = ?" for column in columns)
        with self.conn:
            self.conn.execute(
                f"UPDATE listing SET {assignments}, listing_facts_at = NULL WHERE source_id = ? AND external_id = ?",
                (*values, listing.source_id, listing.external_id),
            )
        return True

    def existing_external_ids(self, source_id: str, external_ids: Iterable[str]) -> set[str]:
        """Return which of the given external ids are already stored for a source."""
        ids = [external_id for external_id in external_ids if external_id]
        if not ids:
            return set()

        found: set[str] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            placeholders = ", ".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                SELECT external_id FROM listing
                WHERE source_id = ? AND external_id IN ({placeholders})
                """,
                (source_id, *chunk),
            ).fetchall()
            found.update(str(row["external_id"]) for row in rows)
        return found

    def backfill_canonical_keys(self) -> int:
        """Recompute ``canonical_key`` for every stored listing."""
        rows = self.conn.execute("SELECT * FROM listing").fetchall()
        updates: list[tuple[str, int]] = []
        for row in rows:
            key = canonical_key(_row_to_listing(row))
            if row["canonical_key"] != key:
                updates.append((key, int(row["id"])))
        if updates:
            with self.conn:
                self.conn.executemany(
                    "UPDATE listing SET canonical_key = ?, listing_facts_at = NULL WHERE id = ?",
                    updates,
                )
        return len(updates)

    def canonical_stats(self) -> dict[str, int]:
        """Summarise cross-source duplicate clusters."""
        total = int(self.conn.execute("SELECT count(*) FROM listing").fetchone()[0])
        keyed = int(
            self.conn.execute(
                "SELECT count(*) FROM listing WHERE canonical_key IS NOT NULL",
            ).fetchone()[0],
        )
        row = self.conn.execute(
            """
            SELECT count(*) AS clusters, coalesce(sum(item_count - 1), 0) AS duplicates
            FROM (
                SELECT count(*) AS item_count
                FROM listing
                WHERE canonical_key IS NOT NULL
                  AND canonical_key NOT LIKE 'src:%'
                GROUP BY canonical_key
                HAVING count(*) > 1
            )
            """,
        ).fetchone()
        return {
            "rows": total,
            "keyed": keyed,
            "clusters": int(row["clusters"]),
            "duplicate_rows": int(row["duplicates"]),
        }

    def last_run_at(self, source_id: str, mode: str = "incremental") -> int | None:
        row = self.conn.execute(
            """
            SELECT started_at FROM scraper_run
            WHERE source_id = ? AND mode = ?
            ORDER BY started_at DESC LIMIT 1
            """,
            (source_id, mode),
        ).fetchone()
        return int(row["started_at"]) if row is not None else None

    def update_listing_geo(
        self,
        *,
        source_id: str,
        external_id: str,
        lat: float,
        lng: float,
        geo_source: str,
        canonical_key: str | None = None,
    ) -> bool:
        with self.conn:
            cursor = self.conn.execute(
                """
                UPDATE listing
                SET lat = ?, lng = ?, geo_source = ?,
                    canonical_key = coalesce(?, canonical_key),
                    listing_facts_at = NULL,
                    parcel_id = NULL,
                    parcel_region = NULL,
                    parcel_land_use = NULL,
                    parcel_land_category = NULL,
                    parcel_mpzp_status = NULL,
                    parcel_mpzp_ref = NULL,
                    parcel_mpzp_changed_at = NULL,
                    parcel_pog_status = NULL,
                    parcel_pog_ref = NULL,
                    parcel_pog_changed_at = NULL,
                    parcel_checked_at = NULL,
                    parcel_source_updated_at = NULL,
                    parcel_facts = NULL
                WHERE source_id = ? AND external_id = ?
                """,
                (lat, lng, geo_source, canonical_key, source_id, external_id),
            )
        return cursor.rowcount > 0

    def upsert_listing(self, listing: Listing) -> UpsertResult:
        with self.conn:
            return self._upsert_one(listing)

    def upsert_listings(self, listings: list[Listing]) -> dict[str, int]:
        counts = {"inserted": 0, "updated": 0, "unchanged": 0}
        if not listings:
            return counts
        with self.conn:
            for listing in listings:
                result = self._upsert_one(listing)
                counts[result.value] += 1
        return counts

    def _upsert_one(self, listing: Listing) -> UpsertResult:
        now = _now_ms()
        row = self.conn.execute(
            "SELECT * FROM listing WHERE source_id = ? AND external_id = ?",
            (listing.source_id, listing.external_id),
        ).fetchone()
        if row is not None:
            _preserve_enrichment(listing, row)
        values = _listing_values(listing)

        if row is None:
            columns = [*values, "first_seen_at", "last_seen_at", "last_checked_at"]
            params = [*values.values(), now, now, now]
            placeholders = ", ".join("?" for _ in columns)
            cursor = self.conn.execute(
                f"INSERT INTO listing ({', '.join(columns)}) VALUES ({placeholders})",
                params,
            )
            self._record_event(
                listing_id=int(cursor.lastrowid or 0),
                kind="appeared",
                observed_at=now,
                new_price_pln=values["price_pln"],
                new_rent_pln=values["rent_pln"],
            )
            return UpsertResult.INSERTED

        old = dict(row)
        changed = [column for column in TRACKED_COLUMNS if old[column] != values[column]]
        was_gone = (old["status"] or "active") == "gone"
        if not changed and not was_gone:
            self.conn.execute(
                """
                UPDATE listing
                SET last_seen_at = ?, last_checked_at = ?, recheck_misses = 0
                WHERE id = ?
                """,
                (now, now, old["id"]),
            )
            return UpsertResult.UNCHANGED

        price_changed = old["price_pln"] != values["price_pln"]
        rent_changed = old["rent_pln"] != values["rent_pln"]
        assignments = ", ".join(f"{column} = ?" for column in values)
        update = (
            f"UPDATE listing SET {assignments}, last_seen_at = ?, last_checked_at = ?, "
            "status = 'active', gone_at = NULL, recheck_misses = 0, listing_facts_at = NULL"
        )
        params: list[Any] = [*values.values(), now, now]
        if price_changed or rent_changed:
            update += ", last_price_change_at = ?"
            params.append(now)
        update += " WHERE id = ?"
        params.append(old["id"])
        self.conn.execute(update, params)

        # A snapshot is the PREVIOUS observation: ``listing`` already holds the
        # new price, so writing it here would make a price cut undetectable.
        # Skip when there was no old price (new listing or first priced scrape).
        if old["price_pln"] is not None and price_changed:
            self.conn.execute(
                """
                INSERT INTO listing_snapshot
                    (listing_id, observed_at, price_pln, changed)
                VALUES (?, ?, ?, ?)
                """,
                (old["id"], now, old["price_pln"], _json(sorted(changed))),
            )

        if was_gone:
            # The offer disappeared and came back: treat it as republished,
            # carrying the last known price pair so the UI can show the change.
            self._record_event(
                listing_id=old["id"],
                kind="republished",
                observed_at=now,
                old_price_pln=old["price_pln"],
                new_price_pln=values["price_pln"],
                old_rent_pln=old["rent_pln"],
                new_rent_pln=values["rent_pln"],
                changed=sorted(changed),
            )
        elif price_changed or rent_changed:
            self._record_event(
                listing_id=old["id"],
                kind=_price_event_kind(old, values),
                observed_at=now,
                old_price_pln=old["price_pln"],
                new_price_pln=values["price_pln"],
                old_rent_pln=old["rent_pln"],
                new_rent_pln=values["rent_pln"],
                changed=sorted(changed),
            )
        return UpsertResult.UPDATED

    def _record_event(
        self,
        *,
        listing_id: int,
        kind: str,
        observed_at: int,
        old_price_pln: int | None = None,
        new_price_pln: int | None = None,
        old_rent_pln: int | None = None,
        new_rent_pln: int | None = None,
        changed: Sequence[str] = (),
        meta: dict[str, Any] | None = None,
    ) -> None:
        """Append one lifecycle event; the caller owns the transaction."""
        self.conn.execute(
            """
            INSERT INTO listing_event
                (listing_id, kind, observed_at, old_price_pln, new_price_pln,
                 old_rent_pln, new_rent_pln, changed, meta)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                listing_id,
                kind,
                observed_at,
                old_price_pln,
                new_price_pln,
                old_rent_pln,
                new_rent_pln,
                _json(list(changed)),
                _json(meta or {}),
            ),
        )

    def count_listings(self, source_id: str | None = None) -> int:
        if source_id is None:
            row = self.conn.execute("SELECT COUNT(*) AS count FROM listing").fetchone()
        else:
            row = self.conn.execute(
                "SELECT COUNT(*) AS count FROM listing WHERE source_id = ?",
                (source_id,),
            ).fetchone()
        return int(row["count"]) if row is not None else 0

    def count_by_axes(
        self,
    ) -> dict[tuple[str, str | None, str, str], int]:
        """Count stored listings by (source, voivodeship, offer, property)."""
        rows = self.conn.execute(
            """
            SELECT source_id, voivodeship, offer_type, property_type, COUNT(*) AS count
            FROM listing
            GROUP BY source_id, voivodeship, offer_type, property_type
            """,
        ).fetchall()
        return {
            (
                str(row["source_id"]),
                None if row["voivodeship"] is None else str(row["voivodeship"]),
                str(row["offer_type"]),
                str(row["property_type"]),
            ): int(row["count"])
            for row in rows
        }

    @staticmethod
    def _is_stale_run(row: sqlite3.Row, *, now_ms: int, stale_after_ms: int) -> bool:
        heartbeat = row["heartbeat_at"]
        last_seen = int(heartbeat if heartbeat is not None else row["started_at"])
        if last_seen <= now_ms - stale_after_ms:
            return True
        deadline = _stats(row).get("deadline_at")
        return isinstance(deadline, int) and now_ms >= deadline and last_seen <= deadline

    @staticmethod
    def _interrupt_stale_run(
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        *,
        now_ms: int,
        reason: str,
    ) -> None:
        stats = _stats(row)
        stats.update(
            {
                "interrupted_at": now_ms,
                "interruption_reason": reason,
            }
        )
        conn.execute(
            """
            UPDATE scraper_run
            SET status = 'interrupted', finished_at = ?, stats = ?, error = ?
            WHERE id = ? AND status = 'running'
            """,
            (now_ms, _json(stats), reason, row["id"]),
        )

    def _running_scope_rows(
        self,
        *,
        source_id: str,
        mode: str,
        lane: str,
        region_ids: str,
        offer_types: str,
    ) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT * FROM scraper_run
            WHERE status = 'running'
              AND source_id = ?
              AND mode = ?
              AND coalesce(lane, '') = ?
              AND coalesce(region_ids, '[]') = ?
              AND coalesce(offer_types, '[]') = ?
            ORDER BY started_at, id
            """,
            (source_id, mode, lane, region_ids, offer_types),
        ).fetchall()

    def recover_stale_runs(
        self,
        *,
        stale_after_ms: int = DEFAULT_STALE_RUN_MS,
        now_ms: int | None = None,
        source_id: str | None = None,
    ) -> list[int]:
        """Interrupt only stale runs; active workers in other scopes are untouched."""
        if stale_after_ms <= 0:
            raise ValueError("stale_after_ms must be positive")
        now = _now_ms() if now_ms is None else now_ms
        conditions = ["status = 'running'"]
        params: list[Any] = []
        if source_id is not None:
            conditions.append("source_id = ?")
            params.append(source_id)
        recovered: list[int] = []
        with self.transaction():
            rows = self.conn.execute(
                f"SELECT * FROM scraper_run WHERE {' AND '.join(conditions)} ORDER BY id",
                params,
            ).fetchall()
            for row in rows:
                if self._is_stale_run(row, now_ms=now, stale_after_ms=stale_after_ms):
                    self._interrupt_stale_run(
                        self.conn,
                        row,
                        now_ms=now,
                        reason="stale run recovered",
                    )
                    recovered.append(int(row["id"]))
        return recovered

    def recover_orphaned_runs(
        self,
        *,
        mode_prefix: str = "incremental:",
        now_ms: int | None = None,
    ) -> list[int]:
        """Interrupt runs left behind by a dead worker and make their sources due.

        The incremental ``watch``/``cycle`` entry points call this while holding
        the process-wide scraper lock, so every matching ``running`` row at that
        moment belongs to a process that no longer exists. Unlike
        ``recover_stale_runs`` it does not wait for the heartbeat to age out:
        after a redeploy the previous cycle's claims are released immediately
        instead of hiding the source behind a stuck ``running`` lane until the
        next cycle (or the whole recrawl period) elapses.
        """
        now = _now_ms() if now_ms is None else now_ms
        recovered: list[int] = []
        source_ids: set[str] = set()
        with self.transaction():
            rows = self.conn.execute(
                """
                SELECT * FROM scraper_run
                WHERE status = 'running' AND mode LIKE ?
                ORDER BY id
                """,
                (f"{mode_prefix}%",),
            ).fetchall()
            for row in rows:
                self._interrupt_stale_run(
                    self.conn,
                    row,
                    now_ms=now,
                    reason="orphaned by previous worker",
                )
                recovered.append(int(row["id"]))
                source_ids.add(str(row["source_id"]))
            if source_ids:
                ids = sorted(source_ids)
                self.conn.execute(
                    f"""
                    UPDATE scraper_source_state
                    SET next_run_at = ?, updated_at = ?
                    WHERE source_id IN ({",".join("?" for _ in ids)})
                      AND next_run_at > ?
                    """,
                    (now, now, *ids, now),
                )
        return recovered

    def touch_scraper_worker(
        self,
        *,
        kind: str,
        worker_id: str,
        now_ms: int | None = None,
    ) -> bool:
        """Refresh a running worker's heartbeat without touching its timestamps."""
        now = _now_ms() if now_ms is None else now_ms
        with self.conn:
            cursor = self.conn.execute(
                """
                UPDATE scraper_worker SET heartbeat_at = ?
                WHERE kind = ? AND worker_id = ? AND finished_at IS NULL
                """,
                (now, kind, worker_id),
            )
        return cursor.rowcount > 0

    def start_run(
        self,
        *,
        source_id: str,
        mode: str,
        lane: str = "",
        region_ids: Iterable[str] = (),
        offer_types: Iterable[str] = (),
        worker_id: str | None = None,
        deadline_at: int | None = None,
        query_offset: int = 0,
        stale_after_ms: int = DEFAULT_STALE_RUN_MS,
        now_ms: int | None = None,
    ) -> int | None:
        """Claim one exact run scope, returning ``None`` when it is already active.

        A stale run is recovered only inside the same source/mode/lane/region/
        offer scope. The surrounding immediate transaction makes the check and
        insert atomic across processes.
        """
        if not source_id or not mode:
            raise ValueError("source_id and mode must not be empty")
        if stale_after_ms <= 0:
            raise ValueError("stale_after_ms must be positive")
        if query_offset < 0:
            raise ValueError("query_offset must not be negative")
        now = _now_ms() if now_ms is None else now_ms
        lane_value, regions_value, offers_value = _scope_values(
            lane=lane,
            region_ids=region_ids,
            offer_types=offer_types,
        )
        owner = worker_id or uuid.uuid4().hex
        initial_stats: dict[str, Any] = {
            "source_id": source_id,
            "mode": mode,
            "lane": lane_value,
            "region_ids": json.loads(regions_value),
            "offer_types": json.loads(offers_value),
            "worker_id": owner,
            "deadline_at": deadline_at,
            "query_offset": query_offset,
        }
        with self.transaction():
            running = self._running_scope_rows(
                source_id=source_id,
                mode=mode,
                lane=lane_value,
                region_ids=regions_value,
                offer_types=offers_value,
            )
            for row in running:
                if self._is_stale_run(row, now_ms=now, stale_after_ms=stale_after_ms):
                    self._interrupt_stale_run(
                        self.conn,
                        row,
                        now_ms=now,
                        reason="stale run recovered by replacement worker",
                    )
                else:
                    return None
            cursor = self.conn.execute(
                """
                INSERT INTO scraper_run (
                    source_id, mode, lane, region_ids, offer_types,
                    worker_id, heartbeat_at, started_at, status, stats
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'running', ?)
                """,
                (
                    source_id,
                    mode,
                    lane_value,
                    regions_value,
                    offers_value,
                    owner,
                    now,
                    now,
                    _json(initial_stats),
                ),
            )
        return int(cursor.lastrowid or 0)

    def claim_run(self, **kwargs: Any) -> int | None:
        """Explicit alias for callers that treat ``start_run`` as a queue claim."""
        return self.start_run(**kwargs)

    def claim_run_ownership(self, *, run_id: int, worker_id: str) -> bool:
        """Verify a worker still owns a running claim and refresh its heartbeat."""
        with self.transaction():
            cursor = self.conn.execute(
                """
                UPDATE scraper_run SET heartbeat_at = ?
                WHERE id = ? AND status = 'running' AND worker_id = ?
                """,
                (_now_ms(), run_id, worker_id),
            )
        return cursor.rowcount > 0

    def heartbeat_run(
        self,
        *,
        run_id: int,
        worker_id: str,
        now_ms: int | None = None,
    ) -> bool:
        now = _now_ms() if now_ms is None else now_ms
        with self.conn:
            cursor = self.conn.execute(
                """
                UPDATE scraper_run SET heartbeat_at = ?
                WHERE id = ? AND status = 'running' AND worker_id = ?
                """,
                (now, run_id, worker_id),
            )
        return cursor.rowcount > 0

    def finish_run(
        self,
        *,
        run_id: int,
        status: str,
        stats: dict[str, Any],
        error: str | None = None,
        trace: str | None = None,
        worker_id: str | None = None,
    ) -> bool:
        """Finish a claim without overwriting a recovered/replaced worker's row."""
        if status not in RUN_STATUSES:
            raise ValueError(f"unsupported run status '{status}'")
        sql = """
            UPDATE scraper_run
            SET finished_at = ?, status = ?, stats = ?, error = ?, trace = ?
            WHERE id = ? AND status = 'running'
        """
        params: list[Any] = [_now_ms(), status, _json(stats), error, trace, run_id]
        if worker_id is not None:
            sql += " AND worker_id = ?"
            params.append(worker_id)
        with self.conn:
            cursor = self.conn.execute(sql, params)
        return cursor.rowcount > 0

    def get_run(self, run_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM scraper_run WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["stats"] = _stats(row)
        return result

    def get_checkpoint(self, *, source_id: str, query_key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT source_id, query_key, cursor, etag, updated_at
            FROM scraper_checkpoint
            WHERE source_id = ? AND query_key = ?
            """,
            (source_id, query_key),
        ).fetchone()
        return dict(row) if row is not None else None

    def set_checkpoint(
        self,
        *,
        source_id: str,
        query_key: str,
        cursor: str | None,
        etag: str | None = None,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO scraper_checkpoint
                    (source_id, query_key, cursor, etag, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(source_id, query_key) DO UPDATE SET
                    cursor = excluded.cursor,
                    etag = excluded.etag,
                    updated_at = excluded.updated_at
                """,
                (source_id, query_key, cursor, etag, _now_ms()),
            )

    def iter_listings_missing_geo(self, limit: int = 500) -> Iterable[Listing]:
        rows = self.conn.execute(
            """
            SELECT * FROM listing
            WHERE lat IS NULL OR lng IS NULL
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        for row in rows:
            yield _row_to_listing(row)

    def iter_fact_rows(
        self,
        *,
        source_id: str | None = None,
        limit: int | None = None,
        pending_only: bool = False,
        facts_version: str | None = None,
        columns: Sequence[str] = FACT_INPUT_COLUMNS,
    ) -> Iterable[sqlite3.Row]:
        """Read canonical inputs for objective-fact extraction, excluding scores.

        Pending rows include listings invalidated by a data update and rows with
        missing or older fact payloads when ``facts_version`` is supplied.
        """
        conditions: list[str] = []
        params: list[Any] = []
        if source_id is not None:
            conditions.append("source_id = ?")
            params.append(source_id)
        if pending_only and facts_version is not None:
            conditions.append(
                "(listing_facts_at IS NULL OR listing_facts IS NULL "
                "OR listing_facts_version IS NULL OR listing_facts_version != ?)"
            )
            params.append(facts_version)
        elif pending_only:
            conditions.append("listing_facts_at IS NULL")
        where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        selected = ", ".join(columns)
        sql = f"SELECT {selected} FROM listing{where} ORDER BY id"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        yield from self.conn.execute(sql, params).fetchall()

    def iter_rcn_fact_rows(
        self,
        *,
        document_date_cutoff: str,
        regions: set[str] | None = None,
        object_kinds: set[str] | None = None,
    ) -> Iterable[sqlite3.Row]:
        """Stream comparables from the latest successful RCN snapshots only."""
        conditions = [
            "o.exclusion_reason IS NULL",
            "o.price_per_m2_pln > 0",
            "o.comparable_area_m2 > 0",
            "o.lat IS NOT NULL",
            "o.lng IS NOT NULL",
            "t.document_date >= ?",
        ]
        params: list[Any] = [document_date_cutoff]
        if regions:
            placeholders = ", ".join("?" for _ in regions)
            conditions.append(f"o.region_id IN ({placeholders})")
            params.extend(sorted(regions))
        if object_kinds:
            placeholders = ", ".join("?" for _ in object_kinds)
            conditions.append(f"o.object_kind IN ({placeholders})")
            params.extend(sorted(object_kinds))
        yield from self.conn.execute(
            f"""
            SELECT
                o.object_key AS key,
                o.object_kind AS kind,
                o.lat,
                o.lng,
                o.comparable_area_m2 AS area,
                o.price_per_m2_pln AS ppm,
                t.market,
                o.rooms,
                t.document_date
            FROM rcn_transaction_object AS o
            JOIN rcn_transaction AS t ON t.id = o.transaction_id
            JOIN (
                SELECT region_id, object_kind, max(id) AS id
                FROM rcn_import
                WHERE status = 'ok'
                GROUP BY region_id, object_kind
            ) AS latest ON latest.id = o.last_seen_import_id
            WHERE {" AND ".join(conditions)}
            ORDER BY o.id
            """,
            params,
        )

    def update_facts(self, updates: list[tuple[str, str, int, int]]) -> int:
        """Persist fact JSON, version, extraction timestamp and listing id."""
        if not updates:
            return 0
        with self.conn:
            self.conn.executemany(
                """
                UPDATE listing
                SET listing_facts = ?, listing_facts_version = ?, listing_facts_at = ?
                WHERE id = ?
                """,
                updates,
            )
        self.refresh_plot_buildability(int(update[3]) for update in updates)
        return len(updates)

    def invalidate_facts(self, listing_ids: list[int]) -> int:
        """Mark listings for fact re-extraction after enrichment changes inputs."""
        if not listing_ids:
            return 0
        placeholders = ",".join("?" for _ in listing_ids)
        with self.conn:
            cursor = self.conn.execute(
                f"UPDATE listing SET listing_facts_at = NULL WHERE id IN ({placeholders})",
                listing_ids,
            )
        return cursor.rowcount

    def refresh_plot_buildability(self, listing_ids: Iterable[int]) -> int:
        """Recompute the single plot building-land verdict.

        The description flag and every current plan row (MPZP, POG, project)
        feed one value, so the map filter, the popup and the alert rules all
        read the same answer. Non-plot listings are cleared instead of keeping
        a stale verdict from an earlier classification.
        """
        ids = sorted({int(value) for value in listing_ids})
        if not ids:
            return 0
        updates: list[tuple[str | None, int]] = []
        for start in range(0, len(ids), 400):
            chunk = ids[start : start + 400]
            placeholders = ", ".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"""
                SELECT l.id, l.property_type, l.listing_facts, p.role, p.details
                FROM listing AS l
                LEFT JOIN listing_plan AS p ON p.listing_id = l.id
                WHERE l.id IN ({placeholders})
                """,
                chunk,
            ).fetchall()
            grouped: dict[int, tuple[str, Any, list[dict[str, Any]]]] = {}
            for row in rows:
                listing_id = int(row["id"])
                current = grouped.get(listing_id)
                if current is None:
                    current = (str(row["property_type"] or ""), row["listing_facts"], [])
                    grouped[listing_id] = current
                if row["role"] is not None:
                    current[2].append({"role": row["role"], "details": row["details"]})
            for listing_id, (property_type, raw_facts, plans) in grouped.items():
                if property_type != "plot":
                    updates.append((None, listing_id))
                    continue
                facts: Any = raw_facts
                if isinstance(raw_facts, str):
                    try:
                        facts = json.loads(raw_facts)
                    except json.JSONDecodeError:
                        facts = None
                updates.append((plot_buildability(facts, plans), listing_id))
        with self.conn:
            self.conn.executemany(
                "UPDATE listing SET plot_buildability = ? WHERE id = ?",
                updates,
            )
        return len(updates)

    def refresh_all_plot_buildability(self) -> int:
        """Backfill the verdict for every plot listing."""
        ids = [
            int(row["id"])
            for row in self.conn.execute(
                "SELECT id FROM listing WHERE property_type = 'plot' ORDER BY id"
            ).fetchall()
        ]
        return self.refresh_plot_buildability(ids)

    # -- parcel enrichment -------------------------------------------------

    def iter_parcel_listing_ids(self) -> list[int]:
        """Plot listings that can be resolved to a parcel."""
        rows = self.conn.execute(
            """
            SELECT id FROM listing
            WHERE property_type = 'plot'
              AND lat IS NOT NULL
              AND lng IS NOT NULL
            ORDER BY id
            """
        ).fetchall()
        return [int(row["id"]) for row in rows]

    def parcel_point_candidates(self, limit: int) -> list[sqlite3.Row]:
        """Plot listings whose point may still be refined to their parcel.

        Any plot listing with a point or a stored parcel id can be a
        candidate: the parcel reference may be anywhere in the title,
        description, address text or LLM-extracted facts, not only after the
        word "działka". Points from the source, or already placed by the
        parcel, are left alone. Oldest-checked listings come first so one
        unplaceable listing cannot starve the rest.
        """
        if limit <= 0:
            return []
        return self.conn.execute(
            """
            SELECT id, source_id, external_id, title, description, address_text,
                   city, extra, parcel_id, lat, lng, geo_source, parcel_checked_at
            FROM listing
            WHERE (property_type = 'plot' OR lower(coalesce(title, '')) LIKE '%działka nr %')
              AND (geo_source IS NULL OR geo_source NOT IN ('source', 'egib_parcel'))
              AND (
                (parcel_id IS NOT NULL AND parcel_id != '')
                OR (lat IS NOT NULL AND lng IS NOT NULL)
              )
            ORDER BY coalesce(parcel_checked_at, 0) ASC, id ASC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

    def parcel_rows(self, listing_ids: list[int]) -> list[sqlite3.Row]:
        if not listing_ids:
            return []
        placeholders = ",".join("?" for _ in listing_ids)
        return self.conn.execute(
            f"""
            SELECT id, lat, lng, parcel_id, parcel_facts
            FROM listing
            WHERE id IN ({placeholders})
            """,
            listing_ids,
        ).fetchall()

    def parcel_gminas(self) -> list[tuple[str, int]]:
        """Six-digit gmina prefixes present among enriched plot listings."""
        rows = self.conn.execute(
            """
            SELECT substr(parcel_id, 1, 6) AS terc, count(*) AS count
            FROM listing
            WHERE property_type = 'plot'
              AND parcel_id IS NOT NULL
              AND length(parcel_id) >= 6
            GROUP BY terc
            ORDER BY count DESC
            """
        ).fetchall()
        return [(str(row["terc"]), int(row["count"])) for row in rows]

    def parcel_listing_ids_for_terc(self, terc: str) -> list[int]:
        rows = self.conn.execute(
            """
            SELECT id FROM listing
            WHERE property_type = 'plot'
              AND substr(parcel_id, 1, 6) = ?
            """,
            (terc,),
        ).fetchall()
        return [int(row["id"]) for row in rows]

    def update_parcel_profile(
        self,
        listing_id: int,
        facts: dict[str, Any],
        *,
        now: int | None = None,
    ) -> dict[str, Any]:
        """Persist one parcel profile and report whether it actually changed."""
        current = _now_ms() if now is None else now
        row = self.conn.execute(
            """
            SELECT parcel_facts, parcel_mpzp_changed_at, parcel_pog_changed_at
            FROM listing WHERE id = ?
            """,
            (listing_id,),
        ).fetchone()
        old_facts: dict[str, Any] | None = None
        if row is not None and row["parcel_facts"]:
            try:
                old_facts = json.loads(row["parcel_facts"])
            except json.JSONDecodeError:
                old_facts = None
        old_signature = _parcel_signature(old_facts)
        new_signature = _parcel_signature(facts)
        old_groups = (old_facts or {}).get("plans") or {}
        new_groups = facts.get("plans") or {}

        def group_changed(key: str) -> bool:
            return (old_groups.get(key) or {}).get("status") != (new_groups.get(key) or {}).get(
                "status"
            ) or sorted(
                (
                    str(plan.get("id") or ""),
                    str(plan.get("status") or ""),
                    str(plan.get("publishDate") or ""),
                )
                for plan in ((old_groups.get(key) or {}).get("plans") or [])
                if isinstance(plan, dict)
            ) != sorted(
                (
                    str(plan.get("id") or ""),
                    str(plan.get("status") or ""),
                    str(plan.get("publishDate") or ""),
                )
                for plan in ((new_groups.get(key) or {}).get("plans") or [])
                if isinstance(plan, dict)
            )

        kind = "unchanged"
        mpzp_changed_at = row["parcel_mpzp_changed_at"] if row is not None else None
        pog_changed_at = row["parcel_pog_changed_at"] if row is not None else None
        plan_changed = False
        if old_signature is not None and old_signature != new_signature:
            if group_changed("mpzp"):
                mpzp_changed_at = current
                plan_changed = True
            if group_changed("pog"):
                pog_changed_at = current
                plan_changed = True
            land_changed = (old_facts or {}).get("landCategory") != facts.get("landCategory")
            kind = (
                "parcel_changed"
                if plan_changed and land_changed
                else "plan_changed"
                if plan_changed
                else "land_changed"
            )
        with self.conn:
            self.conn.execute(
                """
                UPDATE listing
                SET parcel_id = ?,
                    parcel_region = ?,
                    parcel_land_use = ?,
                    parcel_land_category = ?,
                    parcel_mpzp_status = ?,
                    parcel_mpzp_ref = ?,
                    parcel_mpzp_changed_at = ?,
                    parcel_pog_status = ?,
                    parcel_pog_ref = ?,
                    parcel_pog_changed_at = ?,
                    parcel_checked_at = ?,
                    parcel_source_updated_at = ?,
                    parcel_facts = ?
                WHERE id = ?
                """,
                (
                    facts.get("parcelId"),
                    facts.get("region"),
                    facts.get("landUse"),
                    facts.get("landCategory"),
                    (new_groups.get("mpzp") or {}).get("status"),
                    _preferred_plan_ref(new_groups.get("mpzp")),
                    mpzp_changed_at,
                    (new_groups.get("pog") or {}).get("status"),
                    _preferred_plan_ref(new_groups.get("pog")),
                    pog_changed_at,
                    current,
                    facts.get("sourceUpdatedAt"),
                    _json(facts),
                    listing_id,
                ),
            )
        return {
            "kind": kind,
            "before": _parcel_summary(old_facts),
            "after": _parcel_summary(facts),
        }

    def parcel_stats(self, *, now: int | None = None) -> dict[str, Any]:
        current = _now_ms() if now is None else now
        total_row = self.conn.execute(
            """
            SELECT count(*) AS total,
                   sum(CASE WHEN parcel_checked_at IS NOT NULL THEN 1 ELSE 0 END) AS checked
            FROM listing
            WHERE property_type = 'plot' AND lat IS NOT NULL AND lng IS NOT NULL
            """
        ).fetchone()
        category_rows = self.conn.execute(
            """
            SELECT coalesce(parcel_land_category, 'unknown') AS value, count(*) AS total
            FROM listing
            WHERE property_type = 'plot' AND lat IS NOT NULL AND lng IS NOT NULL
            GROUP BY value
            """
        ).fetchall()
        status_rows = self.conn.execute(
            """
            SELECT coalesce(parcel_mpzp_status, 'unknown') AS value, count(*) AS total
            FROM listing
            WHERE property_type = 'plot' AND lat IS NOT NULL AND lng IS NOT NULL
            GROUP BY value
            """
        ).fetchall()
        pog_rows = self.conn.execute(
            """
            SELECT coalesce(parcel_pog_status, 'unknown') AS value, count(*) AS total
            FROM listing
            WHERE property_type = 'plot' AND lat IS NOT NULL AND lng IS NOT NULL
            GROUP BY value
            """
        ).fetchall()
        return {
            "total": int(total_row["total"] or 0),
            "checked": int(total_row["checked"] or 0),
            "byLandCategory": {str(row["value"]): int(row["total"]) for row in category_rows},
            "byMpzpStatus": {str(row["value"]): int(row["total"]) for row in status_rows},
            "byPogStatus": {str(row["value"]): int(row["total"]) for row in pog_rows},
            "changedLast30Days": int(
                self.conn.execute(
                    """
                    SELECT count(*) AS total FROM listing
                    WHERE (parcel_mpzp_changed_at IS NOT NULL AND parcel_mpzp_changed_at >= ?)
                       OR (parcel_pog_changed_at IS NOT NULL AND parcel_pog_changed_at >= ?)
                    """,
                    (
                        current - 30 * 24 * 60 * 60 * 1000,
                        current - 30 * 24 * 60 * 60 * 1000,
                    ),
                ).fetchone()["total"]
                or 0
            ),
        }

    # -- listing plans -----------------------------------------------------

    def iter_plan_candidates(
        self,
        *,
        limit: int | None = None,
        before: int | None = None,
        force_parcel_ids: Iterable[str] = (),
    ) -> list[sqlite3.Row]:
        """Plot listings with a parcel and coordinates, oldest plan first.

        ``before`` keeps only listings with no ``listing_plan`` row or whose
        newest observation predates the cutoff. ``force_parcel_ids`` includes
        those parcels regardless of freshness (used to apply operator overrides
        without waiting for the TTL).
        """
        conditions = [
            "l.property_type = 'plot'",
            "l.parcel_id IS NOT NULL",
            "l.lat IS NOT NULL",
            "l.lng IS NOT NULL",
        ]
        params: list[Any] = []
        if before is not None:
            stale = (
                "NOT EXISTS (SELECT 1 FROM listing_plan AS p "
                "WHERE p.listing_id = l.id AND p.observed_at IS NOT NULL AND p.observed_at >= ?)"
            )
            params.append(before)
            forced = sorted({str(value) for value in force_parcel_ids if value})
            if forced:
                stale = f"({stale} OR l.parcel_id IN ({','.join('?' for _ in forced)}))"
                params.extend(forced)
            conditions.append(stale)

        sql = f"""
            SELECT l.id, l.parcel_id, l.lat, l.lng
            FROM listing AS l
            WHERE {" AND ".join(conditions)}
            ORDER BY l.id
            """
        if limit is not None:
            if limit < 1:
                return []
            sql += " LIMIT ?"
            params.append(int(limit))
        return self.conn.execute(sql, params).fetchall()

    def count_plan_candidates(self) -> int:
        row = self.conn.execute(
            """
            SELECT count(*) AS total FROM listing
            WHERE property_type = 'plot'
              AND parcel_id IS NOT NULL
              AND lat IS NOT NULL
              AND lng IS NOT NULL
            """
        ).fetchone()
        return int(row["total"] or 0) if row is not None else 0

    def replace_listing_plans(
        self,
        listing_id: int,
        rows: Iterable[dict[str, Any]],
        *,
        now: int | None = None,
    ) -> int:
        """Replace every plan row of one listing in a single transaction."""
        current = _now_ms() if now is None else now
        prepared: dict[str, tuple[Any, ...]] = {}
        for row in rows:
            plan_key = str(row.get("plan_key") or "").strip()
            if not plan_key:
                raise ValueError("listing_plan.plan_key must not be empty")
            kind = str(row.get("kind") or "").strip()
            if kind not in PLAN_KINDS:
                raise ValueError(f"invalid plan kind: {kind!r}")
            role = str(row.get("role") or "").strip()
            if role not in PLAN_ROLES:
                raise ValueError(f"invalid plan role: {role!r}")
            method = row.get("method")
            if method is not None:
                method = str(method).strip()
                if method not in PLAN_METHODS:
                    raise ValueError(f"invalid plan method: {method!r}")
            confidence = row.get("confidence")
            if confidence is not None:
                confidence = str(confidence).strip()
                if confidence not in PLAN_CONFIDENCES:
                    raise ValueError(f"invalid plan confidence: {confidence!r}")
            buildable = row.get("buildable_pct")
            if buildable is not None:
                buildable = float(buildable)
                if not 0 <= buildable <= 100:
                    raise ValueError("listing_plan.buildable_pct must be between 0 and 100")
            observed_at = row.get("observed_at")
            prepared[plan_key] = (
                listing_id,
                plan_key,
                kind,
                role,
                row.get("status"),
                row.get("zone_symbol"),
                row.get("zone_label"),
                buildable,
                method,
                confidence,
                row.get("source"),
                row.get("source_url"),
                row.get("valid_from"),
                row.get("valid_to"),
                json.dumps(row["details"], ensure_ascii=False)
                if row.get("details") is not None
                else None,
                current if observed_at is None else int(observed_at),
            )

        with self.transaction():
            self.conn.execute("DELETE FROM listing_plan WHERE listing_id = ?", (listing_id,))
            if prepared:
                self.conn.executemany(
                    """
                    INSERT INTO listing_plan (
                        listing_id, plan_key, kind, role, status, zone_symbol,
                        zone_label, buildable_pct, method, confidence, source,
                        source_url, valid_from, valid_to, details, observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    list(prepared.values()),
                )
        self.refresh_plot_buildability([listing_id])
        return len(prepared)

    def plan_coverage(self) -> dict[str, Any]:
        """Read-only plan coverage counts for ``plans coverage``."""

        def scalar(sql: str) -> int:
            row = self.conn.execute(sql).fetchone()
            return int(row[0] or 0) if row is not None else 0

        plot_listings = scalar("SELECT count(*) FROM listing WHERE property_type = 'plot'")
        plot_with_parcel = scalar(
            "SELECT count(*) FROM listing WHERE property_type = 'plot' AND parcel_id IS NOT NULL"
        )
        plot_with_coords = scalar(
            "SELECT count(*) FROM listing WHERE property_type = 'plot' "
            "AND parcel_id IS NOT NULL AND lat IS NOT NULL AND lng IS NOT NULL"
        )
        listings_with_plans = scalar("SELECT count(DISTINCT listing_id) FROM listing_plan")
        plot_listings_with_plans = scalar(
            "SELECT count(DISTINCT p.listing_id) FROM listing_plan AS p "
            "JOIN listing AS l ON l.id = p.listing_id WHERE l.property_type = 'plot'"
        )
        plan_rows = scalar("SELECT count(*) FROM listing_plan")

        by_kind: dict[str, int] = {}
        by_kind_role: dict[str, dict[str, int]] = {}
        for row in self.conn.execute(
            "SELECT kind, role, count(*) AS n FROM listing_plan GROUP BY kind, role"
        ).fetchall():
            kind = str(row["kind"])
            role = str(row["role"])
            count = int(row["n"])
            by_kind[kind] = by_kind.get(kind, 0) + count
            by_kind_role.setdefault(kind, {})[role] = count

        by_source = {
            str(row["source"] or "unknown"): int(row["n"])
            for row in self.conn.execute(
                "SELECT source, count(*) AS n FROM listing_plan GROUP BY source "
                "ORDER BY n DESC, source"
            ).fetchall()
        }

        by_buildability = {
            str(row["value"] or "unset"): int(row["n"])
            for row in self.conn.execute(
                "SELECT plot_buildability AS value, count(*) AS n FROM listing "
                "WHERE property_type = 'plot' GROUP BY value ORDER BY n DESC"
            ).fetchall()
        }

        return {
            "plot_listings": plot_listings,
            "plot_listings_with_parcel": plot_with_parcel,
            "plot_listings_with_coords": plot_with_coords,
            "listings_with_plan_rows": listings_with_plans,
            "plot_listings_with_plan_rows": plot_listings_with_plans,
            "plan_rows": plan_rows,
            "plan_rows_by_kind": dict(sorted(by_kind.items())),
            "plan_rows_by_kind_role": {
                kind: dict(sorted(roles.items())) for kind, roles in sorted(by_kind_role.items())
            },
            "plan_rows_by_source": by_source,
            "plot_buildability": by_buildability,
        }

    def price_history_stats(self) -> dict[int, dict[str, Any]]:
        """Per-listing peak price and drop count from snapshot observations.

        Snapshots hold the price *before* each change, so the current price in
        ``listing`` is appended as the final observation.
        """
        rows = self.conn.execute(
            """
            SELECT listing_id, price_pln, observed_at
            FROM listing_snapshot
            WHERE price_pln IS NOT NULL
            UNION ALL
            SELECT id AS listing_id, price_pln, last_seen_at AS observed_at
            FROM listing
            WHERE price_pln IS NOT NULL
            ORDER BY listing_id, observed_at
            """,
        ).fetchall()
        stats: dict[int, dict[str, Any]] = {}
        for row in rows:
            entry = stats.setdefault(
                int(row["listing_id"]),
                {"peak": 0, "drops": 0, "last": None},
            )
            price = int(row["price_pln"])
            entry["peak"] = max(entry["peak"], price)
            if entry["last"] is not None and price < entry["last"]:
                entry["drops"] += 1
            entry["last"] = price
        return stats

    def recheck_candidates(
        self,
        source_id: str,
        *,
        stale_before_ms: int,
        limit: int,
    ) -> list[sqlite3.Row]:
        """Active offers of one source whose last check is due, oldest first."""
        if limit <= 0:
            return []
        return self.conn.execute(
            """
            SELECT * FROM listing
            WHERE source_id = ?
              AND status = 'active'
              AND (last_checked_at IS NULL OR last_checked_at <= ?)
            ORDER BY coalesce(last_checked_at, 0) ASC, id ASC
            LIMIT ?
            """,
            (source_id, stale_before_ms, limit),
        ).fetchall()

    def mark_listing_checked(self, listing_id: int, *, at_ms: int | None = None) -> None:
        """Record a recheck attempt so the same offer is not retried immediately."""
        now = _now_ms() if at_ms is None else at_ms
        with self.conn:
            self.conn.execute(
                "UPDATE listing SET last_checked_at = ?, recheck_misses = 0 WHERE id = ?",
                (now, listing_id),
            )

    def record_recheck_miss(
        self,
        listing_id: int,
        *,
        at_ms: int | None = None,
        gone_after: int = 2,
    ) -> str:
        """Record a 404/410 and mark the offer gone on the ``gone_after`` miss.

        Two consecutive misses guard against one transient error hiding an
        offer that is still live. Returns ``missing``, ``missed`` or ``gone``.
        """
        if gone_after < 1:
            raise ValueError("gone_after must be positive")
        now = _now_ms() if at_ms is None else at_ms
        with self.conn:
            row = self.conn.execute(
                "SELECT id, status, recheck_misses, price_pln, rent_pln FROM listing WHERE id = ?",
                (listing_id,),
            ).fetchone()
            if row is None:
                return "missing"
            misses = int(row["recheck_misses"] or 0) + 1
            self.conn.execute(
                "UPDATE listing SET last_checked_at = ?, recheck_misses = ? WHERE id = ?",
                (now, misses, listing_id),
            )
            if (row["status"] or "active") != "gone" and misses >= gone_after:
                self.conn.execute(
                    "UPDATE listing SET status = 'gone', gone_at = ? WHERE id = ?",
                    (now, listing_id),
                )
                self._record_event(
                    listing_id=listing_id,
                    kind="gone",
                    observed_at=now,
                    old_price_pln=row["price_pln"],
                    old_rent_pln=row["rent_pln"],
                )
                return "gone"
        return "missed"
