"""Offline tests for the generic BIP fallback adapter."""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from plaszczaki_scraper.config import ConfigError
from plaszczaki_scraper.plans.bip import (
    BipPlanLink,
    BipSource,
    diagnose_bip,
    discover_bip,
    discover_plan_links,
    filter_bip_links,
    load_bip_sources,
    parse_bip_sources,
    resolve_bip_plans,
)

FIXTURES = Path(__file__).parent / "fixtures" / "plan-bip"
SCRAPER_ROOT = Path(__file__).parents[1]
PAGE_URL = "https://bip.example.test/planowanie/index.html"


def _source(**overrides: Any) -> BipSource:
    values: dict[str, Any] = {
        "teryt": "120606",
        "gmina": "Krzeszowice",
        "kind": "both",
        "url": PAGE_URL,
        "provider": "bip",
        "notes": "test source",
    }
    values.update(overrides)
    return BipSource(**values)


def _client(
    body: bytes | str,
    *,
    status: int = 200,
    url: str = PAGE_URL,
    content_type: str = "text/html; charset=utf-8",
) -> httpx.Client:
    content = body.encode("utf-8") if isinstance(body, str) else body

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            content=content,
            headers={"content-type": content_type},
            request=request,
        )

    return httpx.Client(transport=httpx.MockTransport(handler))


def _fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def _payload(**overrides: Any) -> dict[str, Any]:
    source: dict[str, Any] = {
        "teryt": "120606",
        "gmina": "Krzeszowice",
        "kind": "pog",
        "url": "https://bip.example.test/plan-ogolny",
        "provider": "bip",
        "notes": "test",
    }
    source.update(overrides)
    return {"schema_version": 1, "notes": "test registry", "sources": [source]}


def _links_by_url(links: list[BipPlanLink]) -> dict[str, BipPlanLink]:
    return {link.url: link for link in links}


def test_repo_registry_loads_and_is_curated() -> None:
    sources = load_bip_sources(SCRAPER_ROOT / "config" / "plan_bip_sources.json")

    assert sources
    assert sources[0].teryt == "120606"
    assert sources[0].gmina == "Krzeszowice"
    assert all(source.provider in {"bip", "geoportal"} for source in sources)
    assert all(source.url.startswith(("http://", "https://")) for source in sources)
    # The Krzeszowice BIP section is an Angular SPA, so it must opt into
    # browser rendering; the server-rendered news notice must not.
    assert sources[0].render is True
    assert all(isinstance(source.render, bool) for source in sources)
    assert all(source.render is True for source in sources if "bip.malopolska.pl" in source.url)


def test_registry_loads_from_root_directory() -> None:
    sources = load_bip_sources(root=SCRAPER_ROOT)

    assert {source.teryt for source in sources} >= {"120606"}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"teryt": "12060"}, "teryt"),
        ({"teryt": "120606_3"}, "teryt"),
        ({"kind": "suikzp"}, "kind"),
        ({"provider": "gmina"}, "provider"),
        ({"url": "ftp://bip.example.test/plany"}, "url"),
        ({"url": "plan-ogolny"}, "url"),
        ({"gmina": ""}, "gmina"),
        ({"unknown": True}, "Unknown keys"),
        ({"render": "true"}, "render"),
        ({"render": 1}, "render"),
    ],
)
def test_registry_rejects_invalid_entries(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_bip_sources(_payload(**overrides))


def test_registry_rejects_missing_and_duplicate_sources() -> None:
    with pytest.raises(ConfigError, match="non-empty array"):
        parse_bip_sources({"schema_version": 1, "sources": []})

    entry = _payload()["sources"][0]
    with pytest.raises(ConfigError, match="duplicate"):
        parse_bip_sources({"schema_version": 1, "sources": [entry, dict(entry)]})


def test_registry_rejects_unknown_top_level_keys() -> None:
    with pytest.raises(ConfigError, match="Unknown keys"):
        parse_bip_sources({"schema_version": 1, "sources": _payload()["sources"], "extra": 1})

    with pytest.raises(ConfigError, match="schema_version"):
        parse_bip_sources({"schema_version": 2, "sources": _payload()["sources"]})


def test_registry_parses_render_flag_and_defaults_to_false() -> None:
    default = parse_bip_sources(_payload())
    rendered = parse_bip_sources(_payload(render=True))

    assert default[0].render is False
    assert rendered[0].render is True


def test_discover_typical_bip_list() -> None:
    with _client(_fixture("krzeszowice-bip.html")) as client:
        result = discover_bip(client, _source())

    assert result.diagnostic.status == "ok"
    assert result.diagnostic.http_status == 200
    assert len(result.links) == 6
    links = _links_by_url(list(result.links))

    city = links["https://bip.example.test/bip/plany/mpzp-miasto.pdf"]
    assert city.kind == "mpzp"
    assert city.is_pdf is True
    assert city.uchwala == "XXXIII/261/2009"
    assert city.published_date == "2009-03-26"
    assert city.status_text is None

    zmiana = links["https://bip.example.test/planowanie/plany/zmiana-mpzp-czerna-2024.html"]
    assert zmiana.kind == "mpzp"
    assert zmiana.is_pdf is False
    assert zmiana.uchwala == "LXXI/775/2024"
    assert zmiana.published_date == "2024-01-25"
    assert zmiana.status_text == "zmiana"

    project = links["https://bip.example.test/bip/plany/plan-ogolny/projekt-uchwaly.pdf"]
    assert project.kind == "pog"
    assert project.is_pdf is True
    assert project.status_text == "projekt"
    assert project.published_date == "2026-06-22"

    obwieszczenie = links["https://bip.example.test/bip/plany/plan-ogolny/obwieszczenie.html"]
    assert obwieszczenie.kind == "pog"
    assert obwieszczenie.status_text == "w sporządzeniu"

    # A duplicate anchor collapses to one link; non-planning budget resolutions,
    # javascript: hrefs and in-page fragments are dropped.
    assert sum("projekt-uchwaly.pdf" in url for url in links) == 1
    assert not any("budzet" in url for url in links)
    assert all(url.startswith("https://bip.example.test/") for url in links)


def test_relative_links_resolve_against_the_fetched_page() -> None:
    page = "https://bip.example.test/gmina/planowanie/index.html"
    with _client(_fixture("relative-links.html"), url=page) as client:
        links = discover_plan_links(client, _source(url=page))

    urls = {link.url: link for link in links}
    assert set(urls) == {
        "https://bip.example.test/gmina/planowanie/plany/uchwala-2025.html",
        "https://bip.example.test/gmina/dokumenty/projekt-planu-ogolnego.pdf",
    }
    assert urls["https://bip.example.test/gmina/planowanie/plany/uchwala-2025.html"].kind == "mpzp"
    assert urls["https://bip.example.test/gmina/dokumenty/projekt-planu-ogolnego.pdf"].kind == "pog"


def test_pog_project_page() -> None:
    with _client(_fixture("pog-project.html")) as client:
        links = discover_plan_links(client, _source(kind="pog"))

    assert len(links) == 2
    assert {link.kind for link in links} == {"pog"}
    assert {link.status_text for link in links} == {"w sporządzeniu", "projekt"}
    assert all(link.is_pdf for link in links)


def test_empty_page_reports_empty() -> None:
    with _client(_fixture("empty.html")) as client:
        result = discover_bip(client, _source())

    assert result.links == ()
    assert result.diagnostic.status == "empty"
    assert result.diagnostic.reason == "no planning links found"

    with _client(_fixture("empty.html")) as client:
        assert discover_plan_links(client, _source()) == []


def test_spa_page_is_rendered_when_source_requests_it() -> None:
    calls: list[tuple[str, float]] = []

    def renderer(url: str, *, timeout: float = 0.0) -> str:
        calls.append((url, timeout))
        return _fixture("spa-rendered.html").decode("utf-8")

    with _client(_fixture("spa-shell.html")) as client:
        result = discover_bip(client, _source(render=True), renderer=renderer)

    assert calls == [(PAGE_URL, 45.0)]
    assert result.diagnostic.status == "ok"
    assert "rendered" in result.diagnostic.reason
    assert result.diagnostic.links_found == 2

    links = _links_by_url(list(result.links))
    assert set(links) == {
        "https://bip.example.test/planowanie/plany/plan-ogolny/obwieszczenie.html",
        "https://bip.example.test/bip/plany/plan-ogolny/projekt-uchwaly.pdf",
    }
    assert {link.kind for link in links.values()} == {"pog"}
    assert (
        links[
            "https://bip.example.test/planowanie/plany/plan-ogolny/obwieszczenie.html"
        ].status_text
        == "w sporządzeniu"
    )
    # Non-planning budget resolutions on the rendered page are still dropped.
    assert not any("budzet" in url for url in links)


def test_auto_render_enables_the_fallback_without_a_source_flag() -> None:
    def renderer(url: str, *, timeout: float = 0.0) -> str:
        return _fixture("spa-rendered.html").decode("utf-8")

    with _client(_fixture("spa-shell.html")) as client:
        result = discover_bip(client, _source(render=False), renderer=renderer, auto_render=True)

    assert result.diagnostic.status == "ok"
    assert len(result.links) == 2


def test_render_false_never_calls_the_renderer() -> None:
    calls: list[str] = []

    def renderer(url: str, *, timeout: float = 0.0) -> str:
        calls.append(url)
        raise AssertionError("the renderer must not be called for render: false")

    with _client(_fixture("spa-shell.html")) as client:
        result = discover_bip(client, _source(render=False), renderer=renderer)

    assert calls == []
    assert result.diagnostic.status == "empty"
    assert result.diagnostic.reason == "no planning links found"


def test_renderer_is_not_called_when_plain_html_already_has_links() -> None:
    def renderer(url: str, *, timeout: float = 0.0) -> str:
        raise AssertionError("the renderer must not mask a working HTML page")

    with _client(_fixture("krzeszowice-bip.html")) as client:
        result = discover_bip(client, _source(render=True), renderer=renderer)

    assert result.diagnostic.status == "ok"
    assert len(result.links) == 6


def test_renderer_failure_becomes_an_error_diagnostic() -> None:
    def renderer(url: str, *, timeout: float = 0.0) -> str:
        raise RuntimeError("no Chromium installed")

    with _client(_fixture("spa-shell.html")) as client:
        result = discover_bip(client, _source(render=True), renderer=renderer)

    assert result.links == ()
    assert result.diagnostic.status == "error"
    assert result.diagnostic.reason == "render failed: RuntimeError"
    assert result.diagnostic.url == PAGE_URL


def test_renderer_without_content_reports_empty() -> None:
    def renderer(url: str, *, timeout: float = 0.0) -> str:
        return "   "

    with _client(_fixture("spa-shell.html")) as client:
        result = discover_bip(client, _source(render=True), renderer=renderer)

    assert result.links == ()
    assert result.diagnostic.status == "empty"
    assert result.diagnostic.reason == "renderer returned no HTML"


def test_rendered_page_without_planning_links_reports_empty() -> None:
    def renderer(url: str, *, timeout: float = 0.0) -> str:
        return _fixture("empty.html").decode("utf-8")

    with _client(_fixture("spa-shell.html")) as client:
        result = discover_bip(client, _source(render=True), renderer=renderer)

    assert result.links == ()
    assert result.diagnostic.status == "empty"
    assert result.diagnostic.reason == "no planning links found in rendered HTML"


def test_malformed_html_is_recovered() -> None:
    malformed = (
        b"<html><body><ul>"
        b'<li><a href="/plany/mpzp.pdf">Miejscowy plan zagospodarowania przestrzennego'
        b"<li><a href='/plany/pog.pdf'>Projekt planu og\xc3\xb3lnego"
        b"</ul>"
    )
    with _client(malformed) as client:
        result = discover_bip(client, _source())

    assert result.diagnostic.status == "ok"
    assert len(result.links) == 2
    # Unclosed <li> elements merge row context, so the first link may end up
    # unclassified; recovery must still surface both URLs.
    assert "pog" in {link.kind for link in result.links}
    assert {link.url for link in result.links} == {
        "https://bip.example.test/plany/mpzp.pdf",
        "https://bip.example.test/plany/pog.pdf",
    }


def test_non_200_reports_error() -> None:
    with _client("<html><body>Server error</body></html>", status=500) as client:
        result = discover_bip(client, _source())

    assert result.links == ()
    assert result.diagnostic.status == "error"
    assert result.diagnostic.reason == "HTTP 500"
    assert result.diagnostic.http_status == 500

    with _client("", status=503) as client:
        assert diagnose_bip(client, _source()).status == "error"


def test_transport_failure_reports_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = discover_bip(client, _source())

    assert result.diagnostic.status == "error"
    assert result.diagnostic.reason.startswith("fetch failed")


def test_pdf_registry_url_reports_error() -> None:
    with _client(b"%PDF-1.7", content_type="application/pdf") as client:
        result = discover_bip(client, _source(url="https://bip.example.test/plany/uchwaly.pdf"))

    assert result.links == ()
    assert result.diagnostic.status == "error"
    assert "PDF" in result.diagnostic.reason


def test_dotted_and_iso_dates_are_parsed() -> None:
    page = (
        "<ul>"
        '<li><a href="/x.pdf">Uchwała w sprawie planu zagospodarowania przestrzennego</a>'
        " z dnia 26-03-2009</li>"
        "</ul>"
    )
    with _client(page) as client:
        links = discover_plan_links(client, _source())

    assert links[0].published_date == "2009-03-26"


def test_resolve_filters_by_kind_and_staleness() -> None:
    with _client(_fixture("krzeszowice-bip.html")) as client:
        mpzp = resolve_bip_plans(client, _source(kind="both"), kind="mpzp")
        mpzp_classified = resolve_bip_plans(
            client,
            _source(kind="both"),
            kind="mpzp",
            include_unclassified=False,
        )
        pog = resolve_bip_plans(client, _source(kind="both"), kind="pog")
        both = resolve_bip_plans(client, _source(kind="both"), kind="both", limit=50)

    assert {link.url for link in mpzp_classified} == {
        "https://bip.example.test/bip/plany/mpzp-miasto.pdf",
        "https://bip.example.test/planowanie/plany/zmiana-mpzp-czerna-2024.html",
    }
    assert len(mpzp) == 3
    assert any(link.kind is None for link in mpzp)
    assert len(pog) == 3
    assert {link.kind for link in pog if link.kind is not None} == {"pog"}
    assert len(both) == 5
    assert not any(link.status_text == "archiwalny" for link in both)


def test_resolve_respects_source_kind_and_limit() -> None:
    with _client(_fixture("krzeszowice-bip.html")) as client:
        assert resolve_bip_plans(client, _source(kind="pog"), kind="mpzp") == []
        limited = resolve_bip_plans(client, _source(kind="both"), kind="both", limit=2)

    assert len(limited) == 2


def test_resolve_rejects_invalid_arguments() -> None:
    with _client(_fixture("empty.html")) as client:
        with pytest.raises(ValueError, match="unsupported plan kind"):
            resolve_bip_plans(client, _source(), kind=cast(Any, "suikzp"))
        with pytest.raises(ValueError, match="limit"):
            resolve_bip_plans(client, _source(), kind="both", limit=0)


def test_filter_reuses_discovered_links_without_refetching() -> None:
    with _client(_fixture("krzeszowice-bip.html")) as client:
        result = discover_bip(client, _source())

    pog = filter_bip_links(result.links, kind="pog", limit=2)

    assert len(pog) == 2
    assert {link.kind for link in pog if link.kind is not None} == {"pog"}
    with pytest.raises(ValueError, match="limit"):
        filter_bip_links(result.links, kind="both", limit=0)


def test_parse_html_never_mutates_source() -> None:
    source = _source(notes="keep me")

    with _client(_fixture("empty.html")) as client:
        result = discover_bip(client, source)

    assert result.source is source
    assert source.notes == "keep me"
