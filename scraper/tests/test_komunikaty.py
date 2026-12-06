from __future__ import annotations

from pathlib import Path

from plaszczaki_scraper.adapters.komunikaty import KomunikatyAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

FIXTURES = Path(__file__).parent / "fixtures" / "komunikaty"


def _adapter() -> KomunikatyAdapter:
    return KomunikatyAdapter(
        source_id="komunikaty",
        regions=RegionRegistry(load_regions_config()),
    )


def test_query_is_the_property_category() -> None:
    query = _adapter().queries(("malopolskie", "slaskie"))[0]

    assert query.url == "https://www.komunikaty.pl/ogloszenia/kategoria-nieruchomosci/1"
    assert query.key == "national:nieruchomosci"


def test_with_page_uses_the_numeric_url_suffix() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    paged = _adapter().with_page(query, 2)

    assert paged.page == 2
    assert paged.url == "https://www.komunikaty.pl/ogloszenia/kategoria-nieruchomosci/2"


def test_parse_search_reads_each_notice_card() -> None:
    html = (FIXTURES / "search.html").read_text(encoding="utf-8")
    query = _adapter().queries(("malopolskie", "slaskie"))[0]
    page = _adapter().parse_search(html, query)

    assert page.current_page == 1
    assert page.total_pages == 2
    assert len(page.items) == 2

    first = page.items[0]
    assert first.external_id == "117501"
    assert first.url.startswith("https://www.komunikaty.pl/ogloszenie/117501/")
    assert first.title == (
        "Burmistrz Miasta Uniejów informuje o wykazie nieruchomości przeznaczonej do sprzedaży"
    )
    assert first.offer_type == "sale"
    assert first.city is None

    second = page.items[1]
    assert second.external_id == "117634"
    assert second.title == "Burmistrz Karpacza informuje o wykazach nieruchomości"
    assert second.city == "Kraków"
