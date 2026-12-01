"""Plan document resolution and ``listing_plan`` writer tests (no network)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from plaszczaki_scraper.config import ConfigError, repo_root
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.parcels.config import parse_parcels_config
from plaszczaki_scraper.plans.config import (
    PlanDefaults,
    PlanSourceConfig,
    PlanSourcesConfig,
    PlanVoivodeship,
)
from plaszczaki_scraper.plans.enrich import (
    GMINA_SOURCE,
    RU_SOURCE,
    PlanCandidate,
    PlanResolveError,
    gmina_wfs_sources,
    load_plan_overrides,
    parse_plan_overrides,
    refresh_plans,
    resolve_listing_plans,
)
from plaszczaki_scraper.plans.gison import MPZP_LAYER, POG_LAYER, ZONE_LAYER

FIXTURE = Path(__file__).parent / "fixtures" / "gison" / "krzeszowice-mpzp.gml"
WFS_URL = "https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/krzeszowice"
KRZESZOWICE_PARCEL = "120606_4.0020.173/16"
STABLE_2017 = "PL.ZIPPZP.6066_120606-MPZP_2017_458_XXXVII_14120"
STABLE_2014 = "PL.ZIPPZP.6066_120606-MPZP_2014_532_XLV_14116"

POG_GML = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:gml="http://www.opengis.net/gml/3.2"
    xmlns:ms="http://mapserver.gis.umn.edu/mapserver">
  <wfs:member>
    <ms:app.AktPlanowaniaPrzestrzennego.POG gml:id="app.AktPlanowaniaPrzestrzennego.POG.1">
      <ms:status>w opracowaniu</ms:status>
      <ms:idIIP>PL.ZIPPZP.10249_120606-POG_2025_12_XII_9001_20260101T000000</ms:idIIP>
      <ms:tytul>Plan ogólny gminy Krzeszowice (uchwała nr XII/900/2025)</ms:tytul>
      <ms:obowiazujeOd>2025-06-01</ms:obowiazujeOd>
    </ms:app.AktPlanowaniaPrzestrzennego.POG>
  </wfs:member>
</wfs:FeatureCollection>
"""

ZONE_GML = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:gml="http://www.opengis.net/gml/3.2"
    xmlns:ms="http://mapserver.gis.umn.edu/mapserver">
  <wfs:member>
    <ms:app.StrefaPlanistyczna gml:id="app.StrefaPlanistyczna.1">
      <ms:msGeometry/>
      <ms:oznaczenie>1MN</ms:oznaczenie>
      <ms:Symbol>MN</ms:Symbol>
      <ms:nazwa>zabudowa mieszkaniowa</ms:nazwa>
    </ms:app.StrefaPlanistyczna>
  </wfs:member>
</wfs:FeatureCollection>
"""


def build_parcel_config() -> Any:
    return parse_parcels_config(
        {
            "rps": 1000,
            "budget": {"per_run": 10, "workers": 1},
            "ttl_days": {"mpzp": 7, "missing": 7},
            "plans": {
                "query_url": "https://plans.test/query",
                "groups": [
                    {"key": "mpzp", "group": "LOCAL_SPATIAL_DEVELOPMENT_PLAN"},
                    {"key": "pog", "group": "MUNICIPAL_GENERAL_PLAN"},
                ],
            },
        }
    )


def plan_source(
    *,
    kind: str = "mpzp",
    wfs: str | None = WFS_URL,
    adapter: str = "gison-wfs",
    source_id: str = "PL.ZIPPZP.6066",
) -> PlanSourceConfig:
    services: dict[str, tuple[str, ...]] = {"wfs": (wfs,)} if wfs else {}
    return PlanSourceConfig(
        id=f"{source_id}-{kind}",
        kind=kind,
        voivodeship="malopolskie",
        teryt="120606_3",
        teryt_gmina="120606",
        gmina="Krzeszowice",
        powiat=None,
        organ="Burmistrz Gminy Krzeszowice",
        jednostka="Gmina Krzeszowice",
        regon="351555750",
        numer="6066",
        provider="gison",
        adapter=adapter,
        services=services,
        data_zgloszenia=None,
        data_dodania=None,
    )


def plan_config(*sources: PlanSourceConfig) -> PlanSourcesConfig:
    return PlanSourcesConfig(
        generated_at="2026-12-01T00:00:00Z",
        defaults=PlanDefaults(rps=1000.0, refresh_minutes=1440, timeout_seconds=5.0),
        voivodeships={
            "malopolskie": PlanVoivodeship(
                id="malopolskie",
                name="małopolskie",
                teryt="12",
            )
        },
        sources={source.id: source for source in sources},
        coverage={"total": len(sources)},
    )


def ru_payload(*acts: dict[str, Any]) -> dict[str, Any]:
    return {"publishedActs": list(acts), "pageInfo": {"totalElements": len(acts)}}


def ru_mpzp(
    *,
    act_id: int = 10432,
    title: str = "Miejscowy plan (uchwała nr XV/300/2024)",
    status: str = "prawnie wiążący lub realizowany",
    valid_from: str = "2024-09-24",
) -> dict[str, Any]:
    return {
        "publishedActId": act_id,
        "planType": "LOCAL_SPATIAL_DEVELOPMENT_PLAN",
        "spatialPlanningActStatus": status,
        "validFrom": valid_from,
        "title": title,
    }


def ru_pog(
    *,
    act_id: int = 19613,
    title: str = "Plan ogólny gminy Krzeszowice",
    status: str = "w opracowaniu",
) -> dict[str, Any]:
    return {
        "publishedActId": act_id,
        "planType": "MUNICIPAL_GENERAL_PLAN",
        "spatialPlanningActStatus": status,
        "validFrom": "2026-03-30",
        "title": title,
    }


class FakeParcelClient:
    """Stands in for ``ParcelClient``; ``lookup_plans`` only needs ``post_json``."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self.payload = payload or ru_payload()
        self.calls: list[dict[str, Any]] = []

    def post_json(self, url: str, payload: dict[str, Any]) -> Any:
        self.calls.append(payload)
        return self.payload


class ExplodingClient(FakeParcelClient):
    def post_json(self, url: str, payload: dict[str, Any]) -> Any:
        raise AssertionError("network must not be used")


def wfs_client(
    *,
    mpzp: bytes | None = None,
    pog: bytes | None = None,
    zones: bytes | None = None,
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        type_name = request.url.params.get("TYPENAMES", "")
        if type_name == ZONE_LAYER:
            return httpx.Response(200, content=zones or b"")
        if type_name == POG_LAYER:
            return httpx.Response(200, content=pog or b"")
        assert type_name == MPZP_LAYER
        return httpx.Response(200, content=mpzp if mpzp is not None else FIXTURE.read_bytes())

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def candidate(parcel_id: str = KRZESZOWICE_PARCEL, listing_id: int = 1) -> PlanCandidate:
    return PlanCandidate(listing_id=listing_id, parcel_id=parcel_id, lat=50.135, lng=19.633)


def overrides_from_config() -> dict[str, Any]:
    return load_plan_overrides(repo_root() / "scraper" / "config" / "plan_overrides.json")


# ---------------------------------------------------------------------------
# Rejestr Urbanistyczny
# ---------------------------------------------------------------------------


def test_ru_mapping_both_kinds_and_roles() -> None:
    client = FakeParcelClient(
        ru_payload(
            ru_mpzp(act_id=10432),
            ru_mpzp(
                act_id=777,
                title="Stary plan (uchwała nr I/1/1999)",
                status="nieaktualny",
                valid_from="1999-01-01",
            ),
            ru_pog(act_id=19613),
        )
    )

    rows = resolve_listing_plans(
        plan_config(),
        build_parcel_config(),
        client,
        candidate(),
        now=1_800_000_000_000,
    )

    by_key = {row["plan_key"]: row for row in rows}
    assert set(by_key) == {"10432", "777", "19613"}

    binding = by_key["10432"]
    assert binding["kind"] == "mpzp"
    assert binding["role"] == "binding"
    assert binding["status"] == "obowiązuje"
    assert binding["method"] == "coverage_only"
    assert binding["confidence"] == "high"
    assert binding["source"] == RU_SOURCE
    assert binding["source_url"].endswith("/mpzp/10432")
    assert binding["valid_from"] == "2024-09-24"
    assert binding["observed_at"] == 1_800_000_000_000

    archived = by_key["777"]
    assert archived["role"] == "archived"
    assert archived["confidence"] == "medium"

    project = by_key["19613"]
    assert project["kind"] == "pog"
    assert project["role"] == "project"
    assert project["status"] == "w opracowaniu"
    assert project["source_url"].endswith("/pog/19613")


def test_ru_cache_is_reused_without_a_request() -> None:
    config = build_parcel_config()

    class Store:
        def cache_get(self, key: str, *, now: int | None = None) -> Any:
            assert key == f"plans:{KRZESZOWICE_PARCEL}"
            return {
                "groups": {
                    "mpzp": {
                        "label": "miejscowy plan",
                        "status": "binding",
                        "plans": [
                            {
                                "id": "42",
                                "title": "Plan (uchwała nr V/5/2020)",
                                "status": "binding",
                                "validFrom": "2020-01-01",
                                "url": "https://ru.test/42",
                            }
                        ],
                    }
                }
            }

    client = ExplodingClient()
    rows = resolve_listing_plans(
        plan_config(),
        config,
        client,
        candidate(),
        now=1_800_000_000_000,
        store=Store(),
    )

    assert [row["plan_key"] for row in rows] == ["42"]
    assert client.calls == []


# ---------------------------------------------------------------------------
# Gmina WFS
# ---------------------------------------------------------------------------


def test_gmina_mapping_uses_stable_keys() -> None:
    config = plan_config(plan_source(kind="mpzp"))

    rows = resolve_listing_plans(
        config,
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert [row["plan_key"] for row in rows] == [STABLE_2014, STABLE_2017]
    for row in rows:
        assert row["kind"] == "mpzp"
        assert row["role"] == "binding"
        assert row["status"] == "prawnie wiążący lub realizowany"
        assert row["source"] == GMINA_SOURCE
        assert row["method"] == "coverage_only"
        assert row["confidence"] == "high"
        assert "_2026" not in row["plan_key"]
    assert rows[1]["valid_from"] == "2017-12-07"


def test_mpzp_and_pog_are_resolved_independently() -> None:
    config = plan_config(plan_source(kind="mpzp"), plan_source(kind="pog"))

    rows = resolve_listing_plans(
        config,
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(pog=POG_GML.encode()),
    )

    kinds = {row["kind"]: row for row in rows if row["source"] == GMINA_SOURCE}
    assert set(kinds) == {"mpzp", "pog"}
    assert kinds["pog"]["role"] == "project"
    assert kinds["pog"]["plan_key"] == "PL.ZIPPZP.10249_120606-POG_2025_12_XII_9001"
    assert kinds["pog"]["valid_from"] == "2025-06-01"


def test_gmina_status_label_obowiazujacy_maps_to_binding() -> None:
    body = POG_GML.replace("w opracowaniu", "obowiązujący")

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="pog")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(pog=body.encode()),
    )

    assert len(rows) == 1
    assert rows[0]["role"] == "binding"
    assert rows[0]["status"] == "obowiązujący"
    assert rows[0]["confidence"] == "high"


def test_gmina_source_without_wfs_is_skipped() -> None:
    config = plan_config(
        plan_source(kind="mpzp", wfs=None),
        plan_source(kind="pog", wfs="https://pog.test/wfs", adapter="igeomap-wfs"),
    )

    assert gmina_wfs_sources(config, "120606") == [("pog", "https://pog.test/wfs")]
    assert gmina_wfs_sources(config, "999999") == []


def test_gison_is_preferred_over_other_adapters() -> None:
    config = plan_config(
        plan_source(kind="mpzp", wfs="https://other.test/wfs", adapter="other-wfs", source_id="1"),
        plan_source(kind="mpzp", wfs=WFS_URL, adapter="gison-wfs", source_id="2"),
    )

    assert gmina_wfs_sources(config, "120606") == [("mpzp", WFS_URL)]


def test_vector_zone_is_attached_only_when_unambiguous() -> None:
    rows = resolve_listing_plans(
        plan_config(plan_source(kind="pog")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(pog=POG_GML.encode(), zones=ZONE_GML.encode()),
    )

    assert len(rows) == 1
    assert rows[0]["zone_symbol"] == "MN"
    assert rows[0]["zone_label"] == "1MN"
    assert rows[0]["method"] == "coverage_only"
    assert rows[0]["buildable_pct"] is None


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------


def test_ru_duplicate_of_gmina_act_is_dropped_but_kinds_stay_separate() -> None:
    client = FakeParcelClient(
        ru_payload(
            ru_mpzp(
                act_id=555,
                title="Miejscowy plan (uchwała nr XXXVII/458/2017)",
            ),
            ru_pog(
                act_id=19613,
                title="Plan ogólny (uchwała nr XXXVII/458/2017)",
            ),
        )
    )
    config = plan_config(plan_source(kind="mpzp"))

    rows = resolve_listing_plans(
        config,
        build_parcel_config(),
        client,
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    keys = [row["plan_key"] for row in rows]
    assert "555" not in keys
    assert STABLE_2017 in keys
    mpzp_sources = {row["source"] for row in rows if row["kind"] == "mpzp"}
    assert mpzp_sources == {GMINA_SOURCE}
    # The POG has no gmina duplicate, so the RU row survives untouched.
    pog = [row for row in rows if row["kind"] == "pog"]
    assert len(pog) == 1
    assert pog[0]["source"] == RU_SOURCE


# ---------------------------------------------------------------------------
# Overrides
# ---------------------------------------------------------------------------


def test_override_merges_raster_zone_for_173_16() -> None:
    overrides = overrides_from_config()
    assert KRZESZOWICE_PARCEL in overrides

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        overrides=overrides,
        wfs_client=wfs_client(),
    )

    plan = next(row for row in rows if row["plan_key"] == STABLE_2017)
    assert plan["role"] == "binding"
    assert plan["status"] == "prawnie wiążący lub realizowany"
    assert plan["zone_symbol"] == "MN2"
    assert plan["zone_label"] == "zabudowa mieszkaniowa jednorodzinna"
    assert plan["buildable_pct"] == 100.0
    assert plan["method"] == "raster"
    assert plan["confidence"] == "high"
    assert plan["source"] == "gmina WFS + rysunek planu 2017/458"
    assert plan["source_url"].endswith("U_2017_458_XXXVII.pdf")
    assert plan["valid_from"] == "2017-12-07"


def test_override_creates_a_row_when_services_return_nothing() -> None:
    overrides = overrides_from_config()

    rows = resolve_listing_plans(
        plan_config(),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        overrides=overrides,
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "mpzp"
    assert row["plan_key"] == STABLE_2017
    assert row["buildable_pct"] == 100.0
    assert row["method"] == "raster"


def test_override_validation() -> None:
    with pytest.raises(ConfigError, match="method"):
        parse_plan_overrides({"p": [{"kind": "mpzp", "method": "vibes"}]})
    with pytest.raises(ConfigError, match="buildable_pct"):
        parse_plan_overrides({"p": [{"kind": "mpzp", "buildable_pct": 140}]})
    with pytest.raises(ConfigError, match="Unknown keys"):
        parse_plan_overrides({"p": [{"kind": "mpzp", "colour": "red"}]})


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------


def test_all_sources_failing_raises() -> None:
    with pytest.raises(PlanResolveError):
        resolve_listing_plans(
            plan_config(),
            build_parcel_config(),
            ExplodingClient(),
            candidate(),
            now=1_700_000_000_000,
        )


def test_one_source_failing_still_returns_rows() -> None:
    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp")),
        build_parcel_config(),
        ExplodingClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert {row["kind"] for row in rows} == {"mpzp"}
    assert all(row["source"] == GMINA_SOURCE for row in rows)


def test_failed_gmina_lookup_with_empty_ru_does_not_erase_rows() -> None:
    failing_wfs = httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(500, text="boom"))
    )

    with pytest.raises(PlanResolveError):
        resolve_listing_plans(
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            FakeParcelClient(),
            candidate(),
            now=1_700_000_000_000,
            wfs_client=failing_wfs,
        )


# ---------------------------------------------------------------------------
# Database writer
# ---------------------------------------------------------------------------

PLAN_SCHEMA = """
CREATE TABLE listing (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    property_type TEXT,
    parcel_id TEXT,
    lat REAL,
    lng REAL,
    parcel_facts TEXT
);
CREATE TABLE listing_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT NOT NULL,
    listing_id INTEGER NOT NULL,
    plan_key TEXT NOT NULL,
    kind TEXT NOT NULL,
    role TEXT NOT NULL,
    status TEXT,
    zone_symbol TEXT,
    zone_label TEXT,
    buildable_pct REAL,
    method TEXT,
    confidence TEXT,
    source TEXT,
    source_url TEXT,
    valid_from TEXT,
    valid_to TEXT,
    observed_at INTEGER,
    created_at INTEGER NOT NULL DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)),
    UNIQUE (listing_id, plan_key)
);
"""


def database(tmp_path: Path) -> Database:
    path = tmp_path / "plans.db"
    connection = sqlite3.connect(path)
    connection.executescript(PLAN_SCHEMA)
    connection.commit()
    connection.close()
    return Database(path)


def plan_row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "plan_key": "PL.ZIPPZP.6066_120606-MPZP_2017_458_XXXVII_14120",
        "kind": "mpzp",
        "role": "binding",
        "status": "prawnie wiążący lub realizowany",
        "zone_symbol": "MN2",
        "zone_label": "zabudowa mieszkaniowa jednorodzinna",
        "buildable_pct": 100,
        "method": "raster",
        "confidence": "high",
        "source": GMINA_SOURCE,
        "source_url": "https://example.test/plan.pdf",
        "valid_from": "2017-12-07",
        "valid_to": None,
        "observed_at": 1_700_000_000_000,
    }
    row.update(overrides)
    return row


def test_iter_plan_candidates_skips_fresh_and_foreign_rows(tmp_path: Path) -> None:
    with database(tmp_path) as db:
        db.conn.executemany(
            """
            INSERT INTO listing (property_type, parcel_id, lat, lng)
            VALUES (?, ?, ?, ?)
            """,
            [
                ("plot", KRZESZOWICE_PARCEL, 50.1, 19.6),
                ("plot", None, 50.1, 19.6),
                ("plot", "120606_4.0020.174/16", None, None),
                ("flat", "120606_4.0020.175/16", 50.1, 19.6),
            ],
        )
        db.conn.commit()
        db.replace_listing_plans(1, [plan_row()], now=1_700_000_000_000)

        assert db.count_plan_candidates() == 1
        assert db.iter_plan_candidates(before=1_700_000_000_000) == []
        stale = db.iter_plan_candidates(before=1_700_000_000_001)
        assert [int(row["id"]) for row in stale] == [1]
        forced = db.iter_plan_candidates(
            before=1_700_000_000_000,
            force_parcel_ids=[KRZESZOWICE_PARCEL],
        )
        assert [int(row["id"]) for row in forced] == [1]


def test_replace_listing_plans_is_idempotent_and_deduplicates(tmp_path: Path) -> None:
    with database(tmp_path) as db:
        db.conn.execute(
            "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, ?, ?)",
            (KRZESZOWICE_PARCEL, 50.1, 19.6),
        )
        db.conn.commit()

        written = db.replace_listing_plans(
            1,
            [plan_row(), plan_row(zone_symbol="MN3")],
            now=1_700_000_000_000,
        )
        assert written == 1
        row = db.conn.execute("SELECT * FROM listing_plan").fetchone()
        assert row["zone_symbol"] == "MN3"
        assert row["observed_at"] == 1_700_000_000_000
        assert row["created_at"] > 0

        assert db.replace_listing_plans(1, [], now=1_700_000_000_001) == 0
        assert db.conn.execute("SELECT count(*) AS n FROM listing_plan").fetchone()["n"] == 0


def test_replace_listing_plans_rejects_invalid_rows(tmp_path: Path) -> None:
    with database(tmp_path) as db:
        with pytest.raises(ValueError, match="role"):
            db.replace_listing_plans(1, [plan_row(role="overlord")])
        with pytest.raises(ValueError, match="buildable_pct"):
            db.replace_listing_plans(1, [plan_row(buildable_pct=120)])


def test_refresh_plans_writes_rows_then_skips_fresh(tmp_path: Path) -> None:
    with database(tmp_path) as db:
        db.conn.execute(
            "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, ?, ?)",
            (KRZESZOWICE_PARCEL, 50.135, 19.633),
        )
        db.conn.commit()

        now = 1_700_000_000_000
        report = refresh_plans(
            db,
            None,
            FakeParcelClient(),
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            limit=5,
            now=now,
            overrides=overrides_from_config(),
            wfs_client=wfs_client(),
        )

        assert report["processed"] == 1
        assert report["failed"] == 0
        assert report["rows"] == 2
        rows = db.conn.execute(
            "SELECT plan_key, kind, role, zone_symbol, buildable_pct, method "
            "FROM listing_plan ORDER BY plan_key"
        ).fetchall()
        assert [row["plan_key"] for row in rows] == [STABLE_2014, STABLE_2017]
        override = rows[1]
        assert override["zone_symbol"] == "MN2"
        assert override["buildable_pct"] == 100.0
        assert override["method"] == "raster"

        again = refresh_plans(
            db,
            None,
            FakeParcelClient(),
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            limit=5,
            now=now + 60_000,
            overrides={},
            wfs_client=wfs_client(),
        )
        assert again["due"] == 0
        assert again["processed"] == 0


def test_refresh_plans_dry_run_does_not_touch_network(tmp_path: Path) -> None:
    with database(tmp_path) as db:
        db.conn.execute(
            "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, ?, ?)",
            (KRZESZOWICE_PARCEL, 50.135, 19.633),
        )
        db.conn.commit()

        report = refresh_plans(
            db,
            None,
            ExplodingClient(),
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            limit=5,
            dry_run=True,
            now=1_700_000_000_000,
            overrides={},
        )

        assert report["dry_run"] is True
        assert report["due"] == 1
        assert report["processed"] == 0
        assert db.conn.execute("SELECT count(*) AS n FROM listing_plan").fetchone()["n"] == 0
