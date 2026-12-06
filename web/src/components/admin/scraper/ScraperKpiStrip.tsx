import type { ScraperMonitorSummary } from "#/lib/scraper-monitor-types";
import { formatNumber } from "./utils";

export default function ScraperKpiStrip({
	summary,
}: {
	summary: ScraperMonitorSummary;
}) {
	const kpis = [
		{ label: "Źródła", value: summary.sources, hint: "w katalogu" },
		{ label: "Aktywne", value: summary.active, hint: "z adapterem" },
		{
			label: "Do uruchomienia",
			value: summary.due,
			hint: "termin minął",
		},
		{ label: "W toku", value: summary.running, hint: "aktualnie działa" },
		{
			label: "Błędy",
			value: summary.errors,
			hint: "ostatni przebieg",
			destructive: true,
		},
		{
			label: "Wstrzymane",
			value: summary.paused,
			hint: "przez administratora",
		},
	];

	return (
		<div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
			{kpis.map((kpi) => (
				<div
					key={kpi.label}
					className="rounded-xl border bg-card px-4 py-3 shadow-sm"
				>
					<p className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
						{kpi.label}
					</p>
					<p
						className={
							kpi.destructive && kpi.value > 0
								? "mt-1 text-xl font-semibold text-destructive tabular-nums"
								: "mt-1 text-xl font-semibold tabular-nums"
						}
					>
						{formatNumber(kpi.value)}
					</p>
					<p className="mt-0.5 truncate text-xs text-muted-foreground">
						{kpi.hint}
					</p>
				</div>
			))}
		</div>
	);
}
