"""LicytacjeSyndyka.pl bankruptcy-sale notices."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec


class LicytacjeSyndykaAdapter(HtmlSourceAdapter):
    id = "licytacjesyndyka"
    site_root = "https://licytacjesyndyka.pl"
    specs = (QuerySpec("nieruchomosci", "/nieruchomosci/", "auction", "other"),)
    detail_pattern = re.compile(r"^/ogloszenie-[^/]+/$")
    pagination_style = "query"
    page_pattern = re.compile(r"[?&]page=(\d+)")
    content_selectors = (
        "//*[contains(@class,'announcement')]",
        "//article",
        "//main",
    )
