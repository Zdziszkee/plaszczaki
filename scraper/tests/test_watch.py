"""Tests for the watch scheduler. No network access is used."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Literal

import pytest

from plaszczaki_scraper import watch
from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.config import (
    ConfigError,
    SourceConfig,
    SourcesConfig,
    load_regions_config,
    repo_root,
)
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.models import Listing, OfferType
from plaszczaki_scraper.regions import RegionRegistry

NOW = 1_700_000_000_000
MINUTE_MS = 60_000


def _database(tmp_path: Path) -> Database:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    assert migrations, "Drizzle migrations are missing"
    sql = "\n".join(migration.read_text(encoding="utf-8") for migration in migrations)
    path = tmp_path / "watch.db"
    connection = sqlite3.connect(path)
    connection.executescript(sql)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(listing)").fetchall()}
    for name, declaration in (
        ("listing_facts", "text"),
        ("listing_facts_version", "text"),
        ("listing_facts_at", "integer"),
    ):
        if name not in columns:
            connection.execute(f"ALTER TABLE listing ADD COLUMN {name} {declaration}")
    connection.commit()
    connection.close()
    return Database(path)


def _regions() -> RegionRegistry:
    return RegionRegistry(load_regions_config())


def _source(
    source_id: str,
    *,
    enabled: bool = True,
    incremental: bool = True,
    refresh_minutes: int = 10,
    fetch_mode: Literal["http", "stealth"] = "http",
) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        label=source_id,
        kind="portal",
        tier=1,
        status="implemented",
        enabled=enabled,
        urls=("https://example.test",),
        adapter="fake",
        incremental=incremental,
        refresh_minutes=refresh_minutes,
        incremental_pages=2,
        fetch_mode=fetch_mode,
    )


def _catalog(*sources: SourceConfig) -> SourcesConfig:
    return SourcesConfig(defaults_rps=1.0, sources={source.id: source for source in sources})


def _record_run(db: Database, source_id: str, started_at: int, mode: str = "incremental") -> None:
    db.conn.execute(
        """
        INSERT INTO scraper_run (source_id, mode, started_at, status, stats)
        VALUES (?, ?, ?, 'ok', '{}')
        """,
        (source_id, mode, started_at),
    )
    db.conn.commit()


class NoopAdapter:
    """Adapter without queries: never touches the network."""

    def __init__(self, source_id: str) -> None:
        self.id = source_id
        self.calls = 0

    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        self.calls += 1
        return []

    def with_page(self, query: Query, page: int) -> Query:
        return query.with_page(page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        raise AssertionError("no search page should be parsed")

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        raise AssertionError("no detail page should be parsed")


def _patch_build(
    monkeypatch: pytest.MonkeyPatch,
    *,
    fail: frozenset[str] = frozenset(),
) -> list[str]:
    built: list[str] = []

    def fake_build(config: SourceConfig, *, regions: RegionRegistry) -> NoopAdapter:
        built.append(config.id)
        if config.id in fail:
            raise ValueError(f"adapter {config.id} is broken")
        return NoopAdapter(config.id)

    monkeypatch.setattr(watch, "build_adapter", fake_build)
    return built


def test_is_due_without_history() -> None:
    assert watch.is_due(_source("fake"), None, NOW) is True


def test_is_due_uses_poll_interval() -> None:
    source = _source("fake", refresh_minutes=10)
    interval = 10 * MINUTE_MS

    assert watch.is_due(source, NOW - interval, NOW) is True
    assert watch.is_due(source, NOW - interval + 1, NOW) is False
    # A timestamp ahead of ``now`` (clock skew) is not due.
    assert watch.is_due(source, NOW + 1, NOW) is False


def test_due_sources_includes_full_sources_and_sorts_by_due_time(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        adapters = _catalog(
            _source("zeta-due"),
            _source("alpha-due"),
            _source("beta-fresh"),
            _source("gamma-disabled", enabled=False),
            _source("delta-full", incremental=False),
            _source("epsilon-other-mode"),
        )
        _record_run(db, "alpha-due", NOW - 11 * MINUTE_MS)
        _record_run(db, "beta-fresh", NOW - MINUTE_MS)
        _record_run(db, "epsilon-other-mode", NOW, mode="run")

        due = watch.due_sources(adapters, db, NOW)

        assert [source.id for source in due] == [
            "alpha-due",
            "delta-full",
            "epsilon-other-mode",
            "zeta-due",
        ]


def test_run_watch_once_runs_due_source_then_skips(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = _patch_build(monkeypatch)
    lock = tmp_path / "watch.lock"

    with _database(tmp_path) as db:
        adapters = _catalog(_source("fake", refresh_minutes=10))
        db.sync_source_catalog(adapters, now_ms=NOW)

        first = watch.run_watch_once(
            db=db,
            catalog=adapters,
            regions=_regions(),
            now_ms=NOW,
            lock_path=lock,
        )

        assert first["sources"] == 1
        result = first["results"][0]
        assert result["source_id"] == "fake"
        assert result["mode"] == "incremental"
        assert result["status"] == "ok"
        assert result["query_count"] == 0
        assert "no queries" in result["warning"]
        assert built == ["fake"]
        assert db.count_listings("fake") == 0
        source_row = db.conn.execute("SELECT adapter FROM source WHERE id = 'fake'").fetchone()
        assert source_row is not None
        assert source_row["adapter"] == "fake"

        last = db.last_run_at("fake")
        assert last is not None

        second = watch.run_watch_once(
            db=db,
            catalog=adapters,
            regions=_regions(),
            now_ms=NOW + 9 * MINUTE_MS,
            lock_path=lock,
        )
        assert built == ["fake"]
        assert second["results"][0]["status"] == "skipped"
        assert second["results"][0]["reason"] == "not due"

        forced = watch.run_watch_once(
            db=db,
            catalog=adapters,
            regions=_regions(),
            now_ms=NOW + 9 * MINUTE_MS,
            force=True,
            lock_path=lock,
        )
        assert built == ["fake", "fake"]
        assert forced["results"][0]["status"] == "ok"

        modes = [
            row["mode"]
            for row in db.conn.execute("SELECT mode FROM scraper_run ORDER BY id").fetchall()
        ]
        assert modes == ["incremental", "incremental"]


def test_run_watch_once_dry_run_writes_no_listings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = _patch_build(monkeypatch)

    with _database(tmp_path) as db:
        adapters = _catalog(_source("fake"))
        db.sync_source_catalog(adapters, now_ms=NOW)
        report = watch.run_watch_once(
            db=db,
            catalog=adapters,
            regions=_regions(),
            dry_run=True,
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
        )

        assert built == ["fake"]
        assert report["results"][0]["status"] == "ok"
        assert db.count_listings("fake") == 0
        assert db.last_run_at("fake") is None


def test_run_watch_once_isolates_source_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = _patch_build(monkeypatch, fail=frozenset({"broken"}))

    with _database(tmp_path) as db:
        adapters = _catalog(_source("broken"), _source("fine"))
        db.sync_source_catalog(adapters, now_ms=NOW)
        report = watch.run_watch_once(
            db=db,
            catalog=adapters,
            regions=_regions(),
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
        )

        results = {item["source_id"]: item for item in report["results"]}
        assert results["broken"]["status"] == "failed"
        assert "broken" in results["broken"]["error"]
        assert results["fine"]["status"] == "ok"
        assert built == ["broken", "fine"]
        failed_run = db.conn.execute(
            "SELECT status, error FROM scraper_run WHERE source_id = 'broken'"
        ).fetchone()
        assert failed_run is not None
        assert failed_run["status"] == "failed"
        assert "adapter broken is broken" in failed_run["error"]
        assert db.last_run_at("fine") is not None


def test_run_watch_once_skips_when_lock_is_held(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = _patch_build(monkeypatch)
    lock = tmp_path / "watch.lock"

    with _database(tmp_path) as db, watch.file_lock(lock) as acquired:
        assert acquired
        report = watch.run_watch_once(
            db=db,
            catalog=_catalog(_source("fake")),
            regions=_regions(),
            now_ms=NOW,
            lock_path=lock,
        )

    assert report["results"][0]["status"] == "skipped"
    assert report["results"][0]["reason"] == "locked"
    assert built == []


def test_run_watch_once_rejects_unknown_or_unwatchable_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)

    with _database(tmp_path) as db:
        with pytest.raises(ConfigError, match="unknown sources"):
            watch.run_watch_once(
                db=db,
                catalog=_catalog(_source("fake")),
                regions=_regions(),
                sources=["nope"],
                now_ms=NOW,
                lock_path=tmp_path / "watch.lock",
            )

        with pytest.raises(ConfigError, match="not enabled adapters"):
            watch.run_watch_once(
                db=db,
                catalog=_catalog(_source("disabled", enabled=False)),
                regions=_regions(),
                sources=["disabled"],
                now_ms=NOW,
                lock_path=tmp_path / "watch.lock",
            )


def test_watch_loop_stops_after_max_cycles(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)
    sleeps: list[float] = []
    monkeypatch.setattr(watch.time, "sleep", sleeps.append)

    with _database(tmp_path) as db:
        reports = watch.watch_loop(
            db=db,
            catalog=_catalog(),
            regions=_regions(),
            interval=30,
            max_cycles=2,
            lock_path=tmp_path / "watch.lock",
        )
        empty = watch.watch_loop(
            db=db,
            catalog=_catalog(),
            regions=_regions(),
            max_cycles=0,
            lock_path=tmp_path / "watch.lock",
        )

    assert len(reports) == 2
    assert sleeps == [30]
    assert empty == []


def test_watch_loop_exits_cleanly_on_keyboard_interrupt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(watch.time, "sleep", interrupt)

    with _database(tmp_path) as db:
        reports = watch.watch_loop(
            db=db,
            catalog=_catalog(),
            regions=_regions(),
            interval=5,
            lock_path=tmp_path / "watch.lock",
        )

    assert len(reports) == 1


class LaneAdapter:
    """Queries per region so the lane planner can classify the source."""

    def __init__(self, per_region: dict[str, list[Query]]) -> None:
        self.per_region = per_region

    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        return [query for region in regions for query in self.per_region.get(region, [])]


def _lane_query(region: str, offer: OfferType, suffix: str) -> Query:
    return Query(
        key=f"{region}:{offer}:{suffix}",
        url=f"https://example.test/{suffix}",
        region=region,
        offer_type=offer,
        property_type="flat",
    )


def _lane_catalog() -> SourcesConfig:
    return _catalog(
        _source("regional"),
        _source("national"),
        _source("auction"),
        _source("stealth", fetch_mode="stealth"),
    )


def _lane_adapters() -> dict[str, LaneAdapter]:
    return {
        "regional": LaneAdapter(
            {
                "malopolskie": [
                    _lane_query("malopolskie", "sale", "mal-sale"),
                    _lane_query("malopolskie", "rent", "mal-rent"),
                ],
                "slaskie": [
                    _lane_query("slaskie", "sale", "sla-sale"),
                    _lane_query("slaskie", "rent", "sla-rent"),
                ],
            },
        ),
        "national": LaneAdapter(
            {
                "malopolskie": [_lane_query("malopolskie", "sale", "national")],
                "slaskie": [_lane_query("slaskie", "sale", "national")],
            },
        ),
        "auction": LaneAdapter(
            {
                "malopolskie": [_lane_query("malopolskie", "auction", "mal-auction")],
                "slaskie": [_lane_query("slaskie", "auction", "sla-auction")],
            },
        ),
    }


def _patch_lane_build(monkeypatch: pytest.MonkeyPatch) -> None:
    adapters = _lane_adapters()

    def fake_build(config: SourceConfig, *, regions: RegionRegistry) -> LaneAdapter:
        return adapters[config.id]

    monkeypatch.setattr(watch, "build_adapter", fake_build)


def test_watch_mode_separates_the_stealth_lane() -> None:
    mode = watch.watch_mode((), ("malopolskie", "slaskie"), "stealth")
    assert mode == "incremental:stealth:malopolskie,slaskie"
    assert mode != watch.watch_mode((), ("malopolskie", "slaskie"))


def test_plan_watch_lanes_splits_regions_types_and_national_feeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_lane_build(monkeypatch)

    plan = watch.plan_watch_lanes(_lane_catalog(), _regions())

    assert [lane["key"] for lane in plan] == [
        "malopolskie:sale",
        "slaskie:sale",
        "malopolskie:rent",
        "slaskie:rent",
        "other:malopolskie",
        "other:slaskie",
        "national",
        "stealth:malopolskie",
        "stealth:slaskie",
    ]
    by_key = {lane["key"]: lane for lane in plan}
    assert by_key["malopolskie:sale"]["sources"] == ["regional"]
    assert by_key["slaskie:sale"]["sources"] == ["regional"]
    assert by_key["malopolskie:rent"]["sources"] == ["regional"]
    assert by_key["other:malopolskie"]["sources"] == ["auction"]
    assert by_key["other:malopolskie"]["region_ids"] == ("malopolskie",)
    assert by_key["other:malopolskie"]["offer_types"] == ("lease", "auction", "other")
    assert by_key["other:slaskie"]["region_ids"] == ("slaskie",)
    assert by_key["national"]["sources"] == ["national"]
    assert by_key["national"]["offer_types"] == ()
    assert by_key["stealth:malopolskie"]["sources"] == ["stealth"]
    assert by_key["stealth:malopolskie"]["region_ids"] == ("malopolskie",)
    assert by_key["stealth:malopolskie"]["offer_types"] == ()
    assert by_key["stealth:malopolskie"]["mode_lane"] == "stealth"


def test_watch_lanes_have_independent_region_scopes_and_modes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_lane_build(monkeypatch)

    with _database(tmp_path) as db:
        lanes = watch.plan_watch_lanes(_lane_catalog(), _regions())
        jobs = watch._jobs_for_lanes(_lane_catalog(), db, lanes, NOW, dry_run=False)

    assert len(jobs) == 9
    assert [job.offer_types for job in jobs] == [
        ("sale",),
        ("sale",),
        ("rent",),
        ("rent",),
        watch.SECONDARY_OFFER_TYPES,
        watch.SECONDARY_OFFER_TYPES,
        (),
        (),
        (),
    ]
    assert [job.region_ids for job in jobs] == [
        ("malopolskie",),
        ("slaskie",),
        ("malopolskie",),
        ("slaskie",),
        ("malopolskie",),
        ("slaskie",),
        ("malopolskie", "slaskie"),
        ("malopolskie",),
        ("slaskie",),
    ]
    assert jobs[-2].mode == "incremental:stealth:malopolskie"
    assert jobs[-1].mode == "incremental:stealth:slaskie"
    assert all(job.next_due_at == NOW for job in jobs)


def test_run_watch_once_extracts_facts_only_after_all_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)
    events: list[str] = []
    original = watch.extract_facts_database

    def fake_facts(db: Database, **kwargs: Any) -> dict[str, Any]:
        events.append(f"facts:{db.count_listings()}")
        return original(db, **kwargs)

    monkeypatch.setattr(watch, "extract_facts_database", fake_facts)
    with _database(tmp_path) as db:
        report = watch.run_watch_once(
            db=db,
            catalog=_catalog(_source("first"), _source("second")),
            regions=_regions(),
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
        )

    assert report["facts"] is not None
    assert events == ["facts:0"]


def test_run_watch_lanes_extracts_facts_once_after_every_lane(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_lane_build(monkeypatch)
    events: list[str] = []

    def fake_source_cycle(jobs: list[watch.WatchJob], **_: Any) -> tuple[list[Any], bool]:
        events.extend(f"lane:{job.lane}" for job in jobs)
        return [(job, {"source_id": job.source.id, "status": "ok"}) for job in jobs], False

    def fake_facts(db: Database, **kwargs: Any) -> dict[str, Any]:
        events.append("facts")
        return {"processed": 0, "updated": 0}

    monkeypatch.setattr(watch, "_perform_source_cycle", fake_source_cycle)
    monkeypatch.setattr(watch, "extract_facts_database", fake_facts)
    with _database(tmp_path) as db:
        report = watch.run_watch_lanes(
            db=db,
            catalog=_lane_catalog(),
            regions=_regions(),
            now_ms=NOW,
        )

    assert report["lanes"] == 9
    assert events[-1] == "facts"
    assert events.count("facts") == 1
    assert all(event != "facts" for event in events[:-1])


def test_run_watch_once_parallel_writes_from_worker_connections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)
    with _database(tmp_path) as db:
        catalog = _catalog(_source("one"), _source("two"), _source("three"))
        db.sync_source_catalog(catalog, now_ms=NOW)
        report = watch.run_watch_once(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
            workers=3,
            browser_workers=1,
        )

    assert sorted(result["status"] for result in report["results"]) == ["ok", "ok", "ok"]
    assert report["timed_out"] is False


def test_cycle_recovers_orphaned_runs_and_reruns_their_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)
    with _database(tmp_path) as db:
        catalog = _catalog(_source("one"))
        db.sync_source_catalog(catalog, now_ms=NOW)
        db.ensure_scraper_source_state("one", now_ms=NOW)
        assert db.claim_scraper_source("one", now_ms=NOW) is not None
        orphan = db.start_run(
            source_id="one",
            mode="incremental:sale:malopolskie",
            lane="malopolskie:sale",
            region_ids=("malopolskie",),
            offer_types=("sale",),
            worker_id="dead-worker",
            now_ms=NOW,
        )
        assert orphan is not None
        claimed_state = db.get_scraper_source_state("one")
        assert claimed_state is not None and claimed_state["next_run_at"] > NOW

        report = watch.run_watch_lanes(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW + MINUTE_MS,
            lock_path=tmp_path / "watch.lock",
            workers=2,
        )

        stored = db.get_run(orphan)
        state = db.get_scraper_source_state("one")

    assert stored is not None and stored["status"] == "interrupted"
    assert stored["error"] == "orphaned by previous worker"
    # The killed source was due again in this very cycle, not a recrawl later.
    assert state is not None and state["next_run_at"] > NOW + MINUTE_MS
    assert report["timed_out"] is False
    statuses = [result["status"] for lane in report["passes"] for result in lane["results"]]
    assert "ok" in statuses
    assert "skipped" not in statuses


def test_stop_event_skips_lanes_and_marks_the_cycle_interrupted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_lane_build(monkeypatch)
    stop_event = threading.Event()
    stop_event.set()
    with _database(tmp_path) as db:
        catalog = _catalog(_source("one"))
        report = watch.run_watch_lanes(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
            workers=2,
            stop_event=stop_event,
        )
        worker = db.conn.execute("SELECT * FROM scraper_worker WHERE kind = 'cycle'").fetchone()

    assert report["timed_out"] is True
    results = [result for lane in report["passes"] for result in lane["results"]]
    assert results and all(result["reason"] == "termination" for result in results)
    assert worker is not None
    assert worker["status"] == "interrupted"
    assert worker["finished_at"] is not None


def test_worker_heartbeat_refreshes_a_long_running_cycle(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_scraper_worker(
            kind="cycle",
            status="running",
            started_at=NOW,
            worker_id="cycle-heartbeat",
        )
        row = db.conn.execute("SELECT * FROM scraper_worker WHERE kind = 'cycle'").fetchone()
        before = row["heartbeat_at"]
        with watch._WorkerHeartbeat(
            db.path,
            worker_id="cycle-heartbeat",
            interval=0.01,
        ):
            time.sleep(0.08)
        row = db.conn.execute("SELECT * FROM scraper_worker WHERE kind = 'cycle'").fetchone()

    assert row["heartbeat_at"] > before
    assert row["status"] == "running"
    assert row["finished_at"] is None


def test_run_watch_lanes_parallel_writes_source_state_and_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_build(monkeypatch)
    with _database(tmp_path) as db:
        catalog = _catalog(_source("one"), _source("two"), _source("three"))
        report = watch.run_watch_lanes(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
            workers=3,
            browser_workers=1,
        )
        states = db.list_scraper_source_states(source_ids=["one", "two", "three"])
        worker = db.conn.execute("SELECT * FROM scraper_worker WHERE kind = 'cycle'").fetchone()

    statuses = [result["status"] for lane in report["passes"] for result in lane["results"]]
    assert statuses.count("ok") == 3
    assert report["timed_out"] is False
    assert len(states) == 3
    assert all(state["next_run_at"] > NOW for state in states)
    assert worker is not None
    assert worker["status"] == "ok"


def _job(source: SourceConfig, lane: int) -> watch.WatchJob:
    return watch.WatchJob(
        source=source,
        mode="incremental",
        lane="test",
        lane_order=lane,
        region_ids=("malopolskie",),
        offer_types=("sale",),
        next_due_at=NOW,
        period_minutes=10,
    )


def test_parallel_workers_overlap_sources_but_serialize_same_source(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = threading.Lock()
    active: dict[str, int] = {}
    observed: list[int] = []
    max_total = 0

    def fake_perform(job: watch.WatchJob, **_: Any) -> dict[str, Any]:
        nonlocal max_total
        with lock:
            active[job.source.id] = active.get(job.source.id, 0) + 1
            assert active[job.source.id] == 1, "one job per source must run at a time"
            total = sum(active.values())
            observed.append(total)
            max_total = max(max_total, total)
        time.sleep(0.05)
        with lock:
            active[job.source.id] -= 1
        return {"source_id": job.source.id, "status": "ok"}

    monkeypatch.setattr(watch, "_perform_job", fake_perform)
    alpha = _source("alpha")
    beta = _source("beta")
    jobs = [_job(alpha, 0), _job(alpha, 1), _job(beta, 0), _job(beta, 1)]

    with _database(tmp_path) as db:
        results, timed_out = watch._run_jobs(
            jobs,
            db=db,
            catalog=_catalog(alpha, beta),
            regions=_regions(),
            force=True,
            dry_run=True,
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
            on_saved=None,
            limit=None,
            deadline_seconds=30,
            workers=2,
            browser_workers=1,
        )

    assert timed_out is False
    assert len(results) == 4
    assert max_total == 2
    assert all(result["status"] == "ok" for _, result in results)


def test_parallel_workers_cap_stealth_sources(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lock = threading.Lock()
    active = 0
    max_active = 0

    def fake_perform(job: watch.WatchJob, **_: Any) -> dict[str, Any]:
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return {"source_id": job.source.id, "status": "ok"}

    monkeypatch.setattr(watch, "_perform_job", fake_perform)
    stealth = [_source(name, fetch_mode="stealth") for name in ("one", "two")]
    jobs = [_job(source, 0) for source in stealth]

    with _database(tmp_path) as db:
        results, _ = watch._run_jobs(
            jobs,
            db=db,
            catalog=_catalog(*stealth),
            regions=_regions(),
            force=True,
            dry_run=True,
            now_ms=NOW,
            lock_path=tmp_path / "watch.lock",
            on_saved=None,
            limit=None,
            deadline_seconds=30,
            workers=2,
            browser_workers=1,
        )

    assert len(results) == 2
    assert max_active == 1
