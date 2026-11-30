import { useRouter } from "@tanstack/react-router";
import {
	ActivityIcon,
	CalendarClockIcon,
	CircleAlertIcon,
	DatabaseIcon,
	HistoryIcon,
	PencilIcon,
	RefreshCwIcon,
	RotateCcwIcon,
	SearchIcon,
	ShieldAlertIcon,
} from "lucide-react";
import { Fragment, useState } from "react";
import SourceHistory from "#/components/admin/SourceHistory";
import SourceScheduleEditor from "#/components/admin/SourceScheduleEditor";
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
import type {
	AdminSourceDto,
	SourceCatalogStatus,
	SourceLaneState,
	SourceLaneStatus,
} from "#/lib/source-admin-types";

const WARSAW_DATE = new Intl.DateTimeFormat("pl-PL", {
	timeZone: "Europe/Warsaw",
	dateStyle: "medium",
	timeStyle: "short",
});

const LANE_STATUS_LABELS: Record<SourceLaneStatus, string> = {
	running: "Działa",
	stale: "Zawieszone",
	due: "Do uruchomienia",
	scheduled: "Zaplanowane",
	error: "Błąd",
	disabled: "Wyłączone",
	unscheduled: "Brak harmonogramu",
};

const CATALOG_STATUS_LABELS: Record<SourceCatalogStatus, string> = {
	planned: "Planowane",
	implemented: "Zaimplementowane",
	blocked: "Zablokowane",
	excluded: "Wykluczone",
	unknown: "Nieznane",
};

type SourceFilter = "all" | "attention" | "due" | "scheduled" | "disabled";

type EditorTarget = {
	sourceId: string;
	mode: string;
	resetting: boolean;
};

type BadgeVariant = "default" | "secondary" | "destructive" | "outline";

const ATTENTION_CODES = new Set([
	"catalog_missing",
	"blocked",
	"schedule_missing",
	"run_failed",
	"run_partial",
	"stale_worker",
]);

function formatDate(value: string | null): string {
	if (!value) return "—";
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? "—" : WARSAW_DATE.format(date);
}

function formatNumber(value: number): string {
	return value.toLocaleString("pl-PL");
}

function sourceStatus(source: AdminSourceDto): SourceLaneStatus {
	if (!source.configEnabled || !source.catalogPresent) return "disabled";
	if (
		source.errors.some(
			(error) =>
				error.code === "run_failed" ||
				error.code === "stale_worker" ||
				error.code === "schedule_missing",
		)
	) {
		return "error";
	}
	const statuses = source.lanes.map((lane) => lane.status);
	if (statuses.includes("running")) return "running";
	if (statuses.includes("stale")) return "stale";
	if (statuses.includes("error")) return "error";
	if (statuses.includes("due")) return "due";
	if (statuses.length === 0) return "unscheduled";
	return "scheduled";
}

function laneBadgeVariant(status: SourceLaneStatus): BadgeVariant {
	switch (status) {
		case "running":
			return "default";
		case "due":
			return "secondary";
		case "error":
		case "stale":
			return "destructive";
		default:
			return "outline";
	}
}

function runStatus(status: string | null): {
	label: string;
	variant: BadgeVariant;
} {
	switch (status) {
		case "ok":
		case "empty":
			return {
				label: status === "empty" ? "Puste" : "Sukces",
				variant: "default",
			};
		case "partial":
			return { label: "Częściowy", variant: "secondary" };
		case "failed":
		case "blocked":
			return {
				label: status === "blocked" ? "Zablokowane" : "Błąd",
				variant: "destructive",
			};
		case "running":
			return { label: "Działa", variant: "default" };
		case "deferred":
			return { label: "Odłożone", variant: "outline" };
		case "interrupted":
			return { label: "Przerwane", variant: "secondary" };
		default:
			return { label: status ?? "Brak", variant: "outline" };
	}
}

function matchesFilter(source: AdminSourceDto, filter: SourceFilter): boolean {
	if (filter === "all") return true;
	const status = sourceStatus(source);
	if (filter === "attention") {
		return source.errors.some((error) => ATTENTION_CODES.has(error.code));
	}
	if (filter === "due") return status === "due";
	if (filter === "scheduled")
		return status === "scheduled" || status === "running";
	return status === "disabled" || status === "unscheduled";
}

function matchesQuery(source: AdminSourceDto, query: string): boolean {
	const needle = query.trim().toLocaleLowerCase("pl");
	if (!needle) return true;
	return [
		source.id,
		source.label,
		source.kind,
		source.adapter ?? "",
		source.catalogStatus,
		source.notes,
		source.blocker,
		source.lastError ?? "",
	]
		.join(" ")
		.toLocaleLowerCase("pl")
		.includes(needle);
}

export default function SourcesAdmin({
	sources,
}: {
	sources: AdminSourceDto[];
}) {
	const router = useRouter();
	const [query, setQuery] = useState("");
	const [filter, setFilter] = useState<SourceFilter>("all");
	const [editor, setEditor] = useState<EditorTarget | null>(null);
	const [historySourceId, setHistorySourceId] = useState<string | null>(null);
	const [refreshing, setRefreshing] = useState(false);
	const [notice, setNotice] = useState<string | null>(null);
	const [error, setError] = useState<string | null>(null);

	const visibleSources = sources.filter(
		(source) => matchesFilter(source, filter) && matchesQuery(source, query),
	);
	const enabledCount = sources.filter(
		(source) => source.configEnabled && source.catalogPresent,
	).length;
	const dueCount = sources.filter((source) =>
		matchesFilter(source, "due"),
	).length;
	const attentionCount = sources.filter((source) =>
		matchesFilter(source, "attention"),
	).length;
	const listingCount = sources.reduce(
		(total, source) => total + source.counts.listings,
		0,
	);

	const refresh = async () => {
		setRefreshing(true);
		setError(null);
		try {
			await router.invalidate({ sync: true });
		} catch {
			setError("Nie udało się odświeżyć danych źródeł.");
		} finally {
			setRefreshing(false);
		}
	};

	const saveEditor = async () => {
		const message = editor?.resetting
			? "Przywrócono konfigurację harmonogramu."
			: "Zapisano harmonogram.";
		setEditor(null);
		setNotice(message);
		setError(null);
		await router.invalidate({ sync: true });
	};

	return (
		<section className="flex flex-col gap-6" aria-labelledby="sources-heading">
			<div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
				<div className="flex flex-col gap-2">
					<p className="font-mono text-[10px] uppercase tracking-[0.2em] text-muted-foreground">
						01 / źródła i harmonogramy
					</p>
					<h2
						id="sources-heading"
						className="text-3xl font-semibold tracking-tight"
					>
						Kondycja scrapera
					</h2>
					<p className="max-w-2xl text-sm leading-6 text-muted-foreground">
						Porównaj źródła, tryby pobierania, świeżość danych i najbliższe
						uruchomienia. Wszystkie godziny są podane w strefie Europe/Warsaw.
					</p>
				</div>
				<div className="flex flex-wrap items-center gap-2">
					<Badge variant="outline" className="font-mono text-[10px]">
						Europe/Warsaw
					</Badge>
					<Button
						type="button"
						variant="outline"
						size="sm"
						onClick={refresh}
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

			<div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
				<SummaryCard
					label="Źródła"
					value={formatNumber(sources.length)}
					detail="cały katalog"
					icon={DatabaseIcon}
				/>
				<SummaryCard
					label="Aktywne"
					value={formatNumber(enabledCount)}
					detail="włączone i obecne"
					icon={ActivityIcon}
				/>
				<SummaryCard
					label="Do uruchomienia"
					value={formatNumber(dueCount)}
					detail="po terminie"
					icon={CalendarClockIcon}
				/>
				<SummaryCard
					label="Wymagają uwagi"
					value={formatNumber(attentionCount)}
					detail="błędy i blokady"
					icon={ShieldAlertIcon}
					alert={attentionCount > 0}
				/>
				<SummaryCard
					label="Ogłoszenia"
					value={formatNumber(listingCount)}
					detail="we wszystkich źródłach"
					icon={DatabaseIcon}
				/>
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

			<Card className="gap-3 border-border/70 bg-card/60 py-4">
				<CardContent className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
					<div className="relative w-full lg:max-w-md">
						<SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
						<Input
							value={query}
							onChange={(event) => setQuery(event.target.value)}
							placeholder="Szukaj po nazwie, ID, adapterze lub błędzie…"
							aria-label="Szukaj źródeł"
							className="pl-9"
						/>
					</div>
					<fieldset className="flex flex-wrap gap-1">
						<legend className="sr-only">Filtr statusu źródła</legend>
						{(
							[
								["all", "Wszystkie"],
								["attention", "Do sprawdzenia"],
								["due", "Do uruchomienia"],
								["scheduled", "Zaplanowane"],
								["disabled", "Wyłączone"],
							] as const
						).map(([value, label]) => (
							<Button
								key={value}
								type="button"
								size="xs"
								variant={filter === value ? "default" : "ghost"}
								aria-pressed={filter === value}
								onClick={() => setFilter(value)}
							>
								{label}
							</Button>
						))}
					</fieldset>
				</CardContent>
			</Card>

			<div className="flex items-center justify-between gap-3 text-xs text-muted-foreground">
				<span>
					Wyświetlono {visibleSources.length} z {sources.length} źródeł
				</span>
				<span className="sm:hidden">Przewiń tabelę w poziomie.</span>
			</div>

			{visibleSources.length === 0 ? (
				<Alert>
					<CircleAlertIcon />
					<AlertDescription>
						Brak źródeł pasujących do wybranego filtra.
					</AlertDescription>
				</Alert>
			) : (
				<div className="overflow-x-auto rounded-xl border border-border bg-card/60">
					<table className="w-full min-w-[1320px] border-collapse text-left text-sm">
						<caption className="sr-only">
							Status, harmonogramy, aktywność i dane źródeł scrapera
						</caption>
						<thead className="bg-muted/50 text-xs text-muted-foreground">
							<tr>
								<th
									scope="col"
									className="sticky left-0 z-10 min-w-52 border-b border-border bg-muted/95 px-4 py-3"
								>
									Źródło / katalog
								</th>
								<th
									scope="col"
									className="min-w-44 border-b border-border px-4 py-3"
								>
									Stan / tryby
								</th>
								<th
									scope="col"
									className="min-w-40 border-b border-border px-4 py-3"
								>
									Harmonogram
								</th>
								<th
									scope="col"
									className="min-w-64 border-b border-border px-4 py-3"
								>
									Ostatnia aktywność
								</th>
								<th
									scope="col"
									className="min-w-44 border-b border-border px-4 py-3"
								>
									Następne / termin
								</th>
								<th
									scope="col"
									className="min-w-36 border-b border-border px-4 py-3"
								>
									Dane
								</th>
								<th
									scope="col"
									className="min-w-56 border-b border-border px-4 py-3"
								>
									Problemy
								</th>
								<th
									scope="col"
									className="min-w-60 border-b border-border px-4 py-3"
								>
									Akcje
								</th>
							</tr>
						</thead>
						<tbody>
							{visibleSources.map((source) => (
								<SourceRows
									key={source.id}
									source={source}
									editor={editor?.sourceId === source.id ? editor : null}
									historyOpen={historySourceId === source.id}
									onEdit={(mode) => {
										setHistorySourceId(null);
										setEditor({ sourceId: source.id, mode, resetting: false });
									}}
									onReset={(mode) => {
										setHistorySourceId(null);
										setEditor({ sourceId: source.id, mode, resetting: true });
									}}
									onToggleHistory={() =>
										setHistorySourceId((current) =>
											current === source.id ? null : source.id,
										)
									}
									onCancelEditor={() => setEditor(null)}
									onSaved={saveEditor}
								/>
							))}
						</tbody>
					</table>
				</div>
			)}
		</section>
	);
}

function SourceRows({
	source,
	editor,
	historyOpen,
	onEdit,
	onReset,
	onToggleHistory,
	onCancelEditor,
	onSaved,
}: {
	source: AdminSourceDto;
	editor: EditorTarget | null;
	historyOpen: boolean;
	onEdit: (mode: string) => void;
	onReset: (mode: string) => void;
	onToggleHistory: () => void;
	onCancelEditor: () => void;
	onSaved: () => Promise<void>;
}) {
	const status = sourceStatus(source);
	const attempt = runStatus(source.lastStatus);
	const editedLane = editor
		? source.lanes.find((lane) => lane.mode === editor.mode)
		: null;
	const errorSummary = source.lastError ?? source.errors[0]?.message ?? null;

	return (
		<Fragment>
			<tr className="align-top">
				<th
					scope="row"
					className="sticky left-0 z-10 border-b border-border bg-card px-4 py-4 text-left font-normal"
				>
					<div className="flex flex-col gap-1.5">
						<div className="flex flex-wrap items-center gap-2">
							<a
								href={source.homepageUrl}
								target="_blank"
								rel="noreferrer"
								className="font-semibold hover:underline"
							>
								{source.label}
							</a>
							<Badge variant="outline" className="font-mono text-[10px]">
								{source.id}
							</Badge>
						</div>
						<div className="flex flex-wrap gap-1">
							<Badge variant="secondary" className="text-[10px]">
								{CATALOG_STATUS_LABELS[source.catalogStatus]}
							</Badge>
							<Badge variant="outline" className="text-[10px]">
								tier {source.tier}
							</Badge>
							<Badge variant="outline" className="text-[10px]">
								{source.kind}
							</Badge>
						</div>
						<span className="text-xs text-muted-foreground">
							{source.adapter ?? "brak adaptera"}
						</span>
					</div>
				</th>
				<td className="border-b border-border px-4 py-4">
					<div className="flex flex-col gap-2">
						<div className="flex flex-wrap gap-1">
							<Badge variant={source.configEnabled ? "default" : "secondary"}>
								{source.configEnabled ? "Włączone" : "Wyłączone"}
							</Badge>
							<Badge variant={laneBadgeVariant(status)}>
								{LANE_STATUS_LABELS[status]}
							</Badge>
						</div>
						<div className="flex flex-col gap-1">
							{source.lanes.length === 0 ? (
								<span className="text-xs text-muted-foreground">
									Brak trybów
								</span>
							) : (
								source.lanes.map((lane) => (
									<span
										key={lane.key}
										className="flex flex-wrap items-center gap-1 text-xs"
									>
										<span
											className="max-w-44 truncate font-mono text-[10px]"
											title={lane.mode}
										>
											{lane.mode}
										</span>
										<Badge
											variant={laneBadgeVariant(lane.status)}
											className="text-[10px]"
										>
											{LANE_STATUS_LABELS[lane.status]}
										</Badge>
									</span>
								))
							)}
						</div>
					</div>
				</td>
				<td className="border-b border-border px-4 py-4 text-xs">
					<div className="flex flex-col gap-1 text-muted-foreground">
						<span>
							Konfiguracja:{" "}
							<span className="font-mono text-foreground">
								{source.configPeriodMinutes} min
							</span>
						</span>
						<span>
							Efektywny:{" "}
							<span className="font-mono text-foreground">
								{source.effectivePeriodMinutes} min
							</span>
						</span>
						{source.periodMinutesOverride !== null && (
							<Badge variant="secondary" className="mt-1 w-fit text-[10px]">
								nadpisany okres
							</Badge>
						)}
						<span>
							Wersja:{" "}
							<span className="font-mono text-foreground">
								{source.scheduleVersion}
							</span>
						</span>
					</div>
				</td>
				<td className="border-b border-border px-4 py-4 text-xs">
					<div className="flex flex-col gap-1.5 text-muted-foreground">
						<span>
							Ostatnia próba:{" "}
							<span className="text-foreground">
								{formatDate(source.lastAttemptAt)}
							</span>
						</span>
						<span className="flex items-center gap-1">
							Status:{" "}
							<Badge variant={attempt.variant} className="text-[10px]">
								{attempt.label}
							</Badge>
						</span>
						<span>
							Czysty sukces:{" "}
							<span className="text-foreground">
								{formatDate(source.lastSuccessAt)}
							</span>
						</span>
						<span>
							Ostatni zapis:{" "}
							<span className="text-foreground">
								{formatDate(source.lastChangeAt)}
							</span>
						</span>
						<span>
							Zakończenie:{" "}
							<span className="text-foreground">
								{formatDate(source.lastFinishedAt)}
							</span>
						</span>
					</div>
				</td>
				<td className="border-b border-border px-4 py-4 text-xs">
					<div className="flex flex-col gap-1.5">
						<Badge variant={laneBadgeVariant(status)} className="w-fit">
							{LANE_STATUS_LABELS[status]}
						</Badge>
						<span className="text-muted-foreground">Najbliżej:</span>
						<time
							dateTime={source.aggregateNextRunAt ?? undefined}
							className="text-foreground"
						>
							{formatDate(source.aggregateNextRunAt)}
						</time>
						{source.nextRunAtOverride && (
							<Badge variant="outline" className="w-fit text-[10px]">
								ręczny termin
							</Badge>
						)}
					</div>
				</td>
				<td className="border-b border-border px-4 py-4 text-xs">
					<div className="flex flex-col gap-1 text-muted-foreground">
						<span>
							Ogłoszenia:{" "}
							<span className="font-mono text-foreground">
								{formatNumber(source.counts.listings)}
							</span>
						</span>
						<span>
							Geokodowane:{" "}
							<span className="font-mono text-foreground">
								{formatNumber(source.counts.geocoded)}
							</span>
						</span>
						<span>
							Sygnały:{" "}
							<span className="font-mono text-foreground">
								{formatNumber(source.counts.signals)}
							</span>
						</span>
					</div>
				</td>
				<td className="border-b border-border px-4 py-4 text-xs">
					{errorSummary || source.errors.length > 0 ? (
						<div className="flex flex-col gap-2">
							<p className="line-clamp-3 whitespace-pre-wrap break-words text-destructive">
								{errorSummary}
							</p>
							<Collapsible>
								<CollapsibleTrigger asChild>
									<Button
										type="button"
										variant="link"
										size="xs"
										className="w-fit px-0"
									>
										Szczegóły błędów
									</Button>
								</CollapsibleTrigger>
								<CollapsibleContent>
									<div className="mt-2 flex flex-col gap-2">
										{source.errors.map((item) => (
											<div
												key={`${item.code}:${item.message}`}
												className="rounded-md border border-destructive/25 bg-destructive/5 p-2"
											>
												<span className="font-mono text-[10px] uppercase text-destructive">
													{item.code}
												</span>
												<p className="mt-1 whitespace-pre-wrap break-words text-muted-foreground">
													{item.message}
												</p>
												{item.at && (
													<p className="mt-1 text-[10px] text-muted-foreground">
														{formatDate(item.at)}
													</p>
												)}
											</div>
										))}
										{source.lastError && (
											<div>
												<h4 className="font-medium">
													Pełny błąd ostatniego uruchomienia
												</h4>
												<pre className="mt-1 max-h-48 overflow-auto rounded-md border border-border bg-muted/40 p-2 text-[11px] whitespace-pre-wrap break-words">
													{source.lastError}
												</pre>
											</div>
										)}
									</div>
								</CollapsibleContent>
							</Collapsible>
						</div>
					) : (
						<span className="text-muted-foreground">Brak problemów</span>
					)}
				</td>
				<td className="border-b border-border px-4 py-4">
					<div className="flex flex-col gap-2">
						<Button
							type="button"
							variant="outline"
							size="xs"
							className="w-fit"
							aria-expanded={historyOpen}
							onClick={onToggleHistory}
						>
							<HistoryIcon data-icon="inline-start" />
							{historyOpen ? "Ukryj historię" : "Historia"}
						</Button>
						{source.lanes.map((lane) => (
							<LaneActions
								key={lane.key}
								lane={lane}
								onEdit={() => onEdit(lane.mode)}
								onReset={() => onReset(lane.mode)}
							/>
						))}
					</div>
				</td>
			</tr>
			{editor && editedLane && (
				<tr>
					<td
						colSpan={8}
						className="border-b border-border bg-muted/10 px-4 py-4"
					>
						<SourceScheduleEditor
							key={`${editor.mode}:${editor.resetting}:${source.scheduleVersion}`}
							sourceId={source.id}
							mode={editor.mode}
							scheduleVersion={source.scheduleVersion}
							configPeriodMinutes={source.configPeriodMinutes}
							effectivePeriodMinutes={source.effectivePeriodMinutes}
							periodMinutesOverride={source.periodMinutesOverride}
							nextRunAtOverride={source.nextRunAtOverride}
							resetting={editor.resetting}
							onSaved={onSaved}
							onCancelled={onCancelEditor}
						/>
					</td>
				</tr>
			)}
			{historyOpen && (
				<tr>
					<td
						colSpan={8}
						className="border-b border-border bg-muted/10 px-4 py-4"
					>
						<SourceHistory sourceId={source.id} sourceLabel={source.label} />
					</td>
				</tr>
			)}
		</Fragment>
	);
}

function LaneActions({
	lane,
	onEdit,
	onReset,
}: {
	lane: SourceLaneState;
	onEdit: () => void;
	onReset: () => void;
}) {
	return (
		<div className="flex flex-wrap items-center gap-1">
			<span
				className="max-w-32 truncate font-mono text-[10px] text-muted-foreground"
				title={lane.mode}
			>
				{lane.mode}
			</span>
			<Button
				type="button"
				variant="outline"
				size="icon-xs"
				onClick={onEdit}
				aria-label={`Edytuj harmonogram trybu ${lane.mode}`}
				title="Edytuj"
			>
				<PencilIcon />
			</Button>
			<Button
				type="button"
				variant="ghost"
				size="icon-xs"
				onClick={onReset}
				aria-label={`Przywróć harmonogram trybu ${lane.mode}`}
				title="Przywróć"
			>
				<RotateCcwIcon />
			</Button>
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
