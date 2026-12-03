"""Tests for the generic server-rendered HTML adapter.

`HtmlSourceAdapter` drives 17 catalogued sources, so a regression here is a
regression across all of them. These tests pin the parse contract, in
particular the distinction between a genuinely empty result page and a page
whose markup no longer matches the adapter's detail-link pattern.
"""

from __future__ import annotations

import re

import pytest

from plaszczaki_scraper.adapters.base import ParseError, Query
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.config import load_regions_config
from plaszczaki_scraper.regions import RegionRegistry


class _Adapter(HtmlSourceAdapter):
    id = "example"
    site_root = "https://example.test"
    detail_pattern = re.compile(r"/oferty/\d+")
    specs = (QuerySpec(key="sale", path="/nieruchomosci"),)
    require_property = False


@pytest.fixture
def adapter() -> _Adapter:
    return _Adapter(source_id="example", regions=RegionRegistry(load_regions_config()))


@pytest.fixture
def query() -> Query:
    return Query(
        key="sale",
        url="https://example.test/nieruchomosci",
        region="malopolskie",
        offer_type="sale",
        property_type="other",
    )


def _page(body: str) -> str:
    return f"<html><body><main>{body}</main></body></html>"


LISTING_HTML = _page(
    """
    <div class="offer-card">
      <h2>Mieszkanie 3 pokoje Kraków ul. Długa 12</h2>
      <a href="/oferty/12345">Szczegóły</a>
      <span>450 000 zł</span>
      <span>62 m2</span>
    </div>
    <div class="offer-card">
      <h2>Działka budowlana Wieliczka 900 m2</h2>
      <a href="/oferty/67890">Szczegóły</a>
      <span>320 000 zł</span>
    </div>
    """
)


def test_parses_detail_links_into_listings(adapter: _Adapter, query: Query) -> None:
    page = adapter.parse_search(LISTING_HTML, query)

    assert [item.external_id for item in page.items] == ["12345", "67890"]
    assert page.items[0].url == "https://example.test/oferty/12345"
    assert page.current_page == query.page


def test_deduplicates_repeated_external_ids(adapter: _Adapter, query: Query) -> None:
    html = _page(
        """
        <div class="offer-card">
          <h2>Mieszkanie Kraków</h2>
          <a href="/oferty/12345">A</a>
          <a href="/oferty/12345">B</a>
        </div>
        """
    )

    assert len(adapter.parse_search(html, query).items) == 1


def test_ignores_offsite_and_non_detail_links(adapter: _Adapter, query: Query) -> None:
    html = _page(
        """
        <div class="offer-card">
          <h2>Mieszkanie Kraków</h2>
          <a href="/oferty/12345">Detail</a>
          <a href="https://other.test/oferty/999">Offsite</a>
          <a href="/kontakt">Not a detail</a>
        </div>
        """
    )

    assert [item.external_id for item in adapter.parse_search(html, query).items] == ["12345"]


def test_empty_result_page_stops_pagination(adapter: _Adapter, query: Query) -> None:
    """A page that says it has no offers is a legitimate empty result."""
    page = adapter.parse_search(_page("<p>Brak ofert w tym regionie.</p>"), query)

    assert page.items == []
    assert page.total_pages == query.page


def test_content_without_detail_links_raises_parse_error(adapter: _Adapter, query: Query) -> None:
    """Content but no matching detail link means the markup changed.

    Returning an empty page here would report the run as "empty", which is
    indistinguishable from a source that genuinely has no offers.
    """
    html = _page(
        """
        <article class="result">
          <h2>Mieszkanie 3 pokoje Kraków</h2>
          <p>450 000 zł · 62 m2</p>
          <a href="/ogloszenie/12345">Zobacz</a>
        </article>
        """
    )

    with pytest.raises(ParseError, match="no detail links matched"):
        adapter.parse_search(html, query)
