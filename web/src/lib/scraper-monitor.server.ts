import { and, eq, gte, sql } from "drizzle-orm";
import { db } from "#/db";
import {
	scraperRun,
	scraperSourceState,
	scraperWorker,
	sourceCatalog,
} from "#/db/schema";
import type {
	ScraperErrorSample,
	ScraperMonitorDto,
	ScraperMonitorSummary,
	ScraperRunStatus,
	ScraperRunSummary,
	ScraperSourceMonitor,
	ScraperSourceStatus,
	ScraperStatusDto,
} from "#/lib/scraper-monitor-types";

const DEFAULT_RECRAWL_MINUTES = 30;
const STALE_WORKER_MS = 15 * 60 * 1000;
const STALE_RUN_MS = 15 * 60 * 1000;
const MINUTE_MS = 60_000;

type CatalogRow = typeof sourceCatalog.$inferSelect;
type StateRow = typeof scraperSourceState.$inferSelect;

type LatestRunRow = {
	source_id: string;
	mode: string;
	started_at: number;
	finished_at: number | null;
	status: string;
	error: string | null;
	stats: string | null;
	trace: string | null;
	heartbeat_at: number | null;
};

type RawErrorSample = {
	stage?: unknown;
	kind?: unknown;
	error?: unknown;
	url?: unknown;
	query_key?: unknown;
	count?: unknown;
	trace?: unknown;
};

type RunStats = {
	discovered?: number;
	inserted?: number;
	updated?: number;
	unchanged?: number;
	known?: number;
	removed?: number;
	out_of_scope?: number;
	deferred?: number;
	details_attempted?: number;
	details_ok?: number;
	details_failed?: number;
	details_skipped?: number;
	details_denied?: number;
	pages_scanned?: number;
	queries_scanned?: number;
	http_errors?: number;
	parse_errors?: number;
	search_http_errors?: number;
	search_parse_errors?: number;
	skipped_robots?: number;
	blocked_requests?: number;
	error_samples?: RawErrorSample[];
	error_samples_dropped?: number;
	duration_seconds?: number;
	listings_total?: number;
	pages_available?: number;
	coverage_truncated?: number;
};

function toIso(value: Date | number | null | undefined): string | null {
	if (value === null || value === undefined) return null;
	const date = value instanceof Date ? value : new Date(value);
	return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function requiredIso(value: Date | number): string {
	return toIso(value) ?? new Date(0).toISOString();
}

function asNumber(value: unknown): number {
	const parsed = typeof value === "number" ? value : Number(value);
	return Number.isFinite(parsed) ? parsed : 0;
}

function statsValue(value: unknown): RunStats {
	if (value && typeof value === "object" && !Array.isArray(value)) {
		return value as RunStats;
	}
	if (typeof value === "string") {
		try {
			const parsed: unknown = JSON.parse(value);
			return parsed && typeof parsed === "object" && !Array.isArray(parsed)
				? (parsed as RunStats)
				: {};
		} catch {
			return {};
		}
	}
	return {};
}

function runStatus(value: string): ScraperRunStatus {
	switch (value) {
		case "running":
		case "ok":
		case "partial":
		case "failed":
		case "blocked":
		case "empty":
		case "deferred":
		case "interrupted":
			return value;
		default:
			return "partial";
	}
}

function latestRuns(): LatestRunRow[] {
	// Latest run per (source, mode). A plain row_number() window has to rank
	// every run (1.9 s cold); grouping on the covering index takes ~12 ms.
	return db.all<LatestRunRow>(sql`
		SELECT r.source_id, r.mode, r.started_at, r.finished_at, r.status,
		       r.error, r.stats, r.heartbeat_at, r.trace
		FROM scraper_run AS r
		JOIN (
			SELECT source_id, mode, max(started_at) AS latest
			FROM scraper_run
			GROUP BY source_id, mode
		) AS g
		  ON g.source_id = r.source_id AND g.mode = r.mode AND g.latest = r.started_at
		WHERE r.id = (
			SELECT max(s.id) FROM scraper_run AS s
			WHERE s.source_id = g.source_id AND s.mode = g.mode AND s.started_at = g.latest
		)
	`);
}

const BLOCKER_PROBLEMS: Record<string, string> = {
	spa: "Strona działa jako aplikacja SPA — ogłoszenia nie są w HTML i nie ma publicznego API.",
	waf: "Źródło blokuje automatyczny dostęp (WAF / anty-bot).",
	duplicate:
		"Źródło nie jest samodzielnym zbiorem ogłoszeń (duplikat lub feed informacyjny).",
	robots: "Dostęp blokuje robots.txt.",
};

function catalogProblem(catalog: CatalogRow): string | null {
	if (catalog.catalogStatus === "blocked")
		return (
			BLOCKER_PROBLEMS[catalog.blocker] ??
			"Źródło jest zablokowane przez adapter lub robots.txt."
		);
	if (catalog.catalogStatus === "excluded")
		return (
			BLOCKER_PROBLEMS[catalog.blocker] ??
			"Źródło jest poza zakresem scrapowania."
		);
	if (catalog.catalogStatus === "planned")
		return "Źródło jest zaplanowane — adapter nie jest jeszcze gotowy.";
	return null;
}

function runReason(run: LatestRunRow): string | null {
	const error = run.error?.trim();
	if (error) return error;
	const stats = statsValue(run.stats);
	const parts: string[] = [];
	if (stats.details_failed) {
		const attempted = stats.details_attempted || stats.details_failed;
		parts.push(`${stats.details_failed}/${attempted} szczegółów nie pobrano`);
	}
	if (stats.search_http_errors)
		parts.push(`${stats.search_http_errors} błędów HTTP wyszukiwania`);
	if (stats.search_parse_errors)
		parts.push(`${stats.search_parse_errors} błędów parsowania wyszukiwania`);
	if (stats.skipped_robots)
		parts.push(`${stats.skipped_robots} adresów pominiętych przez robots.txt`);
	if (stats.blocked_requests)
		parts.push(`${stats.blocked_requests} zablokowanych żądań`);
	if (stats.coverage_truncated)
		parts.push(
			`${stats.coverage_truncated} zapytań przerwano przed końcem stron (brak sortowania „najnowsze")`,
		);
	return parts.length > 0 ? parts.join("; ") : null;
}

function runSummary(run: LatestRunRow, stats: RunStats): ScraperRunSummary {
	return {
		mode: run.mode,
		status: runStatus(run.status),
		durationSeconds:
			stats.duration_seconds == null ? null : asNumber(stats.duration_seconds),
		discovered: asNumber(stats.discovered),
		known: asNumber(stats.known),
		inserted: asNumber(stats.inserted),
		updated: asNumber(stats.updated),
		unchanged: asNumber(stats.unchanged),
		removed: asNumber(stats.removed),
		outOfScope: asNumber(stats.out_of_scope),
		detailsAttempted: asNumber(stats.details_attempted),
		detailsOk: asNumber(stats.details_ok),
		detailsFailed: asNumber(stats.details_failed),
		httpErrors: asNumber(stats.http_errors),
		searchHttpErrors: asNumber(stats.search_http_errors),
		searchParseErrors: asNumber(stats.search_parse_errors),
		skippedRobots: asNumber(stats.skipped_robots),
		blockedRequests: asNumber(stats.blocked_requests),
		listingsTotal:
			stats.listings_total == null ? null : asNumber(stats.listings_total),
		pagesScanned: asNumber(stats.pages_scanned),
		pagesAvailable: asNumber(stats.pages_available),
		coverageTruncated: asNumber(stats.coverage_truncated),
	};
}

function sampleText(value: unknown): string | null {
	if (typeof value !== "string") return null;
	const trimmed = value.trim();
	return trimmed === "" ? null : trimmed;
}

function toErrorSamples(stats: RunStats): ScraperErrorSample[] {
	const raw = Array.isArray(stats.error_samples) ? stats.error_samples : [];
	return raw.map((sample) => ({
		stage: sampleText(sample.stage) ?? "run",
		kind: sampleText(sample.kind) ?? "error",
		message: sampleText(sample.error) ?? "Nieznany błąd",
		url: sampleText(sample.url),
		queryKey: sampleText(sample.query_key),
		count: Math.max(1, asNumber(sample.count ?? 1)),
		trace: sampleText(sample.trace),
	}));
}

function sourceStatus(
	catalog: CatalogRow,
	state: StateRow | undefined,
	latestRunsByMode: LatestRunRow[],
	now: number,
): { status: ScraperSourceStatus; problems: string[] } {
	const problems: string[] = [];
	const enabled =
		catalog.catalogPresent &&
		catalog.configEnabled &&
		catalog.catalogStatus === "implemented";
	if (!catalog.catalogPresent) problems.push("Źródło zniknęło z katalogu.");
	const parked = catalogProblem(catalog);
	if (parked) {
		problems.push(parked);
	} else if (!catalog.configEnabled) {
		problems.push("Źródło jest wyłączone w konfiguracji.");
	}
	if (!enabled) return { status: "disabled", problems };

	const running = latestRunsByMode.filter((run) => run.status === "running");
	const staleRun = running.some(
		(run) => run.heartbeat_at !== null && now - run.heartbeat_at > STALE_RUN_MS,
	);
	if (staleRun) problems.push("Uruchomienie nie wysyła już sygnału życia.");
	if (running.length > 0) {
		return { status: staleRun ? "stale" : "running", problems };
	}

	if (state?.pausedUntil && state.pausedUntil.getTime() > now) {
		problems.push("Źródło jest wstrzymane przez administratora.");
		return { status: "paused", problems };
	}

	if (!state) {
		problems.push("Brak wpisu harmonogramu dla tego źródła.");
		return { status: "unscheduled", problems };
	}

	const latest = latestRunsByMode
		.slice()
		.sort((a, b) => b.started_at - a.started_at)[0];
	if (latest?.status === "failed" || latest?.status === "blocked") {
		return { status: "error", problems };
	}

	if (state.nextRunAt.getTime() <= now) return { status: "due", problems };
	return { status: "scheduled", problems };
}

function buildMonitor(): ScraperMonitorDto {
	const now = Date.now();
	const catalogRows = db
		.select()
		.from(sourceCatalog)
		.orderBy(sourceCatalog.tier, sourceCatalog.id)
		.all();
	const stateRows = db.select().from(scraperSourceState).all();
	const states = new Map(stateRows.map((state) => [state.sourceId, state]));
	const latest = latestRuns();
	const runsBySource = new Map<string, LatestRunRow[]>();
	for (const run of latest) {
		const rows = runsBySource.get(run.source_id) ?? [];
		rows.push(run);
		runsBySource.set(run.source_id, rows);
	}

	const sources = catalogRows.map((catalog) => {
		const state = states.get(catalog.id);
		const sourceRuns = runsBySource.get(catalog.id) ?? [];
		const configRecrawl =
			catalog.configRefreshMinutes ?? DEFAULT_RECRAWL_MINUTES;
		const recrawl = state?.recrawlMinutes ?? configRecrawl;
		const nextRunAt = state ? requiredIso(state.nextRunAt) : null;
		const pausedUntil = state?.pausedUntil
			? requiredIso(state.pausedUntil)
			: null;
		const effectiveNextRunAt =
			state?.pausedUntil && state.pausedUntil.getTime() > now
				? requiredIso(
						new Date(
							Math.max(state.nextRunAt.getTime(), state.pausedUntil.getTime()),
						),
					)
				: nextRunAt;
		const { status, problems } = sourceStatus(catalog, state, sourceRuns, now);
		const latestRun = sourceRuns
			.slice()
			.sort((a, b) => b.started_at - a.started_at)[0];
		const latestStats = latestRun ? statsValue(latestRun.stats) : null;
		if (
			status === "scheduled" &&
			state?.lastFinishedAt &&
			now - state.lastFinishedAt.getTime() >
				Math.max(recrawl, configRecrawl) * 3 * MINUTE_MS
		) {
			problems.push("Brak nowych danych od dłuższego czasu.");
		}

		return {
			id: catalog.id,
			label: catalog.label,
			homepageUrl: catalog.homepageUrl,
			adapter: catalog.adapter,
			notes: catalog.notes,
			catalogStatus: catalog.catalogStatus,
			recrawlMinutes: recrawl,
			nextRunAt,
			effectiveNextRunAt,
			pausedUntil,
			lastRunAt: toIso(state?.lastRunAt ?? latestRun?.started_at),
			lastFinishedAt: toIso(state?.lastFinishedAt ?? latestRun?.finished_at),
			lastStatus: latestRun ? runStatus(latestRun.status) : null,
			lastMode: latestRun?.mode ?? null,
			lastError: latestRun ? runReason(latestRun) : null,
			lastTrace: latestRun?.trace ?? null,
			lastRun:
				latestRun && latestStats ? runSummary(latestRun, latestStats) : null,
			errorSamples: latestStats ? toErrorSamples(latestStats) : [],
			errorSamplesDropped: latestStats
				? asNumber(latestStats.error_samples_dropped)
				: 0,
			consecutiveFailures: state?.consecutiveFailures ?? 0,
			status,
			problems,
		} satisfies ScraperSourceMonitor;
	});

	const activeIds = new Set(
		catalogRows
			.filter(
				(catalog) =>
					catalog.configEnabled &&
					catalog.catalogPresent &&
					catalog.catalogStatus === "implemented",
			)
			.map((catalog) => catalog.id),
	);
	const activeSources = sources.filter((source) => activeIds.has(source.id));
	const summary: ScraperMonitorSummary = {
		sources: sources.length,
		active: activeSources.length,
		due: activeSources.filter(
			(source) =>
				source.status !== "paused" &&
				source.effectiveNextRunAt !== null &&
				new Date(source.effectiveNextRunAt).getTime() <= now,
		).length,
		paused: sources.filter((source) => source.status === "paused").length,
		running: sources.filter((source) => source.status === "running").length,
		errors: sources.filter(
			(source) => source.status === "error" || source.status === "stale",
		).length,
	};

	return {
		generatedAt: new Date(now).toISOString(),
		summary,
		sources,
	};
}

function statusData(): ScraperStatusDto {
	const now = Date.now();
	const since = now - 24 * 60 * MINUTE_MS;
	const cycle = db
		.select()
		.from(scraperWorker)
		.where(eq(scraperWorker.kind, "cycle"))
		.get();
	const failed24h = asNumber(
		db
			.select({ count: sql<number>`count(*)` })
			.from(scraperRun)
			.where(
				and(
					gte(scraperRun.startedAt, new Date(since)),
					sql`${scraperRun.status} IN ('failed', 'blocked')`,
				),
			)
			.get()?.count,
	);
	const running = asNumber(
		db
			.select({ count: sql<number>`count(*)` })
			.from(scraperRun)
			.where(eq(scraperRun.status, "running"))
			.get()?.count,
	);
	const stateRows = db.select().from(scraperSourceState).all();
	const catalogs = new Map(
		db
			.select({
				id: sourceCatalog.id,
				enabled: sourceCatalog.configEnabled,
				present: sourceCatalog.catalogPresent,
				status: sourceCatalog.catalogStatus,
			})
			.from(sourceCatalog)
			.all()
			.map((row) => [row.id, row]),
	);
	let due = 0;
	let paused = 0;
	for (const state of stateRows) {
		const catalog = catalogs.get(state.sourceId);
		if (
			!catalog ||
			!catalog.enabled ||
			!catalog.present ||
			catalog.status !== "implemented"
		) {
			continue;
		}
		if (state.pausedUntil && state.pausedUntil.getTime() > now) {
			paused += 1;
			continue;
		}
		if (state.nextRunAt.getTime() <= now) due += 1;
	}

	const lastCycleAt = toIso(cycle?.finishedAt ?? cycle?.heartbeatAt);
	const stale =
		!cycle ||
		now - (cycle.finishedAt ?? cycle.heartbeatAt).getTime() > STALE_WORKER_MS;
	const lastCycleStatus = cycle?.status ?? null;
	const status: ScraperStatusDto["status"] = stale
		? "stalled"
		: lastCycleStatus === "failed" || failed24h > 0
			? "error"
			: due > 0
				? "warning"
				: "ok";
	const label =
		status === "stalled"
			? "Scraper: brak cyklu"
			: status === "error"
				? "Scraper: błędy"
				: status === "warning"
					? "Scraper: kolejka"
					: "Scraper: OK";
	return {
		status,
		label,
		lastCycleAt,
		lastCycleStatus,
		failed24h,
		due,
		paused,
		running,
		isAdmin: false,
	};
}

export function getScraperMonitorData(): ScraperMonitorDto {
	return buildMonitor();
}

export function getScraperStatusData(): ScraperStatusDto {
	return statusData();
}
