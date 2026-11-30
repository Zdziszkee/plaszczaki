import { useServerFn } from "@tanstack/react-start";
import {
	ChevronDownIcon,
	CircleAlertIcon,
	RefreshCwIcon,
	TerminalIcon,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { NativeSelect } from "#/components/alerts/native-select";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Collapsible,
	CollapsibleContent,
	CollapsibleTrigger,
} from "#/components/ui/collapsible";
import { Spinner } from "#/components/ui/spinner";
import {
	getScraperRun,
	listScraperRuns,
} from "#/lib/scraper-monitor.functions";
import type {
	ScraperRunDetail,
	ScraperRunStatus,
	ScraperRunSummary,
} from "#/lib/scraper-monitor-types";

const WARSAW_DATE = new Intl.DateTimeFormat("pl-PL", {
	timeZone: "Europe/Warsaw",
	dateStyle: "medium",
	timeStyle: "short",
});

const STATUS_LABELS: Record<ScraperRunStatus, string> = {
	running: "Działa",
	ok: "Sukces",
	partial: "Częściowy",
	failed: "Błąd",
	blocked: "Zablokowane",
	empty: "Puste",
	deferred: "Odłożone",
	interrupted: "Przerwane",
};

const STATUS_VARIANTS: Record<
	ScraperRunStatus,
	"default" | "secondary" | "destructive" | "outline"
> = {
	running: "default",
	ok: "default",
	partial: "secondary",
	failed: "destructive",
	blocked: "destructive",
	empty: "outline",
	deferred: "outline",
	interrupted: "secondary",
};

const WINDOWS = [
	{ value: 60, label: "Ostatnia godzina" },
	{ value: 1440, label: "Ostatnie 24 h" },
	{ value: 10_080, label: "Ostatnie 7 dni" },
] as const;

const STATUS_FILTERS = [
	"",
	"ok",
	"partial",
	"failed",
	"blocked",
	"empty",
	"deferred",
	"interrupted",
	"running",
] as const;

function formatDate(value: string | null): string {
	if (!value) return "—";
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : WARSAW_DATE.format(date);
}

function formatDuration(value: number | null): string {
	if (value === null) return "—";
	if (value < 60) return `${value.toFixed(1)} s`;
	const minutes = Math.floor(value / 60);
	const seconds = Math.round(value % 60);
	return `${minutes} min ${seconds} s`;
}

function numberText(value: unknown): string {
	const parsed = typeof value === "number" ? value : Number(value);
	return Number.isFinite(parsed) ? parsed.toLocaleString("pl-PL") : "0";
}

export default function RunLog({
	initialRuns,
	sources,
	refreshToken,
}: {
	initialRuns: ScraperRunSummary[];
	sources: Array<{ id: string; label: string }>;
	refreshToken: number;
}) {
	const loadRuns = useServerFn(listScraperRuns);
	const loadDetail = useServerFn(getScraperRun);
	const [runs, setRuns] = useState(initialRuns);
	const [sourceId, setSourceId] = useState("");
	const [status, setStatus] = useState("");
	const [windowMinutes, setWindowMinutes] = useState(1440);
	const [loading, setLoading] = useState(false);
	const [error, setError] = useState<string | null>(null);
	const [details, setDetails] = useState<Record<number, ScraperRunDetail>>({});
	const [detailLoading, setDetailLoading] = useState<number | null>(null);
	const [detailError, setDetailError] = useState<string | null>(null);

	useEffect(() => {
		if (sourceId || status) return;
		setRuns(initialRuns);
	}, [initialRuns, sourceId, status]);

	const fetchRuns = useCallback(
		async (beforeId?: number) => {
			setLoading(true);
			setError(null);
			try {
				const next = await loadRuns({
					data: {
						sourceId: sourceId || null,
						status: status || null,
						windowMinutes,
						beforeId: beforeId ?? null,
						limit: 60,
					},
				});
				setRuns((current) => (beforeId ? [...current, ...next] : next));
			} catch (cause) {
				setError(
					cause instanceof Error
						? cause.message
						: "Nie udało się pobrać uruchomień.",
				);
			} finally {
				setLoading(false);
			}
		},
		[loadRuns, sourceId, status, windowMinutes],
	);

	useEffect(() => {
		if (refreshToken === 0) return;
		void fetchRuns();
	}, [fetchRuns, refreshToken]);

	const firstFilter = useRef(true);
	useEffect(() => {
		if (firstFilter.current) {
			firstFilter.current = false;
			return;
		}
		void fetchRuns();
	}, [fetchRuns]);

	const toggleDetail = async (run: ScraperRunSummary) => {
		if (details[run.id]) {
			setDetails((current) => {
				const next = { ...current };
				delete next[run.id];
				return next;
			});
			return;
		}
		setDetailLoading(run.id);
		setDetailError(null);
		try {
			const detail = await loadDetail({ data: { id: run.id } });
			setDetails((current) => ({ ...current, [run.id]: detail }));
		} catch (cause) {
			setDetailError(
				cause instanceof Error
					? cause.message
					: "Nie udało się pobrać szczegółów.",
			);
		} finally {
			setDetailLoading(null);
		}
	};

	const hasMore = runs.length > 0 && runs.length % 60 === 0;

	return (
		<section className="flex flex-col gap-4" aria-labelledby="run-log-heading">
			<div className="flex flex-wrap items-end justify-between gap-3">
				<div>
					<p className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
						03 / uruchomienia
					</p>
					<h3 id="run-log-heading" className="text-xl font-semibold">
						Ostatnie uruchomienia
					</h3>
					<p className="mt-1 text-sm text-muted-foreground">
						Pełna historia prób pobierania z podziałem na tryby i regiony.
					</p>
				</div>
				<div className="flex flex-wrap items-center gap-2">
					<NativeSelect
						aria-label="Filtr źródła"
						value={sourceId}
						onChange={(event) => setSourceId(event.target.value)}
						className="w-full sm:w-48"
					>
						<option value="">Wszystkie źródła</option>
						{sources.map((source) => (
							<option key={source.id} value={source.id}>
								{source.label}
							</option>
						))}
					</NativeSelect>
					<NativeSelect
						aria-label="Filtr statusu"
						value={status}
						onChange={(event) => setStatus(event.target.value)}
						className="w-full sm:w-40"
					>
						<option value="">Wszystkie statusy</option>
						{STATUS_FILTERS.filter(Boolean).map((value) => (
							<option key={value} value={value}>
								{STATUS_LABELS[value as ScraperRunStatus]}
							</option>
						))}
					</NativeSelect>
					<NativeSelect
						aria-label="Zakres czasu"
						value={windowMinutes}
						onChange={(event) => setWindowMinutes(Number(event.target.value))}
						className="w-full sm:w-44"
					>
						{WINDOWS.map((window) => (
							<option key={window.value} value={window.value}>
								{window.label}
							</option>
						))}
					</NativeSelect>
					<Button
						type="button"
						variant="outline"
						size="sm"
						onClick={() => void fetchRuns()}
						disabled={loading}
					>
						{loading ? <Spinner /> : <RefreshCwIcon data-icon="inline-start" />}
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
			{detailError && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertDescription>{detailError}</AlertDescription>
				</Alert>
			)}

			{runs.length === 0 ? (
				<p className="rounded-lg border border-dashed border-border px-4 py-8 text-center text-sm text-muted-foreground">
					Brak uruchomień w wybranym zakresie.
				</p>
			) : (
				<>
					<p className="text-[11px] text-muted-foreground md:hidden">
						Przesuń tabelę w poziomie, aby zobaczyć szczegóły.
					</p>
					<div className="relative overflow-x-auto rounded-xl border border-border bg-card/60">
						<table className="w-full min-w-[980px] border-collapse text-left text-sm max-md:min-w-[620px]">
							<caption className="sr-only">
								Historia uruchomień scrapera z błędami i statystykami
							</caption>
							<thead className="bg-muted/50 text-xs text-muted-foreground">
								<tr>
									<th
										scope="col"
										className="border-b border-border px-3 py-2 max-md:sticky max-md:left-0 max-md:z-20 max-md:bg-card"
									>
										Start
									</th>
									<th scope="col" className="border-b border-border px-3 py-2">
										Źródło / tryb
									</th>
									<th scope="col" className="border-b border-border px-3 py-2">
										Status
									</th>
									<th
										scope="col"
										className="hidden border-b border-border px-3 py-2 md:table-cell"
									>
										Czas
									</th>
									<th
										scope="col"
										className="hidden border-b border-border px-3 py-2 md:table-cell"
									>
										Oferty
									</th>
									<th scope="col" className="border-b border-border px-3 py-2">
										Błędy
									</th>
									<th scope="col" className="border-b border-border px-3 py-2">
										Szczegóły
									</th>
								</tr>
							</thead>
							<tbody>
								{runs.map((run) => {
									const detail = details[run.id];
									return (
										<Collapsible asChild key={run.id}>
											<tr className="align-top">
												<td className="border-b border-border px-3 py-3 text-xs max-md:sticky max-md:left-0 max-md:z-10 max-md:bg-card">
													<time dateTime={run.startedAt}>
														{formatDate(run.startedAt)}
													</time>
												</td>
												<td className="border-b border-border px-3 py-3 text-xs">
													<div className="flex flex-col gap-1">
														<span className="font-medium">
															{run.sourceLabel}
														</span>
														<span className="font-mono text-[10px] text-muted-foreground">
															{run.mode}
														</span>
														{run.lane && (
															<span className="text-[10px] text-muted-foreground">
																lane: {run.lane}
															</span>
														)}
													</div>
												</td>
												<td className="border-b border-border px-3 py-3">
													<Badge variant={STATUS_VARIANTS[run.status]}>
														{STATUS_LABELS[run.status]}
													</Badge>
												</td>
												<td className="hidden border-b border-border px-3 py-3 font-mono text-xs md:table-cell">
													{formatDuration(run.durationSeconds)}
												</td>
												<td className="hidden border-b border-border px-3 py-3 text-xs text-muted-foreground md:table-cell">
													<div className="flex flex-col gap-0.5">
														<span>
															nowe:{" "}
															<span className="font-mono text-foreground">
																{numberText(run.stats.inserted)}
															</span>
														</span>
														<span>
															zmienione:{" "}
															<span className="font-mono text-foreground">
																{numberText(run.stats.updated)}
															</span>
														</span>
														<span>
															znane:{" "}
															<span className="font-mono text-foreground">
																{numberText(run.stats.known)}
															</span>
														</span>
													</div>
												</td>
												<td className="border-b border-border px-3 py-3 text-xs">
													{run.error ? (
														<p className="line-clamp-2 max-w-64 whitespace-pre-wrap break-words text-destructive">
															{run.error}
														</p>
													) : (
														<span className="text-muted-foreground">—</span>
													)}
												</td>
												<td className="border-b border-border px-3 py-3">
													<CollapsibleTrigger asChild>
														<Button
															type="button"
															variant="outline"
															size="xs"
															onClick={() => void toggleDetail(run)}
															disabled={detailLoading === run.id}
														>
															{detailLoading === run.id ? (
																<Spinner />
															) : (
																<>
																	<TerminalIcon data-icon="inline-start" />
																	{detail ? "Ukryj" : "Pokaż"}
																	<ChevronDownIcon data-icon="inline-end" />
																</>
															)}
														</Button>
													</CollapsibleTrigger>
												</td>
												{detail && (
													<CollapsibleContent asChild>
														<td
															colSpan={7}
															className="border-b border-border bg-muted/10 px-3 py-4"
														>
															<RunDetail detail={detail} />
														</td>
													</CollapsibleContent>
												)}
											</tr>
										</Collapsible>
									);
								})}
							</tbody>
						</table>
					</div>
				</>
			)}
			{hasMore && (
				<Button
					type="button"
					variant="outline"
					size="sm"
					className="w-fit self-center"
					onClick={() => void fetchRuns(runs[runs.length - 1]?.id)}
					disabled={loading}
				>
					{loading ? <Spinner /> : null}
					Pokaż starsze
				</Button>
			)}
		</section>
	);
}

function RunDetail({ detail }: { detail: ScraperRunDetail }) {
	const stats = detail.stats;
	return (
		<div className="flex flex-col gap-4 text-xs max-md:w-[calc(100vw-2rem)]">
			<div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
				<Metric label="Odkryte" value={numberText(stats.discovered)} />
				<Metric label="Nowe" value={numberText(stats.inserted)} />
				<Metric label="Zmienione" value={numberText(stats.updated)} />
				<Metric label="Znane" value={numberText(stats.known)} />
				<Metric label="Szczegóły OK" value={numberText(stats.details_ok)} />
				<Metric
					label="Błędy szczegółów"
					value={numberText(stats.details_failed)}
				/>
				<Metric
					label="Zablokowane"
					value={numberText(stats.blocked_requests)}
				/>
				<Metric label="Odłożone" value={numberText(stats.deferred)} />
			</div>
			<div className="grid gap-2 text-muted-foreground sm:grid-cols-2 lg:grid-cols-4">
				<span>
					Worker:{" "}
					<span className="font-mono text-foreground">
						{detail.workerId ?? "—"}
					</span>
				</span>
				<span>
					Regiony:{" "}
					<span className="text-foreground">
						{detail.regionIds.join(", ") || "—"}
					</span>
				</span>
				<span>
					Oferty:{" "}
					<span className="text-foreground">
						{detail.offerTypes.join(", ") || "—"}
					</span>
				</span>
				<span>
					Koniec:{" "}
					<span className="text-foreground">
						{formatDate(detail.finishedAt)}
					</span>
				</span>
			</div>
			{detail.errorSamples.length > 0 && (
				<div>
					<h4 className="mb-2 font-medium">Próbki błędów</h4>
					<ul className="flex flex-col gap-2">
						{detail.errorSamples.map((sample) => (
							<li
								key={`${sample.stage ?? ""}:${sample.kind ?? ""}:${sample.url ?? ""}:${sample.error ?? ""}`}
								className="rounded-md border border-destructive/25 bg-destructive/5 p-2"
							>
								<div className="flex flex-wrap gap-2 text-[10px] uppercase text-destructive">
									<span>{sample.stage ?? "?"}</span>
									<span>{sample.kind ?? "?"}</span>
									{sample.query_key && <span>{sample.query_key}</span>}
								</div>
								<p className="mt-1 whitespace-pre-wrap break-words text-muted-foreground">
									{sample.error ?? "Brak opisu"}
								</p>
								{sample.url && (
									<a
										href={sample.url}
										target="_blank"
										rel="noreferrer"
										className="mt-1 block truncate text-[10px] text-primary hover:underline"
									>
										{sample.url}
									</a>
								)}
							</li>
						))}
					</ul>
				</div>
			)}
			{detail.trace && (
				<div>
					<h4 className="mb-2 font-medium">Traceback</h4>
					<pre className="max-h-80 overflow-auto rounded-md border border-border bg-background/70 p-3 text-[11px] leading-5 whitespace-pre-wrap break-words">
						{detail.trace}
					</pre>
				</div>
			)}
			{detail.error && !detail.trace && (
				<div>
					<h4 className="mb-2 font-medium">Błąd</h4>
					<pre className="max-h-60 overflow-auto rounded-md border border-border bg-background/70 p-3 text-[11px] whitespace-pre-wrap break-words">
						{detail.error}
					</pre>
				</div>
			)}
		</div>
	);
}

function Metric({ label, value }: { label: string; value: string }) {
	return (
		<div className="rounded-md border border-border bg-background/50 px-2 py-1.5">
			<span className="block text-[10px] uppercase tracking-wide text-muted-foreground">
				{label}
			</span>
			<span className="font-mono text-foreground">{value}</span>
		</div>
	);
}
