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
import threading
import time
import traceback
import uuid
from collections import deque
from collections.abc import Callable, Generator, Mapping, Sequence
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from plaszczaki_scraper.adapters.base import Adapter, Query
from plaszczaki_scraper.adapters.registry import build_adapter
from plaszczaki_scraper.config import ConfigError, SourceConfig, SourcesConfig
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.facts import extract_facts_database
from plaszczaki_scraper.http import HostDelayStore, HttpClient, user_agent
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.ratelimit import HostRateLimiter
from plaszczaki_scraper.recheck import recheck_source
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
    """The configured fallback period; adapter sources default to 30 minutes."""
    return source.refresh_minutes or 30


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
    with db.transaction():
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
        db.finish_run(
            run_id=int(run_id),
            status="failed",
            stats=stats,
            error=error,
            trace=traceback.format_exc()[:20_000],
        )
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
        db.finish_run(
            run_id=started,
            status="failed",
            stats=stats,
            error=error,
            trace=traceback.format_exc()[:20_000],
        )


def _remaining_seconds(deadline_at: float) -> float:
    return max(0.0, deadline_at - time.monotonic())


def _cycle_over(deadline_at: float, stop_event: threading.Event | None) -> bool:
    """Whether the current invocation must stop claiming new lanes."""
    if stop_event is not None and stop_event.is_set():
        return True
    return _remaining_seconds(deadline_at) <= 0


def _stop_reason(deadline_at: float, stop_event: threading.Event | None) -> str:
    if stop_event is not None and stop_event.is_set():
        return "termination"
    if _remaining_seconds(deadline_at) <= 0:
        return "deadline"
    return ""


_STATUS_RANK = {
    "ok": 0,
    "empty": 1,
    "deferred": 2,
    "partial": 3,
    "interrupted": 4,
    "blocked": 5,
    "failed": 6,
}


def _worst_status(statuses: Sequence[str]) -> str:
    ranked = [_STATUS_RANK.get(status, 3) for status in statuses]
    if not ranked:
        return "empty"
    return _status_name(max(ranked))


def _status_name(rank: int) -> str:
    for name, value in _STATUS_RANK.items():
        if value == rank:
            return name
    return "partial"


def _execute_lane(
    job: WatchJob,
    *,
    db: Database,
    regions: RegionRegistry,
    dry_run: bool,
    on_saved: Callable[[Sequence[Listing]], None] | None,
    limit: int | None,
    deadline_at: float,
    claim: Any = None,
) -> dict[str, Any]:
    """Execute one lane of an already-claimed source cycle."""
    source = job.source
    mode = job.mode
    client: HttpClient | None = None
    try:
        adapter = build_adapter(source, regions=regions)
        queries = _filtered_queries(adapter, job.region_ids, job.offer_types)
        query_count = len(queries)
        query_offset = _query_offset(db, source.id, mode, query_count)
        client = HttpClient(
            rps=source.rps,
            ua=source.user_agent or user_agent(),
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
                deadline_at=int(time.time() * 1000 + _remaining_seconds(deadline_at) * 1000),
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
            if result.get("status") == "empty":
                result["status"] = "ok"
            result["warning"] = "adapter emitted no queries for the scheduled scope"
            logger.warning("watch source=%s emitted no queries", source.id)
        if not dry_run:
            _persist_query_rotation(db, job, query_count, query_offset, result, limit)
        return {"source_id": source.id, "mode": mode, **result}
    except Exception as exc:  # keep one broken adapter from stopping the pass
        logger.exception("watch source failed: %s", source.id)
        if not dry_run:
            _record_failed_run(db, job, exc, claim)
        return {
            "source_id": source.id,
            "mode": mode,
            "status": "failed",
            "error": f"{type(exc).__name__}: {exc}",
        }
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.exception("watch client close failed: %s", source.id)


def _source_lane_jobs(
    catalog: SourcesConfig,
    db: Database,
    lanes: Sequence[dict[str, Any]],
    now_ms: int,
    *,
    force: bool,
) -> tuple[dict[str, list[WatchJob]], dict[str, dict[str, Any]]]:
    """Group lane jobs under their source-level schedule."""
    watchable_ids = {source.id for source in _watchable(catalog, db)}
    states = {
        str(row["source_id"]): row
        for row in db.list_scraper_source_states(source_ids=watchable_ids)
    }
    jobs_by_source: dict[str, list[WatchJob]] = {}
    for order, lane in enumerate(lanes):
        mode = watch_mode(lane["offer_types"], lane["region_ids"], lane.get("mode_lane", ""))
        for source_id in lane["sources"]:
            if source_id not in watchable_ids:
                continue
            source = catalog.sources[source_id]
            state = states.get(source_id)
            if state is None:
                state = db.ensure_scraper_source_state(source_id, now_ms=now_ms)
                states[source_id] = state
            recrawl = int(state["recrawl_minutes"] or _refresh_minutes(source))
            jobs_by_source.setdefault(source_id, []).append(
                WatchJob(
                    source=source,
                    mode=mode,
                    lane=lane["key"],
                    lane_order=order,
                    region_ids=tuple(lane["region_ids"]),
                    offer_types=tuple(lane["offer_types"]),
                    next_due_at=int(state["next_run_at"]),
                    period_minutes=recrawl,
                )
            )
    return jobs_by_source, states


def _is_source_due(state: Mapping[str, Any], now_ms: int, *, force: bool) -> bool:
    if force:
        return True
    paused_until = state.get("paused_until")
    if paused_until is not None and int(paused_until) > now_ms:
        return False
    return int(state.get("next_run_at") or 0) <= now_ms


def _due_source_groups(
    groups: Mapping[str, Sequence[WatchJob]],
    states: Mapping[str, Mapping[str, Any]],
    db: Database,
    now_ms: int,
    *,
    force: bool,
) -> tuple[list[tuple[str, Sequence[WatchJob]]], list[tuple[WatchJob, dict[str, Any]]]]:
    """Split scheduled sources into due work and skip results."""
    due: list[tuple[str, Sequence[WatchJob]]] = []
    skipped: list[tuple[WatchJob, dict[str, Any]]] = []
    for source_id, jobs in groups.items():
        state = states.get(source_id) or db.ensure_scraper_source_state(source_id, now_ms=now_ms)
        if _is_source_due(state, now_ms, force=force):
            due.append((source_id, jobs))
        else:
            reason = (
                "paused"
                if state.get("paused_until") is not None and int(state["paused_until"]) > now_ms
                else "not due"
            )
            skipped.extend((job, _skip(job, reason)) for job in jobs)
    due.sort(key=lambda item: min(job.next_due_at for job in item[1]))
    return due, skipped


class _WorkerDatabases:
    """One SQLite connection per worker thread.

    ``sqlite3`` connections are thread-affine, so a pool of watch workers needs
    a connection per thread. The main connection stays with the caller and keeps
    owning recovery/scheduling reads that happen before the pool starts.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._local = threading.local()
        self._all: list[Database] = []
        self._lock = threading.Lock()

    def get(self) -> Database:
        db: Database | None = getattr(self._local, "db", None)
        if db is None:
            db = Database(self._path)
            self._local.db = db
            with self._lock:
                self._all.append(db)
        return db

    def close(self) -> None:
        with self._lock:
            databases, self._all = self._all, []
        for db in databases:
            try:
                db.close()
            except Exception:  # one leaked connection must not mask results
                logger.exception("watch worker database close failed")


class _WorkerHeartbeat:
    """Refresh the cycle worker row while a long invocation is still running.

    ``upsert_scraper_worker`` only writes at the start and end of a cycle, so
    the monitor used to show a stale heartbeat for any pass longer than its
    15-minute threshold even though the process was healthy. The thread keeps a
    dedicated connection (sqlite3 handles are thread-affine) and only touches
    ``heartbeat_at`` so it can never clobber the final status row.
    """

    def __init__(
        self,
        path: Path,
        *,
        kind: str = "cycle",
        worker_id: str,
        interval: float = 30.0,
    ) -> None:
        self._path = path
        self._kind = kind
        self._worker_id = worker_id
        self._interval = interval
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._alive = str(path) != ":memory:"

    def __enter__(self) -> _WorkerHeartbeat:
        if self._alive:
            self._thread = threading.Thread(
                target=self._beat,
                name="scraper-heartbeat",
                daemon=True,
            )
            self._thread.start()
        return self

    def _beat(self) -> None:
        try:
            db = Database(self._path)
        except Exception:  # a missing heartbeat must never break the cycle
            logger.exception("worker heartbeat connection failed")
            return
        try:
            while not self._stop.wait(self._interval):
                try:
                    db.touch_scraper_worker(kind=self._kind, worker_id=self._worker_id)
                except Exception:
                    logger.exception("worker heartbeat update failed")
        finally:
            db.close()

    def __exit__(self, *args: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)


def _skip(job: WatchJob, reason: str, **extra: Any) -> dict[str, Any]:
    return {
        "source_id": job.source.id,
        "mode": job.mode,
        "status": "skipped",
        "reason": reason,
        **extra,
    }


def _perform_job(
    job: WatchJob,
    *,
    db: Database,
    regions: RegionRegistry,
    force: bool,
    dry_run: bool,
    now_ms: int,
    on_saved: Callable[[Sequence[Listing]], None] | None,
    limit: int | None,
    deadline_at: float,
    limiter: HostRateLimiter,
    delay_store: HostDelayStore,
    claimed: bool = False,
    stop_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Run one source/lane job against its own database connection.

    The caller owns the process-wide scraper lock and guarantees that no two
    jobs for the same source run at once, so per-host pacing stays honest.
    ``on_saved`` is invoked from worker threads and must be thread-safe.

    ``claimed=True`` is used by the source-level scheduler: the caller has
    already atomically claimed the whole source, so lanes do not touch the
    legacy per-lane schedule rows.
    """
    source = job.source
    mode = job.mode
    if _cycle_over(deadline_at, stop_event):
        return _skip(job, _stop_reason(deadline_at, stop_event) or "deadline")

    claim: Any = None
    if not dry_run:
        db.upsert_source(
            source_id=source.id,
            label=source.label,
            homepage_url=source.urls[0],
            adapter=cast(str, source.adapter),
            enabled=source.enabled,
        )
        if not claimed:
            claim = _claim_schedule(db, job, now_ms, force=force)
            if not claim:
                return _skip(job, "claimed")

    logger.info("watch run source=%s mode=%s", source.id, mode)
    client: HttpClient | None = None
    try:
        adapter = build_adapter(source, regions=regions)
        queries = _filtered_queries(adapter, job.region_ids, job.offer_types)
        query_count = len(queries)
        query_offset = _query_offset(db, source.id, mode, query_count)
        client = HttpClient(
            rps=source.rps,
            ua=source.user_agent or user_agent(),
            fetch_mode=source.fetch_mode,
            browser_headless=source.browser_headless,
            browser_solve_cloudflare=source.browser_solve_cloudflare,
            browser_wait_ms=source.browser_wait_ms,
            crawl_delay_mode=source.crawl_delay_mode,
            limiter=limiter,
            delay_store=delay_store,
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
                deadline_at=int(time.time() * 1000 + _remaining_seconds(deadline_at) * 1000),
                stop_event=stop_event,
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

    return {"source_id": source.id, "mode": mode, **result}


def _run_job_in_worker(
    job: WatchJob,
    *,
    databases: _WorkerDatabases,
    **kwargs: Any,
) -> dict[str, Any]:
    return _perform_job(job, db=databases.get(), **kwargs)


def _run_jobs_parallel(
    ordered: Sequence[WatchJob],
    *,
    databases: _WorkerDatabases,
    regions: RegionRegistry,
    force: bool,
    dry_run: bool,
    now_ms: int,
    lock_path: Path,
    on_saved: Callable[[Sequence[Listing]], None] | None,
    limit: int | None,
    deadline_at: float,
    workers: int,
    browser_workers: int,
) -> tuple[list[tuple[WatchJob, dict[str, Any]]], bool]:
    """Run independent source lanes concurrently under one deadline.

    One job per source is in flight at a time (polite per host), browser
    sources are capped separately, and the shared limiter/delay store keeps the
    aggregate request pace identical to a serial pass.
    """
    results: list[tuple[WatchJob, dict[str, Any]]] = []
    queues: dict[str, deque[WatchJob]] = {}
    for job in ordered:
        if not force and job.next_due_at > now_ms:
            results.append(
                (
                    job,
                    _skip(
                        job,
                        "not due",
                        last_next_due_at=job.next_due_at,
                        period_minutes=job.period_minutes,
                    ),
                )
            )
            continue
        queues.setdefault(job.source.id, deque()).append(job)

    timed_out = False
    if not queues:
        return results, timed_out

    limiter = HostRateLimiter()
    delay_store = HostDelayStore()
    browser_slots = threading.BoundedSemaphore(browser_workers)
    inflight: dict[Future[dict[str, Any]], tuple[WatchJob, bool]] = {}
    inflight_sources: set[str] = set()

    def mark_pending_for_deadline() -> None:
        for queue in queues.values():
            for job in queue:
                results.append((job, _skip(job, "deadline")))
        queues.clear()

    with file_lock(lock_path) as acquired:
        if not acquired:
            logger.warning("watch cycle skipped: scraper lock is held")
            for queue in queues.values():
                for job in queue:
                    results.append((job, _skip(job, "locked")))
            return results, timed_out

        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="scraper-watch") as pool:
            while queues or inflight:
                if _remaining_seconds(deadline_at) > 0:
                    filled = True
                    while filled and len(inflight) < workers:
                        filled = False
                        for source_id in list(queues):
                            if len(inflight) >= workers:
                                break
                            if source_id in inflight_sources:
                                continue
                            queue = queues.get(source_id)
                            if not queue:
                                continue
                            job = queue[0]
                            stealth = job.source.fetch_mode == "stealth"
                            if stealth and not browser_slots.acquire(blocking=False):
                                continue
                            queue.popleft()
                            if not queue:
                                del queues[source_id]
                            inflight_sources.add(source_id)
                            future = pool.submit(
                                _run_job_in_worker,
                                job,
                                databases=databases,
                                regions=regions,
                                force=force,
                                dry_run=dry_run,
                                now_ms=now_ms,
                                on_saved=on_saved,
                                limit=limit,
                                deadline_at=deadline_at,
                                limiter=limiter,
                                delay_store=delay_store,
                            )
                            inflight[future] = (job, stealth)
                            filled = True

                if not inflight:
                    break

                remaining = _remaining_seconds(deadline_at)
                done, _ = wait(
                    list(inflight),
                    return_when=FIRST_COMPLETED,
                    timeout=remaining if remaining > 0 else None,
                )
                if not done:
                    # The deadline just passed; stop submitting and collect the
                    # in-flight jobs as they honour their own deadline.
                    done, _ = wait(list(inflight), return_when=FIRST_COMPLETED)
                for future in done:
                    job, stealth = inflight.pop(future)
                    inflight_sources.discard(job.source.id)
                    if stealth:
                        browser_slots.release()
                    try:
                        result = future.result()
                    except Exception as exc:  # defensive: the future must not sink the pass
                        logger.exception("watch worker crashed for %s", job.source.id)
                        result = {
                            "source_id": job.source.id,
                            "mode": job.mode,
                            "status": "failed",
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    results.append((job, result))

        if queues:
            timed_out = True
            mark_pending_for_deadline()

    return results, timed_out


def _perform_source_cycle(
    jobs: Sequence[WatchJob],
    *,
    db: Database,
    regions: RegionRegistry,
    force: bool,
    dry_run: bool,
    now_ms: int,
    on_saved: Callable[[Sequence[Listing]], None] | None,
    limit: int | None,
    deadline_at: float,
    limiter: HostRateLimiter,
    delay_store: HostDelayStore,
    stop_event: threading.Event | None = None,
) -> tuple[list[tuple[WatchJob, dict[str, Any]]], bool]:
    """Run every lane of one due source under a single source-level claim."""
    source = jobs[0].source
    timed_out = False
    if not dry_run:
        db.upsert_source(
            source_id=source.id,
            label=source.label,
            homepage_url=source.urls[0],
            adapter=cast(str, source.adapter),
            enabled=source.enabled,
        )
        claim = db.claim_scraper_source(source.id, force=force, now_ms=now_ms)
        if claim is None:
            return [(job, _skip(job, "not due")) for job in jobs], False

    results: list[tuple[WatchJob, dict[str, Any]]] = []
    for job in jobs:
        if _cycle_over(deadline_at, stop_event):
            timed_out = True
            results.append((job, _skip(job, _stop_reason(deadline_at, stop_event))))
            continue
        result = _perform_job(
            job,
            db=db,
            regions=regions,
            force=force,
            dry_run=dry_run,
            now_ms=now_ms,
            on_saved=on_saved,
            limit=limit,
            deadline_at=deadline_at,
            limiter=limiter,
            delay_store=delay_store,
            claimed=True,
            stop_event=stop_event,
        )
        if result.get("reason") in {"deadline", "termination"}:
            timed_out = True
        results.append((job, result))

    # Re-observe known offers inside the same source cycle and the same
    # per-host pace. It gets its own run row and never changes the lanes'
    # status: a recheck failure must not fail discovery.
    if not dry_run and not _cycle_over(deadline_at, stop_event) and source.hydrate_details:
        _recheck_source_cycle(
            source,
            db=db,
            regions=regions,
            limiter=limiter,
            delay_store=delay_store,
            deadline_at=deadline_at,
        )

    if not dry_run:
        status = (
            "interrupted"
            if timed_out
            else _worst_status([result.get("status", "empty") for _, result in results])
        )
        db.finish_scraper_source(
            source.id,
            status=status,
            finished_at=_now_ms(),
            retry_immediately=timed_out,
        )

    return results, timed_out


def _recheck_source_cycle(
    source: SourceConfig,
    *,
    db: Database,
    regions: RegionRegistry,
    limiter: HostRateLimiter,
    delay_store: HostDelayStore,
    deadline_at: float,
) -> dict[str, Any] | None:
    """Re-observe the stalest offers of one source within the cycle budget."""
    remaining_ms = int(_remaining_seconds(deadline_at) * 1000)
    if remaining_ms <= 0:
        return None
    now_ms = _now_ms()
    run_id = db.start_run(
        source_id=source.id,
        mode="recheck",
        lane="recheck",
        deadline_at=now_ms + remaining_ms,
    )
    if run_id is None:
        return None

    client: HttpClient | None = None
    try:
        adapter = build_adapter(source, regions=regions)
        client = HttpClient(
            rps=source.rps,
            ua=source.user_agent or user_agent(),
            fetch_mode=source.fetch_mode,
            browser_headless=source.browser_headless,
            browser_solve_cloudflare=source.browser_solve_cloudflare,
            browser_wait_ms=source.browser_wait_ms,
            crawl_delay_mode=source.crawl_delay_mode,
            limiter=limiter,
            delay_store=delay_store,
        )
        stats = recheck_source(
            db,
            source,
            adapter,
            client,
            limit=source.recheck_limit,
            now_ms=now_ms,
            stale_before_ms=now_ms - source.recheck_hours * 3600_000,
            deadline_at_ms=now_ms + remaining_ms,
        )
        status = "partial" if stats["failed"] or stats["parse_failed"] or stats["blocked"] else "ok"
        db.finish_run(run_id=run_id, status=status, stats=stats)
        logger.info(
            "recheck source=%s candidates=%s updated=%s gone=%s not_modified=%s",
            source.id,
            stats["candidates"],
            stats["updated"],
            stats["gone"],
            stats["not_modified"],
        )
        return stats
    except Exception as exc:
        logger.exception("recheck failed: %s", source.id)
        db.finish_run(
            run_id=run_id,
            status="failed",
            stats={"source_id": source.id, "mode": "recheck"},
            error=f"{type(exc).__name__}: {exc}",
            trace=traceback.format_exc()[:20_000],
        )
        return None
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                logger.exception("recheck client close failed: %s", source.id)


def _run_source_in_worker(
    jobs: Sequence[WatchJob],
    *,
    databases: _WorkerDatabases,
    **kwargs: Any,
) -> tuple[list[tuple[WatchJob, dict[str, Any]]], bool]:
    return _perform_source_cycle(jobs, db=databases.get(), **kwargs)


def _run_sources_parallel(
    groups: Sequence[tuple[str, Sequence[WatchJob]]],
    *,
    databases: _WorkerDatabases,
    regions: RegionRegistry,
    force: bool,
    dry_run: bool,
    now_ms: int,
    on_saved: Callable[[Sequence[Listing]], None] | None,
    limit: int | None,
    deadline_at: float,
    workers: int,
    browser_workers: int,
    stop_event: threading.Event | None = None,
) -> tuple[list[tuple[WatchJob, dict[str, Any]]], bool]:
    """Run whole sources concurrently, one lane at a time per source.

    The caller already holds the process-wide scraper lock.
    """
    results: list[tuple[WatchJob, dict[str, Any]]] = []
    pending = list(groups)
    timed_out = False
    if not pending:
        return results, timed_out

    limiter = HostRateLimiter()
    delay_store = HostDelayStore()
    browser_slots = threading.BoundedSemaphore(browser_workers)
    inflight: dict[
        Future[tuple[list[tuple[WatchJob, dict[str, Any]]], bool]],
        tuple[str, bool, Sequence[WatchJob]],
    ] = {}

    def mark_pending_for_deadline() -> None:
        reason = _stop_reason(deadline_at, stop_event) or "deadline"
        for _, jobs in pending:
            results.extend((job, _skip(job, reason)) for job in jobs)
        pending.clear()

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="scraper-source") as pool:
        while pending or inflight:
            while pending and len(inflight) < workers:
                if _cycle_over(deadline_at, stop_event):
                    break
                source_id, jobs = pending[0]
                stealth = any(job.source.fetch_mode == "stealth" for job in jobs)
                if stealth and not browser_slots.acquire(blocking=False):
                    break
                pending.pop(0)
                future = pool.submit(
                    _run_source_in_worker,
                    jobs,
                    databases=databases,
                    regions=regions,
                    force=force,
                    dry_run=dry_run,
                    now_ms=now_ms,
                    on_saved=on_saved,
                    limit=limit,
                    deadline_at=deadline_at,
                    limiter=limiter,
                    delay_store=delay_store,
                    stop_event=stop_event,
                )
                inflight[future] = (source_id, stealth, jobs)

            if not inflight:
                break

            remaining = _remaining_seconds(deadline_at)
            # Poll so a SIGTERM is noticed while a long source is still running.
            timeout = min(remaining, 5.0) if stop_event is not None and remaining > 0 else remaining
            done, _ = wait(
                list(inflight),
                return_when=FIRST_COMPLETED,
                timeout=timeout if timeout > 0 else None,
            )
            if not done:
                if _cycle_over(deadline_at, stop_event):
                    # Do not block again on an in-flight lane; it interrupts
                    # itself at its next request, then the loop drains.
                    continue
                done, _ = wait(list(inflight), return_when=FIRST_COMPLETED)
            for future in done:
                _, stealth, source_jobs = inflight.pop(future)
                if stealth:
                    browser_slots.release()
                try:
                    source_results, source_timed_out = future.result()
                except Exception as exc:
                    logger.exception("watch source worker crashed")
                    source_results = [
                        (
                            job,
                            {
                                "status": "failed",
                                "error": f"{type(exc).__name__}: {exc}",
                            },
                        )
                        for job in source_jobs
                    ]
                    source_timed_out = False
                results.extend(source_results)
                timed_out = timed_out or source_timed_out

        if pending:
            timed_out = True
            mark_pending_for_deadline()

    return results, timed_out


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
    workers: int = 1,
    browser_workers: int = 1,
) -> tuple[list[tuple[WatchJob, dict[str, Any]]], bool]:
    if deadline_seconds <= 0:
        raise ValueError("deadline_seconds must be positive")
    if workers < 1:
        raise ValueError("workers must be positive")
    if browser_workers < 1:
        raise ValueError("browser_workers must be positive")
    budget = min(deadline_seconds, MAX_INVOCATION_SECONDS)
    started = invocation_started if invocation_started is not None else time.monotonic()
    deadline_at = started + budget
    ordered = sorted(jobs, key=_job_sort_key)
    results: list[tuple[WatchJob, dict[str, Any]]] = []
    timed_out = False

    if not dry_run:
        db.recover_stale_runs(now_ms=now_ms)

    workers = min(workers, max(1, len({job.source.id for job in ordered})))
    browser_workers = min(browser_workers, workers)
    if workers > 1 and str(db.path) == ":memory:":
        logger.warning("in-memory database forces serial watch execution")
        workers = 1

    if workers > 1:
        databases = _WorkerDatabases(db.path)
        try:
            return _run_jobs_parallel(
                ordered,
                databases=databases,
                regions=regions,
                force=force,
                dry_run=dry_run,
                now_ms=now_ms,
                lock_path=lock_path,
                on_saved=on_saved,
                limit=limit,
                deadline_at=deadline_at,
                workers=workers,
                browser_workers=browser_workers,
            )
        finally:
            databases.close()

    limiter = HostRateLimiter()
    delay_store = HostDelayStore()
    for job in ordered:
        source = job.source
        if not force and job.next_due_at > now_ms:
            results.append(
                (
                    job,
                    _skip(
                        job,
                        "not due",
                        last_next_due_at=job.next_due_at,
                        period_minutes=job.period_minutes,
                    ),
                )
            )
            continue
        if _remaining_seconds(deadline_at) <= 0:
            timed_out = True
            results.append((job, _skip(job, "deadline")))
            continue

        with file_lock(lock_path) as acquired:
            if not acquired:
                logger.warning("watch skip %s: scraper lock is held", source.id)
                results.append((job, _skip(job, "locked")))
                continue

            if _remaining_seconds(deadline_at) <= 0:
                timed_out = True
                results.append((job, _skip(job, "deadline")))
                continue

            result = _perform_job(
                job,
                db=db,
                regions=regions,
                force=force,
                dry_run=dry_run,
                now_ms=now_ms,
                on_saved=on_saved,
                limit=limit,
                deadline_at=deadline_at,
                limiter=limiter,
                delay_store=delay_store,
            )
            if result.get("reason") == "deadline":
                timed_out = True
            results.append((job, result))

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
    workers: int = 1,
    browser_workers: int = 1,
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
        workers=workers,
        browser_workers=browser_workers,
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
    workers: int = 1,
    browser_workers: int = 1,
    stop_event: threading.Event | None = None,
) -> dict[str, Any]:
    """Run every due source, then all of its lanes, under one deadline.

    The schedule is source-level: one ``recrawl_minutes`` and one
    ``next_run_at`` per source. Lanes are execution shards only, so a source
    never starts a second cycle while one of its lanes is still running.
    """
    if deadline_seconds <= 0:
        raise ValueError("deadline_seconds must be positive")
    if workers < 1:
        raise ValueError("workers must be positive")
    if browser_workers < 1:
        raise ValueError("browser_workers must be positive")

    current_ms = now_ms if now_ms is not None else _now_ms()
    invocation_started = time.monotonic()
    deadline_at = invocation_started + min(deadline_seconds, MAX_INVOCATION_SECONDS)
    if not dry_run:
        # Direct library callers may not have run the CLI catalog sync yet.
        db.sync_source_catalog(catalog, now_ms=current_ms)
    lanes = plan_watch_lanes(catalog, regions, region_ids or ())

    executed: list[tuple[WatchJob, dict[str, Any]]] = []
    timed_out = False
    worker_started = current_ms
    worker_id = f"cycle-{uuid.uuid4().hex}"
    due: list[tuple[str, Sequence[WatchJob]]] = []
    lock = lock_path if lock_path is not None else default_lock_path()

    # Hold the scraper lock for the whole pass: it is what makes orphan
    # recovery trustworthy, keeps host pacing honest, and prevents a second
    # timer tick from starting an overlapping cycle.
    with file_lock(lock) as acquired:
        if not acquired:
            logger.warning("watch cycle skipped: scraper lock is held")
            groups, _ = _source_lane_jobs(catalog, db, lanes, current_ms, force=force)
            executed = [(job, _skip(job, "locked")) for _, jobs in groups.items() for job in jobs]
        else:
            if not dry_run:
                db.recover_stale_runs(now_ms=current_ms)
                # A redeploy kills in-flight lanes with SIGKILL. Interrupt their
                # rows immediately and make the sources due again instead of
                # waiting for the 15-minute heartbeat threshold.
                orphaned = db.recover_orphaned_runs(now_ms=current_ms)
                if orphaned:
                    logger.warning(
                        "recovered %s run(s) orphaned by a previous worker",
                        len(orphaned),
                    )
            groups, states = _source_lane_jobs(catalog, db, lanes, current_ms, force=force)
            due, skipped = _due_source_groups(
                groups,
                states,
                db,
                current_ms,
                force=force,
            )
            executed.extend(skipped)

            workers = min(workers, max(1, len(due)))
            browser_workers = min(browser_workers, workers)
            if workers > 1 and str(db.path) == ":memory:":
                logger.warning("in-memory database forces serial source execution")
                workers = 1

            if not dry_run:
                db.upsert_scraper_worker(
                    kind="cycle",
                    status="running",
                    started_at=worker_started,
                    report={"sources": len(due), "lanes": len(lanes)},
                    worker_id=worker_id,
                    now_ms=current_ms,
                )

            heartbeat = (
                _WorkerHeartbeat(db.path, worker_id=worker_id) if not dry_run else nullcontext()
            )
            with heartbeat:
                if workers > 1:
                    databases = _WorkerDatabases(db.path)
                    try:
                        results, timed_out = _run_sources_parallel(
                            due,
                            databases=databases,
                            regions=regions,
                            force=force,
                            dry_run=dry_run,
                            now_ms=current_ms,
                            on_saved=on_saved,
                            limit=limit,
                            deadline_at=deadline_at,
                            workers=workers,
                            browser_workers=browser_workers,
                            stop_event=stop_event,
                        )
                    finally:
                        databases.close()
                    executed.extend(results)
                else:
                    limiter = HostRateLimiter()
                    delay_store = HostDelayStore()
                    for _, jobs in due:
                        if _cycle_over(deadline_at, stop_event):
                            timed_out = True
                            reason = _stop_reason(deadline_at, stop_event) or "deadline"
                            executed.extend((job, _skip(job, reason)) for job in jobs)
                            continue
                        source_results, source_timed_out = _perform_source_cycle(
                            jobs,
                            db=db,
                            regions=regions,
                            force=force,
                            dry_run=dry_run,
                            now_ms=current_ms,
                            on_saved=on_saved,
                            limit=limit,
                            deadline_at=deadline_at,
                            limiter=limiter,
                            delay_store=delay_store,
                            stop_event=stop_event,
                        )
                        executed.extend(source_results)
                        timed_out = timed_out or source_timed_out

            failed = any(result.get("status") == "failed" for _, result in executed)
            partial = any(result.get("status") in {"partial", "blocked"} for _, result in executed)
            if not dry_run:
                db.upsert_scraper_worker(
                    kind="cycle",
                    status=(
                        "interrupted"
                        if timed_out
                        else "failed"
                        if failed
                        else "partial"
                        if partial
                        else "ok"
                    ),
                    started_at=worker_started,
                    finished_at=_now_ms(),
                    report={
                        "sources": len(due),
                        "lanes": len(lanes),
                        "executed": len(executed),
                        "timed_out": timed_out,
                    },
                    worker_id=worker_id,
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
    workers: int = 1,
    browser_workers: int = 1,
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
                workers=workers,
                browser_workers=browser_workers,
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
