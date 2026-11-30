"""Dzialkinasprzedaz.pl plot and property classifieds."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import QuerySpec, StaticHtmlAdapter

CATEGORIES = (
    ("dzialki-budowlane", "plot"),
    ("dzialki-rekreacyjne", "plot"),
    ("dzialki-inwestycyjne", "plot"),
    ("dzialki-rolne", "plot"),
)


class DzialkinasprzedazAdapter(StaticHtmlAdapter):
    id = "dzialkinasprzedaz"
    site_root = "https://dzialkinasprzedaz.pl"
    specs = tuple(QuerySpec(slug, f"/ogloszenia/{slug}", "sale", kind) for slug, kind in CATEGORIES)
    detail_pattern = re.compile(r"^/oferty/[^/]+/[^_/]+_[0-9a-z]+$")
    content_selectors = (
        "//*[contains(@class,'oferta')]",
        "//article",
        "//main",
    )
