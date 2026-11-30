"""Komunikaty.pl property, tender and bankruptcy notices."""

from __future__ import annotations

import re
from dataclasses import replace

from plaszczaki_scraper.adapters.base import Query
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec


class KomunikatyAdapter(HtmlSourceAdapter):
    id = "komunikaty"
    site_root = "https://www.komunikaty.pl"
    specs = (QuerySpec("nieruchomosci", "/ogloszenia/kategoria-nieruchomosci/1", "other", "other"),)
    detail_pattern = re.compile(r"^/ogloszenie/\d+/")
    pagination_style = "custom"
    page_pattern = re.compile(r"/kategoria-nieruchomosci/(\d+)")
    content_selectors = (
        "//*[contains(@class,'tresc')]",
        "//*[contains(@class,'ogloszenie')]",
        "//article",
    )

    def with_page(self, query: Query, page: int) -> Query:
        base = re.sub(r"/\d+$", "", query.url)
        url = f"{base}/{max(page, 1)}"
        return replace(query, url=url, page=page)
