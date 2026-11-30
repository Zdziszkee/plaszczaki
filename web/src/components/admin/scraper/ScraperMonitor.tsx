import { useRouter } from "@tanstack/react-router";
import { useServerFn } from "@tanstack/react-start";
import {
	ActivityIcon,
	CalendarClockIcon,
	CircleAlertIcon,
	DatabaseIcon,
	PauseCircleIcon,
	PlayIcon,
	RefreshCwIcon,
	SearchIcon,
	ShieldAlertIcon,
	TimerIcon,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import RunLog from "#/components/admin/scraper/RunLog";
import { NativeSelect } from "#/components/alerts/native-select";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import {
	Collapsible,
	CollapsibleContent,
	CollapsibleTrigger,
} from "#/components/ui/collapsible";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import {
	pauseSource,
	resumeSource,
	runSourceNow,
	updateSourceRecrawl,
} from "#/lib/scraper-monitor.functions";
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

type Filter = "all" | "attention" | "due" | "paused" | "running" | "disabled";

function formatDate(value: string | null): string {
	if (!value) return "—";
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : WARSAW_DATE.format(date);
}

function formatRelative(value: string | null): string {
	if (!value) return "—";
	const target = new Date(value).getTime();
	if (Number.isNaN(target)) return "—";
	const diff = target - Date.now();
	const minutes = Math.round(Math.abs(diff) / 60_000);
	const text =
		minutes < 1
			? "teraz"
			: minutes < 60
				? `${minutes} min`
				: minutes < 1440
					? `${Math.round(minutes / 60)} h`
					: `${Math.round(minutes / 1440)} dni`;
	return diff >= 0 ? `za ${text}` : `${text} po terminie`;
}

function formatNumber(value: number): string {
	return value.toLocaleString("pl-PL");
}

function matchesFilter(source: ScraperSourceMonitor, filter: Filter): boolean {
	if (filter === "all") return true;
	if (filter === "attention")
		return (
			source.status !== "disabled" &&
			(source.status === "error" ||
				source.status === "stale" ||
				source.problems.length > 0)
		);
	if (filter === "due")
		return (
			source.status !== "paused" &&
			source.effectiveNextRunAt !== null &&
			new Date(source.effectiveNextRunAt).getTime() <= Date.now()
		);
	if (filter === "paused") return source.status === "paused";
	if (filter === "running")
		return source.status === "running" || source.status === "stale";
	return source.status === "disabled";
}

function matchesQuery(source: ScraperSourceMonitor, query: string): boolean {
	const needle = query.trim().toLocaleLowerCase("pl");
	if (!needle) return true;
	return [
		source.id,
		source.label,
		source.adapter ?? "",
		source.kind,
		source.status,
		source.lastError ?? "",
		source.lastTrace ?? "",
		source.blocker,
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
	const [filter, setFilter] = useState<Filter>("all");
	const [notice, setNotice] = useState<string | null>(null);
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
	const sourceOptions = useMemo(
		() =>
			monitor.sources.map((source) => ({
				id: source.id,
				label: source.label,
			})),
		[monitor.sources],
	);

	const changed = async (message: string) => {
		setNotice(message);
		setError(null);
		await refresh();
	};

	return (
		<section className="flex flex-col gap-6" aria-labelledby="scraper-heading">
			<div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
				<div className="flex flex-col gap-2">
					<p className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
						01 / przebieg scrapowania
					</p>
					<h2
						id="scraper-heading"
						className="text-2xl font-semibold tracking-tight sm:text-3xl"
					>
						Monitor scrapera
					</h2>
					<p className="max-w-2xl text-sm leading-6 text-muted-foreground">
						Jeden interwał odświeżania na źródło, kolejka następnych uruchomień,
						stan workerów oraz pełna historia prób z tracebackami. Czasy w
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

			{notice && (
				<Alert
					role="status"
					className="border-emerald-500/30 bg-emerald-500/5 text-emerald-700 dark:text-emerald-300"
				>
					<AlertDescription>{notice}</AlertDescription>
				</Alert>
			)}
			{error && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertDescription>{error}</AlertDescription>
				</Alert>
			)}

			<div className="grid grid-cols-2 gap-3 sm:grid-cols-2 xl:grid-cols-6">
				<SummaryCard
					label="Źródła"
					value={formatNumber(monitor.summary.sources)}
					detail={`${formatNumber(monitor.summary.enabled)} aktywnych`}
					icon={DatabaseIcon}
				/>
				<SummaryCard
					label="Do uruchomienia"
					value={formatNumber(monitor.summary.due)}
					detail="po terminie"
					icon={CalendarClockIcon}
					alert={monitor.summary.due > 0}
				/>
				<SummaryCard
					label="Wstrzymane"
					value={formatNumber(monitor.summary.paused)}
					detail="ręczny cooldown"
					icon={PauseCircleIcon}
				/>
				<SummaryCard
					label="W toku"
					value={formatNumber(monitor.summary.running)}
					detail={`${formatNumber(monitor.summary.stale)} zawieszonych`}
					icon={ActivityIcon}
					alert={monitor.summary.stale > 0}
				/>
				<SummaryCard
					label="Błędy 24 h"
					value={formatNumber(monitor.summary.failed24h)}
					detail="nieudane próby"
					icon={ShieldAlertIcon}
					alert={monitor.summary.failed24h > 0}
				/>
				<SummaryCard
					label="Zapisane 24 h"
					value={formatNumber(monitor.summary.inserted24h)}
					detail={`${formatNumber(monitor.summary.updated24h)} zmienionych`}
					icon={CircleAlertIcon}
				/>
			</div>

			<WorkerStrip workers={monitor.workers} />

			<section
				className="flex flex-col gap-3"
				aria-labelledby="upcoming-heading"
			>
				<div className="flex flex-wrap items-end justify-between gap-2">
					<div>
						<p className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
							02 / kolejka
						</p>
						<h3 id="upcoming-heading" className="text-xl font-semibold">
							Następne uruchomienia
						</h3>
					</div>
					<span className="text-xs text-muted-foreground">
						Timer sprawdza kolejkę co 5 minut.
					</span>
				</div>
				{monitor.upcoming.length === 0 ? (
					<p className="rounded-lg border border-dashed border-border px-4 py-6 text-center text-sm text-muted-foreground">
						Brak zaplanowanych źródeł.
					</p>
				) : (
					<div className="overflow-x-auto rounded-xl border border-border bg-card/60">
						<table className="w-full min-w-[720px] border-collapse text-left text-sm">
							<thead className="bg-muted/50 text-xs text-muted-foreground">
								<tr>
									<th scope="col" className="border-b border-border px-4 py-2">
										Źródło
									</th>
									<th scope="col" className="border-b border-border px-4 py-2">
										Interwał
									</th>
									<th scope="col" className="border-b border-border px-4 py-2">
										Następne
									</th>
									<th scope="col" className="border-b border-border px-4 py-2">
										Status
									</th>
								</tr>
							</thead>
							<tbody>
								{monitor.upcoming.map((source) => (
									<tr key={source.id}>
										<td className="border-b border-border px-4 py-2">
											<span className="font-medium">{source.label}</span>
											<span className="ml-2 font-mono text-[10px] text-muted-foreground">
												{source.id}
											</span>
										</td>
										<td className="border-b border-border px-4 py-2 font-mono text-xs">
											{source.recrawlMinutes} min
										</td>
										<td className="border-b border-border px-4 py-2 text-xs">
											<time dateTime={source.effectiveNextRunAt ?? undefined}>
												{formatDate(source.effectiveNextRunAt)}
											</time>
											<span className="ml-2 text-muted-foreground">
												{formatRelative(source.effectiveNextRunAt)}
											</span>
										</td>
										<td className="border-b border-border px-4 py-2">
											<Badge variant={STATUS_VARIANTS[source.status]}>
												{STATUS_LABELS[source.status]}
											</Badge>
										</td>
									</tr>
								))}
							</tbody>
						</table>
					</div>
				)}
			</section>

			<section
				className="flex flex-col gap-4"
				aria-labelledby="sources-heading"
			>
				<div className="flex flex-wrap items-end justify-between gap-3">
					<div>
						<p className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
							03 / źródła
						</p>
						<h3 id="sources-heading" className="text-xl font-semibold">
							Kondycja źródeł
						</h3>
					</div>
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
							aria-label="Filtr kondycji źródeł"
							value={filter}
							onChange={(event) => setFilter(event.target.value as Filter)}
							className="w-full sm:w-44"
						>
							<option value="all">Wszystkie</option>
							<option value="attention">Wymagają uwagi</option>
							<option value="due">Do uruchomienia</option>
							<option value="paused">Wstrzymane</option>
							<option value="running">W toku</option>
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
							Przesuń tabelę w poziomie, aby zobaczyć akcje.
						</p>
						<div className="relative overflow-x-auto rounded-xl border border-border bg-card/60">
							<table className="w-full min-w-[1180px] border-collapse text-left text-sm max-md:min-w-[760px]">
								<caption className="sr-only">
									Interwał, następne uruchomienie, status i sterowanie źródłami
								</caption>
								<thead className="bg-muted/50 text-xs text-muted-foreground">
									<tr>
										<th
											scope="col"
											className="border-b border-border px-3 py-2 max-md:sticky max-md:left-0 max-md:z-20 max-md:bg-card"
										>
											Źródło
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Status
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Następne
										</th>
										<th
											scope="col"
											className="hidden border-b border-border px-3 py-2 md:table-cell"
										>
											Ostatnia próba
										</th>
										<th
											scope="col"
											className="hidden border-b border-border px-3 py-2 md:table-cell"
										>
											24 h
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Interwał / cooldown
										</th>
										<th
											scope="col"
											className="border-b border-border px-3 py-2"
										>
											Problemy
										</th>
									</tr>
								</thead>
								<tbody>
									{visibleSources.map((source) => (
										<SourceRow
											key={`${source.id}:${source.version}`}
											source={source}
											onChanged={changed}
										/>
									))}
								</tbody>
							</table>
						</div>
					</>
				)}
			</section>

			<RunLog
				initialRuns={monitor.runs}
				sources={sourceOptions}
				refreshToken={0}
			/>
		</section>
	);
}

function SourceRow({
	source,
	onChanged,
}: {
	source: ScraperSourceMonitor;
	onChanged: (message: string) => Promise<void>;
}) {
	const updateRecrawl = useServerFn(updateSourceRecrawl);
	const pause = useServerFn(pauseSource);
	const resume = useServerFn(resumeSource);
	const runNow = useServerFn(runSourceNow);
	const [recrawl, setRecrawl] = useState(String(source.recrawlMinutes));
	const [pauseMinutes, setPauseMinutes] = useState(60);
	const [busy, setBusy] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);
	const [open, setOpen] = useState(false);
	const reason = "Zmiana z panelu przebiegu scrapera";

	const act = async (
		action: string,
		run: () => Promise<unknown>,
		message: string,
	) => {
		setBusy(action);
		setError(null);
		try {
			await run();
			await onChanged(message);
		} catch (cause) {
			setError(
				cause instanceof Error ? cause.message : "Nie udało się wykonać akcji.",
			);
		} finally {
			setBusy(null);
		}
	};

	const saveRecrawl = () => {
		const value = Number(recrawl);
		if (!Number.isInteger(value) || value < 1) {
			setError("Interwał musi być liczbą całkowitą większą od zera.");
			return;
		}
		void act(
			"recrawl",
			() =>
				updateRecrawl({
					data: {
						sourceId: source.id,
						recrawlMinutes: value,
						expectedVersion: source.version,
						reason,
					},
				}),
			`Zmieniono interwał ${source.label}.`,
		);
	};

	const pauseFor = () => {
		const until = new Date(Date.now() + pauseMinutes * 60_000).toISOString();
		void act(
			"pause",
			() =>
				pause({
					data: {
						sourceId: source.id,
						until,
						expectedVersion: source.version,
						reason,
					},
				}),
			`Wstrzymano ${source.label} na ${pauseMinutes} min.`,
		);
	};

	const resumeNow = () => {
		void act(
			"resume",
			() =>
				resume({
					data: {
						sourceId: source.id,
						expectedVersion: source.version,
						reason,
					},
				}),
			`Wznowiono ${source.label}.`,
		);
	};

	const runNowNow = () => {
		void act(
			"run",
			() =>
				runNow({
					data: {
						sourceId: source.id,
						expectedVersion: source.version,
						reason,
					},
				}),
			`Zaplanowano ${source.label} na najbliższy cykl.`,
		);
	};

	return (
		<>
			<tr className="align-top">
				<td className="border-b border-border px-3 py-3 max-md:sticky max-md:left-0 max-md:z-10 max-md:bg-card">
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
							{source.kind} · tier {source.tier}
						</span>
					</div>
				</td>
				<td className="border-b border-border px-3 py-3">
					<div className="flex flex-col gap-1">
						<Badge variant={STATUS_VARIANTS[source.status]}>
							{STATUS_LABELS[source.status]}
						</Badge>
						{source.pausedUntil && (
							<span className="text-[10px] text-muted-foreground">
								do {formatDate(source.pausedUntil)}
							</span>
						)}
					</div>
				</td>
				<td className="border-b border-border px-3 py-3 text-xs">
					<time dateTime={source.effectiveNextRunAt ?? undefined}>
						{formatDate(source.effectiveNextRunAt)}
					</time>
					<span className="block text-muted-foreground">
						{formatRelative(source.effectiveNextRunAt)}
					</span>
				</td>
				<td className="hidden border-b border-border px-3 py-3 text-xs md:table-cell">
					<span>{formatDate(source.lastRunAt)}</span>
					<span className="block text-muted-foreground">
						{source.lastStatus ?? "brak"} · {source.consecutiveFailures} bł.
					</span>
				</td>
				<td className="hidden border-b border-border px-3 py-3 text-xs md:table-cell">
					<span>
						próby: <span className="font-mono">{source.aggregate.runs}</span>
					</span>
					<span className="block text-muted-foreground">
						+{source.aggregate.inserted} / ~{source.aggregate.updated}
					</span>
					<span className="block text-muted-foreground">
						błędy: {source.aggregate.failed + source.aggregate.blocked}
					</span>
				</td>
				<td className="border-b border-border px-3 py-3">
					{source.hasState ? (
						<div className="flex flex-col gap-2">
							<div className="flex items-center gap-1">
								<Input
									type="number"
									min={1}
									max={525_600}
									value={recrawl}
									onChange={(event) => setRecrawl(event.target.value)}
									aria-label={`Interwał odświeżania ${source.label}`}
									className="h-9 w-20"
								/>
								<span className="text-xs text-muted-foreground">min</span>
								<Button
									type="button"
									size="xs"
									variant="outline"
									onClick={saveRecrawl}
									disabled={busy !== null}
								>
									{busy === "recrawl" ? <Spinner /> : "Zapisz"}
								</Button>
							</div>
							<div className="flex flex-wrap items-center gap-1">
								<NativeSelect
									aria-label={`Czas wstrzymania ${source.label}`}
									value={pauseMinutes}
									onChange={(event) =>
										setPauseMinutes(Number(event.target.value))
									}
									className="h-9 w-24"
								>
									<option value={15}>15 min</option>
									<option value={60}>1 h</option>
									<option value={360}>6 h</option>
									<option value={1440}>24 h</option>
								</NativeSelect>
								<Button
									type="button"
									size="xs"
									variant="secondary"
									onClick={pauseFor}
									disabled={busy !== null}
								>
									{busy === "pause" ? <Spinner /> : "Wstrzymaj"}
								</Button>
								{source.pausedUntil && (
									<Button
										type="button"
										size="xs"
										variant="outline"
										onClick={resumeNow}
										disabled={busy !== null}
									>
										{busy === "resume" ? <Spinner /> : "Wznów"}
									</Button>
								)}
								<Button
									type="button"
									size="xs"
									variant="outline"
									onClick={runNowNow}
									disabled={busy !== null}
								>
									{busy === "run" ? (
										<Spinner />
									) : (
										<PlayIcon data-icon="inline-start" />
									)}
									Teraz
								</Button>
							</div>
							{error && <p className="text-[10px] text-destructive">{error}</p>}
						</div>
					) : (
						<span className="text-xs text-muted-foreground">
							Brak harmonogramu — źródło nie jest aktywne.
						</span>
					)}
				</td>
				<td className="border-b border-border px-3 py-3 text-xs">
					{source.problems.length === 0 && !source.lastTrace ? (
						<span className="text-muted-foreground">Brak problemów</span>
					) : (
						<Collapsible open={open} onOpenChange={setOpen}>
							<CollapsibleTrigger asChild>
								<Button
									type="button"
									variant="link"
									size="xs"
									className="h-auto px-0 text-left"
								>
									{source.problems.length > 0
										? `${source.problems.length} problem(ów)`
										: "Traceback"}
								</Button>
							</CollapsibleTrigger>
							<CollapsibleContent>
								{source.problems.length > 0 && (
									<ul className="mt-1 flex list-disc flex-col gap-1 pl-4 text-destructive">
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
								{source.notes && source.catalogStatus !== "implemented" && (
									<p className="mt-2 text-[10px] text-muted-foreground">
										<span className="font-medium">Notatka:</span> {source.notes}
									</p>
								)}
								{source.lastTrace && (
									<details open className="mt-2">
										<summary className="cursor-pointer text-[10px] uppercase tracking-wide text-muted-foreground">
											Traceback
										</summary>
										<pre className="mt-1 max-h-72 overflow-auto rounded-md border border-destructive/40 bg-background/60 p-2 text-[10px] whitespace-pre-wrap break-words text-destructive">
											{source.lastTrace}
										</pre>
									</details>
								)}
							</CollapsibleContent>
						</Collapsible>
					)}
				</td>
			</tr>
			{source.lanes.length > 0 && (
				<tr>
					<td
						colSpan={7}
						className="border-b border-border bg-muted/10 px-3 py-2"
					>
						<div className="flex flex-wrap gap-2 text-[10px] text-muted-foreground">
							{source.lanes.map((lane) => (
								<span
									key={lane.mode}
									className="rounded border border-border px-1.5 py-0.5 font-mono"
								>
									{lane.mode}: {lane.lastStatus ?? "—"}
								</span>
							))}
						</div>
						{source.lanes
							.filter((lane) => lane.lastTrace)
							.map((lane) => (
								<details key={`${lane.mode}:trace`} className="mt-2">
									<summary className="cursor-pointer font-mono text-[10px] text-destructive">
										{lane.mode} traceback
									</summary>
									<pre className="mt-1 max-h-72 overflow-auto rounded-md border border-destructive/40 bg-background/60 p-2 text-[10px] whitespace-pre-wrap break-words text-destructive">
										{lane.lastTrace}
									</pre>
								</details>
							))}
					</td>
				</tr>
			)}
		</>
	);
}

function WorkerStrip({ workers }: { workers: ScraperMonitorDto["workers"] }) {
	if (workers.length === 0) {
		return (
			<Alert>
				<TimerIcon />
				<AlertDescription>
					Brak zapisanego cyklu scrapera. Pierwszy przebieg utworzy wpis
					workera.
				</AlertDescription>
			</Alert>
		);
	}
	return (
		<div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
			{workers.map((worker) => (
				<Card
					key={worker.kind}
					className="gap-2 border-border/70 bg-card/60 py-4"
				>
					<CardHeader className="gap-1 px-4">
						<div className="flex items-center justify-between gap-2">
							<CardTitle className="font-mono text-xs uppercase tracking-wide text-muted-foreground">
								{worker.kind}
							</CardTitle>
							<Badge
								variant={
									worker.stale
										? "destructive"
										: worker.status === "failed"
											? "destructive"
											: "outline"
								}
							>
								{worker.stale ? "brak sygnału" : worker.status}
							</Badge>
						</div>
						<CardDescription className="text-[10px]">
							{worker.hostname ?? "—"} · {formatDate(worker.finishedAt)}
						</CardDescription>
					</CardHeader>
					<CardContent className="px-4 text-[10px] text-muted-foreground">
						<span>heartbeat: {formatDate(worker.heartbeatAt)}</span>
					</CardContent>
				</Card>
			))}
		</div>
	);
}

function SummaryCard({
	label,
	value,
	detail,
	icon: Icon,
	alert = false,
}: {
	label: string;
	value: string;
	detail: string;
	icon: typeof DatabaseIcon;
	alert?: boolean;
}) {
	return (
		<Card className="gap-2 border-border/70 bg-card/60 py-4">
			<CardHeader className="gap-1 px-4">
				<div className="flex items-center justify-between gap-2">
					<CardTitle className="text-xs font-medium text-muted-foreground">
						{label}
					</CardTitle>
					<Icon
						className={
							alert ? "size-4 text-destructive" : "size-4 text-muted-foreground"
						}
					/>
				</div>
				<CardDescription>{detail}</CardDescription>
			</CardHeader>
			<CardContent className="px-4">
				<p
					className={`text-2xl font-semibold tracking-tight ${alert ? "text-destructive" : "text-foreground"}`}
				>
					{value}
				</p>
			</CardContent>
		</Card>
	);
}
