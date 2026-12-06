import type {
	ScraperErrorSample,
	ScraperRunStatus,
	ScraperSourceMonitor,
	ScraperSourceStatus,
} from "#/lib/scraper-monitor-types";

const WARSAW_DATE = new Intl.DateTimeFormat("pl-PL", {
	timeZone: "Europe/Warsaw",
	dateStyle: "medium",
	timeStyle: "short",
});

export const STATUS_LABELS: Record<ScraperSourceStatus, string> = {
	running: "Działa",
	stale: "Zawieszone",
	paused: "Wstrzymane",
	due: "Do uruchomienia",
	scheduled: "Zaplanowane",
	error: "Błąd",
	disabled: "Wyłączone",
	unscheduled: "Brak harmonogramu",
};

export const STATUS_VARIANTS: Record<
	ScraperSourceStatus,
	"default" | "secondary" | "destructive" | "outline"
> = {
	running: "default",
	stale: "destructive",
	paused: "secondary",
	due: "secondary",
	scheduled: "outline",
	error: "destructive",
	disabled: "outline",
	unscheduled: "outline",
};

export const RUN_STATUS_LABELS: Record<ScraperRunStatus, string> = {
	running: "W toku",
	ok: "OK",
	partial: "Częściowy",
	failed: "Błąd",
	blocked: "Zablokowany",
	empty: "Brak wyników",
	deferred: "Odroczony",
	interrupted: "Przerwany",
};

export const RUN_STATUS_VARIANTS: Record<
	ScraperRunStatus,
	"default" | "secondary" | "destructive" | "outline"
> = {
	running: "default",
	ok: "outline",
	partial: "secondary",
	failed: "destructive",
	blocked: "destructive",
	empty: "secondary",
	deferred: "outline",
	interrupted: "outline",
};

export const STAGE_LABELS: Record<string, string> = {
	search: "wyszukiwanie",
	detail: "szczegóły",
	save: "zapis",
	run: "przebieg",
	on_saved: "po zapisie",
};

export const KIND_LABELS: Record<string, string> = {
	http: "HTTP",
	parse: "parsowanie",
	blocked: "zablokowane",
	robots: "robots.txt",
	deferred: "odroczone",
	exception: "wyjątek",
};

export const MODE_LABELS: Record<string, string> = {
	run: "przebieg",
	incremental: "przyrostowy",
	backfill: "uzupełnianie",
	discover: "wykrywanie",
};

export type Filter =
	| "active"
	| "all"
	| "errors"
	| "due"
	| "paused"
	| "disabled";

export function formatDate(value: string | null): string {
	if (!value) return "—";
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : WARSAW_DATE.format(date);
}

function formatSpan(minutes: number): string {
	if (minutes < 60) return `${minutes} min`;
	if (minutes < 1440) return `${Math.round(minutes / 60)} h`;
	return `${Math.round(minutes / 1440)} dni`;
}

export function formatRelativePast(value: string | null): string {
	if (!value) return "—";
	const target = new Date(value).getTime();
	if (Number.isNaN(target)) return "—";
	const minutes = Math.round((Date.now() - target) / 60_000);
	if (minutes < 1) return "teraz";
	return `${formatSpan(minutes)} temu`;
}

export function formatRelativeNext(value: string | null): string {
	if (!value) return "—";
	const target = new Date(value).getTime();
	if (Number.isNaN(target)) return "—";
	const diff = target - Date.now();
	const minutes = Math.round(Math.abs(diff) / 60_000);
	if (minutes < 1) return "teraz";
	const text = formatSpan(minutes);
	return diff >= 0 ? `za ${text}` : `${text} po terminie`;
}

export function formatNumber(value: number): string {
	return value.toLocaleString("pl-PL");
}

export function formatDuration(seconds: number | null): string | null {
	if (seconds === null) return null;
	if (seconds < 60) return `${Math.round(seconds)} s`;
	const minutes = Math.floor(seconds / 60);
	const rest = Math.round(seconds % 60);
	return rest === 0 ? `${minutes} min` : `${minutes} min ${rest} s`;
}

export function isActive(source: ScraperSourceMonitor): boolean {
	return source.status !== "disabled" && source.status !== "unscheduled";
}

export function matchesFilter(
	source: ScraperSourceMonitor,
	filter: Filter,
): boolean {
	if (filter === "all") return true;
	if (filter === "active") return isActive(source);
	if (filter === "errors")
		return (
			isActive(source) &&
			source.status !== "paused" &&
			(source.status === "error" ||
				source.status === "stale" ||
				source.problems.length > 0 ||
				source.lastError !== null ||
				source.lastTrace !== null ||
				source.errorSamples.length > 0 ||
				source.lastRun?.status === "failed" ||
				source.lastRun?.status === "partial" ||
				source.lastRun?.status === "blocked")
		);
	if (filter === "due")
		return (
			isActive(source) &&
			source.status !== "paused" &&
			source.effectiveNextRunAt !== null &&
			new Date(source.effectiveNextRunAt).getTime() <= Date.now()
		);
	if (filter === "paused") return source.status === "paused";
	return source.status === "disabled";
}

export function matchesQuery(
	source: ScraperSourceMonitor,
	query: string,
): boolean {
	const needle = query.trim().toLocaleLowerCase("pl");
	if (!needle) return true;
	return [
		source.id,
		source.label,
		source.adapter ?? "",
		source.status,
		source.lastError ?? "",
		source.lastTrace ?? "",
		source.notes,
		...source.problems,
		...source.errorSamples.flatMap((sample) => [
			sample.stage,
			sample.kind,
			sample.message,
			sample.url ?? "",
			sample.queryKey ?? "",
		]),
	]
		.join(" ")
		.toLocaleLowerCase("pl")
		.includes(needle);
}

export type ErrorSampleGroup = {
	key: string;
	stage: string;
	kind: string;
	message: string;
	count: number;
	urls: string[];
	traces: string[];
};

export function groupErrorSamples(
	samples: ScraperErrorSample[],
): ErrorSampleGroup[] {
	const groups = new Map<string, ErrorSampleGroup>();
	for (const sample of samples) {
		const key = `${sample.stage}\u0000${sample.kind}\u0000${sample.message}`;
		const group = groups.get(key);
		if (group) {
			group.count += sample.count;
			if (sample.url && !group.urls.includes(sample.url)) {
				group.urls.push(sample.url);
			}
			if (sample.trace && !group.traces.includes(sample.trace)) {
				group.traces.push(sample.trace);
			}
			continue;
		}
		groups.set(key, {
			key,
			stage: sample.stage,
			kind: sample.kind,
			message: sample.message,
			count: sample.count,
			urls: sample.url ? [sample.url] : [],
			traces: sample.trace ? [sample.trace] : [],
		});
	}
	return [...groups.values()].sort((a, b) => b.count - a.count);
}

export type RunTotals = {
	inserted: number;
	updated: number;
	discovered: number;
	errors: number;
};

export function sumRunTotals(sources: ScraperSourceMonitor[]): RunTotals {
	const totals: RunTotals = {
		inserted: 0,
		updated: 0,
		discovered: 0,
		errors: 0,
	};
	for (const source of sources) {
		if (!source.lastRun) continue;
		totals.inserted += source.lastRun.inserted;
		totals.updated += source.lastRun.updated;
		totals.discovered += source.lastRun.discovered;
		for (const sample of source.errorSamples) {
			totals.errors += sample.count;
		}
	}
	return totals;
}
