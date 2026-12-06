import { useRouter } from "@tanstack/react-router";
import { CircleAlertIcon, RefreshCwIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Spinner } from "#/components/ui/spinner";
import type { ScraperMonitorDto } from "#/lib/scraper-monitor-types";
import ScraperFilters from "./ScraperFilters";
import ScraperKpiStrip from "./ScraperKpiStrip";
import SourceCard from "./SourceCard";
import {
	type Filter,
	formatDate,
	formatNumber,
	matchesFilter,
	matchesQuery,
	sumRunTotals,
} from "./utils";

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
	const totals = sumRunTotals(visibleSources);

	return (
		<section className="flex flex-col gap-6" aria-labelledby="scraper-heading">
			<header className="flex flex-col gap-4">
				<div className="flex flex-wrap items-center gap-2">
					<Badge variant="outline">Scraper</Badge>
					<Badge variant="secondary">Panel administracyjny</Badge>
					<span className="font-mono text-[10px] tracking-[0.12em] text-muted-foreground uppercase">
						wygenerowano {formatDate(monitor.generatedAt)}
					</span>
				</div>
				<div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
					<div className="flex flex-col gap-2">
						<h1
							id="scraper-heading"
							className="text-2xl font-semibold tracking-tight sm:text-3xl"
						>
							Monitor źródeł
						</h1>
						<p className="max-w-2xl text-sm leading-6 text-muted-foreground">
							Kondycja scrapera, ostatnie przebiegi i błędy z próbkami URL-i.
							Czasy w strefie Europe/Warsaw.
						</p>
					</div>
					<div className="flex flex-wrap items-center gap-2">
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
			</header>

			{error && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertDescription>{error}</AlertDescription>
				</Alert>
			)}

			<ScraperKpiStrip summary={monitor.summary} />

			<p className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[10px] text-muted-foreground">
				<span className="tracking-wide uppercase">
					ostatnie przebiegi widocznych źródeł:
				</span>
				<span className="text-emerald-600 dark:text-emerald-400">
					dodane +{formatNumber(totals.inserted)}
				</span>
				<span>zmienione {formatNumber(totals.updated)}</span>
				<span>wykryte {formatNumber(totals.discovered)}</span>
				<span className={totals.errors > 0 ? "text-destructive" : undefined}>
					błędy {formatNumber(totals.errors)}
				</span>
			</p>

			<ScraperFilters
				query={query}
				onQueryChange={setQuery}
				filter={filter}
				onFilterChange={setFilter}
				onReset={() => {
					setQuery("");
					setFilter("active");
				}}
				visible={visibleSources.length}
				total={monitor.sources.length}
			/>

			<section
				className="flex flex-col gap-4"
				aria-labelledby="sources-heading"
			>
				<div className="flex flex-col gap-1">
					<p className="font-mono text-[10px] tracking-[0.2em] text-muted-foreground uppercase">
						01 / źródła
					</p>
					<h2
						id="sources-heading"
						className="text-xl font-semibold tracking-tight"
					>
						Kondycja źródeł
					</h2>
				</div>

				{visibleSources.length === 0 ? (
					<Alert>
						<CircleAlertIcon />
						<AlertDescription>
							Brak źródeł pasujących do filtra.
						</AlertDescription>
					</Alert>
				) : (
					<div className="grid gap-4 xl:grid-cols-2">
						{visibleSources.map((source) => (
							<SourceCard key={source.id} source={source} />
						))}
					</div>
				)}
			</section>
		</section>
	);
}
