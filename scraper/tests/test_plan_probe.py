"""Read-only plan source probe tests (capabilities fixtures, no network)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from plaszczaki_scraper.plans.config import (
    PlanDefaults,
    PlanSourceConfig,
    PlanSourcesConfig,
)
from plaszczaki_scraper.plans.probe import (
    PROBE_STATUSES,
    ProbeCache,
    fetch_wms_layers,
    main,
    parse_wms_layers,
    probe_all,
    probe_source,
)

FIXTURES = Path(__file__).parent / "fixtures" / "plan-probe"
WFS_URL = "https://vmpzp.igeomap.pl/cgi-bin/plany/120301"
WMS_URL = "https://mpzp.igeomap.pl/cgi-bin/120301"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def make_source(
    source_id: str = "PL.ZIPPZP.6747",
    *,
    kind: str = "mpzp",
    provider: str = "igeomap",
    services: dict[str, tuple[str, ...]] | None = None,
) -> PlanSourceConfig:
    return PlanSourceConfig(
        id=source_id,
        kind=kind,
        voivodeship="malopolskie",
        teryt="120301_3",
        teryt_gmina="120301",
        gmina="Alwernia",
        powiat=None,
        organ="Burmistrz Gminy Alwernia",
        jednostka="Gmina Alwernia",
        regon="351555967",
        numer="6747",
        provider=provider,
        adapter="igeomap-wfs",
        services={} if services is None else services,
        data_zgloszenia=None,
        data_dodania=None,
    )


def make_config(*sources: PlanSourceConfig) -> PlanSourcesConfig:
    return PlanSourcesConfig(
        generated_at="2026-01-01T00:00:00Z",
        defaults=PlanDefaults(rps=1.0, refresh_minutes=1440, timeout_seconds=60.0),
        voivodeships={},
        sources={source.id: source for source in sources},
        coverage={"total": len(sources)},
    )


def capabilities_client(
    *,
    wfs: bytes = b"",
    wms: bytes = b"",
    status: int = 200,
    calls: list[str] | None = None,
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(str(request.url))
        if status != 200:
            return httpx.Response(status, text="service unavailable")
        service = request.url.params.get("SERVICE")
        if service == "WFS":
            return httpx.Response(200, content=wfs)
        if service == "WMS":
            return httpx.Response(200, content=wms)
        return httpx.Response(404, text="unknown service")

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_probe_wfs_ok() -> None:
    source = make_source(services={"wfs": (WFS_URL,)})

    result = probe_source(capabilities_client(wfs=fixture("wfs-capabilities.xml")), source)

    assert result.status == "wfs_ok"
    assert result.wfs_url == WFS_URL
    assert result.wfs_act_types == ("ms:app.AktPlanowaniaPrzestrzennego.MPZP",)
    assert result.wfs_zone_types == ("ms:app.StrefaPlanistyczna",)
    assert result.wms_plan_layers == ()
    assert result.error is None


def test_probe_wms_ok() -> None:
    source = make_source(services={"wms": (WMS_URL,)})

    result = probe_source(capabilities_client(wms=fixture("wms-capabilities.xml")), source)

    assert result.status == "wms_ok"
    assert result.wms_url == WMS_URL
    assert result.wms_plan_layers == ("mpzp_uchwaly", "pog_strefy")
    assert result.wfs_act_types == ()


def test_probe_wfs_empty_falls_back_to_wms() -> None:
    source = make_source(services={"wfs": (WFS_URL,), "wms": (WMS_URL,)})

    result = probe_source(
        capabilities_client(
            wfs=fixture("wfs-unrelated.xml"),
            wms=fixture("wms-capabilities.xml"),
        ),
        source,
    )

    assert result.status == "wms_ok"
    assert result.wfs_url == WFS_URL
    assert result.wms_plan_layers == ("mpzp_uchwaly", "pog_strefy")


def test_probe_empty_when_no_relevant_layer() -> None:
    source = make_source(services={"wfs": (WFS_URL,)})

    result = probe_source(capabilities_client(wfs=fixture("wfs-unrelated.xml")), source)

    assert result.status == "empty"
    assert result.wfs_act_types == ()
    assert result.wfs_zone_types == ()
    assert result.error is None


def test_probe_no_service_skips_network() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover - must not run
        raise AssertionError(f"unexpected request: {request.url}")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    source = make_source(services={})

    result = probe_source(client, source)

    assert result.status == "no_service"
    assert result.wfs_url is None
    assert result.wms_url is None


def test_probe_no_service_when_only_metadata_services() -> None:
    source = make_source(
        services={
            "csw": ("https://metadane.podgik.pl/geonetwork/srv/pol/csw",),
            "atom": ("https://mpzp.igeomap.pl/atom",),
        }
    )

    result = probe_source(capabilities_client(), source)

    assert result.status == "no_service"


def test_probe_error_on_http_failure() -> None:
    source = make_source(services={"wfs": (WFS_URL,)})

    result = probe_source(capabilities_client(status=503), source)

    assert result.status == "error"
    assert result.error is not None
    assert "WFS" in result.error
    assert "503" in result.error


def test_probe_malformed_capabilities_is_empty() -> None:
    source = make_source(services={"wfs": (WFS_URL,)})

    result = probe_source(capabilities_client(wfs=b"<wfs:WFS_Capabilities"), source)

    assert result.status == "empty"


def test_probe_cache_avoids_refetch() -> None:
    calls: list[str] = []
    client = capabilities_client(wfs=fixture("wfs-capabilities.xml"), calls=calls)
    source = make_source(services={"wfs": (WFS_URL,)})
    cache = ProbeCache()

    first = probe_source(client, source, cache=cache)
    second = probe_source(client, source, cache=cache)

    assert first.status == second.status == "wfs_ok"
    assert len(calls) == 1


def test_parse_wms_layers_skips_unrelated() -> None:
    layers = parse_wms_layers(fixture("wms-capabilities.xml"))

    assert layers == ["mpzp_uchwaly", "pog_strefy"]
    assert parse_wms_layers(b"") == []
    assert parse_wms_layers(b"<WMS_Capabilities") == []


def test_fetch_wms_layers_uses_cache() -> None:
    calls: list[str] = []
    client = capabilities_client(wms=fixture("wms-capabilities.xml"), calls=calls)
    cache = ProbeCache().wms

    first = fetch_wms_layers(client, WMS_URL, cache=cache)
    second = fetch_wms_layers(client, WMS_URL, cache=cache)

    assert first == second == ["mpzp_uchwaly", "pog_strefy"]
    assert len(calls) == 1


def test_probe_all_filters_by_kind_and_provider() -> None:
    mpzp = make_source(
        "PL.ZIPPZP.1",
        kind="mpzp",
        provider="igeomap",
        services={"wfs": (WFS_URL,)},
    )
    pog = make_source(
        "PL.ZIPPZP.2",
        kind="pog",
        provider="gison",
        services={"wms": (WMS_URL,)},
    )
    no_service = make_source("PL.ZIPPZP.3", kind="suikzp", provider="none", services={})
    config = make_config(mpzp, pog, no_service)
    client = capabilities_client(
        wfs=fixture("wfs-capabilities.xml"),
        wms=fixture("wms-capabilities.xml"),
    )

    by_kind = probe_all(config, client, kinds=("pog",), rps=1000.0)
    assert by_kind["totals"]["probed"] == 1
    assert by_kind["results"][0]["id"] == "PL.ZIPPZP.2"
    assert by_kind["results"][0]["status"] == "wms_ok"

    by_provider = probe_all(config, client, providers=("igeomap",), rps=1000.0)
    assert by_provider["totals"]["probed"] == 1
    assert by_provider["results"][0]["id"] == "PL.ZIPPZP.1"

    both = probe_all(config, client, kinds=("mpzp",), providers=("gison",), rps=1000.0)
    assert both["totals"]["probed"] == 0
    assert both["results"] == []


def test_probe_all_limit_and_totals() -> None:
    sources = [
        make_source(f"PL.ZIPPZP.{index}", services={"wfs": (WFS_URL,)}) for index in range(3)
    ]
    config = make_config(*sources)

    report = probe_all(
        config,
        capabilities_client(wfs=fixture("wfs-capabilities.xml")),
        limit=2,
        rps=1000.0,
    )

    totals = report["totals"]
    assert totals["selected"] == 3
    assert totals["probed"] == 2
    assert totals["resolvable"] == 2
    assert totals["by_status"] == {
        "wfs_ok": 2,
        "wms_ok": 0,
        "no_service": 0,
        "error": 0,
        "empty": 0,
    }
    assert totals["by_kind"] == {"mpzp": 2, "pog": 0, "suikzp": 0}
    assert totals["by_provider"] == {"igeomap": 2}
    assert len(report["results"]) == 2


def test_probe_all_counts_no_service_without_network() -> None:
    config = make_config(make_source("PL.ZIPPZP.1", services={}), make_source("PL.ZIPPZP.2"))

    report = probe_all(config, capabilities_client(), rps=1000.0)

    assert report["totals"]["by_status"]["no_service"] == 2
    assert report["totals"]["resolvable"] == 0


def test_probe_all_is_json_serializable() -> None:
    config = make_config(make_source(services={"wfs": (WFS_URL,)}))
    report = probe_all(
        config,
        capabilities_client(wfs=fixture("wfs-capabilities.xml")),
        rps=1000.0,
    )

    encoded = json.dumps(report)
    decoded = json.loads(encoded)

    assert decoded["generated_at"].endswith("+00:00")
    assert decoded["config_generated_at"] == "2026-01-01T00:00:00Z"
    assert set(decoded["totals"]["by_status"]) == set(PROBE_STATUSES)
    result = decoded["results"][0]
    assert result["id"] == "PL.ZIPPZP.6747"
    assert result["status"] == "wfs_ok"
    assert result["wfs_act_types"] == ["ms:app.AktPlanowaniaPrzestrzennego.MPZP"]


def test_limit_must_not_be_negative() -> None:
    config = make_config(make_source(services={}))

    with pytest.raises(ValueError, match="limit"):
        probe_all(config, capabilities_client(), limit=-1)


def write_plans_json(path: Path) -> None:
    payload = {
        "metadata": {
            "generated_at": "2026-01-01T00:00:00Z",
            "voivodeships": [{"id": "malopolskie", "name": "małopolskie", "teryt": "12"}],
        },
        "defaults": {"rps": 1.0, "refresh_minutes": 1440, "timeout_seconds": 60.0},
        "sources": [
            {
                "id": "PL.ZIPPZP.1",
                "kind": "mpzp",
                "voivodeship": "malopolskie",
                "teryt": "120301_3",
                "teryt_gmina": "120301",
                "gmina": "Alwernia",
                "organ": "",
                "jednostka": "",
                "regon": "",
                "numer": "",
                "provider": "none",
                "adapter": "none",
                "services": {},
            }
        ],
        "coverage": {"total": 1},
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_main_writes_json_report(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config_path = tmp_path / "plans.json"
    write_plans_json(config_path)
    out_path = tmp_path / "probe.json"

    assert main(["--config", str(config_path), "--out", str(out_path)]) == 0

    decoded = json.loads(out_path.read_text(encoding="utf-8"))
    assert decoded["totals"]["probed"] == 1
    assert decoded["totals"]["by_status"]["no_service"] == 1
    captured = capsys.readouterr()
    assert "Probed 1/1 sources" in captured.out
    assert str(out_path) in captured.out
