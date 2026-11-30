"""Tu-Zamieszkam.pl municipal tender database."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec


class TuZamieszkamAdapter(HtmlSourceAdapter):
    id = "tu-zamieszkam"
    site_root = "https://tu-zamieszkam.pl"
    region_specs = (QuerySpec("przetargi", "/przetargi/wojewodztwo/{region}", "auction", "other"),)
    detail_pattern = re.compile(
        r"^/przetargi/(?!gmina/|wojewodztwo/|obserwuj|feed|schowek|miasto/)[^/]+$",
    )
    pagination_style = "strona"
    page_pattern = re.compile(r"[?&]strona=(\d+)")
    content_selectors = (
        "//article",
        "//main",
    )
