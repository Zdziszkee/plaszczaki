"""Komunikaty.pl property, tender and bankruptcy notices."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

from plaszczaki_scraper.adapters.base import Query
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing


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
    # The category page is property-only. The shared movable-property guard
    # treats the plural "nieruchomości" as containing "ruchomości", so it would
    # drop every notice here.
    require_property = False

    def with_page(self, query: Query, page: int) -> Query:
        base = re.sub(r"/\d+$", "", query.url)
        url = f"{base}/{max(page, 1)}"
        return replace(query, url=url, page=page)

    def _card(self, anchor: Any) -> Any:
        # Every notice is one ``a.post-card``; the shared heuristic walks up to
        # the list group and merges a dozen notices into a single card.
        return anchor

    def _summary(
        self,
        anchor: Any,
        url: str,
        external_id: str,
        query: Query,
    ) -> Listing | None:
        listing = super()._summary(anchor, url, external_id, query)
        title = anchor.get("title")
        if listing is not None and title:
            return replace(listing, title=" ".join(title.split()))
        return listing
