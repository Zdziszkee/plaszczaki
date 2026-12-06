import { Badge } from "#/components/ui/badge";
import type { ScraperSourceMonitor } from "#/lib/scraper-monitor-types";
import ErrorDetails from "./ErrorDetails";
import {
	formatDate,
	formatDuration,
	formatNumber,
	formatRelativeNext,
	formatRelativePast,
	MODE_LABELS,
	RUN_STATUS_LABELS,
	RUN_STATUS_VARIANTS,
	STATUS_LABELS,
	STATUS_VARIANTS,
} from "./utils";

export default function SourceCard({
	source,
}: {
	source: ScraperSourceMonitor;
}) {
	const run = source.lastRun;
	const duration = formatDuration(run?.durationSeconds ?? null);

	return (
		<article className="flex flex-col gap-4 rounded-xl border border-border bg-card/70 p-4 shadow-sm">
			<header className="flex flex-wrap items-start justify-between gap-2">
				<div className="flex min-w-0 flex-col gap-1">
					<div className="flex flex-wrap items-center gap-2">
						<a
							href={source.homepageUrl}
							target="_blank"
							rel="noreferrer"
							className="truncate font-medium hover:underline"
						>
							{source.label}
						</a>
						<Badge variant={STATUS_VARIANTS[source.status]}>
							{STATUS_LABELS[source.status]}
						</Badge>
					</div>
					<span className="font-mono text-[10px] text-muted-foreground">
						{source.id} · {source.adapter ?? "brak adaptera"} · co{" "}
						{source.recrawlMinutes} min
					</span>
				</div>
				{source.lastStatus && (
					<Badge
						variant={RUN_STATUS_VARIANTS[source.lastStatus]}
						className="font-mono text-[10px]"
					>
						przebieg: {RUN_STATUS_LABELS[source.lastStatus]}
					</Badge>
				)}
			</header>

			<dl className="grid gap-3 text-xs sm:grid-cols-2">
				<div className="flex flex-col gap-1">
					<dt className="font-mono text-[10px] tracking-wide text-muted-foreground uppercase">
						Ostatnie uruchomienie
					</dt>
					<dd className="flex flex-col gap-0.5">
						<time dateTime={source.lastRunAt ?? undefined}>
							{formatDate(source.lastRunAt)}
						</time>
						<span className="text-muted-foreground" suppressHydrationWarning>
							{formatRelativePast(source.lastRunAt)}
							{duration ? ` · ${duration}` : ""}
							{source.lastMode
								? ` · ${MODE_LABELS[source.lastMode] ?? source.lastMode}`
								: ""}
						</span>
					</dd>
				</div>
				<div className="flex flex-col gap-1">
					<dt className="font-mono text-[10px] tracking-wide text-muted-foreground uppercase">
						Następne uruchomienie
					</dt>
					<dd className="flex flex-col gap-0.5">
						<time dateTime={source.effectiveNextRunAt ?? undefined}>
							{formatDate(source.effectiveNextRunAt)}
						</time>
						<span className="text-muted-foreground" suppressHydrationWarning>
							{formatRelativeNext(source.effectiveNextRunAt)}
						</span>
						{source.pausedUntil && (
							<span className="text-[10px] text-muted-foreground">
								wstrzymane do {formatDate(source.pausedUntil)}
							</span>
						)}
					</dd>
				</div>
			</dl>

			{run && run.status !== "running" && (
				<div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
					<Counter
						label="dodane"
						value={run.inserted}
						prefix={run.inserted > 0 ? "+" : ""}
						tone={run.inserted > 0 ? "positive" : "muted"}
					/>
					<Counter label="zmienione" value={run.updated} />
					<Counter label="wykryte" value={run.discovered} />
					<Counter label="znane" value={run.known} />
					{run.removed > 0 && (
						<Counter label="usunięte" value={run.removed} tone="warning" />
					)}
					{run.outOfScope > 0 && (
						<Counter label="poza zakresem" value={run.outOfScope} />
					)}
					{run.coverageTruncated > 0 && (
						<Counter
							label={`pokrycie ${run.pagesScanned}/${run.pagesAvailable}`}
							value={run.coverageTruncated}
							tone="warning"
						/>
					)}
					{run.listingsTotal !== null && (
						<span className="rounded-md border border-border bg-muted/40 px-1.5 py-0.5 text-muted-foreground">
							łącznie {formatNumber(run.listingsTotal)}
						</span>
					)}
				</div>
			)}

			{source.consecutiveFailures > 0 && (
				<p className="text-[10px] text-destructive">
					Nieudane przebiegi z rzędu: {source.consecutiveFailures}
				</p>
			)}

			<ErrorDetails source={source} />
		</article>
	);
}

function Counter({
	label,
	value,
	prefix = "",
	tone = "muted",
}: {
	label: string;
	value: number;
	prefix?: string;
	tone?: "muted" | "positive" | "warning";
}) {
	const toneClass =
		tone === "positive"
			? "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
			: tone === "warning"
				? "border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300"
				: "border-border bg-muted/40 text-muted-foreground";

	return (
		<span className={`rounded-md border px-1.5 py-0.5 ${toneClass}`}>
			{label}{" "}
			<span className="font-semibold text-foreground">
				{prefix}
				{formatNumber(value)}
			</span>
		</span>
	);
}
