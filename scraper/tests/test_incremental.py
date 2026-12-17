from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, urlsplit

from plaszczaki_scraper.adapters.base import Adapter, Query, SearchPage
from plaszczaki_scraper.config import SourceConfig, load_regions_config, repo_root
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.http import HttpClient
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry
from plaszczaki_scraper.runner import Runner, RunOptions


class FakeResponse:
    status = 200
    html_content = "<html></html>"


class FakeClient:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str, **_: Any) -> FakeResponse:
        self.urls.append(url)
        return FakeResponse()


class FakeNotFoundResponse(FakeResponse):
    status = 404
    html_content = ""


class NotFoundPastFirstPageClient(FakeClient):
    """Return 404 for page 2 and later, like a site at the end of pagination."""

    def get(self, url: str, **_: Any) -> FakeResponse:
        self.urls.append(url)
        page = int(parse_qs(urlsplit(url).query).get("page", ["1"])[0])
        return FakeResponse() if page == 1 else FakeNotFoundResponse()


class FakeAdapter:
    id = "fake"

    def __init__(self) -> None:
        self.detail_calls: list[str] = []

    def queries(self, regions: tuple[str, ...]) -> list[Query]:
        return [
            Query(
                key="malopolskie:test",
                url="https://example.test/search",
                region="malopolskie",
                offer_type="sale",
                property_type="flat",
            ),
        ]

    def with_page(self, query: Query, page: int) -> Query:
        return query.with_page(page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        page = query.page
        ids = {
            1: ["1", "2", "3"],
            2: ["4", "5"],
        }.get(page, [])
        return SearchPage(
            items=[self._summary(external_id) for external_id in ids],
            current_page=page,
            total_pages=5,
        )

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        self.detail_calls.append(summary.external_id)
        return replace(
            summary,
            description=f"description {summary.external_id}",
            lat=50.06,
            lng=19.94,
            geo_source="source",
        )

    def _summary(self, external_id: str) -> Listing:
        return Listing(
            source_id=self.id,
            external_id=external_id,
            url=f"https://example.test/{external_id}",
            title=f"Listing {external_id}",
            offer_type="sale",
            property_type="flat",
            voivodeship="malopolskie",
        )


def _database(tmp_path: Path) -> Database:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    sql = "\n".join(migration.read_text(encoding="utf-8") for migration in migrations)
    path = tmp_path / "test.db"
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


def _source_config() -> SourceConfig:
    return SourceConfig(
        id="fake",
        label="Fake",
        kind="portal",
        tier=1,
        status="implemented",
        enabled=True,
        urls=("https://example.test",),
        adapter="fake",
        incremental=True,
        newest_param="sort",
        newest_value="newest",
        incremental_pages=2,
    )


def test_incremental_reads_two_newest_pages_and_skips_known(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient()
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="fake",
            label="Fake",
            homepage_url="https://example.test",
            adapter="fake",
        )
        db.upsert_listing(
            Listing(
                source_id="fake",
                external_id="2",
                url="https://example.test/2",
                offer_type="sale",
                property_type="flat",
                voivodeship="malopolskie",
                lat=50.0,
                lng=19.9,
            ),
        )

        result = Runner(
            options=RunOptions(
                source_id="fake",
                mode="incremental",
                newest_only=True,
                incremental_pages=2,
            ),
            adapter=cast(Adapter, adapter),
            db=db,
            client=cast(HttpClient, client),
            regions=RegionRegistry(load_regions_config()),
            source_config=_source_config(),
        ).run()

        assert result["status"] == "ok"
        assert result["pages_scanned"] == 2
        assert result["pages_available"] == 5
        assert result["coverage_truncated"] == 0
        assert result["known"] == 1
        assert adapter.detail_calls == ["1", "3", "4", "5"]
        search_urls = [url for url in client.urls if "/search" in url]
        assert len(search_urls) == 2

        first = urlsplit(search_urls[0])
        second = urlsplit(search_urls[1])
        assert parse_qs(first.query)["sort"] == ["newest"]
        assert parse_qs(first.query)["page"] == ["1"]
        assert parse_qs(second.query)["page"] == ["2"]
        assert parse_qs(second.query)["sort"] == ["newest"]

        assert db.count_listings("fake") == 5
        checkpoints = db.conn.execute("SELECT COUNT(*) AS count FROM scraper_checkpoint")
        assert checkpoints.fetchone()["count"] == 0


def test_hydrate_details_false_saves_search_cards(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient()
    config = replace(_source_config(), hydrate_details=False, incremental=False)
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="fake",
            label="Fake",
            homepage_url="https://example.test",
            adapter="fake",
        )

        result = Runner(
            options=RunOptions(source_id="fake", mode="run", limit=2),
            adapter=cast(Adapter, adapter),
            db=db,
            client=cast(HttpClient, client),
            regions=RegionRegistry(load_regions_config()),
            source_config=config,
        ).run()

        assert result["status"] == "ok"
        assert adapter.detail_calls == []
        assert result["details_skipped"] == 2
        assert result["details_ok"] == 0
        assert db.count_listings("fake") == 2


def test_incremental_without_newest_sort_scans_every_page(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient()
    config = replace(_source_config(), newest_param=None, newest_value=None)
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="fake",
            label="Fake",
            homepage_url="https://example.test",
            adapter="fake",
        )

        result = Runner(
            options=RunOptions(
                source_id="fake",
                mode="incremental",
                newest_only=True,
                incremental_pages=2,
            ),
            adapter=cast(Adapter, adapter),
            db=db,
            client=cast(HttpClient, client),
            regions=RegionRegistry(load_regions_config()),
            source_config=config,
        ).run()

        # Without a newest sort the page cap cannot be honoured, otherwise the
        # same first pages would be rescanned forever.
        assert result["status"] == "ok"
        assert result["pages_scanned"] == 5
        assert result["pages_available"] == 5
        assert result["coverage_truncated"] == 0
        samples = [sample for sample in result["error_samples"] if sample["kind"] == "coverage"]
        assert samples == []


def test_incremental_without_newest_sort_still_respects_max_pages(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = FakeClient()
    config = replace(_source_config(), newest_param=None, newest_value=None)
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="fake",
            label="Fake",
            homepage_url="https://example.test",
            adapter="fake",
        )

        result = Runner(
            options=RunOptions(
                source_id="fake",
                mode="incremental",
                newest_only=True,
                incremental_pages=2,
                max_pages=3,
            ),
            adapter=cast(Adapter, adapter),
            db=db,
            client=cast(HttpClient, client),
            regions=RegionRegistry(load_regions_config()),
            source_config=config,
        ).run()

        assert result["pages_scanned"] == 3


def test_404_past_first_page_ends_pagination_without_an_error(tmp_path: Path) -> None:
    adapter = FakeAdapter()
    client = NotFoundPastFirstPageClient()
    with _database(tmp_path) as db:
        db.upsert_source(
            source_id="fake",
            label="Fake",
            homepage_url="https://example.test",
            adapter="fake",
        )

        result = Runner(
            options=RunOptions(source_id="fake", mode="run"),
            adapter=cast(Adapter, adapter),
            db=db,
            client=cast(HttpClient, client),
            regions=RegionRegistry(load_regions_config()),
        ).run()

        assert result["status"] == "ok"
        assert result["search_http_errors"] == 0
        assert result["pages_scanned"] == 1
        assert result["details_ok"] == 3
        # Page 1 was fetched, page 2 returned 404 and stopped the query.
        search_urls = [url for url in client.urls if "/search" in url]
        assert len(search_urls) == 2
        assert "page=3" not in " ".join(search_urls)
