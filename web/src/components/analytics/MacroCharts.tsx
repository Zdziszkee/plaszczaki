import { barX, defineChart, lineY, ruleY } from "@tanstack/charts";
import { Chart } from "@tanstack/charts/react";
import { scaleBand } from "@tanstack/charts/scales/band";
import { scaleLinear } from "@tanstack/charts/scales/linear";
import { tooltip } from "@tanstack/charts/tooltip";
import { useMemo } from "react";
import ChartCard, { ChartEmpty } from "#/components/analytics/ChartCard";
import { Badge } from "#/components/ui/badge";
import { CHART_COLORS, dec, monthLabel, percent } from "#/lib/analytics/format";
import type { MacroPayload, MacroSeriesPoint } from "#/lib/analytics/types";

const HEIGHT = 260;

function cutoffPeriod(months: number): string {
	const cutoff = new Date(
		Date.now() - Math.round(months * 30.44 * 24 * 60 * 60 * 1000),
	);
	return cutoff.toISOString().slice(0, 10);
}

function cutoffMonth(months: number): string {
	return cutoffPeriod(months).slice(0, 7);
}

const percentAxis = {
	scale: scaleLinear,
	nice: true,
	grid: true,
	axis: { ticks: { format: (value: number) => `${dec(value, 2)}%` } },
} as const;

function monthKeyOf(point: MacroSeriesPoint): string {
	return point.period.slice(0, 7);
}

function monthlyRates(macro: MacroPayload) {
	const byMonth = (
		points: MacroSeriesPoint[],
	): { month: string; value: number }[] => {
		const map = new Map<string, number>();
		for (const point of points) map.set(monthKeyOf(point), point.value);
		return [...map.entries()].map(([month, value]) => ({ month, value }));
	};
	return {
		reference: byMonth(macro.referenceRate?.points ?? []),
		interbank: byMonth(macro.interbank?.points ?? []),
	};
}

function rateChart(macro: MacroPayload, months: number) {
	const { reference, interbank } = monthlyRates(macro);
	const cutoff = cutoffMonth(months);
	const monthsList = [
		...new Set([...reference, ...interbank].map((row) => row.month)),
	]
		.filter((month) => month >= cutoff)
		.sort();
	const refByMonth = new Map(reference.map((row) => [row.month, row.value]));
	const interByMonth = new Map(interbank.map((row) => [row.month, row.value]));
	const labels = monthsList.map((month) => monthLabel(month));
	const refRows = monthsList.flatMap((month) => {
		const value = refByMonth.get(month);
		return value === undefined ? [] : [{ label: monthLabel(month), value }];
	});
	const interRows = monthsList.flatMap((month) => {
		const value = interByMonth.get(month);
		return value === undefined ? [] : [{ label: monthLabel(month), value }];
	});

	return defineChart({
		marks: [
			lineY(refRows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[0],
				strokeWidth: 2.5,
			}),
			lineY(interRows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[3],
				strokeWidth: 2,
				strokeDasharray: "4 3",
			}),
		],
		scales: {
			x: {
				scale: scaleBand<string>().domain(labels).padding(0),
				axis: { tickLabels: { thin: { minGap: 34 }, fontSize: 10 } },
			},
			y: percentAxis,
		},
		tooltip,
	});
}

function bondChart(points: MacroSeriesPoint[], months: number) {
	const cutoff = cutoffMonth(months);
	const rows = points
		.filter((point) => point.period >= cutoff)
		.map((point) => ({
			label: monthLabel(point.period),
			value: point.value,
		}));
	return defineChart({
		marks: [
			lineY(rows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[1],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 34 }, fontSize: 10 } },
			},
			y: percentAxis,
		},
		tooltip,
	});
}

function benchmarkChart(
	wiborPoints: MacroSeriesPoint[],
	polstrPoints: MacroSeriesPoint[],
	months: number,
) {
	const cutoff = cutoffPeriod(months);
	const wibor = wiborPoints
		.filter((point) => point.period >= cutoff)
		.sort((a, b) => a.period.localeCompare(b.period));
	const polstr = polstrPoints
		.filter((point) => point.period >= cutoff)
		.sort((a, b) => a.period.localeCompare(b.period));

	const wiborByDate = new Map(
		wibor.map((point) => [point.period, point.value]),
	);
	const polstrByDate = new Map(
		polstr.map((point) => [point.period, point.value]),
	);
	const dates = [
		...new Set([...wiborByDate.keys(), ...polstrByDate.keys()]),
	].sort();
	const labels = dates.map(
		(date) => `${date.slice(8, 10)}.${date.slice(5, 7)}`,
	);
	const labelByDate = new Map(
		dates.map((date, index) => [date, labels[index]]),
	);

	const filledPolstr = new Map<string, number>();
	let lastPolstr: number | null = null;
	for (const date of dates) {
		const value = polstrByDate.get(date);
		if (value !== undefined) lastPolstr = value;
		if (lastPolstr !== null) filledPolstr.set(date, lastPolstr);
	}

	const wiborRows = dates.flatMap((date) => {
		const value = wiborByDate.get(date);
		return value === undefined
			? []
			: [{ label: labelByDate.get(date) as string, value }];
	});
	const polstrRows = dates.flatMap((date) => {
		const value = filledPolstr.get(date);
		return value === undefined
			? []
			: [{ label: labelByDate.get(date) as string, value }];
	});

	return defineChart({
		marks: [
			lineY(polstrRows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[0],
				strokeWidth: 2,
				strokeDasharray: "4 3",
			}),
			lineY(wiborRows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[3],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: scaleBand<string>().domain(labels).padding(0),
				axis: { tickLabels: { thin: { minGap: 26 }, fontSize: 10 } },
			},
			y: percentAxis,
		},
		tooltip,
	});
}

function realRateChart(points: MacroSeriesPoint[]) {
	const rows = points.map((point) => ({
		label: monthLabel(point.period),
		value: point.value,
	}));
	return defineChart({
		marks: [
			ruleY([{}], {
				y: () => 0,
				stroke: "currentColor",
				strokeOpacity: 0.3,
				strokeDasharray: "3 3",
			}),
			lineY(rows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[2],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 34 }, fontSize: 10 } },
			},
			y: percentAxis,
		},
		tooltip,
	});
}

function cpiChart(points: MacroSeriesPoint[], months: number) {
	const cutoff = cutoffMonth(months);
	const rows = points
		.filter((point) => point.period >= cutoff)
		.map((point) => ({
			label: monthLabel(point.period),
			value: point.value,
		}));
	return defineChart({
		marks: [
			ruleY([{}], {
				y: () => 0,
				stroke: "currentColor",
				strokeOpacity: 0.25,
				strokeDasharray: "3 3",
			}),
			lineY(rows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[4],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 34 }, fontSize: 10 } },
			},
			y: percentAxis,
		},
		tooltip,
	});
}

function realRateSeries(
	macro: MacroPayload | null,
	months: number,
): MacroSeriesPoint[] {
	if (!macro?.referenceRate || !macro.cpi) return [];
	const reference = macro.referenceRate.points
		.map((point) => ({ month: point.period.slice(0, 7), value: point.value }))
		.sort((a, b) => a.month.localeCompare(b.month));
	const cpi = new Map(
		macro.cpi.points.map((point) => [point.period, point.value]),
	);
	const cutoff = cutoffMonth(months);
	const monthsList = [...cpi.keys()].filter((month) => month >= cutoff).sort();
	const result: MacroSeriesPoint[] = [];
	let index = 0;
	let current: number | null = null;
	for (const month of monthsList) {
		while (index < reference.length && reference[index].month <= month) {
			current = reference[index].value;
			index += 1;
		}
		const inflation = cpi.get(month);
		if (current === null || inflation === undefined) continue;
		result.push({
			period: month,
			value: Math.round((current - inflation) * 100) / 100,
		});
	}
	return result;
}

function stressChart(rows: MacroPayload["creditStress"]) {
	const data = (rows?.regions ?? [])
		.slice(0, 16)
		.sort((a, b) => b.stressPct - a.stressPct);
	return defineChart({
		marks: [
			barX(
				data.map((row) => ({ ...row, value: row.stressPct })),
				{
					x: "value",
					y: "name",
					fill: (row) =>
						row.slug === "malopolskie" ? CHART_COLORS[1] : CHART_COLORS[2],
					fillOpacity: 0.85,
					radius: { end: 3 },
				},
			),
		],
		scales: {
			x: percentAxis,
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

function yieldChart(rows: MacroPayload["rentYield"]) {
	const data = (rows?.cities ?? []).slice(0, 16);
	return defineChart({
		marks: [
			barX(
				data.map((row) => ({ ...row, value: row.grossYieldPct })),
				{
					x: "value",
					y: "name",
					fill: (row) =>
						row.name.startsWith("Kraków") ? CHART_COLORS[1] : CHART_COLORS[3],
					fillOpacity: 0.85,
					radius: { end: 3 },
				},
			),
		],
		scales: {
			x: percentAxis,
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

export default function MacroCharts({
	macro,
	months,
}: {
	macro: MacroPayload | null;
	months: number;
}) {
	const ratesDefinition = useMemo(
		() => (macro ? rateChart(macro, months) : null),
		[macro, months],
	);
	const bondDefinition = useMemo(
		() => (macro?.bondYield ? bondChart(macro.bondYield.points, months) : null),
		[macro, months],
	);
	const cpiDefinition = useMemo(
		() => (macro?.cpi ? cpiChart(macro.cpi.points, months) : null),
		[macro, months],
	);
	const wiborDefinition = useMemo(
		() =>
			macro?.wibor || macro?.polstr
				? benchmarkChart(
						macro.wibor?.points ?? [],
						macro.polstr?.points ?? [],
						months,
					)
				: null,
		[macro, months],
	);
	const realRatePoints = useMemo(
		() => realRateSeries(macro, months),
		[macro, months],
	);
	const realRateDefinition = useMemo(
		() => (realRatePoints.length > 1 ? realRateChart(realRatePoints) : null),
		[realRatePoints],
	);
	const stressDefinition = useMemo(
		() => (macro?.creditStress ? stressChart(macro.creditStress) : null),
		[macro],
	);
	const yieldDefinition = useMemo(
		() => (macro?.rentYield ? yieldChart(macro.rentYield) : null),
		[macro],
	);

	const mortgageRate = macro?.mortgage?.rrsoMedian;
	const reference = macro?.referenceRate?.latest ?? null;
	const bond = macro?.bondYield?.latest ?? null;
	const spread = macro?.bondYield?.spread.at(-1)?.value ?? null;
	const cpi = macro?.cpi?.latest ?? null;
	const stress = macro?.creditStress?.national ?? null;
	const yields = macro?.rentYield?.cities ?? [];
	const topYield = yields[0];

	return (
		<>
			<ChartCard
				title="Stopy procentowe"
				subtitle="Stopa referencyjna NBP i WIBOR 3M (proxy: 3M interbank, FRED)"
				badge="Makro"
				interpretation="Stopa referencyjna wyznacza koszt pieniądza, a WIBOR 3M jest podstawą rat kredytów zmiennoprocentowych. Spadek stóp obniża ratę i podnosi zdolność kredytową, co zwykle zwiększa popyt i ceny."
				action={
					reference !== null ? (
						<Badge variant="outline">NBP {percent(reference, 2)}</Badge>
					) : null
				}
				table={{
					columns: ["Miesiąc", "Referencyjna", "WIBOR 3M"],
					rows: (() => {
						if (!macro) return [];
						const { reference: ref, interbank } = monthlyRates(macro);
						const map = new Map<string, { ref?: number; ib?: number }>();
						for (const row of ref) {
							map.set(row.month, {
								...(map.get(row.month) ?? {}),
								ref: row.value,
							});
						}
						for (const row of interbank) {
							map.set(row.month, {
								...(map.get(row.month) ?? {}),
								ib: row.value,
							});
						}
						return [...map.entries()]
							.sort((a, b) => b[0].localeCompare(a[0]))
							.slice(0, 60)
							.map(([month, values]) => [
								monthLabel(month),
								values.ref === undefined ? "—" : percent(values.ref),
								values.ib === undefined ? "—" : percent(values.ib),
							]);
					})(),
				}}
			>
				{ratesDefinition ? (
					<Chart
						definition={ratesDefinition}
						height={HEIGHT}
						ariaLabel="Stopa referencyjna NBP i WIBOR 3M w czasie"
					/>
				) : (
					<ChartEmpty message="Brak danych o stopach — odśwież za chwilę." />
				)}
				<div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
					<span className="flex items-center gap-1.5">
						<span
							className="h-0.5 w-4 rounded-full"
							style={{ background: CHART_COLORS[0] }}
						/>
						stopa referencyjna NBP
					</span>
					<span className="flex items-center gap-1.5">
						<span
							className="w-4 border-t border-dashed"
							style={{ borderColor: CHART_COLORS[3] }}
						/>
						3M międzybankowa (FRED)
					</span>
				</div>
				{mortgageRate !== null && mortgageRate !== undefined ? (
					<p className="text-xs text-muted-foreground">
						Mediana RRSO kredytu hipotecznego: {percent(mortgageRate, 2)} ·
						marża: {percent(macro?.mortgage?.marginMedian ?? null, 2)}
					</p>
				) : null}
			</ChartCard>

			<ChartCard
				title="WIBOR 3M i POLSTR"
				subtitle={
					macro?.wibor?.latest !== null && macro?.wibor?.latest !== undefined
						? `WIBOR 3M ${percent(macro.wibor.latest, 2)} · POLSTR 3M ${percent(macro.polstr?.threeMonth ?? null, 2)} (${macro.polstr?.date ?? macro.wibor.date ?? "—"})`
						: "WIBOR: ostatnie 30 fixingów · POLSTR: dane GPW Benchmark"
				}
				hidden={!macro?.wibor && !macro?.polstr}
				interpretation="WIBOR to stara podstawa rat zmiennych, POLSTR — następca po reformie. Różnica między nimi pokazuje, o ile zmieni się rata po konwersji: POLSTR opiera się na transakcjach overnight, więc bywa niższy niż WIBOR."
				table={{
					columns: ["Data", "WIBOR 3M", "POLSTR 3M"],
					rows: (() => {
						const dates = new Map<
							string,
							{ wibor?: number; polstr?: number }
						>();
						for (const point of macro?.wibor?.points ?? []) {
							dates.set(point.period, {
								...(dates.get(point.period) ?? {}),
								wibor: point.value,
							});
						}
						for (const point of macro?.polstr?.points ?? []) {
							dates.set(point.period, {
								...(dates.get(point.period) ?? {}),
								polstr: point.value,
							});
						}
						return [...dates.entries()]
							.sort((a, b) => b[0].localeCompare(a[0]))
							.slice(0, 120)
							.map(([date, values]) => [
								date,
								values.wibor === undefined ? "—" : percent(values.wibor, 2),
								values.polstr === undefined ? "—" : percent(values.polstr, 2),
							]);
					})(),
				}}
			>
				{wiborDefinition ? (
					<Chart
						definition={wiborDefinition}
						height={HEIGHT}
						ariaLabel="WIBOR 3M i POLSTR 3M w czasie"
					/>
				) : (
					<ChartEmpty message="Brak danych WIBOR/POLSTR." />
				)}
				<div className="flex flex-wrap items-center gap-4 text-xs text-muted-foreground">
					<span className="flex items-center gap-1.5">
						<span
							className="h-0.5 w-4 rounded-full"
							style={{ background: CHART_COLORS[3] }}
						/>
						WIBOR 3M
					</span>
					<span className="flex items-center gap-1.5">
						<span
							className="w-4 border-t border-dashed"
							style={{ borderColor: CHART_COLORS[0] }}
						/>
						POLSTR 3M
					</span>
					{macro?.polstr ? (
						<>
							<Badge variant="outline">
								1M {percent(macro.polstr.oneMonth, 2)}
							</Badge>
							<Badge variant="outline">
								3M {percent(macro.polstr.threeMonth, 2)}
							</Badge>
							<Badge variant="outline">
								6M {percent(macro.polstr.sixMonth, 2)}
							</Badge>
						</>
					) : null}
					{macro?.wibor?.latest !== null &&
					macro?.wibor?.latest !== undefined &&
					macro.polstr?.threeMonth !== null &&
					macro.polstr?.threeMonth !== undefined ? (
						<span>
							różnica WIBOR 3M − POLSTR 3M:{" "}
							{dec(macro.wibor.latest - macro.polstr.threeMonth, 2)} pp
						</span>
					) : null}
				</div>
			</ChartCard>

			<ChartCard
				title="Rentowność obligacji 10-letnich"
				subtitle={
					bond !== null
						? `Ostatni odczyt ${percent(bond, 2)} · spread do Niemiec ${spread === null ? "—" : `${dec(spread, 2)} pp`}`
						: "Polska, miesięcznie"
				}
				interpretation="Rentowność 10-latek to koszt długu państwa i punkt odniesienia dla kredytów. Jej wzrost podnosi koszt finansowania i zwykle wyprzedza wzrost rat hipotecznych."
				table={{
					columns: ["Miesiąc", "Rentowność"],
					rows: (macro?.bondYield?.points ?? [])
						.slice(-60)
						.reverse()
						.map((point) => [monthLabel(point.period), percent(point.value)]),
				}}
			>
				{bondDefinition ? (
					<Chart
						definition={bondDefinition}
						height={HEIGHT}
						ariaLabel="Rentowność polskich obligacji 10-letnich"
					/>
				) : (
					<ChartEmpty message="Brak danych o obligacjach." />
				)}
			</ChartCard>

			<ChartCard
				title="Inflacja CPI rok do roku"
				subtitle={
					cpi !== null
						? `Ostatni odczyt ${percent(cpi)} (${macro?.cpi?.period ?? "—"})`
						: "GUS, miesięcznie"
				}
				interpretation="Inflacja zjada realną wartość czynszu i raty. Wysoka inflacja przy niskich stopach oznacza ujemne realne oprocentowanie i skłania kapitał do ucieczki w nieruchomości."
				table={{
					columns: ["Miesiąc", "CPI r/r"],
					rows: (macro?.cpi?.points ?? [])
						.slice(-36)
						.reverse()
						.map((point) => [monthLabel(point.period), percent(point.value)]),
				}}
			>
				{cpiDefinition ? (
					<Chart
						definition={cpiDefinition}
						height={HEIGHT}
						ariaLabel="Inflacja CPI rok do roku"
					/>
				) : (
					<ChartEmpty message="Brak danych o inflacji." />
				)}
			</ChartCard>

			<ChartCard
				title="Realna stopa procentowa"
				subtitle={
					realRatePoints.length > 0
						? `Stopa NBP minus CPI r/r · ostatnio ${percent(realRatePoints.at(-1)?.value ?? null, 2)}`
						: "Stopa NBP minus inflacja CPI"
				}
				hidden={realRatePoints.length < 2}
				interpretation="Realna stopa mówi, czy pieniądz drożeje szybciej niż ceny. Wartość ujemna oznacza, że kredyt jest realnie tańszy i napędza popyt na nieruchomości; dodatnia chłodzi rynek."
				table={{
					columns: ["Miesiąc", "Realna stopa"],
					rows: realRatePoints
						.slice()
						.reverse()
						.slice(0, 36)
						.map((point) => [monthLabel(point.period), percent(point.value)]),
				}}
			>
				<Chart
					definition={realRateDefinition ?? realRateChart(realRatePoints)}
					height={HEIGHT}
					ariaLabel="Realna stopa procentowa: stopa NBP minus inflacja"
				/>
			</ChartCard>

			<ChartCard
				title="Stres kredytowy: rata jako % pensji"
				subtitle={
					stress !== null
						? `Średnia krajowa ${percent(stress)} · rata za 50 m², 25 lat, 20% wkładu`
						: "16 województw"
				}
				interpretation="Udział raty w pensji netto pokazuje barierę wejścia na rynek. Powyżej 50% to strefa napięcia — popyt kredytowy słabnie, a rynek zaczyna się chłodzić."
				table={{
					columns: ["Województwo", "Rata / pensja"],
					rows: (macro?.creditStress?.regions ?? []).map((row) => [
						row.name,
						percent(row.stressPct),
					]),
				}}
			>
				{stressDefinition ? (
					<Chart
						definition={stressDefinition}
						height={360}
						ariaLabel="Udział raty kredytu w wynagrodzeniu według województw"
					/>
				) : (
					<ChartEmpty message="Brak danych o stresie kredytowym." />
				)}
			</ChartCard>

			<ChartCard
				title="Rentowność najmu brutto"
				subtitle={
					topYield
						? `Najwyższa: ${topYield.name} ${percent(topYield.grossYieldPct)}`
						: "Miasta, cena transakcyjna vs czynsz ofertowy"
				}
				interpretation="Rentowność brutto to roczny czynsz podzielony przez cenę zakupu. Wynik poniżej kosztu kredytu oznacza ujemny carry — inwestycja dokłada się do raty każdego miesiąca."
				table={{
					columns: ["Miasto", "Brutto", "Netto", "Zwrot"],
					rows: yields.map((row) => [
						row.name,
						percent(row.grossYieldPct),
						row.netYieldPct === null ? "—" : percent(row.netYieldPct),
						row.paybackYears === null ? "—" : `${dec(row.paybackYears)} lat`,
					]),
				}}
			>
				{yieldDefinition ? (
					<Chart
						definition={yieldDefinition}
						height={360}
						ariaLabel="Rentowność najmu brutto w miastach"
					/>
				) : (
					<ChartEmpty message="Brak danych o rentowności najmu." />
				)}
			</ChartCard>
		</>
	);
}
