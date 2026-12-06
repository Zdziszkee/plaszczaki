"""Portalurzedowy.pl municipal sale and lease notices."""

from __future__ import annotations

import re
from typing import Any

from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec


class PortalUrzedowyAdapter(HtmlSourceAdapter):
    id = "portalurzedowy"
    site_root = "https://portalurzedowy.pl"
    specs = (QuerySpec("kategoria-1", "/ogloszenia?kategoria_id=1", "other", "other"),)
    detail_pattern = re.compile(r"^/ogloszenia/[^/?]+$")
    pagination_style = "strona"
    page_pattern = re.compile(r"[?&]strona=(\d+)")
    content_selectors = (
        "//*[contains(@class,'tresc')]",
        "//*[contains(@class,'ogloszen')]",
        "//article",
        "//main",
    )
    # kategoria_id=1 is the property category. The shared movable-property
    # guard treats the plural "nieruchomości" as containing "ruchomości", so it
    # would drop every announcement here.
    require_property = False

    def _card(self, anchor: Any) -> Any:
        # The anchor wraps the whole announcement article; the shared
        # heuristic otherwise walks up to the grid that holds every card.
        return anchor
