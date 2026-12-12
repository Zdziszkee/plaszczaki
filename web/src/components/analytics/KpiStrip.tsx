import { ArrowDownRightIcon, ArrowUpRightIcon } from "lucide-react";
import { int, percent, plnM2, signedPercent } from "#/lib/analytics/format";
import type {
	GapPayload,
	MacroPayload,
	OffersPayload,
	RcnPayload,
} from "#/lib/analytics/types";

type Kpi = {
	label: string;
	value: string;
	hint: string;
	delta?: { value: number; invert?: boolean } | null;
};

export default function KpiStrip({
	offers,
	rcn,
	gap,
	macro,
	city,
}: {
	offers: OffersPayload;
	rcn: RcnPayload;
	gap: GapPayload;
	macro: MacroPayload | null;
	city?: string;
}) {
	const latestOffer = offers.histogram.quantiles?.median ?? null;
	const latestOfferCount = offers.histogram.quantiles?.count ?? 0;
	const latestRcn = rcn.monthly.at(-1)?.median ?? null;
	const previousRcn = rcn.monthly.at(-2)?.median ?? null;
	const matchingGap = city
		? gap.rows.find((row) =>
				row.city
					.toLocaleLowerCase("pl")
					.startsWith(city.toLocaleLowerCase("pl")),
			)
		: undefined;
	const krakowGap =
		matchingGap ??
		gap.rows.find((row) => row.city.startsWith("Kraków")) ??
		gap.rows[0] ??
		null;
	const nbp = macro?.referenceRate?.latest ?? null;
	const cpi = macro?.cpi?.latest ?? null;
	const krakowYield =
		macro?.rentYield?.cities.find((city) => city.name.startsWith("Kraków")) ??
		macro?.rentYield?.cities[0] ??
		null;

	const kpis: Kpi[] = [
		{
			label: "Mediana ofert",
			value: plnM2(latestOffer),
			hint: `${int(offers.total)} ofert w filtrach${latestOfferCount < 20 ? " · mało danych" : ""}`,
		},
		{
			label: "Mediana transakcyjna",
			value: plnM2(latestRcn),
			hint: `RCN, ostatni pełny miesiąc · ${rcn.prices === "real" ? "realne" : "nominalne"}`,
			delta:
				latestRcn !== null && previousRcn !== null
					? {
							value:
								Math.round(((latestRcn - previousRcn) / previousRcn) * 1000) /
								10,
						}
					: null,
		},
		{
			label: "Luka ofertowa",
			value: krakowGap ? signedPercent(krakowGap.gapPct) : "—",
			hint: krakowGap
				? `${krakowGap.city}: oferta vs RCN`
				: "brak wspólnych miast",
			delta: krakowGap ? { value: krakowGap.gapPct, invert: true } : null,
		},
		{
			label: "Stopa NBP",
			value: percent(nbp, 2),
			hint:
				macro?.wibor?.latest !== null && macro?.wibor?.latest !== undefined
					? `WIBOR 3M ${percent(macro.wibor.latest, 2)}`
					: macro?.referenceRate?.date
						? `od ${macro.referenceRate.date}`
						: "brak danych",
		},
		{
			label: "Inflacja CPI",
			value: percent(cpi),
			hint: macro?.cpi?.period ? `odczyt ${macro.cpi.period}` : "brak danych",
		},
		{
			label: "Rentowność najmu",
			value: krakowYield ? percent(krakowYield.grossYieldPct) : "—",
			hint: krakowYield ? `${krakowYield.name}, brutto` : "brak danych",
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
					<div className="mt-1 flex items-baseline gap-2">
						<p className="text-xl font-semibold tabular-nums">{kpi.value}</p>
						{kpi.delta ? (
							<span
								className={
									kpi.delta.value >= 0 !== Boolean(kpi.delta.invert)
										? "flex items-center text-xs text-emerald-500"
										: "flex items-center text-xs text-rose-500"
								}
							>
								{kpi.delta.value >= 0 ? (
									<ArrowUpRightIcon className="size-3" />
								) : (
									<ArrowDownRightIcon className="size-3" />
								)}
								{signedPercent(kpi.delta.value)}
							</span>
						) : null}
					</div>
					<p className="mt-0.5 truncate text-xs text-muted-foreground">
						{kpi.hint}
					</p>
				</div>
			))}
		</div>
	);
}
