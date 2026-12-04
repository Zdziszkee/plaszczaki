# plaszczaki

Polish real-estate data platform: a TanStack Start web app and a Python collection
sidecar, sharing one repo-level workspace and runtime data directory.

## Layout

```text
web/        TanStack Start app (routes, UI, Drizzle/SQLite, Better Auth)
scraper/    Python sidecar (scraping + sources/adapter config in scraper/config/sources.json)
deploy/     Containerfiles and Podman quadlets
data/       Runtime only: the single listings DB (plaszczaki.db), geocode cache, scraper output (gitignored)
```

`scraper/config/sources.json` is the single source of truth for both the portal
list and the scraper settings: a `defaults` block plus 99 sources (106 URLs).
Every entry carries catalog fields — `id`, `label`, `kind`, `tier`, `status`,
`enabled`, `urls`, `notes`, `last_verified`, `recheck_days`, `refresh_minutes` —
and `implemented` entries add their adapter fields in the same object:

```json
{
  "defaults": { "rps": 1.0, "refresh_minutes": 30 },
  "sources": [
    {
      "id": "otodom",
      "label": "Otodom",
      "kind": "portal",
      "tier": 1,
      "status": "implemented",
      "enabled": true,
      "urls": ["https://www.otodom.pl"],
      "adapter": "otodom",
      "rps": 1.0,
      "incremental": true,
      "incremental_pages": 2,
      "hydrate_details": true,
      "fetch_mode": "http",
      "crawl_delay_mode": "sleep"
    }
  ]
}
```

Parked sources keep only catalog fields. `defaults.rps` is the rate fallback and
`defaults.refresh_minutes` (30) is the refresh cadence applied to every
implemented source; a per-source `refresh_minutes` still overrides it. The file is
loaded and validated by `scraper/src/plaszczaki_scraper/config.py`; the geographic
scope is separate in `scraper/config/regions.json`, and the web app does not read
any of it.

## Requirements

- Bun >= 1.4 (developed on 1.4.0) — use `bun`, `bun run`, `bunx` only
- Python 3.14 + uv 0.13+ (scraper)
- Podman + systemd/Quadlet (deployment, optional)

## Setup

```bash
bun install                      # installs the web workspace
uv sync --directory scraper --locked
cp web/.env.local.example web/.env.local
```

## Web app

```bash
bun run dev                      # http://localhost:3000
bun run build                    # web/.output (Nitro bun preset)
bun run start                    # run the built server
```

Root scripts delegate to `web/` with `bun run --cwd web <script>`. Use
`bun --bun` for Vite commands so they run on the Bun runtime.

### Environment

`web/.env.local` is loaded by Vite and Drizzle:

```bash
DATABASE_URL="../data/plaszczaki.db"
BETTER_AUTH_URL=http://localhost:3000
BETTER_AUTH_SECRET=
VITE_MAPBOX_TOKEN=
```

`DATABASE_URL` is relative to `web/`. In containers it is absolute (`/data/plaszczaki.db`).
Relative values are resolved against the repository root, so the app always opens the
same file no matter which directory a command runs from. Never commit `.env.local` or secrets.

### Authentication

The whole site is private. A request middleware in `web/src/start.ts` checks the
Better Auth session for every HTML document, `/api/*` route and server function:
anonymous documents redirect to `/login?next=…`, and API/server-function calls
return `401`. Only `/login`, `/register` (while
`BETTER_AUTH_ALLOW_PUBLIC_SIGNUP=true`) and `/api/auth/*` stay public.

The root route repeats the check in `beforeLoad` so client-side navigation also
redirects. Users sign in on `/login`; the header shows the signed-in address and
a sign-out button. The public pages call no server functions, so every server
function is reachable only with a valid session.

### Mapa

`/map` renders a Mapbox Standard night map with custom rail layers. Existing
rail comes from Mapbox Streets; planned and under-construction heavy rail in
Śląskie and Małopolskie comes from a committed OpenStreetMap snapshot at
`web/public/data/planned-rail.geojson` (© OpenStreetMap contributors, ODbL).
Segments belonging to **Port Polska (CPK)** — Katowice–Ostrawa and the
Jastrzębie/Wodzisław connectors — are tagged `program=port-polska` and drawn in
teal with their own toggle. The tag also covers the PLK-managed
Katowice–Mikołów approach, because the investment is joint CPK/PLK. In the
current ZSK plan there is **no Port Polska rail project in Małopolska** beyond
what ZSK's KDP map adds: the former Małopolsko-Śląski hub was dropped, and
Podłęże–Piekiełko is a PKP PLK project shown as ordinary planned rail. The
Katowice–Kraków line that ZSK's KDP map (25.11.2026) plans as part of
Magistrala Południowa comes from the separate KDP layer, not from OSM. The
Olkusz–Kraków improvement is also mapped: it is not a new full line but the
4 km Borowa Górka–Pieczyska connector in Jaworzno (Kolej Plus, PKP PLK). Its
environmental-decision procedure resumed in 2026 and PLK lists 2028–2030.

Kolej Plus has its own lime layer and `web/public/data/kolej-plus.geojson`
(© OpenStreetMap contributors, ODbL). It includes both new lines and
modernisations of existing tracks for the current PKP PLK projects in the two
voivodeships. Refresh it with:

```bash
bun run data:kolej-plus
```

Two Kolej Plus projects from the current list have no mapped public alignment
in OSM yet — Kraków–Niepołomice and LK 198 Pyskowice–Pyskowice Miasto — so they
appear as clearly labelled “przebieg orientacyjny” points, not invented lines.
The rest have mapped geometry. All remaining OSM `construction`/`proposed` rail
stays in the generic “Kolej planowana” layer. Major PLK modernisations that are
not Kolej Plus (E65, E30, Orzesze–Tychy, Tychy–Bieruń) are shown where OSM
already maps works; projects without mapped works are not drawn. Refresh both
snapshots when OSM changes:

```bash
bun run data:planned-rail
bun run data:kolej-plus
```

The scripts query the Overpass API within `PL-24` and `PL-12`, keep the relevant
heavy-rail ways and write deterministic GeoJSON snapshots. The map never calls
Overpass at runtime, and the snapshots are not an official investment schedule.
Kolej Plus project boxes and metadata live in
`web/scripts/kolej-plus-projects.ts`.

The **KDP (ZSK)** toggle draws the planned high-speed corridors of the
Zintegrowana Sieć Kolejowa from `web/public/data/zsk-kdp.geojson`: red for
350 km/h, blue for 250 km/h, always dashed. It is a curated snapshot, not an
OSM extract — ZSK publishes no geometry, only a schematic map, so the corridors
were read from the vector map at <https://zsk.gov.pl/o-projekcie/mapa/>,
georeferenced against Poland's outline (fit error of a few km, well inside the
±20 km accuracy the map itself declares) and labelled with the corridor names
and speeds from Port Polska's KDP map of 25.11.2026. Every feature carries
`corridor`, `section`, `speed` and `status: "schematic"`, and the popup says
plainly that the map shows a corridor, not a final alignment. There is no
refresh script: ZSK has no stable data endpoint, so the file is updated by hand
when the concept changes. Corridors that already have OSM geometry
(Katowice–Ostrawa, Podłęże–Piekiełko) are left to the Port Polska and planned
rail layers, and lines the KDP map shows below 200 km/h are not included.

The **Działki ewidencyjne** toggle draws cadastral parcel borders from the KIEG
WMS (`integracja.gugik.gov.pl`, the free aggregate Geoportal itself renders) as
a raster overlay. The service only returns data below a 1:10,000 scale, so the
layer appears from zoom 16; coverage depends on which powiats joined KIEG.
Attribution is shown in the panel footer. The KIEG URL lives in
`web/src/components/map/layers.ts`.

The same map renders scraped offers from `data/plaszczaki.db`. At low zoom it
shows aggregated cells with counts; from zoom 14 it switches to every individual
listing in the viewport without further clustering. The **Oferty** toggle and its
filters (offer type, property type, price range) are persisted in `localStorage`.
The layer is viewport-driven and calls `/api/listings` or `/api/listings/clusters`
for the current bounds. Clicking a listing opens a preview with its key
attributes, raw distance facts and the beginning of its description. The popup
keeps a deep link to `/map?listing=<id>`, which flies to the listing and opens it.

The map and API expose neutral listing facts only: distances to rail, tram,
water and forest, ceiling height, large windows and text-evidenced attributes
such as insulation, new windows, charm or utilities. There are no scores,
rankings or weighting presets. Legacy `/oferty` URLs redirect to the alerts page;
new alerts are configured under `/alerty`. Facts live in `listing.facts`
(`facts-v1`) and are extracted by the Python sidecar, which writes them directly
to `data/plaszczaki.db`.

Plot listings additionally carry a parcel profile in `listing.parcel_facts`:
the cadastral parcel id (ULDK), the EGiB land-use class (with KIEG as a fallback),
and both the binding MPZP and the plan ogólny gminy (POG, including a project
in preparation) from the Rejestr Urbanistyczny. The map popup and the filters
show the land category and both plan statuses, with the observation date. The
postprocess timer checks a per-gmina publication watermark, so a newly published
plan re-checks affected parcels without waiting for the normal refresh TTL.

### Alerty ofert

`/alerty` is the personal, authenticated alert workbench. Each rule combines any
of the canonical listing fields and neutral facts with `AND`/`OR`/`NOT` groups,
numeric ranges, dates, enum/token conditions and arbitrary map-radius checks.
The editor validates rules, shows matching offers in a live preview and stores
the rule in SQLite. Existing offers form a silent baseline; only listings
discovered after saving the rule can notify.

The **Odległości (przyroda i kolej)** category holds the measured distances:
`geoRailStationKm`, `geoForestKm`, `geoRiverKm`, `geoLakeKm` and
`geoTramStopKm`. Rail and tram are measured for geocoded flats, houses and
plots, nature only for houses and plots. Distances are capped at 10 km (3 km for
tram), and a missing value means “nothing within reach”, so `≤ X km` and `brak`
answer different questions. They come from `facts.geo`, so they only change when
the scraper refreshes `data/cache/nature.json` and `poi.json` and re-extracts
facts:

```bash
uv run --directory scraper python -m plaszczaki_scraper geodata --part nature --force
uv run --directory scraper python -m plaszczaki_scraper geodata --part poi --force
uv run --directory scraper python -m plaszczaki_scraper facts
```

`facts --pending` is not enough after a cache refresh: the facts version does not
change, so a full pass (no `--pending`) is what recomputes the distances.

The `plaszczaki-alerts.timer` worker checks new listing IDs every five minutes.
Matches are always written to the in-app inbox. When SMTP is configured, each
user receives one grouped email per run containing all new matches. SMTP is
optional: without `SMTP_HOST`/`SMTP_FROM`, in-app alerts continue to work and
email delivery is recorded as skipped. Configure `SMTP_HOST`, `SMTP_PORT`,
`SMTP_SECURE`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` and optionally
`APP_URL` in `~/.config/plaszczaki/web.env`.

### Analizy rynku

`/analizy` (alias `/analytics`) to strona analityczna: mediany cen ofertowych z
ogłoszeń (mieszkania, domy, działki, lokale, garaże; sprzedaż, najem, aukcje i
dzierżawa), mediany transakcyjne i wolumeny z RCN, rozkłady, luka ofertowa oraz
otoczenie makro (stopa NBP, WIBOR 3M, POLSTR, rentowność 10-latek, CPI, realna
stopa, stres kredytowy, rentowność najmu). Filtry siedzą w URL, więc każdy widok
można udostępnić. Każdy wykres ma krótką notkę „jak czytać” i tabelę danych.

Ceny transakcyjne można przełączać między nominalnymi a **realnymi (CPI)**.
Indeks CPI liczony jest z miesięcznych odczytów GUS i zapisany w
`analytics_cpi_month`; tabela `analytics_rcn_point` przechowuje poziom CPI dla
miesiąca transakcji, więc deflacja odbywa się w SQL, a nie w JS. Agregaty RCN
czytają z tej tabeli, budowanej automatycznie po nowym imporcie RCN lub zmianie
odczytu CPI (pełny przebieg ~5 s, potem pojedyncze zapytania to milisekundy).
Po wdrożeniu tej wersji uruchom `bun run db:push`, aby dodać tabele
`analytics_*`.

Makro pochodzi z publicznego API finwire.pl (CC BY 4.0) z fallbackiem do FRED;
WIBOR 3M jest dociągany z publicznej strony finwire (GPW Benchmark nie udostępnia
go w darmowym API), a POLSTR — z publicznych stron GPW Benchmark
(`dane_opoznione` + `wartosci_i_statystyki`; tam też jest historia od 2021 r.).
Zakres czasu na stronie obejmuje 1 miesiąc, 3 i 6 miesięcy, 1, 3, 5 i 10 lat.
Wszystko jest cache'owane w `data/cache/analytics-macro.json`;
`bun run data:macro` odświeża ten cache ręcznie.

### Database

SQLite via `bun:sqlite` and Drizzle ORM.

- Schema: `web/src/db/schema.ts`
- Client: `web/src/db/index.ts`
- Drizzle Kit config: `web/drizzle.config.ts`
- Migrations: `web/drizzle/`
- Database file: `data/plaszczaki.db` — the only listings database; both the web
  app and the scraper resolve this file regardless of their working directory

The scraper's Nominatim queue/cache is a separate file at
`data/cache/geocode.db`; it is not part of the Drizzle schema.

```bash
bun run db:generate
bun run db:push
bun run db:migrate
bun run db:studio
```

Databases created with `db:push` may not have rows in `__drizzle_migrations`, so
`db:migrate` can try to replay old migrations. For those databases apply new
additive SQL files from `web/drizzle/` directly (for example
`sqlite3 data/plaszczaki.db < web/drizzle/0014_legal_blonde_phantom.sql`) or keep
using `bun run db:push`.

## Scraper

```bash
uv run --directory scraper python -m plaszczaki_scraper run --source otodom --limit 20
uv run --directory scraper python -m plaszczaki_scraper run --source otodom --newest
uv run --directory scraper python -m plaszczaki_scraper run --source otodom --mode discover
uv run --directory scraper python -m plaszczaki_scraper run --source otodom --mode backfill
uv run --directory scraper python -m plaszczaki_scraper watch --once
uv run --directory scraper python -m plaszczaki_scraper cycle --limit 200 --workers 6
uv run --directory scraper python -m plaszczaki_scraper run-all --mode run --newest --only-non-incremental
uv run --directory scraper python -m plaszczaki_scraper geocode --limit 100 --enqueue-existing
uv run --directory scraper python -m plaszczaki_scraper geocode --limit 100 --requeue-rejected
uv run --directory scraper python -m plaszczaki_scraper list-sources
uv run --directory scraper python -m plaszczaki_scraper audit
uv run --directory scraper python -m plaszczaki_scraper review-sources --due
uv run --directory scraper python -m plaszczaki_scraper dedupe --backfill
uv run --directory scraper python -m plaszczaki_scraper rcn import --region malopolskie --dry-run --limit 100
uv run --directory scraper python -m plaszczaki_scraper rcn import --region malopolskie
uv run --directory scraper python -m plaszczaki_scraper rcn sync
uv run --directory scraper python -m plaszczaki_scraper rcn status
uv run --directory scraper python -m plaszczaki_scraper verify-schema
uv run --directory scraper python -m plaszczaki_scraper llm models
uv run --directory scraper python -m plaszczaki_scraper llm check
bun run py:test
bun run py:lint
bun run py:format
bun run py:typecheck
bun run py:check
```

`scraper/config/sources.json` holds the whole catalog and each implemented
source's adapter settings in one entry — RPS, incremental mode, newest-sort
parameters, detail hydration, fetch mode and crawl-delay mode — with
`defaults.rps` as the fallback and `defaults.refresh_minutes` (30) as the default
source-level recrawl interval; a per-source `refresh_minutes` still overrides it.
The Małopolskie/Śląskie scope is in
`scraper/config/regions.json`. `load_sources_config()` validates the inventory
(https only, no unknown keys, adapter fields only on `implemented` sources, no
normalized duplicates).

The deployed `cycle` command uses one authoritative schedule per source, stored
in `scraper_source_state` (interval, next run, pause window, last status). It is
edited in the admin **Przebieg** page (`/admin/scraper`), which also shows the
next-run queue, worker heartbeats, per-lane run history and tracebacks. Lanes
(region/offer shards) remain execution details in `scraper_run`. The legacy
per-lane `source_schedule` path is still used only by manual `watch` runs.

PDF-only sources go through `scraper/src/plaszczaki_scraper/pdf.py`
(`pdfplumber`, cached under `data/cache/pdf/`); the first adapter using it is
`zgm-gliwice`.

`run` accepts `--region` and `--offer-type`, so each voivodeship and each
transaction is its own job with its own limit and checkpoint. Do not backfill
both regions with one `--limit`: queries run małopolskie first and the limit
cuts śląskie entirely. For example:

```bash
uv run --directory scraper python -m plaszczaki_scraper run --source otodom \
  --region slaskie --offer-type rent --mode backfill
uv run --directory scraper python -m plaszczaki_scraper run --source otodom \
  --region malopolskie --offer-type sale --mode backfill
```

The scraper writes directly to `data/plaszczaki.db`. The listing schema is owned
by Drizzle in `web/src/db/schema.ts`; apply it with `bun run db:push` (or
`bun run db:migrate` on a fresh database) before running the scraper. The scraper
never runs DDL itself.

`run --mode backfill` is a long, resumable job (Otodom is roughly 60k listings in
these two voivodeships). Each search page is hydrated immediately and the parsed
offers are upserted as a batch; unparsed search summaries are never stored. The
systemd timer runs the incremental `watch --once` job, not a backfill.

### RCN — Rejestr Cen Nieruchomości

RCN is a separate transaction dataset, not another listing source. The importer
streams the six official GUGiK GeoParquet exports for Małopolskie/Śląskie into
`rcn_transaction` and `rcn_transaction_object`, using stable IIP identifiers and
object-level price attribution. Files are cached under `data/cache/rcn/` and
synchronized conditionally with ETag/Last-Modified. Missing geometry is retained
but excluded from spatial comparisons.

The map has an optional **Transakcje RCN** layer with property, market and period
filters. Listing popups show nearby comparable transactions from the last 24
months. These are orientational comparisons, not appraisals; a transaction price
can cover multiple properties and county coverage/update latency varies.
Residential-building matches are marked low confidence because RCN does not
reliably distinguish detached houses from multi-family buildings.

Initial import (run each region separately):

```bash
bun run db:push
uv run --directory scraper python -m plaszczaki_scraper rcn import --region malopolskie
uv run --directory scraper python -m plaszczaki_scraper rcn import --region slaskie
```

The daily `plaszczaki-rcn.timer` runs `rcn sync`. RCN data is free to reuse with
attribution: **Wykorzystano/opracowano na podstawie materiałów państwowego zasobu
geodezyjnego i kartograficznego.**

## Deploy (Podman + Quadlet)

One command rebuilds both images first, then stops the running containers,
installs the Quadlets and starts `plaszczaki-web` + `plaszczaki-scraper` again.
Building before stopping means a failed build leaves the previous deployment
serving traffic. The script also strips shell quoting from values in
`~/.config/plaszczaki/*.env`, because Quadlet hands those files to
`podman --env-file`, which does not remove quotes.

`cycle` handles SIGTERM cooperatively: it stops claiming lanes, finishes the
current request, marks active runs `interrupted` and releases their source
schedules, so the next start re-runs them instead of waiting out the recrawl
interval. The container sets `StopTimeout=90`/`TimeoutStopSec=120` to give that
shutdown room. On start the cycle also interrupts any incremental run left
`running` by a killed worker and makes its source due immediately.

```bash
bun run deploy            # or: ./deploy/plaszczaki.sh
```

It is also the only deploy command: there is no separate build, down, restart or
logs script. The systemd units are still there for inspection:

```bash
systemctl --user status plaszczaki-web
journalctl --user -u plaszczaki-web -f
journalctl --user -u plaszczaki-scraper -f
```

The script is a thin wrapper over the manual steps, which are:

```bash
podman build -f deploy/containers/web.Containerfile -t localhost/plaszczaki-web:0.1.0 .
podman build -f deploy/containers/scraper.Containerfile -t localhost/plaszczaki-scraper:0.1.0 scraper/

cp deploy/quadlet/*.container ~/.config/containers/systemd/
cp deploy/quadlet/*.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user start plaszczaki-web plaszczaki-scraper
systemctl --user enable --now plaszczaki-scraper.timer plaszczaki-review.timer
```

Environment files expected by the quadlets live outside the repo (created on the
first `bun run deploy`, mode 0600):

- `~/.config/plaszczaki/web.env` — `DATABASE_URL=/data/plaszczaki.db`,
  `BETTER_AUTH_URL`, `BETTER_AUTH_SECRET`; optional `SMTP_*`, `APP_URL`,
  `BETTER_AUTH_ALLOW_PUBLIC_SIGNUP` and `BETTER_AUTH_ADMIN_USER_IDS`
- `~/.config/plaszczaki/scraper.env` — `DATABASE_URL=/data/plaszczaki.db`,
  `PLASZCZAKI_CACHE_DIR=/data/cache`, optional `OPENCODE_API_KEY` and LLM settings

Images are fully qualified (`docker.io/...`); Quadlets are generated into
`/run/user/$UID/systemd/generator` and autostart at login via their
`WantedBy=default.target`. The scraper is a one-shot job — starting it runs once
and exits. Deploy enables the scraper, full-pass, post-processing, alert,
RCN and review timers: `plaszczaki-scraper.timer` runs
`cycle --limit 200 --workers 6` (independent małopolskie/śląskie × rent/sale
lanes, plus other/national/stealth) every five minutes, `plaszczaki-full.timer` runs
`run-all --newest --only-non-incremental` nightly for the sources the
incremental lanes never poll, `plaszczaki-postprocess.timer` drains bounded
geocode/fact batches and then runs the LLM attribute lane, `plaszczaki-alerts.timer` evaluates new offers and sends
notifications, `plaszczaki-rcn.timer` runs the daily official RCN sync, and
`plaszczaki-review.timer` runs the monthly parked-source review. There is no
separate gdom unit. The scraper image installs Patchright Chromium for the
stealth lane.

Refresh cadence lives in `scraper/config/sources.json`
(`defaults.refresh_minutes`, 30 minutes for every implemented source) and `cycle`
reads it directly. `gdom` is not a separate service or quadlet: it runs inside
`cycle` with `crawl_delay_mode: "defer"` and `hydrate_details: false`. Because its
robots.txt asks for a 20-minute crawl delay, the client records the last request
time per host, makes at most one request per pass, and stops with a `deferred`
stat until the delay elapses. It rotates one category per due pass; the 20-minute
crawl delay still bounds actual requests, but the 30-minute default now cycles
through the categories in under a day instead of waiting a full day per category.
Detail hydration stays off because its search cards already carry coordinates and
the address.

## Checks

```bash
bun run check        # Biome lint + format
bun run typecheck    # tsc --noEmit in web/
bun run py:check     # ruff + ty
bun run py:test      # pytest
bun --bun run build
```

There is no JavaScript test runner configured.
