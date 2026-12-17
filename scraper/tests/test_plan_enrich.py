"""Plan document resolution and ``listing_plan`` writer tests (no network)."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from plaszczaki_scraper.config import ConfigError, repo_root
from plaszczaki_scraper.db import Database
from plaszczaki_scraper.parcels.config import parse_parcels_config
from plaszczaki_scraper.parcels.store import ParcelStore
from plaszczaki_scraper.plans import enrich
from plaszczaki_scraper.plans.bip import BipSource, BipSourceKind
from plaszczaki_scraper.plans.config import (
    PlanDefaults,
    PlanSourceConfig,
    PlanSourcesConfig,
    PlanVoivodeship,
)
from plaszczaki_scraper.plans.declared import DeclaredSource
from plaszczaki_scraper.plans.emapa_pog import PogEntry
from plaszczaki_scraper.plans.enrich import (
    BIP_SOURCE,
    DECLARED_SOURCE,
    EMAPA_SOURCE,
    GMINA_SOURCE,
    GMINA_WMS_SOURCE,
    KIMPZP_SOURCE,
    KRAKOW_SOURCE,
    RU_SOURCE,
    PlanCandidate,
    PlanResolveError,
    build_plan_coverage,
    gmina_sources,
    load_plan_overrides,
    parse_plan_overrides,
    refresh_plans,
    resolve_listing_plans,
)
from plaszczaki_scraper.plans.gison import (
    MPZP_LAYER,
    POG_LAYER,
    ZONE_LAYER,
    PlanAct,
    PlanKind,
    PlanZone,
)
from plaszczaki_scraper.plans.krakow import KRAKOW_WFS_URL, KrakowPlan
from plaszczaki_scraper.plans.national import NationalPlan
from plaszczaki_scraper.plans.wms import PlanSourceDiagnostic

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
    wms: str | None = None,
    adapter: str = "gison-wfs",
    provider: str = "gison",
    source_id: str = "PL.ZIPPZP.6066",
) -> PlanSourceConfig:
    services: dict[str, tuple[str, ...]] = {}
    if wfs:
        services["wfs"] = (wfs,)
    if wms:
        services["wms"] = (wms,)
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
        provider=provider,
        adapter=adapter,
        services=services,
        data_zgloszenia=None,
        data_dodania=None,
    )


def plan_config(*sources: PlanSourceConfig) -> PlanSourcesConfig:
    return PlanSourcesConfig(
        generated_at="2026-12-01T00:00:00Z",
        defaults=PlanDefaults(rps=1000.0, timeout_seconds=5.0),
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


WFS_CAPABILITIES = b"""<?xml version="1.0" encoding="UTF-8"?>
<wfs:WFS_Capabilities version="2.0.0"
    xmlns:wfs="http://www.opengis.net/wfs/2.0"
    xmlns:ms="http://mapserver.gis.umn.edu/mapserver">
  <wfs:FeatureTypeList>
    <wfs:FeatureType><wfs:Name>ms:app.AktPlanowaniaPrzestrzennego.MPZP</wfs:Name></wfs:FeatureType>
    <wfs:FeatureType><wfs:Name>ms:app.AktPlanowaniaPrzestrzennego.POG</wfs:Name></wfs:FeatureType>
    <wfs:FeatureType><wfs:Name>ms:app.StrefaPlanistyczna</wfs:Name></wfs:FeatureType>
  </wfs:FeatureTypeList>
</wfs:WFS_Capabilities>
"""


def wfs_client(
    *,
    mpzp: bytes | None = None,
    pog: bytes | None = None,
    zones: bytes | None = None,
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("REQUEST") == "GetCapabilities":
            return httpx.Response(200, content=WFS_CAPABILITIES)
        type_name = request.url.params.get("TYPENAMES", "")
        if type_name == ZONE_LAYER:
            return httpx.Response(200, content=zones or b"")
        if type_name == POG_LAYER:
            return httpx.Response(200, content=pog or b"")
        assert type_name == MPZP_LAYER
        return httpx.Response(200, content=mpzp if mpzp is not None else FIXTURE.read_bytes())

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


BIP_HTML = """<!doctype html>
<html><body><ul>
  <li><a href="/plany/pog-projekt.pdf">Plan ogólny gminy Krzeszowice w sporządzeniu - projekt</a></li>
  <li><a href="/plany/mpzp-2017.pdf">Miejscowy plan zagospodarowania przestrzennego uchwalony
      uchwałą nr XXXVII/458/2017</a></li>
</ul></body></html>
"""


def bip_client(body: str = BIP_HTML) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text=body,
            headers={"content-type": "text/html; charset=utf-8"},
        )

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def bip_source(*, kind: str = "both", teryt: str = "120606") -> BipSource:
    return BipSource(
        teryt=teryt,
        gmina="Krzeszowice",
        kind=cast("BipSourceKind", kind),
        url="https://bip.test/plany",
        provider="bip",
        notes="test source",
    )


class FakeGenericWfs:
    """Minimal stand-in for the concurrently delivered generic WFS module."""

    def __init__(
        self,
        *,
        acts: list[PlanAct] | None = None,
        zones: list[PlanZone] | None = None,
        error: Exception | None = None,
        by_url: dict[str, list[PlanAct]] | None = None,
    ) -> None:
        self.acts = acts or []
        self.zones = zones or []
        self.error = error
        self.by_url = by_url or {}
        self.calls: list[tuple[str, str, str]] = []

    def resolve_plans(
        self,
        client: httpx.Client,
        wfs_url: str,
        *,
        bbox_3857: tuple[float, float, float, float],
        kind: str,
        limit: int = 100,
        **_: Any,
    ) -> list[PlanAct]:
        self.calls.append(("plans", wfs_url, kind))
        if self.error is not None:
            raise self.error
        return list(self.by_url.get(wfs_url, self.acts))

    def resolve_zones(
        self,
        client: httpx.Client,
        wfs_url: str,
        *,
        bbox_3857: tuple[float, float, float, float],
        limit: int = 200,
        **_: Any,
    ) -> list[PlanZone]:
        self.calls.append(("zones", wfs_url, ""))
        return list(self.zones)


def act(
    *,
    act_id: str = "PL.ZIPPZP.6066_120606-MPZP_2017_458_XXXVII_14120",
    title: str = "Miejscowy plan (uchwała nr XXXVII/458/2017)",
    uchwala: str | None = "XXXVII/458/2017",
    status: str = "obowiązujący",
    kind: str = "mpzp",
    source_url: str = WFS_URL,
    valid_from: str | None = "2017-12-07",
) -> PlanAct:
    return PlanAct(
        id=act_id,
        title=title,
        uchwala=uchwala,
        status=status,
        valid_from=valid_from,
        valid_to=None,
        kind=cast("PlanKind", kind),
        source_url=source_url,
    )


@pytest.fixture(autouse=True)
def _disable_generic_wfs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep GISon compatibility tests deterministic; generic tests opt back in."""
    monkeypatch.setattr(enrich, "generic_wfs", None)
    monkeypatch.setattr(enrich, "load_bip_sources", lambda: [])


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
        assert row["method"] == "vector"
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


def test_gmina_sources_lists_every_service_deduped() -> None:
    config = plan_config(
        plan_source(
            kind="mpzp",
            wfs=None,
            wms="https://wms.test/plan",
            adapter="other-wms",
            provider="other",
        ),
        plan_source(
            kind="mpzp",
            wfs="https://other.test/wfs",
            wms="https://wms.test/plan/",
            adapter="other-wfs",
            provider="other",
            source_id="2",
        ),
        plan_source(
            kind="pog",
            wfs="https://pog.test/wfs",
            adapter="igeomap-wfs",
            provider="igeomap",
            source_id="3",
        ),
    )

    refs = gmina_sources(config, "120606", "mpzp")
    assert [(ref.service, ref.url) for ref in refs] == [
        ("wfs", "https://other.test/wfs"),
        ("wms", "https://wms.test/plan"),
    ]
    assert refs[0].provider == "other"
    assert gmina_sources(config, "120606", "pog")[0].adapter == "igeomap-wfs"
    assert gmina_sources(config, "999999", "mpzp") == []


def test_gmina_sources_are_not_limited_to_gison() -> None:
    config = plan_config(
        plan_source(
            kind="mpzp",
            wfs="https://other.test/wfs",
            adapter="other-wfs",
            provider="other",
            source_id="1",
        ),
        plan_source(
            kind="mpzp",
            wfs=WFS_URL,
            adapter="gison-wfs",
            source_id="2",
        ),
    )

    assert {ref.url for ref in gmina_sources(config, "120606", "mpzp")} == {
        "https://other.test/wfs",
        WFS_URL,
    }


def test_generic_wfs_is_preferred_over_gison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generic = FakeGenericWfs(acts=[act(act_id="generic-plan", source_url="https://generic.test")])
    monkeypatch.setattr(enrich, "generic_wfs", generic)

    def fail_gison(*_: Any, **__: Any) -> list[PlanAct]:
        raise AssertionError("GISon fallback must not run when the generic WFS answers")

    monkeypatch.setattr(enrich, "gison_resolve_plans", fail_gison)

    rows = resolve_listing_plans(
        plan_config(
            plan_source(
                wfs="https://generic.test/wfs",
                adapter="other-wfs",
                provider="other",
            )
        ),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert [row["plan_key"] for row in rows] == ["generic-plan"]
    assert rows[0]["source"] == GMINA_SOURCE
    assert rows[0]["method"] == "vector"
    assert generic.calls[0][0] == "plans"
    assert generic.calls[0][2] == "mpzp"


def test_generic_wfs_error_falls_back_to_gison(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generic = FakeGenericWfs(error=RuntimeError("not an APP WFS"))
    monkeypatch.setattr(enrich, "generic_wfs", generic)

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert [row["plan_key"] for row in rows] == [STABLE_2014, STABLE_2017]
    assert all(row["method"] == "vector" for row in rows)


def test_wms_is_used_when_no_wfs_source(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, str, str]] = []

    def fake_wms(
        client: httpx.Client,
        url: str,
        *,
        lat: float,
        lng: float,
        kind: str,
        timeout: float = 30,
        provider: str = "wms",
        diagnostics: list[PlanSourceDiagnostic] | None = None,
        cache: Any = None,
    ) -> list[PlanAct]:
        calls.append((url, kind, provider))
        assert lat == pytest.approx(50.135)
        assert lng == pytest.approx(19.633)
        if diagnostics is not None:
            diagnostics.append(PlanSourceDiagnostic(provider, url, "ok", "1 act"))
        return [act(act_id="wms-plan", source_url=url)]

    monkeypatch.setattr(enrich, "resolve_wms_plans", fake_wms)

    rows = resolve_listing_plans(
        plan_config(
            plan_source(
                wfs=None,
                wms="https://wms.test/mpzp",
                adapter="other-wms",
                provider="other",
            )
        ),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert calls == [("https://wms.test/mpzp", "mpzp", "other")]
    assert [row["plan_key"] for row in rows] == ["wms-plan"]
    assert rows[0]["source"] == GMINA_WMS_SOURCE
    assert rows[0]["method"] == "coverage_only"
    assert rows[0]["confidence"] == "medium"


def test_wms_is_skipped_when_wfs_returns_acts(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_wms(*_: Any, **__: Any) -> list[PlanAct]:
        raise AssertionError("WMS must not run when a WFS already answered")

    monkeypatch.setattr(enrich, "resolve_wms_plans", fail_wms)

    rows = resolve_listing_plans(
        plan_config(plan_source(wms="https://wms.test/mpzp")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert {row["source"] for row in rows} == {GMINA_SOURCE}


def test_bip_is_the_last_fallback_for_an_empty_kind() -> None:
    diagnostics: list[PlanSourceDiagnostic] = []

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="pog", wfs=None)),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=bip_client(),
        diagnostics=diagnostics,
        bip_sources=[bip_source(kind="pog")],
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["kind"] == "pog"
    assert row["role"] == "project"
    assert row["status"] == "projekt"
    assert row["source"] == BIP_SOURCE
    assert row["source_url"].endswith("/plany/pog-projekt.pdf")
    assert row["method"] == "declared"
    assert row["confidence"] == "low"
    assert row["plan_key"].startswith("bip:")
    assert row["zone_symbol"] is None
    assert row["zone_label"] is not None
    assert "Plan ogólny" in row["zone_label"]
    assert row["buildable_pct"] is None
    assert (BIP_SOURCE, "ok") in {(item.provider, item.status) for item in diagnostics}


def test_bip_marks_an_adopted_act_as_binding() -> None:
    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp", wfs=None)),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=bip_client(),
        bip_sources=[bip_source(kind="mpzp")],
    )

    assert len(rows) == 1
    assert rows[0]["kind"] == "mpzp"
    assert rows[0]["role"] == "binding"
    assert rows[0]["status"] == "uchwalony"
    assert rows[0]["method"] == "declared"


def test_bip_does_not_run_when_the_registry_has_an_act(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_bip(*_: Any, **__: Any) -> Any:
        raise AssertionError("BIP must not run when the registry already has an act")

    monkeypatch.setattr(enrich, "discover_bip", fail_bip)
    client = FakeParcelClient(ru_payload(ru_mpzp(act_id=555)))

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp", wfs=None)),
        build_parcel_config(),
        client,
        candidate(),
        now=1_700_000_000_000,
        wfs_client=bip_client(),
        bip_sources=[bip_source(kind="mpzp")],
    )

    assert [row["plan_key"] for row in rows] == ["555"]
    assert rows[0]["source"] == RU_SOURCE


def test_wfs_data_wins_over_bip(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_bip(*_: Any, **__: Any) -> Any:
        raise AssertionError("BIP must not run when a WFS already answered")

    monkeypatch.setattr(enrich, "discover_bip", fail_bip)

    rows = resolve_listing_plans(
        plan_config(plan_source(wfs=WFS_URL)),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
        bip_sources=[bip_source(kind="both")],
    )

    assert rows
    assert {row["source"] for row in rows} == {GMINA_SOURCE}


def test_wms_data_wins_over_bip(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_bip(*_: Any, **__: Any) -> Any:
        raise AssertionError("BIP must not run when a WMS already answered")

    monkeypatch.setattr(enrich, "discover_bip", fail_bip)
    monkeypatch.setattr(
        enrich,
        "resolve_wms_plans",
        lambda *_, **__: [act(act_id="wms-plan", source_url="https://wms.test/mpzp")],
    )

    rows = resolve_listing_plans(
        plan_config(plan_source(wfs=None, wms="https://wms.test/mpzp")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
        bip_sources=[bip_source(kind="both")],
    )

    assert [row["plan_key"] for row in rows] == ["wms-plan"]
    assert rows[0]["source"] == GMINA_WMS_SOURCE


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
    assert rows[0]["method"] == "vector"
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


def test_two_wfs_sources_dedupe_and_keep_the_richer_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generic = FakeGenericWfs(
        by_url={
            "https://a.test/wfs": [
                act(act_id="same-plan", status="", source_url="https://a.test", valid_from=None)
            ],
            "https://b.test/wfs": [
                act(
                    act_id="same-plan",
                    status="obowiązujący",
                    source_url="https://b.test",
                    valid_from="2017-12-07",
                )
            ],
        }
    )
    monkeypatch.setattr(enrich, "generic_wfs", generic)
    config = plan_config(
        plan_source(
            wfs="https://a.test/wfs",
            adapter="other-wfs",
            provider="a",
            source_id="1",
        ),
        plan_source(
            wfs="https://b.test/wfs",
            adapter="other-wfs",
            provider="b",
            source_id="2",
        ),
    )

    rows = resolve_listing_plans(
        config,
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert len(rows) == 1
    assert rows[0]["plan_key"] == "same-plan"
    assert rows[0]["valid_from"] == "2017-12-07"
    assert rows[0]["source_url"] == "https://a.test"


def test_wms_row_is_richer_than_the_registry_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = FakeParcelClient(
        ru_payload(
            ru_mpzp(
                act_id=555,
                title="Miejscowy plan (uchwała nr XXXVII/458/2017)",
                status="prawnie wiążący lub realizowany",
            )
        )
    )
    monkeypatch.setattr(
        enrich,
        "resolve_wms_plans",
        lambda *_, **__: [act(act_id="wms-plan", source_url="https://wms.test/mpzp")],
    )

    rows = resolve_listing_plans(
        plan_config(
            plan_source(
                wfs=None,
                wms="https://wms.test/mpzp",
                adapter="other-wms",
                provider="other",
            )
        ),
        build_parcel_config(),
        client,
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
    )

    assert len(rows) == 1
    assert rows[0]["plan_key"] == "wms-plan"
    assert rows[0]["source"] == GMINA_WMS_SOURCE
    assert rows[0]["method"] == "coverage_only"


def test_resolution_diagnostics_name_each_source() -> None:
    diagnostics: list[PlanSourceDiagnostic] = []

    resolve_listing_plans(
        plan_config(plan_source(kind="mpzp")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        wfs_client=wfs_client(),
        diagnostics=diagnostics,
    )

    outcomes = {(item.provider, item.status) for item in diagnostics}
    assert (RU_SOURCE, "empty") in outcomes
    assert ("gison", "ok") in outcomes
    assert all(item.url for item in diagnostics)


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
    listing_facts TEXT,
    plot_buildability TEXT,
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
    details TEXT,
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
        assert report["diagnostics"]["by_status"] == {"ok": 1, "empty": 1, "error": 0}
        assert report["diagnostics"]["by_provider"]["gison"]["ok"] == 1
        assert report["diagnostics"]["by_provider"][RU_SOURCE]["empty"] == 1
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
        assert report["diagnostics"]["by_status"] == {"ok": 0, "empty": 0, "error": 0}
        assert db.conn.execute("SELECT count(*) AS n FROM listing_plan").fetchone()["n"] == 0


def test_refresh_plans_records_bip_diagnostics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(enrich, "load_bip_sources", lambda: [bip_source(kind="pog")])
    with database(tmp_path) as db:
        db.conn.execute(
            "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, ?, ?)",
            (KRZESZOWICE_PARCEL, 50.135, 19.633),
        )
        db.conn.commit()

        report = refresh_plans(
            db,
            None,
            FakeParcelClient(),
            plan_config(plan_source(kind="pog", wfs=None)),
            build_parcel_config(),
            limit=5,
            now=1_700_000_000_000,
            overrides={},
            wfs_client=bip_client(),
        )

        assert report["processed"] == 1
        assert report["rows"] == 1
        assert report["diagnostics"]["by_provider"][BIP_SOURCE]["ok"] == 1
        row = db.conn.execute("SELECT kind, role, method, source FROM listing_plan").fetchone()
        assert dict(row) == {
            "kind": "pog",
            "role": "project",
            "method": "declared",
            "source": BIP_SOURCE,
        }


def test_plan_coverage_counts_plots_and_rows(tmp_path: Path) -> None:
    with database(tmp_path) as db:
        db.conn.executemany(
            "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES (?, ?, ?, ?)",
            [
                ("plot", KRZESZOWICE_PARCEL, 50.135, 19.633),
                ("plot", "120606_4.0020.174/16", None, None),
                ("flat", "120606_4.0020.175/16", 50.1, 19.6),
            ],
        )
        db.conn.commit()
        db.replace_listing_plans(
            1,
            [
                plan_row(),
                plan_row(
                    plan_key="PL.ZIPPZP.6066_120606-MPZP_2014_532_XLV_14116",
                    role="archived",
                    source=GMINA_WMS_SOURCE,
                ),
            ],
            now=1_700_000_000_000,
        )

        coverage = db.plan_coverage()

    assert coverage["plot_listings"] == 2
    assert coverage["plot_listings_with_parcel"] == 2
    assert coverage["plot_listings_with_coords"] == 1
    assert coverage["listings_with_plan_rows"] == 1
    assert coverage["plot_listings_with_plan_rows"] == 1
    assert coverage["plan_rows"] == 2
    assert coverage["plan_rows_by_kind"] == {"mpzp": 2}
    assert coverage["plan_rows_by_kind_role"] == {"mpzp": {"archived": 1, "binding": 1}}
    assert coverage["plan_rows_by_source"] == {GMINA_SOURCE: 1, GMINA_WMS_SOURCE: 1}


def test_build_plan_coverage_includes_source_matrix() -> None:
    report = build_plan_coverage(
        plan_config(
            plan_source(kind="mpzp", wms="https://wms.test/plan"),
            plan_source(kind="pog", wfs="https://pog.test/wfs", adapter="igeomap-wfs"),
        ),
        {"plot_listings": 0},
    )

    assert report["database"] == {"plot_listings": 0}
    matrix = report["sources"]["matrix"]
    mpzp = next(row for row in matrix if row["kind"] == "mpzp")
    pog = next(row for row in matrix if row["kind"] == "pog")
    assert mpzp["services"]["wfs"] == 1
    assert mpzp["services"]["wms"] == 1
    assert pog["adapter"] == "igeomap-wfs"


def test_refresh_plans_resolves_one_parcel_once_for_parallel_workers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_resolve(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        listing = args[3]
        calls.append(str(listing.parcel_id))
        return [plan_row()]

    monkeypatch.setattr(enrich, "resolve_listing_plans", fake_resolve)
    with database(tmp_path) as db:
        for lat, lng in ((50.135, 19.633), (50.136, 19.634)):
            db.conn.execute(
                "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, ?, ?)",
                (KRZESZOWICE_PARCEL, lat, lng),
            )
        db.conn.commit()

        report = refresh_plans(
            db,
            None,
            FakeParcelClient(),
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            limit=10,
            now=1_700_000_000_000,
            overrides={},
            workers=4,
        )

        assert calls == [KRZESZOWICE_PARCEL]
        assert report["groups"] == 1
        assert report["workers"] == 4
        assert report["processed"] == 2
        assert report["rows"] == 2
        counts = {
            int(row["listing_id"]): int(row["n"])
            for row in db.conn.execute(
                "SELECT listing_id, count(*) AS n FROM listing_plan GROUP BY listing_id"
            ).fetchall()
        }
        assert sorted(counts.values()) == [1, 1]


def test_refresh_plans_parallel_handles_distinct_parcels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    def fake_resolve(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        calls.append(str(args[3].parcel_id))
        return []

    monkeypatch.setattr(enrich, "resolve_listing_plans", fake_resolve)
    with database(tmp_path) as db:
        db.conn.executemany(
            "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, 50.1, 19.6)",
            [(KRZESZOWICE_PARCEL,), ("120606_4.0020.99/1",)],
        )
        db.conn.commit()

        report = refresh_plans(
            db,
            None,
            FakeParcelClient(),
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            limit=10,
            now=1_700_000_000_000,
            overrides={},
            workers=4,
        )

    assert sorted(calls) == sorted([KRZESZOWICE_PARCEL, "120606_4.0020.99/1"])
    assert report["groups"] == 2
    assert report["processed"] == 2


def test_refresh_plans_workers_open_the_callers_store_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths: list[Path] = []

    def fake_resolve(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        paths.append(kwargs["store"].path)
        return [plan_row()]

    monkeypatch.setattr(enrich, "resolve_listing_plans", fake_resolve)
    custom_path = tmp_path / "custom" / "parcel.db"
    with database(tmp_path) as db, ParcelStore(custom_path) as store:
        for lat, lng in ((50.135, 19.633), (50.136, 19.634)):
            db.conn.execute(
                "INSERT INTO listing (property_type, parcel_id, lat, lng) VALUES ('plot', ?, ?, ?)",
                (KRZESZOWICE_PARCEL, lat, lng),
            )
        db.conn.commit()

        report = refresh_plans(
            db,
            store,
            FakeParcelClient(),
            plan_config(plan_source(kind="mpzp")),
            build_parcel_config(),
            limit=10,
            now=1_700_000_000_000,
            overrides={},
            workers=4,
        )

    assert report["processed"] == 2
    assert paths
    assert set(paths) == {custom_path}


def test_krakow_districts_use_the_city_wfs_with_a_zone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_krakow(*args: Any, **kwargs: Any) -> list[KrakowPlan]:
        return [
            KrakowPlan(
                plan_key="krakow:morelowa",
                title="MORELOWA",
                zone_symbol="MN.1",
                zone_label="Tereny zabudowy mieszkaniowej jednorodzinnej",
                valid_from="2021-11-13",
                source_url=KRAKOW_WFS_URL,
            )
        ]

    monkeypatch.setattr(enrich, "resolve_krakow_plans", fake_krakow)

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp")),
        build_parcel_config(),
        FakeParcelClient(),
        candidate("126104_9.0007.109/13"),
        now=1_700_000_000_000,
        overrides={},
        wfs_client=wfs_client(),
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["source"] == KRAKOW_SOURCE
    assert row["zone_symbol"] == "MN.1"
    assert row["zone_label"].startswith("Tereny zabudowy")
    assert row["method"] == "vector"
    assert row["confidence"] == "high"


def test_national_kimpzp_fills_a_gap_before_bip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        enrich,
        "resolve_kimpzp",
        lambda *args, **kwargs: [
            NationalPlan(
                kind="mpzp",
                plan_key="kimpzp:lxx-1962-21",
                title="MORELOWA",
                zone_symbol="MN.1",
                zone_label="Tereny zabudowy mieszkaniowej jednorodzinnej",
                valid_from="2021-11-13",
                source_url="https://www.bip.krakow.pl/?dok_id=146283",
                uchwala="LXX/1962/21",
            )
        ],
    )
    diagnostics: list[PlanSourceDiagnostic] = []

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp", wfs=None)),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        overrides={},
        wfs_client=bip_client(),
        diagnostics=diagnostics,
        bip_sources=[bip_source(kind="mpzp")],
    )

    assert len(rows) == 1
    assert rows[0]["source"] == KIMPZP_SOURCE
    assert rows[0]["zone_symbol"] == "MN.1"
    providers = [item.provider for item in diagnostics]
    assert KIMPZP_SOURCE in providers
    assert BIP_SOURCE not in providers


def test_emapa_pog_project_fills_a_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        enrich,
        "_POG_DIRECTORY",
        {
            "120606": PogEntry(
                teryt="120606",
                slug="krzeszowice",
                status="projekt",
                title="Plan ogólny gminy Krzeszowice",
            )
        },
    )

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="pog", wfs=None)),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        overrides={},
        wfs_client=wfs_client(),
    )

    assert len(rows) == 1
    assert rows[0]["kind"] == "pog"
    assert rows[0]["role"] == "project"
    assert rows[0]["source"] == EMAPA_SOURCE
    assert rows[0]["status"] == "w opracowaniu"
    assert rows[0]["method"] == "declared"


def test_declared_project_fills_a_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        enrich,
        "_DECLARED_SOURCES",
        [
            DeclaredSource(
                teryt="120606",
                kind="mpzp",
                role="project",
                title="Projekt MPZP gminy Krzeszowice",
                status="w opracowaniu",
                url="https://bip.example.test/mpzp",
            )
        ],
    )

    rows = resolve_listing_plans(
        plan_config(plan_source(kind="mpzp", wfs=None)),
        build_parcel_config(),
        FakeParcelClient(),
        candidate(),
        now=1_700_000_000_000,
        overrides={},
        wfs_client=wfs_client(),
    )

    assert len(rows) == 1
    assert rows[0]["role"] == "project"
    assert rows[0]["source"] == DECLARED_SOURCE
    assert rows[0]["source_url"] == "https://bip.example.test/mpzp"
