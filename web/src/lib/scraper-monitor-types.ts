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
	stage: string;
	kind: string;
	message: string;
	url: string | null;
	queryKey: string | null;
	count: number;
	trace: string | null;
};

export type ScraperRunSummary = {
	mode: string | null;
	status: ScraperRunStatus | null;
	durationSeconds: number | null;
	discovered: number;
	known: number;
	inserted: number;
	updated: number;
	unchanged: number;
	removed: number;
	outOfScope: number;
	detailsAttempted: number;
	detailsOk: number;
	detailsFailed: number;
	httpErrors: number;
	searchHttpErrors: number;
	searchParseErrors: number;
	skippedRobots: number;
	blockedRequests: number;
	listingsTotal: number | null;
	pagesScanned: number;
	pagesAvailable: number;
	coverageTruncated: number;
};

export type ScraperSourceMonitor = {
	id: string;
	label: string;
	homepageUrl: string;
	adapter: string | null;
	notes: string;
	catalogStatus: string;
	recrawlMinutes: number;
	nextRunAt: string | null;
	effectiveNextRunAt: string | null;
	pausedUntil: string | null;
	lastRunAt: string | null;
	lastFinishedAt: string | null;
	lastStatus: ScraperRunStatus | null;
	lastMode: string | null;
	lastError: string | null;
	lastTrace: string | null;
	lastRun: ScraperRunSummary | null;
	errorSamples: ScraperErrorSample[];
	errorSamplesDropped: number;
	consecutiveFailures: number;
	status: ScraperSourceStatus;
	problems: string[];
};

export type ScraperMonitorSummary = {
	sources: number;
	active: number;
	due: number;
	paused: number;
	running: number;
	errors: number;
};

export type ScraperMonitorDto = {
	generatedAt: string;
	summary: ScraperMonitorSummary;
	sources: ScraperSourceMonitor[];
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
