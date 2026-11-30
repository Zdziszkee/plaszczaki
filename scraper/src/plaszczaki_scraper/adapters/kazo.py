"""Kazo.pl classifieds (server-rendered cards, no coordinates)."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import QuerySpec, StaticHtmlAdapter


class KazoAdapter(StaticHtmlAdapter):
    id = "kazo"
    site_root = "https://kazo.pl"
    specs = (QuerySpec("nieruchomosci", "/", "sale", "other"),)
    detail_pattern = re.compile(r"^/[^/]+,\d+$")
    content_selectors = (
        "//*[contains(@class,'oferta')]",
        "//article",
        "//main",
    )
