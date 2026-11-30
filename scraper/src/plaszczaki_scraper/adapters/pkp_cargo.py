"""PKP CARGO property sale list.

The company publishes the current sale list as a single server-rendered page
whose items are plain ``<li>`` lines like ``Nowy Sącz, ul. Nawojowska 46``.
There are no coordinates or detail pages, so the geocoder resolves the address.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import replace

from plaszczaki_scraper.adapters.base import Query, SearchPage
from plaszczaki_scraper.adapters.common import (
    find_city,
    find_street,
    street_name,
    text,
    tree,
)
from plaszczaki_scraper.adapters.html_source import HtmlSourceAdapter, QuerySpec
from plaszczaki_scraper.models import Listing, PropertyType

_LIST_PATH = "/nieruchomosci-pkp-cargo/"


class PkpCargoAdapter(HtmlSourceAdapter):
    id = "pkp-cargo"
    site_root = "https://www.pkpcargo.com"
    specs = (QuerySpec("nieruchomosci", _LIST_PATH, "sale", "other"),)
    detail_pattern = re.compile(r"$^")
    content_selectors = ()

    def with_page(self, query: Query, page: int) -> Query:
        return replace(query, page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        document = tree(html)
        items: list[Listing] = []
        seen: set[str] = set()
        for node in document.xpath("//li"):
            raw = text(node) or ""
            if not (14 <= len(raw) <= 300):
                continue
            if not (find_street(raw) or "działka" in raw.lower() or "dzialka" in raw.lower()):
                continue
            if any(marker in raw.lower() for marker in ("cookie", "menu", "kontakt")):
                continue
            digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
            if digest in seen:
                continue
            seen.add(digest)
            street_full = find_street(raw)
            city = find_city(raw, self.regions) or self._leading_city(raw)
            kind: PropertyType = "plot" if "dzia" in raw.lower() else "other"
            items.append(
                Listing(
                    source_id=self.source_id,
                    external_id=digest,
                    url=f"{self.site_root}{_LIST_PATH}",
                    title=raw,
                    description=raw,
                    offer_type="sale",
                    property_type=kind,
                    market="secondary",
                    price_kind="call",
                    city=city,
                    street=street_name(street_full),
                    address_text=raw,
                    seller_name="PKP CARGO S.A.",
                ),
            )
        return SearchPage(items=items, current_page=1, total_pages=1, total_items=len(items))

    def parse_detail(self, html: str, summary: Listing) -> Listing:
        return summary

    @staticmethod
    def _leading_city(raw: str) -> str | None:
        head = raw.split(",", 1)[0].strip()
        return head if head and len(head) <= 40 and "ul." not in head.lower() else None
