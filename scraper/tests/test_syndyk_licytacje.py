from __future__ import annotations

from pathlib import Path

from plaszczaki_scraper.adapters.syndyk_licytacje import SyndykLicytacjeAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

FIXTURES = Path(__file__).parent / "fixtures" / "syndyk-licytacje"


def _adapter() -> SyndykLicytacjeAdapter:
    return SyndykLicytacjeAdapter(
        source_id="syndyk-licytacje",
        regions=RegionRegistry(load_regions_config()),
    )


def test_query_is_the_property_category() -> None:
    query = _adapter().queries(("malopolskie", "slaskie"))[0]

    assert query.url == "https://syndyk-licytacje.pl/category/nieruchomosci/"
    assert query.offer_type == "auction"


def test_with_page_uses_the_wordpress_page_path() -> None:
    query = _adapter().queries(("malopolskie",))[0]
    paged = _adapter().with_page(query, 2)

    assert paged.page == 2
    assert paged.url == "https://syndyk-licytacje.pl/category/nieruchomosci/page/2"


def test_parse_search_keeps_property_posts_only() -> None:
    html = (FIXTURES / "search.html").read_text(encoding="utf-8")
    query = _adapter().queries(("malopolskie", "slaskie"))[0]
    page = _adapter().parse_search(html, query)

    assert page.current_page == 1
    assert page.total_pages == 2
    assert [item.external_id for item in page.items] == [
        "syndyk-sprzeda-nieruchomosc-przy-ul-smoczej-w-warszawie"
    ]

    item = page.items[0]
    assert item.title == "Syndyk sprzeda nieruchomość przy ul. Smoczej w Warszawie"
    assert item.area_m2 == 45.88
    assert item.price_pln == 706_000
    assert item.offer_type == "sale"
