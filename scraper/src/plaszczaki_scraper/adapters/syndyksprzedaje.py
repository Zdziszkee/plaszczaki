"""Syndyksprzedaje.pl bankruptcy-sale classifieds."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import QuerySpec, StaticHtmlAdapter


class SyndyksprzedajeAdapter(StaticHtmlAdapter):
    id = "syndyksprzedaje"
    site_root = "https://syndyksprzedaje.pl"
    specs = (QuerySpec("nieruchomosci", "/kategoria/nieruchomosci", "sale", "other"),)
    detail_pattern = re.compile(r"^/ogloszenie/\d+-")
    content_selectors = (
        "//article",
        "//*[contains(@class,'content')]",
        "//main",
    )
