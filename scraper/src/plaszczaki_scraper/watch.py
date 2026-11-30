"""Due-driven scheduled runs for every enabled adapter.

The database catalog and schedule are authoritative.  Each lane/source pair has
its own schedule key, and every invocation is bounded so a slow browser source
cannot occupy the service forever.  Adapters are always run newest-only, even
when they predate the ``incremental`` opt-in.
"""

from __future__ import annotations

import fcntl
import logging
import sqlite3
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from plaszczaki_scraper.adapters.base import Adapter, Query
from plaszczaki_scraper.adapters.registry import build_adapter
from plaszczaki_scraper.config import ConfigError, SourceConfig, SourcesConfig
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.facts import extract_facts_database
from plaszczaki_scraper.http import HttpClient
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry
from plaszczaki_scraper.robots import default_cache_dir
from plaszczaki_scraper.runner import RunMode, Runner, RunOptions

logger = logging.getLogger(__name__)

# The mode recorded in ``scraper_run``; more specific lanes append their scope.
WATCH_MODE = "incremental"
DEFAULT_INTERVAL_SECONDS = 60.0
# The scraper service currently allows two hours.  Keep a generous grace period
# for shutdown and post-processing, and refuse larger per-invocation budgets.
DEFAULT_DEADLINE_SECONDS = 5400.0
MAX_INVOCATION_SECONDS = 5400.0
FACTS_LIMIT = 500
MINUTE_MS = 60_000
QUERY_OFFSET_CHECKPOINT_PREFIX = "watch"

# Transactions that get their own region lane. Everything else (auctions,
# leases, mixed feeds) is split by region as well.
PRIMARY_OFFER_TYPES: tuple[str, ...] = ("sale", "rent")
SECONDARY_OFFER_TYPES: tuple[str, ...] = ("lease", "auction", "other")


@dataclass(frozen=True, slots=True)
class WatchJob:
    """One independently scheduled source/lane invocation."""

    source: SourceConfig
    mode: RunMode
    lane: str
    lane_order: int
    region_ids: tuple[str, ...]
    offer_types: tuple[str, ...]
    next_due_at: int
    period_minutes: int
    query_count: int | None = None
    planning_error: str | None = None


def watch_mode(
    offer_types: Sequence[str] = (),
    region_ids: Sequence[str] = (),
    lane: str = "",
) -> RunMode:
    """Return a schedule key separated by lane, transaction and region."""
    parts: list[str] = []
    if lane:
        parts.append(lane)
    if offer_types:
        parts.append(",".join(sorted(set(offer_types))))
    if region_ids:
        parts.append(",".join(sorted(set(region_ids))))
    if not parts:
        return WATCH_MODE
    return cast(RunMode, "incremental:" + ":".join(parts))


def _now_ms() -> int:
    return int(time.time() * 1000)


def default_lock_path() -> Path:
    """The lock file ``run``/``run-all`` already use."""
    return default_cache_dir().parent / "scraper.lock"


@contextmanager
def file_lock(path: Path) -> Generator[bool]:
    """Non-blocking exclusive lock, mirroring ``cli.file_lock``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _refresh_minutes(source: SourceConfig) -> int:
    """The configured fallback period; adapter sources default to one hour."""
    return source.refresh_minutes or 60


def is_due(
    source: SourceConfig,
    last_run_ms: int | None,
    now_ms: int,
    *,
    period_minutes: int | None = None,
) -> bool:
    """Whether a source is due, treating future timestamps as clock skew."""
    if last_run_ms is None:
        return True
    period = period_minutes or _refresh_minutes(source)
    return now_ms - last_run_ms >= period * MINUTE_MS


def _state_value(state: Any, *names: str, default: Any = None) -> Any:
    if state is None:
        return default
    for name in names:
        if isinstance(state, Mapping) and name in state:
            return state[name]
        if not isinstance(state, Mapping) and hasattr(state, name):
            return getattr(state, name)
    return default


def _catalog_row(db: Database, source_id: str) -> Mapping[str, Any] | None:
    """Read persisted catalog state when the scheduling schema is available."""
    try:
        row = db.conn.execute("SELECT * FROM source_catalog WHERE id = ?", (source_id,)).fetchone()
    except sqlite3.OperationalError as exc:
        if "no such table" not in str(exc).lower():
            raise
        return None
    return dict(row) if row is not None else None


def _watchable(catalog: SourcesConfig, db: Database | None = None) -> list[SourceConfig]:
    """Every enabled adapter, with persisted enablement taking precedence."""
    sources: list[SourceConfig] = []
    for source in catalog.enabled_adapters():
        if db is not None:
            row = _catalog_row(db, source.id)
            if row is not None:
                enabled = _state_value(row, "config_enabled", "enabled", default=True)
                adapter = _state_value(row, "adapter")
                present = _state_value(row, "catalog_present", default=True)
                status = _state_value(row, "catalog_status", default=source.status)
                if not enabled or not present or not adapter or status != "implemented":
                    continue
        sources.append(source)
    return sorted(sources, key=lambda source: source.id)


def _effective_period(
    catalog_row: Mapping[str, Any] | None,
    state: Any,
    source: SourceConfig,
) -> int:
    period_value = _state_value(catalog_row, "period_minutes_override")
    if period_value is None:
        period_value = _state_value(catalog_row, "config_refresh_minutes", "refresh_minutes")
    if period_value is None:
        period_value = _state_value(state, "period_minutes", "refresh_minutes")
    try:
        period = int(period_value) if period_value is not None else _refresh_minutes(source)
    except TypeError, ValueError:
        period = _refresh_minutes(source)
    return period if period >= 1 else _refresh_minutes(source)


def _ensure_schedule(
    db: Database,
    source: SourceConfig,
    mode: RunMode,
    now_ms: int,
) -> None:
    """Ensure one schedule row, including non-incremental adapters.

    ``ensure_source_schedules`` is the preferred DB API. The small fallback
    keeps the scheduler compatible with the first scheduling-schema rollout,
    whose sync helper created only the legacy incremental row.
    """
    ensure = getattr(db, "ensure_source_schedules", None)
    if callable(ensure):
        ensure(source.id, (mode,), now_ms=now_ms)
        return
    catalog_row = _catalog_row(db, source.id)
    if catalog_row is None:
        return
    period = _effective_period(catalog_row, None, source)
    last_run = db.conn.execute(
        """
        SELECT started_at FROM scraper_run
        WHERE source_id = ? AND mode = ?
        ORDER BY started_at DESC LIMIT 1
        """,
        (source.id, mode),
    ).fetchone()
    override = _state_value(catalog_row, "next_run_at_override")
    next_run = (
        int(override)
        if override is not None
        else int(last_run["started_at"]) + period * MINUTE_MS
        if last_run is not None
        else now_ms
    )
    is_override = int(
        _state_value(catalog_row, "period_minutes_override") is not None or override is not None
    )
    with db.conn:
        db.conn.execute(
            """
            INSERT OR IGNORE INTO source_schedule
                (source_id, mode, next_run_at, is_override, updated_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (source.id, mode, next_run, is_override, now_ms),
        )


def _get_schedule(db: Database, source_id: str, mode: RunMode) -> dict[str, Any] | None:
    getter = getattr(db, "source_schedule", None) or getattr(db, "get_source_schedule", None)
    if not callable(getter):
        return None
    return getter(source_id, mode)


def _claim_schedule(
    db: Database,
    job: WatchJob,
    now_ms: int,
    *,
    force: bool,
) -> dict[str, Any] | None:
    """Atomically advance a due schedule, including full/non-incremental jobs."""
    catalog_row = _catalog_row(db, job.source.id)
    if catalog_row is None:
        # Direct library callers may not have run the CLI catalog sync yet.
        # Runner.start_run still provides an atomic exact-scope run claim.
        return {
            "source_id": job.source.id,
            "mode": job.mode,
            "claimed_at": now_ms,
            "persisted_schedule": False,
        }
    incremental = bool(_state_value(catalog_row, "incremental", default=job.source.incremental))
    claim = getattr(db, "claim_source_schedule", None)
    if callable(claim) and incremental and not force:
        return claim(job.source.id, job.mode, now_ms=now_ms)

    # The initial DB helper refused non-incremental rows and forced runs. Keep
    # the same atomic due-check/advance semantics for those cases here until the
    # public DB claim covers every enabled adapter.
    assert catalog_row is not None
    period = _effective_period(catalog_row, None, job.source)
    with db._immediate():
        row = db.conn.execute(
            """
            SELECT c.*, s.next_run_at
            FROM source_catalog AS c
            LEFT JOIN source_schedule AS s
              ON s.source_id = c.id AND s.mode = ?
            WHERE c.id = ?
            """,
            (job.mode, job.source.id),
        ).fetchone()
        if (
            row is None
            or not row["catalog_present"]
            or not row["config_enabled"]
            or row["adapter"] is None
            or row["catalog_status"] != "implemented"
        ):
            return None
        scheduled_at = row["next_run_at"]
        if scheduled_at is None:
            scheduled_at = row["next_run_at_override"]
        if scheduled_at is None:
            scheduled_at = now_ms
        if not force and int(scheduled_at) > now_ms:
            return None
        next_run = now_ms + period * MINUTE_MS
        db.conn.execute(
            """
            INSERT INTO source_schedule
                (source_id, mode, next_run_at, is_override, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(source_id, mode) DO UPDATE SET
                next_run_at = excluded.next_run_at,
                updated_at = excluded.updated_at
            """,
            (job.source.id, job.mode, next_run, 0, now_ms),
        )
    return {
        "source_id": job.source.id,
        "mode": job.mode,
        "claimed_at": now_ms,
        "previous_next_run_at": int(scheduled_at),
        "next_run_at": next_run,
        "period_minutes": period,
    }


def _schedule_state(
    db: Database,
    source: SourceConfig,
    mode: RunMode,
    now_ms: int,
    *,
    dry_run: bool,
) -> tuple[dict[str, Any] | None, int, int]:
    """Return schedule state, effective period and exact next due timestamp."""
    if not dry_run:
        _ensure_schedule(db, source, mode, now_ms)
    state = _get_schedule(db, source.id, mode)

    catalog_row = _catalog_row(db, source.id)
    period = _effective_period(catalog_row, state, source)

    # A schedule row's next_run_at is computed state unless its is_override
    # flag is set. Treating every persisted value as an exact override would
    # ignore later period/next-run edits from the admin page.
    next_override = None
    if bool(_state_value(state, "is_override")):
        next_override = _state_value(state, "next_run_at", "next_run_ms")
    if next_override is None:
        next_override = _state_value(catalog_row, "next_run_at_override")
    if next_override is not None:
        return state, period, int(next_override)

    last_run = _state_value(state, "last_started_at", "last_attempt_at", "last_run_at")
    if last_run is None:
        last_run = db.last_run_at(source.id, mode)
    next_due = now_ms if last_run is None else int(last_run) + period * MINUTE_MS
    return state, period, next_due


def _job_sort_key(job: WatchJob) -> tuple[int, int, str]:
    return (job.next_due_at, job.lane_order, job.source.id)


def due_sources(
    catalog: SourcesConfig,
    db: Database,
    now_ms: int,
    *,
    offer_types: Sequence[str] = (),
    region_ids: Sequence[str] | None = None,
) -> list[SourceConfig]:
    """Due enabled adapters in earliest-due order (never-run jobs first)."""
    mode = watch_mode(offer_types, region_ids or ())
    jobs = [
        _job_for_source(
            catalog, db, source, mode, "selected", 0, region_ids or (), offer_types, now_ms
        )
        for source in _watchable(catalog, db)
    ]
    return [job.source for job in sorted(jobs, key=_job_sort_key) if job.next_due_at <= now_ms]


def _job_for_source(
    catalog: SourcesConfig,
    db: Database,
    source: SourceConfig,
    mode: RunMode,
    lane: str,
    lane_order: int,
    region_ids: Sequence[str],
    offer_types: Sequence[str],
    now_ms: int,
    *,
    dry_run: bool = False,
    query_count: int | None = None,
    planning_error: str | None = None,
) -> WatchJob:
    del catalog  # Kept in the signature so callers cannot accidentally use stale config state.
    _, period, next_due = _schedule_state(db, source, mode, now_ms, dry_run=dry_run)
    return WatchJob(
        source=source,
        mode=mode,
        lane=lane,
        lane_order=lane_order,
        region_ids=tuple(region_ids),
        offer_types=tuple(offer_types),
        next_due_at=next_due,
        period_minutes=period,
        query_count=query_count,
        planning_error=planning_error,
    )


def _select_sources(
    catalog: SourcesConfig,
    sources: list[str] | None,
    db: Database | None = None,
) -> list[SourceConfig]:
    """Apply an optional source filter to the enabled adapter set."""
    watchable = _watchable(catalog, db)
    if sources is None:
        return watchable

    wanted = set(sources)
    unknown = sorted(wanted - set(catalog.sources))
    if unknown:
        raise ConfigError(f"unknown sources: {unknown}")

    watchable_ids = {source.id for source in watchable}
    unwatchable = sorted(wanted - watchable_ids)
    if unwatchable:
        raise ConfigError("sources are not enabled adapters: " + ", ".join(unwatchable))
    return [source for source in watchable if source.id in wanted]


def _filtered_queries(
    adapter: Adapter,
    region_ids: tuple[str, ...],
    offer_types: tuple[str, ...],
) -> list[Query]:
    queries = list(adapter.queries(region_ids))
    if offer_types:
        wanted = set(offer_types)
        queries = [query for query in queries if query.offer_type in wanted]
    return queries


def _checkpoint_key(mode: RunMode) -> str:
    return f"{QUERY_OFFSET_CHECKPOINT_PREFIX}:{mode}:query-offset"


def _query_offset(db: Database, source_id: str, mode: RunMode, query_count: int) -> int:
    if query_count < 1:
        return 0
    checkpoint = db.get_checkpoint(source_id=source_id, query_key=_checkpoint_key(mode))
    cursor = checkpoint.get("cursor") if checkpoint is not None else None
    try:
        offset = int(cursor) if cursor is not None else 0
    except TypeError, ValueError:
        offset = 0
    return offset % query_count


def _persist_query_rotation(
    db: Database,
    job: WatchJob,
    query_count: int,
    query_offset: int,
    result: Mapping[str, Any],
    limit: int | None,
) -> None:
    if query_count < 1:
        return
    # A limited/deferred pass may cover only one query.  Advancing by the total
    # query count would repeatedly restart at the same starved query.
    step = 1 if limit is not None or result.get("deferred") else query_count
    next_offset = (query_offset + step) % query_count
    db.set_checkpoint(
        source_id=job.source.id,
        query_key=_checkpoint_key(job.mode),
        cursor=str(next_offset),
    )


def _record_failed_run(
    db: Database,
    job: WatchJob,
    exc: Exception,
    claim: Any,
) -> None:
    """Persist failures that happen before Runner can create its run row."""
    error = f"{type(exc).__name__}: {exc}"
    run_id = _state_value(claim, "run_id")
    if run_id is None and isinstance(claim, int) and not isinstance(claim, bool):
        run_id = claim
    stats = {
        "source_id": job.source.id,
        "mode": job.mode,
        "phase": "adapter_construction",
        "region_ids": list(job.region_ids),
        "offer_types": list(job.offer_types),
    }
    if run_id is not None:
        db.finish_run(run_id=int(run_id), status="failed", stats=stats, error=error)
        return
    started = db.start_run(
        source_id=job.source.id,
        mode=job.mode,
        lane=job.lane,
        region_ids=job.region_ids,
        offer_types=job.offer_types,
        query_offset=0,
    )
    if started is not None:
        db.finish_run(run_id=started, status="failed", stats=stats, error=error)


def _remaining_seconds(deadline_at: float) -> float:
    return max(0.0, deadline_at - time.monotonic())


def _run_jobs(
    jobs: list[WatchJob],
    *,
    db: Database,
    catalog: SourcesConfig,
    regions: RegionRegistry,
    force: bool,
    dry_run: bool,
    now_ms: int,
    lock_path: Path,
    on_saved: Callable[[Sequence[Listing]], None] | None,
    limit: int | None,
    deadline_seconds: float,
    invocation_started: float | None = None,
) -> tuple[list[tuple[WatchJob, dict[str, Any]]], bool]:
    if deadline_seconds <= 0:
        raise ValueError("deadline_seconds must be positive")
    budget = min(deadline_seconds, MAX_INVOCATION_SECONDS)
    started = invocation_started if invocation_started is not None else time.monotonic()
    deadline_at = started + budget
    ordered = sorted(jobs, key=_job_sort_key)
    results: list[tuple[WatchJob, dict[str, Any]]] = []
    timed_out = False

    if not dry_run:
        db.recover_stale_runs(now_ms=now_ms)

    for job in ordered:
        source = job.source
        mode = job.mode
        if not force and job.next_due_at > now_ms:
            results.append(
                (
                    job,
                    {
                        "source_id": source.id,
                        "mode": mode,
                        "status": "skipped",
                        "reason": "not due",
                        "last_next_due_at": job.next_due_at,
                        "period_minutes": job.period_minutes,
                    },
                )
            )
            continue
        if _remaining_seconds(deadline_at) <= 0:
            timed_out = True
            results.append(
                (
                    job,
                    {
                        "source_id": source.id,
                        "mode": mode,
                        "status": "skipped",
                        "reason": "deadline",
                    },
                )
            )
            continue

        with file_lock(lock_path) as acquired:
            if not acquired:
                logger.warning("watch skip %s: scraper lock is held", source.id)
                results.append(
                    (
                        job,
                        {
                            "source_id": source.id,
                            "mode": mode,
                            "status": "skipped",
                            "reason": "locked",
                        },
                    )
                )
                continue

            remaining = _remaining_seconds(deadline_at)
            if remaining <= 0:
                timed_out = True
                results.append(
                    (
                        job,
                        {
                            "source_id": source.id,
                            "mode": mode,
                            "status": "skipped",
                            "reason": "deadline",
                        },
                    )
                )
                continue

            claim: Any = None
            if not dry_run:
                db.upsert_source(
                    source_id=source.id,
                    label=source.label,
                    homepage_url=source.urls[0],
                    adapter=cast(str, source.adapter),
                    enabled=source.enabled,
                )
                claim = _claim_schedule(db, job, now_ms, force=force)
                if not claim:
                    results.append(
                        (
                            job,
                            {
                                "source_id": source.id,
                                "mode": mode,
                                "status": "skipped",
                                "reason": "claimed",
                            },
                        )
                    )
                    continue

            logger.info("watch run source=%s mode=%s", source.id, mode)
            client: HttpClient | None = None
            try:
                adapter = build_adapter(source, regions=regions)
                queries = _filtered_queries(adapter, job.region_ids, job.offer_types)
                query_count = len(queries)
                query_offset = _query_offset(db, source.id, mode, query_count)
                client = HttpClient(
                    rps=source.rps,
                    fetch_mode=source.fetch_mode,
                    browser_headless=source.browser_headless,
                    browser_solve_cloudflare=source.browser_solve_cloudflare,
                    browser_wait_ms=source.browser_wait_ms,
                    crawl_delay_mode=source.crawl_delay_mode,
                )
                result = Runner(
                    options=RunOptions(
                        source_id=source.id,
                        mode=mode,
                        regions=job.region_ids,
                        offer_types=job.offer_types,
                        newest_only=True,
                        incremental_pages=source.incremental_pages,
                        dry_run=dry_run,
                        limit=limit,
                        lane=job.lane,
                        query_offset=query_offset,
                        deadline_at=int(
                            time.time() * 1000 + _remaining_seconds(deadline_at) * 1000
                        ),
                    ),
                    adapter=adapter,
                    db=db,
                    client=client,
                    regions=regions,
                    source_config=source,
                    on_saved=on_saved,
                ).run()
                result["query_offset"] = query_offset
                result["query_count"] = query_count
                if query_count == 0:
                    # Keep watch's historical status contract: the adapter was
                    # successfully invoked, but surface the empty scope loudly.
                    if result.get("status") == "empty":
                        result["status"] = "ok"
                    result["warning"] = "adapter emitted no queries for the scheduled scope"
                    logger.warning("watch source=%s emitted no queries", source.id)
                if not dry_run:
                    _persist_query_rotation(db, job, query_count, query_offset, result, limit)
            except Exception as exc:  # keep one broken adapter from stopping the pass
                logger.exception("watch source failed: %s", source.id)
                if not dry_run:
                    _record_failed_run(db, job, exc, claim)
                result = {
                    "status": "failed",
                    "error": f"{type(exc).__name__}: {exc}",
                }
            finally:
                if client is not None:
                    try:
                        client.close()
                    except Exception:
                        logger.exception("watch client close failed: %s", source.id)

        results.append((job, {"source_id": source.id, "mode": mode, **result}))

    return results, timed_out


def run_watch_once(
    *,
    db: Database,
    catalog: SourcesConfig,
    regions: RegionRegistry,
    sources: list[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    now_ms: int | None = None,
    lock_path: Path | None = None,
    on_saved: Callable[[Sequence[Listing]], None] | None = None,
    limit: int | None = None,
    offer_types: Sequence[str] = (),
    region_ids: Sequence[str] | None = None,
    mode_lane: str = "",
    facts_pending: bool = True,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> dict[str, Any]:
    """Run one bounded pass over due sources, isolating failures per source."""
    current_ms = now_ms if now_ms is not None else _now_ms()
    lock = lock_path if lock_path is not None else default_lock_path()
    mode = watch_mode(offer_types, region_ids or (), mode_lane)
    selected_regions = tuple(region_ids) if region_ids else regions.default_regions
    selected = _select_sources(catalog, sources, db)
    jobs = [
        _job_for_source(
            catalog,
            db,
            source,
            mode,
            mode_lane or "selected",
            index,
            selected_regions,
            offer_types,
            current_ms,
            dry_run=dry_run,
        )
        for index, source in enumerate(selected)
    ]
    executed, timed_out = _run_jobs(
        jobs,
        db=db,
        catalog=catalog,
        regions=regions,
        force=force,
        dry_run=dry_run,
        now_ms=current_ms,
        lock_path=lock,
        on_saved=on_saved,
        limit=limit,
        deadline_seconds=deadline_seconds,
    )
    results = [result for _, result in executed]
    facts = None
    if not dry_run and facts_pending:
        facts = extract_facts_database(db, pending_only=True, limit=FACTS_LIMIT)
    return {
        "sources": len(results),
        "results": results,
        "facts": facts,
        "timed_out": timed_out,
    }


def plan_watch_lanes(
    catalog: SourcesConfig,
    regions: RegionRegistry,
    region_ids: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Partition all enabled adapters into independently budgeted lanes.

    Primary transactions are split by region.  Secondary and stealth work is
    also split by region, so one voivodeship cannot consume another's budget.
    National feeds run once.  Empty and broken adapters get explicit lanes and
    are never silently dropped from the plan.
    """
    selected = tuple(region_ids) if region_ids else regions.default_regions
    primary: dict[str, set[str]] = {
        f"{region}:{offer}": set() for offer in PRIMARY_OFFER_TYPES for region in selected
    }
    other: dict[str, set[str]] = {f"other:{region}": set() for region in selected}
    stealth: dict[str, set[str]] = {f"stealth:{region}": set() for region in selected}
    national: set[str] = set()
    empty: set[str] = set()
    broken: set[str] = set()

    for source in _watchable(catalog):
        if source.fetch_mode == "stealth":
            for region in selected:
                stealth[f"stealth:{region}"].add(source.id)
            continue
        try:
            adapter = build_adapter(source, regions=regions)
            by_region = {region: adapter.queries((region,)) for region in selected}
        except Exception as exc:
            logger.warning("watch planning could not construct %s: %s", source.id, exc)
            broken.add(source.id)
            continue

        url_sets = [frozenset(query.url for query in by_region[region]) for region in selected]
        if not any(url_sets):
            empty.add(source.id)
            continue
        non_empty = [urls for urls in url_sets if urls]
        if non_empty and len(non_empty) == len(url_sets) and len(set(url_sets)) == 1:
            national.add(source.id)
            continue

        for region in selected:
            queries = by_region[region]
            for offer in PRIMARY_OFFER_TYPES:
                if any(query.offer_type == offer for query in queries):
                    primary[f"{region}:{offer}"].add(source.id)
            if any(query.offer_type in SECONDARY_OFFER_TYPES for query in queries):
                other[f"other:{region}"].add(source.id)

    plan: list[dict[str, Any]] = [
        {
            "key": key,
            "region_ids": (key.split(":", 1)[0],),
            "offer_types": (key.split(":", 1)[1],),
            "sources": sorted(ids),
        }
        for key, ids in primary.items()
    ]
    plan.extend(
        {
            "key": key,
            "region_ids": (key.split(":", 1)[1],),
            "offer_types": SECONDARY_OFFER_TYPES,
            "sources": sorted(ids),
        }
        for key, ids in other.items()
    )
    plan.append(
        {
            "key": "national",
            "region_ids": selected,
            "offer_types": (),
            "sources": sorted(national),
        }
    )
    plan.extend(
        {
            "key": key,
            "region_ids": (key.split(":", 1)[1],),
            "offer_types": (),
            "sources": sorted(ids),
            "mode_lane": "stealth",
        }
        for key, ids in stealth.items()
    )
    if empty:
        plan.append(
            {
                "key": "empty",
                "region_ids": selected,
                "offer_types": (),
                "sources": sorted(empty),
            }
        )
    if broken:
        plan.append(
            {
                "key": "broken",
                "region_ids": selected,
                "offer_types": (),
                "sources": sorted(broken),
            }
        )
    return plan


def _jobs_for_lanes(
    catalog: SourcesConfig,
    db: Database,
    lanes: Sequence[dict[str, Any]],
    now_ms: int,
    *,
    dry_run: bool,
) -> list[WatchJob]:
    jobs: list[WatchJob] = []
    watchable_ids = {source.id for source in _watchable(catalog, db)}
    for order, lane in enumerate(lanes):
        mode = watch_mode(lane["offer_types"], lane["region_ids"], lane.get("mode_lane", ""))
        for source_id in lane["sources"]:
            if source_id not in watchable_ids:
                continue
            source = catalog.sources[source_id]
            jobs.append(
                _job_for_source(
                    catalog,
                    db,
                    source,
                    mode,
                    lane["key"],
                    order,
                    lane["region_ids"],
                    lane["offer_types"],
                    now_ms,
                    dry_run=dry_run,
                )
            )
    if not dry_run:
        _remove_unplanned_generic_schedules(db, jobs)
    return jobs


def _remove_unplanned_generic_schedules(db: Database, jobs: Sequence[WatchJob]) -> int:
    """Drop legacy generic rows for full sources, preserving explicit overrides."""
    source_ids = sorted({job.source.id for job in jobs if not job.source.incremental})
    if not source_ids:
        return 0
    placeholders = ",".join("?" for _ in source_ids)
    with db.conn:
        cursor = db.conn.execute(
            f"""
            DELETE FROM source_schedule
            WHERE mode = 'incremental'
              AND is_override = 0
              AND source_id IN ({placeholders})
            """,
            source_ids,
        )
    return max(cursor.rowcount, 0)


def ensure_source_schedules(
    *,
    db: Database,
    catalog: SourcesConfig,
    regions: RegionRegistry,
    now_ms: int | None = None,
    region_ids: Sequence[str] | None = None,
) -> list[WatchJob]:
    """Persist the same source/lane schedule keys that ``cycle`` will run.

    This intentionally uses the lane planner rather than creating one generic
    row per source, so the admin UI can show every full source's next crawl
    before the first cycle executes.
    """
    current_ms = now_ms if now_ms is not None else _now_ms()
    selected = tuple(region_ids) if region_ids else regions.default_regions
    lanes = plan_watch_lanes(catalog, regions, selected)
    jobs = _jobs_for_lanes(catalog, db, lanes, current_ms, dry_run=False)
    _remove_unplanned_generic_schedules(db, jobs)
    return jobs


def run_watch_lanes(
    *,
    db: Database,
    catalog: SourcesConfig,
    regions: RegionRegistry,
    limit: int | None = None,
    force: bool = False,
    dry_run: bool = False,
    now_ms: int | None = None,
    lock_path: Path | None = None,
    on_saved: Callable[[Sequence[Listing]], None] | None = None,
    region_ids: Sequence[str] | None = None,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> dict[str, Any]:
    """Run all lanes in global earliest-due order under one deadline."""
    current_ms = now_ms if now_ms is not None else _now_ms()
    invocation_started = time.monotonic()
    lanes = plan_watch_lanes(catalog, regions, region_ids or ())
    jobs = _jobs_for_lanes(catalog, db, lanes, current_ms, dry_run=dry_run)
    executed, timed_out = _run_jobs(
        jobs,
        db=db,
        catalog=catalog,
        regions=regions,
        force=force,
        dry_run=dry_run,
        now_ms=current_ms,
        lock_path=lock_path if lock_path is not None else default_lock_path(),
        on_saved=on_saved,
        limit=limit,
        deadline_seconds=deadline_seconds,
        invocation_started=invocation_started,
    )
    by_lane: dict[str, list[dict[str, Any]]] = {lane["key"]: [] for lane in lanes}
    for job, result in executed:
        by_lane[job.lane].append(result)
    passes = [
        {"lane": lane["key"], "sources": len(by_lane[lane["key"]]), "results": by_lane[lane["key"]]}
        for lane in lanes
    ]
    facts = None
    if not dry_run:
        facts = extract_facts_database(db, pending_only=True, limit=FACTS_LIMIT)
    return {
        "lanes": len(passes),
        "passes": passes,
        "facts": facts,
        "timed_out": timed_out,
    }


def watch_loop(
    *,
    db: Database,
    catalog: SourcesConfig,
    regions: RegionRegistry,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    max_cycles: int | None = None,
    sources: list[str] | None = None,
    force: bool = False,
    dry_run: bool = False,
    lock_path: Path | None = None,
    on_saved: Callable[[Sequence[Listing]], None] | None = None,
    limit: int | None = None,
    offer_types: Sequence[str] = (),
    region_ids: Sequence[str] | None = None,
    deadline_seconds: float = DEFAULT_DEADLINE_SECONDS,
) -> list[dict[str, Any]]:
    """Run bounded watch passes until interrupted or ``max_cycles`` is reached."""
    if interval <= 0:
        raise ValueError("interval must be positive")
    if max_cycles is not None and max_cycles < 0:
        raise ValueError("max_cycles must be zero or positive")

    reports: list[dict[str, Any]] = []
    try:
        while max_cycles is None or len(reports) < max_cycles:
            report = run_watch_once(
                db=db,
                catalog=catalog,
                regions=regions,
                sources=sources,
                force=force,
                dry_run=dry_run,
                lock_path=lock_path,
                on_saved=on_saved,
                limit=limit,
                offer_types=offer_types,
                region_ids=region_ids,
                deadline_seconds=deadline_seconds,
            )
            reports.append(report)
            logger.info(
                "watch pass %s: selected=%s ran=%s",
                len(reports),
                report["sources"],
                sum(1 for item in report["results"] if item["status"] != "skipped"),
            )
            if max_cycles is not None and len(reports) >= max_cycles:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        logger.info("watch interrupted after %s pass(es)", len(reports))
    return reports
