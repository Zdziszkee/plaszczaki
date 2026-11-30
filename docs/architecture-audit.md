# Architecture audit — plaszczaki

Date: 2026-11-30 · Scope: `web/` (TanStack Start + Drizzle), `scraper/` (Python sidecar), `deploy/`.

## 1. What the system is

| Part | Responsibility | Size |
| --- | --- | --- |
| `scraper/` | Catalog 99 sources, 66 implemented adapters, crawl, parse, geocode, facts, RCN import | ~15.6k LOC core + 26.1k LOC adapters |
| `web/` | Map UI, filters, alerts, admin/scraper monitor, API routes, Drizzle schema (runtime `bun:sqlite`) | ~9.3k LOC lib, 2.8k routes, 9.2k components |
| `deploy/` | Podman quadlets + plain systemd templates, 6 timers, deploy script | — |

Shared contract: one SQLite file `data/plaszczaki.db`. **Drizzle owns the schema, Python only verifies it** (`db.py:verify_schema`). That is the single most important design decision in the repo — and the main source of coupling pain below.

Metrics that frame the rest of this document:

- 71 adapter modules, 52 hand-written `queries()` implementations, 54 hand-written `__init__`, **62 duplicated boilerplate methods** (`__init__` × 44, trivial `with_page` × 18).
- 5 web test files (~1.6k lines) for 20k LOC of web code; 79 pytest files for the scraper. No CI (`.github` absent).
- Web scheduling/state is spread over **3 tables** and **4 code paths**; two of them are live simultaneously.

---

## 2. Critical findings

### C1. Two parallel scheduling systems, both live, mutually unsynchronized

State is split across three tables that describe the same thing:

| Table | Written by | Read by |
| --- | --- | --- |
| `source_schedule` (per `source_id, mode`) | `db.sync_source_catalog`, `db.ensure_source_schedules`, `watch._ensure_schedule`, `watch._claim_schedule` (raw SQL), dead `source-admin.server.ts` | `db.due_source_ids`, `db.claim_source_schedule`, `watch._source_lane_jobs`, lane planner |
| `scraper_source_state` (per `source_id`) | `db.claim_scraper_source`, `db.finish_scraper_source`, `scraper-monitor.server.ts` (live UI) | `watch._source_lane_jobs`, `watch._perform_source_cycle`, monitor UI |
| `source_catalog.period_minutes_override` / `next_run_at_override` / `schedule_version` | `source-admin.server.ts` (dead), `db.sync_source_catalog` | `db._period_minutes`, `watch._effective_period`, `db.due_source_ids` |

Evidence of the duplication being knowingly papered over:

- `db.py:940` `_ensure_scraper_source_state_row()` seeds `scraper_source_state.next_run_at` from `min(next_run_at)` in `source_schedule` — a mirroring step that exists only because two sources of truth exist.
- `watch.py:190` `_ensure_schedule()` has a `getattr(db, "ensure_source_schedules", None)` compatibility branch that falls back to raw `INSERT OR IGNORE INTO source_schedule`, with the comment *"keeps the scheduler compatible with the first scheduling-schema rollout"*.
- `watch.py:247` `_claim_schedule()` likewise re-implements `db.claim_source_schedule` in raw SQL for non-incremental/forced runs.
- `watch.py:1495` `_remove_unplanned_generic_schedules()` deletes `source_schedule` rows the lane planner did not produce — i.e. one scheduler actively erases the other's state.

Consequence: the operator edits `recrawl_minutes` in `/admin/scraper` (→ `scraper_source_state`), while the `cycle` command's lane planner reads `source_schedule`/`source_catalog` overrides. Whether an interval change actually takes effect depends on which entry point runs (`cycle` vs `watch --once` vs `run-all`).

**Fix:** pick `scraper_source_state` as the only source of truth; make `source_schedule` a derived view or drop it; delete override columns from `source_catalog`; move both `claim_*` implementations behind one `Scheduler` class.

### C2. Dead subsystem still shipped: the old source-schedule admin UI

`/admin/sources` is now a redirect stub (`routes/admin/sources.tsx:9`), yet its stack is fully maintained:

- `components/admin/SourcesAdmin.tsx` (869) — imported by nothing.
- `components/admin/SourceScheduleEditor.tsx` (306), `SourceHistory.tsx` (186) — only imported by `SourcesAdmin`.
- `lib/source-admin.server.ts` (744) — only reachable through dead functions.
- `lib/source-admin.functions.ts` (223) — only `getAdminSession` is used (`routes/admin.tsx:17`); the remaining 5 server functions are unreachable.
- `lib/source-admin-types.ts` (194) — still the home of `SourceAdminError`, imported by the *live* monitor module, so it cannot simply be deleted.

The dead module is also stale and **references a column that no longer exists**:

```ts
// lib/source-admin.server.ts:277 — guarded because score_signals_at was dropped
(column) => column.name === "score_signals_at"
```

~2 300 LOC of unreachable UI/server code, one stale column reference, and a table (`source_schedule_audit`) written only by it. This is the single cheapest cleanup in the repo.

**Fix:** move `SourceAdminError` + `AdminSessionUser` into a small shared `admin-errors.ts`; delete `SourcesAdmin`, `SourceScheduleEditor`, `SourceHistory`, `source-admin.server.ts`, and prune `source-admin.functions.ts` to `getAdminSession`.

### C3. The listing field model exists in seven places

Adding one listing field requires editing:

1. `scraper/src/plaszczaki_scraper/models.py` (`Listing`, 62 fields)
2. `scraper/src/plaszczaki_scraper/db.py` (`LISTING_COLUMNS`, `FACT_INPUT_COLUMNS`)
3. `scraper/src/plaszczaki_scraper/db.py` (`EXPECTED_SCHEMA["listing"]`, ~60 columns, hand-maintained mirror of Drizzle)
4. `scraper/src/plaszczaki_scraper/attributes.py` (`ATTRIBUTE_COLUMNS` + normalisation logic)
5. `web/src/db/schema.ts` (`listing` + `ListingFacts` types)
6. `web/src/lib/listing-record.server.ts` (`ListingRow` SQL-row type + row→record mapper)
7. `web/src/lib/listing-types.ts` (`ListingRecord`, ~100 fields)
8. `web/src/lib/alert-fields.ts` (field catalog for rules) + `alert-validation.ts` + `alert-engine.ts`

Nothing checks these agree; drift surfaces as a runtime `SchemaError` or a silently missing field. `attributes.py` even documents the intent — *"there is no generic label/alias registry to keep growing"* — which is right, but the *field list itself* is still copy-pasted.

**Fix (medium effort, high payoff):** generate the Python `Listing` dataclass, `LISTING_COLUMNS`, `EXPECTED_SCHEMA` and the TS `ListingRecord` from `schema.ts` (or a single `fields.json`), checked in via a `bun run codegen` plus a test that fails on drift. The `EXPECTED_SCHEMA` mirror is the highest-value piece: replace it with a generic "all Drizzle columns present" check.

### C4. `db.py` is a 2 024-line god module

One class mixes: connection/PRAGMA management, schema verification, source catalog sync, three scheduling models, worker registry, run lifecycle + stale-run recovery, listing upsert/dedup, price history, facts storage, geocode queue reads, RCN fact reads, and checkpointing. It is imported by 9 modules and is the de-facto application layer.

Symptom: `watch.py` (1754 lines) reaches into `db._immediate()` — a **private** context manager — to compose its own transactions (`watch.py:279`, `watch.py:300`).

**Fix:** split into `db/connection.py`, `db/catalog.py`, `db/scheduling.py`, `db/runs.py`, `db/listings.py`, `db/facts.py`. Keep `Database` as a thin facade for backwards compatibility. Promote `_immediate` to a public `transaction()` helper and stop writing raw SQL outside `db/`.

### C5. Four overlapping CLI entry points with divergent report shapes

`cli.py` (1473 lines, 15 commands) exposes `run`, `run-all`, `watch`, `watch --once`, `cycle`. Each of `_cmd_run`, `_cmd_run_all`, `_cmd_watch`, `_cmd_cycle` re-implements the same bootstrap (load sources, load regions, build `RegionRegistry`, open `Database`, verify schema, sync catalog, open `GeocodeStore`, install `_GeocodeEnqueuer`). Output shapes differ: `results`, `passes[].results`, `cycles[].results` — so `run-alerts`-style consumers wrap them differently, and `_cmd_watch` needs an `if "results" in report` special case.

**Fix:** one `ScrapeSession` context manager for bootstrap; one `RunReport` dataclass; `watch` becomes `cycle --repeat`.

---

## 3. High-severity findings

### H1. `scraper-monitor.server.ts` and `source-admin.server.ts` are near-duplicates

Both contain their own copies of `toIso`, `requiredIso`, `asNumber`, `stringArray`, `snapshot`, `insertAudit`, `updateState`, `DatabaseTransaction`, and a `latestRuns()` window-function query — with **divergent column lists** (the source-admin copy additionally computes `last_success_at`, `last_change_at`, mode-scoped variants). The duplication already caused drift.

**Fix:** one `lib/scraper-runs.ts` with the query + DTO mappers; delete the loser with C2.

### H2. Copy-pasted API route scaffolding

`publicSourceConditions` is copy-pasted verbatim in four routes (`listings.ts`, `listings/clusters.ts`, `listings/stats.ts`, `sources.ts`), and `numberParam` in three. The hex-aggregation pipeline (fine-bin SQL → `aggregateHexagons` → feature mapping → meta) is duplicated between `listings/clusters.ts` and `routes/api/rcn.ts` (~70 lines each).

Also: `listings.ts` queries twice (count + rows) and re-slices `features` in JS *after* `LIMIT` — `returnAll` fetches every listing in the viewport with no cap (`returnAll ? await rowsQuery : ... .limit(limit)`) while `total` is a separate full scan.

**Fix:** `lib/queries/public-sources.ts` (`publicSourceConditions`), `lib/queries/hex.ts` (shared aggregation service), and one `parseLimit(search, {max: 5000})` helper. For `all=true`, cap by bbox size or paginate.

### H3. Adapter layer: 26k lines, 52 hand-rolled query builders, 57 copies of `with_page`

Only 10 adapters use the generic `HtmlSourceAdapter`. The rest are hand-written — defensible for scraping — but the mechanical parts are duplicated:

- 57 identical `with_page` implementations (URL page-param rewrite already exists as `Query.with_page` in `adapters/base.py:36!` — adapters re-implement it anyway).
- 52 near-identical `queries()` loops (`for region in regions: for category in CATEGORIES: ...`).
- 54 custom `__init__` methods that only store `source_id`/`regions`.
- Region→slug mapping re-derived per adapter.

**Fix:** make `Adapter` a concrete base class with default `__init__`, `with_page` delegating to `Query.with_page`, and a declarative `CATEGORIES`/`region_slug()` template. Target: −40 % adapter LOC, no behaviour change. Add a contract test that every registered adapter emits well-formed queries for one region.

### H4. Config `sources.json` (1 911 lines) is the only place adapter settings live, but the web cannot read it

The scraper reads `sources.json`; the web reads `source_catalog` in SQLite, kept in sync by `db.sync_source_catalog()` on every CLI run. So a config change is invisible to the UI until some scraper command runs. Additions (deploy, scheduled jobs) therefore require a manual `sync-sources`.

**Fix:** move the sync into the deploy path (`db:sync-catalog` step) or expose a read-only config endpoint; better, make the DB the source of truth for `enabled`/`refresh_minutes` (it already is, via overrides) and treat `sources.json` as seed data only.

### H5. Alert subsystem has three per-field code paths that must be kept in sync

`alert-fields.ts` (694) declares each field; `alert-validation.ts` (414) validates per kind; `alert-engine.ts` (728) evaluates by field id in a large `listingFieldValue` switch. The header of `alert-fields.ts` says it out loud: *"Keep these lists in sync with alert-validation."* Adding a field = 3 edits + schema + labels.

Also, `AlertFieldDefinition` overlaps `listing-types.ts`/`listing-labels.ts`/`schema.ts`, and nothing enforces that a field id in a stored rule still exists (rules are validated on write, but comparison in `matchesAlert` silently returns `false` for unknown fields).

**Fix:** single `field-registry.ts` where each field declares `{ id, kind, operators, value(listing), validate(), format() }`. Validation and evaluation become table lookups.

### H6. `map/layers.ts` (1 477 lines) is a grab-bag, and the map ships unrelated data layers

One module builds terrain, hillshade, contours, rail, planned rail, Kolej+, boundaries, heatmap, traffic, 3D wind turbines, listing pins, aggregates, RCN, and toggles. `MapView.tsx` (988) additionally owns popup HTML strings, hover state, abort controllers, a hand-rolled details cache, and elevation.

Scope check: `WIND_FARM_SOURCE`, `TURBINE_SITES`, `traffic`, terrain/contours are hardcoded decorations with no product relation to listings. That is over-engineering/scope creep, not a feature.

**Fix:** split `layers.ts` by layer (`layers/terrain.ts`, `layers/rail.ts`, `layers/listings.ts`, `layers/rcn.ts`) behind a shared `MapLayer` interface; move popup rendering out of `MapView` into `map/popups/`; delete or feature-flag the decorative layers.

---

## 4. Medium findings

| # | Finding | Evidence | Fix |
| --- | --- | --- | --- |
| M1 | **Type-only cycle** `models → attributes`, and `Listing.__post_init__` silently mutates attributes | `models.py:11` imports `normalize_attributes`; `attributes.py:20` imports `Listing` only under `TYPE_CHECKING` (no runtime cycle) | Make normalisation explicit at the adapter boundary instead of a hidden constructor side effect |
| M2 | **Dual DB access styles** in TS: Drizzle query builder + raw `db.all(sql\`\`)` + `sqlite3` in Python | `scraper-monitor.server.ts:156`, `source-admin.server.ts:223`, all of `db.py` | Raw SQL is fine for window functions; centralise it in `lib/queries/` instead of inside 900-line server modules |
| M3 | **`source` and `source_catalog` duplicate** `label`, `homepage_url`, `adapter`, `enabled` | `schema.ts:118` vs `schema.ts:127`; both written by `db.upsert_source` / `sync_source_catalog` | Drop `source`, or make it a view over `source_catalog` |
| M4 | Two **audit tables** with identical shape (`source_schedule_audit`, `scraper_audit`) | `schema.ts:197`, `schema.ts:278` | One `audit_log` with `entity_type` |
| M5 | `listing_snapshot` + `price_history_stats` + `llm_job` + `rcn_*` widen the schema, but `todos` is still there from the template | `schema.ts:15` | Delete `todos`; document each extra table's owner |
| M6 | **No CI**; web tests cover only 5 pure modules; the 900-line server modules have zero tests | no `.github`, `web/src/lib/*.test.ts` | Add a pipeline: `bun run check`, `typecheck`, `py:check`, `py:test`, `build` |
| M7 | Repo hygiene: 3.2 GB `data/backups`, 3.1 MB `.playwright-mcp` logs at the root, orphan `__pycache__` for deleted modules (`scoring`, `signals`, `coverage`) | `du`, `__pycache__` | Gitignore/remove; add `data/backups` rotation |
| M8 | Deploy targets **two init systems** with hand-copied unit definitions | `deploy/quadlet/*` and `deploy/systemd/*` both installed by `deploy/plaszczaki.sh:119` | Keep one; generate the other if needed |
| M9 | Six separate timers (`scraper`, `full`, `postprocess`, `rcn`, `alerts`, `review`) each open the same SQLite file; correctness depends on `busy_timeout` and `BEGIN IMMEDIATE` discipline scattered across modules | quadlets + `db._immediate` | Document the writer matrix; funnel all writes through `db.transaction()` with a busy-retry |
| M10 | `web/scripts/*` (rail/planned-rail/kolej-plus fetchers, ~1k LOC) is a third data pipeline outside both `scraper/` and `web/`, writing GeoJSON snapshots into `public/data` | `web/scripts/rail.ts`, `planned-rail-snapshot.ts` | Either move to `scraper/` (it is exactly a scraper concern) or declare it a documented snapshot tool with a refresh date |

---

## 5. Over-engineering / under-engineering balance

**Over-engineered (relative to value):**

- Wind turbines, traffic, terrain/contours layers; `AsciiArt` + `SkylineBackground` on the landing page.
- LLM enrichment lane (`llm.py`, `llm_features.py`, `llm_job` table, free-model allowlists) bolted onto a deterministic pipeline — it adds a network dependency, cache keying, and a second "extraction method" axis (`adapter` / `llm` / `hybrid`) for fields the adapters mostly already fill.
- The lane/worker/checkpoint machinery in `runner.py` + `watch.py` (deadline, heartbeat, stale-run recovery, query rotation, per-worker DB handles) — justified by long crawls, but currently two implementations of it (C1).
- Admin UI affordances (version-conflict retries, audit reasons, request ids) for a single-operator tool.

**Under-engineered (where the real complexity lives):**

- No shared field/type contract between Python and TS (C3).
- No integration test that runs one adapter end-to-end against a temp DB, or that a scrape→web read round-trips.
- No migration verification between `drizzle-kit` output and `EXPECTED_SCHEMA`.

---

## 6. Recommended sequencing

| Phase | Work | Effort | Risk |
| --- | --- | --- | --- |
| **0 (1 day)** | Delete dead admin stack (C2); move `SourceAdminError`; remove `todos`, orphan caches, `.playwright-mcp`, back up/rotate `data/backups`; add CI | S | none |
| **1 (2–3 days)** | Collapse `source-admin.server.ts` + `scraper-monitor.server.ts` into `lib/scraper/runs.ts` (H1); dedupe route helpers (H2) | S–M | low |
| **2 (3–5 days)** | Choose `scraper_source_state` as the single scheduler (C1); delete `source_schedule` mirroring, `_claim_schedule`, `_ensure_schedule` fallbacks; one `claim` in `db/` | M | medium — needs a migration + one `cycle` run to validate |
| **3 (3–5 days)** | Split `db.py` into a package with a facade (C4); make `transaction()` public; move raw SQL out of `watch.py` | M | medium |
| **4 (1 week)** | Field codegen from `schema.ts` → Python dataclass + column lists + TS `ListingRecord`, with a drift test (C3); then `field-registry.ts` for alerts (H5) | L | low once codegen is trusted |
| **5 (1 week)** | Adapter template refactor (H3) + contract test; split `layers.ts` and prune decorative layers (H6); CLI bootstrap unification (C5) | L | low |

Do phases 0–2 first: they remove ~2 300 lines of dead code, one duplicate query layer, and the only correctness bug with user-visible impact (interval edits that do not apply).

---

## 7. Target shape

```
scraper/src/plaszczaki_scraper/
  db/                # connection, catalog, scheduling, runs, listings, facts
  scheduler.py       # single claim/advance implementation (used by cycle + watch)
  runner.py          # one Runner, one RunReport
  cli.py             # thin argument parsing over services
  adapters/
    base.py          # Adapter base class: __init__, queries template, with_page
    registry.py
    <source>.py      # only the source-specific bits

web/src/
  lib/queries/       # public source predicates, hex aggregation, limit parsing
  lib/scraper/       # runs, monitor DTOs, one audit writer
  lib/fields.ts      # generated from schema
  components/map/layers/{terrain,rail,listings,rcn}.ts
  routes/api/*       # thin: parse -> lib/queries -> JSON
```

Guiding rule for future commits: **one writer per fact**. Every duplicated table, query, or field list in this audit is a place where that rule was broken and a future bug will be born.

---

## 8. Implementation status (2026-11-30)

Done in this pass, verified with `bun run check`, `bun run typecheck`, `bun run py:check`, `bun run py:test` (634 passed), `bun test web/src` (46 passed) and `bun --bun run build`:

| Item | Change |
| --- | --- |
| C2 dead admin stack | Deleted `SourcesAdmin.tsx`, `SourceScheduleEditor.tsx`, `SourceHistory.tsx`, `source-admin.server.ts`, `source-admin.functions.ts`, `source-admin-types.ts` (−2 300 LOC). Live types moved to `lib/admin-types.ts`; `getAdminSession` to `lib/admin.functions.ts`. |
| H1 duplicate server modules | Gone with C2: `scraper-monitor.server.ts` is now the only run/schedule reader. |
| H2 route scaffolding | `publicSourceConditions` and limit parsing in `lib/queries/{public-sources,params}.ts`; hex cluster feature mapping in `hexClusterFeatures()` in `lib/hex-aggregation.ts`. Removed 4 predicate copies, 3 `numberParam` copies and 2 hex pipelines. |
| H3 adapter boilerplate | New `BaseAdapter` in `adapters/base.py`; removed 44 duplicated `__init__` and 18 trivial `with_page` methods across 43 adapters (−118 LOC). |
| C4 private transaction access | `Database._immediate()` → public `Database.transaction()`; `watch.py` no longer calls a private method. |
| M5 template table | `todos` removed from `schema.ts`; migration `0015_sour_marvex.sql` drops it. **Not applied** — run `bun run db:migrate`. |
| M6 CI | `.github/workflows/ci.yml` runs web lint/types/build and scraper lint/types/tests. |
| H3 doc correction | The 57 `with_page` bodies are 32 distinct implementations; 18 were trivial delegators, now removed. The remainder are legitimate per-site page schemes. |

Still open (larger, need a migration or live-run validation):

- **C1 scheduler unification** — `source_schedule` vs `scraper_source_state`. Now that no TypeScript code writes `source_schedule`, this is a Python-only refactor, but it changes run admission, so it needs a staged rollout.
- **C3 generated field contract** and **H5 alert field registry**.
- **C4 `db.py` split** (2 000 lines) and **C5 CLI bootstrap unification**.
- **H6 map layer split** and pruning of decorative layers (product decision).
- **M3/M4** `source` vs `source_catalog`, two audit tables.
- **M8/M10** deploy unit duplication; `web/scripts` snapshot pipeline placement.
- Deploy does not run `drizzle-kit migrate`; migrations are manual (`deploy/plaszczaki.sh` has no migrate step).

