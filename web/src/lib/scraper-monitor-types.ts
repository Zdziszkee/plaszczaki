export type ScraperRunStatus =
	| "running"
	| "ok"
	| "partial"
	| "failed"
	| "blocked"
	| "empty"
	| "deferred"
	| "interrupted";

export type ScraperSourceStatus =
	| "running"
	| "stale"
	| "paused"
	| "due"
	| "scheduled"
	| "error"
	| "disabled"
	| "unscheduled";

export type ScraperErrorSample = {
	stage?: string;
	kind?: string;
	error?: string;
	url?: string;
	query_key?: string;
};

export type ScraperRunStats = {
	discovered?: number;
	inserted?: number;
	updated?: number;
	unchanged?: number;
	known?: number;
	details_attempted?: number;
	details_ok?: number;
	details_failed?: number;
	details_skipped?: number;
	details_denied?: number;
	removed?: number;
	out_of_scope?: number;
	deferred?: number;
	queries_scanned?: number;
	pages_scanned?: number;
	skipped_region?: number;
	skipped_robots?: number;
	blocked_requests?: number;
	http_errors?: number;
	parse_errors?: number;
	search_http_errors?: number;
	search_parse_errors?: number;
	error_samples?: ScraperErrorSample[];
	error_samples_dropped?: number;
	listings_total?: number;
	duration_seconds?: number;
	deadline_at?: number;
	query_offset?: number;
	query_count?: number;
};

export type ScraperRunSummary = {
	id: number;
	sourceId: string;
	sourceLabel: string;
	mode: string;
	lane: string | null;
	status: ScraperRunStatus;
	startedAt: string;
	finishedAt: string | null;
	heartbeatAt: string | null;
	durationSeconds: number | null;
	workerId: string | null;
	error: string | null;
	stats: ScraperRunStats;
};

export type ScraperRunDetail = ScraperRunSummary & {
	trace: string | null;
	regionIds: string[];
	offerTypes: string[];
	errorSamples: ScraperErrorSample[];
};

export type ScraperSourceRunAggregate = {
	runs: number;
	ok: number;
	partial: number;
	failed: number;
	empty: number;
	inserted: number;
	updated: number;
	failures: number;
	blocked: number;
};

export type ScraperLaneSnapshot = {
	mode: string;
	lane: string | null;
	nextDueAt: string | null;
	lastStatus: ScraperRunStatus | null;
	lastRunAt: string | null;
	lastError: string | null;
	lastTrace: string | null;
};

export type ScraperSourceMonitor = {
	id: string;
	label: string;
	homepageUrl: string;
	adapter: string | null;
	kind: string;
	tier: number;
	catalogStatus: string;
	configEnabled: boolean;
	catalogPresent: boolean;
	notes: string;
	blocker: string;
	recrawlMinutes: number;
	configRecrawlMinutes: number;
	nextRunAt: string | null;
	effectiveNextRunAt: string | null;
	pausedUntil: string | null;
	lastRunAt: string | null;
	lastFinishedAt: string | null;
	lastStatus: ScraperRunStatus | null;
	lastError: string | null;
	lastTrace: string | null;
	consecutiveFailures: number;
	version: number;
	hasState: boolean;
	status: ScraperSourceStatus;
	problems: string[];
	aggregate: ScraperSourceRunAggregate;
	lanes: ScraperLaneSnapshot[];
};

export type ScraperWorkerDto = {
	kind: string;
	status: string;
	workerId: string | null;
	hostname: string | null;
	startedAt: string;
	finishedAt: string | null;
	heartbeatAt: string;
	report: Record<string, string | number | boolean | null>;
	stale: boolean;
};

export type ScraperMonitorSummary = {
	sources: number;
	enabled: number;
	due: number;
	paused: number;
	running: number;
	stale: number;
	failed24h: number;
	inserted24h: number;
	updated24h: number;
	lastCycleAt: string | null;
};

export type ScraperMonitorDto = {
	generatedAt: string;
	summary: ScraperMonitorSummary;
	sources: ScraperSourceMonitor[];
	upcoming: ScraperSourceMonitor[];
	runs: ScraperRunSummary[];
	workers: ScraperWorkerDto[];
};

export type ScraperRunListInput = {
	sourceId?: string | null;
	status?: string | null;
	windowMinutes?: number | null;
	beforeId?: number | null;
	limit?: number | null;
};

export type ScraperStatusDto = {
	status: "ok" | "warning" | "error" | "stalled";
	label: string;
	lastCycleAt: string | null;
	lastCycleStatus: string | null;
	failed24h: number;
	due: number;
	paused: number;
	running: number;
	isAdmin: boolean;
};

export type UpdateRecrawlInput = {
	sourceId: string;
	recrawlMinutes: number;
	expectedVersion: number;
	reason: string;
};

export type PauseSourceInput = {
	sourceId: string;
	until: string;
	expectedVersion: number;
	reason: string;
};

export type ResumeSourceInput = {
	sourceId: string;
	expectedVersion: number;
	reason: string;
};

export type RunSourceNowInput = {
	sourceId: string;
	expectedVersion: number;
	reason: string;
};

export type ScraperMutationResult = {
	ok: true;
	version: number;
};
