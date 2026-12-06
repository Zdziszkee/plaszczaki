"""Syndyk-licytacje.pl bankruptcy-sale notices (WordPress)."""

from __future__ import annotations

import re
from typing import Any

from plaszczaki_scraper.adapters.base import Query
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing

# The "nieruchomości" category also carries movable-asset and receivable
# notices; the shared property guard cannot be used because the Polish plural
# "nieruchomości" contains "ruchomości".
EXCLUDE = (
    "sprzeda akcje",
    "iveco",
    "forda",
    "peugeot",
    "naleznosc",
    "wierzytelnosc",
    "udzialy w spolce",
    "zaproszenie do skladania ofert",
)


class SyndykLicytacjeAdapter(HtmlSourceAdapter):
    id = "syndyk-licytacje"
    site_root = "https://syndyk-licytacje.pl"
    specs = (QuerySpec("nieruchomosci", "/category/nieruchomosci/", "auction", "other"),)
    detail_pattern = re.compile(r"^/[a-z0-9][a-z0-9-]+/$")
    exclude_paths = re.compile(
        r"^/(?:category|tag|author|feed|comments|wp-|xmlrpc|polityka|regulamin|kontakt|o-nas|ogloszenia)/",
    )
    exclude_keywords = EXCLUDE
    require_property = False
    pagination_style = "path"
    page_pattern = re.compile(r"/page/(\d+)")
    content_selectors = (
        "//div[contains(@class,'et_pb_post')]",
        "//article",
    )

    def _card(self, anchor: Any) -> Any:
        # Stay on the post itself; the shared heuristic can climb to the whole
        # list once a small page keeps its text under the length cap.
        article = anchor.xpath("ancestor::article[contains(@class, 'et_pb_post')]")
        return article[0] if article else anchor

    def _summary(
        self,
        anchor: Any,
        url: str,
        external_id: str,
        query: Query,
    ) -> Listing | None:
        # Only links inside a post card are listings; the sidebar repeats the
        # same posts as bare links with no title or excerpt.
        if not anchor.xpath("ancestor::article[contains(@class, 'et_pb_post')]"):
            return None
        return super()._summary(anchor, url, external_id, query)
