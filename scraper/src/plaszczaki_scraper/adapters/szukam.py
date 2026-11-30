"""Szukam-Nieruchomosci.com commercial classifieds."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec

CATEGORIES = (
    "lokale-uslugowe",
    "lokale-handlowe-sklepy",
    "lokale-gastronomiczne",
    "lokale-restauracje-bary",
    "grunty-deweloperskie",
    "grunty-handlowo-uslugowe",
    "grunty-logistyczne",
    "grunty-lesne",
)


class SzukamAdapter(HtmlSourceAdapter):
    id = "szukam-nieruchomosci"
    site_root = "https://www.szukam-nieruchomosci.com"
    specs = tuple(QuerySpec(slug, f"/oferty/{slug}", "sale", "commercial") for slug in CATEGORIES)
    detail_pattern = re.compile(r"^/oferty/\d+-")
    pagination_style = "path"
    page_pattern = re.compile(r"/page/(\d+)")
    content_selectors = (
        "//*[contains(@class,'oferta')]",
        "//main",
        "//article",
    )
