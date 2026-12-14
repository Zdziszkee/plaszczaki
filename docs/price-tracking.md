# Offer lifecycle and price tracking

The scraper keeps the full history of what happened to an offer: when it
appeared, every price or rent change with its direction, when it disappeared
from the source, and when it came back. The web app reads that history on
`/zmiany-cen`.

## Data model

Schema is owned by Drizzle (`web/src/db/schema.ts`); the Python scraper only
reads and writes it.

`listing` carries the current lifecycle state:

| column | meaning |
| --- | --- |
| `status` | `active` while the source still serves the offer, `gone` after repeated 404/410 |
| `gone_at` | when it was marked gone (cleared when it comes back) |
| `last_checked_at` | last recheck attempt (success, 304, 404 or parse failure) |
| `recheck_misses` | consecutive 404/410 observations |
| `last_price_change_at` | last price/rent change, for sorting and filtering |

`listing_event` is the journal (one row per meaningful change):

| kind | old/new price | when |
| --- | --- | --- |
| `appeared` | new only | first time the offer was stored |
| `price_down` / `price_up` | previous / current | price (or rent) decreased / increased |
| `price_changed` | previous / current | value changed but direction is ambiguous |
| `gone` | old only | two consecutive 404/410 rechecks |
| `republished` | last known / current | the offer was seen again after being gone |

`listing_snapshot` keeps the previous observation of every price change (it
predates the event table and stays for history). Events store both sides, so
the feed does not need to chain snapshots.

## How changes are detected

1. **During normal crawls** (`Database._upsert_one`): an offer that is seen
   again is compared column by column. A price or rent change writes an event
   with its direction, updates `last_price_change_at` and invalidates the
   extracted facts. An offer that was `gone` and is seen again flips back to
   `active` and writes `republished`.
2. **During rechecks** (`recheck` lane): stored offers are fetched again on
   their own schedule, and 404/410 responses increment `recheck_misses`;
   the second consecutive miss marks the offer `gone`.

## Recheck schedule and rate limits

Incremental watch runs are newest-first and skip offers already stored, so
without a recheck lane an existing offer would never be observed again. The
lane is deliberately built on the existing politeness machinery:

- **Same pace, shared limiter.** Rechecks run inside the source's normal
  scheduled cycle and share the process-wide `HostRateLimiter` with
  discovery. The per-host request interval is unchanged: rechecks consume
  part of the existing budget instead of adding a second crawler.
- **Bounded per cycle.** At most `recheck_limit` offers per source cycle
  (default 50), selected oldest-checked-first. With the default 30-minute
  cycle that is a few thousand offers per day per source; the per-offer
  target cadence is `recheck_hours` (default 24).
- **Conditional GET.** When a source returned an `ETag`, the next recheck
  sends `If-None-Match`; an unchanged page answers `304` and costs no parse
  and no write. ETags are stored per offer in `scraper_checkpoint`
  (`recheck:<external_id>`).
- **Robots and crawl delay.** The recheck uses the same `HttpClient`, so
  robots.txt rules and crawl-delay handling apply. A deferred source stops
  the lane instead of sleeping through every offer.
- **Backoff.** `429` and `5xx` responses go through the existing
  `Retry-After`-aware backoff; a blocked source stops the lane for the cycle.
- **One writer, one lane.** The process-wide scraper lock and the
  source-level claim guarantee no two recheck lanes run for the same source
  at once.

Kill switch: `recheck_limit` (set it low or run without the lane) and the
per-source cadence `recheck_hours` are read from `scraper/config/sources.json`
(adapter fields, defaults 50 and 24).

Manual runs use the CLI:

```sh
uv run --directory scraper python -m plaszczaki_scraper recheck --source otodom --limit 100
```

## Guards

- An offer is only marked gone after **two** misses; one transient error does
  not hide a live offer.
- A recheck that parses no price keeps the last known price: a transient parse
  gap must not look like a 100% dump.
- The recheck identity (`source_id`, `external_id`) always comes from the
  stored offer, so a page that suddenly reports another id cannot fork a
  duplicate row.

## Known limits

- Disappearance is detected from HTTP 404/410. Sources that keep the page up
  with an "inactive" banner are not detected yet.
- ETag revalidation only applies to `fetch_mode: http`; stealth browser
  fetches always return the full page.
- Rechecks only run for sources with `hydrate_details: true`, because that is
  where `listing.url` is a detail page.
