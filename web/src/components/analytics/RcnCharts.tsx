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
	ChartYearSelect,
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
import { countDomain, niceCeil } from "#/lib/analytics/scale";
import type {
	AnalyticsSearch,
	GapPayload,
	HistogramPayload,
	MedianPoint,
	RcnPayload,
} from "#/lib/analytics/types";

const HEIGHT = 280;

const EMPTY_HISTOGRAM: HistogramPayload = {
	bins: [],
	quantiles: null,
	binWidth: 0,
};

/** Empty-state copy for a cross-section card with its own year query. */
function yearEmptyMessage(
	year: number | null,
	query: { isPending: boolean; isError: boolean },
	noData: string,
): string {
	if (year !== null && query.isPending) return "Ładowanie danych roku…";
	if (year !== null && query.isError)
		return "Nie udało się pobrać danych roku.";
	return noData;
}

/**
 * Quantized value axis for the displayed rows. The domain follows the visible
 * slice (a single year must still fill the chart), but only in coarse
 * 1/2/2.5/5 steps (see `countDomain`), so switching scopes does not jitter it.
 */
function valueAxis(
	values: Iterable<number>,
	format: (value: number) => string = (value) => int(value),
) {
	return {
		scale: scaleLinear().domain(countDomain(values)),
		nice: false,
		grid: true,
		axis: { ticks: { format } },
	};
}

/** Epoch ms of the first day of a `YYYY-MM` month key, or null if malformed. */
function monthTime(key: string): number | null {
	const match = /^(\d{4})-(\d{2})$/.exec(key);
	if (!match) return null;
	const month = Number(match[2]);
	if (month < 1 || month > 12) return null;
	return Date.UTC(Number(match[1]), month - 1, 1);
}

/** Epoch ms of the first month of a `YYYY Qn` quarter key, or null if malformed. */
function quarterTime(key: string): number | null {
	const match = /^(\d{4}) Q([1-4])$/.exec(key);
	if (!match) return null;
	return Date.UTC(Number(match[1]), (Number(match[2]) - 1) * 3, 1);
}

function addMonths(time: number, delta: number): number {
	const date = new Date(time);
	return Date.UTC(date.getUTCFullYear(), date.getUTCMonth() + delta, 1);
}

/** Calendar months between two month-aligned timestamps. */
function monthSpan(start: number, end: number): number {
	const first = new Date(start);
	const last = new Date(end);
	return (
		(last.getUTCFullYear() - first.getUTCFullYear()) * 12 +
		(last.getUTCMonth() - first.getUTCMonth())
	);
}

function monthKeyFromTime(time: number): string {
	const date = new Date(time);
	return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`;
}

function quarterKeyFromTime(time: number): string {
	const date = new Date(time);
	return `${date.getUTCFullYear()} Q${Math.floor(date.getUTCMonth() / 3) + 1}`;
}

function monthTimeLabel(time: number): string {
	return monthLabel(monthKeyFromTime(time));
}

function quarterTimeLabel(time: number): string {
	return quarterLabel(quarterKeyFromTime(time));
}

/**
 * Linear time axis over epoch-ms point times. The domain is the selected
 * slice's own window [first point, last point] (for Max that is the full
 * history), so points sit at their real time and missing months stay gaps.
 * Tick candidates are actual point times on a calendar-aligned step
 * (epoch-month index divisible by the step): monthly for short spans,
 * quarterly steps mid-span, yearly (January) beyond 36 months. Labels are
 * year-only beyond 36 months and monthLabel (short month + 2-digit year)
 * at or below that.
 */
function timeAxis(times: readonly number[]) {
	const points = [
		...new Set(times.filter((time) => Number.isFinite(time))),
	].sort((a, b) => a - b);
	const start = points.at(0);
	if (start === undefined) {
		return {
			domain: [0, 1] as [number, number],
			ticks: [0, 1],
			format: (value: number) => monthTimeLabel(value),
		};
	}
	const last = points.at(-1) ?? start;
	const domain: [number, number] = [
		start,
		last > start ? last : addMonths(start, 1),
	];
	const span = monthSpan(start, last);
	const format =
		span > 36
			? (value: number) => String(new Date(value).getUTCFullYear())
			: (value: number) => monthTimeLabel(value);
	const stepMonths = span > 36 ? 12 : Math.max(1, Math.ceil(span / 12));
	const aligned = points.filter((time) => {
		const date = new Date(time);
		return (date.getUTCFullYear() * 12 + date.getUTCMonth()) % stepMonths === 0;
	});
	const ticks = aligned.length >= 2 ? aligned : [start];
	if (ticks.length < 2 && points.length > 1) {
		let next = addMonths(start, stepMonths);
		for (const time of points) {
			if (time >= next) {
				ticks.push(time);
				next = addMonths(time, stepMonths);
			}
		}
	}
	return { domain, ticks, format };
}

function timeXAxis(times: readonly number[], minGap = 24) {
	const axis = timeAxis(times);
	return {
		scale: scaleLinear().domain(axis.domain),
		nice: false,
		axis: {
			ticks: { values: axis.ticks, format: axis.format },
			tickLabels: { thin: { minGap }, fontSize: 10 },
		},
	};
}

/**
 * Tooltip for time-x charts: the default tooltip would print the raw
 * epoch-ms x value, so the x channel formats the timestamp back to a
 * month/quarter label. The y channel keeps its default raw-value row.
 */
function timeTooltip(formatTime: (time: number) => string) {
	return {
		use: tooltip,
		items: [
			{
				channel: "x" as const,
				text: (point: { xValue: unknown }) =>
					typeof point.xValue === "number"
						? formatTime(point.xValue)
						: undefined,
			},
			{ channel: "y" as const },
		],
	};
}

function monthlyChart(points: MedianPoint[], values: Iterable<number>) {
	const rows = points.flatMap((point) => {
		const time = monthTime(point.key);
		return time === null
			? []
			: [{ time, median: point.median, count: point.count }];
	});
	return defineChart({
		marks: [
			lineY(rows, {
				x: "time",
				y: "median",
				stroke: CHART_COLORS[0],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: timeXAxis(
				rows.map((row) => row.time),
				24,
			),
			y: valueAxis(values),
		},
		tooltip: timeTooltip(monthTimeLabel),
	});
}

function quarterlyChart(
	points: RcnPayload["quarterly"],
	values: Iterable<number>,
) {
	const rows = points.flatMap((point) => {
		const time = quarterTime(point.key);
		return time === null ? [] : [{ ...point, time }];
	});
	const primary = rows
		.filter((point) => point.primary !== null)
		.map((point) => ({
			time: point.time,
			value: point.primary as number,
		}));
	const secondary = rows
		.filter((point) => point.secondary !== null)
		.map((point) => ({
			time: point.time,
			value: point.secondary as number,
		}));
	return defineChart({
		marks: [
			lineY(primary, {
				x: "time",
				y: "value",
				stroke: CHART_COLORS[1],
				strokeWidth: 2.5,
				points: true,
			}),
			lineY(secondary, {
				x: "time",
				y: "value",
				stroke: CHART_COLORS[0],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: timeXAxis(
				rows.map((row) => row.time),
				30,
			),
			y: valueAxis(values),
		},
		tooltip: timeTooltip(quarterTimeLabel),
	});
}

/**
 * Volume keeps a band x by month label (one group of bars per month). The y
 * domain follows the displayed slice, quantized by `countDomain`: the
 * per-series maximum of the visible months, not their per-month sum. Bars are
 * grouped per series (explicit `group` layout; the library would otherwise
 * stack them by default), so each bar spans [0, value] and the per-series max
 * keeps every series comparable without compressing them under a summed total.
 */
function volumeChart(points: RcnPayload["volume"], values: Iterable<number>) {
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
				layout: group({ padding: 0.12 }),
				radius: { end: 1 },
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0.12),
				axis: { tickLabels: { thin: { minGap: 24 }, fontSize: 10 } },
			},
			y: valueAxis(values),
		},
		color: {
			range: CHART_COLORS.slice(0, 4),
			legend: colorLegend({ placement: "bottom" }),
		},
		tooltip,
	});
}

function histogramChart(
	bins: HistogramPayload["bins"],
	values: Iterable<number>,
) {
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
			y: valueAxis(values),
		},
		tooltip,
	});
}

function countyChart(rows: MedianPoint[], values: Iterable<number>) {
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
			x: valueAxis(values),
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

function plotChart(
	points: RcnPayload["plotQuarterly"],
	values: Iterable<number>,
) {
	const rows = points.flatMap((point) => {
		const time = quarterTime(point.key);
		return point.median === null || time === null
			? []
			: [{ time, value: point.median }];
	});
	const times = points.flatMap((point) => {
		const time = quarterTime(point.key);
		return time === null ? [] : [time];
	});
	return defineChart({
		marks: [
			lineY(rows, {
				x: "time",
				y: "value",
				stroke: CHART_COLORS[4],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: timeXAxis(times, 30),
			y: valueAxis(values),
		},
		tooltip: timeTooltip(quarterTimeLabel),
	});
}

function roomsChart(rows: MedianPoint[], values: Iterable<number>) {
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
			y: valueAxis(values),
		},
		tooltip,
	});
}

function monthlyTotalChart(points: MedianPoint[], values: Iterable<number>) {
	const data = points.flatMap((point) => {
		const time = monthTime(point.key);
		return time === null ? [] : [{ time, value: point.median }];
	});
	return defineChart({
		marks: [
			lineY(data, {
				x: "time",
				y: "value",
				stroke: CHART_COLORS[2],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: timeXAxis(
				data.map((row) => row.time),
				24,
			),
			y: valueAxis(values),
		},
		tooltip: timeTooltip(monthTimeLabel),
	});
}

function marketShareChart(rows: RcnPayload["marketShare"]) {
	const data = rows.flatMap((row) => {
		const time = quarterTime(row.key);
		return time === null ? [] : [{ time, value: row.sharePrimaryPct }];
	});
	return defineChart({
		marks: [
			lineY(data, {
				x: "time",
				y: "value",
				stroke: CHART_COLORS[1],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: timeXAxis(
				data.map((row) => row.time),
				30,
			),
			y: {
				scale: scaleLinear().domain([0, 100]),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => `${int(value)}%` } },
			},
		},
		tooltip: timeTooltip(quarterTimeLabel),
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
			x: valueAxis(data.map((row) => row.value)),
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
		const time = monthTime(point.key);
		if (previous === undefined || previous === 0 || time === null) return [];
		return [
			{
				key: point.key,
				time,
				value: Math.round((point.median / previous - 1) * 1000) / 10,
			},
		];
	});
}

function yoyChart(rows: { time: number; value: number }[], boundFull: number) {
	const bound = boundFull > 0 ? niceCeil(boundFull * 1.05) : 1;
	return defineChart({
		marks: [
			ruleY([{}], {
				y: () => 0,
				stroke: "currentColor",
				strokeOpacity: 0.3,
				strokeDasharray: "3 3",
			}),
			lineY(rows, {
				x: "time",
				y: "value",
				stroke: CHART_COLORS[3],
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: timeXAxis(
				rows.map((row) => row.time),
				24,
			),
			y: {
				scale: scaleLinear().domain([-bound, bound]),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => `${int(value)}%` } },
			},
		},
		tooltip: timeTooltip(monthTimeLabel),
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
	/**
	 * Value domains follow the rows a chart actually displays (quantized to
	 * stable steps by `countDomain`), so a sliced scope keeps a readable axis.
	 * The gap chart has no slice in `data`: it displays the refetched scoped
	 * rows and derives its domain from the same top rows. Volume uses the
	 * per-series maximum (see volumeChart).
	 */
	const yoyRows = useMemo(() => yoySeries(data.monthly), [data.monthly]);

	const monthlyDefinition = useMemo(
		() =>
			monthlyChart(
				monthlyRows,
				monthlyRows.map((point) => point.median),
			),
		[monthlyRows],
	);
	const quarterlyDefinition = useMemo(
		() =>
			quarterlyChart(
				quarterlyRows,
				quarterlyRows.flatMap((point) => [
					...(point.primary === null ? [] : [point.primary]),
					...(point.secondary === null ? [] : [point.secondary]),
				]),
			),
		[quarterlyRows],
	);
	const [totalScope, setTotalScope] = useState<number>(12);
	const [shareScope, setShareScope] = useState<number>(120);
	const [volumeScope, setVolumeScope] = useState<number>(12);
	const [plotScope, setPlotScope] = useState<number>(120);
	const [yoyScope, setYoyScope] = useState<number>(12);
	// Cross-section cards aggregate over the whole payload window, so they
	// cannot be sliced client-side: picking a year refetches the RCN payload
	// for that calendar year and reads only its own slice. "All years" (null)
	// reuses the main payload and fetches nothing. Queries sharing
	// filters+year dedupe into one cache entry in TanStack Query.
	const [roomsYear, setRoomsYear] = useState<number | null>(null);
	const [areaYear, setAreaYear] = useState<number | null>(null);
	const [countiesYear, setCountiesYear] = useState<number | null>(null);
	const [histogramYear, setHistogramYear] = useState<number | null>(null);
	const [gapScope, setGapScope] = useState<ChartScopeValue>(12);
	const roomsQuery = useQuery({
		...rcnQueryOptions({ ...filters, year: roomsYear ?? undefined }),
		enabled: roomsYear !== null,
	});
	const areaQuery = useQuery({
		...rcnQueryOptions({ ...filters, year: areaYear ?? undefined }),
		enabled: areaYear !== null,
	});
	const countiesQuery = useQuery({
		...rcnQueryOptions({ ...filters, year: countiesYear ?? undefined }),
		enabled: countiesYear !== null,
	});
	const histogramQuery = useQuery({
		...rcnQueryOptions({ ...filters, year: histogramYear ?? undefined }),
		enabled: histogramYear !== null,
	});
	const gapQuery = useQuery(
		gapQueryOptions({
			...filters,
			months: gapScope as AnalyticsSearch["months"],
		}),
	);
	const roomsRows =
		roomsYear === null ? data.rooms : (roomsQuery.data?.rooms ?? []);
	const areaRows =
		areaYear === null ? data.areaBuckets : (areaQuery.data?.areaBuckets ?? []);
	const countiesRows =
		countiesYear === null
			? data.counties
			: (countiesQuery.data?.counties ?? []);
	const effectiveHistogram =
		histogramYear === null
			? data.histogram
			: (histogramQuery.data?.histogram ?? EMPTY_HISTOGRAM);
	const effectiveHistogramTotal =
		histogramYear === null
			? data.histogramTotal
			: (histogramQuery.data?.histogramTotal ?? EMPTY_HISTOGRAM);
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
	// Max shows every recorded month, so the subtitle names the actual span.
	const volumeFirstYear = data.volume.at(0)?.key.slice(0, 4);
	const volumeLastYear = data.volume.at(-1)?.key.slice(0, 4);
	const plotRows = useMemo(
		() => sliceQuarterly(data.plotQuarterly, plotScope),
		[data.plotQuarterly, plotScope],
	);
	const volumeDefinition = useMemo(
		() =>
			volumeChart(
				volumeRows,
				volumeRows.flatMap((point) => [
					point.flat,
					point.plot,
					point.building,
					point.premises,
				]),
			),
		[volumeRows],
	);
	const priceHistogramDefinition = useMemo(
		() =>
			histogramChart(
				effectiveHistogram.bins,
				effectiveHistogram.bins.map((bin) => bin.count),
			),
		[effectiveHistogram.bins],
	);
	const totalHistogramDefinition = useMemo(
		() =>
			histogramChart(
				effectiveHistogramTotal.bins,
				effectiveHistogramTotal.bins.map((bin) => bin.count),
			),
		[effectiveHistogramTotal.bins],
	);
	const countyDefinition = useMemo(
		() =>
			countyChart(
				countiesRows,
				countiesRows.map((row) => row.median),
			),
		[countiesRows],
	);
	const roomsDefinition = useMemo(
		() =>
			roomsChart(
				roomsRows,
				roomsRows.map((row) => row.median),
			),
		[roomsRows],
	);
	const totalDefinition = useMemo(
		() =>
			monthlyTotalChart(
				totalRows,
				totalRows.map((row) => row.median),
			),
		[totalRows],
	);
	const shareDefinition = useMemo(
		() => marketShareChart(shareRows),
		[shareRows],
	);
	const plotDefinition = useMemo(
		() =>
			plotChart(
				plotRows,
				plotRows.flatMap((row) => (row.median === null ? [] : [row.median])),
			),
		[plotRows],
	);
	const gapDefinition = useMemo(
		() => gapChart(effectiveGap.rows),
		[effectiveGap.rows],
	);
	const yoyScopedRows = useMemo(
		() => sliceMonthly(yoyRows, yoyScope),
		[yoyRows, yoyScope],
	);
	const yoyDefinition = useMemo(
		() =>
			yoyChart(
				yoyScopedRows,
				Math.max(0, ...yoyScopedRows.map((row) => Math.abs(row.value))),
			),
		[yoyScopedRows],
	);
	const areaDefinition = useMemo(
		() =>
			roomsChart(
				areaRows,
				areaRows.map((row) => row.median),
			),
		[areaRows],
	);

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
				{monthlyRows.length > 0 ? (
					<Chart
						definition={monthlyDefinition}
						height={HEIGHT}
						ariaLabel="Mediana ceny transakcyjnej mieszkania za metr w czasie"
					/>
				) : (
					<ChartEmpty message="Brak danych miesięcznych w wybranym zakresie." />
				)}
			</ChartCard>

			<ChartCard
				title="Dynamika cen transakcyjnych (rok do roku)"
				subtitle="Zmiana mediany zł/m² względem tego samego miesiąca rok wcześniej"
				hidden={yoyRows.length === 0}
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
				{yoyScopedRows.length > 0 ? (
					<Chart
						definition={yoyDefinition}
						height={HEIGHT}
						ariaLabel="Roczna zmiana mediany ceny transakcyjnej za metr"
					/>
				) : (
					<ChartEmpty message="Brak danych do porównania rok do roku." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana ceny całkowitej transakcji"
				subtitle={`Mieszkania · ${data.prices === "real" ? "ceny realne (CPI)" : "ceny nominalne"} · miesięcznie`}
				hidden={data.monthlyTotal.length === 0}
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
				{totalRows.length > 0 ? (
					<Chart
						definition={totalDefinition}
						height={HEIGHT}
						ariaLabel="Mediana całkowitej ceny transakcji mieszkania w czasie"
					/>
				) : (
					<ChartEmpty message="Brak danych miesięcznych w wybranym zakresie." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według liczby pokoi"
				subtitle="Akty notarialne"
				hidden={data.rooms.length === 0}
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
				<ChartYearSelect
					value={roomsYear}
					years={data.years}
					onChange={setRoomsYear}
				/>
				{roomsRows.length > 0 ? (
					<Chart
						definition={roomsDefinition}
						height={HEIGHT}
						ariaLabel="Mediana ceny transakcyjnej za metr według liczby pokoi"
					/>
				) : (
					<ChartEmpty
						message={yearEmptyMessage(
							roomsYear,
							roomsQuery,
							"Brak transakcji w wybranym roku.",
						)}
					/>
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według powierzchni"
				subtitle="Akty notarialne · przedziały metrażu"
				hidden={data.areaBuckets.length === 0}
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
				<ChartYearSelect
					value={areaYear}
					years={data.years}
					onChange={setAreaYear}
				/>
				{areaRows.length > 0 ? (
					<Chart
						definition={areaDefinition}
						height={HEIGHT}
						ariaLabel="Mediana ceny transakcyjnej za metr według przedziału powierzchni"
					/>
				) : (
					<ChartEmpty
						message={yearEmptyMessage(
							areaYear,
							areaQuery,
							"Brak transakcji w wybranym roku.",
						)}
					/>
				)}
			</ChartCard>

			<ChartCard
				title="Udział rynku pierwotnego w transakcjach"
				subtitle="Mieszkania · kwartalnie"
				hidden={data.marketShare.length === 0}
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
				{shareRows.length > 0 ? (
					<Chart
						definition={shareDefinition}
						height={HEIGHT}
						ariaLabel="Udział rynku pierwotnego w transakcjach mieszkaniami"
					/>
				) : (
					<ChartEmpty message="Brak danych kwartalnych." />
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
				{quarterlyRows.length > 0 ? (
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
				subtitle={`Miesięcznie · każda transakcja liczona raz, według typu głównego (mieszkanie, działka, budynek, lokal) · Max: wszystkie zarejestrowane lata${volumeFirstYear && volumeLastYear ? ` (${volumeFirstYear}–${volumeLastYear})` : ""}`}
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
					// With no quantiles every bin is empty: hide the all-zero
					// table so it matches the empty chart.
					rows: histogram.quantiles ? histogramRows : [],
				}}
			>
				<ChartYearSelect
					value={histogramYear}
					years={data.years}
					onChange={setHistogramYear}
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
					<ChartEmpty
						message={yearEmptyMessage(
							histogramYear,
							histogramQuery,
							"Brak transakcji w wybranych filtrach.",
						)}
					/>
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
				<ChartYearSelect
					value={countiesYear}
					years={data.years}
					onChange={setCountiesYear}
				/>
				{countiesRows.length > 0 ? (
					<Chart
						definition={countyDefinition}
						height={420}
						ariaLabel="Mediana ceny transakcyjnej za metr według powiatu"
					/>
				) : (
					<ChartEmpty
						message={yearEmptyMessage(
							countiesYear,
							countiesQuery,
							"Za mało transakcji w powiatach.",
						)}
					/>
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
				{plotRows.length > 0 ? (
					<Chart
						definition={plotDefinition}
						height={HEIGHT}
						ariaLabel="Mediana ceny działki za metr w czasie"
					/>
				) : (
					<ChartEmpty message="Brak transakcji działkami." />
				)}
			</ChartCard>

			<ChartCard
				title="Luka ofertowa: oferta vs transakcja"
				subtitle={`Ceny ofertowe mieszkań (wtórny) vs mediana RCN (${filters.year ? `rok ${filters.year}` : gapScope === 0 ? "cała historia" : `${gapScope} mies.`}) · wykres: 10 miast, tabela: wszystkie`}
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
