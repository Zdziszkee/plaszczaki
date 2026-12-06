from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from plaszczaki_scraper.adapters.luxuryestate import LuxuryEstateAdapter
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry

SEARCH_HTML = """
<html><body>
<script type="application/json" id="tracking-hydration">
[
  {
    "url": "/pl/p12345",
    "title": "Apartament w Krakowie",
    "type": "Apartment",
    "transaction": "sale",
    "geoInfo": {"city": "Krakow", "region": "Lesser Poland Voivodeship"},
    "plotData": {"latitude": 50.06, "longitude": 19.94},
    "area": {"internal": {"amount": 80}},
    "price": {"raw": "1 500 000 PLN"},
    "rooms": 3
  }
]
</script>
</body></html>
"""


def _adapter() -> LuxuryEstateAdapter:
    return LuxuryEstateAdapter(
        source_id="luxuryestate",
        regions=RegionRegistry(load_regions_config()),
    )


def test_queries_use_the_poland_search_page() -> None:
    queries = _adapter().queries(("malopolskie",))
    assert len(queries) == 1
    assert queries[0].url == "https://www.luxuryestate.com/pl/poland"


def test_newest_sorts_by_creation_time_descending() -> None:
    adapter = _adapter()
    query = adapter.queries(("malopolskie",))[0]
    newest = adapter.newest(query)

    params = parse_qs(urlsplit(newest.url).query)
    assert params == {"sort": ["creation-time-desc"]}


def test_with_page_keeps_the_newest_sort() -> None:
    adapter = _adapter()
    query = adapter.newest(adapter.queries(("malopolskie",))[0])
    paged = adapter.with_page(query, 2)

    params = parse_qs(urlsplit(paged.url).query)
    assert params["sort"] == ["creation-time-desc"]
    assert params["page"] == ["2"]
    assert paged.page == 2


def test_parse_search_reads_the_hydration_payload() -> None:
    adapter = _adapter()
    query = adapter.queries(("malopolskie",))[0]
    page = adapter.parse_search(SEARCH_HTML, query)

    assert len(page.items) == 1
    listing = page.items[0]
    assert listing.url == "https://www.luxuryestate.com/pl/p12345"
    assert listing.title == "Apartament w Krakowie"
    assert listing.city == "Krakow"
    assert listing.voivodeship == "malopolskie"
    assert listing.area_m2 == 80.0
    assert listing.rooms == 3
    assert (listing.lat, listing.lng) == (50.06, 19.94)
    assert page.current_page == 1
    assert page.total_pages == 1
