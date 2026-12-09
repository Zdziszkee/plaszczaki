from __future__ import annotations

from pathlib import Path

from plaszczaki_scraper.adapters.investmap import InvestmapAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

FIXTURES = Path(__file__).parent / "fixtures"


def _adapter() -> InvestmapAdapter:
    return InvestmapAdapter(
        source_id="investmap",
        regions=RegionRegistry(load_regions_config()),
    )


def _search_html(name: str = "search.html") -> str:
    return (FIXTURES / "investmap" / name).read_text(encoding="utf-8")


def test_queries_cover_both_regions() -> None:
    queries = _adapter().queries(("malopolskie", "slaskie"))

    assert [query.url for query in queries] == [
        "https://investmap.pl/rynek-pierwotny/mieszkania/malopolskie",
        "https://investmap.pl/rynek-pierwotny/mieszkania/slaskie",
    ]
    assert {query.region for query in queries} == {"malopolskie", "slaskie"}
    assert {query.property_type for query in queries} == {"flat"}
    assert {query.offer_type for query in queries} == {"sale"}


def test_queries_skip_unknown_regions() -> None:
    assert _adapter().queries(("mazowieckie",)) == []


def test_with_page_keeps_page_one_bare_and_adds_strona_after() -> None:
    query = _adapter().queries(("malopolskie",))[0]

    first = _adapter().with_page(query, 1)
    third = _adapter().with_page(query, 3)

    assert first.url == "https://investmap.pl/rynek-pierwotny/mieszkania/malopolskie"
    assert first.page == 1
    assert third.url == ("https://investmap.pl/rynek-pierwotny/mieszkania/malopolskie?strona=3")
    assert third.page == 3


def test_parse_search_fixture() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    page = _adapter().parse_search(_search_html(), query)

    assert page.current_page == 1
    assert page.total_items == 82
    assert page.total_pages == 3
    assert len(page.items) == 30

    first = page.items[0]
    assert first.external_id == "23380"
    assert first.title == "Jagielloński Zakątek"
    assert first.url == "https://investmap.pl/inwestycja/jagiellonski-zakatek,23380.html"
    assert first.market == "primary"
    assert first.offer_type == "sale"
    assert first.property_type == "flat"
    assert first.price_kind == "starting"
    assert first.price_unit == "total"
    assert first.price_pln == 214650
    assert first.price_per_m2_pln == 7100
    assert first.area_m2 == 28.5
    assert first.rooms == 1
    assert first.voivodeship == "malopolskie"
    assert first.city == "Dąbrowa Tarnowska"
    assert first.lat == 50.17535442278738
    assert first.lng == 21.003892421285858
    assert first.geo_source == "source"
    assert first.seller_type == "developer"
    assert first.seller_name == "ALOK Adamczyk Sp. k."
    assert first.extra["investmap"]["offers_count"] == 9


def test_parse_search_uses_last_list_on_page_two() -> None:
    query = _adapter().with_page(_adapter().queries(("malopolskie",))[0], 2)
    page = _adapter().parse_search(_search_html("search_page2.html"), query)

    assert page.current_page == 2
    # The streamed payload repeats page 1 first; only the last list is page 2.
    assert page.items[0].external_id == "23298"
    assert page.items[0].title == "Centralnie! Czyżyny"


def test_parse_detail_fixture() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    summary = next(
        item
        for item in _adapter().parse_search(_search_html(), query).items
        if item.external_id == "22399"
    )

    detail_html = (FIXTURES / "investmap" / "detail.html").read_text(encoding="utf-8")
    detail = _adapter().parse_detail(detail_html, summary)

    assert detail.external_id == "22399"
    assert detail.title == "Krzesławickie Tarasy"
    assert detail.market == "primary"
    assert detail.property_type == "flat"
    assert detail.price_kind == "starting"
    assert detail.voivodeship == "malopolskie"
    assert detail.city == "Kraków"
    assert detail.district == "Wzgórza Krzesławickie"
    assert detail.street == "ul. Morcinka"
    assert detail.build_year == 2027
    assert detail.seller_type == "developer"
    assert detail.seller_name == "Risto Deweloper"
    assert detail.description is not None
    assert detail.description.startswith("Inwestycja Krzesławickie Tarasy")
    assert detail.extra["investmap"]["status"] == "w budowie"
    assert detail.extra["investmap"]["offers_count"] == 68


def test_parse_detail_without_optional_fields() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    summary = next(
        item
        for item in _adapter().parse_search(_search_html(), query).items
        if item.external_id == "23380"
    )

    detail_html = (FIXTURES / "investmap" / "detail_simple.html").read_text(
        encoding="utf-8",
    )
    detail = _adapter().parse_detail(detail_html, summary)

    assert detail.city == "Dąbrowa Tarnowska"
    assert detail.street == "ul. Jagiellońska 54B"
    assert detail.district is None
    assert detail.build_year is None
    assert detail.extra["investmap"]["status"] == "zrealizowana"
    assert detail.seller_name == "ALOK Adamczyk Sp. k."
