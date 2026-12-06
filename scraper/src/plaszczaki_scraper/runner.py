"""Run orchestration: search page -> detail batch -> database."""

from __future__ import annotations

import json
import logging
import time
import traceback
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from threading import Event
from typing import Any, Literal

from plaszczaki_scraper.adapters.base import Adapter, ParseError, Query
from plaszczaki_scraper.config import SourceConfig
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.http import CrawlDeferred, FetchError, HttpBlocked, HttpClient, RobotsDenied
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionMatch, RegionRegistry

logger = logging.getLogger(__name__)

RunMode = Literal["discover", "run", "backfill", "incremental"]
RunStatus = Literal["ok", "partial", "failed", "blocked", "empty", "deferred", "interrupted"]
DetailOutcome = Literal["ok", "failed", "blocked", "robots", "deferred", "removed", "out_of_scope"]

MAX_ERROR_SAMPLES = 20
MAX_ERROR_TEXT = 1_000
MAX_SAMPLE_TRACE = 4_000
MAX_TRACE_CHARS = 20_000
# Run-ownership heartbeats are rate limited so a long discovery loop does not
# commit a transaction per listing. Well under db.DEFAULT_STALE_RUN_MS (15 min).
HEARTBEAT_INTERVAL_SECONDS = 30.0
# One transient detail fetch must not degrade a whole lane; a pattern of them
# still deserves the "partial" status and an explanatory error.
PARTIAL_DETAIL_FAILURE_FLOOR = 2


def _bounded_text(value: object, limit: int = MAX_ERROR_TEXT) -> str:
    return " ".join(str(value)[: limit * 2].split())[:limit]


def _bounded_trace() -> str:
    return traceback.format_exc()[:MAX_TRACE_CHARS]


def _bounded_exc_trace(exc: BaseException) -> str:
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[:MAX_SAMPLE_TRACE]


@dataclass(frozen=True, slots=True)
class RunOptions:
    source_id: str
    mode: RunMode = "run"
    regions: tuple[str, ...] = ("malopolskie", "slaskie")
    offer_types: tuple[str, ...] = ()
    lane: str = ""
    worker_id: str | None = None
    deadline_at: int | None = None
    query_offset: int = 0
    limit: int | None = None
    max_pages: int | None = None
    dry_run: bool = False
    newest_only: bool = False
    incremental_pages: int = 2
    # Set by the cycle entry point on SIGTERM so in-flight lanes finish their
    # current request and record an ``interrupted`` run instead of being killed
    # mid-write with a claim that never closes.
    stop_event: Event | None = None

    def __post_init__(self) -> None:
        if self.query_offset < 0:
            raise ValueError("query_offset must not be negative")
        if self.deadline_at is not None and self.deadline_at < 0:
            raise ValueError("deadline_at must be a non-negative timestamp")


@dataclass(slots=True)
class RunStats:
    discovered: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    details_attempted: int = 0
    details_ok: int = 0
    details_failed: int = 0
    details_skipped: int = 0
    details_denied: int = 0
    removed: int = 0
    out_of_scope: int = 0
    deferred: int = 0
    known: int = 0
    queries_scanned: int = 0
    pages_scanned: int = 0
    skipped_region: int = 0
    skipped_robots: int = 0
    blocked_requests: int = 0
    http_errors: int = 0
    parse_errors: int = 0
    search_http_errors: int = 0
    search_parse_errors: int = 0
    error_samples: list[dict[str, Any]] = field(default_factory=list)
    error_samples_dropped: int = 0
    # Pages the source reported for the queries scanned in this run, and how
    # many incremental queries stopped before that end because no newest sort
    # was available. A non-zero coverage_truncated means unseen listings exist.
    pages_available: int = 0
    coverage_truncated: int = 0

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def failures(self) -> int:
        """Count each failed unit once, not its category counters again."""
        return self.details_failed + self.search_http_errors + self.search_parse_errors

    def record_error(
        self,
        *,
        stage: str,
        kind: str,
        error: object,
        url: str | None = None,
        query_key: str | None = None,
    ) -> None:
        stage_text = _bounded_text(stage, 40)
        kind_text = _bounded_text(kind, 40)
        error_text = _bounded_text(error)
        if not error_text and isinstance(error, BaseException):
            error_text = type(error).__name__
        url_text = _bounded_text(url, 500) if url is not None else None
        query_text = _bounded_text(query_key, 200) if query_key is not None else None

        # The same page can fail several times in one run (retries, duplicate
        # query URLs); keep one sample with a count instead of twenty copies.
        for existing in self.error_samples:
            if (
                existing["stage"] == stage_text
                and existing["kind"] == kind_text
                and existing["error"] == error_text
                and existing.get("url") == url_text
                and existing.get("query_key") == query_text
            ):
                existing["count"] = int(existing.get("count", 1)) + 1
                return

        sample: dict[str, Any] = {
            "stage": stage_text,
            "kind": kind_text,
            "error": error_text,
            "count": 1,
        }
        if url_text is not None:
            sample["url"] = url_text
        if query_text is not None:
            sample["query_key"] = query_text
        if isinstance(error, BaseException):
            sample["trace"] = _bounded_exc_trace(error)
        if len(self.error_samples) >= MAX_ERROR_SAMPLES:
            self.error_samples_dropped += 1
            return
        self.error_samples.append(sample)


@dataclass(frozen=True, slots=True)
class _DetailResult:
    outcome: DetailOutcome
    listing: Listing | None = None


class _RunInterrupted(Exception):
    """Internal cooperative stop for deadlines or lost run ownership."""


class Runner:
    """Coordinates one adapter run against the database."""

    def __init__(
        self,
        *,
        options: RunOptions,
        adapter: Adapter,
        db: Database,
        client: HttpClient,
        regions: RegionRegistry,
        source_config: SourceConfig | None = None,
        on_saved: Callable[[Sequence[Listing]], None] | None = None,
    ) -> None:
        self.options = options
        self.adapter = adapter
        self.db = db
        self.client = client
        self.regions = regions
        self.source_config = source_config
        self.on_saved = on_saved
        self.stats = RunStats()
        self.started_at = int(time.time() * 1000)
        self.worker_id = options.worker_id or f"runner-{uuid.uuid4().hex}"
        self._discovery_count = 0
        self._deadline_monotonic: float | None = None
        self._run_id: int | None = None
        self._interrupted = False
        self._last_heartbeat_monotonic: float | None = None
        self._listings_total_cache: int | None = None
        # Whether the current incremental query could actually be reordered
        # newest-first; without a sort the crawl stops at a fixed page window.
        self._newest_sort_applied = False

    def run(self) -> dict[str, Any]:
        self.started_at = int(time.time() * 1000)
        self.stats = RunStats()
        self._discovery_count = 0
        self._interrupted = False
        self._run_id = None
        self._last_heartbeat_monotonic = None
        self._listings_total_cache = None
        if self.options.deadline_at is not None:
            remaining = (self.options.deadline_at - self.started_at) / 1000
            self._deadline_monotonic = time.monotonic() + max(0.0, remaining)
        else:
            self._deadline_monotonic = None

        status: RunStatus = "ok"
        error: str | None = None
        trace: str | None = None
        reason: str | None = None
        if not self.options.dry_run:
            try:
                self._run_id = self.db.start_run(
                    source_id=self.options.source_id,
                    mode=self.options.mode,
                    lane=self.options.lane,
                    region_ids=self.options.regions,
                    offer_types=self.options.offer_types,
                    worker_id=self.worker_id,
                    deadline_at=self.options.deadline_at,
                    query_offset=self.options.query_offset,
                )
            except Exception as exc:  # defensive top-level guard
                status = "failed"
                error = _bounded_text(f"{type(exc).__name__}: {exc}", 2_000)
                trace = _bounded_trace()
                self.stats.record_error(stage="run", kind="exception", error=exc)
                logger.exception("could not claim scraper run")
                return self._result(status, error=error, reason=reason)
            if self._run_id is None:
                status = "deferred"
                reason = "run scope already active"
                return self._result(status, error=error, reason=reason)

        try:
            self._discover()
            status = self._status()
            if error is None and status in {"partial", "blocked"}:
                error = self._failure_summary()
        except _RunInterrupted as exc:
            self._interrupted = True
            status = "interrupted"
            error = _bounded_text(exc, 2_000)
            logger.info("run interrupted: %s", error)
        except KeyboardInterrupt:
            self._interrupted = True
            status = "interrupted"
            error = "KeyboardInterrupt"
            logger.info("run interrupted by user")
            raise
        except Exception as exc:  # pragma: no cover - defensive top-level guard
            status = "failed"
            error = _bounded_text(f"{type(exc).__name__}: {exc}", 2_000)
            trace = _bounded_trace()
            self.stats.record_error(stage="run", kind="exception", error=exc)
            logger.exception("run failed")
        finally:
            stats = self._final_stats(status)
            if self._run_id is not None:
                finished = self.db.finish_run(
                    run_id=self._run_id,
                    status=status,
                    stats=stats,
                    error=error,
                    trace=trace,
                    worker_id=self.worker_id,
                )
                if not finished:
                    status = "interrupted"
                    reason = "run ownership lost before completion"
                    stats["status"] = status
                    stats["interruption_reason"] = reason

        return self._result(status, error=error, reason=reason)

    def _result(
        self,
        status: RunStatus,
        *,
        error: str | None,
        reason: str | None,
    ) -> dict[str, Any]:
        result = self._final_stats(status)
        result["status"] = status
        result["error"] = error
        result["listings_total"] = self._listings_total()
        result["run_id"] = self._run_id
        result["worker_id"] = self.worker_id
        if reason is not None:
            result["reason"] = reason
        return result

    def _listings_total(self) -> int:
        """Total listings for this source, counted once per run.

        ``_final_stats`` runs twice (once from ``finally``, once from
        ``_result``) and ``_result`` asked for the count a third time, so an
        unbounded ``COUNT(*)`` over ``listing`` ran three times per run.
        """
        if self._listings_total_cache is None:
            self._listings_total_cache = self.db.count_listings(self.options.source_id)
        return self._listings_total_cache

    def _final_stats(self, status: RunStatus) -> dict[str, Any]:
        stats = self.stats.as_dict()
        stats.update(
            {
                "source_id": self.options.source_id,
                "mode": self.options.mode,
                "lane": self.options.lane,
                "region_ids": list(self.options.regions),
                "offer_types": list(self.options.offer_types),
                "worker_id": self.worker_id,
                "deadline_at": self.options.deadline_at,
                "query_offset": self.options.query_offset,
                "status": status,
                "listings_total": self._listings_total(),
                "duration_seconds": round(time.time() - (self.started_at / 1000), 1),
            }
        )
        return stats

    def _status(self) -> RunStatus:
        if self._interrupted:
            return "interrupted"
        if self.stats.deferred:
            if self.stats.failures or self.stats.skipped_robots or self.stats.blocked_requests:
                return "partial"
            return "deferred"
        if self.stats.pages_scanned == 0 and (
            self.stats.skipped_robots or self.stats.blocked_requests
        ):
            return "blocked"
        if (
            self.stats.details_attempted
            and self.stats.details_denied == self.stats.details_attempted
        ):
            return "blocked"
        search_failures = self.stats.search_http_errors + self.stats.search_parse_errors
        if self.stats.skipped_robots or self.stats.blocked_requests or search_failures:
            return "partial"
        if self.stats.details_failed >= PARTIAL_DETAIL_FAILURE_FLOOR:
            return "partial"
        if self.stats.discovered == 0:
            return "empty"
        return "ok"

    def _failure_summary(self) -> str:
        """Human-readable reason stored alongside a partial/blocked run."""
        parts: list[str] = []
        if self.stats.details_failed:
            attempted = self.stats.details_attempted or self.stats.details_failed
            parts.append(f"{self.stats.details_failed}/{attempted} detail pages failed")
        if self.stats.search_http_errors:
            parts.append(f"{self.stats.search_http_errors} search HTTP errors")
        if self.stats.search_parse_errors:
            parts.append(f"{self.stats.search_parse_errors} search parse errors")
        if self.stats.skipped_robots:
            parts.append(f"{self.stats.skipped_robots} URLs disallowed by robots.txt")
        if self.stats.blocked_requests:
            parts.append(f"{self.stats.blocked_requests} blocked requests")
        return "; ".join(parts) or "run finished partially"

    def _ensure_active(self) -> None:
        stop_event = self.options.stop_event
        if stop_event is not None and stop_event.is_set():
            self._interrupted = True
            raise _RunInterrupted("termination requested")
        if self._deadline_monotonic is not None and time.monotonic() >= self._deadline_monotonic:
            self._interrupted = True
            raise _RunInterrupted("deadline reached")
        self._heartbeat()

    def _heartbeat(self) -> None:
        """Refresh run ownership, at most every ``HEARTBEAT_INTERVAL_SECONDS``.

        Called once per discovered listing, so an unconditional write would
        commit a transaction per item. The stale-run threshold is 15 minutes,
        which leaves a wide margin at this interval.
        """
        if self._run_id is None:
            return
        now = time.monotonic()
        if (
            self._last_heartbeat_monotonic is not None
            and now - self._last_heartbeat_monotonic < HEARTBEAT_INTERVAL_SECONDS
        ):
            return
        self._last_heartbeat_monotonic = now
        if not self.db.heartbeat_run(
            run_id=self._run_id,
            worker_id=self.worker_id,
        ):
            self._interrupted = True
            raise _RunInterrupted("run ownership lost")

    def _discovery_limit_reached(self) -> bool:
        return self.options.limit is not None and self._discovery_count >= self.options.limit

    def _discover(self) -> None:
        self._ensure_active()
        queries = list(self.adapter.queries(self.options.regions))
        if self.options.offer_types:
            wanted = set(self.options.offer_types)
            queries = [query for query in queries if query.offer_type in wanted]
        if self.options.offer_types and not queries:
            logger.warning(
                "source %s emits no queries for offer types %s",
                self.options.source_id,
                ",".join(self.options.offer_types),
            )
        if queries and self.options.query_offset:
            offset = self.options.query_offset % len(queries)
            queries = queries[offset:] + queries[:offset]
        for query in queries:
            if self._discovery_limit_reached():
                break
            self._ensure_active()
            self.stats.queries_scanned += 1
            if self.options.newest_only:
                query = self._newest_query(query)
            self._discover_query(query)
            if self.stats.deferred:
                # A crawl-delay deferral means the whole source is done for now;
                # the next scheduled run resumes at the rotated query.
                break

    def _newest_query(self, query: Query) -> Query:
        """Apply the adapter's newest-first URL, or the generic config parameter."""
        self._newest_sort_applied = True
        transform = getattr(self.adapter, "newest", None)
        if callable(transform):
            transformed = transform(query)
            if transformed is not None:
                return transformed

        config = self.source_config
        if config is not None and config.newest_param and config.newest_value:
            return query.with_param(config.newest_param, config.newest_value)

        self._newest_sort_applied = False
        logger.warning(
            "source %s has no newest sort available; scanning up to %s page(s) as-is",
            self.options.source_id,
            self.options.incremental_pages,
        )
        return query

    def _discover_query(self, query: Query) -> None:
        page = 1
        total_pages = 1
        max_pages = self.options.max_pages
        if self.options.newest_only:
            configured = self.options.incremental_pages
            max_pages = min(max_pages or configured, configured)
        logger.info("discover %s page %s", query.key, page)

        while page <= total_pages:
            if max_pages is not None and page > max_pages:
                break
            if self._discovery_limit_reached():
                break
            self._ensure_active()

            page_query = self.adapter.with_page(query, page)
            self._heartbeat()
            try:
                if page_query.method == "POST":
                    response = self.client.post(page_query.url, page_query.body or "{}")
                else:
                    response = self.client.get(page_query.url)
            except RobotsDenied as exc:
                self.stats.skipped_robots += 1
                self.stats.record_error(
                    stage="search",
                    kind="robots",
                    error=exc,
                    url=page_query.url,
                    query_key=query.key,
                )
                logger.warning("robots.txt disallows %s", page_query.url)
                return
            except CrawlDeferred as exc:
                self.stats.deferred += 1
                self.stats.record_error(
                    stage="search",
                    kind="deferred",
                    error=exc,
                    url=page_query.url,
                    query_key=query.key,
                )
                logger.info(
                    "deferring %s until the robots crawl delay elapses (%.0fs left)",
                    page_query.url,
                    exc.remaining,
                )
                return
            except HttpBlocked as exc:
                self.stats.http_errors += 1
                self.stats.search_http_errors += 1
                self.stats.blocked_requests += 1
                self.stats.record_error(
                    stage="search",
                    kind="blocked",
                    error=exc,
                    url=page_query.url,
                    query_key=query.key,
                )
                logger.warning("search blocked for %s: %s", page_query.url, exc)
                return
            except FetchError as exc:
                self.stats.http_errors += 1
                self.stats.search_http_errors += 1
                self.stats.record_error(
                    stage="search", kind="http", error=exc, url=page_query.url, query_key=query.key
                )
                logger.warning("search fetch failed for %s: %s", page_query.url, exc)
                return

            self._ensure_active()
            status = int(getattr(response, "status", 0) or 0)
            if status in {404, 410} and page > 1:
                # A missing page past the first one is how most sites signal
                # the end of pagination; it is not a source failure.
                logger.info(
                    "search returned HTTP %s past the last page for %s; stopping",
                    status,
                    page_query.url,
                )
                return
            if status >= 400:
                self.stats.http_errors += 1
                self.stats.search_http_errors += 1
                if status in {401, 403}:
                    self.stats.blocked_requests += 1
                self.stats.record_error(
                    stage="search",
                    kind="blocked" if status in {401, 403} else "http",
                    error=f"HTTP {status}",
                    url=page_query.url,
                    query_key=query.key,
                )
                logger.warning("search returned HTTP %s for %s", status, page_query.url)
                return

            try:
                parsed = self.adapter.parse_search(_html(response), page_query)
            except ParseError as exc:
                self.stats.parse_errors += 1
                self.stats.search_parse_errors += 1
                self.stats.record_error(
                    stage="search", kind="parse", error=exc, url=page_query.url, query_key=query.key
                )
                logger.warning("search parse failed for %s: %s", page_query.url, exc)
                return

            self.stats.pages_scanned += 1
            total_pages = parsed.total_pages or page
            if page == 1:
                self.stats.pages_available += total_pages
            known_ids = (
                self.db.existing_external_ids(
                    self.options.source_id,
                    [item.external_id for item in parsed.items],
                )
                if self.options.newest_only
                else set()
            )

            batch: list[Listing] = []
            stop_for_deferral = False
            for item in parsed.items:
                if self._discovery_limit_reached():
                    break
                self._ensure_active()
                if item.external_id in known_ids:
                    self.stats.known += 1
                    self.stats.discovered += 1
                    continue
                self._discovery_count += 1
                self.stats.discovered += 1
                if not self._resolve_summary(item):
                    continue
                if self.options.mode == "discover":
                    if self.options.dry_run:
                        print(json.dumps(item.to_json_dict(), ensure_ascii=False))
                    continue

                detail = item
                if self._hydrates_details():
                    self.stats.details_attempted += 1
                    self._heartbeat()
                    fetched = self._fetch_detail(item)
                    self._ensure_active()
                    if fetched.outcome != "ok":
                        if fetched.outcome == "deferred":
                            stop_for_deferral = True
                            break
                        continue
                    assert fetched.listing is not None
                    detail = fetched.listing
                    self.stats.details_ok += 1
                else:
                    self.stats.details_skipped += 1
                if self.options.dry_run:
                    print(json.dumps(detail.to_json_dict(), ensure_ascii=False))
                else:
                    batch.append(detail)

            if batch:
                self._heartbeat()
                try:
                    counts = self.db.upsert_listings(batch)
                except Exception as exc:
                    self.stats.record_error(stage="save", kind="exception", error=exc)
                    raise
                self.stats.inserted += counts["inserted"]
                self.stats.updated += counts["updated"]
                self.stats.unchanged += counts["unchanged"]
                if self.on_saved is not None:
                    try:
                        self.on_saved(batch)
                    except Exception as exc:  # geocoding queue must not fail the scrape
                        self.stats.record_error(stage="on_saved", kind="exception", error=exc)
                        logger.exception("on_saved hook failed")

            if page == 1 or page % 10 == 0 or page >= total_pages:
                logger.info(
                    "page %s %s/%s batch=%s hydrated=%s skipped=%s known=%s failed=%s "
                    "removed=%s out_of_scope=%s inserted=%s updated=%s",
                    query.key,
                    page,
                    total_pages,
                    len(parsed.items),
                    len(batch),
                    self.stats.details_skipped,
                    self.stats.details_ok,
                    self.stats.details_failed,
                    self.stats.removed,
                    self.stats.out_of_scope,
                    self.stats.inserted,
                    self.stats.updated,
                )
            page += 1
            if stop_for_deferral:
                break

        if self.options.newest_only and not self._newest_sort_applied and total_pages > page - 1:
            self.stats.coverage_truncated += 1
            message = (
                f"incremental crawl stopped at page {page - 1} of {total_pages}: "
                "no newest sort available"
            )
            self.stats.record_error(
                stage="search",
                kind="coverage",
                error=message,
                query_key=query.key,
            )
            logger.warning("%s (%s)", message, query.key)

    def _resolve_summary(self, item: Listing) -> bool:
        match = self._resolve(item)
        if match is None:
            self._record_out_of_scope()
            return False
        item.voivodeship = match.voivodeship
        item.county = item.county or match.county
        item.city = item.city or match.city
        return True

    def _record_out_of_scope(self) -> None:
        self.stats.out_of_scope += 1
        # Kept for consumers of the original counter; it is not a detail failure.
        self.stats.skipped_region += 1

    def _hydrates_details(self) -> bool:
        config = self.source_config
        return config is None or config.hydrate_details

    def _detail_failure(
        self,
        *,
        kind: str,
        error: object,
        url: str | None = None,
        blocked: bool = False,
    ) -> _DetailResult:
        self.stats.details_failed += 1
        if blocked:
            self.stats.blocked_requests += 1
            self.stats.details_denied += 1
        self.stats.record_error(stage="detail", kind=kind, error=error, url=url)
        return _DetailResult("blocked" if blocked else "failed")

    def _fetch_detail(self, summary: Listing) -> _DetailResult:
        url = summary.url
        resolver = getattr(self.adapter, "detail_url", None)
        if callable(resolver):
            try:
                url = resolver(summary)
            except Exception as exc:
                return self._detail_failure(kind="exception", error=exc, url=url)
        try:
            response = self.client.get(url)
        except RobotsDenied as exc:
            self.stats.skipped_robots += 1
            self.stats.details_denied += 1
            self.stats.record_error(stage="detail", kind="robots", error=exc, url=url)
            logger.warning("robots.txt disallows detail %s", url)
            return _DetailResult("robots")
        except CrawlDeferred as exc:
            self.stats.deferred += 1
            self.stats.record_error(stage="detail", kind="deferred", error=exc, url=url)
            logger.info(
                "deferring detail %s until the robots crawl delay elapses (%.0fs left)",
                url,
                exc.remaining,
            )
            return _DetailResult("deferred")
        except HttpBlocked as exc:
            self.stats.http_errors += 1
            logger.warning("detail blocked for %s: %s", url, exc)
            return self._detail_failure(kind="blocked", error=exc, url=url, blocked=True)
        except FetchError as exc:
            self.stats.http_errors += 1
            logger.warning("detail fetch failed for %s: %s", url, exc)
            return self._detail_failure(kind="http", error=exc, url=url)

        status = int(getattr(response, "status", 0) or 0)
        if status in {404, 410}:
            self.stats.removed += 1
            logger.info("detail removed for %s (HTTP %s)", url, status)
            return _DetailResult("removed")
        if status >= 400:
            self.stats.http_errors += 1
            blocked = status in {401, 403}
            logger.warning("detail returned HTTP %s for %s", status, url)
            return self._detail_failure(
                kind="blocked" if blocked else "http",
                error=f"HTTP {status}",
                url=url,
                blocked=blocked,
            )

        try:
            detail = self.adapter.parse_detail(_html(response), summary)
        except ParseError as exc:
            self.stats.parse_errors += 1
            logger.warning("detail parse failed for %s: %s", url, exc)
            return self._detail_failure(kind="parse", error=exc, url=url)
        except Exception as exc:
            logger.warning("detail parser failed for %s: %s", url, exc)
            return self._detail_failure(kind="exception", error=exc, url=url)

        match = self._resolve(detail)
        if match is None:
            self._record_out_of_scope()
            return _DetailResult("out_of_scope")

        detail.voivodeship = match.voivodeship
        return _DetailResult("ok", detail)

    def _resolve(self, listing: Listing) -> RegionMatch | None:
        match = self.regions.resolve(
            province=listing.voivodeship,
            county=listing.county,
            city=listing.city,
            lat=listing.lat,
            lng=listing.lng,
        )
        if match is None:
            return None
        if match.voivodeship not in self.options.regions:
            return None
        return match


def _html(response: Any) -> str:
    headers = getattr(response, "headers", {}) or {}
    content_type = str(headers.get("content-type", "")).lower()
    if "json" in content_type:
        body = getattr(response, "body", b"")
        if isinstance(body, bytes):
            return body.decode(getattr(response, "encoding", None) or "utf-8", "replace")
    html = getattr(response, "html_content", None)
    if isinstance(html, str):
        return html

    body = getattr(response, "body", b"")
    if isinstance(body, bytes):
        encoding = getattr(response, "encoding", None) or "utf-8"
        return body.decode(encoding, errors="replace")
    return str(body)
