"""Syndyk-licytacje.pl bankruptcy-sale notices (WordPress)."""

from __future__ import annotations

import re

from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec


class SyndykLicytacjeAdapter(HtmlSourceAdapter):
    id = "syndyk-licytacje"
    site_root = "https://syndyk-licytacje.pl"
    specs = (QuerySpec("nieruchomosci", "/category/nieruchomosci/", "auction", "other"),)
    detail_pattern = re.compile(r"^/[a-z0-9][a-z0-9-]+/$")
    exclude_paths = re.compile(
        r"^/(?:category|tag|author|feed|comments|wp-|xmlrpc|polityka|regulamin|kontakt|o-nas)/",
    )
    pagination_style = "path"
    page_pattern = re.compile(r"/page/(\d+)")
    content_selectors = (
        "//div[contains(@class,'et_pb_post')]",
        "//article",
    )
