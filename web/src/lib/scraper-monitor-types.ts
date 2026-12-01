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
	lastError: string | null;
	lastTrace: string | null;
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
