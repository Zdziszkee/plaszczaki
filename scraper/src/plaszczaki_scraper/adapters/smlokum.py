"""Spółdzielnia Mieszkaniowa LOKUM w Sosnowcu (Joomla)."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import QuerySpec, StaticHtmlAdapter


class SmlokumAdapter(StaticHtmlAdapter):
    id = "smlokum"
    site_root = "https://www.smlokum.pl"
    specs = (
        QuerySpec(
            "przetargi",
            "/index.php?option=com_content&view=category&id=9&Itemid=194",
            "other",
            "flat",
        ),
    )
    detail_pattern = re.compile(r"view=article&(?:amp;)?id=", re.I)
    fixed_city = "Sosnowiec"
    fixed_voivodeship = "slaskie"
    content_selectors = (
        "//div[contains(@class,'item-page')]",
        "//div[@id='content']",
        "//article",
    )
