"""Generic server-rendered HTML source adapter.

Many of the smaller catalogued sources share one shape: a paginated category
page linking detail pages, with the street address, price and area either in
the card or on the detail page.  This module implements that flow once; a
source adapter only declares its URLs, detail-link pattern and the selectors
that hold the description and images.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

from plaszczaki_scraper.adapters.base import ParseError, Query, SearchPage
from plaszczaki_scraper.adapters.common import (
    detail_facts,
    find_area,
    find_city,
    find_price,
    find_street,
    find_voivodeship,
    is_property_listing,
    iter_pages_urls,
    max_page_from_links,
    offer_type_from_text,
    property_type_from_text,
    text,
    tree,
    visible_text,
)
from plaszczaki_scraper.models import Listing, OfferType, PropertyType
from plaszczaki_scraper.normalize import normalize_text
from plaszczaki_scraper.regions import RegionRegistry

_CARD_CLASS = re.compile(r"(card|item|offer|ogloszen|announcement|teaser|result|post|entry)", re.I)
_LONG_DIGITS = re.compile(r"(\d{2,})")


@dataclass(frozen=True, slots=True)
class QuerySpec:
    """One category the generic adapter should crawl."""

    key: str
    path: str
    offer_type: OfferType = "sale"
    property_type: PropertyType = "other"
    region: str | None = None


class HtmlSourceAdapter:
    """Shared implementation for the small HTML listing sites."""

    id: str = ""
    site_root: str = ""
    detail_pattern: re.Pattern[str] = re.compile(r"$^")
    specs: tuple[QuerySpec, ...] = ()
    region_specs: tuple[QuerySpec, ...] = ()
    content_selectors: tuple[str, ...] = ()
    image_selectors: tuple[str, ...] = ()
    exclude_keywords: tuple[str, ...] = ()
    exclude_paths: re.Pattern[str] = re.compile(r"$^")
    require_property: bool = True
    fixed_city: str | None = None
    fixed_voivodeship: str | None = None
    pagination_style: str = "query"
    pagination_param: str = "page"
    page_pattern: re.Pattern[str] = re.compile(r"[?&](?:page|paged|strona)=(\d+)")
    detail_from_card: bool = True

    def __init__(self, *, source_id: str, regions: RegionRegistry) -> None:
        self.source_id = source_id
        self.regions = regions

    # -- queries ---------------------------------------------------------
    def queries(self, regions: Sequence[str]) -> list[Query]:
        if self.region_specs:
            queries: list[Query] = []
            for region in regions:
                for spec in self.region_specs:
                    region_id = self.regions.canonical_voivodeship(region) or region
                    queries.append(
                        Query(
                            key=f"{region_id}:{spec.key}",
                            url=self.site_root + spec.path.format(region=region_id),
                            region=region_id,
                            offer_type=spec.offer_type,
                            property_type=spec.property_type,
                        ),
                    )
            return queries
        joined = ",".join(regions) or "national"
        return [
            Query(
                key=f"national:{spec.key}",
                url=urljoin(self.site_root, spec.path),
                region=spec.region or joined,
                offer_type=spec.offer_type,
                property_type=spec.property_type,
            )
            for spec in self.specs
        ]

    def with_page(self, query: Query, page: int) -> Query:
        url = iter_pages_urls(query.url, page, self.pagination_style, self.pagination_param)
        return replace(query, url=url, page=page)

    # -- search ----------------------------------------------------------
    def parse_search(self, html: str, query: Query) -> SearchPage:
        document = tree(html)
        items: list[Listing] = []
        seen: set[str] = set()
        matched_links = 0
        for anchor in document.xpath("//a[@href]"):
            href = anchor.get("href")
            if not href or href.startswith(("#", "mailto:", "javascript:")):
                continue
            absolute = urljoin(query.url, href)
            if urlsplit(absolute).netloc != urlsplit(self.site_root).netloc:
                continue
            if absolute.rstrip("/") == query.url.rstrip("/"):
                continue
            path = urlsplit(absolute).path
            if self.exclude_paths.search(path):
                continue
            if not self._matches_detail(path, absolute):
                continue
            matched_links += 1
            external_id = self.external_id(absolute)
            if external_id is None or external_id in seen:
                continue
            listing = self._summary(anchor, absolute, external_id, query)
            if listing is None:
                continue
            seen.add(external_id)
            items.append(listing)

        total_pages = max_page_from_links(document, self.page_pattern) or query.page
        if matched_links == 0 and not items:
            if self._looks_empty(document):
                total_pages = query.page
            else:
                # The page has content but no link matched the detail pattern:
                # the markup changed, which is a parse failure rather than an
                # empty result set. Without this the run reports "empty" and is
                # indistinguishable from a source that genuinely has no offers.
                raise ParseError(
                    f"no detail links matched {self.detail_pattern.pattern!r} on {query.url}"
                )
        return SearchPage(
            items=items,
            current_page=query.page,
            total_pages=max(total_pages, query.page),
            total_items=len(items) if total_pages == query.page else None,
        )

    def _matches_detail(self, path: str, absolute: str) -> bool:
        return bool(self.detail_pattern.search(path) or self.detail_pattern.search(absolute))

    def _summary(
        self,
        anchor: Any,
        url: str,
        external_id: str,
        query: Query,
    ) -> Listing | None:
        card = self._card(anchor)
        raw = text(card) or ""
        anchor_text = text(anchor)
        heading = text(card.xpath(".//h1 | .//h2 | .//h3 | .//h4"))
        alt = text(card.xpath(".//img/@alt | .//img/@title | .//a/@title"))
        if heading and len(heading) >= 8:
            title = heading
        elif alt and len(alt) >= 8:
            title = alt
        else:
            title = anchor_text or heading or alt
        if title and re.fullmatch(r"[\d\s/]+", title):
            title = alt or heading or title
        title = title or external_id
        if not title:
            return None
        if self.require_property and not is_property_listing(f"{title} {raw}"):
            return None
        normalized = normalize_text(f"{title} {raw}")
        if any(normalize_text(keyword) in normalized for keyword in self.exclude_keywords):
            return None

        city = self.fixed_city or find_city(title, self.regions) or find_city(url, self.regions)
        if city is None:
            location = text(
                card.xpath(
                    ".//*[contains(@class,'location') or contains(@class,'city') "
                    "or contains(@class,'miejscow') or contains(@class,'lokalizacja')]",
                ),
            )
            if location:
                city = find_city(location, self.regions)
        if city is None and (
            find_street(raw) is not None
            or re.search(r"\b(?:gmina|miejscowosc|lokalizacja|adres)\b", normalize_text(raw))
        ):
            city = find_city(raw, self.regions)
        voivodeship = self.fixed_voivodeship or find_voivodeship(raw, self.regions)
        if (
            voivodeship is None
            and self.region_specs
            and query.region in self.regions.config.regions
        ):
            voivodeship = query.region
        price = find_price(raw)
        area = find_area(raw)
        property_type = property_type_from_text(f"{title} {raw}", query.property_type)
        offer_type = offer_type_from_text(f"{title} {raw}", query.offer_type)
        if offer_type == "other":
            offer_type = query.offer_type
        price_kind = "call" if price is None else "asking"
        if price is not None and re.search(
            r"(cena wywolawcza|licytacj|przetarg)",
            normalize_text(raw),
        ):
            price_kind = "starting"

        return Listing(
            source_id=self.source_id,
            external_id=external_id,
            url=url,
            title=title,
            offer_type=offer_type,
            property_type=property_type,
            market="secondary",
            price_kind=price_kind,
            price_unit="monthly" if offer_type in {"rent", "lease"} else "total",
            price_pln=price,
            area_m2=area,
            voivodeship=voivodeship,
            city=city,
            address_text=city,
            extra={"list_text": raw[:1500]},
        )

    def _card(self, anchor: Any) -> Any:
        node = anchor
        best: Any = getattr(anchor, "getparent", lambda: None)()
        for _ in range(6):
            node = getattr(node, "getparent", lambda: None)()
            if node is None:
                break
            classes = node.get("class") or ""
            raw = text(node) or ""
            matches_class = bool(_CARD_CLASS.search(classes)) and len(raw) <= 1500
            has_fact = 20 <= len(raw) <= 1200 and (
                find_price(raw) is not None or find_area(raw) is not None
            )
            if matches_class or has_fact:
                best = node
        return best if best is not None else anchor

    @staticmethod
    def _looks_empty(document: Any) -> bool:
        normalized = normalize_text(visible_text(document))[:4000]
        return "brak ofert" in normalized or "brak ogloszen" in normalized

    # -- detail ----------------------------------------------------------
    def parse_detail(self, html: str, summary: Listing) -> Listing:
        document = tree(html)
        facts = detail_facts(
            document,
            base_url=summary.url,
            regions=self.regions,
            content_selectors=self.content_selectors,
            image_selectors=self.image_selectors,
        )
        title = text(document.xpath("//h1[1]")) or summary.title
        raw = visible_text(document)
        offer_type = offer_type_from_text(title or "", summary.offer_type)
        property_type = property_type_from_text(f"{title} {summary.title}", summary.property_type)
        city = facts.city or summary.city
        street = facts.street or summary.street
        address_text = facts.address_text or summary.address_text
        return replace(
            summary,
            title=title or summary.title,
            description=facts.description or summary.description,
            offer_type=offer_type,
            property_type=property_type,
            price_kind=(
                "call"
                if facts.price_pln is None
                else ("starting" if "cena wywoławcza" in raw.lower() else "asking")
            ),
            price_unit="monthly" if offer_type in {"rent", "lease"} else "total",
            price_pln=facts.price_pln or summary.price_pln,
            area_m2=facts.area_m2 or summary.area_m2,
            rooms=facts.rooms or summary.rooms,
            floor=facts.floor,
            floor_label=facts.floor_label,
            voivodeship=facts.voivodeship or summary.voivodeship,
            city=city,
            street=street,
            address_text=address_text,
            lat=facts.lat,
            lng=facts.lng,
            geo_source="source" if facts.lat is not None else None,
            images=facts.images or summary.images,
            published_at=facts.published_at or summary.published_at,
            modified_at=facts.modified_at or summary.modified_at,
            auction_date=facts.auction_date or summary.auction_date,
            case_number=facts.case_number or summary.case_number,
        )

    # -- helpers ---------------------------------------------------------
    def external_id(self, url: str) -> str | None:
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        for key in ("id", "offer", "offerId"):
            values = query.get(key)
            if values:
                return values[0].split(":", 1)[0]
        segments = [segment for segment in parts.path.split("/") if segment]
        if not segments:
            return None
        last = segments[-1]
        trailing = re.search(r",(\d+)$", last)
        if trailing is not None:
            return trailing.group(1)
        if re.fullmatch(r"\d+", last):
            return last
        if len(segments) >= 2 and re.fullmatch(r"\d+", segments[-2]):
            return segments[-2]
        slug = re.sub(r"[^a-z0-9]+", "-", last.lower()).strip("-")
        return slug or None


class StaticHtmlAdapter(HtmlSourceAdapter):
    """A source whose listing page is a single, unpaginated index."""

    page_pattern = re.compile(r"$^")

    def with_page(self, query: Query, page: int) -> Query:
        return replace(query, page=page)

    def parse_search(self, html: str, query: Query) -> SearchPage:
        page = super().parse_search(html, query)
        return replace(page, total_pages=1)


__all__ = ["HtmlSourceAdapter", "QuerySpec", "StaticHtmlAdapter"]
