import { and, desc, eq, gte, lt, sql } from "drizzle-orm";
import { db } from "#/db";
import {
	scraperAudit,
	scraperRun,
	scraperSourceState,
	scraperWorker,
	sourceCatalog,
} from "#/db/schema";
import {
	type AdminSessionUser,
	SourceAdminError,
	type SourceScheduleJsonObject,
} from "#/lib/admin-types";
import type {
	PauseSourceInput,
	ResumeSourceInput,
	RunSourceNowInput,
	ScraperErrorSample,
	ScraperLaneSnapshot,
	ScraperMonitorDto,
	ScraperMonitorSummary,
	ScraperMutationResult,
	ScraperRunDetail,
	ScraperRunListInput,
	ScraperRunStats,
	ScraperRunStatus,
	ScraperRunSummary,
	ScraperSourceMonitor,
	ScraperSourceRunAggregate,
	ScraperSourceStatus,
	ScraperStatusDto,
	ScraperWorkerDto,
	UpdateRecrawlInput,
} from "#/lib/scraper-monitor-types";

const DEFAULT_RECRAWL_MINUTES = 60;
const STALE_WORKER_MS = 15 * 60 * 1000;
const STALE_RUN_MS = 15 * 60 * 1000;
const MINUTE_MS = 60_000;
const MAX_RECRAWL_MINUTES = 525_600;

type CatalogRow = typeof sourceCatalog.$inferSelect;
type StateRow = typeof scraperSourceState.$inferSelect;
type RunRow = typeof scraperRun.$inferSelect;
type WorkerRow = typeof scraperWorker.$inferSelect;

type LatestRunRow = {
	source_id: string;
	mode: string;
	lane: string | null;
	region_ids: unknown;
	offer_types: unknown;
	started_at: number;
	finished_at: number | null;
	status: string;
	error: string | null;
	stats: string | null;
	trace: string | null;
	worker_id: string | null;
	heartbeat_at: number | null;
};

type AggregateRow = {
	source_id: string;
	runs: number;
	ok: number;
	partial: number;
	failed: number;
	blocked: number;
	empty: number;
	inserted: number;
	updated: number;
	failures: number;
};

type DatabaseTransaction = Parameters<Parameters<typeof db.transaction>[0]>[0];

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

function stringArray(value: unknown): string[] {
	if (Array.isArray(value)) {
		return value.filter((entry): entry is string => typeof entry === "string");
	}
	if (typeof value === "string") {
		try {
			const parsed: unknown = JSON.parse(value);
			return Array.isArray(parsed)
				? parsed.filter((entry): entry is string => typeof entry === "string")
				: [];
		} catch {
			return [];
		}
	}
	return [];
}

function statsValue(value: unknown): ScraperRunStats {
	if (value && typeof value === "object" && !Array.isArray(value)) {
		return value as ScraperRunStats;
	}
	if (typeof value === "string") {
		try {
			const parsed: unknown = JSON.parse(value);
			return parsed && typeof parsed === "object" && !Array.isArray(parsed)
				? (parsed as ScraperRunStats)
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

function durationSeconds(
	startedAt: Date | number,
	finishedAt: Date | number | null,
): number | null {
	const start = startedAt instanceof Date ? startedAt.getTime() : startedAt;
	const finish =
		finishedAt instanceof Date
			? finishedAt.getTime()
			: finishedAt === null
				? null
				: finishedAt;
	return finish === null ? null : Math.round((finish - start) / 100) / 10;
}

function latestRuns(): LatestRunRow[] {
	return db.all<LatestRunRow>(sql`
		WITH ranked AS (
			SELECT r.*,
				row_number() OVER (
					PARTITION BY r.source_id, r.mode
					ORDER BY r.started_at DESC, r.id DESC
				) AS latest_rank
			FROM scraper_run AS r
		)
		SELECT source_id, mode, lane, region_ids, offer_types, started_at,
		       finished_at, status, error, stats, worker_id, heartbeat_at,
		       substr(trace, 1, 6000) AS trace
		FROM ranked
		WHERE latest_rank = 1
	`);
}

function aggregates24h(since: number): Map<string, ScraperSourceRunAggregate> {
	const rows = db.all<AggregateRow>(sql`
		SELECT source_id,
		       COUNT(*) AS runs,
		       SUM(CASE WHEN status = 'ok' THEN 1 ELSE 0 END) AS ok,
		       SUM(CASE WHEN status = 'partial' THEN 1 ELSE 0 END) AS partial,
		       SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed,
		       SUM(CASE WHEN status = 'blocked' THEN 1 ELSE 0 END) AS blocked,
		       SUM(CASE WHEN status = 'empty' THEN 1 ELSE 0 END) AS empty,
		       SUM(CASE WHEN json_valid(stats)
		                THEN coalesce(json_extract(stats, '$.inserted'), 0)
		                ELSE 0 END) AS inserted,
		       SUM(CASE WHEN json_valid(stats)
		                THEN coalesce(json_extract(stats, '$.updated'), 0)
		                ELSE 0 END) AS updated,
		       SUM(CASE WHEN json_valid(stats)
		                THEN coalesce(json_extract(stats, '$.details_failed'), 0)
		                   + coalesce(json_extract(stats, '$.search_http_errors'), 0)
		                   + coalesce(json_extract(stats, '$.search_parse_errors'), 0)
		                ELSE 0 END) AS failures
		FROM scraper_run
		WHERE started_at >= ${since}
		GROUP BY source_id
	`);
	return new Map(
		rows.map((row) => [
			row.source_id,
			{
				runs: asNumber(row.runs),
				ok: asNumber(row.ok),
				partial: asNumber(row.partial),
				failed: asNumber(row.failed),
				blocked: asNumber(row.blocked),
				empty: asNumber(row.empty),
				inserted: asNumber(row.inserted),
				updated: asNumber(row.updated),
				failures: asNumber(row.failures),
			},
		]),
	);
}

function emptyAggregate(): ScraperSourceRunAggregate {
	return {
		runs: 0,
		ok: 0,
		partial: 0,
		failed: 0,
		blocked: 0,
		empty: 0,
		inserted: 0,
		updated: 0,
		failures: 0,
	};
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
	return parts.length > 0 ? parts.join("; ") : null;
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
		problems.push(
			runReason(latest) ?? "Ostatnie uruchomienie zakończyło się błędem.",
		);
		return { status: "error", problems };
	}
	if (latest?.status === "partial") {
		problems.push(
			runReason(latest) ?? "Ostatnie uruchomienie zakończyło się częściowo.",
		);
	}

	if (state.nextRunAt.getTime() <= now) return { status: "due", problems };
	return { status: "scheduled", problems };
}

function laneSnapshots(
	runs: LatestRunRow[],
	nextRunAt: string | null,
): ScraperLaneSnapshot[] {
	return runs
		.slice()
		.sort((a, b) => a.mode.localeCompare(b.mode))
		.map((run) => ({
			mode: run.mode,
			lane: run.lane,
			nextDueAt: nextRunAt,
			lastStatus: runStatus(run.status),
			lastRunAt: toIso(run.started_at),
			lastError: run.error,
			lastTrace: run.trace,
		}));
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
	const aggregate = aggregates24h(now - 24 * 60 * MINUTE_MS);
	const workers = db.select().from(scraperWorker).all();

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
		const aggregateRow = aggregate.get(catalog.id) ?? emptyAggregate();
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
			kind: catalog.kind,
			tier: catalog.tier,
			catalogStatus: catalog.catalogStatus,
			configEnabled: catalog.configEnabled,
			catalogPresent: catalog.catalogPresent,
			notes: catalog.notes,
			blocker: catalog.blocker,
			recrawlMinutes: recrawl,
			configRecrawlMinutes: configRecrawl,
			nextRunAt,
			effectiveNextRunAt,
			pausedUntil,
			lastRunAt: toIso(state?.lastRunAt ?? latestRun?.started_at),
			lastFinishedAt: toIso(state?.lastFinishedAt ?? latestRun?.finished_at),
			lastStatus: latestRun ? runStatus(latestRun.status) : null,
			lastError: latestRun?.error ?? null,
			lastTrace: latestRun?.trace ?? null,
			consecutiveFailures: state?.consecutiveFailures ?? 0,
			version: state?.version ?? 1,
			hasState: state !== undefined,
			status,
			problems,
			aggregate: aggregateRow,
			lanes: laneSnapshots(sourceRuns, nextRunAt),
		} satisfies ScraperSourceMonitor;
	});

	const enabledSources = sources.filter(
		(source) =>
			source.configEnabled &&
			source.catalogPresent &&
			source.catalogStatus === "implemented",
	);
	const summary: ScraperMonitorSummary = {
		sources: sources.length,
		enabled: enabledSources.length,
		due: enabledSources.filter(
			(source) =>
				source.status !== "paused" &&
				source.effectiveNextRunAt !== null &&
				new Date(source.effectiveNextRunAt).getTime() <= now,
		).length,
		paused: sources.filter((source) => source.status === "paused").length,
		running: sources.filter((source) => source.status === "running").length,
		stale: sources.filter((source) => source.status === "stale").length,
		failed24h: sources.reduce(
			(total, source) =>
				total + source.aggregate.failed + source.aggregate.blocked,
			0,
		),
		inserted24h: sources.reduce(
			(total, source) => total + source.aggregate.inserted,
			0,
		),
		updated24h: sources.reduce(
			(total, source) => total + source.aggregate.updated,
			0,
		),
		lastCycleAt:
			toIso(
				workers.find((worker) => worker.kind === "cycle")?.finishedAt ??
					workers.find((worker) => worker.kind === "cycle")?.heartbeatAt,
			) ?? null,
	};

	const upcoming = enabledSources
		.filter((source) => source.effectiveNextRunAt !== null)
		.sort((a, b) =>
			(a.effectiveNextRunAt ?? "").localeCompare(b.effectiveNextRunAt ?? ""),
		)
		.slice(0, 20);

	const runs = listRuns({ limit: 60 });

	return {
		generatedAt: new Date(now).toISOString(),
		summary,
		sources,
		upcoming,
		runs,
		workers: workers
			.map((worker) => workerDto(worker, now))
			.sort((a, b) => a.kind.localeCompare(b.kind)),
	};
}

function workerDto(worker: WorkerRow, now: number): ScraperWorkerDto {
	const heartbeat = worker.heartbeatAt.getTime();
	const finished = worker.finishedAt?.getTime() ?? null;
	const reference = finished ?? heartbeat;
	return {
		kind: worker.kind,
		status: worker.status,
		workerId: worker.workerId,
		hostname: worker.hostname,
		startedAt: requiredIso(worker.startedAt),
		finishedAt: toIso(worker.finishedAt),
		heartbeatAt: requiredIso(worker.heartbeatAt),
		report:
			worker.report && typeof worker.report === "object"
				? (worker.report as Record<string, string | number | boolean | null>)
				: {},
		stale: now - reference > STALE_WORKER_MS,
	};
}

type RunSummaryRow = Pick<
	RunRow,
	| "id"
	| "sourceId"
	| "mode"
	| "lane"
	| "status"
	| "startedAt"
	| "finishedAt"
	| "heartbeatAt"
	| "workerId"
	| "error"
	| "stats"
>;

function runSummary(
	run: RunSummaryRow,
	sourceLabel: string | null,
): ScraperRunSummary {
	return {
		id: run.id,
		sourceId: run.sourceId,
		sourceLabel: sourceLabel ?? run.sourceId,
		mode: run.mode,
		lane: run.lane,
		status: runStatus(run.status),
		startedAt: requiredIso(run.startedAt),
		finishedAt: toIso(run.finishedAt),
		heartbeatAt: toIso(run.heartbeatAt),
		durationSeconds: durationSeconds(run.startedAt, run.finishedAt),
		workerId: run.workerId,
		error: run.error,
		stats: statsValue(run.stats),
	};
}

function listRuns(input: ScraperRunListInput): ScraperRunSummary[] {
	const now = Date.now();
	const limit = Math.min(Math.max(input.limit ?? 60, 1), 200);
	const windowMinutes = Math.min(
		Math.max(input.windowMinutes ?? 1440, 1),
		MAX_RECRAWL_MINUTES,
	);
	const conditions = [
		gte(scraperRun.startedAt, new Date(now - windowMinutes * MINUTE_MS)),
	];
	if (input.sourceId) {
		conditions.push(eq(scraperRun.sourceId, input.sourceId));
	}
	if (input.status) {
		conditions.push(eq(scraperRun.status, input.status));
	}
	if (input.beforeId && input.beforeId > 0) {
		conditions.push(lt(scraperRun.id, input.beforeId));
	}
	const rows = db
		.select({
			id: scraperRun.id,
			sourceId: scraperRun.sourceId,
			mode: scraperRun.mode,
			lane: scraperRun.lane,
			status: scraperRun.status,
			startedAt: scraperRun.startedAt,
			finishedAt: scraperRun.finishedAt,
			heartbeatAt: scraperRun.heartbeatAt,
			workerId: scraperRun.workerId,
			error: scraperRun.error,
			stats: scraperRun.stats,
			sourceLabel: sourceCatalog.label,
		})
		.from(scraperRun)
		.leftJoin(sourceCatalog, eq(sourceCatalog.id, scraperRun.sourceId))
		.where(and(...conditions))
		.orderBy(desc(scraperRun.startedAt), desc(scraperRun.id))
		.limit(limit)
		.all();
	return rows.map((row) => runSummary(row, row.sourceLabel));
}

function runDetail(id: number): ScraperRunDetail {
	const row = db
		.select({ run: scraperRun, sourceLabel: sourceCatalog.label })
		.from(scraperRun)
		.leftJoin(sourceCatalog, eq(sourceCatalog.id, scraperRun.sourceId))
		.where(eq(scraperRun.id, id))
		.get();
	if (!row) {
		throw new SourceAdminError(
			"NOT_FOUND",
			"Nie znaleziono uruchomienia.",
			404,
		);
	}
	const summary = runSummary(row.run, row.sourceLabel);
	const stats = summary.stats;
	return {
		...summary,
		trace: row.run.trace,
		regionIds: stringArray(row.run.regionIds),
		offerTypes: stringArray(row.run.offerTypes),
		errorSamples: Array.isArray(stats.error_samples)
			? (stats.error_samples as ScraperErrorSample[])
			: [],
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

function snapshot(state: StateRow): SourceScheduleJsonObject {
	return {
		recrawl_minutes: state.recrawlMinutes,
		next_run_at: state.nextRunAt.getTime(),
		paused_until: state.pausedUntil?.getTime() ?? null,
		last_run_at: state.lastRunAt?.getTime() ?? null,
		last_finished_at: state.lastFinishedAt?.getTime() ?? null,
		last_status: state.lastStatus,
		consecutive_failures: state.consecutiveFailures,
		version: state.version,
	};
}

function stateForUpdate(
	tx: DatabaseTransaction,
	sourceId: string,
	expectedVersion: number,
): StateRow {
	const state = tx
		.select()
		.from(scraperSourceState)
		.where(eq(scraperSourceState.sourceId, sourceId))
		.get();
	if (!state) {
		throw new SourceAdminError(
			"NOT_FOUND",
			`Brak harmonogramu dla źródła „${sourceId}”.`,
			404,
		);
	}
	if (state.version !== expectedVersion) {
		throw new SourceAdminError(
			"VERSION_CONFLICT",
			"Konflikt wersji harmonogramu. Odśwież stronę i spróbuj ponownie.",
			409,
		);
	}
	return state;
}

function insertAudit(
	tx: DatabaseTransaction,
	input: {
		sourceId: string;
		action: string;
		reason: string;
		before: SourceScheduleJsonObject;
		after: SourceScheduleJsonObject;
	},
	actor: AdminSessionUser,
	now: number,
): void {
	tx.insert(scraperAudit)
		.values({
			sourceId: input.sourceId,
			actorUserId: actor.id,
			actorEmailSnapshot: actor.email,
			action: input.action,
			beforeJson: input.before,
			afterJson: input.after,
			reason: input.reason,
			requestId: globalThis.crypto.randomUUID(),
			createdAt: new Date(now),
		})
		.run();
}

function updateState(
	tx: DatabaseTransaction,
	state: StateRow,
	actor: AdminSessionUser,
	now: number,
	values: {
		recrawlMinutes?: number;
		nextRunAt?: Date;
		pausedUntil?: Date | null;
	},
): StateRow {
	const updated = tx
		.update(scraperSourceState)
		.set({
			...values,
			version: state.version + 1,
			updatedAt: new Date(now),
			updatedByUserId: actor.id,
		})
		.where(
			and(
				eq(scraperSourceState.sourceId, state.sourceId),
				eq(scraperSourceState.version, state.version),
			),
		)
		.returning()
		.get();
	if (!updated) {
		throw new SourceAdminError(
			"VERSION_CONFLICT",
			"Konflikt wersji harmonogramu. Odśwież stronę i spróbuj ponownie.",
			409,
		);
	}
	return updated;
}

export function getScraperMonitorData(): ScraperMonitorDto {
	return buildMonitor();
}

export function listScraperRunsData(
	input: ScraperRunListInput,
): ScraperRunSummary[] {
	return listRuns(input);
}

export function getScraperRunData(id: number): ScraperRunDetail {
	return runDetail(id);
}

export function getScraperStatusData(): ScraperStatusDto {
	return statusData();
}

export function updateRecrawlData(
	input: UpdateRecrawlInput,
	actor: AdminSessionUser,
): ScraperMutationResult {
	if (
		!Number.isInteger(input.recrawlMinutes) ||
		input.recrawlMinutes < 1 ||
		input.recrawlMinutes > MAX_RECRAWL_MINUTES
	) {
		throw new SourceAdminError(
			"VALIDATION",
			`Interwał musi być liczbą całkowitą od 1 do ${MAX_RECRAWL_MINUTES} minut.`,
			400,
		);
	}
	const now = Date.now();
	let version = 0;
	db.transaction((tx) => {
		const state = stateForUpdate(tx, input.sourceId, input.expectedVersion);
		const before = snapshot(state);
		const base = state.lastFinishedAt ?? state.lastRunAt ?? new Date(now);
		const nextRunAt = new Date(
			base.getTime() + input.recrawlMinutes * MINUTE_MS,
		);
		const updated = updateState(tx, state, actor, now, {
			recrawlMinutes: input.recrawlMinutes,
			nextRunAt: nextRunAt.getTime() < now ? new Date(now) : nextRunAt,
		});
		version = updated.version;
		insertAudit(
			tx,
			{
				sourceId: input.sourceId,
				action: "update_recrawl",
				reason: input.reason,
				before,
				after: snapshot(updated),
			},
			actor,
			now,
		);
	});
	return { ok: true, version };
}

export function pauseSourceData(
	input: PauseSourceInput,
	actor: AdminSessionUser,
): ScraperMutationResult {
	const until = new Date(input.until);
	if (Number.isNaN(until.getTime()) || until.getTime() <= Date.now()) {
		throw new SourceAdminError(
			"VALIDATION",
			"Data wstrzymania musi być w przyszłości.",
			400,
		);
	}
	const now = Date.now();
	let version = 0;
	db.transaction((tx) => {
		const state = stateForUpdate(tx, input.sourceId, input.expectedVersion);
		const before = snapshot(state);
		const updated = updateState(tx, state, actor, now, { pausedUntil: until });
		version = updated.version;
		insertAudit(
			tx,
			{
				sourceId: input.sourceId,
				action: "pause_source",
				reason: input.reason,
				before,
				after: snapshot(updated),
			},
			actor,
			now,
		);
	});
	return { ok: true, version };
}

export function resumeSourceData(
	input: ResumeSourceInput,
	actor: AdminSessionUser,
): ScraperMutationResult {
	const now = Date.now();
	let version = 0;
	db.transaction((tx) => {
		const state = stateForUpdate(tx, input.sourceId, input.expectedVersion);
		const before = snapshot(state);
		const nextRunAt =
			state.nextRunAt.getTime() < now ? new Date(now) : state.nextRunAt;
		const updated = updateState(tx, state, actor, now, {
			pausedUntil: null,
			nextRunAt,
		});
		version = updated.version;
		insertAudit(
			tx,
			{
				sourceId: input.sourceId,
				action: "resume_source",
				reason: input.reason,
				before,
				after: snapshot(updated),
			},
			actor,
			now,
		);
	});
	return { ok: true, version };
}

export function runSourceNowData(
	input: RunSourceNowInput,
	actor: AdminSessionUser,
): ScraperMutationResult {
	const now = Date.now();
	let version = 0;
	db.transaction((tx) => {
		const state = stateForUpdate(tx, input.sourceId, input.expectedVersion);
		const before = snapshot(state);
		const updated = updateState(tx, state, actor, now, {
			nextRunAt: new Date(now),
			pausedUntil: null,
		});
		version = updated.version;
		tx.update(sourceCatalog)
			.set({ nextRunAtOverride: null })
			.where(eq(sourceCatalog.id, input.sourceId))
			.run();
		insertAudit(
			tx,
			{
				sourceId: input.sourceId,
				action: "run_now",
				reason: input.reason,
				before,
				after: snapshot(updated),
			},
			actor,
			now,
		);
	});
	return { ok: true, version };
}
