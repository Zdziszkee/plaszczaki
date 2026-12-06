"""Runner outcome and ownership tests. All HTTP and database access is fake/local."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

import pytest

from plaszczaki_scraper.adapters.base import Adapter, Query, SearchPage
from plaszczaki_scraper.config import load_regions_config, repo_root
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.http import CrawlDeferred, HttpBlocked, HttpClient, RobotsDenied
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry
from plaszczaki_scraper.runner import (
    MAX_ERROR_SAMPLES,
    MAX_ERROR_TEXT,
    MAX_SAMPLE_TRACE,
    Runner,
    RunOptions,
    RunStats,
)


@dataclass(slots=True)
class FakeResponse:
    status: int = 200
    html_content: str = "<html></html>"
    headers: dict[str, str] = field(default_factory=dict)


class FakeClient:
    def __init__(self, outcomes: dict[str, object] | None = None) -> None:
        self.outcomes = outcomes or {}
        self.calls: list[str] = []

    def get(self, url: str, **_: Any) -> FakeResponse:
        self.calls.append(url)
        outcome = self.outcomes.get(url, FakeResponse())
        if isinstance(outcome, BaseException):
            raise outcome
        assert isinstance(outcome, FakeResponse)
        return outcome

    def post(self, url: str, body: str, **kwargs: Any) -> FakeResponse:
        return self.get(url, **kwargs)


class FakeAdapter:
    id = "fake"

    def __init__(
        self,
        *,
        query_count: int = 1,
        search_items: dict[str, list[Listing]] | None = None,
        detail_results: dict[str, Listing | BaseException] | None = None,
    ) -> None:
        self.query_list = [
            Query(
                key=f"query-{index}",
                url=f"https://example.test/search/{index}",
                region="malopolskie",
                offer_type="sale",
                property_type="flat",
            )
            for index in range(query_count)
        ]
        self.search_items = search_items or {}
        self.detail_results = detail_results or {}

    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        return list(self.query_list)

    def with_page(self, query: Query, page: int) -> Query:
        return query.with_page(page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        return SearchPage(
            items=list(self.search_items.get(query.key, [])),
            current_page=query.page,
            total_pages=1,
        )

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        result = self.detail_results.get(
            summary.external_id,
            replace(summary, description=f"detail {summary.external_id}"),
        )
        if isinstance(result, BaseException):
            raise result
        return result


def _database(tmp_path: Path) -> Database:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    assert migrations, "Drizzle migrations are missing"
    path = tmp_path / "runner.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        "\n".join(migration.read_text(encoding="utf-8") for migration in migrations)
    )
    connection.commit()
    connection.close()
    db = Database(path)
    db.upsert_source(
        source_id="fake",
        label="Fake",
        homepage_url="https://example.test",
        adapter="fake",
    )
    return db


def _listing(external_id: str, *, voivodeship: str = "malopolskie") -> Listing:
    return Listing(
        source_id="fake",
        external_id=external_id,
        url=f"https://example.test/detail/{external_id}",
        title=f"Listing {external_id}",
        offer_type="sale",
        property_type="flat",
        voivodeship=voivodeship,
        city="Kraków",
    )


def _runner(
    db: Database,
    adapter: FakeAdapter,
    client: FakeClient,
    **overrides: Any,
) -> Runner:
    options: dict[str, Any] = {
        "source_id": "fake",
        "mode": "run",
        "regions": ("malopolskie",),
        "worker_id": "runner-worker",
    }
    options.update(overrides)
    return Runner(
        options=RunOptions(**options),
        adapter=cast(Adapter, adapter),
        db=db,
        client=cast(HttpClient, client),
        regions=RegionRegistry(load_regions_config()),
    )


def _stored_run(db: Database, result: dict[str, Any]) -> dict[str, Any]:
    assert result["run_id"] is not None
    row = db.get_run(int(result["run_id"]))
    assert row is not None
    return row


def test_empty_and_successful_runs_have_distinct_persisted_statuses(tmp_path: Path) -> None:
    with _database(tmp_path) as db:
        empty_adapter = FakeAdapter()
        empty_client = FakeClient()
        empty = _runner(db, empty_adapter, empty_client).run()
        assert empty["status"] == "empty"
        assert empty["pages_scanned"] == 1
        assert _stored_run(db, empty)["status"] == "empty"

        item = _listing("ok")
        adapter = FakeAdapter(search_items={"query-0": [item]})
        client = FakeClient()
        result = _runner(db, adapter, client, worker_id="success-worker").run()
        assert result["status"] == "ok"
        assert result["details_ok"] == 1
        assert result["inserted"] == 1
        stored = _stored_run(db, result)
        assert stored["status"] == "ok"
        assert stored["worker_id"] == "success-worker"
        assert stored["heartbeat_at"] is not None


def test_single_detail_failure_does_not_degrade_the_lane(tmp_path: Path) -> None:
    items = [_listing("bad"), _listing("good")]
    adapter = FakeAdapter(search_items={"query-0": items})
    client = FakeClient({"https://example.test/detail/bad": FakeResponse(status=500)})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()

        # One transient detail fetch is recorded, but a healthy crawl stays ok.
        assert result["status"] == "ok"
        assert result["details_attempted"] == 2
        assert result["details_ok"] == 1
        assert result["details_failed"] == 1
        assert result["http_errors"] == 1
        assert result["inserted"] == 1
        assert len(result["error_samples"]) == 1
        assert result["error_samples"][0]["stage"] == "detail"
        assert _stored_run(db, result)["stats"]["details_failed"] == 1


def test_repeated_detail_failures_are_partial_with_a_reason(tmp_path: Path) -> None:
    items = [_listing("bad-1"), _listing("bad-2"), _listing("good")]
    adapter = FakeAdapter(search_items={"query-0": items})
    client = FakeClient(
        {
            "https://example.test/detail/bad-1": FakeResponse(status=500),
            "https://example.test/detail/bad-2": FakeResponse(status=500),
        }
    )
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()

        assert result["status"] == "partial"
        assert result["details_failed"] == 2
        assert result["error"] == "2/3 detail pages failed"
        assert _stored_run(db, result)["status"] == "partial"
        assert _stored_run(db, result)["error"] == "2/3 detail pages failed"


def test_top_level_adapter_failure_is_failed(tmp_path: Path) -> None:
    class BrokenAdapter(FakeAdapter):
        def queries(self, regions: tuple[str, ...]) -> list[Query]:
            raise RuntimeError("adapter exploded")

    with _database(tmp_path) as db:
        result = _runner(db, BrokenAdapter(), FakeClient()).run()
        assert result["status"] == "failed"
        assert result["pages_scanned"] == 0
        assert result["error_samples"][0]["stage"] == "run"
        stored = _stored_run(db, result)
        assert stored["status"] == "failed"
        assert stored["error"] == "RuntimeError: adapter exploded"


@pytest.mark.parametrize("denial", [RobotsDenied("no robots"), HttpBlocked("WAF")])
def test_all_denied_search_is_blocked_not_ok(tmp_path: Path, denial: Exception) -> None:
    adapter = FakeAdapter()
    client = FakeClient({"https://example.test/search/0?page=1": denial})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()
        assert result["status"] == "blocked"
        assert result["pages_scanned"] == 0
        assert _stored_run(db, result)["status"] == "blocked"


@pytest.mark.parametrize("denial", [RobotsDenied("no robots"), HttpBlocked("WAF")])
def test_all_denied_details_are_blocked_not_ok(tmp_path: Path, denial: Exception) -> None:
    item = _listing("denied")
    adapter = FakeAdapter(search_items={"query-0": [item]})
    client = FakeClient({item.url: denial})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()
        assert result["status"] == "blocked"
        assert result["details_attempted"] == 1
        assert result["details_denied"] == 1
        assert result["details_ok"] == 0
        assert _stored_run(db, result)["status"] == "blocked"


def test_mixed_denial_and_success_is_partial(tmp_path: Path) -> None:
    items = [_listing("denied"), _listing("allowed")]
    adapter = FakeAdapter(search_items={"query-0": items})
    client = FakeClient({items[0].url: RobotsDenied("no robots")})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()
        assert result["status"] == "partial"
        assert result["skipped_robots"] == 1
        assert result["details_ok"] == 1
        assert result["details_failed"] == 0


def test_removed_and_out_of_scope_are_separate_from_failures(tmp_path: Path) -> None:
    removed = _listing("removed")
    summary_outside = _listing("summary-outside", voivodeship="opolskie")
    detail_outside = _listing("detail-outside")
    good = _listing("good")
    adapter = FakeAdapter(
        search_items={"query-0": [removed, summary_outside, detail_outside, good]},
        detail_results={"detail-outside": replace(detail_outside, voivodeship="opolskie")},
    )
    client = FakeClient({removed.url: FakeResponse(status=404)})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()
        assert result["status"] == "ok"
        assert result["removed"] == 1
        assert result["out_of_scope"] == 2
        assert result["details_attempted"] == 3
        assert result["details_failed"] == 0
        assert result["http_errors"] == 0
        assert result["inserted"] == 1


@pytest.mark.parametrize("stage", ["search", "detail"])
def test_crawl_deferral_is_deferred_not_a_detail_failure(tmp_path: Path, stage: str) -> None:
    item = _listing("deferred")
    adapter = FakeAdapter(search_items={"query-0": [item]})
    url = "https://example.test/search/0?page=1" if stage == "search" else item.url
    client = FakeClient({url: CrawlDeferred(url, 30.0)})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()
        assert result["status"] == "deferred"
        assert result["deferred"] == 1
        assert result["details_failed"] == 0
        assert _stored_run(db, result)["status"] == "deferred"


def test_expired_deadline_interrupts_before_network_and_persists_scope(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient()
    with _database(tmp_path) as db:
        result = _runner(
            db,
            adapter,
            client,
            lane="malopolskie:sale",
            offer_types=("sale",),
            deadline_at=int(time.time() * 1000) - 1,
            query_offset=2,
        ).run()
        assert result["status"] == "interrupted"
        assert client.calls == []
        stored = _stored_run(db, result)
        assert stored["status"] == "interrupted"
        assert stored["lane"] == "malopolskie:sale"
        assert json.loads(stored["region_ids"]) == ["malopolskie"]
        assert json.loads(stored["offer_types"]) == ["sale"]
        assert stored["stats"]["deadline_at"] == result["deadline_at"]
        assert stored["stats"]["query_offset"] == 2


def test_keyboard_interrupt_finishes_the_owned_run_as_interrupted(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient({"https://example.test/search/0?page=1": KeyboardInterrupt()})
    with _database(tmp_path) as db:
        runner = _runner(db, adapter, client)
        with pytest.raises(KeyboardInterrupt):
            runner.run()
        row = db.conn.execute(
            "SELECT * FROM scraper_run WHERE worker_id = 'runner-worker'"
        ).fetchone()
        assert row is not None
        assert row["status"] == "interrupted"
        assert row["worker_id"] == "runner-worker"


def test_query_offset_rotates_the_first_query(tmp_path: Path) -> None:
    item = _listing("rotated")
    adapter = FakeAdapter(query_count=3, search_items={"query-1": [item]})
    client = FakeClient()
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client, query_offset=1, limit=1).run()
        assert result["status"] == "ok"
        assert client.calls[0] == "https://example.test/search/1?page=1"
        assert _stored_run(db, result)["stats"]["query_offset"] == 1


def test_error_samples_are_bounded_structured_and_persisted(tmp_path: Path) -> None:
    items = [_listing(f"bad-{index}") for index in range(MAX_ERROR_SAMPLES + 5)]
    adapter = FakeAdapter(search_items={"query-0": items})
    client = FakeClient({item.url: FakeResponse(status=500) for item in items})
    with _database(tmp_path) as db:
        result = _runner(db, adapter, client).run()
        assert result["status"] == "partial"
        assert result["details_failed"] == len(items)
        assert len(result["error_samples"]) == MAX_ERROR_SAMPLES
        assert result["error_samples_dropped"] == 5
        assert all(
            {"stage", "kind", "error", "count"} <= set(sample)
            and set(sample) <= {"stage", "kind", "error", "url", "query_key", "count", "trace"}
            and len(sample["error"]) <= MAX_ERROR_TEXT
            for sample in result["error_samples"]
        )
        stored_stats = _stored_run(db, result)["stats"]
        assert len(stored_stats["error_samples"]) == MAX_ERROR_SAMPLES
        assert stored_stats["error_samples_dropped"] == 5


def test_error_samples_dedupe_and_capture_exception_trace() -> None:
    stats = RunStats()
    try:
        raise ValueError("boom")
    except ValueError as exc:
        stats.record_error(
            stage="detail",
            kind="exception",
            error=exc,
            url="https://example.test/listing/1",
        )
        stats.record_error(
            stage="detail",
            kind="exception",
            error=exc,
            url="https://example.test/listing/1",
        )
    stats.record_error(
        stage="detail",
        kind="http",
        error="HTTP 500",
        url="https://example.test/listing/1",
    )

    assert len(stats.error_samples) == 2
    deduped = stats.error_samples[0]
    assert deduped["count"] == 2
    assert "ValueError: boom" in deduped["trace"]
    assert len(deduped["trace"]) <= MAX_SAMPLE_TRACE
    assert "trace" not in stats.error_samples[1]


def test_runner_defers_an_already_claimed_exact_scope(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient()
    with _database(tmp_path) as db:
        existing = db.start_run(
            source_id="fake",
            mode="run",
            lane="malopolskie:sale",
            region_ids=("malopolskie",),
            offer_types=("sale",),
            worker_id="existing-worker",
        )
        assert existing is not None
        result = _runner(
            db,
            adapter,
            client,
            lane="malopolskie:sale",
            offer_types=("sale",),
            worker_id="new-worker",
        ).run()
        assert result["status"] == "deferred"
        assert result["reason"] == "run scope already active"
        assert result["run_id"] is None
        assert client.calls == []
        stored = db.get_run(existing)
        assert stored is not None
        assert stored["status"] == "running"
        assert stored["worker_id"] == "existing-worker"
