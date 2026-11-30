import { createServerFn } from "@tanstack/react-start";
import {
	adminSessionData,
	prepareAdminResponse,
	requireAdmin,
} from "#/lib/admin-auth.server";
import {
	getScraperMonitorData,
	getScraperRunData,
	getScraperStatusData,
	listScraperRunsData,
	pauseSourceData,
	resumeSourceData,
	runSourceNowData,
	updateRecrawlData,
} from "#/lib/scraper-monitor.server";
import type {
	PauseSourceInput,
	ResumeSourceInput,
	RunSourceNowInput,
	ScraperMonitorDto,
	ScraperMutationResult,
	ScraperRunDetail,
	ScraperRunListInput,
	ScraperRunSummary,
	ScraperStatusDto,
	UpdateRecrawlInput,
} from "#/lib/scraper-monitor-types";
import { SourceAdminError } from "#/lib/source-admin-types";

export type {
	PauseSourceInput,
	ResumeSourceInput,
	RunSourceNowInput,
	ScraperMonitorDto,
	ScraperMutationResult,
	ScraperRunDetail,
	ScraperRunSummary,
	ScraperStatusDto,
	UpdateRecrawlInput,
} from "#/lib/scraper-monitor-types";
export { SourceAdminError } from "#/lib/source-admin-types";

function asRecord(value: unknown): Record<string, unknown> {
	if (!value || typeof value !== "object" || Array.isArray(value)) {
		throw new SourceAdminError("VALIDATION", "Nieprawidłowe dane.", 400);
	}
	return value as Record<string, unknown>;
}

function sourceIdValue(value: unknown): string {
	const sourceId = typeof value === "string" ? value.trim() : "";
	if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$/.test(sourceId)) {
		throw new SourceAdminError(
			"VALIDATION",
			"Nieprawidłowy identyfikator źródła.",
			400,
		);
	}
	return sourceId;
}

function versionValue(value: unknown): number {
	if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1) {
		throw new SourceAdminError(
			"VALIDATION",
			"Nieprawidłowa wersja harmonogramu.",
			400,
		);
	}
	return value;
}

function reasonValue(value: unknown): string {
	const reason = typeof value === "string" ? value.trim() : "";
	if (reason.length < 3 || reason.length > 500) {
		throw new SourceAdminError(
			"VALIDATION",
			"Powód zmiany musi mieć od 3 do 500 znaków.",
			400,
		);
	}
	return reason;
}

function recrawlValue(value: unknown): number {
	if (
		typeof value !== "number" ||
		!Number.isSafeInteger(value) ||
		value < 1 ||
		value > 525_600
	) {
		throw new SourceAdminError(
			"VALIDATION",
			"Interwał musi być liczbą całkowitą od 1 do 525600 minut.",
			400,
		);
	}
	return value;
}

function untilValue(value: unknown): string {
	if (typeof value !== "string") {
		throw new SourceAdminError(
			"VALIDATION",
			"Data wstrzymania musi być datą ISO.",
			400,
		);
	}
	const date = new Date(value);
	if (Number.isNaN(date.getTime()) || date.toISOString() !== value) {
		throw new SourceAdminError(
			"VALIDATION",
			"Data wstrzymania musi być kanoniczną datą ISO UTC.",
			400,
		);
	}
	return value;
}

function runIdValue(value: unknown): number {
	if (typeof value !== "number" || !Number.isSafeInteger(value) || value < 1) {
		throw new SourceAdminError(
			"VALIDATION",
			"Nieprawidłowy identyfikator.",
			400,
		);
	}
	return value;
}

export const getScraperStatus = createServerFn({ method: "GET" }).handler(
	async (): Promise<ScraperStatusDto> => {
		prepareAdminResponse("GET");
		const session = await adminSessionData();
		return { ...getScraperStatusData(), isAdmin: session.isAdmin };
	},
);

export const getScraperMonitor = createServerFn({ method: "GET" }).handler(
	async (): Promise<ScraperMonitorDto> => {
		prepareAdminResponse("GET");
		await requireAdmin();
		return getScraperMonitorData();
	},
);

export const listScraperRuns = createServerFn({ method: "POST" })
	.validator((value: unknown): ScraperRunListInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId:
				typeof input.sourceId === "string" && input.sourceId.trim()
					? sourceIdValue(input.sourceId)
					: null,
			status:
				typeof input.status === "string" && input.status.trim()
					? input.status.trim()
					: null,
			windowMinutes:
				typeof input.windowMinutes === "number" ? input.windowMinutes : null,
			beforeId: typeof input.beforeId === "number" ? input.beforeId : null,
			limit: typeof input.limit === "number" ? input.limit : null,
		};
	})
	.handler(async ({ data }): Promise<ScraperRunSummary[]> => {
		prepareAdminResponse("POST");
		await requireAdmin();
		return listScraperRunsData(data);
	});

export const getScraperRun = createServerFn({ method: "POST" })
	.validator((value: unknown): number => {
		prepareAdminResponse("POST");
		return runIdValue(asRecord(value).id);
	})
	.handler(async ({ data }): Promise<ScraperRunDetail> => {
		prepareAdminResponse("POST");
		await requireAdmin();
		return getScraperRunData(data);
	});

export const updateSourceRecrawl = createServerFn({ method: "POST" })
	.validator((value: unknown): UpdateRecrawlInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			recrawlMinutes: recrawlValue(input.recrawlMinutes),
			expectedVersion: versionValue(input.expectedVersion),
			reason: reasonValue(input.reason),
		};
	})
	.handler(async ({ data }): Promise<ScraperMutationResult> => {
		prepareAdminResponse("POST");
		const actor = await requireAdmin();
		return updateRecrawlData(data, actor);
	});

export const pauseSource = createServerFn({ method: "POST" })
	.validator((value: unknown): PauseSourceInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			until: untilValue(input.until),
			expectedVersion: versionValue(input.expectedVersion),
			reason: reasonValue(input.reason),
		};
	})
	.handler(async ({ data }): Promise<ScraperMutationResult> => {
		prepareAdminResponse("POST");
		const actor = await requireAdmin();
		return pauseSourceData(data, actor);
	});

export const resumeSource = createServerFn({ method: "POST" })
	.validator((value: unknown): ResumeSourceInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			expectedVersion: versionValue(input.expectedVersion),
			reason: reasonValue(input.reason),
		};
	})
	.handler(async ({ data }): Promise<ScraperMutationResult> => {
		prepareAdminResponse("POST");
		const actor = await requireAdmin();
		return resumeSourceData(data, actor);
	});

export const runSourceNow = createServerFn({ method: "POST" })
	.validator((value: unknown): RunSourceNowInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			expectedVersion: versionValue(input.expectedVersion),
			reason: reasonValue(input.reason),
		};
	})
	.handler(async ({ data }): Promise<ScraperMutationResult> => {
		prepareAdminResponse("POST");
		const actor = await requireAdmin();
		return runSourceNowData(data, actor);
	});
