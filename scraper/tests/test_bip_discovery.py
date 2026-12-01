"""Offline tests for the BIP/planning-page discovery module."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from plaszczaki_scraper.plans.bip import parse_bip_sources
from plaszczaki_scraper.plans.bip_discovery import (
    AkcessNetPlatform,
    Candidate,
    DiscoveryCache,
    DiscoveryTarget,
    Fetcher,
    MalopolskaPlatform,
    Verification,
    build_registry_payload,
    classify_kind,
    extract_article_entries,
    is_official_url,
    load_targets,
    main,
    merge_sources,
    parse_akcessnet_clients,
    parse_malopolska_units,
    parse_search_links,
    planning_menu_nodes,
    run_discovery,
    select_malopolska_unit,
    select_platform_unit,
    verify_page_text,
)

FIXTURES = Path(__file__).parent / "fixtures" / "bip-discovery"


def _fixture_json(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _target(**overrides: Any) -> DiscoveryTarget:
    values: dict[str, Any] = {
        "teryt": "120302",
        "gmina": "Babice",
        "voivodeship": "malopolskie",
        "organ": "Wójt Gminy Babice",
        "kind": "pog",
    }
    values.update(overrides)
    return DiscoveryTarget(**values)


def _payload() -> dict[str, Any]:
    return {
        "metadata": {},
        "sources": [
            {
                "id": "PL.ZIPPZP.1",
                "kind": "pog",
                "voivodeship": "malopolskie",
                "teryt": "120302_1",
                "teryt_gmina": "120302",
                "gmina": "Babice",
                "organ": "Wójt Gminy Babice",
            },
            {
                "id": "PL.ZIPPZP.2",
                "kind": "pog",
                "voivodeship": "malopolskie",
                "teryt": "120202_1",
                "teryt_gmina": "120202",
                "gmina": "Brzesko",
                "organ": "Burmistrz Brzeska",
            },
            {
                "id": "PL.ZIPPZP.3",
                "kind": "mpzp",
                "voivodeship": "malopolskie",
                "teryt": "120302_2",
                "teryt_gmina": "120302",
                "gmina": "Babice",
                "organ": "Wójt Gminy Babice",
            },
        ],
    }


def _probe() -> dict[str, Any]:
    return {
        "results": [
            {
                "id": "PL.ZIPPZP.1",
                "teryt_gmina": "120302",
                "gmina": "Babice",
                "kind": "pog",
                "status": "no_service",
            },
            {
                "id": "PL.ZIPPZP.2",
                "teryt_gmina": "120202",
                "gmina": "Brzesko",
                "kind": "pog",
                "status": "no_service",
            },
            {
                "id": "PL.ZIPPZP.3",
                "teryt_gmina": "120302",
                "gmina": "Babice",
                "kind": "mpzp",
                "status": "no_service",
            },
            {
                "id": "PL.ZIPPZP.4",
                "teryt_gmina": "120303",
                "gmina": "Chrzanów",
                "kind": "pog",
                "status": "wfs_ok",
            },
        ]
    }


def _malopolska_handler(request: httpx.Request) -> httpx.Response:
    parts = urlsplit(str(request.url))
    query = parse_qs(parts.query)
    path = parts.path
    if path == "/api/units/search":
        phrase = query.get("phrase", [""])[0]
        payload = _fixture_json("malopolska-units.json") if phrase == "urz" else []
        return httpx.Response(200, json=payload, request=request)
    if path == "/api/contexts/ugbabice":
        return httpx.Response(200, json={"defaultMenuId": "113450"}, request=request)
    if path == "/api/menu/113450":
        return httpx.Response(
            200,
            json=_fixture_json("malopolska-menu.json"),
            request=request,
        )
    if path == "/api/menu/292548/articles":
        payload = _fixture_json("malopolska-articles.json")
        offset = int(query.get("offset", ["0"])[0])
        if offset > 0:
            payload = {**payload, "articles": [], "total": 2}
        return httpx.Response(200, json=payload, request=request)
    if path == "/api/menu/300001/articles":
        return httpx.Response(
            200,
            json={"articles": [], "total": 0, "menuPath": [{"name": "Plan ogólny"}]},
            request=request,
        )
    if path == "/api/articles/2609374":
        return httpx.Response(
            200,
            json=_fixture_json("malopolska-article.json"),
            request=request,
        )
    return httpx.Response(404, json={"status": 404}, request=request)


def _akcessnet_handler(request: httpx.Request) -> httpx.Response:
    url = str(request.url)
    if "lista-klientow" in url:
        return httpx.Response(200, text=_fixture("akcessnet-clients.html"), request=request)
    if "search=plan" in url:
        return httpx.Response(200, text=_fixture("akcessnet-search.html"), request=request)
    if "idg=24" in url:
        return httpx.Response(200, text=_fixture("akcessnet-plan-page.html"), request=request)
    return httpx.Response(404, text="not found", request=request)


def _fetcher(handler: Any) -> Fetcher:
    return Fetcher(
        httpx.Client(transport=httpx.MockTransport(handler)),
        cache=DiscoveryCache(None),
        rps=1000.0,
    )


# ---------------------------------------------------------------------------
# Target loading and pure parsing
# ---------------------------------------------------------------------------


def test_load_targets_keeps_only_pog_no_service() -> None:
    targets = load_targets(_payload(), _probe(), kind="pog")
    assert [(target.teryt, target.gmina) for target in targets] == [
        ("120302", "Babice"),
        ("120202", "Brzesko"),
    ]
    assert targets[0].organ == "Wójt Gminy Babice"
    assert targets[0].voivodeship == "malopolskie"


def test_load_targets_respects_voivodeship_and_limit() -> None:
    assert load_targets(_payload(), _probe(), kind="pog", voivodeship="malopolskie", limit=1) == [
        _target()
    ]
    assert load_targets(_payload(), _probe(), kind="pog", voivodeship="slaskie") == []


def test_load_targets_rejects_bad_limit() -> None:
    with pytest.raises(ValueError, match="limit"):
        load_targets(_payload(), _probe(), limit=-1)


def test_parse_malopolska_units_skips_incomplete_rows() -> None:
    units = parse_malopolska_units(
        [
            {"friendlyUrl": "ugbabice", "fullName": "Urząd Gminy Babice"},
            {"friendlyUrl": "", "fullName": "No URL"},
            {"friendlyUrl": "nofullname"},
            "not a dict",
        ]
    )
    assert [unit.identifier for unit in units] == ["ugbabice"]
    assert units[0].url == "https://bip.malopolska.pl/ugbabice"


def test_select_malopolska_unit_handles_inflection_and_organ() -> None:
    units = parse_malopolska_units(_fixture_json("malopolska-units.json"))
    brzesko = select_malopolska_unit(units, "Brzesko", "Burmistrz Brzeska")
    assert brzesko is not None
    assert brzesko.identifier == "umbrzeska"

    city = select_malopolska_unit(units, "Bochnia", "Burmistrz Miasta Bochnia")
    rural = select_malopolska_unit(units, "Bochnia", "Wójt Gminy Bochnia")
    assert city is not None and city.identifier == "umbochnia"
    assert rural is not None and rural.identifier == "ugbochnia"

    bobowa = select_malopolska_unit(units, "Bobowa", "Burmistrz Bobowej")
    assert bobowa is not None
    assert bobowa.identifier == "umbobowa"

    babice = select_malopolska_unit(units, "Babice", "Wójt Gminy Babice")
    assert babice is not None
    assert babice.identifier == "ugbabice"  # not the water utility


def test_planning_menu_nodes_require_planning_labels_and_links() -> None:
    nodes = planning_menu_nodes(_fixture_json("malopolska-menu.json"))
    assert [node["id"] for node in nodes] == ["292548", "300001"]
    assert planning_menu_nodes({"not": "a list"}) == []


def test_extract_article_entries_reads_alias_fields() -> None:
    entries = extract_article_entries(_fixture_json("malopolska-articles.json"))
    assert entries[0]["id"] == "2609374"
    assert "Plan ogólny" in entries[0]["title"]
    assert entries[1]["title"].startswith("Miejscowy plan")


def test_classify_kind_distinguishes_families() -> None:
    assert classify_kind("Plan ogólny gminy Babice") == "pog"
    assert classify_kind("Miejscowy plan zagospodarowania przestrzennego") == "mpzp"
    assert classify_kind("Plan ogólny i miejscowy plan zagospodarowania") == "both"
    assert classify_kind("Budżet gminy") is None


def test_verify_page_text_requires_planning_and_pog() -> None:
    verification = verify_page_text(
        "Planowanie przestrzenne. Projekt planu ogólnego gminy Babice.",
    )
    assert verification is not None
    assert verification.kind == "pog"
    assert "planu ogolnego" in verification.evidence
    assert verify_page_text("Planowanie przestrzenne gminy") is None
    assert verify_page_text("Miejscowy plan zagospodarowania przestrzennego") is None


def test_is_official_url_rejects_aggregators() -> None:
    assert is_official_url("https://bip.malopolska.pl/ugbabice,m,1,plan.html")
    assert not is_official_url("https://mpzp24.pl/plany-ogolne-gmin")
    assert not is_official_url("https://ongeo.pl/plan")
    assert not is_official_url("ftp://bip.example.test/plan.html")
    assert not is_official_url("javascript:void(0)")


# ---------------------------------------------------------------------------
# Registry merging
# ---------------------------------------------------------------------------


def test_merge_sources_dedupes_by_teryt_and_normalized_url() -> None:
    existing = [
        {
            "teryt": "120302",
            "gmina": "Babice",
            "kind": "pog",
            "url": "https://bip.example.test/plan/",
            "provider": "bip",
        }
    ]
    new = [
        {
            "teryt": "120302",
            "gmina": "Babice",
            "kind": "pog",
            "url": "https://www.bip.example.test/plan",
            "provider": "bip",
        },
        {
            "teryt": "120302",
            "gmina": "Babice",
            "kind": "pog",
            "url": "https://bip.example.test/inny-plan",
            "provider": "bip",
        },
    ]
    merged, added = merge_sources(existing, new)
    assert added == 1
    assert len(merged) == 2
    assert merged[0]["url"].endswith("/plan/")


def test_build_registry_payload_validates_appended_entries() -> None:
    existing = {
        "schema_version": 1,
        "notes": ["keep me"],
        "sources": [
            {
                "teryt": "120302",
                "gmina": "Babice",
                "kind": "pog",
                "url": "https://bip.example.test/plan",
                "provider": "bip",
            }
        ],
    }
    payload, added = build_registry_payload(
        existing,
        [
            {
                "teryt": "120202",
                "gmina": "Brzesko",
                "kind": "pog",
                "url": "https://bip.example.test/brzesko",
                "provider": "bip",
                "render": True,
                "notes": "test",
            }
        ],
    )
    assert added == 1
    assert payload["notes"] == ["keep me"]
    sources = parse_bip_sources(payload)
    assert [source.gmina for source in sources] == ["Babice", "Brzesko"]


# ---------------------------------------------------------------------------
# Platform clients
# ---------------------------------------------------------------------------


def test_malopolska_platform_discovers_and_verifies() -> None:
    platform = MalopolskaPlatform(_fetcher(_malopolska_handler))
    target = _target()
    candidates = platform.candidates_for(target)
    assert candidates
    assert candidates[0].platform == "malopolska-bip"
    assert candidates[0].render is True
    assert any("2609374" in candidate.url for candidate in candidates)

    article_candidate = next(candidate for candidate in candidates if "2609374" in candidate.url)
    verification = platform.verify(article_candidate, target)
    assert verification is not None
    assert verification.kind == "pog"


def test_malopolska_platform_accepts_pog_menu_label() -> None:
    platform = MalopolskaPlatform(_fetcher(_malopolska_handler))
    target = _target()
    candidates = platform.candidates_for(target)
    menu_candidate = next(candidate for candidate in candidates if ",m,300001," in candidate.url)
    verification = platform.verify(menu_candidate, target)
    assert verification is not None
    assert verification.kind == "pog"
    assert "menu label" in verification.evidence


def test_malopolska_platform_returns_no_candidates_for_unknown_gmina() -> None:
    platform = MalopolskaPlatform(_fetcher(_malopolska_handler))
    assert platform.candidates_for(_target(gmina="Nieistniejąca")) == []


def test_malopolska_platform_does_not_cross_voivodeships() -> None:
    platform = MalopolskaPlatform(_fetcher(_malopolska_handler))
    assert platform.resolve(_target(voivodeship="śląskie")) is None


def test_parse_akcessnet_clients_reads_table_rows() -> None:
    units = parse_akcessnet_clients(_fixture("akcessnet-clients.html"))
    names = [unit.name for unit in units]
    assert any("Rędziny" in name for name in names)
    assert any("Wręczyca Wielka" in name for name in names)
    assert all(unit.url.startswith("http") for unit in units)


def test_select_platform_unit_honours_voivodeship_and_rejects_subunits() -> None:
    units = parse_akcessnet_clients(_fixture("akcessnet-clients.html"))
    redziny = select_platform_unit(
        units, _target(teryt="240415", gmina="Rędziny", voivodeship="śląskie")
    )
    assert redziny is not None
    assert "bip.redziny.pl" in redziny.url

    wrong_voivodeship = select_platform_unit(
        units,
        _target(teryt="300000", gmina="Sośnie", voivodeship="śląskie"),
    )
    assert wrong_voivodeship is None

    mops = select_platform_unit(
        units,
        _target(teryt="246401", gmina="Częstochowa", voivodeship="śląskie"),
    )
    assert mops is None


def test_parse_search_links_rejects_aggregators_and_fragments() -> None:
    candidates = parse_search_links(
        _fixture("akcessnet-search.html"),
        "http://www.bip.redziny.pl/index.php?search=plan+og%C3%B3lny",
    )
    assert len(candidates) == 1
    assert candidates[0].url == "http://www.bip.redziny.pl/index.php?idg=24&id=382&x=4"
    assert "mpzp24" not in candidates[0].url


def test_akcessnet_platform_discovers_and_verifies() -> None:
    platform = AkcessNetPlatform(_fetcher(_akcessnet_handler))
    target = _target(teryt="240415", gmina="Rędziny", voivodeship="śląskie")
    candidates = platform.candidates_for(target)
    assert len(candidates) == 1
    verification = platform.verify(candidates[0], target)
    assert verification is not None
    assert verification.kind == "pog"
    assert candidates[0].render is False


# ---------------------------------------------------------------------------
# Runner and CLI
# ---------------------------------------------------------------------------


class _FakePlatform:
    name = "fake"

    def __init__(self, candidates: list[Candidate], verification: Verification | None) -> None:
        self._candidates = candidates
        self._verification = verification

    def candidates_for(self, target: DiscoveryTarget) -> list[Candidate]:
        return list(self._candidates)

    def verify(self, candidate: Candidate, target: DiscoveryTarget) -> Verification | None:
        return self._verification


def _registry(path: Path) -> None:
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "notes": ["existing"],
                "sources": [
                    {
                        "teryt": "120302",
                        "gmina": "Babice",
                        "kind": "pog",
                        "url": "https://bip.example.test/babice",
                        "provider": "bip",
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def test_run_discovery_dry_run_does_not_write(tmp_path: Path) -> None:
    registry = tmp_path / "plan_bip_sources.json"
    _registry(registry)
    before = registry.read_text(encoding="utf-8")
    platform = _FakePlatform(
        [Candidate(url="https://bip.example.test/brzesko", platform="fake")],
        Verification(kind="pog", evidence="plan ogolny"),
    )
    summary = run_discovery(
        [_target(teryt="120202", gmina="Brzesko")],
        [platform],
        registry_path=registry,
        dry_run=True,
        today="2026-12-02",
    )
    assert summary.verified == 1
    assert summary.added == 1
    assert registry.read_text(encoding="utf-8") == before
    assert "2026-12-02" in summary.sources[0]["notes"]


def test_run_discovery_writes_then_dedupes(tmp_path: Path) -> None:
    registry = tmp_path / "plan_bip_sources.json"
    _registry(registry)
    platform = _FakePlatform(
        [Candidate(url="https://bip.example.test/brzesko", platform="fake", render=True)],
        Verification(kind="pog", evidence="plan ogolny"),
    )
    first = run_discovery(
        [_target(teryt="120202", gmina="Brzesko")],
        [platform],
        registry_path=registry,
        dry_run=False,
        today="2026-12-02",
    )
    assert first.added == 1
    payload = json.loads(registry.read_text(encoding="utf-8"))
    assert len(payload["sources"]) == 2
    assert payload["sources"][-1]["render"] is True

    second = run_discovery(
        [_target(teryt="120202", gmina="Brzesko")],
        [platform],
        registry_path=registry,
        dry_run=False,
        today="2026-12-03",
    )
    assert second.verified == 1
    assert second.added == 0
    assert second.duplicates == 1
    assert len(json.loads(registry.read_text(encoding="utf-8"))["sources"]) == 2


def test_run_discovery_reports_unverified_targets(tmp_path: Path) -> None:
    registry = tmp_path / "plan_bip_sources.json"
    platform = _FakePlatform([], None)
    summary = run_discovery(
        [_target()],
        [platform],
        registry_path=registry,
        dry_run=True,
    )
    assert summary.failed == 1
    assert summary.failures[0]["gmina"] == "Babice"
    assert not registry.exists()


def test_run_discovery_reports_candidates_that_fail_verification(tmp_path: Path) -> None:
    registry = tmp_path / "plan_bip_sources.json"
    platform = _FakePlatform(
        [Candidate(url="https://bip.example.test/mpzp", platform="fake")],
        None,
    )
    summary = run_discovery(
        [_target()],
        [platform],
        registry_path=registry,
        dry_run=True,
    )
    assert summary.discovered == 1
    assert summary.verified == 0
    assert summary.failed == 1
    assert "did not pass verification" in summary.failures[0]["reason"]


def test_cli_dry_run_with_zero_targets(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    plans = tmp_path / "plans.json"
    probe = tmp_path / "probe.json"
    registry = tmp_path / "plan_bip_sources.json"
    plans.write_text(json.dumps(_payload()), encoding="utf-8")
    probe.write_text(json.dumps(_probe()), encoding="utf-8")

    code = main(
        [
            "--plans",
            str(plans),
            "--probe",
            str(probe),
            "--config",
            str(registry),
            "--limit",
            "0",
            "--dry-run",
            "--json",
        ]
    )
    assert code == 0
    output = capsys.readouterr().out
    assert '"targets": 0' in output
    assert not registry.exists()
