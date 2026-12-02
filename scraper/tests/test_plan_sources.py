"""Tests for the EZiUDP plan source registry (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from plaszczaki_scraper.cli import main
from plaszczaki_scraper.config import ConfigError
from plaszczaki_scraper.plans.config import (
    load_plans_config,
    parse_plans_config,
)
from plaszczaki_scraper.plans.eziudp import (
    PLAN_SETS,
    EziudpClient,
    kind_from_zbior,
    parse_entry,
)
from plaszczaki_scraper.plans.sources import (
    VOIVODESHIPS,
    build_payload,
    classify_service_url,
    collect_sources,
    coverage_summary,
    dedupe_sources,
    gmina_from_jednostka,
    gmina_from_obszar,
    normalize_entries,
    normalize_entry,
    provider_for_url,
    split_services,
)

MPZP = "Zbiór danych przestrzennych dla miejscowych planów zagospodarowania przestrzennego (MPZP)"
POG = "Zbiór danych przestrzennych dla planu ogólnego gminy (POG)"
SUIKZP = (
    "Zbiór danych przestrzennych dla studium uwarunkowań i kierunków "
    "zagospodarowania przestrzennego (SUiKZP)"
)
BDOT = "Baza Danych Obiektów Topograficznych (BDOT500)"


def raw_entry(
    *,
    teryt: str = "121013_3",
    zbior: str = MPZP,
    idiip: str = "PL.ZIPPZP.2120",
    numer: str = "2120",
    obszar: str = "gmina miejsko-wiejska Piwniczna-Zdrój",
    jednostka: str = "Urząd Miejski w Piwnicznej-Zdroju",
    uslugi: dict[str, list[str]] | None = None,
    data_dodania: str = "2013-10-01",
) -> dict[str, Any]:
    services = {
        "wyszukiwania": [],
        "przegladania": [],
        "pobierania": [],
        "przeksztalcania": [],
        "uruchamiania": [],
    }
    if uslugi:
        services.update(uslugi)
    return {
        "numer": numer,
        "idiip": idiip,
        "teryt": teryt,
        "zbior": zbior,
        "organ": "Burmistrz Piwnicznej-Zdroju",
        "jednostka": jednostka,
        "regon": "000530784",
        "obszar": obszar,
        "kody": ["3.4"],
        "tematy": ["Zagospodarowanie przestrzenne"],
        "data_zgloszenia": "2013-09-11",
        "data_dodania": data_dodania,
        "uslugi": services,
    }


def mpzp_raw() -> dict[str, Any]:
    return raw_entry(
        uslugi={
            "wyszukiwania": ["https://metadane.gison.pl/geonetwork/srv/pol/csw"],
            "przegladania": [
                "https://rastry.gison.pl/wms/piwniczna",
                "https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/piwniczna",
            ],
            "pobierania": [
                "WFS=https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/piwniczna",
                "ATOM=https://mpzp.igeomap.pl/atom/",
            ],
        }
    )


def pog_raw() -> dict[str, Any]:
    return raw_entry(
        teryt="121207_3",
        zbior=POG,
        idiip="PL.ZIPPZP.11955",
        numer="11955",
        obszar="gmina miejsko-wiejska Wolbrom",
        jednostka="Gmina Wolbrom",
        uslugi={
            "wyszukiwania": ["https://voxly.pl/geonetwork/srv/pol/csw"],
            "przegladania": ["https://pog.igeomap.pl/cgi-bin/pog/121207"],
            "pobierania": ["WFS=https://pog.igeomap.pl/cgi-bin/pog/121207"],
        },
    )


def suikzp_raw() -> dict[str, Any]:
    return raw_entry(
        teryt="241602_1",
        zbior=SUIKZP,
        idiip="PL.ZIPPZP.9000",
        numer="9000",
        obszar="gmina miejska Zawiercie",
        jednostka="Urząd Miejski w Zawierciu",
    )


def bdot_raw() -> dict[str, Any]:
    return raw_entry(
        teryt="121304_3",
        zbior=BDOT,
        idiip="PL.PZGiK.4713",
        numer="4713",
        obszar="gmina miejsko-wiejska Kęty",
    )


def entries() -> list[Any]:
    return [
        parse_entry(mpzp_raw()),
        parse_entry(pog_raw()),
        parse_entry(suikzp_raw()),
    ]


def test_parse_entry_reads_registry_fields() -> None:
    entry = parse_entry(mpzp_raw())

    assert entry.idiip == "PL.ZIPPZP.2120"
    assert entry.kind == "mpzp"
    assert entry.gmina_teryt == "121013"
    assert entry.data_zgloszenia == "2013-09-11"
    assert entry.kody == ("3.4",)
    assert entry.uslugi["przegladania"] == (
        "https://rastry.gison.pl/wms/piwniczna",
        "https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/piwniczna",
    )
    assert entry.uslugi["przeksztalcania"] == ()


def test_kind_from_zbior_uses_exact_plan_markers() -> None:
    assert kind_from_zbior(MPZP) == "mpzp"
    assert kind_from_zbior(POG) == "pog"
    assert kind_from_zbior(SUIKZP) == "suikzp"
    assert kind_from_zbior(BDOT) is None


def test_client_paginates_until_short_page() -> None:
    requested: list[int] = []
    pages = {
        0: [raw_entry(idiip="PL.ZIPPZP.1", numer="1"), raw_entry(idiip="PL.ZIPPZP.2", numer="2")],
        2: [raw_entry(idiip="PL.ZIPPZP.3", numer="3", teryt="121014_2")],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        index = int(request.url.params["index"])
        requested.append(index)
        assert request.url.params["count"] == "2"
        assert request.url.params["rodzaj"] == "gminy"
        assert request.url.params["format"] == "json"
        return httpx.Response(
            200,
            json={
                "metadata": {"count": 3, "limit": 2, "index": index},
                "data": pages[index],
            },
        )

    with EziudpClient(count=2, rps=0, transport=httpx.MockTransport(handler)) as client:
        result = client.fetch_all(teryt="12", zbior="MPZP")

    assert [entry.idiip for entry in result] == ["PL.ZIPPZP.1", "PL.ZIPPZP.2", "PL.ZIPPZP.3"]
    assert requested == [0, 2]


def test_client_deduplicates_repeated_ids_and_stops_on_short_page() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "metadata": {"count": 1, "limit": 1000, "index": 0},
                "data": [raw_entry(), raw_entry()],
            },
        )

    with EziudpClient(rps=0, transport=httpx.MockTransport(handler)) as client:
        result = client.fetch_all(teryt="12", zbior="MPZP")

    assert [entry.idiip for entry in result] == ["PL.ZIPPZP.2120"]


@pytest.mark.parametrize(
    ("obszar", "expected"),
    [
        ("gmina miejsko-wiejska Piwniczna-Zdrój", "Piwniczna-Zdrój"),
        ("gmina miejska Kraków", "Kraków"),
        ("gmina wiejska Zabierzów", "Zabierzów"),
        ("Kraków", "Kraków"),
    ],
)
def test_gmina_from_obszar(obszar: str, expected: str) -> None:
    assert gmina_from_obszar(obszar) == expected


def test_gmina_falls_back_to_jednostka() -> None:
    assert gmina_from_jednostka("Urząd Miejski w Piwnicznej-Zdroju") == ("Piwnicznej-Zdroju")
    assert gmina_from_jednostka("Gmina Miasto Nowy Targ") == "Nowy Targ"


@pytest.mark.parametrize(
    ("url", "provider"),
    [
        ("https://rastry.gison.pl/wms/zabierzow", "gison"),
        ("https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/zabierzow", "gison"),
        ("https://metadane.gison.pl/geonetwork/srv/pol/csw", "gison"),
        ("https://mpzp.igeomap.pl/cgi-bin/121801", "igeomap"),
        ("https://vmpzp.igeomap.pl/cgi-bin/plany/121309", "igeomap"),
        ("https://pog.igeomap.pl/cgi-bin/pog/121207", "igeomap"),
        ("https://mapa.inspire-hub.pl/ows/nowy_targ", "inspire-hub"),
        ("https://voxly.pl/geoserver/voxly_app_1212073/wms", "voxly"),
        ("https://geodp.pl/geoserver/gdow/wms", "geodp"),
        ("https://geo.universemapmaker.online/geoserver/x/wms", "universemapmaker"),
        ("https://geomapmaker.online/geoserver/x/wms", "universemapmaker"),
        ("https://chrzanow.geoportal2.pl/map/geoportal/wmsp.php", "geoportal2"),
        ("https://app-zabrze.hyperview.pl/isdp/gs/default/ows/wms", "hyperview"),
        ("https://mapa.jocgis.pl/serwer/app_jejkowice_mpzp/wms", "jocgis"),
        (
            "https://sip.mikolow.eu/uslugi-mikolow/services/APP/MPZP/MapServer/WMSServer",
            "mikolow",
        ),
        ("https://example.com/wms", "other"),
        ("not a url", "other"),
    ],
)
def test_provider_classification(url: str, provider: str) -> None:
    assert provider_for_url(url) == provider


@pytest.mark.parametrize(
    ("raw", "bucket", "expected"),
    [
        ("WFS=https://example.com/wfs", "pobierania", ("wfs", "https://example.com/wfs")),
        ("ATOM=https://example.com/atom/", "pobierania", ("atom", "https://example.com/atom/")),
        (
            "https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/x",
            "pobierania",
            ("wfs", "https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/x"),
        ),
        (
            "https://mapa.inspire-hub.pl/ows/x",
            "pobierania",
            ("wfs", "https://mapa.inspire-hub.pl/ows/x"),
        ),
        (
            "https://geodp.pl/geoserver/gdow/wms",
            "pobierania",
            ("wms", "https://geodp.pl/geoserver/gdow/wms"),
        ),
        (
            "https://example.com/plan.zip",
            "pobierania",
            ("download", "https://example.com/plan.zip"),
        ),
        (
            "https://metadane.gison.pl/geonetwork/srv/pol/csw",
            "wyszukiwania",
            ("csw", "https://metadane.gison.pl/geonetwork/srv/pol/csw"),
        ),
        (
            "https://rastry.gison.pl/wms/x",
            "przegladania",
            ("wms", "https://rastry.gison.pl/wms/x"),
        ),
        ("https://example.com/foo", "przeksztalcania", ("other", "https://example.com/foo")),
    ],
)
def test_classify_service_url(raw: str, bucket: str, expected: tuple[str, str]) -> None:
    assert classify_service_url(raw, bucket) == expected


def test_split_services_groups_and_deduplicates() -> None:
    services = split_services(
        {
            "wyszukiwania": ["https://metadane.gison.pl/geonetwork/srv/pol/csw"],
            "przegladania": [
                "https://rastry.gison.pl/wms/x",
                "https://rastry.gison.pl/wms/x",
            ],
            "pobierania": [
                "WFS=https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/x",
                "ATOM=https://mpzp.igeomap.pl/atom/",
            ],
        }
    )

    assert services["csw"] == ("https://metadane.gison.pl/geonetwork/srv/pol/csw",)
    assert services["wms"] == ("https://rastry.gison.pl/wms/x",)
    assert services["wfs"] == ("https://administracja.gison.pl/zasiegi_mpzp_wfs_nazwa/x",)
    assert services["atom"] == ("https://mpzp.igeomap.pl/atom/",)
    assert "other" not in services


def test_normalize_entry_builds_catalog_source() -> None:
    source = normalize_entry(parse_entry(mpzp_raw()), VOIVODESHIPS[0])

    assert source.id == "PL.ZIPPZP.2120"
    assert source.kind == "mpzp"
    assert source.voivodeship == "malopolskie"
    assert source.teryt == "121013_3"
    assert source.teryt_gmina == "121013"
    assert source.gmina == "Piwniczna-Zdrój"
    assert source.powiat is None
    assert source.provider == "gison"
    assert source.adapter == "gison-wfs"
    assert source.has_services is True
    assert set(source.services) == {"csw", "wms", "wfs", "atom"}
    payload = source.to_dict()
    assert "https://rastry.gison.pl/wms/piwniczna" in payload["services"]["wms"]
    assert isinstance(payload["services"]["wfs"], list)


def test_source_without_services_gets_placeholder_adapter() -> None:
    source = normalize_entry(parse_entry(suikzp_raw()), VOIVODESHIPS[1])

    assert source.provider == "none"
    assert source.adapter == "none"
    assert source.has_services is False
    assert source.services == {}


def test_dedupe_prefers_newest_publication_per_teryt_and_kind() -> None:
    older = normalize_entry(parse_entry(mpzp_raw()), VOIVODESHIPS[0])
    newer_raw = mpzp_raw() | {"idiip": "PL.ZIPPZP.9999", "data_dodania": "2020-01-01"}
    newer = normalize_entry(parse_entry(newer_raw), VOIVODESHIPS[0])
    other_kind = normalize_entry(parse_entry(pog_raw()), VOIVODESHIPS[0])

    deduped = dedupe_sources([older, other_kind, newer])

    assert len(deduped) == 2
    by_kind = {source.kind: source for source in deduped}
    assert by_kind["mpzp"].id == "PL.ZIPPZP.9999"
    assert by_kind["pog"].id == "PL.ZIPPZP.11955"


def test_normalize_entries_drops_non_plan_sets() -> None:
    sources = normalize_entries(
        [parse_entry(mpzp_raw()), parse_entry(bdot_raw())],
        voivodeships=VOIVODESHIPS,
    )

    assert [source.id for source in sources] == ["PL.ZIPPZP.2120"]


def test_coverage_summary_counts_services_per_kind_and_voivodeship() -> None:
    sources = normalize_entries(entries(), voivodeships=VOIVODESHIPS)
    coverage = coverage_summary(sources, voivodeships=VOIVODESHIPS)

    assert coverage["total"] == 3
    assert coverage["sources_without_services"] == 1
    assert coverage["by_kind"] == {"mpzp": 1, "pog": 1, "suikzp": 1}
    assert coverage["by_voivodeship"]["malopolskie"] == {"mpzp": 1, "pog": 1, "suikzp": 0}
    assert coverage["by_voivodeship"]["slaskie"] == {"mpzp": 0, "pog": 0, "suikzp": 1}
    assert coverage["by_provider"]["gison"] == 1
    assert coverage["by_provider"]["igeomap"] == 1
    assert coverage["by_provider"]["none"] == 1
    assert coverage["by_service"]["mpzp"]["wms"] == 1
    assert coverage["by_service"]["mpzp"]["wfs"] == 1
    assert coverage["by_service"]["mpzp"]["atom"] == 1
    assert coverage["by_service"]["mpzp"]["csw"] == 1
    assert coverage["by_service"]["pog"]["wms"] == 1
    assert coverage["by_service"]["suikzp"]["wms"] == 0
    assert coverage["by_voivodeship_service"]["slaskie"]["suikzp"]["wfs"] == 0


def test_build_payload_has_metadata_defaults_and_coverage() -> None:
    sources = normalize_entries(entries(), voivodeships=VOIVODESHIPS)
    payload = build_payload(sources, generated_at="2026-12-01T00:00:00Z")

    assert payload["metadata"]["generated_at"] == "2026-12-01T00:00:00Z"
    assert payload["metadata"]["api"]["rodzaj"] == "gminy"
    assert payload["metadata"]["voivodeships"] == [
        {"id": "malopolskie", "name": "małopolskie", "teryt": "12"},
        {"id": "slaskie", "name": "śląskie", "teryt": "24"},
    ]
    assert payload["defaults"] == {
        "rps": 1.0,
        "refresh_minutes": 1440,
        "timeout_seconds": 25.0,
    }
    assert len(payload["sources"]) == 3
    assert payload["coverage"]["total"] == 3
    json.dumps(payload)


def test_collect_sources_queries_every_voivodeship_and_filters_sets() -> None:
    responses = {
        ("12", "MPZP"): [mpzp_raw(), bdot_raw()],
        ("12", "POG"): [pog_raw()],
        ("12", "SUIKZP"): [],
        ("24", "MPZP"): [],
        ("24", "POG"): [],
        ("24", "SUIKZP"): [suikzp_raw()],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        teryt = request.url.params["teryt"]
        zbior = request.url.params["zbior"]
        short_name = {name: kind for kind, name in PLAN_SETS.items()}[zbior]
        key = (teryt, short_name.upper())
        return httpx.Response(
            200,
            json={"metadata": {"count": 1, "limit": 1000, "index": 0}, "data": responses[key]},
        )

    with EziudpClient(rps=0, transport=httpx.MockTransport(handler)) as client:
        sources = collect_sources(client)

    assert {source.id for source in sources} == {
        "PL.ZIPPZP.2120",
        "PL.ZIPPZP.11955",
        "PL.ZIPPZP.9000",
    }


def make_payload() -> dict[str, Any]:
    return build_payload(
        normalize_entries(entries(), voivodeships=VOIVODESHIPS),
        generated_at="2026-12-01T00:00:00Z",
    )


def test_parse_plans_config_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "plans.json"
    path.write_text(json.dumps(make_payload()), encoding="utf-8")

    config = load_plans_config(path)

    assert config.generated_at == "2026-12-01T00:00:00Z"
    assert config.defaults.rps == 1.0
    assert set(config.voivodeships) == {"malopolskie", "slaskie"}
    assert len(config.sources) == 3
    assert config.sources["PL.ZIPPZP.2120"].adapter == "gison-wfs"
    assert config.service_coverage()["mpzp"]["wms"] == 1
    summary = config.summary()
    assert summary["sources"] == 3
    assert summary["sources_without_services"] == 1


def test_parse_plans_config_rejects_missing_metadata() -> None:
    payload = make_payload()
    payload.pop("metadata")

    with pytest.raises(ConfigError, match="metadata"):
        parse_plans_config(payload)


def test_parse_plans_config_rejects_duplicate_ids() -> None:
    payload = make_payload()
    payload["sources"].append(dict(payload["sources"][0]))

    with pytest.raises(ConfigError, match="duplicate source id"):
        parse_plans_config(payload)


def test_parse_plans_config_rejects_unknown_kind() -> None:
    payload = make_payload()
    payload["sources"][0]["kind"] = "mpzp2"

    with pytest.raises(ConfigError, match="kind must be one of"):
        parse_plans_config(payload)


def test_parse_plans_config_rejects_unknown_service() -> None:
    payload = make_payload()
    payload["sources"][0]["services"]["wcs"] = ["https://example.com/wcs"]

    with pytest.raises(ConfigError, match="Unknown service types"):
        parse_plans_config(payload)


def test_parse_plans_config_rejects_bad_coverage_total() -> None:
    payload = make_payload()
    payload["coverage"]["total"] = 99

    with pytest.raises(ConfigError, match=r"coverage\.total"):
        parse_plans_config(payload)


def test_parse_plans_config_rejects_unknown_top_level_key() -> None:
    payload = make_payload()
    payload["extra"] = True

    with pytest.raises(ConfigError, match="Unknown keys"):
        parse_plans_config(payload)


def test_cli_plans_status_prints_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "plans.json"
    path.write_text(json.dumps(make_payload()), encoding="utf-8")

    code = main(["plans", "status", "--config", str(path)])

    assert code == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["sources"] == 3
    assert printed["by_kind"] == {"mpzp": 1, "pog": 1, "suikzp": 1}
    assert printed["service_coverage"]["mpzp"]["wms"] == 1
