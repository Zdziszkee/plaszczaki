from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from plaszczaki_scraper import geocode as geocode_module
from plaszczaki_scraper.config import repo_root
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.facts import load_facts_config
from plaszczaki_scraper.geocode import (
    GEO_SOURCE,
    NEGATIVE_CACHE_TTL_SECONDS,
    NOMINATIM_URL,
    PUBLIC_NOMINATIM_BULK_RPS,
    USER_AGENT,
    AddressQuery,
    GeocodeStore,
    GeocodeWorker,
    build_address,
    build_address_query,
    default_geocode_db_path,
)
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry


def _migration_sql() -> str:
    migrations = sorted((repo_root() / "web" / "drizzle").glob("*.sql"))
    assert migrations, "Drizzle listing migrations are missing"
    return "\n".join(migration.read_text(encoding="utf-8") for migration in migrations)


def _database(tmp_path: Path) -> Database:
    path = tmp_path / "test.db"
    connection = sqlite3.connect(path)
    connection.executescript(_migration_sql())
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


def _listing(**overrides: Any) -> Listing:
    values: dict[str, Any] = {
        "source_id": "otodom",
        "external_id": "123",
        "url": "https://example.test/123",
        "title": "Test flat",
        "offer_type": "sale",
        "property_type": "flat",
        "voivodeship": "malopolskie",
        "city": "Kraków",
        "street": "ul. Długa 5",
    }
    values.update(overrides)
    return Listing(**values)


def _seed(db: Database, listing: Listing) -> None:
    db.upsert_source(
        source_id=listing.source_id,
        label="Otodom",
        homepage_url="https://www.otodom.pl",
        adapter="otodom",
    )
    db.upsert_listing(listing)


def _registry() -> RegionRegistry:
    return RegionRegistry.load()


def _worker(
    db: Database,
    store: GeocodeStore,
    fetcher: Any = None,
) -> GeocodeWorker:
    return GeocodeWorker(
        db,
        store,
        _registry(),
        fetcher=fetcher,
        rps=1_000_000.0,
    )


class FakeResponse:
    def __init__(
        self,
        payload: Any,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self) -> Any:
        return self.payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=httpx.Request("GET", NOMINATIM_URL),
                response=httpx.Response(self.status_code),
            )


class RecordingFetcher:
    def __init__(
        self,
        payload: Any = None,
        *,
        payloads: list[Any] | None = None,
        status_code: int = 200,
        exc: Exception | None = None,
    ) -> None:
        self.payload = payload
        self.payloads = payloads
        self.status_code = status_code
        self.exc = exc
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        url: str,
        *,
        params: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> FakeResponse:
        self.calls.append(
            {"url": url, "params": params, "headers": headers, "timeout": timeout},
        )
        if self.exc is not None:
            raise self.exc
        if self.payloads is not None:
            index = min(len(self.calls) - 1, len(self.payloads) - 1)
            return FakeResponse(self.payloads[index], self.status_code)
        return FakeResponse(self.payload, self.status_code)


def _house_payload(
    *,
    lat: float = 50.0614,
    lon: float = 19.9366,
    state: str = "województwo małopolskie",
) -> list[dict[str, Any]]:
    return [
        {
            "place_id": 1,
            "lat": str(lat),
            "lon": str(lon),
            "display_name": "ul. Długa 5, Kraków, małopolskie, Polska",
            "addresstype": "house",
            "type": "house",
            "address": {
                "house_number": "5",
                "road": "Długa",
                "city": "Kraków",
                "state": state,
                "postcode": "31-147",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]


def _city_payload() -> list[dict[str, Any]]:
    return [
        {
            "place_id": 2,
            "lat": "50.0614",
            "lon": "19.9366",
            "display_name": "Kraków, małopolskie, Polska",
            "addresstype": "city",
            "type": "city",
            "address": {
                "city": "Kraków",
                "state": "województwo małopolskie",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]


def _village_payload() -> list[dict[str, Any]]:
    return [
        {
            "place_id": 4,
            "lat": "49.7373756",
            "lon": "19.9324827",
            "display_name": (
                "Krzczonów, gmina Tokarnia, powiat myślenicki, "
                "województwo małopolskie, 32-435, Polska"
            ),
            "addresstype": "village",
            "type": "village",
            "address": {
                "village": "Krzczonów",
                "municipality": "gmina Tokarnia",
                "county": "powiat myślenicki",
                "state": "województwo małopolskie",
                "postcode": "32-435",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]


def _warsaw_payload() -> list[dict[str, Any]]:
    return [
        {
            "place_id": 3,
            "lat": "52.2297",
            "lon": "21.0122",
            "display_name": "ul. Marszałkowska 1, Warszawa, mazowieckie, Polska",
            "addresstype": "house",
            "type": "house",
            "address": {
                "house_number": "1",
                "road": "Marszałkowska",
                "city": "Warszawa",
                "state": "województwo mazowieckie",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]


def _brzesko_payload() -> list[dict[str, Any]]:
    return [
        {
            "place_id": 11,
            "lat": "49.8211",
            "lon": "20.6114",
            "display_name": "Partyzantów 24, Brzesko, małopolskie, Polska",
            "addresstype": "building",
            "type": "building",
            "address": {
                "house_number": "24",
                "road": "Partyzantów",
                "city": "Brzesko",
                "state": "województwo małopolskie",
                "postcode": "32-800",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]


def _ambiguous_payload() -> list[dict[str, Any]]:
    """Two same-road candidates in different places: no unique best score."""
    return [
        {
            "place_id": 21,
            "lat": "50.0614",
            "lon": "19.9366",
            "display_name": "Partyzantów, Kraków, małopolskie, Polska",
            "addresstype": "residential",
            "type": "residential",
            "address": {
                "road": "Partyzantów",
                "city": "Kraków",
                "state": "województwo małopolskie",
                "country": "Polska",
                "country_code": "pl",
            },
        },
        {
            "place_id": 22,
            "lat": "50.0712",
            "lon": "19.9501",
            "display_name": "Partyzantów, Kraków, małopolskie, Polska",
            "addresstype": "residential",
            "type": "residential",
            "address": {
                "road": "Partyzantów",
                "city": "Kraków",
                "state": "województwo małopolskie",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]


def _brzesko_listing() -> Listing:
    return _listing(
        street="Partyzantów",
        address_text="Partyzantów 24/59, 32-800",
        city="Brzesko",
    )


def test_build_address_prefers_street() -> None:
    assert build_address(_listing()) == "ul. Długa 5, Kraków, malopolskie"


def test_build_address_falls_back_to_the_settlement() -> None:
    assert build_address(_listing(street=None)) == "Kraków, malopolskie"
    assert build_address(_listing(street=None, address_text="Kraków")) == "Kraków, malopolskie"
    assert (
        build_address(_listing(street=None, address_text="Kraków, małopolskie"))
        == "Kraków, malopolskie"
    )
    assert (
        build_address(
            _listing(street=None, city=None, voivodeship=None, address_text="Wieliczka"),
        )
        == "Wieliczka"
    )


def test_build_address_uses_street_like_address_text() -> None:
    assert (
        build_address(_listing(street=None, address_text="ul. Długa 5, Kraków"))
        == "ul. Długa 5, Kraków"
    )
    assert build_address(_listing(street=None, address_text="Kraków, Długa 5")) == "Kraków, Długa 5"


def test_build_address_locality_ignores_postcode_only_address_text() -> None:
    assert build_address(_listing(street=None, city=None, address_text="32-800")) is None
    assert (
        build_address(_listing(street=None, city="Trzebinia", address_text="32-540 Trzebinia"))
        == "Trzebinia, 32-540, malopolskie"
    )


def test_build_address_extracts_house_number_from_address_text() -> None:
    listing = _brzesko_listing()

    assert build_address(listing) == "Partyzantów 24, Brzesko, malopolskie"


def test_build_address_query_uses_structured_fields() -> None:
    assert build_address_query(_brzesko_listing()) == AddressQuery(
        street="Partyzantów 24",
        city="Brzesko",
        postalcode="32-800",
        state="małopolskie",
    )


def test_build_address_query_drops_the_flat_number() -> None:
    listing = _brzesko_listing()
    listing.street = "Partyzantów 24/59"

    query = build_address_query(listing)

    assert query is not None
    assert query.street == "Partyzantów 24"


def test_build_address_query_reads_postal_code_from_extra() -> None:
    listing = _listing(street="ul. Długa 5", extra={"postal_code": "31-147"})

    query = build_address_query(listing)

    assert query is not None
    assert query.postalcode == "31-147"


def test_build_address_query_falls_back_to_the_raw_voivodeship() -> None:
    listing = _listing(voivodeship="mazowieckie")

    query = build_address_query(listing)

    assert query is not None
    assert query.state == "mazowieckie"


def test_enqueue_skips_city_only_and_deduplicates(tmp_path: Path) -> None:
    listing = _listing()
    with GeocodeStore(tmp_path / "geocode.db") as store:
        assert store.enqueue(listing) is True
        assert store.enqueue(listing) is False
        assert store.enqueue(_listing(street=None)) is False

        jobs = store.pending(10)
        assert len(jobs) == 1
        assert jobs[0]["status"] == "pending"
        assert jobs[0]["source_id"] == "otodom"
        assert jobs[0]["external_id"] == "123"
        assert jobs[0]["query"] == build_address(listing)


def test_cache_hit_updates_listing_without_network(tmp_path: Path) -> None:
    listing = _listing()
    query = build_address(listing)
    assert query is not None
    fetcher = RecordingFetcher(_house_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)
        store.cache_put(
            query,
            {
                "lat": 50.0614,
                "lng": 19.9366,
                "provider": "nominatim",
                "precision": "house",
                "display_name": "ul. Długa 5, Kraków",
            },
        )

        counts = _worker(db, store, fetcher).run()

        assert counts["cached"] == 1
        assert counts["requests"] == 0
        assert fetcher.calls == []

        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat == 50.0614
        assert stored.lng == 19.9366
        assert stored.geo_source == GEO_SOURCE
        assert store.pending(10) == []


def test_accepts_house_result_and_updates_listing(tmp_path: Path) -> None:
    listing = _listing()
    query = build_address(listing)
    assert query is not None
    fetcher = RecordingFetcher(_house_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["jobs"] == 1
        assert counts["geocoded"] == 1
        assert counts["rejected"] == 0
        assert counts["failed"] == 0
        assert counts["requests"] == 1

        call = fetcher.calls[0]
        assert call["url"] == NOMINATIM_URL
        assert call["params"]["street"] == "ul. Długa 5"
        assert call["params"]["city"] == "Kraków"
        assert call["params"]["state"] == "małopolskie"
        assert call["params"]["country"] == "Polska"
        assert call["params"]["format"] == "jsonv2"
        assert call["params"]["addressdetails"] == 1
        assert call["params"]["limit"] == 5
        assert call["params"]["countrycodes"] == "pl"
        assert "q" not in call["params"]
        assert "postalcode" not in call["params"]
        assert call["headers"]["User-Agent"] == USER_AGENT
        assert call["timeout"] == 30.0

        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat == 50.0614
        assert stored.lng == 19.9366
        assert stored.geo_source == GEO_SOURCE

        cached = store.cache_get(query)
        assert cached is not None
        assert cached["lat"] == 50.0614
        assert cached["precision"] == "house"
        assert store.pending(10) == []


def test_settlement_only_listing_is_geocoded_to_its_village(tmp_path: Path) -> None:
    listing = _listing(street=None, city="Krzczowów", address_text="Krzczonów, 32-435")
    fetcher = RecordingFetcher(_village_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        assert store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert (stored.lat, stored.lng) == (49.7373756, 19.9324827)
        cached = store.cache_get(build_address(listing) or "")
        assert cached is not None
        assert cached["precision"] == "locality"


def test_settlement_only_listing_accepts_its_city(tmp_path: Path) -> None:
    listing = _listing(street=None, city="Kraków")
    fetcher = RecordingFetcher(_city_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        assert store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert (stored.lat, stored.lng) == (50.0614, 19.9366)


def test_misspelled_street_falls_back_to_the_settlement(tmp_path: Path) -> None:
    listing = _listing(city="Krzczonów", street="Krzyczonów")
    fetcher = RecordingFetcher(_village_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        assert store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert (stored.lat, stored.lng) == (49.7373756, 19.9324827)


def test_rejects_city_level_result(tmp_path: Path) -> None:
    listing = _listing()
    fetcher = RecordingFetcher(_city_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["rejected"] == 1
        assert counts["geocoded"] == 0
        # House number, then road level, then the road without its prefix:
        # a non-street answer falls through.
        assert counts["requests"] == 3

        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat is None
        assert stored.lng is None
        assert store.cache_get(build_address(listing) or "") is None
        assert store.pending(10) == []


def test_rejects_result_outside_scope(tmp_path: Path) -> None:
    listing = _listing()
    fetcher = RecordingFetcher(_warsaw_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["rejected"] == 1
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat is None
        assert store.pending(10) == []


def test_rejects_result_from_wrong_voivodeship(tmp_path: Path) -> None:
    listing = _listing(
        voivodeship="slaskie",
        city="Katowice",
        street="ul. Mariacka 5",
    )
    # Tarnów is inside Małopolskie, outside Śląskie.
    fetcher = RecordingFetcher(_house_payload(lat=50.0121, lon=20.9858))

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["rejected"] == 1
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat is None


def test_transient_error_stays_pending_for_retry(tmp_path: Path) -> None:
    listing = _listing()
    fetcher = RecordingFetcher(exc=httpx.ConnectError("connection refused"))

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["failed"] == 1
        assert counts["geocoded"] == 0
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat is None

        jobs = store.pending(10)
        assert len(jobs) == 1
        assert jobs[0]["attempts"] == 1
        assert "ConnectError" in (jobs[0].get("error") or "")


def test_existing_coordinates_are_not_overwritten(tmp_path: Path) -> None:
    listing = _listing(lat=50.0, lng=19.0, geo_source="source")
    fetcher = RecordingFetcher(_house_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        assert store.enqueue(listing) is False
        assert store.pending(10) == []

        counts = _worker(db, store, fetcher).run()

        assert counts["jobs"] == 0
        assert counts["requests"] == 0
        assert fetcher.calls == []
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat == 50.0
        assert stored.lng == 19.0
        assert stored.geo_source == "source"
        assert store.cache_get(build_address(listing) or "") is None


def test_dry_run_does_not_write(tmp_path: Path) -> None:
    listing = _listing()
    fetcher = RecordingFetcher(_house_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run(dry_run=True)

        assert counts["geocoded"] == 1
        assert counts["dry_run"] is True
        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat is None
        assert store.cache_get(build_address(listing) or "") is None
        assert len(store.pending(10)) == 1


def test_default_store_lives_in_cache_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PLASZCZAKI_CACHE_DIR", str(tmp_path))
    assert default_geocode_db_path() == tmp_path / "geocode.db"

    with GeocodeStore() as store:
        assert store.path == tmp_path / "geocode.db"
        assert store.path.is_file()


def test_komornik_style_address_uses_a_structured_query(tmp_path: Path) -> None:
    listing = _brzesko_listing()
    fetcher = RecordingFetcher(_brzesko_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        assert counts["requests"] == 1

        params = fetcher.calls[0]["params"]
        assert params["street"] == "Partyzantów 24"
        assert params["city"] == "Brzesko"
        assert params["postalcode"] == "32-800"
        assert params["state"] == "małopolskie"

        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat == 49.8211
        assert stored.lng == 20.6114


def test_ambiguous_result_falls_through_to_the_next_variant(tmp_path: Path) -> None:
    listing = _brzesko_listing()
    fetcher = RecordingFetcher(payloads=[_ambiguous_payload(), _brzesko_payload()])

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        assert counts["rejected"] == 0
        assert counts["requests"] == 2
        assert "postalcode" in fetcher.calls[0]["params"]
        assert "postalcode" not in fetcher.calls[1]["params"]
        assert fetcher.calls[1]["params"]["street"] == "Partyzantów 24"

        stored = db.get_listing("otodom", "123")
        assert stored is not None
        assert stored.lat == 49.8211


def test_road_level_variant_follows_a_rejected_house_number(tmp_path: Path) -> None:
    listing = _brzesko_listing()
    road_payload: list[dict[str, Any]] = [
        {
            "place_id": 31,
            "lat": "49.8213",
            "lon": "20.6120",
            "display_name": "Partyzantów, Brzesko, małopolskie, Polska",
            "addresstype": "road",
            "type": "road",
            "address": {
                "road": "Partyzantów",
                "city": "Brzesko",
                "state": "województwo małopolskie",
                "country": "Polska",
                "country_code": "pl",
            },
        },
    ]
    fetcher = RecordingFetcher(payloads=[[], [], road_payload])

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        assert counts["requests"] == 3
        assert fetcher.calls[0]["params"]["street"] == "Partyzantów 24"
        assert fetcher.calls[1]["params"]["street"] == "Partyzantów 24"
        assert fetcher.calls[2]["params"]["street"] == "Partyzantów"


def test_region_rejection_does_not_retry_weaker_variants(tmp_path: Path) -> None:
    listing = _brzesko_listing()
    fetcher = RecordingFetcher(_warsaw_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)

        counts = _worker(db, store, fetcher).run()

        assert counts["rejected"] == 1
        assert len(fetcher.calls) == 1


def test_pending_orders_earliest_auction_first(tmp_path: Path) -> None:
    with GeocodeStore(tmp_path / "geocode.db") as store:
        store.enqueue(_listing(external_id="late", street="ul. Długa 5", auction_date=2_000))
        store.enqueue(_listing(external_id="undated", street="ul. Krótka 1"))
        store.enqueue(_listing(external_id="early", street="ul. Szeroka 2", auction_date=1_000))

        jobs = store.pending(10)

        assert [job["external_id"] for job in jobs] == ["early", "late", "undated"]
        assert [job["auction_date"] for job in jobs] == [1_000, 2_000, None]


def test_pending_limit_keeps_the_earliest_auction(tmp_path: Path) -> None:
    with GeocodeStore(tmp_path / "geocode.db") as store:
        store.enqueue(_listing(external_id="late", auction_date=9_000))
        store.enqueue(_listing(external_id="early", auction_date=1_000))

        jobs = store.pending(1)

        assert [job["external_id"] for job in jobs] == ["early"]


def test_requeue_rejected_resets_the_job(tmp_path: Path) -> None:
    listing = _listing()
    with GeocodeStore(tmp_path / "geocode.db") as store:
        store.enqueue(listing)
        job_id = int(store.pending(1)[0]["id"])
        store.mark_rejected(job_id, "no result")
        assert store.pending(1) == []

        assert store.requeue_rejected() == 1

        jobs = store.pending(1)
        assert len(jobs) == 1
        assert jobs[0]["status"] == "pending"
        assert jobs[0]["attempts"] == 0
        assert jobs[0]["error"] is None


def test_stale_job_query_is_rebuilt_from_the_listing(tmp_path: Path) -> None:
    listing = _brzesko_listing()
    fetcher = RecordingFetcher(_brzesko_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)
        with store.conn:
            store.conn.execute("UPDATE job SET query = 'Partyzantów, Brzesko, malopolskie'")

        counts = _worker(db, store, fetcher).run()

        assert counts["geocoded"] == 1
        row = store.conn.execute("SELECT query, address FROM job").fetchone()
        assert row is not None
        assert row["query"] == "Partyzantów 24, Brzesko, malopolskie"
        assert row["address"] == row["query"]
        assert fetcher.calls[0]["params"]["street"] == "Partyzantów 24"


def test_geocoding_refreshes_the_canonical_key(tmp_path: Path) -> None:
    listing = _listing()
    fetcher = RecordingFetcher(_house_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)
        before = db.conn.execute("SELECT canonical_key FROM listing").fetchone()
        assert before is not None
        assert before["canonical_key"].startswith("addr:")

        _worker(db, store, fetcher).run()

        after = db.conn.execute("SELECT canonical_key FROM listing").fetchone()
        assert after is not None
        assert after["canonical_key"] == "geo:50.0614:19.9366:-:-:sale:flat"


def test_store_migrates_an_existing_queue(tmp_path: Path) -> None:
    path = tmp_path / "geocode.db"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE cache (
            query TEXT PRIMARY KEY,
            lat REAL,
            lng REAL,
            provider TEXT,
            precision TEXT,
            display_name TEXT,
            result_json TEXT,
            created_at INT,
            updated_at INT
        );
        CREATE TABLE job (
            id INTEGER PRIMARY KEY,
            source_id TEXT,
            external_id TEXT,
            address TEXT,
            query TEXT,
            status TEXT,
            attempts INT DEFAULT 0,
            error TEXT,
            created_at INT,
            updated_at INT,
            UNIQUE(source_id, external_id)
        );
        """,
    )
    connection.execute(
        """
        INSERT INTO job (source_id, external_id, address, query, status)
        VALUES ('otodom', '123', 'ul. Długa 5, Kraków, malopolskie', 'stale', 'pending')
        """,
    )
    connection.commit()
    connection.close()

    with GeocodeStore(path) as store:
        columns = {row["name"] for row in store.conn.execute("PRAGMA table_info(job)")}
        assert "auction_date" in columns

        # Re-enqueueing backfills the priority of jobs queued before the column.
        assert store.enqueue(_listing(auction_date=1_234)) is False
        jobs = store.pending(1)
        assert jobs[0]["auction_date"] == 1_234
        assert jobs[0]["query"] == "stale"


def test_positive_cache_uses_a_normalized_query(tmp_path: Path) -> None:
    listing = _listing()
    query = build_address(listing)
    assert query is not None
    with GeocodeStore(tmp_path / "geocode.db") as store:
        store.cache_put(
            "UL. DLUGA 5, KRAKOW, MALOPOLSKIE",
            {"lat": 50.0614, "lng": 19.9366, "precision": "house"},
        )

        cached = store.cache_get(query)

        assert cached is not None
        assert cached["lat"] == 50.0614
        assert cached["lng"] == 19.9366


def test_pending_queries_are_deduplicated_and_duplicates_are_updated(tmp_path: Path) -> None:
    first = _listing(external_id="first")
    second = _listing(external_id="second", street="UL. DLUGA 5")
    fetcher = RecordingFetcher(_house_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, first)
        _seed(db, second)
        assert store.enqueue(first) is True
        assert store.enqueue(second) is True
        assert len(store.pending(10)) == 1

        counts = _worker(db, store, fetcher).run()

        assert counts["jobs"] == 1
        assert counts["geocoded"] == 1
        assert counts["duplicates"] == 1
        assert counts["requests"] == 1
        assert len(fetcher.calls) == 1
        for external_id in ("first", "second"):
            stored = db.get_listing("otodom", external_id)
            assert stored is not None
            assert stored.lat == 50.0614
            assert stored.lng == 19.9366
        assert store.pending(10) == []


def test_rejected_query_is_negative_cached_before_network(tmp_path: Path) -> None:
    first = _listing(external_id="first")
    second = _listing(external_id="second", street="ul. Dluga 5")
    fetcher = RecordingFetcher(_city_payload())

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, first)
        assert store.enqueue(first) is True
        assert _worker(db, store, fetcher).run()["rejected"] == 1
        requests_after_first_run = len(fetcher.calls)

        _seed(db, second)
        assert store.enqueue(second) is True
        counts = _worker(db, store, fetcher).run()

        assert counts["negative_cached"] == 1
        assert counts["rejected"] == 1
        assert counts["requests"] == 0
        assert len(fetcher.calls) == requests_after_first_run
        assert store.cache_get_rejection(build_address(second) or "") is not None
        assert store.pending(10) == []


def test_negative_cache_is_bounded_and_expires(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1_000_000]
    monkeypatch.setattr(geocode_module, "_now_ms", lambda: clock[0])
    monkeypatch.setattr(geocode_module, "NEGATIVE_CACHE_MAX_ROWS", 2)
    monkeypatch.setattr(geocode_module, "NEGATIVE_CACHE_TTL_SECONDS", 1)

    with GeocodeStore(tmp_path / "geocode.db") as store:
        for number in range(3):
            store.cache_put_rejection(f"ul. Test {number}, Kraków", "no result")
        assert store.conn.execute("SELECT COUNT(*) FROM negative_cache").fetchone()[0] == 2
        assert store.cache_get_rejection("ul. Test 0, Kraków") is None

        clock[0] += (NEGATIVE_CACHE_TTL_SECONDS + 1) * 1000
        assert store.cache_get_rejection("ul. Test 2, Kraków") is None


def test_requeue_rejected_bypasses_negative_cache(tmp_path: Path) -> None:
    listing = _listing()
    query = build_address(listing)
    assert query is not None
    with GeocodeStore(tmp_path / "geocode.db") as store:
        store.enqueue(listing)
        job_id = int(store.pending(1)[0]["id"])
        store.mark_rejected(job_id, "no result")
        store.cache_put_rejection(query, "no result")

        assert store.requeue_rejected() == 1
        assert store.cache_get_rejection(query) is None
        assert len(store.pending(1)) == 1


def test_transient_failures_never_become_permanent_rejections(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(geocode_module.time, "sleep", lambda _seconds: None)
    listing = _listing()
    fetcher = RecordingFetcher(exc=httpx.ConnectError("connection refused"))

    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        _seed(db, listing)
        store.enqueue(listing)
        for _ in range(4):
            counts = _worker(db, store, fetcher).run()
            assert counts["failed"] == 1
            assert counts["rejected"] == 0

        jobs = store.pending(10)
        assert len(jobs) == 1
        assert jobs[0]["attempts"] == 4
        assert "ConnectError" in (jobs[0]["error"] or "")
        assert store.cache_get_rejection(build_address(listing) or "") is None


def test_retry_after_is_honored(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    responses = iter(
        [
            FakeResponse({}, status_code=429, headers={"Retry-After": "3"}),
            FakeResponse(_house_payload()),
        ]
    )

    def fetcher(*_args: Any, **_kwargs: Any) -> FakeResponse:
        return next(responses)

    sleeps: list[float] = []
    monkeypatch.setattr(geocode_module.time, "sleep", sleeps.append)
    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        worker = _worker(db, store, fetcher)
        monkeypatch.setattr(worker.limiter, "wait", lambda _url: None)

        payload, failure, attempts = worker._request({"street": "ul. Długa 5"})

        assert payload == _house_payload()
        assert failure is None
        assert attempts == 2
        assert sleeps == [3.0]


def test_transport_retry_backoff_is_exponential(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(geocode_module, "REQUEST_ATTEMPTS", 3)
    sleeps: list[float] = []
    monkeypatch.setattr(geocode_module.time, "sleep", sleeps.append)
    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        worker = _worker(db, store, RecordingFetcher(exc=httpx.ReadTimeout("timeout")))
        monkeypatch.setattr(worker.limiter, "wait", lambda _url: None)

        _payload, failure, attempts = worker._request({"street": "ul. Długa 5"})

        assert failure is not None
        assert failure.retryable is True
        assert attempts == 3
        assert sleeps == [0.5, 1.0]


@pytest.mark.parametrize(
    "street",
    [
        "Kraków 50 m2",
        "Mieszkanie Długa 5",
        "ul. Długa 5, cena 500 000 PLN",
        "ul. Długa 5\nOpis: szerokie okna",
        "https://example.test/address",
    ],
)
def test_build_address_rejects_description_or_multiline_street(street: str) -> None:
    assert build_address(_listing(street=street)) is None


def test_address_text_extracts_one_street_line_and_rejects_junk() -> None:
    assert (
        build_address(
            _listing(
                street=None,
                address_text="Mieszkanie 50 m2\nul. Długa 5\nOpis: szerokie okna",
            ),
        )
        == "ul. Długa 5"
    )
    # The junk line is not a street, but the city is still a settlement.
    assert build_address(_listing(street=None, address_text="Kraków 50 m2")) == (
        "Kraków, malopolskie"
    )


def test_number_in_street_name_does_not_hide_house_number() -> None:
    listing = _listing(street="3 Maja", address_text="3 Maja 5")
    assert build_address(listing) == "3 Maja 5, Kraków, malopolskie"


def test_facts_config_uses_container_config_dir_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "facts.json").write_text('{"marker": "container"}', encoding="utf-8")
    monkeypatch.setenv("PLASZCZAKI_CONFIG_DIR", str(config_dir))
    monkeypatch.chdir(tmp_path)

    assert load_facts_config() == {"marker": "container"}


def test_public_nominatim_worker_defaults_to_regular_bulk_rate(tmp_path: Path) -> None:
    with _database(tmp_path) as db, GeocodeStore(tmp_path / "geocode.db") as store:
        worker = GeocodeWorker(db, store, _registry(), rps=1.0)
        assert worker.limiter.interval == 1.0 / PUBLIC_NOMINATIM_BULK_RPS
