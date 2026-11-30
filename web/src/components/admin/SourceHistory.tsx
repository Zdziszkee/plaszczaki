import { useServerFn } from "@tanstack/react-start";
import { CircleAlertIcon, HistoryIcon, RefreshCwIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Alert, AlertDescription, AlertTitle } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Collapsible,
	CollapsibleContent,
	CollapsibleTrigger,
} from "#/components/ui/collapsible";
import { Skeleton } from "#/components/ui/skeleton";
import { Spinner } from "#/components/ui/spinner";
import { listSourceHistory } from "#/lib/source-admin.functions";
import type { SourceScheduleAuditDto } from "#/lib/source-admin-types";

const WARSAW_DATE = new Intl.DateTimeFormat("pl-PL", {
	timeZone: "Europe/Warsaw",
	dateStyle: "medium",
	timeStyle: "short",
});

const ACTION_LABELS: Record<string, string> = {
	update_schedule: "Zmiana harmonogramu",
	reset_schedule: "Przywrócenie harmonogramu",
};

function formatDate(value: string): string {
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? value : WARSAW_DATE.format(date);
}

function formatJson(value: unknown): string {
	return JSON.stringify(value, null, 2);
}

export default function SourceHistory({
	sourceId,
	sourceLabel,
}: {
	sourceId: string;
	sourceLabel: string;
}) {
	const loadHistory = useServerFn(listSourceHistory);
	const [entries, setEntries] = useState<SourceScheduleAuditDto[]>([]);
	const [loading, setLoading] = useState(true);
	const [error, setError] = useState<string | null>(null);
	const [reloadKey, setReloadKey] = useState(0);

	useEffect(() => {
		let active = true;
		const requestVersion = reloadKey;
		setLoading(true);
		setError(null);
		loadHistory({ data: { sourceId, limit: 20 } })
			.then((result) => {
				if (!active || requestVersion !== reloadKey) return;
				setEntries(result);
				setLoading(false);
			})
			.catch((cause: unknown) => {
				if (!active || requestVersion !== reloadKey) return;
				setError(
					cause instanceof Error
						? cause.message
						: "Nie udało się pobrać historii harmonogramu.",
				);
				setLoading(false);
			});
		return () => {
			active = false;
		};
	}, [loadHistory, reloadKey, sourceId]);

	return (
		<section
			className="flex flex-col gap-4"
			aria-label={`Historia źródła ${sourceLabel}`}
		>
			<div className="flex flex-wrap items-center justify-between gap-2">
				<div className="flex items-center gap-2">
					<HistoryIcon className="size-4 text-muted-foreground" />
					<h3 className="text-sm font-semibold">Historia harmonogramu</h3>
					<Badge variant="outline" className="font-mono text-[10px]">
						Europe/Warsaw
					</Badge>
				</div>
				<Button
					type="button"
					variant="outline"
					size="xs"
					onClick={() => setReloadKey((current) => current + 1)}
					disabled={loading}
				>
					{loading ? <Spinner /> : <RefreshCwIcon data-icon="inline-start" />}
					Odśwież
				</Button>
			</div>
			{loading ? (
				<output className="flex flex-col gap-2" aria-label="Ładowanie historii">
					<Skeleton className="h-14 w-full" />
					<Skeleton className="h-14 w-full" />
					<Skeleton className="h-14 w-4/5" />
				</output>
			) : error ? (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertTitle>Nie udało się pobrać historii</AlertTitle>
					<AlertDescription>{error}</AlertDescription>
				</Alert>
			) : entries.length === 0 ? (
				<p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-sm text-muted-foreground">
					Brak zapisanych zmian harmonogramu dla tego źródła.
				</p>
			) : (
				<ol className="flex flex-col gap-2">
					{entries.map((entry) => (
						<li key={entry.id}>
							<Collapsible className="overflow-hidden rounded-lg border border-border bg-card/60">
								<CollapsibleTrigger asChild>
									<Button
										type="button"
										variant="ghost"
										className="h-auto w-full flex-wrap justify-start gap-x-3 gap-y-1 rounded-none px-3 py-3 text-left whitespace-normal"
									>
										<span className="font-medium">
											{ACTION_LABELS[entry.action] ?? entry.action}
										</span>
										<time
											dateTime={entry.createdAt}
											className="text-xs text-muted-foreground"
										>
											{formatDate(entry.createdAt)}
										</time>
										<span className="text-xs text-muted-foreground">
											{entry.actorEmailSnapshot}
										</span>
										<span className="line-clamp-2 min-w-40 flex-1 text-xs text-muted-foreground">
											{entry.reason}
										</span>
									</Button>
								</CollapsibleTrigger>
								<CollapsibleContent className="border-t border-border px-3 py-3">
									<div className="flex flex-col gap-3 text-xs">
										<div className="grid gap-1 sm:grid-cols-2">
											<span className="text-muted-foreground">
												ID żądania:{" "}
												<span className="font-mono text-foreground">
													{entry.requestId}
												</span>
											</span>
											<span className="text-muted-foreground">
												ID administratora:{" "}
												<span className="font-mono text-foreground">
													{entry.actorUserId}
												</span>
											</span>
										</div>
										<div className="grid gap-3 lg:grid-cols-2">
											<HistoryJson
												title="Przed zmianą"
												value={entry.beforeJson}
											/>
											<HistoryJson title="Po zmianie" value={entry.afterJson} />
										</div>
									</div>
								</CollapsibleContent>
							</Collapsible>
						</li>
					))}
				</ol>
			)}
		</section>
	);
}

function HistoryJson({ title, value }: { title: string; value: unknown }) {
	return (
		<div className="min-w-0">
			<h4 className="mb-1 font-medium">{title}</h4>
			<pre className="max-h-64 overflow-auto rounded-md border border-border bg-muted/40 p-2 text-[11px] leading-5 whitespace-pre-wrap break-words">
				{formatJson(value)}
			</pre>
		</div>
	);
}
