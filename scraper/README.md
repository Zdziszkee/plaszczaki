# plaszczaki-scraper

Python sidecar for data collection. Runs in a rootless Podman container managed by
systemd/Quadlet. It writes canonical listings **directly to `data/plaszczaki.db`**,
the SQLite database also used by the web app. The schema is owned by Drizzle in
`web/src/db/schema.ts`; the scraper only verifies and writes rows.

The scope is **małopolskie + śląskie** by default. The catalog in
`config/sources.json` lists every known portal (106 URLs across 99 sources) with
its tier, kind and implementation status. Every source now has a decision:

- `implemented` — adapter exists (see `list-sources`; `gdom` runs as a slow lane
  inside `watch` because its robots.txt asks for a 20-minute crawl delay).
- `planned` — a usable location fact exists (coordinates or a street address
  for the geocoder) but the adapter is not written yet.
- `blocked` — no usable location, paywall/login, WAF/captcha, out-of-scope
  geography, or non-property content. `blocker` records the category and
  `notes` the reason.
- `excluded` — short-term rentals, non-property pages and sites whose inventory
  is already covered by another source.

Parked sources carry `last_verified` and `recheck_days`; `review-sources --due`
refetches the ones past their window and reports challenge, inventory and
location-fact changes.

`list-sources` prints the whole catalog with status, tier and note. Adapters are
added one portal at a time; `run-all` runs every enabled adapter.

## Toolchain

- Python 3.14 (uv-managed; see `.python-version`)
- uv 0.13+
- Scrapling 0.5 (`Fetcher`) for HTTP
- Ruff for linting and formatting
- ty for type checking (beta, pinned exactly)
- pytest for tests

## Commands

Run from the repository root:

```bash
bun run py:sync        # uv sync --locked
bun run py:lint        # ruff check
bun run py:format      # ruff format
bun run py:typecheck   # ty check
bun run py:test        # pytest
bun run py:check       # lint + format check + typecheck
```

Or from this directory:

```bash
uv run python -m plaszczaki_scraper run --source otodom --limit 20
uv run python -m plaszczaki_scraper run --source otodom --dry-run --limit 1
uv run python -m plaszczaki_scraper run --source otodom --mode discover
uv run python -m plaszczaki_scraper run --source otodom --mode backfill
uv run python -m plaszczaki_scraper run-all --tier 1
uv run python -m plaszczaki_scraper run --source otodom --newest
uv run python -m plaszczaki_scraper watch --once
uv run python -m plaszczaki_scraper watch --interval 60
uv run python -m plaszczaki_scraper cycle --limit 200
uv run python -m plaszczaki_scraper run-all --mode run --newest --only-non-incremental
uv run python -m plaszczaki_scraper geocode --limit 100
uv run python -m plaszczaki_scraper geocode --limit 100 --enqueue-existing --requeue-rejected
uv run python -m plaszczaki_scraper list-sources
uv run python -m plaszczaki_scraper probe --source otodom
uv run python -m plaszczaki_scraper probe --tier 1
uv run python -m plaszczaki_scraper audit
uv run python -m plaszczaki_scraper field-audit
uv run python -m plaszczaki_scraper field-audit --source otodom --top 20
uv run python -m plaszczaki_scraper backfill-attributes --dry-run
uv run python -m plaszczaki_scraper backfill-attributes
uv run python -m plaszczaki_scraper backfill-attributes --source otodom --rehydrate-district
uv run python -m plaszczaki_scraper probe --source otodom --fields
uv run python -m plaszczaki_scraper review-sources --due
uv run python -m plaszczaki_scraper dedupe --backfill
uv run python -m plaszczaki_scraper llm models
uv run python -m plaszczaki_scraper llm check
uv run python -m plaszczaki_scraper llm enrich --limit 50
uv run python -m plaszczaki_scraper geodata --part gtfs --force
uv run python -m plaszczaki_scraper geodata --part nature --force
uv run python -m plaszczaki_scraper geodata --part poi --force
uv run python -m plaszczaki_scraper geodata --part elevation
uv run python -m plaszczaki_scraper facts --dry-run
uv run python -m plaszczaki_scraper facts
uv run python -m plaszczaki_scraper facts --pending
uv run python -m plaszczaki_scraper parcels refresh --limit 25
uv run python -m plaszczaki_scraper parcels watch-plans
uv run python -m plaszczaki_scraper parcels status
uv run python -m plaszczaki_scraper rcn import --region malopolskie --dry-run --limit 100
uv run python -m plaszczaki_scraper rcn import --region malopolskie
uv run python -m plaszczaki_scraper rcn sync
uv run python -m plaszczaki_scraper rcn status
uv run python -m plaszczaki_scraper verify-schema
```

`watch` polls only sources whose `incremental` flag is set in
`config/sources.json`, at the `defaults.refresh_minutes` cadence (30 minutes) from
the same file; a per-source `refresh_minutes` overrides it. Each
cycle reads the newest pages
(`incremental_pages`, default 2), skips listings already in the database, and
hydrates only new detail pages. `watch --once` is suitable for a systemd timer.

`cycle` is the scheduled entry point: it partitions the watchable sources into
independent lanes and runs one pass over each:

- `malopolskie:sale`, `malopolskie:rent`, `slaskie:sale`, `slaskie:rent` — each
  lane has its own `--limit` budget and its own last-run timestamp, so a rent
  pass never masks a sale pass and a śląskie pass never masks a małopolskie one.
- `other` — auction/lease/mixed queries (`offer_type` not sale/rent).
- `national` — sources whose search URLs are identical for both voivodeships
  (Gdom, AMW, Nieruchomościowi), so they run once, not twice. Poczta Polska is
  not in this lane: it is non-incremental and its adapter now asks the site for
  each region separately with `?locationId=`.
- `stealth` — sources with `fetch_mode: "stealth"`; they run through the
  Patchright Chromium session and are kept out of the HTTP lanes so a browser
  launch cannot delay the sale/rent passes.

`--offer-type rent` / `--offer-type sale` and `--region slaskie` /
`--region malopolskie` on `watch` remain available for one-off jobs; the mode key
includes the filters.

`--workers N` (env `PLASZCZAKI_SCRAPER_WORKERS`, default 4) scrapes up to N
sources concurrently. Politeness is still per host: at most one job per source
runs at a time, and all workers share one per-host rate limiter and crawl-delay
store, so the aggregate request pace matches a serial pass. Headless-browser
(`fetch_mode: "stealth"`) jobs are capped separately by `--browser-workers`
(env `PLASZCZAKI_BROWSER_WORKERS`, default 1) because each Chromium session
costs several hundred MB. `--workers 1` keeps the original strictly serial
behaviour.

Sources that only offer city pages (Flats, Okolica, Rentumo, Rentola) have
no voivodeship-level URL. They crawl every configured city in each region, not
just Kraków/Katowice, and rotate the city order hourly so a per-lane limit
cannot starve the same towns every pass. Flats uses its allowed listings
sitemap because the city page embeds only the first 16 cards.

`run-all --only-non-incremental` runs the enabled adapters that `watch` does not
poll (the `incremental: false` ones) in one full pass. The nightly
`plaszczaki-full.timer` calls it with `--newest`, so those sources are refreshed
from the newest pages instead of being left to a manual backfill. Sources are
ordered by their last attempt (never run first, then oldest), with query count
as the tie-breaker, so a short pass cannot starve the same big aggregators every
night; `okolica` still needs several nightly passes to backfill its full
city × category matrix.

`--newest` always reads only the two newest pages per query, whatever the
source. A source that has never been backfilled therefore needs one full
`run --source <id>` (no `--newest`) before the incremental passes can keep it
current; the nightly full lane only refreshes those first pages.

`elicytacje-mf` (KAS eLicytacje) runs on the stealth lane. Its search endpoint is
a JSON `POST` issued through the browser context, so the Imperva cookies are
reused; `browser_wait_ms: 15000` lets the challenge clear before the first
request. Details are rendered `/auction/announcements/{uuid}` pages.

`kowr` uses the same stealth lane: its list is filtered with `location=88`
(małopolskie) or `location=94` (śląskie), then details are parsed for price,
area, location and auction date. `pge` reads the public
`datahub.gkpge.pl/api/geo/property` feed with `voivodeshipCode=12/24`; the feed
already contains coordinates, address, price and area, so no detail hydration
is needed. The DGLP Lasów Państwowych PDF index is catalogued as `planned` and
still needs a dedicated parser for its several art. 40a table layouts.

`geocode` drains the street-level geocoding queue in
`data/cache/geocode.db` with Nominatim at 1 req/s. Queries are structured
(`street`, `city`, `postcode`, `state`) and fall back from a house number to the
street when the building cannot be resolved; the building number comes from
`street` or from `address_text`. Jobs for auctions are drained first, ordered by
`auction_date`. `--requeue-rejected` re-opens the jobs an older, less precise
matcher rejected. Only house/street results are accepted; city-only addresses
stay unlocated. Geocoding data © OpenStreetMap contributors.

`gdom` runs inside `cycle`, not as a separate service or quadlet: it is configured
with `crawl_delay_mode: "defer"` and `hydrate_details: false`. Its robots.txt asks
for a 20-minute crawl delay, so the client records the last request time per host
and a pass makes at most one request, stopping with a `deferred` stat when the
delay has not elapsed. The adapter rotates one category per pass. Under the
30-minute `defaults.refresh_minutes` the slow lane is due again every half hour,
so the 20-minute crawl delay is what actually bounds requests; the fourteen
categories rotate in under a day instead of taking two weeks at the old
1440-minute cadence. Detail hydration is skipped because search cards already
carry coordinates and the address.

PDF-backed sources use `pdf.py`: attachments are fetched through the same
polite HTTP client, cached by SHA-256 under `data/cache/pdf/`, and parsed with
`pdfplumber` into text and tables. The first adapter on this lane is
`zgm-gliwice`; documents without a text layer are reported as `needs_ocr`
instead of being guessed.

`run-all` runs every enabled adapter, optionally filtered with `--tier`, and keeps
going when one source fails. `probe` fetches one page per source and reports HTTP
status, JSON-LD/Next.js data, link count and challenge detection; its report is
written to `data/out/source-probes.json`.

`review-sources` refetches the catalogued URL of every `blocked`/`planned` source,
fingerprints the response and diffs it against the previous report in
`data/out/source-review.json`. It flags cleared/appeared challenges, new listing
links, JSON-LD, coordinates and street addresses, so a source that starts
publishing properties is noticed instead of staying parked forever. `--due` only
checks sources past `last_verified + recheck_days`; the monthly
`plaszczaki-review.timer` runs it in the container.

`field-audit` reads the local database without network requests. It reports
per-source coverage for core, attribute, rental, auction and temporal fields,
weights gaps by analytics impact, and inventories raw keys preserved in
`listing.extra`. The JSON report is written to `data/out/field-audit.json`.
`probe --fields` is the optional network counterpart: it parses the first search
page, inventories raw structured keys/labels, and reports canonical field
coverage from the adapter. It does not maintain a generic field-alias registry.

Adapters preserve source-specific parameter payloads in `extra`; the shared
normalizer in `attributes.py` maps them to dedicated columns for condition,
building type/material, heating, windows, ownership, energy certificate,
ceiling height, building floors, elevator, parking, balcony/terrace/garden,
furnishing, pets, air conditioning, security, internet, fencing, administrative
rent, availability and auction appraisal. Fresh writes and maintenance use the
same mapping.

After applying the schema migration, run `backfill-attributes --dry-run` and then
`backfill-attributes`. It is idempotent, supports `--source`/`--limit`, fills
attributes plus missing market, deposit and derived price-per-m² values, and
does not change `first_seen_at`/`last_seen_at` or create scrape observations.
Historical Otodom rows did not store reverse-geocoded districts, so
`--rehydrate-district` refetches stored detail URLs only for rows still missing
a district. Rehydration is opt-in, rate-limited and uses the normal scraper lock.

`dedupe --backfill` recomputes `listing.canonical_key` for stored rows. The key is
derived from the case number and auction date, coordinates, or the normalized
street address; the map endpoints show one representative per key while every
source keeps its own row.

`--mode run` (the default) fetches each search page, hydrates that page's detail
pages and upserts the parsed offers as a batch. `--mode backfill` is the same
long, resumable full job. `--mode discover` is diagnostics only and writes
nothing. `--limit` caps parsed offers per run, `--max-pages` caps discovery per
query, and `--dry-run` prints records without writing.

## Official RCN transactions

`rcn import` streams the official GUGiK GeoParquet exports into dedicated
`rcn_transaction` / `rcn_transaction_object` tables. It does not create listing
rows. The six Małopolskie/Śląskie files are cached under `data/cache/rcn/` and
checked with ETag/Last-Modified; unchanged files are skipped. Imports are
idempotent, reconcile removed objects only after a complete successful snapshot,
and derive conservative comparable prices without splitting multi-property
transaction prices.

```bash
uv run python -m plaszczaki_scraper rcn import --region malopolskie --kind lokale --dry-run --limit 100
uv run python -m plaszczaki_scraper rcn import --region malopolskie
uv run python -m plaszczaki_scraper rcn import --region slaskie
uv run python -m plaszczaki_scraper rcn sync
uv run python -m plaszczaki_scraper rcn status
```

`plaszczaki-rcn.timer` runs `rcn sync` daily. Records without geometry remain in
the database but are excluded from map/comparable queries. The required reuse
notice is: „Wykorzystano/opracowano na podstawie materiałów państwowego zasobu
geodezyjnego i kartograficznego”.

## Configuration

- `config/sources.json` — the single config file: `defaults.rps` (rate fallback),
  `defaults.refresh_minutes` (30-minute recrawl cadence for implemented sources)
  plus one entry per source. Catalog fields are `id`, `label`, `kind`, `tier`,
  `status`, `enabled`, `urls`, `notes`, `last_verified`, `recheck_days` and an
  optional per-source `refresh_minutes`; `implemented` entries add their adapter
  settings in the same
  object: `adapter`, `rps`, `incremental`, `incremental_pages`, `newest_param`,
  `newest_value`, `hydrate_details`, `fetch_mode` (`http`, or `stealth` for
  Scrapling's Patchright Chromium session), `browser_headless` (default `true`),
  `browser_solve_cloudflare` (default `false`), `browser_wait_ms` (default `0`,
  used to wait out Imperva/JS challenges) and `crawl_delay_mode` (`sleep`,
  or `defer` to stop instead of sleeping). Parked sources keep only the catalog
  fields.
- `config/regions.json` — Małopolskie/Śląskie, TERYT codes, bboxes and place lists.
- `config/rcn.json` — official RCN export URL pattern, object layers, streaming
  batch size, spatial grid and comparable-sale defaults.
- `config/facts.json` — deterministic fact-extraction radii, pricing thresholds and
  keyword lists for objective text evidence; it contains no profile weights, point
  budgets, caps or presentation settings.

`PLASZCZAKI_CONFIG_DIR` overrides the config directory and
`PLASZCZAKI_SOURCES_CONFIG` points directly at a `sources.json` file.
`DATABASE_URL` points at the SQLite file (defaults to `data/plaszczaki.db`
under the repo root; the container uses `/data/plaszczaki.db`).
`PLASZCZAKI_CACHE_DIR` stores robots cache and reports (default `data/cache`).

## Database

The web app owns the schema:

```bash
bun run db:push        # apply schema to an existing dev DB
bun run db:migrate     # fresh DB / migration workflow
```

Only fully parsed offers are stored in `listing`; there is no listing lifecycle
status. Every row also carries `canonical_key`: auction notices key on case number
+ date, geolocated offers on rounded coordinates + area, and address-only offers
on the normalized street. The scraper never merges rows, so per-source provenance,
snapshots and run stats stay intact; the map endpoints select one representative
per key (complete data first, then newest). The scraper checks the expected tables/columns at startup and fails with
a clear message if the migration has not been applied.

## Objective listing facts and price evidence

`facts` is deterministic and training-free. It writes the `facts-v1` JSON payload
to `listing.listing_facts`, with `listing_facts_version` and `listing_facts_at`
bookkeeping. Python does not calculate profile weights, penalties, eligibility or
ordering, and it never persists normalized scoring factors.

Each payload contains neutral facts only:

- `geo` — raw distances in km to the nearest rail station, tram stop, lake, river
  and forest, plus station/stop names when known. Rail and tram cover geocoded
  flats, houses and plots; nature covers houses and plots. `config/facts.json`
  caps the search radius (10 km for rail, forest, lake and river; 3 km for tram),
  so `null` means “nothing within reach”, not zero.
- `metrics` — `ceiling_height_m` and `large_windows`.
- `features` — `insulation`, `new_windows`, `charm`, `building_plot`, `utilities`,
  `mountains` and `tourist_area`, each `true`/`false`/`null`.
- `priceEvidence` — matched nearby asks, comparable RCN transactions, the local
  baseline, counts, radii, confidence, discount and an `overpriced` flag.

Large windows require explicit Polish text evidence; ordinary or small window
wording produces `false`, and no window wording stays `null`. Ceiling height uses
the canonical field first, then explicit dimensions from the description. Generic
“wysokie sufity” text does not invent a height. A plot's `building_plot` fact is
only `true`/`false` when the text or cached extraction confirms or excludes it.

`priceEvidence` compares the asking price with nearby similar listings and the
latest successful RCN snapshots. `overpriced` is a simple threshold fact, not a
preference judgment. Changed listings are invalidated automatically and re-extracted
by `watch`, `run` and `run-all`; use `facts --pending` for a manual catch-up.

`geodata` refreshes the open-data cache under `data/cache/`. GTFS comes from
PolishTrainsGTFS (PolRegio, PKP Intercity, Koleje Śląskie/Małopolskie and other
operators); nature uses BDOT10k (regional FlatGeoBuf/SHP) with OpenStreetMap as
a fallback, and POIs come from OpenStreetMap. Missing cache files degrade to
unknown facts rather than failing the scrape.

## Parcel, land-use and local-plan enrichment

`parcels` resolves each geocoded plot listing to a cadastral parcel and records
what the public registers say about it. The schema is owned by Drizzle; the
columns live on `listing` (`parcel_*`) and the full payload in `parcel_facts`.

- **ULDK** (`GetParcelByXY`) turns the listing's WGS84 point into a parcel id,
  obręb and gmina. No API key is required. Parcel references found in the
  title, description or address (tolerant parsing: `446/3`, `dziala 1034`, bare
  `591/27`, plus optional LLM-extracted numbers and obręb) are validated with
  `GetParcelByIdOrNr` and win over an id derived from a coarse point.
  `parcels points` moves plot listings to the exact EGiB parcel centroid; the
  `postprocess` timer runs it before parcel refresh with a bounded budget, and
  moved listings are cleared and re-queued at their new point.
- **EGiB WFS** (`KLASOUZYTKI_EGIB`) gives the land-use class; when a powiat does
  not publish it, **KIEG WFS `GetFeatureInfo`** supplies `Oznaczenie użytku` or
  the classification contour. Missing data is stored as `unknown`, never guessed.
- **Rejestr Urbanistyczny** is queried for both the binding **MPZP** and the
  **plan ogólny gminy (POG)**, including projects with status
  `w opracowaniu` / `w trakcie przyjmowania`. Each plan keeps its registry id,
  status, validity dates, publication date and a deep link.

The land-use code maps to a coarse category (rolna, leśna, budowlana, wodna,
inna). Land and plans are separate facts: a plot can be `R` in EGiB and covered
by a building plan, or the other way round.

`plot_buildability` on `listing` is the single answer for "is this plot
building land?": `yes` as soon as the description, MPZP, POG or a plan in
progress says so, `no` when nothing confirms it and a source excludes it, and
`unknown` otherwise. The facts and plan refresh keep it current;
`plans buildability` backfills it for every plot.

Freshness is driven by two loops:

1. `parcels watch-plans` checks a per-gmina publication watermark in the
   registry. A newer version in either plan family forces the gmina's parcels
   to be re-checked even if their normal TTL has not elapsed.
2. `parcels refresh` drains a SQLite queue in `data/cache/parcel.db`. TTLs live
   in `config/parcels.json`: parcel identity 180 days, EGiB 30 days, plans 7
   days, one day while a plan project is in progress, and negative results 7
   days so a newly adopted plan is not cached away.

Listings that share the same coordinates are enriched once and the profile is
copied to every sibling. Independent points are fetched concurrently
(`budget.workers`), while `host_rps` paces each public register separately: the
plan registry stays at 1.2 requests/s and the parcel registers at 3 requests/s.
MPZP and POG are read from one `plansGroup: "ALL"` response per parcel.

`postprocess` runs both loops (and `parcels points`) with a bounded budget, so
the systemd timer picks up new plans and exact parcel points automatically. Use
`parcels status` to inspect queue depth and coverage by land category and plan
status.

`llm enrich` extracts objective facts (including cadastral parcel numbers and
obręb names when stated) and missing canonical attributes from public
descriptions with any approved OpenCode Go `-free` model and caches them in
`llm_job`. Facts land in `extra.extracted_facts`; attributes validated against
the deterministic maps land in `extra.extracted_attributes` and only fill
columns the sources left empty. Each attempt is marked with the prompt version,
so a row is not reprocessed until `PROMPT_VERSION` changes.
It walks the free-model chain in order and moves to the next available `-free`
model whenever one fails, stopping only when every free model has been tried.
The same lane runs as the last postprocess stage when `postprocess` is called
with `--llm-limit N` (the deploy quadlet uses `--llm-limit 50`).
No model training is performed. Set `OPENCODE_API_KEY` to enable the command.

The scraper does not send email and needs no SMTP configuration. Alerts and any
ordering of offers are owned by the web app, which reads `listing_facts`.

## LLM lane

The LLM lane is optional and separate from deterministic adapters. It discovers
free OpenCode models and tests them:

```bash
python -m plaszczaki_scraper llm models
python -m plaszczaki_scraper llm check
```

Put `OPENCODE_API_KEY` in `~/.config/plaszczaki/scraper.env` (never in the repo).
Free-tier models may be rejected from external clients; `llm check` reports which
ones work and, by default, tests every available `-free` model. Enrichment tries
each available free model in turn: a failing model is skipped for the rest of the
run and the next one is used until the chain is exhausted. `LLM_MODEL_CHAIN`
overrides the preferred order (comma-separated model ids); any remaining free
models are appended after it. Retention terms of each provider still apply.

## Container

```bash
podman build -t localhost/plaszczaki-scraper:0.1.0 -f ../deploy/containers/scraper.Containerfile .
podman run --rm -v "$PWD/../data:/data" localhost/plaszczaki-scraper:0.1.0
```

The container defaults to `cycle --limit 200`, which is what the five-minute
timer runs. Override the command for a backfill or a dry run.

The image installs Patchright Chromium at `/opt/patchright` for
`fetch_mode: "stealth"` sources; the browser is read-only at runtime and uses
`/tmp` for its profile. No Camoufox/Firefox layer is required.

Scheduled runs are defined in `../deploy/quadlet/` and installed to:

- `~/.config/containers/systemd/plaszczaki-scraper.container`
- `~/.config/systemd/user/plaszczaki-scraper.timer`
- `~/.config/containers/systemd/plaszczaki-full.container`
- `~/.config/systemd/user/plaszczaki-full.timer`
- `~/.config/containers/systemd/plaszczaki-review.container`
- `~/.config/systemd/user/plaszczaki-review.timer`

`bun run deploy` copies and enables all timers: the scraper runs `cycle --limit
200` every five minutes, `plaszczaki-full.timer` runs the nightly
`run-all --newest --only-non-incremental` pass at 02:30 with its own lock file,
and `plaszczaki-review.timer` runs the monthly parked-source review. There is no
gdom unit; gdom is a slow lane inside `cycle`. The scraper container binds
`data/` read-write so it can write the database and robots cache; the full-pass
container writes concurrently through SQLite WAL.
