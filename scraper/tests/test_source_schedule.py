"""Source catalog/schedule integration tests. No network access is used."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, ClassVar, Literal

import pytest

from plaszczaki_scraper import watch
from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.config import (
    SourceConfig,
    SourcesConfig,
    load_regions_config,
    repo_root,
)
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry

NOW = 1_700_000_000_000
MINUTE_MS = 60_000


def _database(tmp_path: Path) -> Database:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    assert migrations, "Drizzle migrations are missing"
    sql = "\n".join(migration.read_text(encoding="utf-8") for migration in migrations)
    path = tmp_path / "schedule.db"
    connection = sqlite3.connect(path)
    connection.executescript(sql)
    connection.close()
    return Database(path)


def _regions() -> RegionRegistry:
    return RegionRegistry(load_regions_config())


def _source(
    source_id: str,
    *,
    incremental: bool = False,
    refresh_minutes: int = 10,
    fetch_mode: Literal["http", "stealth"] = "http",
) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        label=source_id,
        kind="portal",
        tier=1,
        status="implemented",
        enabled=True,
        urls=("https://example.test",),
        adapter="fake",
        incremental=incremental,
        refresh_minutes=refresh_minutes,
        incremental_pages=2,
        fetch_mode=fetch_mode,
    )


def _catalog(*sources: SourceConfig) -> SourcesConfig:
    return SourcesConfig(defaults_rps=1.0, sources={source.id: source for source in sources})


def _record_run(db: Database, source_id: str, started_at: int) -> None:
    db.conn.execute(
        """
        INSERT INTO scraper_run (source_id, mode, started_at, status, stats)
        VALUES (?, 'incremental', ?, 'ok', '{}')
        """,
        (source_id, started_at),
    )
    db.conn.commit()


class NoopAdapter:
    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        return []

    def with_page(self, query: Query, page: int) -> Query:
        return query.with_page(page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        raise AssertionError("no search page should be parsed")

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        raise AssertionError("no detail page should be parsed")


class RegionalAdapter:
    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        return [
            Query(
                key=f"{region}:sale",
                url=f"https://example.test/{region}",
                region=region,
                offer_type="sale",
                property_type="flat",
            )
            for region in regions
        ]


class RotatingAdapter(RegionalAdapter):
    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        return [
            Query(
                key=f"query-{index}",
                url=f"https://example.test/{index}",
                region=regions[0],
                offer_type="sale",
                property_type="flat",
            )
            for index in range(3)
        ]


class FakeClient:
    def __init__(self, **_: Any) -> None:
        pass

    def close(self) -> None:
        pass


class RecordingRunner:
    options_seen: ClassVar[list[Any]] = []

    def __init__(self, *, options: Any, **_: Any) -> None:
        self.options = options
        self.options_seen.append(options)

    def run(self) -> dict[str, Any]:
        return {"status": "ok", "deferred": 0}


def test_catalog_period_override_is_authoritative_for_full_sources(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        source = _source("full", refresh_minutes=10)
        catalog = _catalog(source)
        db.sync_source_catalog(catalog, now_ms=NOW)
        db.conn.execute("UPDATE source_catalog SET period_minutes_override = 30 WHERE id = 'full'")
        db.conn.commit()
        _record_run(db, source.id, NOW - 20 * MINUTE_MS)

        assert watch.due_sources(catalog, db, NOW) == []
        assert watch.due_sources(catalog, db, NOW + 10 * MINUTE_MS) == [source]


def test_exact_next_run_overrides_drive_earliest_due_order(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        catalog = _catalog(_source("later"), _source("overdue"), _source("epoch"))
        db.sync_source_catalog(catalog, now_ms=NOW)
        for source_id, next_run_at in (
            ("later", NOW + 100),
            ("overdue", NOW - 50),
            ("epoch", 0),
        ):
            db.conn.execute(
                "UPDATE source_catalog SET next_run_at_override = ? WHERE id = ?",
                (next_run_at, source_id),
            )
        db.conn.commit()

        due = watch.due_sources(catalog, db, NOW)

        assert [source.id for source in due] == ["epoch", "overdue"]
        assert [source.id for source in watch.due_sources(catalog, db, NOW + 100)] == [
            "epoch",
            "overdue",
            "later",
        ]


def test_persisted_disablement_overrides_enabled_config(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        catalog = _catalog(_source("disabled-in-db"))
        db.sync_source_catalog(catalog, now_ms=NOW)
        db.conn.execute("UPDATE source_catalog SET config_enabled = 0 WHERE id = 'disabled-in-db'")
        db.conn.commit()

        assert watch.due_sources(catalog, db, NOW) == []


def test_source_state_pause_blocks_claims_until_expiry(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        catalog = _catalog(_source("paused", refresh_minutes=10))
        db.sync_source_catalog(catalog, now_ms=NOW)
        db.conn.execute(
            "UPDATE scraper_source_state SET paused_until = ? WHERE source_id = 'paused'",
            (NOW + 5 * MINUTE_MS,),
        )
        db.conn.commit()

        assert db.claim_scraper_source("paused", now_ms=NOW) is None
        assert db.claim_scraper_source("paused", now_ms=NOW + 4 * MINUTE_MS) is None
        claim = db.claim_scraper_source("paused", now_ms=NOW + 5 * MINUTE_MS)
        assert claim is not None
        assert claim["source_id"] == "paused"


def test_source_state_finish_schedules_from_finish_time(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        catalog = _catalog(_source("fresh", refresh_minutes=10))
        db.sync_source_catalog(catalog, now_ms=NOW)
        db.conn.execute(
            "UPDATE scraper_source_state SET recrawl_minutes = 15 WHERE source_id = 'fresh'"
        )
        db.conn.commit()
        assert db.claim_scraper_source("fresh", now_ms=NOW) is not None

        finished_at = NOW + 2 * MINUTE_MS
        db.finish_scraper_source(
            "fresh",
            status="ok",
            finished_at=finished_at,
            now_ms=finished_at,
        )
        state = db.get_scraper_source_state("fresh")

    assert state is not None
    assert state["next_run_at"] == finished_at + 15 * MINUTE_MS
    assert state["last_status"] == "ok"
    assert state["consecutive_failures"] == 0


def test_finish_run_persists_traceback(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        run_id = db.start_run(source_id="trace", mode="incremental")
        assert run_id is not None
        assert db.finish_run(
            run_id=run_id,
            status="failed",
            stats={},
            error="ValueError: boom",
            trace="Traceback (most recent call last):\nValueError: boom",
        )
        row = db.get_run(run_id)

    assert row is not None
    assert row["trace"].startswith("Traceback")
    assert row["error"] == "ValueError: boom"


def test_non_incremental_lanes_get_independent_persisted_schedules(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(watch, "build_adapter", lambda *_, **__: RegionalAdapter())
    with _database(tmp_path) as db:
        catalog = _catalog(_source("regional-full", incremental=False))
        db.sync_source_catalog(catalog, now_ms=NOW)
        lanes = watch.plan_watch_lanes(catalog, _regions())
        jobs = watch._jobs_for_lanes(catalog, db, lanes, NOW, dry_run=False)
        schedules = db.list_source_schedules(source_ids=["regional-full", "override-full"])

    assert [job.mode for job in jobs] == [
        "incremental:sale:malopolskie",
        "incremental:sale:slaskie",
    ]
    assert {schedule["mode"] for schedule in schedules} == {job.mode for job in jobs}


def test_ensure_source_schedules_plans_full_lanes_and_removes_bogus_generic_rows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(watch, "build_adapter", lambda *_, **__: RegionalAdapter())
    with _database(tmp_path) as db:
        catalog = _catalog(
            _source("regional-full", incremental=False),
            _source("regional-incremental", incremental=True),
            _source("override-full", incremental=False),
        )
        db.sync_source_catalog(catalog, now_ms=NOW)
        db.conn.execute(
            "DELETE FROM source_schedule WHERE source_id IN ('regional-full', 'override-full')"
        )
        db.conn.execute(
            """
            INSERT INTO source_schedule
                (source_id, mode, next_run_at, is_override, updated_at)
            VALUES ('regional-full', 'incremental', ?, 0, ?)
            """,
            (NOW, NOW),
        )
        db.conn.execute(
            """
            INSERT INTO source_schedule
                (source_id, mode, next_run_at, is_override, updated_at)
            VALUES ('override-full', 'incremental', ?, 1, ?)
            """,
            (NOW, NOW),
        )
        db.conn.commit()

        jobs = watch.ensure_source_schedules(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
        )
        schedules = {
            source_id: {
                row["mode"]: row for row in db.list_source_schedules(source_ids=[source_id])
            }
            for source_id in ("regional-full", "regional-incremental", "override-full")
        }

    assert len(jobs) == 6
    assert set(schedules["regional-full"]) == {
        "incremental:sale:malopolskie",
        "incremental:sale:slaskie",
    }
    assert set(schedules["regional-incremental"]) == {
        "incremental",
        "incremental:sale:malopolskie",
        "incremental:sale:slaskie",
    }
    assert set(schedules["override-full"]) == {
        "incremental",
        "incremental:sale:malopolskie",
        "incremental:sale:slaskie",
    }
    assert schedules["override-full"]["incremental"]["is_override"] == 1


def test_query_rotation_is_persisted_and_passed_to_runner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(watch, "build_adapter", lambda *_, **__: RotatingAdapter())
    monkeypatch.setattr(watch, "HttpClient", FakeClient)
    monkeypatch.setattr(watch, "Runner", RecordingRunner)
    monkeypatch.setattr(watch, "extract_facts_database", lambda *_, **__: {"processed": 0})
    RecordingRunner.options_seen.clear()

    with _database(tmp_path) as db:
        catalog = _catalog(_source("rotating-full", incremental=False))
        db.sync_source_catalog(catalog, now_ms=NOW)
        checkpoint_key = "watch:incremental:query-offset"
        db.set_checkpoint(source_id="rotating-full", query_key=checkpoint_key, cursor="1")

        first = watch.run_watch_once(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
            limit=1,
            lock_path=tmp_path / "watch.lock",
        )
        checkpoint = db.get_checkpoint(source_id="rotating-full", query_key=checkpoint_key)
        assert checkpoint is not None
        assert checkpoint["cursor"] == "2"

        watch.run_watch_once(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
            force=True,
            limit=1,
            lock_path=tmp_path / "watch.lock",
        )
        checkpoint = db.get_checkpoint(source_id="rotating-full", query_key=checkpoint_key)
        assert checkpoint is not None
        assert checkpoint["cursor"] == "0"

    assert first["results"][0]["query_count"] == 3
    assert [options.query_offset for options in RecordingRunner.options_seen] == [1, 2]
    assert all(options.newest_only for options in RecordingRunner.options_seen)
    assert all(options.deadline_at is not None for options in RecordingRunner.options_seen)


def test_invocation_deadline_skips_jobs_that_cannot_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[str] = []

    def fake_build(source: SourceConfig, *, regions: RegionRegistry) -> NoopAdapter:
        built.append(source.id)
        return NoopAdapter()

    monkeypatch.setattr(watch, "build_adapter", fake_build)
    monkeypatch.setattr(watch, "HttpClient", FakeClient)
    monkeypatch.setattr(watch, "Runner", RecordingRunner)
    monkeypatch.setattr(watch, "extract_facts_database", lambda *_, **__: {"processed": 0})
    # Five zero readings belong to the first job (job-level deadline probes and
    # the runner deadline); the next job sees the invocation deadline pass.
    monkeypatch.setattr(watch.time, "monotonic", iter([0.0, 0.0, 0.0, 0.0, 0.0, 2.0]).__next__)

    with _database(tmp_path) as db:
        catalog = _catalog(_source("first"), _source("second"))
        db.sync_source_catalog(catalog, now_ms=NOW)
        report = watch.run_watch_once(
            db=db,
            catalog=catalog,
            regions=_regions(),
            now_ms=NOW,
            deadline_seconds=1,
            lock_path=tmp_path / "watch.lock",
        )

    assert built == ["first"]
    assert report["timed_out"] is True
    assert [result["status"] for result in report["results"]] == ["ok", "skipped"]
    assert report["results"][1]["reason"] == "deadline"


def test_plan_never_omits_zero_query_or_broken_adapters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_build(source: SourceConfig, *, regions: RegionRegistry) -> NoopAdapter:
        if source.id == "broken":
            raise ValueError("construction failed")
        return NoopAdapter()

    monkeypatch.setattr(watch, "build_adapter", fake_build)
    plan = watch.plan_watch_lanes(
        _catalog(_source("empty"), _source("broken")),
        _regions(),
    )
    by_key = {lane["key"]: lane for lane in plan}

    assert by_key["empty"]["sources"] == ["empty"]
    assert by_key["broken"]["sources"] == ["broken"]
