"""SQLite cache, refresh queue and plan watermarks for parcel enrichment."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from plaszczaki_scraper.robots import default_cache_dir

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    fetched_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS job (
    listing_id INTEGER PRIMARY KEY,
    due_at INTEGER NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    force_plans INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS job_due_idx ON job (due_at);

CREATE TABLE IF NOT EXISTS watermark (
    terc TEXT NOT NULL,
    plans_group TEXT NOT NULL,
    last_publish_date TEXT,
    last_total INTEGER,
    checked_at INTEGER NOT NULL,
    last_error TEXT,
    PRIMARY KEY (terc, plans_group)
);

CREATE TABLE IF NOT EXISTS observation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    listing_id INTEGER NOT NULL,
    parcel_id TEXT,
    observed_at INTEGER NOT NULL,
    change_kind TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS observation_listing_idx ON observation (listing_id, observed_at);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

MAX_ATTEMPTS = 6
RETRY_BASE_SECONDS = 60 * 60
RETRY_MAX_SECONDS = 7 * 24 * 60 * 60


@dataclass(frozen=True, slots=True)
class DueJob:
    listing_id: int
    force_plans: bool
    attempts: int


@dataclass(frozen=True, slots=True)
class Watermark:
    terc: str
    last_publish_date: str | None
    last_total: int | None
    checked_at: int
    last_error: str | None


def default_parcel_db_path() -> Path:
    return default_cache_dir() / "parcel.db"


def _now_ms() -> int:
    return int(time.time() * 1000)


class ParcelStore:
    """Cache and work queue stored beside the geocode cache."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_parcel_db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(_SCHEMA)
        self._migrate()

    def _migrate(self) -> None:
        columns = {
            str(row["name"]) for row in self.conn.execute("PRAGMA table_info(job)").fetchall()
        }
        if "force_mpzp" in columns and "force_plans" not in columns:
            with self.conn:
                self.conn.execute("ALTER TABLE job RENAME COLUMN force_mpzp TO force_plans")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> ParcelStore:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- response cache ----------------------------------------------------

    def cache_get(self, key: str, *, now: int | None = None) -> Any | None:
        current = _now_ms() if now is None else now
        row = self.conn.execute(
            "SELECT payload, expires_at FROM cache WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None or int(row["expires_at"]) <= current:
            return None
        try:
            return json.loads(row["payload"])
        except json.JSONDecodeError:
            return None

    def cache_set(
        self, key: str, payload: Any, ttl_seconds: int, *, now: int | None = None
    ) -> None:
        current = _now_ms() if now is None else now
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO cache (key, payload, fetched_at, expires_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    payload = excluded.payload,
                    fetched_at = excluded.fetched_at,
                    expires_at = excluded.expires_at
                """,
                (
                    key,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    current,
                    current + max(0, ttl_seconds) * 1000,
                ),
            )

    def cache_delete(self, key: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM cache WHERE key = ?", (key,))

    def prune_cache(self, *, now: int | None = None) -> int:
        current = _now_ms() if now is None else now
        with self.conn:
            cursor = self.conn.execute("DELETE FROM cache WHERE expires_at <= ?", (current,))
        return cursor.rowcount

    # -- refresh queue -----------------------------------------------------

    def sync_jobs(self, listing_ids: Iterable[int], *, now: int | None = None) -> int:
        current = _now_ms() if now is None else now
        ids = list(listing_ids)
        if not ids:
            return 0
        inserted = 0
        with self.conn:
            for listing_id in ids:
                cursor = self.conn.execute(
                    "INSERT OR IGNORE INTO job (listing_id, due_at) VALUES (?, ?)",
                    (listing_id, current),
                )
                inserted += cursor.rowcount
        return inserted

    def due_jobs(self, limit: int, *, now: int | None = None) -> list[DueJob]:
        current = _now_ms() if now is None else now
        rows = self.conn.execute(
            """
            SELECT listing_id, force_plans, attempts
            FROM job
            WHERE due_at <= ?
            ORDER BY due_at, listing_id
            LIMIT ?
            """,
            (current, max(0, limit)),
        ).fetchall()
        return [
            DueJob(
                listing_id=int(row["listing_id"]),
                force_plans=bool(row["force_plans"]),
                attempts=int(row["attempts"]),
            )
            for row in rows
        ]

    def schedule(
        self,
        listing_id: int,
        due_at: int,
        *,
        force_plans: bool = False,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO job (listing_id, due_at, force_plans, attempts)
                VALUES (?, ?, ?, 0)
                ON CONFLICT(listing_id) DO UPDATE SET
                    due_at = excluded.due_at,
                    force_plans = max(job.force_plans, excluded.force_plans)
                """,
                (listing_id, due_at, 1 if force_plans else 0),
            )

    def mark_done(self, listing_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM job WHERE listing_id = ?", (listing_id,))

    def mark_failed(self, listing_id: int, error: str, *, now: int | None = None) -> None:
        current = _now_ms() if now is None else now
        row = self.conn.execute(
            "SELECT attempts FROM job WHERE listing_id = ?",
            (listing_id,),
        ).fetchone()
        attempts = int(row["attempts"]) + 1 if row is not None else 1
        delay = min(RETRY_MAX_SECONDS, RETRY_BASE_SECONDS * (2 ** min(attempts - 1, 6)))
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO job (listing_id, due_at, attempts, last_error, force_plans)
                VALUES (?, ?, ?, ?, 0)
                ON CONFLICT(listing_id) DO UPDATE SET
                    due_at = excluded.due_at,
                    attempts = excluded.attempts,
                    last_error = excluded.last_error,
                    force_plans = 0
                """,
                (listing_id, current + delay * 1000, attempts, error[:500]),
            )

    def job_stats(self, *, now: int | None = None) -> dict[str, int]:
        current = _now_ms() if now is None else now
        row = self.conn.execute(
            """
            SELECT
                count(*) AS total,
                sum(CASE WHEN due_at <= ? THEN 1 ELSE 0 END) AS due,
                sum(CASE WHEN force_plans = 1 THEN 1 ELSE 0 END) AS forced
            FROM job
            """,
            (current,),
        ).fetchone()
        return {
            "total": int(row["total"] or 0),
            "due": int(row["due"] or 0),
            "forced": int(row["forced"] or 0),
        }

    # -- gmina watermarks --------------------------------------------------

    def watermark_get(self, terc: str, plans_group: str) -> Watermark | None:
        row = self.conn.execute(
            "SELECT * FROM watermark WHERE terc = ? AND plans_group = ?",
            (terc, plans_group),
        ).fetchone()
        if row is None:
            return None
        return Watermark(
            terc=str(row["terc"]),
            last_publish_date=row["last_publish_date"],
            last_total=None if row["last_total"] is None else int(row["last_total"]),
            checked_at=int(row["checked_at"]),
            last_error=row["last_error"],
        )

    def watermark_set(
        self,
        terc: str,
        plans_group: str,
        *,
        last_publish_date: str | None,
        last_total: int | None,
        error: str | None = None,
        now: int | None = None,
    ) -> None:
        current = _now_ms() if now is None else now
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO watermark
                    (terc, plans_group, last_publish_date, last_total, checked_at, last_error)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(terc, plans_group) DO UPDATE SET
                    last_publish_date = excluded.last_publish_date,
                    last_total = excluded.last_total,
                    checked_at = excluded.checked_at,
                    last_error = excluded.last_error
                """,
                (terc, plans_group, last_publish_date, last_total, current, error),
            )

    # -- small key/value state ---------------------------------------------

    def meta_get_int(self, key: str, default: int = 0) -> int:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if row is None:
            return default
        try:
            return int(row["value"])
        except TypeError, ValueError:
            return default

    def meta_set_int(self, key: str, value: int) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO meta (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, str(value)),
            )

    # -- observations ------------------------------------------------------

    def add_observation(
        self,
        listing_id: int,
        parcel_id: str | None,
        change_kind: str,
        payload: Any,
        *,
        now: int | None = None,
    ) -> None:
        current = _now_ms() if now is None else now
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO observation (listing_id, parcel_id, observed_at, change_kind, payload)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    listing_id,
                    parcel_id,
                    current,
                    change_kind,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True),
                ),
            )

    def recent_observations(self, listing_id: int, limit: int = 5) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT observed_at, change_kind, payload
            FROM observation
            WHERE listing_id = ?
            ORDER BY observed_at DESC
            LIMIT ?
            """,
            (listing_id, max(1, limit)),
        ).fetchall()
        return [
            {
                "observedAt": int(row["observed_at"]),
                "changeKind": str(row["change_kind"]),
                "payload": json.loads(row["payload"]),
            }
            for row in rows
        ]

    def prune_observations(self, *, older_than_days: int = 365, now: int | None = None) -> int:
        current = _now_ms() if now is None else now
        with self.conn:
            cursor = self.conn.execute(
                "DELETE FROM observation WHERE observed_at < ?",
                (current - older_than_days * 24 * 60 * 60 * 1000,),
            )
        return cursor.rowcount
