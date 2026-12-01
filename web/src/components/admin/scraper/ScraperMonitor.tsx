import { useRouter } from "@tanstack/react-router";
import { CircleAlertIcon, RefreshCwIcon, SearchIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { NativeSelect } from "#/components/alerts/native-select";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import type {
	ScraperMonitorDto,
	ScraperSourceMonitor,
	ScraperSourceStatus,
} from "#/lib/scraper-monitor-types";

const WARSAW_DATE = new Intl.DateTimeFormat("pl-PL", {
	timeZone: "Europe/Warsaw",
	dateStyle: "medium",
	timeStyle: "short",
});

const STATUS_LABELS: Record<ScraperSourceStatus, string> = {
	running: "Działa",
	stale: "Zawieszone",
	paused: "Wstrzymane",
	due: "Do uruchomienia",
	scheduled: "Zaplanowane",
	error: "Błąd",
	disabled: "Wyłączone",
	unscheduled: "Brak harmonogramu",
};

const STATUS_VARIANTS: Record<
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

type Filter = "active" | "all" | "errors" | "due" | "paused" | "disabled";

function formatDate(value: string | null): string {
	if (!value) return "—";
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : WARSAW_DATE.format(date);
}

function formatSpan(minutes: number): string {
	if (minutes < 60) return `${minutes} min`;
	if (minutes < 1440) return `${Math.round(minutes / 60)} h`;
	return `${Math.round(minutes / 1440)} dni`;
}

function formatRelativePast(value: string | null): string {
	if (!value) return "—";
	const target = new Date(value).getTime();
	if (Number.isNaN(target)) return "—";
	const minutes = Math.round((Date.now() - target) / 60_000);
	if (minutes < 1) return "teraz";
	return `${formatSpan(minutes)} temu`;
}

function formatRelativeNext(value: string | null): string {
	if (!value) return "—";
	const target = new Date(value).getTime();
	if (Number.isNaN(target)) return "—";
	const diff = target - Date.now();
	const minutes = Math.round(Math.abs(diff) / 60_000);
	if (minutes < 1) return "teraz";
	const text = formatSpan(minutes);
	return diff >= 0 ? `za ${text}` : `${text} po terminie`;
}

function formatNumber(value: number): string {
	return value.toLocaleString("pl-PL");
}

function isActive(source: ScraperSourceMonitor): boolean {
	return source.status !== "disabled" && source.status !== "unscheduled";
}

function matchesFilter(source: ScraperSourceMonitor, filter: Filter): boolean {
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
				source.lastTrace !== null)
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

function matchesQuery(source: ScraperSourceMonitor, query: string): boolean {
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
	]
		.join(" ")
		.toLocaleLowerCase("pl")
		.includes(needle);
}

export default function ScraperMonitor({
	monitor,
}: {
	monitor: ScraperMonitorDto;
}) {
	const router = useRouter();
	const [autoRefresh, setAutoRefresh] = useState(true);
	const [refreshing, setRefreshing] = useState(false);
	const [query, setQuery] = useState("");
	const [filter, setFilter] = useState<Filter>("active");
	const [error, setError] = useState<string | null>(null);

	const refresh = async () => {
		setRefreshing(true);
		setError(null);
		try {
			await router.invalidate({ sync: true });
		} catch {
			setError("Nie udało się odświeżyć stanu scrapera.");
		} finally {
			setRefreshing(false);
		}
	};

	useEffect(() => {
		if (!autoRefresh) return;
		const timer = window.setInterval(() => {
			if (document.hidden) return;
			void router.invalidate({ sync: false }).catch(() => undefined);
		}, 30_000);
		return () => window.clearInterval(timer);
	}, [autoRefresh, router]);

	const visibleSources = monitor.sources.filter(
		(source) => matchesFilter(source, filter) && matchesQuery(source, query),
	);

	return (
		<section className="flex flex-col gap-6" aria-labelledby="scraper-heading">
			<div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
				<div className="flex flex-col gap-2">
					<p className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
						01 / źródła
					</p>
					<h2
						id="scraper-heading"
						className="text-2xl font-semibold tracking-tight sm:text-3xl"
					>
						Monitor źródeł
					</h2>
					<p className="max-w-2xl text-sm leading-6 text-muted-foreground">
						Scraper odświeża każde źródło co 30 min. Poniżej ostatnie
						uruchomienie, następny termin oraz błędy z tracebackiem. Czasy w
						strefie Europe/Warsaw.
					</p>
				</div>
				<div className="flex flex-wrap items-center gap-2">
					<Badge variant="outline" className="font-mono text-[10px]">
						{formatDate(monitor.generatedAt)}
					</Badge>
					<label className="flex items-center gap-2 text-xs text-muted-foreground">
						<input
							type="checkbox"
							checked={autoRefresh}
							onChange={(event) => setAutoRefresh(event.target.checked)}
							className="size-4 accent-primary"
						/>
						Auto-odświeżanie 30 s
					</label>
					<Button
						type="button"
						variant="outline"
						size="sm"
						onClick={() => void refresh()}
						disabled={refreshing}
					>
						{refreshing ? (
							<Spinner />
						) : (
							<RefreshCwIcon data-icon="inline-start" />
						)}
						Odśwież
					</Button>
				</div>
			</div>

			{error && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertDescription>{error}</AlertDescription>
				</Alert>
			)}

			<p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
				<span>
					Źródła:{" "}
					<span className="font-mono text-foreground">
						{formatNumber(monitor.summary.sources)}
					</span>
				</span>
				<span aria-hidden="true">·</span>
				<span>
					aktywne:{" "}
					<span className="font-mono text-foreground">
						{formatNumber(monitor.summary.active)}
					</span>
				</span>
				<span aria-hidden="true">·</span>
				<span>
					do uruchomienia:{" "}
					<span className="font-mono text-foreground">
						{formatNumber(monitor.summary.due)}
					</span>
				</span>
				<span aria-hidden="true">·</span>
				<span>
					błędy:{" "}
					<span
						className={
							monitor.summary.errors > 0
								? "font-mono text-destructive"
								: "font-mono text-foreground"
						}
					>
						{formatNumber(monitor.summary.errors)}
					</span>
				</span>
				<span aria-hidden="true">·</span>
				<span>
					wstrzymane:{" "}
					<span className="font-mono text-foreground">
						{formatNumber(monitor.summary.paused)}
					</span>
				</span>
			</p>

			<section
				className="flex flex-col gap-4"
				aria-labelledby="sources-heading"
			>
				<div className="flex flex-wrap items-end justify-between gap-3">
					<h3 id="sources-heading" className="text-xl font-semibold">
						Kondycja źródeł
					</h3>
					<div className="flex flex-wrap items-center gap-2">
						<div className="relative w-full sm:w-64">
							<SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
							<Input
								value={query}
								onChange={(event) => setQuery(event.target.value)}
								placeholder="Szukaj źródła, błędu, adaptera…"
								aria-label="Szukaj źródeł"
								className="pl-9"
							/>
						</div>
						<NativeSelect
							aria-label="Filtr źródeł"
							value={filter}
							onChange={(event) => setFilter(event.target.value as Filter)}
							className="w-full sm:w-48"
						>
							<option value="active">Aktywne</option>
							<option value="all">Wszystkie</option>
							<option value="errors">Błędy</option>
							<option value="due">Do uruchomienia</option>
							<option value="paused">Wstrzymane</option>
							<option value="disabled">Wyłączone</option>
						</NativeSelect>
					</div>
				</div>

				{visibleSources.length === 0 ? (
					<Alert>
						<CircleAlertIcon />
						<AlertDescription>
							Brak źródeł pasujących do filtra.
						</AlertDescription>
					</Alert>
				) : (
					<>
						<p className="text-[11px] text-muted-foreground md:hidden">
							Przesuń tabelę w poziomie, aby zobaczyć wszystkie kolumny.
						</p>
						<div className="relative overflow-x-auto rounded-xl border border-border bg-card/60">
							<table className="w-full min-w-[720px] border-collapse text-left text-sm">
								<caption className="sr-only">
									Źródła scrapera: ostatnie i następne uruchomienie oraz błędy
								</caption>
								<thead className="bg-muted/50 text-xs text-muted-foreground">
									<tr>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Źródło
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Ostatnie uruchomienie
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Następne uruchomienie
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Błąd / stacktrace
										</th>
									</tr>
								</thead>
								<tbody>
									{visibleSources.map((source) => (
										<SourceRow key={source.id} source={source} />
									))}
								</tbody>
							</table>
						</div>
					</>
				)}
			</section>
		</section>
	);
}

function SourceRow({ source }: { source: ScraperSourceMonitor }) {
	const issueCount =
		source.problems.length +
		(source.lastError ? 1 : 0) +
		(source.lastTrace ? 1 : 0);
	const hasIssues = issueCount > 0;
	const showNote =
		source.notes !== "" && source.catalogStatus !== "implemented";

	return (
		<tr className="align-top">
			<td className="border-b border-border px-3 py-3">
				<div className="flex flex-col gap-1">
					<a
						href={source.homepageUrl}
						target="_blank"
						rel="noreferrer"
						className="font-medium hover:underline"
					>
						{source.label}
					</a>
					<span className="font-mono text-[10px] text-muted-foreground">
						{source.id} · {source.adapter ?? "brak adaptera"}
					</span>
					<span className="text-[10px] text-muted-foreground">
						co {source.recrawlMinutes} min
					</span>
				</div>
			</td>
			<td className="border-b border-border px-3 py-3 text-xs">
				<div className="flex flex-col gap-1">
					<Badge variant={STATUS_VARIANTS[source.status]}>
						{STATUS_LABELS[source.status]}
					</Badge>
					<time dateTime={source.lastRunAt ?? undefined}>
						{formatDate(source.lastRunAt)}
					</time>
					<span className="text-muted-foreground">
						{formatRelativePast(source.lastRunAt)}
					</span>
				</div>
			</td>
			<td className="border-b border-border px-3 py-3 text-xs">
				<div className="flex flex-col gap-1">
					<time dateTime={source.effectiveNextRunAt ?? undefined}>
						{formatDate(source.effectiveNextRunAt)}
					</time>
					<span className="text-muted-foreground">
						{formatRelativeNext(source.effectiveNextRunAt)}
					</span>
					{source.pausedUntil && (
						<span className="text-[10px] text-muted-foreground">
							wstrzymane do {formatDate(source.pausedUntil)}
						</span>
					)}
				</div>
			</td>
			<td className="border-b border-border px-3 py-3 text-xs">
				{!hasIssues && !showNote ? (
					<span className="text-muted-foreground">OK</span>
				) : (
					<details>
						<summary className="cursor-pointer text-muted-foreground marker:text-muted-foreground">
							{hasIssues ? `Pokaż błąd (${issueCount})` : "Pokaż notatkę"}
						</summary>
						{source.problems.length > 0 && (
							<ul className="mt-2 flex list-disc flex-col gap-1 pl-4 text-destructive">
								{source.problems.map((problem) => (
									<li key={problem}>{problem}</li>
								))}
							</ul>
						)}
						{source.lastError && (
							<pre className="mt-2 max-h-48 overflow-auto rounded-md border border-border bg-background/60 p-2 text-[10px] whitespace-pre-wrap break-words">
								{source.lastError}
							</pre>
						)}
						{showNote && (
							<p className="mt-2 text-[10px] text-muted-foreground">
								<span className="font-medium">Notatka:</span> {source.notes}
							</p>
						)}
						{source.lastTrace && (
							<details className="mt-2">
								<summary className="cursor-pointer text-[10px] uppercase tracking-wide text-muted-foreground">
									Traceback
								</summary>
								<pre className="mt-1 max-h-72 overflow-auto rounded-md border border-destructive/40 bg-background/60 p-2 text-[10px] whitespace-pre-wrap break-words text-destructive">
									{source.lastTrace}
								</pre>
							</details>
						)}
					</details>
				)}
			</td>
		</tr>
	);
}
