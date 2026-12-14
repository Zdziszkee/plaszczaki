from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from typing import Any, cast

import pytest

from plaszczaki_scraper import facts
from plaszczaki_scraper.config import SourceConfig, SourcesConfig, repo_root
from plaszczaki_scraper.db import (
    MINUTE_MS,
    Database,
    ScheduleConflict,
    SchemaError,
    UpsertResult,
)
from plaszczaki_scraper.geodata import GeoContext
from plaszczaki_scraper.models import Listing


def _migration_sql() -> str:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    assert migrations, "Drizzle listing migrations are missing"
    return "\n".join(migration.read_text(encoding="utf-8") for migration in migrations)


def _ensure_integrity_schema(connection: sqlite3.Connection) -> None:
    """Let these tests run before and after the web-owned integrity migration."""
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS source_catalog (
            id TEXT PRIMARY KEY NOT NULL,
            label TEXT NOT NULL,
            homepage_url TEXT NOT NULL,
            adapter TEXT,
            kind TEXT NOT NULL,
            tier INTEGER NOT NULL,
            catalog_status TEXT NOT NULL,
            config_enabled INTEGER NOT NULL DEFAULT 0,
            config_refresh_minutes INTEGER,
            incremental INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            blocker TEXT NOT NULL DEFAULT '',
            last_verified TEXT NOT NULL DEFAULT '',
            recheck_days INTEGER NOT NULL,
            config_hash TEXT NOT NULL DEFAULT '',
            config_synced_at INTEGER NOT NULL,
            catalog_present INTEGER NOT NULL DEFAULT 1,
            period_minutes_override INTEGER,
            next_run_at_override INTEGER,
            schedule_version INTEGER NOT NULL DEFAULT 1,
            schedule_updated_at INTEGER NOT NULL DEFAULT 0,
            schedule_updated_by_user_id TEXT REFERENCES user(id)
        );
        CREATE TABLE IF NOT EXISTS source_schedule (
            source_id TEXT NOT NULL REFERENCES source_catalog(id),
            mode TEXT NOT NULL,
            next_run_at INTEGER NOT NULL,
            is_override INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (source_id, mode)
        );
        CREATE TABLE IF NOT EXISTS source_schedule_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
            source_id TEXT NOT NULL REFERENCES source_catalog(id),
            actor_user_id TEXT NOT NULL REFERENCES user(id),
            actor_email_snapshot TEXT NOT NULL,
            action TEXT NOT NULL,
            before_json TEXT NOT NULL,
            after_json TEXT NOT NULL,
            reason TEXT NOT NULL,
            request_id TEXT NOT NULL,
            created_at INTEGER NOT NULL DEFAULT 0
        );
        """
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(scraper_run)").fetchall()}
    for name, declaration in (
        ("lane", "text"),
        ("region_ids", "text"),
        ("offer_types", "text"),
        ("worker_id", "text"),
        ("heartbeat_at", "integer"),
    ):
        if name not in columns:
            connection.execute(f"ALTER TABLE scraper_run ADD COLUMN {name} {declaration}")


def _database(tmp_path: Path) -> Database:
    path = tmp_path / "test.db"
    connection = sqlite3.connect(path)
    connection.executescript(_migration_sql())
    _ensure_integrity_schema(connection)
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


def _seed_user(db: Database, user_id: str = "user-1") -> None:
    db.conn.execute(
        "INSERT INTO user (id, name, email) VALUES (?, ?, ?)",
        (user_id, "Test User", f"{user_id}@example.test"),
    )
    db.conn.commit()


def _run_status(db: Database, run_id: int) -> str:
    row = db.get_run(run_id)
    assert row is not None
    return str(row["status"])


def _schedule_next_run(db: Database, source_id: str, mode: str = "incremental") -> int:
    row = db.get_source_schedule(source_id, mode)
    assert row is not None
    return int(row["next_run_at"])


def _source(source_id: str = "otodom", *, refresh_minutes: int = 30) -> SourceConfig:
    return SourceConfig(
        id=source_id,
        label=source_id.title(),
        kind="portal",
        tier=1,
        status="implemented",
        enabled=True,
        urls=(f"https://{source_id}.example",),
        adapter="fake",
        incremental=True,
        refresh_minutes=refresh_minutes,
    )


def _listing(*, price: int | None = 500_000, external_id: str = "123") -> Listing:
    return Listing(
        source_id="otodom",
        external_id=external_id,
        url=f"https://example.test/{external_id}",
        title="Test flat",
        offer_type="sale",
        property_type="flat",
        price_pln=price,
        area_m2=50.0,
        rooms=2,
        voivodeship="malopolskie",
        city="Kraków",
        lat=50.06,
        lng=19.94,
    )


def test_schema_and_upsert_round_trip(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.verify_schema()
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )

        assert db.upsert_listing(_listing()) is UpsertResult.INSERTED
        assert db.count_listings("otodom") == 1
        row = db.conn.execute("SELECT first_seen_at FROM listing").fetchone()
        first_seen = row["first_seen_at"] if row is not None else None
        assert first_seen is not None

        assert db.upsert_listing(_listing()) is UpsertResult.UNCHANGED
        row = db.conn.execute("SELECT first_seen_at FROM listing").fetchone()
        assert row is not None
        assert row["first_seen_at"] == first_seen

        updated = _listing(price=480_000)
        assert db.upsert_listing(updated) is UpsertResult.UPDATED
        snapshots = db.conn.execute("SELECT * FROM listing_snapshot").fetchall()
        assert len(snapshots) == 1
        # The snapshot keeps the previous observation; listing holds the new price.
        assert snapshots[0]["price_pln"] == 500_000
        assert "price_pln" in snapshots[0]["changed"]
        current = db.conn.execute("SELECT price_pln FROM listing").fetchone()
        assert current is not None
        assert current["price_pln"] == 480_000
        listing_id = int(snapshots[0]["listing_id"])
        stats = db.price_history_stats()[listing_id]
        assert stats["peak"] == 500_000
        assert stats["drops"] == 1
        assert stats["last"] == 480_000

        # A change that is not a price change writes no snapshot.
        renamed = replace(updated, title="Renamed flat")
        assert db.upsert_listing(renamed) is UpsertResult.UPDATED
        snapshots = db.conn.execute("SELECT * FROM listing_snapshot").fetchall()
        assert len(snapshots) == 1


def test_price_snapshot_skips_missing_old_price(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        assert db.upsert_listing(_listing(price=None)) is UpsertResult.INSERTED
        assert db.upsert_listing(_listing(price=500_000)) is UpsertResult.UPDATED
        snapshots = db.conn.execute("SELECT * FROM listing_snapshot").fetchall()
        assert snapshots == []


def test_batch_upsert(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        counts = db.upsert_listings(
            [_listing(external_id="1"), _listing(external_id="2")],
        )
        assert counts == {"inserted": 2, "updated": 0, "unchanged": 0}
        assert db.count_listings("otodom") == 2

        counts = db.upsert_listings(
            [_listing(external_id="1"), _listing(external_id="3")],
        )
        assert counts == {"inserted": 1, "updated": 0, "unchanged": 1}


def test_rescrape_without_coordinates_keeps_geocoded_point(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        assert db.upsert_listing(_listing()) is UpsertResult.INSERTED

        # A later scrape of the same offer carries no coordinates.
        without_geo = _listing()
        without_geo.lat = None
        without_geo.lng = None
        db.upsert_listing(without_geo)
        row = db.conn.execute("SELECT lat, lng FROM listing").fetchone()
        assert row is not None
        assert (row["lat"], row["lng"]) == (50.06, 19.94)

        # A changed address invalidates the old point.
        moved = _listing()
        moved.lat = None
        moved.lng = None
        moved.street = "Nowa 1"
        db.upsert_listing(moved)
        row = db.conn.execute("SELECT lat, lng FROM listing").fetchone()
        assert row is not None
        assert (row["lat"], row["lng"]) == (None, None)


def test_parcel_point_candidates_select_unplaced_plots(tmp_path: Path) -> None:
    def plot(external_id: str, **overrides: Any) -> Listing:
        values: dict[str, Any] = {
            "source_id": "otodom",
            "external_id": external_id,
            "url": f"https://example.test/{external_id}",
            "title": "Działka nr 90",
            "property_type": "plot",
            "voivodeship": "malopolskie",
            "city": "Kraków",
            "lat": 50.06,
            "lng": 19.94,
        }
        values.update(overrides)
        return Listing(**values)

    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(plot("1"))
        db.conn.execute(
            "UPDATE listing SET parcel_id = ? WHERE external_id = ?",
            ("120908_2.0002.90", "1"),
        )
        db.conn.commit()
        db.upsert_listing(plot("2", geo_source="geocoded_address"))
        db.upsert_listing(plot("3", geo_source="source"))
        db.upsert_listing(plot("4", geo_source="egib_parcel"))
        db.upsert_listing(plot("5", property_type="flat", title="Mieszkanie 2 pokoje"))
        # The adapter may type an auction plot as 'other': the title still wins.
        db.upsert_listing(plot("6", property_type="other"))

        candidates = db.parcel_point_candidates(10)

    assert [row["external_id"] for row in candidates] == ["1", "2", "6"]


def test_start_run_recovers_only_stale_runs_in_the_same_scope(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path) as db:
        db.conn.execute(
            """
            INSERT INTO scraper_run (source_id, mode, started_at, status, stats)
            VALUES ('otodom', 'run', 1, 'running', '{}')
            """,
        )
        db.conn.commit()

        run_id = db.start_run(source_id="otodom", mode="run", now_ms=now)
        old = db.get_run(1)
        assert old is not None
        assert old["status"] == "interrupted"
        assert old["stats"]["interruption_reason"] == "stale run recovered by replacement worker"
        assert run_id is not None and run_id != 1


def test_run_claims_are_scoped_and_finish_is_worker_owned(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path) as db:
        sale = db.start_run(
            source_id="otodom",
            mode="incremental",
            lane="malopolskie:sale",
            region_ids=("malopolskie",),
            offer_types=("sale",),
            worker_id="worker-sale",
            deadline_at=now + 60_000,
            now_ms=now,
        )
        rent = db.start_run(
            source_id="otodom",
            mode="incremental",
            lane="malopolskie:rent",
            region_ids=("malopolskie",),
            offer_types=("rent",),
            worker_id="worker-rent",
            now_ms=now,
        )
        duplicate = db.start_run(
            source_id="otodom",
            mode="incremental",
            lane="malopolskie:sale",
            region_ids=("malopolskie",),
            offer_types=("sale",),
            worker_id="other-worker",
            now_ms=now,
        )
        assert sale is not None
        assert rent is not None
        assert duplicate is None
        assert _run_status(db, sale) == "running"
        assert _run_status(db, rent) == "running"

        assert db.heartbeat_run(run_id=sale, worker_id="wrong", now_ms=now + 1) is False
        assert (
            db.finish_run(
                run_id=sale,
                status="ok",
                stats={},
                worker_id="wrong",
            )
            is False
        )
        assert (
            db.finish_run(
                run_id=sale,
                status="ok",
                stats={"inserted": 1},
                worker_id="worker-sale",
            )
            is True
        )
        assert _run_status(db, sale) == "ok"
        assert _run_status(db, rent) == "running"


def test_recover_orphaned_runs_releases_the_claim_immediately(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    source = _source()
    with _database(tmp_path) as db:
        db.sync_source_catalog(
            SourcesConfig(defaults_rps=1.0, sources={source.id: source}), now_ms=now
        )
        db.ensure_scraper_source_state("otodom", now_ms=now)
        assert db.claim_scraper_source("otodom", now_ms=now) is not None
        claimed = db.get_scraper_source_state("otodom")
        assert claimed is not None and claimed["next_run_at"] > now

        orphan = db.start_run(
            source_id="otodom",
            mode="incremental:sale:malopolskie",
            lane="malopolskie:sale",
            region_ids=("malopolskie",),
            offer_types=("sale",),
            worker_id="dead-worker",
            now_ms=now,
        )
        assert orphan is not None

        assert db.recover_orphaned_runs(now_ms=now + 60_000) == [orphan]
        assert _run_status(db, orphan) == "interrupted"
        recovered = db.get_scraper_source_state("otodom")
        assert recovered is not None
        # The killed cycle never finished, so the source is due again at once.
        assert recovered["next_run_at"] == now + 60_000

        # A concurrent full pass uses a different lock, so its runs survive.
        full = db.start_run(
            source_id="otodom",
            mode="run",
            worker_id="full-worker",
            now_ms=now + 2 * MINUTE_MS,
        )
        assert full is not None
        assert db.recover_orphaned_runs(now_ms=now + 3 * MINUTE_MS) == []
        assert _run_status(db, full) == "running"


def test_touch_scraper_worker_only_refreshes_the_heartbeat(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path) as db:
        db.upsert_scraper_worker(
            kind="cycle",
            status="running",
            started_at=now,
            worker_id="cycle-1",
            now_ms=now,
        )
        assert db.touch_scraper_worker(kind="cycle", worker_id="cycle-1", now_ms=now + 1_000)
        row = db.conn.execute("SELECT * FROM scraper_worker WHERE kind = 'cycle'").fetchone()
        assert row["heartbeat_at"] == now + 1_000
        assert row["started_at"] == now
        assert row["finished_at"] is None
        assert not db.touch_scraper_worker(kind="cycle", worker_id="other", now_ms=now + 2_000)


def test_recovery_uses_deadlines_without_interrupting_fresh_workers(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path) as db:
        expired = db.start_run(
            source_id="expired",
            mode="run",
            worker_id="expired-worker",
            deadline_at=now + 100,
            now_ms=now,
        )
        fresh = db.start_run(
            source_id="fresh",
            mode="run",
            worker_id="fresh-worker",
            deadline_at=now + 60_000,
            now_ms=now,
        )
        assert expired is not None and fresh is not None

        assert db.recover_stale_runs(stale_after_ms=60_000, now_ms=now + 101) == [expired]
        assert _run_status(db, expired) == "interrupted"
        assert _run_status(db, fresh) == "running"
        assert (
            db.finish_run(
                run_id=expired,
                status="ok",
                stats={},
                worker_id="expired-worker",
            )
            is False
        )


def test_concurrent_workers_in_different_lanes_do_not_interrupt_each_other(
    tmp_path: Path,
) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path):
        pass
    path = tmp_path / "test.db"
    barrier = Barrier(2)

    def worker(lane: str) -> tuple[int | None, bool]:
        with Database(path) as db:
            barrier.wait(timeout=5)
            run_id = db.start_run(
                source_id="otodom",
                mode="incremental",
                lane=lane,
                region_ids=("malopolskie",),
                offer_types=(lane.split(":")[1],),
                worker_id=f"worker-{lane}",
                now_ms=now,
            )
            assert run_id is not None
            assert db.heartbeat_run(run_id=run_id, worker_id=f"worker-{lane}", now_ms=now + 1)
            finished = db.finish_run(
                run_id=run_id,
                status="ok",
                stats={"lane": lane},
                worker_id=f"worker-{lane}",
            )
            return run_id, finished

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ("malopolskie:sale", "malopolskie:rent")))
    assert all(finished for _, finished in results)
    with Database(path) as db:
        rows = db.conn.execute("SELECT status, worker_id FROM scraper_run ORDER BY id").fetchall()
        assert [row["status"] for row in rows] == ["ok", "ok"]
        assert {row["worker_id"] for row in rows} == {
            "worker-malopolskie:sale",
            "worker-malopolskie:rent",
        }


def test_concurrent_workers_claim_the_same_scope_only_once(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path):
        pass
    path = tmp_path / "test.db"
    barrier = Barrier(2)

    def worker(worker_id: str) -> int | None:
        with Database(path) as db:
            barrier.wait(timeout=5)
            return db.start_run(
                source_id="otodom",
                mode="incremental",
                lane="malopolskie:sale",
                region_ids=("malopolskie",),
                offer_types=("sale",),
                worker_id=worker_id,
                now_ms=now,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(worker, ("worker-1", "worker-2")))
    assert sum(run_id is not None for run_id in claims) == 1
    with Database(path) as db:
        rows = db.conn.execute("SELECT status FROM scraper_run").fetchall()
        assert len(rows) == 1
        assert rows[0]["status"] == "running"


def test_sync_catalog_preserves_user_schedule_and_marks_missing_sources(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    source = _source()
    with _database(tmp_path) as db:
        db.sync_source_catalog(
            SourcesConfig(defaults_rps=1.0, sources={source.id: source}), now_ms=now
        )
        row = db.conn.execute("SELECT * FROM source_catalog WHERE id = 'otodom'").fetchone()
        assert row is not None
        assert row["config_hash"]
        assert row["catalog_present"] == 1
        assert db.due_source_ids(now_ms=now) == ["otodom"]
        _seed_user(db)

        changed = db.set_source_schedule(
            "otodom",
            next_run_at=now + 5 * MINUTE_MS,
            period_minutes=15,
            actor_user_id="user-1",
            actor_email_snapshot="user@example.test",
            action="run_now",
            reason="manual check",
            request_id="request-1",
            now_ms=now,
        )
        assert changed["schedule_version"] == 2
        assert _schedule_next_run(db, "otodom") == now + 5 * MINUTE_MS

        updated_source = replace(source, label="Updated", refresh_minutes=45)
        db.sync_source_catalog([updated_source], now_ms=now + 1)
        row = db.conn.execute("SELECT * FROM source_catalog WHERE id = 'otodom'").fetchone()
        assert row is not None
        assert row["label"] == "Updated"
        assert row["config_refresh_minutes"] == 45
        assert row["period_minutes_override"] == 15
        assert row["next_run_at_override"] == now + 5 * MINUTE_MS
        assert row["schedule_version"] == 2
        assert row["schedule_updated_by_user_id"] == "user-1"

        audit = db.conn.execute("SELECT * FROM source_schedule_audit").fetchone()
        assert audit is not None
        assert audit["action"] == "run_now"
        assert audit["request_id"] == "request-1"
        assert json.loads(audit["before_json"])["schedule"] is not None
        assert json.loads(audit["after_json"])["schedule_version"] == 2

        db.sync_source_catalog([_source("other")], now_ms=now + 2)
        row = db.conn.execute(
            "SELECT catalog_present FROM source_catalog WHERE id = 'otodom'"
        ).fetchone()
        assert row is not None
        assert row["catalog_present"] == 0
        assert db.due_source_ids(now_ms=now + 2) == ["other"]

        emptied = db.sync_source_catalog([], now_ms=now + 3)
        assert emptied["pruned"] == 1
        assert db.due_source_ids(now_ms=now + 3) == []


def test_sync_catalog_reconciles_scraper_state_refresh_interval(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    source = _source(refresh_minutes=30)
    last_finished = now - 10 * MINUTE_MS
    with _database(tmp_path) as db:
        db.sync_source_catalog([source], now_ms=now)
        db.conn.execute(
            """
            UPDATE scraper_source_state
            SET recrawl_minutes = 180, last_finished_at = ?, next_run_at = ?
            WHERE source_id = 'otodom'
            """,
            (last_finished, last_finished + 180 * MINUTE_MS),
        )
        db.conn.commit()

        db.sync_source_catalog([source], now_ms=now)

        state = db.get_scraper_source_state("otodom")
        assert state is not None
        assert state["recrawl_minutes"] == 30
        assert state["next_run_at"] == last_finished + 30 * MINUTE_MS


def test_sync_catalog_reconciles_running_state_without_moving_claimed_run(
    tmp_path: Path,
) -> None:
    now = 1_700_000_000_000
    source = _source(refresh_minutes=30)
    claimed_next_run = now + 90 * MINUTE_MS
    with _database(tmp_path) as db:
        db.sync_source_catalog([source], now_ms=now)
        db.conn.execute(
            """
            UPDATE scraper_source_state
            SET recrawl_minutes = 180, next_run_at = ?
            WHERE source_id = 'otodom'
            """,
            (claimed_next_run,),
        )
        db.conn.commit()
        assert (
            db.start_run(source_id="otodom", mode="run", worker_id="worker-1", now_ms=now)
            is not None
        )

        db.sync_source_catalog([source], now_ms=now)

        state = db.get_scraper_source_state("otodom")
        assert state is not None
        assert state["recrawl_minutes"] == 30
        assert state["next_run_at"] == claimed_next_run


def test_schedule_claim_is_atomic_and_audits_optimistic_edits(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    with _database(tmp_path) as db:
        db.sync_source_catalog([_source()], now_ms=now)
        _seed_user(db)
        first = db.claim_source_schedule("otodom", worker_id="worker-1", now_ms=now)
        second = db.claim_source_schedule("otodom", worker_id="worker-2", now_ms=now)
        assert first is not None
        assert first["next_run_at"] == now + 30 * MINUTE_MS
        assert second is None
        assert db.due_source_ids(now_ms=now) == []

        db.set_source_schedule(
            "otodom",
            next_run_at=now,
            actor_user_id="user-1",
            actor_email_snapshot="user@example.test",
            reason="test",
            request_id="test-1",
            now_ms=now + 1,
        )
        with pytest.raises(ScheduleConflict):
            db.set_source_schedule(
                "otodom",
                next_run_at=now + MINUTE_MS,
                actor_user_id="user-1",
                actor_email_snapshot="user@example.test",
                reason="test",
                request_id="test-2",
                expected_version=1,
                now_ms=now + 2,
            )
        claimed = db.claim_source_schedule("otodom", worker_id="worker-3", now_ms=now + 1)
        assert claimed is not None
        assert claimed["previous_next_run_at"] == now


def test_schedule_helpers_cover_full_sources_and_forced_claims(tmp_path: Path) -> None:
    now = 1_700_000_000_000
    source = replace(_source("full"), incremental=False)
    with _database(tmp_path) as db:
        db.sync_source_catalog([source], now_ms=now)
        mode = "incremental:sale:malopolskie"
        db.ensure_source_schedules(
            "full",
            (mode, "incremental:rent:malopolskie"),
            now_ms=now,
        )
        assert db.source_schedule("full", mode) is not None
        assert db.claim_source_schedule("full", mode, now_ms=now) is not None
        assert db.claim_source_schedule("full", mode, now_ms=now) is None
        forced = db.claim_source_schedule("full", mode, force=True, now_ms=now)
        assert forced is not None
        assert forced["next_run_at"] == now + 30 * MINUTE_MS


def test_missing_schema_is_reported(tmp_path: Path) -> None:
    with (
        Database(tmp_path / "empty.db") as db,
        pytest.raises(
            SchemaError,
            match="bun run db:migrate",
        ),
    ):
        db.verify_schema()


def test_existing_external_ids(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listings(
            [_listing(external_id="1"), _listing(external_id="2")],
        )

        assert db.existing_external_ids("otodom", ["1", "2", "3"]) == {"1", "2"}
        assert db.existing_external_ids("other", ["1"]) == set()
        assert db.existing_external_ids("otodom", []) == set()


def test_iter_listings_missing_geo(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        no_geo = _listing(external_id="no-geo")
        no_geo.lat = None
        no_geo.lng = None
        db.upsert_listings([_listing(external_id="has-geo"), no_geo])

        missing = list(db.iter_listings_missing_geo())
        assert [listing.external_id for listing in missing] == ["no-geo"]


def test_canonical_keys_are_set_and_backfilled(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        for source_id in ("otodom", "gratka"):
            db.upsert_source(
                source_id=source_id,
                label=source_id,
                homepage_url=f"https://{source_id}.example",
                adapter=source_id,
            )
        db.upsert_listing(_listing(external_id="1"))
        duplicate = _listing(external_id="2")
        duplicate.source_id = "gratka"
        db.upsert_listing(duplicate)

        keys = {
            row["canonical_key"]
            for row in db.conn.execute("SELECT canonical_key FROM listing").fetchall()
        }
        assert keys == {"geo:50.0600:19.9400:50:2:sale:flat"}

        stats = db.canonical_stats()
        assert stats["rows"] == 2
        assert stats["keyed"] == 2
        assert stats["clusters"] == 1
        assert stats["duplicate_rows"] == 1

        with db.conn:
            db.conn.execute("UPDATE listing SET canonical_key = NULL")
        assert db.backfill_canonical_keys() == 2


def test_pending_fact_rows_include_older_versions(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing())
        row = db.conn.execute("SELECT id FROM listing").fetchone()
        assert row is not None
        db.update_facts([("{}", "facts-v1", 1, row["id"])])

        assert list(db.iter_fact_rows(pending_only=True)) == []
        pending = list(db.iter_fact_rows(pending_only=True, facts_version="facts-v2"))
        assert [item["id"] for item in pending] == [row["id"]]


def test_fact_writes_persist_listing_facts_only(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing())
        row = db.conn.execute("SELECT id FROM listing").fetchone()
        assert row is not None
        db.update_facts([('{"version":"facts-v1"}', "facts-v1", 20, row["id"])])
        stored = db.conn.execute(
            """
            SELECT listing_facts, listing_facts_version, listing_facts_at
            FROM listing
            """
        ).fetchone()
        assert stored is not None
        assert json.loads(stored["listing_facts"]) == {"version": "facts-v1"}
        assert stored["listing_facts_version"] == "facts-v1"
        assert stored["listing_facts_at"] == 20

        assert db.invalidate_facts([row["id"]]) == 1
        assert db.conn.execute("SELECT listing_facts_at FROM listing").fetchone()[0] is None


def test_listing_updates_invalidate_facts(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing())
        row = db.conn.execute("SELECT id FROM listing").fetchone()
        assert row is not None
        db.update_facts([("{}", "facts-v1", 20, row["id"])])
        assert db.upsert_listing(_listing(price=450_000)) is UpsertResult.UPDATED
        assert db.conn.execute("SELECT listing_facts_at FROM listing").fetchone()[0] is None


def test_extract_facts_database_supports_pending_limit_source_and_dry_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(facts.GeoContext, "load", classmethod(lambda cls: GeoContext()))
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listings([_listing(external_id="1"), _listing(external_id="2", price=450_000)])

        dry_run = facts.extract_facts_database(db, limit=1, dry_run=True)
        assert dry_run["processed"] == 1
        assert dry_run["updated"] == 0
        assert db.conn.execute("SELECT count(listing_facts) FROM listing").fetchone()[0] == 0

        first = facts.extract_facts_database(db, limit=1)
        assert first["processed"] == 1
        assert first["updated"] == 1
        rows = db.conn.execute(
            "SELECT listing_facts, listing_facts_version, listing_facts_at FROM listing ORDER BY id"
        ).fetchall()
        payload = json.loads(rows[0]["listing_facts"])
        assert payload["version"] == "facts-v1"
        assert set(payload) == {"version", "geo", "metrics", "features", "priceEvidence"}
        assert "profiles" not in payload
        assert rows[0]["listing_facts_version"] == "facts-v1"
        assert rows[0]["listing_facts_at"] is not None
        assert rows[1]["listing_facts"] is None

        pending = facts.extract_facts_database(db, pending_only=True)
        assert pending["processed"] == 1
        assert pending["updated"] == 1
        assert facts.extract_facts_database(db, pending_only=True)["processed"] == 0

        assert facts.extract_facts_database(db, source_id="other")["processed"] == 0
        assert facts.extract_facts_database(db, pending_only=False, limit=1)["processed"] == 1


def test_update_listing_geo_sets_canonical_key(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        no_geo = _listing()
        no_geo.lat = None
        no_geo.lng = None
        db.upsert_listing(no_geo)

        row = db.conn.execute("SELECT canonical_key FROM listing").fetchone()
        assert row is not None
        before = row["canonical_key"]

        assert db.update_listing_geo(
            source_id="otodom",
            external_id="123",
            lat=50.1,
            lng=19.9,
            geo_source="geocoded_address",
            canonical_key="geo:50.1000:19.9000:50:2:sale:flat",
        )

        row = db.conn.execute("SELECT canonical_key FROM listing").fetchone()
        assert row is not None
        assert row["canonical_key"] == "geo:50.1000:19.9000:50:2:sale:flat"
        assert row["canonical_key"] != before


def test_update_listing_geo_keeps_canonical_key_by_default(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        no_geo = _listing()
        no_geo.lat = None
        no_geo.lng = None
        db.upsert_listing(no_geo)
        row = db.conn.execute("SELECT canonical_key FROM listing").fetchone()
        assert row is not None
        before = row["canonical_key"]

        assert db.update_listing_geo(
            source_id="otodom",
            external_id="123",
            lat=50.1,
            lng=19.9,
            geo_source="geocoded_address",
        )

        row = db.conn.execute("SELECT canonical_key FROM listing").fetchone()
        assert row is not None
        assert row["canonical_key"] == before


class _FakeResponse:
    def __init__(
        self,
        status: int,
        *,
        html: str = "",
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status = status
        self.headers = headers or {}
        self.html_content = html
        self.body = html.encode("utf-8")
        self.encoding = "utf-8"


class _FakeClient:
    def __init__(self, responses: list[_FakeResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def get(
        self,
        url: str,
        *,
        check_robots: bool = True,
        headers: dict[str, str] | None = None,
    ) -> _FakeResponse:
        del check_robots
        self.calls.append({"url": url, "headers": headers})
        return self.responses.pop(0)


class _FakeDetailAdapter:
    def __init__(self, price: int | None) -> None:
        self.price = price
        self.calls = 0

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        del html
        self.calls += 1
        return replace(summary, price_pln=self.price)


def _stored_listing_id(db: Database, external_id: str = "123") -> int:
    row = db.conn.execute(
        "SELECT id FROM listing WHERE external_id = ?",
        (external_id,),
    ).fetchone()
    assert row is not None
    return int(row["id"])


def _listing_events(db: Database) -> list[tuple[str, int | None, int | None]]:
    rows = db.conn.execute(
        "SELECT kind, old_price_pln, new_price_pln FROM listing_event ORDER BY id",
    ).fetchall()
    return [(str(row["kind"]), row["old_price_pln"], row["new_price_pln"]) for row in rows]


def test_price_events_record_direction(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing(price=500_000))
        db.upsert_listing(_listing(price=480_000))
        db.upsert_listing(_listing(price=520_000))

        assert _listing_events(db) == [
            ("appeared", None, 500_000),
            ("price_down", 500_000, 480_000),
            ("price_up", 480_000, 520_000),
        ]
        row = db.conn.execute("SELECT last_price_change_at FROM listing").fetchone()
        assert row is not None
        assert row["last_price_change_at"] is not None


def test_recheck_miss_marks_gone_and_republish_recovers(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing(price=500_000))
        listing_id = _stored_listing_id(db)

        assert db.record_recheck_miss(listing_id, gone_after=2) == "missed"
        row = db.conn.execute("SELECT status, gone_at FROM listing").fetchone()
        assert row is not None
        assert row["status"] == "active"
        assert row["gone_at"] is None

        assert db.record_recheck_miss(listing_id, gone_after=2) == "gone"
        row = db.conn.execute("SELECT status, gone_at FROM listing").fetchone()
        assert row is not None
        assert row["status"] == "gone"
        assert row["gone_at"] is not None

        # Seeing the offer again revives it and journals the republication.
        db.upsert_listing(_listing(price=450_000))
        row = db.conn.execute("SELECT status, gone_at FROM listing").fetchone()
        assert row is not None
        assert row["status"] == "active"
        assert row["gone_at"] is None
        assert _listing_events(db) == [
            ("appeared", None, 500_000),
            ("gone", 500_000, None),
            ("republished", 500_000, 450_000),
        ]


def test_recheck_candidates_are_due_active_and_oldest_first(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        for external_id in ("1", "2", "3"):
            db.upsert_listing(_listing(external_id=external_id))
        db.mark_listing_checked(_stored_listing_id(db, "1"), at_ms=1_000)
        db.mark_listing_checked(_stored_listing_id(db, "2"), at_ms=500)
        # Rows stored before the recheck columns existed have no timestamp.
        db.conn.execute("UPDATE listing SET last_checked_at = NULL WHERE external_id = '3'")
        db.conn.commit()

        due = db.recheck_candidates("otodom", stale_before_ms=900, limit=10)
        assert [row["external_id"] for row in due] == ["3", "2"]

        gone_id = _stored_listing_id(db, "3")
        db.record_recheck_miss(gone_id, gone_after=1)
        due = db.recheck_candidates("otodom", stale_before_ms=900, limit=10)
        assert [row["external_id"] for row in due] == ["2"]


def test_recheck_source_updates_price_and_stores_etag(tmp_path: Path) -> None:
    from plaszczaki_scraper.recheck import recheck_source

    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing(price=500_000))
        listing_id = _stored_listing_id(db)
        db.mark_listing_checked(listing_id, at_ms=1)
        db.set_checkpoint(
            source_id="otodom",
            query_key="recheck:123",
            cursor=None,
            etag='"abc"',
        )

        client = _FakeClient(
            [_FakeResponse(200, html="<html/>", headers={"etag": '"def"'})],
        )
        adapter = _FakeDetailAdapter(price=480_000)
        stats = recheck_source(
            db,
            _source(),
            cast(Any, adapter),
            cast(Any, client),
            limit=10,
            now_ms=10_000,
            stale_before_ms=9_000,
        )

        assert stats["updated"] == 1
        assert adapter.calls == 1
        assert client.calls[0]["headers"] == {"If-None-Match": '"abc"'}
        row = db.conn.execute("SELECT price_pln FROM listing").fetchone()
        assert row is not None
        assert row["price_pln"] == 480_000
        checkpoint = db.get_checkpoint(source_id="otodom", query_key="recheck:123")
        assert checkpoint is not None
        assert checkpoint["etag"] == '"def"'
        assert _listing_events(db) == [
            ("appeared", None, 500_000),
            ("price_down", 500_000, 480_000),
        ]


def test_recheck_source_304_skips_parse(tmp_path: Path) -> None:
    from plaszczaki_scraper.recheck import recheck_source

    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing(price=500_000))
        db.mark_listing_checked(_stored_listing_id(db), at_ms=1)

        client = _FakeClient([_FakeResponse(304)])
        adapter = _FakeDetailAdapter(price=1)
        stats = recheck_source(
            db,
            _source(),
            cast(Any, adapter),
            cast(Any, client),
            limit=10,
            now_ms=10_000,
            stale_before_ms=9_000,
        )

        assert stats["not_modified"] == 1
        assert adapter.calls == 0
        row = db.conn.execute("SELECT price_pln FROM listing").fetchone()
        assert row is not None
        assert row["price_pln"] == 500_000


def test_recheck_source_marks_gone_after_two_misses(tmp_path: Path) -> None:
    from plaszczaki_scraper.recheck import recheck_source

    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="otodom",
            label="Otodom",
            homepage_url="https://www.otodom.pl",
            adapter="otodom",
        )
        db.upsert_listing(_listing(price=500_000))
        db.mark_listing_checked(_stored_listing_id(db), at_ms=1)

        for _ in range(2):
            stats = recheck_source(
                db,
                _source(),
                cast(Any, _FakeDetailAdapter(price=500_000)),
                cast(Any, _FakeClient([_FakeResponse(404)])),
                limit=10,
                now_ms=10_000,
                stale_before_ms=10_000,
            )
            assert stats["missing"] + stats["gone"] == 1

        row = db.conn.execute("SELECT status FROM listing").fetchone()
        assert row is not None
        assert row["status"] == "gone"
        assert [kind for kind, _, _ in _listing_events(db)] == ["appeared", "gone"]
