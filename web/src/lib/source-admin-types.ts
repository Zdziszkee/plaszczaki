export type SourceCatalogStatus =
	| "planned"
	| "implemented"
	| "blocked"
	| "excluded"
	| "unknown";

export type SourceLaneStatus =
	| "running"
	| "stale"
	| "due"
	| "scheduled"
	| "error"
	| "disabled"
	| "unscheduled";

export type SourceAdminErrorCode =
	| "UNAUTHORIZED"
	| "FORBIDDEN"
	| "CROSS_ORIGIN"
	| "VALIDATION"
	| "NOT_FOUND"
	| "VERSION_CONFLICT";

export class SourceAdminError extends Error {
	override readonly name = "SourceAdminError";

	constructor(
		readonly code: SourceAdminErrorCode,
		message: string,
		readonly status: number,
	) {
		super(message);
	}
}

export type SourceCatalogState = {
	id: string;
	label: string;
	homepageUrl: string;
	adapter: string | null;
	kind: string;
	tier: number;
	catalogStatus: SourceCatalogStatus;
	configEnabled: boolean;
	configRefreshMinutes: number | null;
	incremental: boolean;
	notes: string;
	blocker: string;
	lastVerified: string;
	recheckDays: number;
	configHash: string;
	configSyncedAt: string;
	catalogPresent: boolean;
	periodMinutesOverride: number | null;
	nextRunAtOverride: string | null;
	scheduleVersion: number;
	scheduleUpdatedAt: string;
	scheduleUpdatedByUserId: string | null;
};

export type SourceScheduleSnapshot = {
	scheduleVersion: number;
	periodMinutesOverride: number | null;
	nextRunAtOverride: string | null;
	scheduleUpdatedAt: string;
	scheduleUpdatedByUserId: string | null;
	lanes: Array<{
		mode: string;
		nextRunAt: string;
		isOverride: boolean;
		updatedAt: string;
	}>;
};

export type SourceLaneState = {
	key: string;
	mode: string;
	lane: string;
	regionIds: string[];
	offerTypes: string[];
	nextRunAt: string | null;
	isOverride: boolean;
	updatedAt: string | null;
	status: SourceLaneStatus;
	lastAttemptAt: string | null;
	lastSuccessAt: string | null;
	lastChangeAt: string | null;
	lastFinishedAt: string | null;
	lastStatus: string | null;
	lastError: string | null;
	workerId: string | null;
	heartbeatAt: string | null;
};

export type SourceHealthError = {
	code:
		| "catalog_missing"
		| "disabled"
		| "not_incremental"
		| "blocked"
		| "excluded"
		| "schedule_missing"
		| "run_failed"
		| "run_partial"
		| "stale_worker";
	message: string;
	at: string | null;
};

export type SourceCounts = {
	listings: number;
	geocoded: number;
	signals: number;
};

export type AdminSourceDto = SourceCatalogState & {
	/** Configured cadence, falling back to the watcher's one-hour default. */
	configPeriodMinutes: number;
	/** Admin override when present, otherwise the configured cadence. */
	effectivePeriodMinutes: number;
	/** Earliest next run across all lane schedules. */
	aggregateNextRunAt: string | null;
	lanes: SourceLaneState[];
	lastAttemptAt: string | null;
	lastSuccessAt: string | null;
	lastChangeAt: string | null;
	lastFinishedAt: string | null;
	lastStatus: string | null;
	lastError: string | null;
	counts: SourceCounts;
	errors: SourceHealthError[];
};

export type SourceScheduleJsonValue =
	| string
	| number
	| boolean
	| null
	| SourceScheduleJsonValue[]
	| { [key: string]: SourceScheduleJsonValue };

export type SourceScheduleJsonObject = {
	[key: string]: SourceScheduleJsonValue;
};

export type SourceScheduleAuditDto = {
	id: number;
	sourceId: string;
	actorUserId: string;
	actorEmailSnapshot: string;
	action: string;
	beforeJson: SourceScheduleJsonObject;
	afterJson: SourceScheduleJsonObject;
	reason: string;
	requestId: string;
	createdAt: string;
};

export type UpdateSourceScheduleInput = {
	sourceId: string;
	mode: string;
	expectedVersion: number;
	periodMinutes: number | null;
	nextRunAt: string | null;
	reason: string;
};

export type ResetSourceScheduleInput = {
	sourceId: string;
	mode: string;
	expectedVersion: number;
	reason: string;
};

export type ListSourceHistoryInput = {
	sourceId: string;
	limit?: number;
};

export type SourceScheduleMutationResult = {
	source: AdminSourceDto;
};

export type AdminSessionUser = {
	id: string;
	email: string;
	name: string;
	role: string;
};

export type AdminSessionResult =
	| { user: AdminSessionUser; isAdmin: true }
	| { user: null; isAdmin: false };
