"""Budgeted re-observation of existing offers.

Price and lifecycle tracking needs the source to be asked again about offers
we already know, which is exactly where a naive implementation would get the
project rate limited. This lane is designed around the existing politeness
machinery instead of beside it:

- it runs inside the source's normal schedule and shares the process-wide
  per-host limiter, so it can never raise the request pace above ``rps``;
- per cycle it checks at most ``recheck_limit`` offers, oldest first, and only
  offers not checked within ``recheck_hours``;
- when a source returned an ETag, the next request sends ``If-None-Match`` so
  an unchanged page costs one 304 with no parsing and no writes;
- 429/5xx responses go through ``HttpClient``'s Retry-After backoff, and a
  blocked or crawl-delayed source stops the lane instead of retrying every
  offer;
- a 404/410 marks an offer gone only after two consecutive misses, so one
  transient error cannot hide a live offer.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from plaszczaki_scraper.adapters.base import Adapter, ParseError
from plaszczaki_scraper.config import SourceConfig
from plaszczaki_scraper.db import Database, _row_to_listing
from plaszczaki_scraper.http import (
    CrawlDeferred,
    FetchError,
    HttpBlocked,
    HttpClient,
    RobotsDenied,
    response_html,
)

logger = logging.getLogger(__name__)

#: Consecutive 404/410 observations before an offer is marked gone.
GONE_AFTER_MISSES = 2
RECHECK_CHECKPOINT_PREFIX = "recheck"


def _etag(response: Any) -> str | None:
    headers = getattr(response, "headers", None) or {}
    try:
        value = headers.get("etag") or headers.get("ETag")
    except AttributeError:
        return None
    return str(value) if value else None


def recheck_source(
    db: Database,
    source: SourceConfig,
    adapter: Adapter,
    client: HttpClient,
    *,
    limit: int,
    now_ms: int,
    stale_before_ms: int,
    deadline_at_ms: int | None = None,
) -> dict[str, Any]:
    """Re-observe up to ``limit`` due offers of one source, oldest first.

    Returns counters suitable for a ``scraper_run`` stats payload.
    """
    stats: dict[str, Any] = {
        "source_id": source.id,
        "mode": "recheck",
        "candidates": 0,
        "checked": 0,
        "not_modified": 0,
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "missing": 0,
        "gone": 0,
        "failed": 0,
        "parse_failed": 0,
        "blocked": 0,
        "deferred": 0,
        "robots": 0,
    }
    rows = db.recheck_candidates(
        source.id,
        stale_before_ms=stale_before_ms,
        limit=limit,
    )
    stats["candidates"] = len(rows)

    for row in rows:
        if deadline_at_ms is not None and int(time.time() * 1000) >= deadline_at_ms:
            stats["deferred"] += 1
            break

        listing_id = int(row["id"])
        summary = _row_to_listing(row)
        url = summary.url
        checkpoint_key = f"{RECHECK_CHECKPOINT_PREFIX}:{summary.external_id}"
        checkpoint = db.get_checkpoint(source_id=source.id, query_key=checkpoint_key)
        etag = checkpoint.get("etag") if checkpoint is not None else None
        headers = {"If-None-Match": str(etag)} if etag else None

        try:
            response = client.get(url, headers=headers)
        except RobotsDenied:
            stats["robots"] += 1
            db.mark_listing_checked(listing_id, at_ms=now_ms)
            continue
        except CrawlDeferred:
            # The host asked us to wait; stop instead of hammering the rest.
            stats["deferred"] += 1
            break
        except HttpBlocked:
            # The source is rejecting us: stop the lane for this cycle.
            stats["blocked"] += 1
            break
        except FetchError as exc:
            stats["failed"] += 1
            logger.debug("recheck fetch failed for %s: %s", url, exc)
            db.mark_listing_checked(listing_id, at_ms=now_ms)
            continue

        status = int(getattr(response, "status", 0) or 0)

        if status == 304:
            stats["not_modified"] += 1
            db.mark_listing_checked(listing_id, at_ms=now_ms)
            continue

        if status in {404, 410}:
            outcome = db.record_recheck_miss(
                listing_id,
                at_ms=now_ms,
                gone_after=GONE_AFTER_MISSES,
            )
            stats["gone" if outcome == "gone" else "missing"] += 1
            continue

        if status >= 400:
            stats["failed"] += 1
            db.mark_listing_checked(listing_id, at_ms=now_ms)
            continue

        try:
            detail = adapter.parse_detail(response_html(response), summary)
        except ParseError as exc:
            stats["parse_failed"] += 1
            logger.debug("recheck parse failed for %s: %s", url, exc)
            db.mark_listing_checked(listing_id, at_ms=now_ms)
            continue
        except Exception as exc:  # one adapter bug must not stop the lane
            stats["parse_failed"] += 1
            logger.warning("recheck parser crashed for %s: %s", url, exc)
            db.mark_listing_checked(listing_id, at_ms=now_ms)
            continue

        # The recheck identity is the stored offer, whatever the page says.
        detail.source_id = summary.source_id
        detail.external_id = summary.external_id
        # A page that stopped showing the price must not erase the known one:
        # transient parse gaps would otherwise look like a 100% price dump.
        if detail.price_pln is None and summary.price_pln is not None:
            detail.price_pln = summary.price_pln
        if detail.rent_pln is None and summary.rent_pln is not None:
            detail.rent_pln = summary.rent_pln

        result = db.upsert_listing(detail)
        stats[result.value] += 1
        stats["checked"] += 1

        new_etag = _etag(response)
        if new_etag:
            db.set_checkpoint(
                source_id=source.id,
                query_key=checkpoint_key,
                cursor=None,
                etag=new_etag,
            )

    return stats
