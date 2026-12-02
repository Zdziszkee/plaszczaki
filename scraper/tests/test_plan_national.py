"""National KIMPZP / POG WMS fallback tests (synthetic payloads, no network)."""

from __future__ import annotations

import httpx

from plaszczaki_scraper.plans.national import (
    KIMPZP_WMS_URL,
    POG_WMS_URL,
    parse_kimpzp,
    parse_pog,
    resolve_kimpzp,
    resolve_pog,
    text_of,
)

KIMPZP_BODY = (
    "@Przeznaczenia MPZP skala od 1:2000 "
    "id_pg;gdb_id;Uchwalenie;Data uchwalenia;Ogłoszenie;Data DUWM;"
    "Data obowiązywania;Oznaczenie;Nazwa MPZP;WWW;Rodzaj oznaczenia;opis_oznac;"
    "Shape;Data zasilenia;\n"
    " 15762;6107A96C;LXX/1962/21;20.10.2021;2021.5976;29.10.2021;13.11.2021;"
    "MN.1;MORELOWA;https://www.bip.krakow.pl/?dok_id=146283;MN;"
    "Tereny zabudowy mieszkaniowej jednorodzinnej (MN.1-MN.11);0103;2026-12-01;\n"
)

POG_ZONE_HTML = """<html><body>
Dane o uchwalonych planach ogólnych dla gmin
POG - Strefa Planistyczna SK
Informacje o planie ogólnym
Symbol SK
gml id PL.ZIPPZP.9878_246601-POG_1POG-134SK_20260414T000000
Oznaczenie 134SK
Obowiązuje od 2026/04/14
Minimalny udział powierzchni biologicznie czynnej -
</body></html>
"""

POG_ACT_HTML = """<html><body>
Dane o uchwalonych planach ogólnych dla gmin
Informacje o planie ogólnym
Plan ogólny miasta Gliwice
Uchwała https://dziennikislaskie.example/2026/2898/
</body></html>
"""


def test_parse_kimpzp_pairs_header_with_values() -> None:
    plans = parse_kimpzp(KIMPZP_BODY)

    assert len(plans) == 1
    plan = plans[0]
    assert plan.kind == "mpzp"
    assert plan.zone_symbol == "MN.1"
    assert plan.zone_label is not None
    assert plan.zone_label.startswith("Tereny zabudowy mieszkaniowej")
    assert plan.title == "MORELOWA"
    assert plan.uchwala == "LXX/1962/21"
    assert plan.valid_from == "2021-11-13"
    assert plan.source_url.startswith("https://www.bip.krakow.pl")
    assert plan.plan_key.startswith("kimpzp:")


def test_parse_kimpzp_without_plan_returns_nothing() -> None:
    assert parse_kimpzp("Rybnik: brak serwisu dla wskazanego obszaru") == []
    assert parse_kimpzp("GetFeatureInfo results\n\nLayer 'VI_45_24'\n") == []


def test_parse_pog_combines_zone_and_act() -> None:
    plans = parse_pog(POG_ZONE_HTML, POG_ACT_HTML)

    assert len(plans) == 1
    plan = plans[0]
    assert plan.kind == "pog"
    assert plan.zone_symbol == "134SK"
    assert plan.zone_label == "POG SK"
    assert plan.title == "Plan ogólny miasta Gliwice"
    assert plan.valid_from == "2026-04-14"
    assert plan.plan_key.startswith("pogwms:PL.ZIPPZP")
    assert plan.source_url == POG_WMS_URL


def test_parse_pog_without_adopted_plan_returns_nothing() -> None:
    empty = "<html><body>Dane dla wybranej gminy O usłudze</body></html>"
    assert parse_pog(empty, empty) == []


def test_text_of_strips_markup() -> None:
    assert text_of("<b>Symbol</b> <i>SK</i>") == "Symbol SK"


def test_resolve_kimpzp_skips_non_mpzp() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    try:
        assert resolve_kimpzp(client, lat=50.0, lng=19.0, kind="pog") == []
    finally:
        client.close()


def test_resolve_pog_requests_zone_then_act() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        layer = request.url.params.get("QUERY_LAYERS", "")
        body = POG_ZONE_HTML if layer == "strefaPlanistyczna" else POG_ACT_HTML
        return httpx.Response(200, text=body, headers={"content-type": "text/html"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        plans = resolve_pog(client, lat=50.261017, lng=18.721751, kind="pog")

    assert len(plans) == 1
    assert [request.url.params["QUERY_LAYERS"] for request in seen] == [
        "strefaPlanistyczna",
        "aktPlanowaniaprzestrzennego",
    ]
    assert str(seen[0].url).startswith(POG_WMS_URL)


def test_resolve_kimpzp_uses_the_plany_layer() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=KIMPZP_BODY)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        plans = resolve_kimpzp(client, lat=50.07, lng=19.86, kind="mpzp")

    assert len(plans) == 1
    assert seen[0].url.params["LAYERS"] == "plany"
    assert str(seen[0].url).startswith(KIMPZP_WMS_URL)
