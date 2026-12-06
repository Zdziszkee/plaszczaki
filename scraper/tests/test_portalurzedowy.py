from __future__ import annotations

from pathlib import Path

from plaszczaki_scraper.adapters.portalurzedowy import PortalUrzedowyAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

FIXTURES = Path(__file__).parent / "fixtures" / "portalurzedowy"


def _adapter() -> PortalUrzedowyAdapter:
    return PortalUrzedowyAdapter(
        source_id="portalurzedowy",
        regions=RegionRegistry(load_regions_config()),
    )


def test_query_is_the_property_category() -> None:
    query = _adapter().queries(("malopolskie", "slaskie"))[0]

    assert query.url == "https://portalurzedowy.pl/ogloszenia?kategoria_id=1"


def test_with_page_adds_the_strona_parameter() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    paged = _adapter().with_page(query, 2)

    assert paged.page == 2
    assert paged.url == "https://portalurzedowy.pl/ogloszenia?kategoria_id=1&strona=2"


def test_parse_search_reads_each_announcement_card() -> None:
    html = (FIXTURES / "search.html").read_text(encoding="utf-8")
    query = _adapter().queries(("malopolskie", "slaskie"))[0]
    page = _adapter().parse_search(html, query)

    assert page.current_page == 1
    assert page.total_pages == 2
    assert len(page.items) == 2

    first = page.items[0]
    assert first.external_id == "wykaz-nieruchomosci-gminy-darlowo-do-dzierzawy"
    assert first.title == "Wykaz nieruchomości Gminy Darłowo przeznaczonych do dzierżawy"
    assert first.price_pln == 1000
    assert first.offer_type == "lease"

    second = page.items[1]
    assert second.title == (
        "Burmistrz Grodkowa ogłasza przetarg na sprzedaż działki w Gałązczycach"
    )
    assert second.property_type == "plot"
    assert second.offer_type == "auction"
