import { CheckIcon, ChevronRightIcon, CopyIcon } from "lucide-react";
import { useState } from "react";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import type { ScraperSourceMonitor } from "#/lib/scraper-monitor-types";
import { groupErrorSamples, KIND_LABELS, STAGE_LABELS } from "./utils";

const MAX_URLS = 5;

export default function ErrorDetails({
	source,
}: {
	source: ScraperSourceMonitor;
}) {
	const groups = groupErrorSamples(source.errorSamples);
	const sampleTotal = groups.reduce((sum, group) => sum + group.count, 0);
	const showNote =
		source.notes !== "" && source.catalogStatus !== "implemented";
	const issueCount =
		source.problems.length +
		sampleTotal +
		source.errorSamplesDropped +
		(source.lastTrace ? 1 : 0) +
		(groups.length === 0 && source.lastError ? 1 : 0);
	const hasIssues = issueCount > 0;

	if (!hasIssues && !showNote) {
		return (
			<p className="text-xs text-muted-foreground">
				Brak błędów w ostatnim przebiegu.
			</p>
		);
	}

	return (
		<details className="group rounded-lg border border-border bg-background/40">
			<summary className="flex cursor-pointer items-center gap-2 px-3 py-2 text-xs text-muted-foreground marker:text-muted-foreground">
				<ChevronRightIcon className="size-3 transition-transform group-open:rotate-90 motion-reduce:transition-none" />
				{hasIssues ? `Pokaż błąd (${issueCount})` : "Pokaż notatkę"}
			</summary>
			<div className="flex flex-col gap-3 border-t border-border px-3 py-3">
				{source.problems.length > 0 && (
					<ul className="flex list-disc flex-col gap-1 pl-4 text-xs text-destructive">
						{source.problems.map((problem) => (
							<li key={problem}>{problem}</li>
						))}
					</ul>
				)}

				{source.lastError && (
					<p className="text-xs leading-5 text-muted-foreground">
						<span className="font-medium text-foreground">
							Ostatni przebieg:
						</span>{" "}
						{source.lastError}
					</p>
				)}

				{groups.map((group) => (
					<div
						key={group.key}
						className="flex flex-col gap-1.5 rounded-md border border-destructive/30 bg-destructive/5 p-2"
					>
						<div className="flex flex-wrap items-center gap-1.5">
							<Badge
								variant="outline"
								className="font-mono text-[9px] uppercase tracking-wide"
							>
								{STAGE_LABELS[group.stage] ?? group.stage}
							</Badge>
							<Badge
								variant="secondary"
								className="font-mono text-[9px] uppercase tracking-wide"
							>
								{KIND_LABELS[group.kind] ?? group.kind}
							</Badge>
							<span className="font-mono text-[10px] text-muted-foreground">
								×{group.count}
							</span>
						</div>
						<p className="text-xs leading-5">{group.message}</p>
						{group.urls.length > 0 && (
							<ul className="flex flex-col gap-0.5">
								{group.urls.slice(0, MAX_URLS).map((url) => (
									<li key={url}>
										<a
											href={url}
											target="_blank"
											rel="noreferrer"
											title={url}
											className="block font-mono text-[10px] break-all text-muted-foreground hover:text-foreground hover:underline"
										>
											{url}
										</a>
									</li>
								))}
								{group.urls.length > MAX_URLS && (
									<li className="font-mono text-[10px] text-muted-foreground">
										i {group.urls.length - MAX_URLS} więcej…
									</li>
								)}
							</ul>
						)}
						{group.traces.map((trace) => (
							<TraceBlock key={trace} title="Traceback" trace={trace} />
						))}
					</div>
				))}

				{source.errorSamplesDropped > 0 && (
					<p className="text-[10px] text-muted-foreground">
						+{source.errorSamplesDropped} podobnych błędów nie zapisano (limit
						próbek na przebieg).
					</p>
				)}

				{source.lastTrace && (
					<TraceBlock title="Traceback przebiegu" trace={source.lastTrace} />
				)}

				{showNote && (
					<p className="text-[10px] text-muted-foreground">
						<span className="font-medium">Notatka:</span> {source.notes}
					</p>
				)}
			</div>
		</details>
	);
}

function TraceBlock({ title, trace }: { title: string; trace: string }) {
	const [copied, setCopied] = useState(false);

	const copy = async () => {
		try {
			await navigator.clipboard.writeText(trace);
			setCopied(true);
			window.setTimeout(() => setCopied(false), 2000);
		} catch {
			// Clipboard unavailable: the trace stays selectable.
		}
	};

	return (
		<details className="rounded-md border border-destructive/40 bg-background/60">
			<summary className="cursor-pointer px-2 py-1.5 text-[10px] tracking-wide text-muted-foreground uppercase">
				{title}
			</summary>
			<div className="relative border-t border-border">
				<Button
					type="button"
					variant="ghost"
					size="xs"
					onClick={() => void copy()}
					className="absolute top-1 right-1"
					aria-label={copied ? "Skopiowano traceback" : "Kopiuj traceback"}
				>
					{copied ? <CheckIcon /> : <CopyIcon />}
					{copied ? "Skopiowano" : "Kopiuj"}
				</Button>
				<pre className="max-h-72 overflow-auto p-2 pr-20 text-[10px] whitespace-pre-wrap break-words text-destructive">
					{trace}
				</pre>
			</div>
		</details>
	);
}
