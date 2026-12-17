from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx
import pytest

from plaszczaki_scraper.parcels.codes import (
    land_category,
    normalize_land_use,
    plan_status,
)
from plaszczaki_scraper.parcels.config import ParcelConfig, parse_parcels_config
from plaszczaki_scraper.parcels.enrich import (
    ParcelProfile,
    enrich_parcel,
    refresh_parcels,
    watch_plans,
)
from plaszczaki_scraper.parcels.store import ParcelStore

PARCEL_ID = "126102_9.0053.212/1"


def build_config():
    return parse_parcels_config(
        {
            "rps": 1000,
            "retries": 2,
            "budget": {"workers": 2},
            "ttl_days": {"plan": 7, "plan_in_progress": 1, "missing": 7},
            "uldk": {"url": "https://uldk.test/"},
            "egib_wfs": {"url": "https://egib.test/wfs", "type_name": "ms:dzialki"},
            "kieg_wms": {"url": "https://kieg.test/wms", "layers": ["uzytki", "kontury"]},
            "plans": {
                "query_url": "https://plans.test/query",
                "details_url": "https://plans.test/details",
                "groups": [
                    {"key": "mpzp", "group": "LOCAL_SPATIAL_DEVELOPMENT_PLAN"},
                    {"key": "pog", "group": "MUNICIPAL_GENERAL_PLAN"},
                ],
            },
        }
    )


def uldk_response() -> str:
    return (
        "0\n"
        f"{PARCEL_ID}|212/1|K-53|Kraków (miasto)|powiat Kraków|małopolskie|powiat m. Kraków (wfs)"
    )


def wfs_response(land_use: str = "Ls") -> dict:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "ID_DZIALKI": PARCEL_ID,
                    "KLASOUZYTKI_EGIB": land_use,
                    "POLE_EWIDENYJNE": "1.25",
                    "DATA": "2026-11-30",
                    "NAZWA_OBREBU": "K-53",
                    "NAZWA_GMINY": "Kraków",
                },
                "geometry": None,
            }
        ],
    }


def plans_response(plans_group: str) -> dict:
    mpzp = {
        "publishedActId": 10432,
        "planType": "LOCAL_SPATIAL_DEVELOPMENT_PLAN",
        "publishDate": "2026-11-18",
        "spatialPlanningActStatus": "prawnie wiążący lub realizowany",
        "validFrom": "2024-09-24",
        "title": "Zmiana MPZP",
    }
    pog = {
        "publishedActId": 19613,
        "planType": "MUNICIPAL_GENERAL_PLAN",
        "publishDate": "2026-11-30",
        "spatialPlanningActStatus": "w opracowaniu",
        "validFrom": "2026-03-30",
        "title": "Plan ogólny gminy Kraków",
    }
    if plans_group == "MUNICIPAL_GENERAL_PLAN":
        acts = [pog]
    elif plans_group == "LOCAL_SPATIAL_DEVELOPMENT_PLAN":
        acts = [mpzp]
    else:
        acts = [pog, mpzp]
    return {"publishedActs": acts, "pageInfo": {"totalElements": len(acts)}}


def transport(request: httpx.Request) -> httpx.Response:
    host = request.url.host
    if host == "uldk.test":
        return httpx.Response(200, text=uldk_response())
    if host == "egib.test":
        return httpx.Response(200, json=wfs_response())
    if host == "plans.test":
        payload = json.loads(request.content)
        group = payload["criteria"]["plansGroup"]
        return httpx.Response(200, json=plans_response(group))
    if host == "kieg.test":
        return httpx.Response(200, text=KIEG_XML)
    return httpx.Response(404)


KIEG_XML = f"""<?xml version="1.0"?>
<FeatureCollection xmlns="http://www.intergraph.com/geomedia/gml">
  <gml:featureMember xmlns:gml="http://www.opengis.net/gml">
    <Layer Name="integracja">
      <Attribute Name="Identyfikator działki">{PARCEL_ID}</Attribute>
      <Attribute Name="Oznaczenie użytku"></Attribute>
      <Attribute Name="Oznaczenie konturu">RIVa</Attribute>
      <Attribute Name="Pole pow. w ewidencji gruntów (ha)">1.25</Attribute>
      <Attribute Name="Data publikacji danych">2026-12-01</Attribute>
      <Attribute Name="Nazwa obrębu">K-53</Attribute>
      <Attribute Name="Nazwa gminy">Kraków</Attribute>
    </Layer>
  </gml:featureMember>
</FeatureCollection>
"""


def client_for(handler=transport) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_land_category_codes() -> None:
    assert normalize_land_use("R") == "R"
    assert normalize_land_use("RIVa") == "R"
    assert normalize_land_use("LsIII") == "Ls"
    assert normalize_land_use("brak_uprawnień") is None
    assert normalize_land_use("") is None
    assert normalize_land_use("Rolna") is None
    assert land_category("R") == "agricultural"
    assert land_category("Br") == "agricultural"
    assert land_category("Ls") == "forest"
    assert land_category("Bp") == "built_up"
    assert land_category("dr") == "built_up"
    assert land_category("Ws") == "water"
    assert land_category("N") == "other"
    assert land_category(None) == "unknown"


def test_plan_status_labels_and_values() -> None:
    assert plan_status("prawnie wiążący lub realizowany") == "binding"
    assert plan_status("w trakcie przyjmowania") == "adoption"
    assert plan_status("w opracowaniu") == "in_progress"
    assert plan_status("binding") == "binding"
    assert plan_status("") == "unknown"


def test_enrich_parcel_reads_both_plan_families(tmp_path: Path) -> None:
    store = ParcelStore(tmp_path / "parcel.db")
    config = build_config()
    from plaszczaki_scraper.parcels.client import ParcelClient

    try:
        with ParcelClient(config, client=client_for(), sleep=lambda _: None) as client:
            profile = enrich_parcel(client, store, config, 50.061, 19.944)
    finally:
        store.close()

    assert profile.parcel_id == PARCEL_ID
    assert profile.land_use == "Ls"
    assert profile.land_category == "forest"
    assert profile.land_source == "egib_wfs"
    assert profile.plans["mpzp"].status == "binding"
    assert profile.plans["pog"].status == "in_progress"
    assert profile.plans["pog"].in_progress is True
    facts = profile.facts()
    assert facts["plans"]["mpzp"]["plans"][0]["url"].endswith("/mpzp/10432")
    assert facts["plans"]["pog"]["plans"][0]["url"].endswith("/pog/19613")
    assert facts["landCategory"] == "forest"


def test_enrich_parcel_falls_back_to_kieg_when_wfs_has_no_class(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "egib.test":
            return httpx.Response(200, json={"type": "FeatureCollection", "features": []})
        return transport(request)

    store = ParcelStore(tmp_path / "parcel.db")
    config = build_config()
    from plaszczaki_scraper.parcels.client import ParcelClient

    try:
        with ParcelClient(config, client=client_for(handler), sleep=lambda _: None) as client:
            profile = enrich_parcel(client, store, config, 50.061, 19.944)
    finally:
        store.close()

    assert profile.land_source == "kieg_wms"
    assert profile.land_use == "R"
    assert profile.land_category == "agricultural"


def test_store_ttl_and_jobs(tmp_path: Path) -> None:
    store = ParcelStore(tmp_path / "parcel.db")
    try:
        store.cache_set("key", {"value": 1}, 60, now=1_000_000)
        assert store.cache_get("key", now=1_000_001) == {"value": 1}
        assert store.cache_get("key", now=1_060_001) is None

        store.sync_jobs([7, 8], now=1_000_000)
        due = store.due_jobs(10, now=1_000_001)
        assert [job.listing_id for job in due] == [7, 8]

        store.schedule(7, 2_000_000, force_plans=True)
        assert store.due_jobs(10, now=1_000_002) == [
            job for job in store.due_jobs(10, now=1_000_002) if job.listing_id == 8
        ]
        store.mark_failed(8, "boom", now=1_000_000)
        assert store.job_stats(now=1_000_001)["due"] == 0
    finally:
        store.close()


def test_store_mark_failed_preserves_forced_plan_refresh(tmp_path: Path) -> None:
    store = ParcelStore(tmp_path / "parcel.db")
    try:
        store.schedule(8, 1_000_000, force_plans=True)
        store.mark_failed(8, "boom", now=1_000_000)
        due = store.due_jobs(10, now=10_000_000_000)
        assert [job.listing_id for job in due] == [8]
        assert due[0].force_plans is True
        assert due[0].attempts == 1
    finally:
        store.close()


class FakeDb:
    def __init__(self) -> None:
        self.enqueued: list[int] = []

    def parcel_gminas(self):
        return [("121506", 2)]

    def parcel_listing_ids_for_terc(self, terc: str):
        return [1, 2]


def test_store_migrates_legacy_job_column(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            """
            CREATE TABLE job (
                listing_id INTEGER PRIMARY KEY,
                due_at INTEGER NOT NULL,
                attempts INT NOT NULL DEFAULT 0,
                last_error TEXT,
                force_mpzp INT NOT NULL DEFAULT 0
            )
            """
        )
    store = ParcelStore(path)
    try:
        columns = {str(row["name"]) for row in store.conn.execute("PRAGMA table_info(job)")}
        assert "force_plans" in columns
        assert "force_mpzp" not in columns
    finally:
        store.close()


def test_watch_plans_enqueues_on_new_publication(tmp_path: Path) -> None:
    store = ParcelStore(tmp_path / "parcel.db")
    config = build_config()
    now = 1_800_000_000_000
    store.watermark_set(
        "121506",
        "mpzp",
        last_publish_date="2026-01-01",
        last_total=1,
        now=now - config.plan_watch_seconds * 1000 - 1,
    )
    store.watermark_set(
        "121506",
        "pog",
        last_publish_date="2026-11-30",
        last_total=1,
        now=now - config.plan_watch_seconds * 1000 - 1,
    )
    db = FakeDb()
    from plaszczaki_scraper.parcels.client import ParcelClient

    try:
        with ParcelClient(config, client=client_for(), sleep=lambda _: None) as client:
            report = watch_plans(db, store, client, config, now=now)
        assert report["changed"] == 1
        assert report["enqueued"] == 2
        due = store.due_jobs(10, now=now)
        assert {job.listing_id for job in due} == {1, 2}
        assert all(job.force_plans for job in due)
    finally:
        store.close()


def test_refresh_groups_identical_coordinates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import plaszczaki_scraper.parcels.enrich as enrich_module

    monkeypatch.setenv("PLASZCZAKI_CACHE_DIR", str(tmp_path / "cache"))
    config = build_config()
    store = ParcelStore(tmp_path / "parcel.db")
    now = 1_900_000_000_000
    store.sync_jobs([1, 2, 3], now=now)
    updates: list[int] = []
    calls: list[tuple[float, float]] = []
    worker_paths: set[Path] = set()

    class FakeDb:
        def iter_parcel_listing_ids(self):
            return [1, 2, 3]

        def parcel_rows(self, ids):
            return [
                {"id": 1, "lat": 50.0, "lng": 19.0},
                {"id": 2, "lat": 50.0, "lng": 19.0},
                {"id": 3, "lat": 50.1, "lng": 19.1},
            ]

        def update_parcel_profile(self, listing_id, facts):
            updates.append(listing_id)
            return {"kind": "unchanged", "before": None, "after": None}

    def fake_enrich(
        client: ParcelClient,
        store: ParcelStore,
        config: ParcelConfig,
        lat: float,
        lng: float,
        *,
        force_plans: bool = False,
        now: int | None = None,
    ) -> ParcelProfile:
        calls.append((lat, lng))
        worker_paths.add(store.path)
        return ParcelProfile(
            parcel_id="test",
            region=None,
            commune=None,
            land_use="R",
            land_category="agricultural",
            land_source="egib_wfs",
            land_source_date=None,
            area_ha=None,
            plans={},
            checked_at=now or 1_900_000_000_000,
        )

    from plaszczaki_scraper.parcels.client import ParcelClient

    monkeypatch.setattr(enrich_module, "enrich_parcel", fake_enrich)
    try:
        with ParcelClient(config, client=client_for(), sleep=lambda _: None) as client:
            report = refresh_parcels(FakeDb(), store, client, config, limit=10, now=now)
    finally:
        store.close()

    assert report["unique"] == 2
    assert report["processed"] == 2
    assert report["updated"] == 3
    assert len(calls) == 2
    assert worker_paths == {store.path}
    assert sorted(updates) == [1, 2, 3]
