import { and, desc, eq, inArray, sql } from "drizzle-orm";
import { db } from "#/db";
import {
	scraperRun,
	sourceCatalog,
	sourceSchedule,
	sourceScheduleAudit,
} from "#/db/schema";
import {
	type AdminSessionUser,
	type AdminSourceDto,
	type ListSourceHistoryInput,
	type ResetSourceScheduleInput,
	SourceAdminError,
	type SourceCatalogStatus,
	type SourceCounts,
	type SourceHealthError,
	type SourceLaneState,
	type SourceLaneStatus,
	type SourceScheduleAuditDto,
	type SourceScheduleJsonObject,
	type SourceScheduleMutationResult,
	type UpdateSourceScheduleInput,
} from "#/lib/source-admin-types";

const DEFAULT_PERIOD_MINUTES = 60;
const STALE_RUN_MS = 15 * 60 * 1000;

type CatalogRow = typeof sourceCatalog.$inferSelect;
type ScheduleRow = typeof sourceSchedule.$inferSelect;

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
	worker_id: string | null;
	heartbeat_at: number | null;
	last_success_at: number | null;
	last_change_at: number | null;
	mode_last_success_at: number | null;
	mode_last_change_at: number | null;
};

type CountsRow = {
	source_id: string;
	listings: number;
	geocoded: number;
	facts: number;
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

function asRecord(value: unknown): SourceScheduleJsonObject {
	return value && typeof value === "object" && !Array.isArray(value)
		? (value as SourceScheduleJsonObject)
		: {};
}

function catalogStatusValue(value: string): SourceCatalogStatus {
	switch (value) {
		case "planned":
		case "implemented":
		case "blocked":
		case "excluded":
			return value;
		default:
			return "unknown";
	}
}

function configPeriodMinutes(catalog: CatalogRow): number {
	return catalog.configRefreshMinutes && catalog.configRefreshMinutes > 0
		? catalog.configRefreshMinutes
		: DEFAULT_PERIOD_MINUTES;
}

function runKey(sourceId: string, mode: string): string {
	return `${sourceId}\u0000${mode}`;
}

function modeLane(mode: string, run: LatestRunRow | undefined): string {
	if (run?.lane) return run.lane;
	if (mode === "incremental") return "selected";
	const parts = mode.split(":");
	if (parts[0] === "incremental") {
		const scope = parts[1];
		if (scope === "selected" || scope === "stealth") return scope;
	}
	return mode;
}

function laneStatus(
	catalog: CatalogRow,
	schedule: ScheduleRow | null,
	run: LatestRunRow | undefined,
	now: number,
): SourceLaneStatus {
	if (
		!catalog.catalogPresent ||
		!catalog.configEnabled ||
		catalog.catalogStatus !== "implemented"
	) {
		return "disabled";
	}
	if (run?.status === "running") {
		return run.heartbeat_at !== null && now - run.heartbeat_at > STALE_RUN_MS
			? "stale"
			: "running";
	}
	if (run?.status === "failed") return "error";
	if (!schedule) return "unscheduled";
	if (schedule.nextRunAt.getTime() <= now) return "due";
	return "scheduled";
}

function buildHealthErrors(
	catalog: CatalogRow,
	lanes: SourceLaneState[],
	latest: LatestRunRow | undefined,
	now: number,
): SourceHealthError[] {
	const errors: SourceHealthError[] = [];
	const at = latest ? toIso(latest.started_at) : null;
	if (!catalog.catalogPresent) {
		errors.push({
			code: "catalog_missing",
			message: "Źródło nie występuje już w konfiguracji katalogu.",
			at,
		});
	}
	if (!catalog.configEnabled) {
		errors.push({
			code: "disabled",
			message: "Źródło jest wyłączone w konfiguracji.",
			at,
		});
	}
	if (catalog.catalogStatus === "blocked") {
		errors.push({
			code: "blocked",
			message: "Źródło jest zablokowane przez adapter lub robots.txt.",
			at,
		});
	}
	if (catalog.catalogStatus === "excluded") {
		errors.push({
			code: "excluded",
			message: "Źródło zostało wyłączone z zakresu scrapowania.",
			at,
		});
	}
	if (catalog.catalogPresent && catalog.configEnabled && lanes.length === 0) {
		errors.push({
			code: "schedule_missing",
			message: "Brak wpisów harmonogramu dla tego źródła.",
			at,
		});
	}
	if (latest?.status === "failed") {
		errors.push({
			code: "run_failed",
			message:
				latest.error?.trim() || "Ostatnie uruchomienie zakończyło się błędem.",
			at,
		});
	}
	if (latest?.status === "partial") {
		errors.push({
			code: "run_partial",
			message:
				latest.error?.trim() ||
				"Ostatnie uruchomienie zakończyło się częściowym sukcesem.",
			at,
		});
	}
	if (
		latest?.status === "running" &&
		latest.heartbeat_at !== null &&
		now - latest.heartbeat_at > STALE_RUN_MS
	) {
		errors.push({
			code: "stale_worker",
			message: "Uruchomienie nie wysyła już sygnału życia.",
			at: toIso(latest.heartbeat_at) ?? at,
		});
	}
	return errors;
}

function latestRuns(sourceIds: string[]): LatestRunRow[] {
	if (sourceIds.length === 0) return [];
	const ids = sql.join(
		sourceIds.map((sourceId) => sql`${sourceId}`),
		sql`, `,
	);
	return db.all<LatestRunRow>(sql`
		WITH ranked AS (
			SELECT r.*,
				row_number() OVER (
					PARTITION BY r.source_id, r.mode
					ORDER BY r.started_at DESC, r.id DESC
				) AS latest_rank,
				max(CASE WHEN r.status IN ('ok', 'empty')
					THEN coalesce(r.finished_at, r.started_at) END) OVER (
					PARTITION BY r.source_id
				) AS last_success_at,
				max(CASE WHEN json_valid(r.stats)
					AND coalesce(json_extract(r.stats, '$.inserted'), 0)
						+ coalesce(json_extract(r.stats, '$.updated'), 0) > 0
					THEN coalesce(r.finished_at, r.started_at) END) OVER (
					PARTITION BY r.source_id
				) AS last_change_at,
				max(CASE WHEN r.status IN ('ok', 'empty')
					THEN coalesce(r.finished_at, r.started_at) END) OVER (
					PARTITION BY r.source_id, r.mode
				) AS mode_last_success_at,
				max(CASE WHEN json_valid(r.stats)
					AND coalesce(json_extract(r.stats, '$.inserted'), 0)
						+ coalesce(json_extract(r.stats, '$.updated'), 0) > 0
					THEN coalesce(r.finished_at, r.started_at) END) OVER (
					PARTITION BY r.source_id, r.mode
				) AS mode_last_change_at
			FROM scraper_run AS r
			WHERE r.source_id IN (${ids})
		)
		SELECT source_id, mode, lane, region_ids, offer_types, started_at,
		       finished_at, status, error, worker_id, heartbeat_at,
		       last_success_at, last_change_at,
		       mode_last_success_at, mode_last_change_at
		FROM ranked
		WHERE latest_rank = 1
	`);
}

function listingCounts(sourceIds: string[]): Map<string, SourceCounts> {
	if (sourceIds.length === 0) return new Map();
	const ids = sql.join(
		sourceIds.map((sourceId) => sql`${sourceId}`),
		sql`, `,
	);
	const columns = db.all<{ name: string }>(sql`PRAGMA table_info(listing)`);
	const hasFacts = columns.some((column) => column.name === "listing_facts_at");
	const hasSignals = columns.some(
		(column) => column.name === "score_signals_at",
	);
	const factsExpression = hasFacts
		? sql`listing_facts_at`
		: hasSignals
			? sql`score_signals_at`
			: sql`NULL`;
	const rows = db.all<CountsRow>(sql`
		SELECT source_id, COUNT(*) AS listings,
		       SUM(CASE WHEN lat IS NOT NULL AND lng IS NOT NULL
		                 AND (lat <> 0 OR lng <> 0) THEN 1 ELSE 0 END) AS geocoded,
		       SUM(CASE WHEN ${factsExpression} IS NOT NULL THEN 1 ELSE 0 END) AS facts
		FROM listing
		WHERE source_id IN (${ids})
		GROUP BY source_id
	`);
	return new Map(
		rows.map((row) => [
			row.source_id,
			{
				listings: Number(row.listings) || 0,
				geocoded: Number(row.geocoded) || 0,
				signals: Number(row.facts) || 0,
			},
		]),
	);
}

function emptyCounts(): SourceCounts {
	return { listings: 0, geocoded: 0, signals: 0 };
}

function buildAdminSources(sourceId?: string): AdminSourceDto[] {
	const now = Date.now();
	const catalogRows = sourceId
		? db
				.select()
				.from(sourceCatalog)
				.where(eq(sourceCatalog.id, sourceId))
				.all()
		: db
				.select()
				.from(sourceCatalog)
				.orderBy(sourceCatalog.tier, sourceCatalog.id)
				.all();
	if (catalogRows.length === 0) return [];

	const sourceIds = catalogRows.map((catalog) => catalog.id);
	const scheduleRows = db
		.select()
		.from(sourceSchedule)
		.where(inArray(sourceSchedule.sourceId, sourceIds))
		.orderBy(sourceSchedule.sourceId, sourceSchedule.mode)
		.all();
	const schedulesBySource = new Map<string, ScheduleRow[]>();
	for (const schedule of scheduleRows) {
		const rows = schedulesBySource.get(schedule.sourceId) ?? [];
		rows.push(schedule);
		schedulesBySource.set(schedule.sourceId, rows);
	}

	const runs = latestRuns(sourceIds);
	const runsByKey = new Map<string, LatestRunRow>();
	const latestBySource = new Map<string, LatestRunRow>();
	for (const run of runs) {
		runsByKey.set(runKey(run.source_id, run.mode), run);
		const previous = latestBySource.get(run.source_id);
		if (!previous || run.started_at > previous.started_at) {
			latestBySource.set(run.source_id, run);
		}
	}
	const counts = listingCounts(sourceIds);

	return catalogRows.map((catalog) => {
		const schedules = schedulesBySource.get(catalog.id) ?? [];
		const scheduleByMode = new Map(
			schedules.map((schedule) => [schedule.mode, schedule]),
		);
		const modes = new Set(schedules.map((schedule) => schedule.mode));
		for (const run of runs) {
			if (run.source_id === catalog.id) modes.add(run.mode);
		}
		const hasLaneSpecificModes = [...modes].some((mode) =>
			mode.startsWith("incremental:"),
		);
		if (
			hasLaneSpecificModes &&
			!scheduleByMode.get("incremental")?.isOverride
		) {
			modes.delete("incremental");
		}

		const lanes: SourceLaneState[] = [...modes].sort().map((mode) => {
			const schedule = scheduleByMode.get(mode) ?? null;
			const run = runsByKey.get(runKey(catalog.id, mode));
			return {
				key: `${catalog.id}:${mode}`,
				mode,
				lane: modeLane(mode, run),
				regionIds: stringArray(run?.region_ids),
				offerTypes: stringArray(run?.offer_types),
				nextRunAt: schedule ? requiredIso(schedule.nextRunAt) : null,
				isOverride: schedule?.isOverride ?? false,
				updatedAt: schedule ? requiredIso(schedule.updatedAt) : null,
				status: laneStatus(catalog, schedule, run, now),
				lastAttemptAt: run ? toIso(run.started_at) : null,
				lastSuccessAt: toIso(run?.mode_last_success_at),
				lastChangeAt: toIso(run?.mode_last_change_at),
				lastFinishedAt: run ? toIso(run.finished_at) : null,
				lastStatus: run?.status ?? null,
				lastError: run?.error ?? null,
				workerId: run?.worker_id ?? null,
				heartbeatAt: run ? toIso(run.heartbeat_at) : null,
			};
		});

		const aggregateNextRunAt =
			lanes
				.map((lane) => lane.nextRunAt)
				.filter((value): value is string => value !== null)
				.sort()[0] ?? toIso(catalog.nextRunAtOverride);
		const latest = latestBySource.get(catalog.id);
		const sourceRuns = runs.filter((run) => run.source_id === catalog.id);
		const lastSuccessAt =
			sourceRuns
				.map((run) => run.last_success_at)
				.filter((value): value is number => value !== null)
				.sort((a, b) => a - b)
				.at(-1) ?? null;
		const lastChangeAt =
			sourceRuns
				.map((run) => run.last_change_at)
				.filter((value): value is number => value !== null)
				.sort((a, b) => a - b)
				.at(-1) ?? null;
		const configPeriod = configPeriodMinutes(catalog);

		return {
			id: catalog.id,
			label: catalog.label,
			homepageUrl: catalog.homepageUrl,
			adapter: catalog.adapter,
			kind: catalog.kind,
			tier: catalog.tier,
			catalogStatus: catalogStatusValue(catalog.catalogStatus),
			configEnabled: catalog.configEnabled,
			configRefreshMinutes: catalog.configRefreshMinutes,
			incremental: catalog.incremental,
			notes: catalog.notes,
			blocker: catalog.blocker,
			lastVerified: catalog.lastVerified,
			recheckDays: catalog.recheckDays,
			configHash: catalog.configHash,
			configSyncedAt: requiredIso(catalog.configSyncedAt),
			catalogPresent: catalog.catalogPresent,
			periodMinutesOverride: catalog.periodMinutesOverride,
			nextRunAtOverride: toIso(catalog.nextRunAtOverride),
			scheduleVersion: catalog.scheduleVersion,
			scheduleUpdatedAt: requiredIso(catalog.scheduleUpdatedAt),
			scheduleUpdatedByUserId: catalog.scheduleUpdatedByUserId,
			configPeriodMinutes: configPeriod,
			effectivePeriodMinutes: catalog.periodMinutesOverride ?? configPeriod,
			aggregateNextRunAt,
			lanes,
			lastAttemptAt: latest ? toIso(latest.started_at) : null,
			lastSuccessAt: toIso(lastSuccessAt),
			lastChangeAt: toIso(lastChangeAt),
			lastFinishedAt: latest ? toIso(latest.finished_at) : null,
			lastStatus: latest?.status ?? null,
			lastError: latest?.error ?? null,
			counts: counts.get(catalog.id) ?? emptyCounts(),
			errors: buildHealthErrors(catalog, lanes, latest, now),
		};
	});
}

function scheduleSnapshot(catalog: CatalogRow, schedule: ScheduleRow | null) {
	return {
		period_minutes_override: catalog.periodMinutesOverride,
		next_run_at_override: catalog.nextRunAtOverride?.getTime() ?? null,
		schedule_version: catalog.scheduleVersion,
		schedule: schedule
			? {
					next_run_at: schedule.nextRunAt.getTime(),
					is_override: schedule.isOverride,
					updated_at: schedule.updatedAt.getTime(),
				}
			: null,
	};
}

function scheduleForMode(
	tx: DatabaseTransaction,
	sourceId: string,
	mode: string,
): ScheduleRow | null {
	return (
		tx
			.select()
			.from(sourceSchedule)
			.where(
				and(
					eq(sourceSchedule.sourceId, sourceId),
					eq(sourceSchedule.mode, mode),
				),
			)
			.get() ?? null
	);
}

function lastAttemptForMode(
	tx: DatabaseTransaction,
	sourceId: string,
	mode: string,
): Date | null {
	return (
		tx
			.select({ startedAt: scraperRun.startedAt })
			.from(scraperRun)
			.where(and(eq(scraperRun.sourceId, sourceId), eq(scraperRun.mode, mode)))
			.orderBy(desc(scraperRun.startedAt), desc(scraperRun.id))
			.limit(1)
			.get()?.startedAt ?? null
	);
}

function catalogForUpdate(
	tx: DatabaseTransaction,
	sourceId: string,
	expectedVersion: number,
): CatalogRow {
	const catalog = tx
		.select()
		.from(sourceCatalog)
		.where(eq(sourceCatalog.id, sourceId))
		.get();
	if (!catalog) {
		throw new SourceAdminError(
			"NOT_FOUND",
			`Nie znaleziono źródła „${sourceId}”.`,
			404,
		);
	}
	if (catalog.scheduleVersion !== expectedVersion) {
		throw new SourceAdminError(
			"VERSION_CONFLICT",
			"Konflikt wersji harmonogramu. Odśwież stronę i spróbuj ponownie.",
			409,
		);
	}
	return catalog;
}

function updateCatalogVersion(
	tx: DatabaseTransaction,
	catalog: CatalogRow,
	actor: AdminSessionUser,
	now: number,
	values: {
		periodMinutesOverride: number | null;
		nextRunAtOverride: Date | null;
	},
): void {
	const updated = tx
		.update(sourceCatalog)
		.set({
			...values,
			scheduleVersion: catalog.scheduleVersion + 1,
			scheduleUpdatedAt: new Date(now),
			scheduleUpdatedByUserId: actor.id,
		})
		.where(
			and(
				eq(sourceCatalog.id, catalog.id),
				eq(sourceCatalog.scheduleVersion, catalog.scheduleVersion),
			),
		)
		.returning({ id: sourceCatalog.id })
		.all();
	if (updated.length === 0) {
		throw new SourceAdminError(
			"VERSION_CONFLICT",
			"Konflikt wersji harmonogramu. Odśwież stronę i spróbuj ponownie.",
			409,
		);
	}
}

function upsertSchedule(
	tx: DatabaseTransaction,
	sourceId: string,
	mode: string,
	nextRunAt: Date,
	isOverride: boolean,
	now: number,
): void {
	tx.insert(sourceSchedule)
		.values({
			sourceId,
			mode,
			nextRunAt,
			isOverride,
			updatedAt: new Date(now),
		})
		.onConflictDoUpdate({
			target: [sourceSchedule.sourceId, sourceSchedule.mode],
			set: { nextRunAt, isOverride, updatedAt: new Date(now) },
		})
		.run();
}

function insertAudit(
	tx: DatabaseTransaction,
	input: { sourceId: string; mode: string; action: string; reason: string },
	actor: AdminSessionUser,
	before: SourceScheduleJsonObject,
	after: SourceScheduleJsonObject,
	now: number,
): void {
	tx.insert(sourceScheduleAudit)
		.values({
			sourceId: input.sourceId,
			actorUserId: actor.id,
			actorEmailSnapshot: actor.email,
			action: input.action,
			beforeJson: before,
			afterJson: after,
			reason: input.reason,
			requestId: globalThis.crypto.randomUUID(),
			createdAt: new Date(now),
		})
		.run();
}

export function listAdminSourcesData(): AdminSourceDto[] {
	return buildAdminSources();
}

export function updateSourceScheduleData(
	input: UpdateSourceScheduleInput,
	actor: AdminSessionUser,
): SourceScheduleMutationResult {
	const now = Date.now();
	db.transaction((tx) => {
		const catalog = catalogForUpdate(tx, input.sourceId, input.expectedVersion);
		const schedule = scheduleForMode(tx, input.sourceId, input.mode);
		const before = scheduleSnapshot(catalog, schedule);
		const nextRunAtDate = input.nextRunAt ? new Date(input.nextRunAt) : null;
		updateCatalogVersion(tx, catalog, actor, now, {
			periodMinutesOverride: input.periodMinutes,
			nextRunAtOverride: nextRunAtDate,
		});

		const effectivePeriod = input.periodMinutes ?? configPeriodMinutes(catalog);
		const lastAttempt = lastAttemptForMode(tx, input.sourceId, input.mode);
		const nextRunAt =
			nextRunAtDate ??
			new Date((lastAttempt?.getTime() ?? now) + effectivePeriod * 60_000);
		const isOverride = input.periodMinutes !== null || nextRunAtDate !== null;
		upsertSchedule(tx, input.sourceId, input.mode, nextRunAt, isOverride, now);

		const afterCatalog = tx
			.select()
			.from(sourceCatalog)
			.where(eq(sourceCatalog.id, input.sourceId))
			.get();
		const afterSchedule = scheduleForMode(tx, input.sourceId, input.mode);
		if (!afterCatalog) {
			throw new SourceAdminError("NOT_FOUND", "Źródło zniknęło.", 404);
		}
		insertAudit(
			tx,
			{ ...input, action: "update_schedule" },
			actor,
			before,
			scheduleSnapshot(afterCatalog, afterSchedule),
			now,
		);
	});

	const source = buildAdminSources(input.sourceId)[0];
	if (!source) {
		throw new SourceAdminError("NOT_FOUND", "Źródło zniknęło.", 404);
	}
	return { source };
}

export function resetSourceScheduleData(
	input: ResetSourceScheduleInput,
	actor: AdminSessionUser,
): SourceScheduleMutationResult {
	const now = Date.now();
	db.transaction((tx) => {
		const catalog = catalogForUpdate(tx, input.sourceId, input.expectedVersion);
		const schedule = scheduleForMode(tx, input.sourceId, input.mode);
		const before = scheduleSnapshot(catalog, schedule);
		updateCatalogVersion(tx, catalog, actor, now, {
			periodMinutesOverride: null,
			nextRunAtOverride: null,
		});

		const lastAttempt = lastAttemptForMode(tx, input.sourceId, input.mode);
		const nextRunAt = new Date(
			(lastAttempt?.getTime() ?? now) + configPeriodMinutes(catalog) * 60_000,
		);
		upsertSchedule(tx, input.sourceId, input.mode, nextRunAt, false, now);

		const afterCatalog = tx
			.select()
			.from(sourceCatalog)
			.where(eq(sourceCatalog.id, input.sourceId))
			.get();
		const afterSchedule = scheduleForMode(tx, input.sourceId, input.mode);
		if (!afterCatalog) {
			throw new SourceAdminError("NOT_FOUND", "Źródło zniknęło.", 404);
		}
		insertAudit(
			tx,
			{ ...input, action: "reset_schedule" },
			actor,
			before,
			scheduleSnapshot(afterCatalog, afterSchedule),
			now,
		);
	});

	const source = buildAdminSources(input.sourceId)[0];
	if (!source) {
		throw new SourceAdminError("NOT_FOUND", "Źródło zniknęło.", 404);
	}
	return { source };
}

export function listSourceHistoryData(
	input: ListSourceHistoryInput,
): SourceScheduleAuditDto[] {
	const source = db
		.select({ id: sourceCatalog.id })
		.from(sourceCatalog)
		.where(eq(sourceCatalog.id, input.sourceId))
		.get();
	if (!source) {
		throw new SourceAdminError(
			"NOT_FOUND",
			`Nie znaleziono źródła „${input.sourceId}”.`,
			404,
		);
	}
	const rows = db
		.select()
		.from(sourceScheduleAudit)
		.where(eq(sourceScheduleAudit.sourceId, input.sourceId))
		.orderBy(desc(sourceScheduleAudit.createdAt), desc(sourceScheduleAudit.id))
		.limit(input.limit ?? 20)
		.all();
	return rows.map((row) => ({
		id: row.id,
		sourceId: row.sourceId,
		actorUserId: row.actorUserId,
		actorEmailSnapshot: row.actorEmailSnapshot,
		action: row.action,
		beforeJson: asRecord(row.beforeJson),
		afterJson: asRecord(row.afterJson),
		reason: row.reason,
		requestId: row.requestId,
		createdAt: requiredIso(row.createdAt),
	}));
}
