from __future__ import annotations

from pathlib import Path

import pytest

from plaszczaki_scraper.adapters.nportal import NportalAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.geocode import build_address
from plaszczaki_scraper.models import Listing
from plaszczaki_scraper.regions import RegionRegistry

FIXTURES = Path(__file__).parent / "fixtures"


def _adapter() -> NportalAdapter:
    return NportalAdapter(source_id="nportal", regions=RegionRegistry(load_regions_config()))


def test_queries_cover_both_regions_and_transactions() -> None:
    queries = _adapter().queries(("malopolskie", "slaskie"))
    assert len(queries) == 18
    assert {query.region for query in queries} == {"malopolskie", "slaskie"}
    assert any(query.url == "http://nportal.pl/mieszkania/malopolskie/" for query in queries)
    assert any(
        query.url == "http://nportal.pl/mieszkania/wynajem/malopolskie/" for query in queries
    )
    assert any(query.url == "http://nportal.pl/komercyjne/slaskie/" for query in queries)


def test_with_page_adds_page_parameter() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    paged = _adapter().with_page(query, 2)
    assert paged.url == "http://nportal.pl/mieszkania/malopolskie/?page=2"
    assert paged.page == 2


def test_parse_search_fixture() -> None:
    html = (FIXTURES / "nportal" / "search.html").read_text(encoding="utf-8")
    query = _adapter().queries(("malopolskie",))[0]
    page = _adapter().parse_search(html, query)

    assert page.current_page == 1
    assert page.total_pages == 280
    assert len(page.items) == 2

    first = page.items[0]
    assert first.external_id == "2149423328"
    assert first.url.endswith("-npo2149423328")
    assert first.price_pln == 439000
    assert first.price_per_m2_pln == 14967
    assert first.area_m2 == 29
    assert first.rooms == 2
    assert first.floor == 3
    assert first.voivodeship == "malopolskie"
    assert first.city == "Kraków"
    assert first.district == "Bieńczyce"
    assert first.street == "Fatimska"
    assert first.description == "Przykładowy opis oferty z balkonem i piwnicą."
    assert first.images == ["http://img1.staticdomy.com.pl/thumbnail/example-1.jpg"]


def test_parse_detail_fixture() -> None:
    search_html = (FIXTURES / "nportal" / "search.html").read_text(encoding="utf-8")
    detail_html = (FIXTURES / "nportal" / "detail.html").read_text(encoding="utf-8")
    query = _adapter().queries(("malopolskie",))[0]
    summary = _adapter().parse_search(search_html, query).items[0]

    detail = _adapter().parse_detail(detail_html, summary)

    assert detail.external_id == "2149423328"
    assert detail.price_pln == 439000
    assert detail.price_per_m2_pln == 14967
    assert detail.area_m2 == 29.33
    assert detail.rooms == 2
    assert detail.floor == 3
    assert detail.build_year == 1975
    assert detail.market == "secondary"
    assert detail.voivodeship == "malopolskie"
    assert detail.city == "Kraków"
    assert detail.district == "Bieńczyce"
    assert detail.street == "Fatimska"
    assert detail.lat == 50.0852949
    assert detail.lng == 20.0319338
    assert detail.geo_source == "source"
    assert "Przykładowy opis nieruchomości" in (detail.description or "")
    assert detail.extra["nportal"]["offer_number"] == "BS1-MS-318818"
    assert detail.modified_at is not None


def test_detail_without_description_uses_title_and_location() -> None:
    html = (FIXTURES / "nportal" / "detail.html").read_text(encoding="utf-8")
    html = html.replace(
        '<div id="description">\n  <p>Przykładowy opis nieruchomości z balkonem, piwnicą i miejscem postojowym.</p>\n'
        "  <p>Mieszkanie znajduje się na trzecim piętrze czteropiętrowego budynku.</p>\n</div>",
        "",
    )
    summary = (
        _adapter()
        .parse_search(
            (FIXTURES / "nportal" / "search.html").read_text(encoding="utf-8"),
            _adapter().queries(("malopolskie",))[0],
        )
        .items[0]
    )

    detail = _adapter().parse_detail(html, summary)

    assert detail.title == "Kraków M., Kraków, Bieńczyce, Bieńczyce, Fatimska"
    assert detail.city == "Kraków"
    assert detail.description == summary.description


def test_detail_without_description_uses_structured_data() -> None:
    html = """
    <html><head><link rel="canonical" href="http://nportal.pl/mieszkania/malopolskie/krakow/oferta-npo123">
    <script type="application/ld+json">{"@type":"Product","name":"Kraków, Fatimska",
    "offers":{"price":"439000"},"address":{"@type":"PostalAddress","addressRegion":"małopolskie",
    "addressLocality":"Kraków","streetAddress":"ul. Fatimska"},"geo":{"latitude":50.085,"longitude":20.032}}</script>
    </head><body></body></html>
    """
    summary = Listing(source_id="nportal", external_id="123", url="http://nportal.pl/oferta-npo123")

    detail = _adapter().parse_detail(html, summary)

    assert detail.title == "Kraków, Fatimska"
    assert detail.city == "Kraków"
    assert detail.street == "Fatimska"
    assert detail.price_pln == 439000
    assert detail.lat == 50.085


def test_canonical_out_of_scope_region_wins_over_breadcrumbs() -> None:
    html = (FIXTURES / "nportal" / "detail.html").read_text(encoding="utf-8")
    html = html.replace(
        "</head>",
        '<link rel="canonical" href="http://nportal.pl/mieszkania/opolskie/brzeg/oferta-npo999"></head>',
    )
    summary = Listing(
        source_id="nportal",
        external_id="2149423328",
        url="http://nportal.pl/oferta/sprzedaz-mieszkanie-krakow-npo2149423328",
        voivodeship="malopolskie",
    )

    detail = _adapter().parse_detail(html, summary)

    assert detail.voivodeship == "opolskie"
    assert detail.lat is None and detail.lng is None


@pytest.mark.parametrize(("lat", "lng"), [("0", "0"), ("52.2297", "21.0122")])
def test_invalid_coordinates_are_dropped_but_address_remains_geocodable(lat: str, lng: str) -> None:
    html = (FIXTURES / "nportal" / "detail.html").read_text(encoding="utf-8")
    html = html.replace('data-lat="50.0852949"', f'data-lat="{lat}"').replace(
        'data-lng="20.0319338"', f'data-lng="{lng}"'
    )
    summary = (
        _adapter()
        .parse_search(
            (FIXTURES / "nportal" / "search.html").read_text(encoding="utf-8"),
            _adapter().queries(("malopolskie",))[0],
        )
        .items[0]
    )

    detail = _adapter().parse_detail(html, summary)

    assert detail.lat is None and detail.lng is None
    assert detail.geo_source is None
    assert detail.address_text == "Fatimska, Kraków"
    assert build_address(detail) == "Fatimska, Kraków, malopolskie"
