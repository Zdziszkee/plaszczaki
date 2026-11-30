"""Syndyk.org sale notices (Kadence/WordPress)."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec

EXCLUDE = (
    "maszyn",
    "samochod",
    "pojazd",
    "ruchomo",
    "prawo autorskie",
    "wierzytelno",
    "udzialy w spolce",
    "akcje",
    "meble",
)


class SyndykOrgAdapter(HtmlSourceAdapter):
    id = "syndyk-org"
    site_root = "https://syndyk.org"
    specs = (QuerySpec("sprzedaz", "/sprzedaz/", "sale", "other"),)
    detail_pattern = re.compile(r"^/[^/]+/$")
    exclude_paths = re.compile(
        r"^/(?:kategoria|tag|author|feed|polityka|regulamin|kontakt|o-nas|sprzedaz)/?$",
    )
    exclude_keywords = EXCLUDE
    pagination_style = "path"
    page_pattern = re.compile(r"/page/(\d+)")
    content_selectors = (
        "//article//div[contains(@class,'entry-content')]",
        "//article",
    )
