import { createServerFn } from "@tanstack/react-start";
import {
	adminSessionData,
	prepareAdminResponse,
	requireAdmin,
} from "#/lib/admin-auth.server";
import {
	listAdminSourcesData,
	listSourceHistoryData,
	resetSourceScheduleData,
	updateSourceScheduleData,
} from "#/lib/source-admin.server";
import {
	type AdminSessionResult,
	type AdminSourceDto,
	type ListSourceHistoryInput,
	type ResetSourceScheduleInput,
	SourceAdminError,
	type SourceScheduleAuditDto,
	type SourceScheduleMutationResult,
	type UpdateSourceScheduleInput,
} from "#/lib/source-admin-types";

export type {
	AdminSessionResult,
	AdminSessionUser,
	AdminSourceDto,
	ResetSourceScheduleInput,
	SourceScheduleAuditDto,
	SourceScheduleMutationResult,
	UpdateSourceScheduleInput,
} from "#/lib/source-admin-types";
export { SourceAdminError } from "#/lib/source-admin-types";

const MAX_PERIOD_MINUTES = 525_600;
const MIN_REASON_LENGTH = 3;
const MAX_REASON_LENGTH = 500;
const MIN_TIMESTAMP_MS = Date.UTC(2000, 0, 1);
const MAX_TIMESTAMP_MS = Date.UTC(2100, 0, 1);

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

function modeValue(value: unknown): string {
	const mode = typeof value === "string" ? value.trim() : "";
	if (
		mode.length < 1 ||
		mode.length > 200 ||
		!/^[A-Za-z0-9_:,.-]+$/.test(mode)
	) {
		throw new SourceAdminError(
			"VALIDATION",
			"Nieprawidłowy tryb harmonogramu.",
			400,
		);
	}
	return mode;
}

function expectedVersionValue(value: unknown): number {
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
	if (reason.length < MIN_REASON_LENGTH || reason.length > MAX_REASON_LENGTH) {
		throw new SourceAdminError(
			"VALIDATION",
			`Powód zmiany musi mieć od ${MIN_REASON_LENGTH} do ${MAX_REASON_LENGTH} znaków.`,
			400,
		);
	}
	return reason;
}

function periodValue(value: unknown): number | null {
	if (value === null || value === undefined) return null;
	if (
		typeof value !== "number" ||
		!Number.isSafeInteger(value) ||
		value < 1 ||
		value > MAX_PERIOD_MINUTES
	) {
		throw new SourceAdminError(
			"VALIDATION",
			`Okres musi być liczbą całkowitą od 1 do ${MAX_PERIOD_MINUTES} minut.`,
			400,
		);
	}
	return value;
}

function nextRunAtValue(value: unknown): string | null {
	if (value === null || value === undefined) return null;
	if (typeof value !== "string") {
		throw new SourceAdminError(
			"VALIDATION",
			"Data następnego uruchomienia musi być datą ISO.",
			400,
		);
	}
	const date = new Date(value);
	const timestamp = date.getTime();
	if (
		!Number.isFinite(timestamp) ||
		date.toISOString() !== value ||
		timestamp < MIN_TIMESTAMP_MS ||
		timestamp > MAX_TIMESTAMP_MS
	) {
		throw new SourceAdminError(
			"VALIDATION",
			"Data następnego uruchomienia musi być kanoniczną datą ISO UTC.",
			400,
		);
	}
	return value;
}

function historyLimitValue(value: unknown): number {
	if (value === undefined || value === null) return 20;
	if (
		typeof value !== "number" ||
		!Number.isSafeInteger(value) ||
		value < 1 ||
		value > 100
	) {
		throw new SourceAdminError(
			"VALIDATION",
			"Limit historii musi być liczbą od 1 do 100.",
			400,
		);
	}
	return value;
}

export const getAdminSession = createServerFn({ method: "GET" }).handler(
	async (): Promise<AdminSessionResult | null> => {
		prepareAdminResponse("GET");
		return adminSessionData();
	},
);

export const listAdminSources = createServerFn({ method: "GET" }).handler(
	async (): Promise<AdminSourceDto[]> => {
		prepareAdminResponse("GET");
		await requireAdmin();
		return listAdminSourcesData();
	},
);

export const listSourceHistory = createServerFn({ method: "POST" })
	.validator((value: unknown): ListSourceHistoryInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			limit: historyLimitValue(input.limit),
		};
	})
	.handler(async ({ data }): Promise<SourceScheduleAuditDto[]> => {
		prepareAdminResponse("POST");
		await requireAdmin();
		return listSourceHistoryData(data);
	});

export const updateSourceSchedule = createServerFn({ method: "POST" })
	.validator((value: unknown): UpdateSourceScheduleInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			mode: modeValue(input.mode),
			expectedVersion: expectedVersionValue(input.expectedVersion),
			periodMinutes: periodValue(input.periodMinutes),
			nextRunAt: nextRunAtValue(input.nextRunAt),
			reason: reasonValue(input.reason),
		};
	})
	.handler(async ({ data }): Promise<SourceScheduleMutationResult> => {
		prepareAdminResponse("POST");
		const actor = await requireAdmin();
		return updateSourceScheduleData(data, actor);
	});

export const resetSourceSchedule = createServerFn({ method: "POST" })
	.validator((value: unknown): ResetSourceScheduleInput => {
		prepareAdminResponse("POST");
		const input = asRecord(value);
		return {
			sourceId: sourceIdValue(input.sourceId),
			mode: modeValue(input.mode),
			expectedVersion: expectedVersionValue(input.expectedVersion),
			reason: reasonValue(input.reason),
		};
	})
	.handler(async ({ data }): Promise<SourceScheduleMutationResult> => {
		prepareAdminResponse("POST");
		const actor = await requireAdmin();
		return resetSourceScheduleData(data, actor);
	});
