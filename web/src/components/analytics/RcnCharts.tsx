import {
	barX,
	barY,
	colorLegend,
	defineChart,
	group,
	lineY,
	ruleY,
} from "@tanstack/charts";
import { Chart } from "@tanstack/charts/react";
import { scaleBand } from "@tanstack/charts/scales/band";
import { scaleLinear } from "@tanstack/charts/scales/linear";
import { tooltip } from "@tanstack/charts/tooltip";
import { useQuery } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import ChartCard, {
	ChartEmpty,
	ChartScope,
	type ChartScopeValue,
} from "#/components/analytics/ChartCard";
import { Button } from "#/components/ui/button";
import {
	CHART_COLORS,
	int,
	monthLabel,
	pln,
	plnM2,
	quarterLabel,
	roomLabel,
	signedPercent,
} from "#/lib/analytics/format";
import { gapQueryOptions, rcnQueryOptions } from "#/lib/analytics/queries";
import type {
	AnalyticsSearch,
	GapPayload,
	HistogramPayload,
	MedianPoint,
	RcnPayload,
} from "#/lib/analytics/types";

const HEIGHT = 280;

const numberAxis = {
	scale: scaleLinear,
	nice: true,
	grid: true,
	axis: { ticks: { format: (value: number) => int(value) } },
} as const;

function monthlyChart(points: MedianPoint[]) {
	const rows = points.map((point) => ({
		label: monthLabel(point.key),
		median: point.median,
		count: point.count,
	}));
	return defineChart({
		marks: [
			lineY(rows, {
				x: "label",
				y: "median",
				stroke: CHART_COLORS[0],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 24 }, fontSize: 10 } },
			},
			y: numberAxis,
		},
		tooltip,
	});
}

function quarterlyChart(points: RcnPayload["quarterly"]) {
	const labels = points.map((point) => quarterLabel(point.key));
	const primary = points
		.filter((point) => point.primary !== null)
		.map((point) => ({
			label: quarterLabel(point.key),
			value: point.primary as number,
		}));
	const secondary = points
		.filter((point) => point.secondary !== null)
		.map((point) => ({
			label: quarterLabel(point.key),
			value: point.secondary as number,
		}));
	return defineChart({
		marks: [
			lineY(primary, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[1],
				strokeWidth: 2.5,
				points: true,
			}),
			lineY(secondary, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[0],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: scaleBand<string>().domain(labels).padding(0),
				axis: { tickLabels: { thin: { minGap: 30 }, fontSize: 10 } },
			},
			y: numberAxis,
		},
		tooltip,
	});
}

function volumeChart(points: RcnPayload["volume"]) {
	const labels: Array<[keyof RcnPayload["volume"][number], string]> = [
		["flat", "mieszkania"],
		["plot", "działki"],
		["building", "budynki"],
		["premises", "lokale"],
	];
	const data = points.flatMap((point) =>
		labels.map(([key, label]) => ({
			label: monthLabel(point.key),
			series: label,
			value: Number(point[key] ?? 0),
		})),
	);
	return defineChart({
		marks: [
			barY(data, {
				x: "label",
				y: "value",
				color: "series",
				radius: { end: 1 },
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0.12),
				axis: { tickLabels: { thin: { minGap: 24 }, fontSize: 10 } },
			},
			y: numberAxis,
		},
		color: {
			range: CHART_COLORS.slice(0, 4),
			legend: colorLegend({ placement: "bottom" }),
		},
		tooltip,
	});
}

function histogramChart(bins: HistogramPayload["bins"]) {
	const rows = bins.map((bin) => ({
		label: `${int(bin.from)}–${int(bin.to)}`,
		count: bin.count,
	}));
	return defineChart({
		marks: [
			barY(rows, {
				x: "label",
				y: "count",
				fill: CHART_COLORS[0],
				radius: { end: 2 },
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0.06),
				axis: { tickLabels: { thin: { minGap: 16 }, fontSize: 10 } },
			},
			y: numberAxis,
		},
		tooltip,
	});
}

function countyChart(rows: MedianPoint[]) {
	const data = rows.map((row) => ({ label: row.label, value: row.median }));
	return defineChart({
		marks: [
			barX(data, {
				x: "value",
				y: "label",
				fill: CHART_COLORS[2],
				radius: { end: 3 },
			}),
		],
		scales: {
			x: numberAxis,
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

function plotChart(points: RcnPayload["plotQuarterly"]) {
	const rows = points
		.filter((point) => point.median !== null)
		.map((point) => ({
			label: quarterLabel(point.key),
			value: point.median as number,
		}));
	return defineChart({
		marks: [
			lineY(rows, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[4],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 30 }, fontSize: 10 } },
			},
			y: numberAxis,
		},
		tooltip,
	});
}

function roomsChart(rows: MedianPoint[]) {
	const data = rows.map((row) => ({
		label: row.label,
		value: row.median,
	}));
	return defineChart({
		marks: [
			barY(data, {
				x: "label",
				y: "value",
				fill: CHART_COLORS[3],
				radius: { end: 3 },
			}),
		],
		scales: {
			x: { scale: () => scaleBand<string>().padding(0.16) },
			y: numberAxis,
		},
		tooltip,
	});
}

function monthlyTotalChart(points: MedianPoint[]) {
	const data = points.map((point) => ({
		label: monthLabel(point.key),
		value: point.median,
	}));
	return defineChart({
		marks: [
			lineY(data, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[2],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 24 }, fontSize: 10 } },
			},
			y: numberAxis,
		},
		tooltip,
	});
}

function marketShareChart(rows: RcnPayload["marketShare"]) {
	const data = rows.map((row) => ({
		label: quarterLabel(row.key),
		value: row.sharePrimaryPct,
	}));
	return defineChart({
		marks: [
			lineY(data, {
				x: "label",
				y: "value",
				stroke: CHART_COLORS[1],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 30 }, fontSize: 10 } },
			},
			y: {
				scale: scaleLinear().domain([0, 100]),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => `${int(value)}%` } },
			},
		},
		tooltip,
	});
}

function gapChart(rows: GapPayload["rows"]) {
	const top = rows.slice(0, 10);
	const data = top.flatMap((row) => [
		{ city: row.city, series: "oferta", value: row.offerMedian },
		{ city: row.city, series: "RCN", value: row.rcnMedian },
	]);
	return defineChart({
		marks: [
			barX(data, {
				x: "value",
				y: "city",
				z: "series",
				layout: group({ padding: 0.18 }),
				radius: { end: 2 },
			}),
		],
		scales: {
			x: numberAxis,
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		color: {
			range: [CHART_COLORS[1], CHART_COLORS[2]],
			legend: colorLegend({ placement: "bottom" }),
		},
		tooltip,
	});
}

function shiftMonth(key: string, delta: number): string {
	const match = /^(\d{4})-(\d{2})$/.exec(key);
	if (!match) return key;
	const date = new Date(
		Date.UTC(Number(match[1]), Number(match[2]) - 1 + delta, 1),
	);
	return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`;
}

/** Keep only the last `months` months by key; 0 keeps the whole window. */
function sliceMonthly<T extends { key: string }>(
	rows: T[],
	months: number,
): T[] {
	if (months <= 0) return rows;
	const latest = rows.at(-1)?.key;
	if (!latest) return rows;
	const cutoff = shiftMonth(latest, -(months - 1));
	return rows.filter((row) => row.key >= cutoff);
}

/** Keep only the last `months` months of quarters; 0 keeps the whole window. */
function sliceQuarterly<T extends { key: string }>(
	rows: T[],
	months: number,
): T[] {
	if (months <= 0) return rows;
	const latest = rows.at(-1)?.key;
	if (!latest) return rows;
	const match = /^(\d{4}) Q([1-4])$/.exec(latest);
	if (!match) return rows;
	const latestIndex = Number(match[1]) * 4 + (Number(match[2]) - 1);
	const quarters = Math.max(1, Math.ceil(months / 3));
	const minIndex = latestIndex - quarters + 1;
	return rows.filter((row) => {
		const q = /^(\d{4}) Q([1-4])$/.exec(row.key);
		if (!q) return true;
		return Number(q[1]) * 4 + (Number(q[2]) - 1) >= minIndex;
	});
}

function yoySeries(points: MedianPoint[]) {
	const medianByMonth = new Map(
		points.map((point) => [point.key, point.median]),
	);
	return points.flatMap((point) => {
		const previous = medianByMonth.get(shiftMonth(point.key, -12));
		if (previous === undefined || previous === 0) return [];
		return [
			{
				key: point.key,
				label: monthLabel(point.key),
				value: Math.round((point.median / previous - 1) * 1000) / 10,
			},
		];
	});
}

function yoyChart(rows: { label: string; value: number }[]) {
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
				stroke: CHART_COLORS[3],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0),
				axis: { tickLabels: { thin: { minGap: 24 }, fontSize: 10 } },
			},
			y: {
				scale: scaleLinear,
				nice: true,
				grid: true,
				axis: { ticks: { format: (value: number) => `${int(value)}%` } },
			},
		},
		tooltip,
	});
}

export default function RcnCharts({
	data,
	gap,
	filters,
}: {
	data: RcnPayload;
	gap: GapPayload;
	filters: AnalyticsSearch;
}) {
	const [histogramMode, setHistogramMode] = useState<"m2" | "total">("m2");
	const [monthlyScope, setMonthlyScope] = useState<number>(12);
	const [quarterlyScope, setQuarterlyScope] = useState<number>(120);
	const monthlyRows = useMemo(
		() => sliceMonthly(data.monthly, monthlyScope),
		[data.monthly, monthlyScope],
	);
	const quarterlyRows = useMemo(
		() => sliceQuarterly(data.quarterly, quarterlyScope),
		[data.quarterly, quarterlyScope],
	);

	const monthlyDefinition = useMemo(
		() => monthlyChart(monthlyRows),
		[monthlyRows],
	);
	const quarterlyDefinition = useMemo(
		() => quarterlyChart(quarterlyRows),
		[quarterlyRows],
	);
	const [totalScope, setTotalScope] = useState<number>(12);
	const [shareScope, setShareScope] = useState<number>(120);
	const [volumeScope, setVolumeScope] = useState<number>(12);
	const [plotScope, setPlotScope] = useState<number>(120);
	const [yoyScope, setYoyScope] = useState<number>(12);
	// Cross-section cards aggregate over the payload window, so they cannot
	// be sliced client-side: a non-Max scope refetches the RCN payload for
	// that window and reads only its own slice. Max (0) reuses the main
	// payload and fetches nothing. Queries sharing filters+months dedupe
	// into one cache entry in TanStack Query.
	const [roomsScope, setRoomsScope] = useState<ChartScopeValue>(0);
	const [areaScope, setAreaScope] = useState<ChartScopeValue>(0);
	const [countiesScope, setCountiesScope] = useState<ChartScopeValue>(0);
	const [histogramScope, setHistogramScope] = useState<ChartScopeValue>(0);
	const [gapScope, setGapScope] = useState<ChartScopeValue>(12);
	const roomsQuery = useQuery({
		...rcnQueryOptions({
			...filters,
			months: roomsScope as AnalyticsSearch["months"],
		}),
		enabled: roomsScope !== 0,
	});
	const areaQuery = useQuery({
		...rcnQueryOptions({
			...filters,
			months: areaScope as AnalyticsSearch["months"],
		}),
		enabled: areaScope !== 0,
	});
	const countiesQuery = useQuery({
		...rcnQueryOptions({
			...filters,
			months: countiesScope as AnalyticsSearch["months"],
		}),
		enabled: countiesScope !== 0,
	});
	const histogramQuery = useQuery({
		...rcnQueryOptions({
			...filters,
			months: histogramScope as AnalyticsSearch["months"],
		}),
		enabled: histogramScope !== 0,
	});
	const gapQuery = useQuery(
		gapQueryOptions({
			...filters,
			months: gapScope as AnalyticsSearch["months"],
		}),
	);
	const roomsRows =
		roomsScope !== 0 && roomsQuery.data ? roomsQuery.data.rooms : data.rooms;
	const areaRows =
		areaScope !== 0 && areaQuery.data
			? areaQuery.data.areaBuckets
			: data.areaBuckets;
	const countiesRows =
		countiesScope !== 0 && countiesQuery.data
			? countiesQuery.data.counties
			: data.counties;
	const effectiveHistogram =
		histogramScope !== 0 && histogramQuery.data
			? histogramQuery.data.histogram
			: data.histogram;
	const effectiveHistogramTotal =
		histogramScope !== 0 && histogramQuery.data
			? histogramQuery.data.histogramTotal
			: data.histogramTotal;
	const effectiveGap = gapQuery.data ?? gap;
	const totalRows = useMemo(
		() => sliceMonthly(data.monthlyTotal, totalScope),
		[data.monthlyTotal, totalScope],
	);
	const shareRows = useMemo(
		() => sliceQuarterly(data.marketShare, shareScope),
		[data.marketShare, shareScope],
	);
	const volumeRows = useMemo(
		() => sliceMonthly(data.volume, volumeScope),
		[data.volume, volumeScope],
	);
	const plotRows = useMemo(
		() => sliceQuarterly(data.plotQuarterly, plotScope),
		[data.plotQuarterly, plotScope],
	);
	const volumeDefinition = useMemo(() => volumeChart(volumeRows), [volumeRows]);
	const priceHistogramDefinition = useMemo(
		() => histogramChart(effectiveHistogram.bins),
		[effectiveHistogram.bins],
	);
	const totalHistogramDefinition = useMemo(
		() => histogramChart(effectiveHistogramTotal.bins),
		[effectiveHistogramTotal.bins],
	);
	const countyDefinition = useMemo(
		() => countyChart(countiesRows),
		[countiesRows],
	);
	const roomsDefinition = useMemo(() => roomsChart(roomsRows), [roomsRows]);
	const totalDefinition = useMemo(
		() => monthlyTotalChart(totalRows),
		[totalRows],
	);
	const shareDefinition = useMemo(
		() => marketShareChart(shareRows),
		[shareRows],
	);
	const plotDefinition = useMemo(() => plotChart(plotRows), [plotRows]);
	const gapDefinition = useMemo(
		() => gapChart(effectiveGap.rows),
		[effectiveGap.rows],
	);
	const yoyRows = useMemo(() => yoySeries(data.monthly), [data.monthly]);
	const yoyScopedRows = useMemo(
		() => sliceMonthly(yoyRows, yoyScope),
		[yoyRows, yoyScope],
	);
	const yoyDefinition = useMemo(() => yoyChart(yoyScopedRows), [yoyScopedRows]);
	const areaDefinition = useMemo(() => roomsChart(areaRows), [areaRows]);

	const lastMonth = data.monthly.at(-1);
	const lastQuarter = data.quarterly.at(-1);
	const histogram =
		histogramMode === "m2" ? effectiveHistogram : effectiveHistogramTotal;
	const histogramRows =
		histogramMode === "m2"
			? effectiveHistogram.bins.map((bin) => [
					`${int(bin.from)}–${int(bin.to)} zł/m²`,
					int(bin.count),
				])
			: effectiveHistogramTotal.bins.map((bin) => [
					`${int(bin.from)}–${int(bin.to)} zł`,
					int(bin.count),
				]);

	return (
		<>
			<ChartCard
				title="Mediana ceny transakcyjnej zł/m²"
				subtitle={
					lastMonth
						? `Akty notarialne · ${data.prices === "real" ? "ceny realne (CPI)" : "ceny nominalne"} · ostatni pełny miesiąc ${monthLabel(lastMonth.key)}: ${plnM2(lastMonth.median)} (${int(lastMonth.count)} aktów)`
						: "Akty notarialne"
				}
				badge="RCN"
				interpretation="Rosnąca linia oznacza, że transakcje drożeją — kupujący płaci więcej niż rok wcześniej. Spadek przy rosnącym wolumenie to sygnał większej podaży i słabszej presji cenowej."
				table={{
					columns: ["Miesiąc", "Akty", "Mediana", "P25", "P75"],
					rows: monthlyRows.map((row) => [
						monthLabel(row.key),
						int(row.count),
						plnM2(row.median),
						plnM2(row.p25),
						plnM2(row.p75),
					]),
				}}
			>
				<ChartScope
					value={monthlyScope as ChartScopeValue}
					onChange={(value) => setMonthlyScope(value)}
				/>
				{monthlyRows.length > 1 ? (
					<Chart
						definition={monthlyDefinition}
						height={HEIGHT}
						ariaLabel="Mediana ceny transakcyjnej mieszkania za metr w czasie"
					/>
				) : (
					<ChartEmpty message="Za mało miesięcy w wybranym zakresie." />
				)}
			</ChartCard>

			<ChartCard
				title="Dynamika cen transakcyjnych (rok do roku)"
				subtitle="Zmiana mediany zł/m² względem tego samego miesiąca rok wcześniej"
				hidden={yoyRows.length < 2}
				interpretation="Powyżej zera ceny rosną, poniżej spadają. Zmiana liczona z median miesięcznych jest odporna na pojedyncze skrajne akty, ale ostatnie miesiące mogą być niepełne przez opóźnienie publikacji RCN."
				table={{
					columns: ["Miesiąc", "Zmiana r/r"],
					rows: [...yoyScopedRows]
						.reverse()
						.map((row) => [monthLabel(row.key), signedPercent(row.value)]),
				}}
			>
				<ChartScope
					value={yoyScope as ChartScopeValue}
					onChange={(value) => setYoyScope(value)}
				/>
				{yoyScopedRows.length > 1 ? (
					<Chart
						definition={yoyDefinition}
						height={HEIGHT}
						ariaLabel="Roczna zmiana mediany ceny transakcyjnej za metr"
					/>
				) : (
					<ChartEmpty message="Za mało miesięcy w wybranym zakresie." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana ceny całkowitej transakcji"
				subtitle={`Mieszkania · ${data.prices === "real" ? "ceny realne (CPI)" : "ceny nominalne"} · miesięcznie`}
				hidden={data.monthlyTotal.length < 2}
				interpretation="Mediana ceny całkowitej pokazuje typowy budżet transakcji. Rośnie szybciej niż cena metra, gdy rynek przesuwa się w stronę większych mieszkań — to sygnał zmiany struktury podaży."
				table={{
					columns: ["Miesiąc", "Akty", "Mediana ceny"],
					rows: totalRows.map((row) => [
						monthLabel(row.key),
						int(row.count),
						pln(row.median),
					]),
				}}
			>
				<ChartScope
					value={totalScope as ChartScopeValue}
					onChange={(value) => setTotalScope(value)}
				/>
				{totalRows.length > 1 ? (
					<Chart
						definition={totalDefinition}
						height={HEIGHT}
						ariaLabel="Mediana całkowitej ceny transakcji mieszkania w czasie"
					/>
				) : (
					<ChartEmpty message="Za mało miesięcy w wybranym zakresie." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według liczby pokoi"
				subtitle="Akty notarialne"
				hidden={roomsRows.length === 0}
				interpretation="Cena metra spada z liczbą pokoi, ale cena całkowita rośnie. To tłumaczy, dlaczego duże mieszkania są relatywnie tańsze za metr, a jednocześnie trudniejsze do sfinansowania."
				table={{
					columns: ["Pokoje", "Akty", "Mediana"],
					rows: roomsRows.map((row) => [
						roomLabel(row.key),
						int(row.count),
						plnM2(row.median),
					]),
				}}
			>
				<ChartScope
					value={roomsScope}
					onChange={(value) => setRoomsScope(value)}
				/>
				<Chart
					definition={roomsDefinition}
					height={HEIGHT}
					ariaLabel="Mediana ceny transakcyjnej za metr według liczby pokoi"
				/>
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według powierzchni"
				subtitle="Akty notarialne · przedziały metrażu"
				hidden={areaRows.length === 0}
				interpretation="Mniejsze lokale mają zwykle wyższą cenę za metr, bo płaci się za lokalizację i sprawność, a nie tylko za powierzchnię. Duże mieszkania są tańsze jednostkowo, ale droższe łącznie."
				table={{
					columns: ["Powierzchnia", "Akty", "Mediana"],
					rows: areaRows.map((row) => [
						row.label,
						int(row.count),
						plnM2(row.median),
					]),
				}}
			>
				<ChartScope
					value={areaScope}
					onChange={(value) => setAreaScope(value)}
				/>
				<Chart
					definition={areaDefinition}
					height={HEIGHT}
					ariaLabel="Mediana ceny transakcyjnej za metr według przedziału powierzchni"
				/>
			</ChartCard>

			<ChartCard
				title="Udział rynku pierwotnego w transakcjach"
				subtitle="Mieszkania · kwartalnie"
				hidden={data.marketShare.length < 2}
				interpretation="Wysoki udział rynku pierwotnego oznacza, że podaż deweloperska dominuje i mocniej ciągnie ceny. Spadek udziału przy rosnących cenach sugeruje, że rynek wtórny odzyskuje płynność."
				table={{
					columns: ["Kwartał", "Pierwotny", "Wtórny", "Udział"],
					rows: shareRows.map((row) => [
						quarterLabel(row.key),
						int(row.primary),
						int(row.secondary),
						`${int(row.sharePrimaryPct)}%`,
					]),
				}}
			>
				<ChartScope
					value={shareScope as ChartScopeValue}
					onChange={(value) => setShareScope(value)}
				/>
				{shareRows.length > 1 ? (
					<Chart
						definition={shareDefinition}
						height={HEIGHT}
						ariaLabel="Udział rynku pierwotnego w transakcjach mieszkaniami"
					/>
				) : (
					<ChartEmpty message="Za mało kwartałów w wybranym zakresie." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m²: rynek pierwotny i wtórny"
				subtitle={
					lastQuarter
						? `Ostatni kwartał ${quarterLabel(lastQuarter.key)}`
						: "Kwartalnie"
				}
				interpretation="Pierwotny wycenia standard deweloperski, wtórny — stan istniejący. Rozjazd między liniami pokazuje premię za nowe mieszkanie; jej wzrost oznacza, że deweloperzy podnoszą ceny szybciej niż rynek wtórny."
				table={{
					columns: ["Kwartał", "Pierwotny", "Wtórny", "Akty"],
					rows: quarterlyRows.map((row) => [
						quarterLabel(row.key),
						row.primary === null ? "—" : plnM2(row.primary),
						row.secondary === null ? "—" : plnM2(row.secondary),
						int(row.primaryCount + row.secondaryCount),
					]),
				}}
			>
				<ChartScope
					value={quarterlyScope as ChartScopeValue}
					onChange={(value) => setQuarterlyScope(value)}
				/>
				{quarterlyRows.length > 1 ? (
					<>
						<Chart
							definition={quarterlyDefinition}
							height={HEIGHT}
							ariaLabel="Mediana ceny za metr na rynku pierwotnym i wtórnym"
						/>
						<div className="flex flex-wrap gap-4 text-xs text-muted-foreground">
							<span className="flex items-center gap-1.5">
								<span
									className="h-0.5 w-4 rounded-full"
									style={{ background: CHART_COLORS[1] }}
								/>
								rynek pierwotny
							</span>
							<span className="flex items-center gap-1.5">
								<span
									className="h-0.5 w-4 rounded-full"
									style={{ background: CHART_COLORS[0] }}
								/>
								rynek wtórny
							</span>
						</div>
					</>
				) : (
					<ChartEmpty message="Brak danych kwartalnych." />
				)}
			</ChartCard>

			<ChartCard
				title="Liczba transakcji według typu nieruchomości"
				subtitle="Miesięcznie · każda transakcja liczona raz, według typu głównego (mieszkanie, działka, budynek, lokal)"
				interpretation="Wolumen pokazuje płynność rynku i wiarygodność mediany. Spadek liczby transakcji przy rosnących cenach oznacza rynek sprzedającego z ograniczoną podażą."
				table={{
					columns: ["Miesiąc", "Mieszkania", "Działki", "Budynki", "Lokale"],
					rows: volumeRows.map((row) => [
						monthLabel(row.key),
						int(row.flat),
						int(row.plot),
						int(row.building),
						int(row.premises),
					]),
				}}
			>
				<ChartScope
					value={volumeScope as ChartScopeValue}
					onChange={(value) => setVolumeScope(value)}
				/>
				{volumeRows.length > 0 ? (
					<Chart
						definition={volumeDefinition}
						height={HEIGHT}
						ariaLabel="Liczba transakcji w podziale na typ nieruchomości"
					/>
				) : (
					<ChartEmpty message="Brak danych o wolumenie." />
				)}
			</ChartCard>

			<ChartCard
				title="Rozkład cen transakcyjnych"
				subtitle={
					histogram.quantiles
						? `n = ${int(histogram.quantiles.count)} · mediana ${
								histogramMode === "m2"
									? plnM2(histogram.quantiles.median)
									: pln(histogram.quantiles.median)
							}`
						: undefined
				}
				interpretation="Rozkład z aktów notarialnych jest twardszy od ofertowego. Ogon w prawo to transakcje premium; skupienie wokół mediany to typowy, przewidywalny rynek."
				table={{
					columns:
						histogramMode === "m2"
							? ["Zakres zł/m²", "Transakcje"]
							: ["Zakres zł", "Transakcje"],
					rows: histogramRows,
				}}
			>
				<ChartScope
					value={histogramScope}
					onChange={(value) => setHistogramScope(value)}
				/>
				<div className="flex gap-2">
					<Button
						size="xs"
						variant={histogramMode === "m2" ? "default" : "outline"}
						onClick={() => setHistogramMode("m2")}
					>
						cena za m²
					</Button>
					<Button
						size="xs"
						variant={histogramMode === "total" ? "default" : "outline"}
						onClick={() => setHistogramMode("total")}
					>
						cena całkowita
					</Button>
				</div>
				{histogram.quantiles ? (
					<Chart
						definition={
							histogramMode === "m2"
								? priceHistogramDefinition
								: totalHistogramDefinition
						}
						height={HEIGHT}
						ariaLabel="Rozkład cen transakcyjnych"
					/>
				) : (
					<ChartEmpty message="Brak transakcji w wybranych filtrach." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według powiatu"
				subtitle="Małopolskie · powiaty z co najmniej 30 transakcjami"
				interpretation="Powiaty z małą liczbą aktów mają niestabilną medianę. Porównuj sąsiednie powiaty o podobnej liczbie transakcji, a nie skrajne wartości."
				table={{
					columns: ["Powiat", "Akty", "Mediana"],
					rows: countiesRows.map((row) => [
						row.label,
						int(row.count),
						plnM2(row.median),
					]),
				}}
			>
				<ChartScope
					value={countiesScope}
					onChange={(value) => setCountiesScope(value)}
				/>
				{countiesRows.length > 0 ? (
					<Chart
						definition={countyDefinition}
						height={420}
						ariaLabel="Mediana ceny transakcyjnej za metr według powiatu"
					/>
				) : (
					<ChartEmpty message="Za mało transakcji w powiatach." />
				)}
			</ChartCard>

			<ChartCard
				title="Działki: mediana ceny za metr"
				subtitle="Kwartalnie · działki od 100 m², bez udziałów częściowych"
				interpretation="Cena metra działki zależy od uzbrojenia i przeznaczenia w planie. Mediana samej ceny całkowitej pokazuje typowy budżet wejścia, a nie atrakcyjność gruntu."
				table={{
					columns: ["Kwartał", "Akty", "Mediana zł/m²", "Mediana ceny"],
					rows: plotRows.map((row) => [
						quarterLabel(row.key),
						int(row.count),
						row.median === null ? "—" : plnM2(row.median),
						row.medianTotal === null ? "—" : pln(row.medianTotal),
					]),
				}}
			>
				<ChartScope
					value={plotScope as ChartScopeValue}
					onChange={(value) => setPlotScope(value)}
				/>
				{plotRows.length > 1 ? (
					<Chart
						definition={plotDefinition}
						height={HEIGHT}
						ariaLabel="Mediana ceny działki za metr w czasie"
					/>
				) : (
					<ChartEmpty message="Za mało transakcji działkami." />
				)}
			</ChartCard>

			<ChartCard
				title="Luka ofertowa: oferta vs transakcja"
				subtitle={`Ceny ofertowe mieszkań (wtórny) vs mediana RCN (${effectiveGap.months === 0 ? "cała historia" : `${effectiveGap.months} mies.`}) · wykres: 10 miast, tabela: wszystkie`}
				interpretation="Dodatnia luka oznacza, że sprzedający chcą więcej, niż płacą kupujący — jest pole do negocjacji. Ujemna luka to rynek, na którym oferty są już wycenione ostrożnie lub dane RCN obejmują inny zasób."
				table={{
					columns: ["Miasto", "Oferta", "RCN", "Luka"],
					rows: effectiveGap.rows.map((row) => [
						row.city,
						plnM2(row.offerMedian),
						plnM2(row.rcnMedian),
						signedPercent(row.gapPct),
					]),
				}}
			>
				<ChartScope value={gapScope} onChange={(value) => setGapScope(value)} />
				{effectiveGap.rows.length > 0 ? (
					<Chart
						definition={gapDefinition}
						height={340}
						ariaLabel="Porównanie ceny ofertowej i transakcyjnej w miastach"
					/>
				) : (
					<ChartEmpty message="Brak miast z wystarczającą próbą po obu stronach." />
				)}
			</ChartCard>
		</>
	);
}
