import {
	barX,
	barY,
	colorLegend,
	defineChart,
	lineY,
	ruleY,
} from "@tanstack/charts";
import { Chart } from "@tanstack/charts/react";
import { scaleBand } from "@tanstack/charts/scales/band";
import { scaleLinear } from "@tanstack/charts/scales/linear";
import { tooltip } from "@tanstack/charts/tooltip";
import { useMemo, useState } from "react";
import ChartCard, {
	ChartEmpty,
	ChartScope,
	type ChartScopeValue,
} from "#/components/analytics/ChartCard";
import { Badge } from "#/components/ui/badge";
import {
	CHART_COLORS,
	dec,
	int,
	monthLabel,
	percent,
} from "#/lib/analytics/format";
import type {
	MacroEntryThreshold,
	MacroHousingSupply,
	MacroLandPrices,
	MacroPayload,
	MacroSeriesPoint,
} from "#/lib/analytics/types";

const HEIGHT = 260;

function cutoffPeriod(months: number): string {
	// 0 is the "max" scope: keep every point.
	if (months <= 0) return "1900-01-01";
	const cutoff = new Date(
		Date.now() - Math.round(months * 30.44 * 24 * 60 * 60 * 1000),
	);
	return cutoff.toISOString().slice(0, 10);
}

/**
 * "YYYY-MM" cutoff for the last `months` months. Anchored to the series'
 * newest point when given, so a lagging upstream (e.g. an old bond series)
 * cannot blank out the 5L/10L scopes and turn their buttons into no-ops.
 */
function cutoffMonth(months: number, latestPeriod?: string | null): string {
	if (months <= 0) return "1900-01-01";
	if (latestPeriod && latestPeriod.length >= 7) {
		const year = Number(latestPeriod.slice(0, 4));
		const month = Number(latestPeriod.slice(5, 7));
		if (Number.isFinite(year) && month >= 1 && month <= 12) {
			const date = new Date(Date.UTC(year, month - 1 - (months - 1), 1));
			return `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`;
		}
	}
	return cutoffPeriod(months).slice(0, 7);
}

const percentAxis = {
	scale: scaleLinear,
	nice: true,
	grid: true,
	axis: { ticks: { format: (value: number) => `${dec(value, 2)}%` } },
} as const;

const DAY_MS = 24 * 60 * 60 * 1000;
const MONTH_MS = 30.44 * DAY_MS;

/** "YYYY-MM" -> first of month, "YYYY-MM-DD" -> that day, both UTC ms. */
function timeMs(period: string): number {
	const year = Number(period.slice(0, 4));
	const month = Number(period.slice(5, 7));
	const day = period.length >= 10 ? Number(period.slice(8, 10)) : 1;
	return Date.UTC(year, month - 1, day);
}

function minMax(values: Iterable<number>): { min: number; max: number } | null {
	let min = Number.POSITIVE_INFINITY;
	let max = Number.NEGATIVE_INFINITY;
	for (const value of values) {
		if (!Number.isFinite(value)) continue;
		if (value < min) min = value;
		if (value > max) max = value;
	}
	return Number.isFinite(min) ? { min, max } : null;
}

/**
 * Fixed percent domain from the FULL (unsliced) series: [0, max * 1.05],
 * extended below zero only when the series itself goes negative (e.g. CPI
 * deflation), so the zero rule never clips a real value.
 */
function percentDomain(values: Iterable<number>): [number, number] {
	const range = minMax(values);
	if (!range) return [0, 1];
	const high = range.max > 0 ? range.max * 1.05 : 0;
	const low = range.min < 0 ? range.min * 1.05 : 0;
	return high > low ? [low, high] : [0, 1];
}

function fixedPercentAxis(values: Iterable<number>) {
	return {
		scale: scaleLinear().domain(percentDomain(values)),
		nice: false,
		grid: true,
		axis: { ticks: { format: (value: number) => `${dec(value, 2)}%` } },
	};
}

/** Symmetric domain around zero for the real rate, from the full series. */
function symmetricPercentAxis(values: Iterable<number>) {
	const range = minMax(values);
	const bound = range
		? Math.max(Math.abs(range.min), Math.abs(range.max)) * 1.05
		: 0;
	return {
		scale: scaleLinear().domain(bound > 0 ? [-bound, bound] : [-1, 1]),
		nice: false,
		grid: true,
		axis: { ticks: { format: (value: number) => `${dec(value, 2)}%` } },
	};
}

function fixedCountAxis(maxValue: number) {
	return {
		scale: scaleLinear().domain([0, maxValue > 0 ? maxValue * 1.05 : 1]),
		nice: false,
		grid: true,
		axis: { ticks: { format: (value: number) => int(value) } },
	};
}

function ensureWindow(
	start: number,
	end: number,
	minSpanMs: number,
): [number, number] {
	return end > start ? [start, end] : [start, start + minSpanMs];
}

function spanMonths(start: number, end: number): number {
	const s = new Date(start);
	const e = new Date(end);
	const wholeMonths =
		(e.getUTCFullYear() - s.getUTCFullYear()) * 12 +
		(e.getUTCMonth() - s.getUTCMonth());
	return wholeMonths + (e.getUTCDate() - s.getUTCDate()) / 30.44;
}

function monthLabelFromMs(ts: number): string {
	const date = new Date(ts);
	return monthLabel(
		`${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`,
	);
}

function monthTicks(start: number, end: number, yearly: boolean): number[] {
	const ticks: number[] = [];
	if (yearly) {
		const firstYear = new Date(start).getUTCFullYear();
		const lastYear = new Date(end).getUTCFullYear();
		for (let year = firstYear; year <= lastYear; year += 1) {
			const ts = Date.UTC(year, 0, 1);
			if (ts >= start && ts <= end) ticks.push(ts);
		}
	} else {
		const first = new Date(start);
		let year = first.getUTCFullYear();
		let month = first.getUTCMonth();
		for (;;) {
			const ts = Date.UTC(year, month, 1);
			if (ts > end) break;
			if (ts >= start) ticks.push(ts);
			month += 1;
			if (month > 11) {
				month = 0;
				year += 1;
			}
		}
	}
	return ticks.length > 0 ? ticks : [start];
}

/**
 * Linear time x-axis for monthly series. Ticks: year only over >36 months,
 * otherwise short month + 2-digit year (the `monthLabel` equivalent).
 */
function monthlyTimeAxis(start: number, end: number) {
	const [from, to] = ensureWindow(start, end, MONTH_MS);
	const yearly = spanMonths(from, to) > 36;
	return {
		scale: scaleLinear().domain([from, to]),
		nice: false,
		axis: {
			ticks: {
				values: monthTicks(from, to, yearly),
				format: (value: number) =>
					yearly
						? String(new Date(value).getUTCFullYear())
						: monthLabelFromMs(value),
			},
			tickLabels: { thin: { minGap: 34 }, fontSize: 10 },
		},
	};
}

/**
 * Linear time x-axis for daily WIBOR/POLSTR fixings. Ticks: month + year
 * over >90 days, otherwise DD.MM on a weekly step from the window start.
 */
function dailyTimeAxis(start: number, end: number) {
	const [from, to] = ensureWindow(start, end, DAY_MS);
	const monthly = to - from > 90 * DAY_MS;
	const values: number[] = [];
	if (monthly) {
		values.push(...monthTicks(from, to, false));
	} else {
		for (let ts = from; ts <= to; ts += 7 * DAY_MS) values.push(ts);
		if (values.length === 0) values.push(from);
	}
	return {
		scale: scaleLinear().domain([from, to]),
		nice: false,
		axis: {
			ticks: {
				values,
				format: (value: number) => {
					if (monthly) return monthLabelFromMs(value);
					const date = new Date(value);
					const day = String(date.getUTCDate()).padStart(2, "0");
					const month = String(date.getUTCMonth() + 1).padStart(2, "0");
					return `${day}.${month}`;
				},
			},
			tickLabels: { thin: { minGap: 26 }, fontSize: 10 },
		},
	};
}

// X values are epoch ms, so point the tooltip at the readable `label`
// field kept on every time-series datum instead of the raw timestamp.
const timeTooltip = {
	use: tooltip,
	items: [
		{
			channel: "x" as const,
			label: "Data",
			text: (point: { datum: unknown }) =>
				(point.datum as { label?: string }).label,
		},
		{ channel: "y" as const },
	],
};

function monthKeyOf(point: MacroSeriesPoint): string {
	return point.period.slice(0, 7);
}

function monthlyRates(macro: MacroPayload) {
	const byMonth = (
		points: MacroSeriesPoint[],
	): { month: string; value: number }[] => {
		const map = new Map<string, number>();
		for (const point of points) map.set(monthKeyOf(point), point.value);
		const months = [...map.keys()].sort();
		if (months.length === 0) return [];
		// The source carries only rate-change dates; expand the step function
		// to every month so gaps in time are not compressed on the axis.
		const result: { month: string; value: number }[] = [];
		let current = map.get(months[0]) as number;
		const end = months.at(-1) as string;
		let cursor = months[0];
		while (cursor <= end) {
			const value = map.get(cursor);
			if (value !== undefined) current = value;
			result.push({ month: cursor, value: current });
			const date = new Date(
				Date.UTC(Number(cursor.slice(0, 4)), Number(cursor.slice(5, 7)), 1),
			);
			cursor = `${date.getUTCFullYear()}-${String(date.getUTCMonth() + 1).padStart(2, "0")}`;
		}
		return result;
	};
	return {
		reference: byMonth(macro.referenceRate?.points ?? []),
	};
}

function rateChart(macro: MacroPayload, months: number) {
	const { reference } = monthlyRates(macro);
	const cutoff = cutoffMonth(months, reference.at(-1)?.month);
	const rows = reference
		.filter((row) => row.month >= cutoff)
		.map((row) => ({
			x: timeMs(row.month),
			value: row.value,
			label: monthLabel(row.month),
		}));
	const start =
		months <= 0
			? (rows[0]?.x ?? timeMs(reference[0]?.month ?? cutoff))
			: timeMs(cutoff);
	const end = rows.at(-1)?.x ?? start;

	return defineChart({
		marks: [
			lineY(rows, {
				x: "x",
				y: "value",
				stroke: CHART_COLORS[0],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: monthlyTimeAxis(start, end),
			// Fixed from the full expanded series, identical for every scope.
			y: fixedPercentAxis(reference.map((row) => row.value)),
		},
		tooltip: timeTooltip,
	});
}

function bondChart(points: MacroSeriesPoint[], months: number) {
	const cutoff = cutoffMonth(months, points.at(-1)?.period);
	const rows = points
		.filter((point) => point.period >= cutoff)
		.map((point) => ({
			x: timeMs(point.period),
			value: point.value,
			label: monthLabel(point.period.slice(0, 7)),
		}));
	const start = months <= 0 ? (rows[0]?.x ?? timeMs(cutoff)) : timeMs(cutoff);
	const end = rows.at(-1)?.x ?? start;
	return defineChart({
		marks: [
			lineY(rows, {
				x: "x",
				y: "value",
				stroke: CHART_COLORS[1],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: monthlyTimeAxis(start, end),
			// Fixed from the full unsliced series, identical for every scope.
			y: fixedPercentAxis(points.map((point) => point.value)),
		},
		tooltip: timeTooltip,
	});
}

export type BenchmarkWindow = {
	/** First visible day: the scope cutoff, or the overlap start when capped. */
	start: string;
	/** Last visible day: end of the WIBOR/POLSTR overlap. */
	end: string;
	/** Full shared window, independent of the selected scope. */
	overlapStart: string;
	overlapEnd: string;
	wiborStart: string | null;
	wiborEnd: string | null;
	/** True when the selected scope extends outside the shared window. */
	capped: boolean;
};

/**
 * Visible window for the WIBOR/POLSTR chart. Both series are drawn only where
 * they overlap (a long POLSTR line next to a short WIBOR stub would mislead),
 * but scopes shorter than that overlap slice it further by their cutoff so
 * 1M/3M/6M/1R still change the chart. Longer scopes clamp to the overlap and
 * the card subtitle explains the cap.
 */
export function benchmarkWindow(
	wiborPoints: MacroSeriesPoint[],
	polstrPoints: MacroSeriesPoint[],
	months: number,
): BenchmarkWindow | null {
	const cutoff = cutoffPeriod(months);
	const wiborSorted = [...wiborPoints].sort((a, b) =>
		a.period.localeCompare(b.period),
	);
	const polstrSorted = [...polstrPoints].sort((a, b) =>
		a.period.localeCompare(b.period),
	);
	const wiborStart = wiborSorted[0]?.period ?? null;
	const wiborEnd = wiborSorted.at(-1)?.period ?? null;
	const polstrStart = polstrSorted[0]?.period ?? null;
	const polstrEnd = polstrSorted.at(-1)?.period ?? null;
	const overlapStart =
		wiborStart !== null && polstrStart !== null
			? wiborStart > polstrStart
				? wiborStart
				: polstrStart
			: (wiborStart ?? polstrStart);
	const overlapEnd =
		wiborEnd !== null && polstrEnd !== null
			? wiborEnd < polstrEnd
				? wiborEnd
				: polstrEnd
			: (wiborEnd ?? polstrEnd);
	if (
		overlapStart === null ||
		overlapEnd === null ||
		overlapStart > overlapEnd
	) {
		return null;
	}
	const requestedStart = overlapStart > cutoff ? overlapStart : cutoff;
	// Stale fixings: a short scope can start after the last shared day. Showing
	// the tail of the overlap beats an empty chart.
	const start = requestedStart > overlapEnd ? overlapStart : requestedStart;
	return {
		start,
		end: overlapEnd,
		overlapStart,
		overlapEnd,
		wiborStart,
		wiborEnd,
		capped: requestedStart !== start || cutoff < overlapStart,
	};
}

function benchmarkChart(
	wiborPoints: MacroSeriesPoint[],
	polstrPoints: MacroSeriesPoint[],
	months: number,
) {
	const window = benchmarkWindow(wiborPoints, polstrPoints, months);
	if (!window) return null;
	const wiborSorted = [...wiborPoints].sort((a, b) =>
		a.period.localeCompare(b.period),
	);
	const polstrSorted = [...polstrPoints].sort((a, b) =>
		a.period.localeCompare(b.period),
	);
	const { start, end, overlapStart, overlapEnd } = window;
	const wibor = wiborSorted.filter(
		(point) => point.period >= start && point.period <= end,
	);
	const polstr = polstrSorted.filter(
		(point) => point.period >= start && point.period <= end,
	);

	const wiborByDate = new Map(
		wibor.map((point) => [point.period, point.value]),
	);
	const polstrByDate = new Map(
		polstr.map((point) => [point.period, point.value]),
	);
	const dates = [
		...new Set([...wiborByDate.keys(), ...polstrByDate.keys()]),
	].sort();

	const filledPolstr = new Map<string, number>();
	let lastPolstr: number | null = null;
	for (const point of polstrSorted) {
		if (point.period >= start) break;
		lastPolstr = point.value;
	}
	for (const date of dates) {
		const value = polstrByDate.get(date);
		if (value !== undefined) lastPolstr = value;
		if (lastPolstr !== null) filledPolstr.set(date, lastPolstr);
	}

	const wiborRows = dates.flatMap((date) => {
		const value = wiborByDate.get(date);
		return value === undefined ? [] : [{ x: timeMs(date), value, label: date }];
	});
	const polstrRows = dates.flatMap((date) => {
		const value = filledPolstr.get(date);
		return value === undefined ? [] : [{ x: timeMs(date), value, label: date }];
	});

	// Fixed Y domain from the full WIBOR+POLSTR overlap (never the scope
	// slice): WIBOR fixings inside the overlap, POLSTR fixings inside it, plus
	// the POLSTR value carried into the overlap start by the fill above.
	const overlapValues: number[] = wiborSorted
		.filter(
			(point) => point.period >= overlapStart && point.period <= overlapEnd,
		)
		.map((point) => point.value);
	let carried: number | null = null;
	for (const point of polstrSorted) {
		if (point.period < overlapStart) carried = point.value;
		if (point.period >= overlapStart && point.period <= overlapEnd) {
			overlapValues.push(point.value);
		}
	}
	if (carried !== null) overlapValues.push(carried);

	return {
		window,
		definition: defineChart({
			marks: [
				lineY(polstrRows, {
					x: "x",
					y: "value",
					stroke: CHART_COLORS[0],
					strokeWidth: 2,
					strokeDasharray: "4 3",
				}),
				lineY(wiborRows, {
					x: "x",
					y: "value",
					stroke: CHART_COLORS[3],
					strokeWidth: 2.5,
					points: true,
				}),
			],
			scales: {
				x: dailyTimeAxis(timeMs(start), timeMs(end)),
				y: fixedPercentAxis(overlapValues),
			},
			tooltip: timeTooltip,
		}),
	};
}

function realRateChart(
	points: MacroSeriesPoint[],
	fullPoints: MacroSeriesPoint[],
	months: number,
) {
	const rows = points.map((point) => ({
		x: timeMs(point.period),
		value: point.value,
		label: monthLabel(point.period.slice(0, 7)),
	}));
	const cutoff = cutoffMonth(months, fullPoints.at(-1)?.period);
	const start =
		months <= 0
			? (rows[0]?.x ?? timeMs(fullPoints[0]?.period ?? cutoff))
			: timeMs(cutoff);
	const end = rows.at(-1)?.x ?? start;
	return defineChart({
		marks: [
			ruleY([{}], {
				y: () => 0,
				stroke: "currentColor",
				strokeOpacity: 0.3,
				strokeDasharray: "3 3",
			}),
			lineY(rows, {
				x: "x",
				y: "value",
				stroke: CHART_COLORS[2],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: monthlyTimeAxis(start, end),
			// Symmetric domain from the full real-rate series (months=0),
			// identical for every scope.
			y: symmetricPercentAxis(fullPoints.map((point) => point.value)),
		},
		tooltip: timeTooltip,
	});
}

function cpiChart(points: MacroSeriesPoint[], months: number) {
	const cutoff = cutoffMonth(months, points.at(-1)?.period);
	const rows = points
		.filter((point) => point.period >= cutoff)
		.map((point) => ({
			x: timeMs(point.period),
			value: point.value,
			label: monthLabel(point.period.slice(0, 7)),
		}));
	const start = months <= 0 ? (rows[0]?.x ?? timeMs(cutoff)) : timeMs(cutoff);
	const end = rows.at(-1)?.x ?? start;
	return defineChart({
		marks: [
			ruleY([{}], {
				y: () => 0,
				stroke: "currentColor",
				strokeOpacity: 0.25,
				strokeDasharray: "3 3",
			}),
			lineY(rows, {
				x: "x",
				y: "value",
				stroke: CHART_COLORS[4],
				strokeWidth: 2.5,
			}),
		],
		scales: {
			x: monthlyTimeAxis(start, end),
			// Fixed from the full unsliced series, identical for every scope.
			y: fixedPercentAxis(points.map((point) => point.value)),
		},
		tooltip: timeTooltip,
	});
}

function realRateSeries(
	macro: MacroPayload | null,
	months: number,
	ratePoints: MacroSeriesPoint[],
	cpiPoints: MacroSeriesPoint[],
): MacroSeriesPoint[] {
	if (!macro) return [];
	const reference = ratePoints
		.map((point) => ({ month: point.period.slice(0, 7), value: point.value }))
		.sort((a, b) => a.month.localeCompare(b.month));
	const cpi = new Map(cpiPoints.map((point) => [point.period, point.value]));
	const cpiMonths = [...cpi.keys()].sort();
	const cutoff = cutoffMonth(months, cpiMonths.at(-1));
	const monthsList = cpiMonths.filter((month) => month >= cutoff);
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

function entryThresholdChart(rows: MacroEntryThreshold["cities"]) {
	const data = [...rows]
		.sort((a, b) => b.m2ForMedianWage - a.m2ForMedianWage)
		.slice(0, 16)
		.map((row) => ({ label: row.city, value: row.m2ForMedianWage }));
	return defineChart({
		marks: [
			barX(data, {
				x: "value",
				y: "label",
				fill: CHART_COLORS[0],
				radius: { end: 3 },
			}),
		],
		scales: {
			x: {
				scale: scaleLinear,
				nice: true,
				grid: true,
				axis: { ticks: { format: (value: number) => `${dec(value)} m²` } },
			},
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

function supplyChart(supply: MacroHousingSupply, years: number) {
	const rows = supply.history
		.filter((row) => row.completed !== null || row.permits !== null)
		.slice(-years);
	const data = rows.flatMap((row) => [
		{ label: String(row.year), series: "oddane", value: row.completed ?? 0 },
		{ label: String(row.year), series: "pozwolenia", value: row.permits ?? 0 },
	]);
	// Fixed Y domain from the full history max, identical for every scope.
	const fullMax = minMax(
		supply.history.flatMap((row) =>
			[row.completed, row.permits].filter(
				(value): value is number => value !== null,
			),
		),
	)?.max;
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
				axis: { tickLabels: { thin: { minGap: 20 }, fontSize: 10 } },
			},
			y: fixedCountAxis(fullMax ?? 0),
		},
		color: {
			range: [CHART_COLORS[0], CHART_COLORS[2]],
			legend: colorLegend({ placement: "bottom" }),
		},
		tooltip,
	});
}

function landPricesChart(rows: MacroLandPrices["voivodeships"]) {
	const data = rows.slice(0, 16);
	return defineChart({
		marks: [
			barX(
				data.map((row) => ({ ...row, value: row.medianM2 })),
				{
					x: "value",
					y: "name",
					fill: (row) =>
						row.name === "małopolskie" ? CHART_COLORS[1] : CHART_COLORS[2],
					fillOpacity: 0.85,
					radius: { end: 3 },
				},
			),
		],
		scales: {
			x: {
				scale: scaleLinear,
				nice: true,
				grid: true,
				axis: { ticks: { format: (value: number) => `${int(value)} zł` } },
			},
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

export default function MacroCharts({
	macro,
	months: defaultMonths,
}: {
	macro: MacroPayload | null;
	months: number;
}) {
	const [rateScope, setRateScope] = useState<number>(defaultMonths || 120);
	const [bondScope, setBondScope] = useState<number>(defaultMonths || 120);
	const [cpiScope, setCpiScope] = useState<number>(defaultMonths || 120);
	const [realRateScope, setRealRateScope] = useState<number>(
		defaultMonths || 120,
	);
	const [wiborScope, setWiborScope] = useState<number>(defaultMonths || 12);
	const [supplyScope, setSupplyScope] = useState<number>(120);
	const supplyYears =
		supplyScope === 0
			? Number.POSITIVE_INFINITY
			: Math.max(1, Math.round(supplyScope / 12));

	const ratesDefinition = useMemo(
		() => (macro ? rateChart(macro, rateScope) : null),
		[macro, rateScope],
	);
	const bondDefinition = useMemo(
		() =>
			macro?.bondYield ? bondChart(macro.bondYield.points, bondScope) : null,
		[macro, bondScope],
	);
	const cpiDefinition = useMemo(
		() => (macro?.cpi ? cpiChart(macro.cpi.points, cpiScope) : null),
		[macro, cpiScope],
	);
	const wiborChart = useMemo(
		() =>
			macro?.wibor || macro?.polstr
				? benchmarkChart(
						macro.wibor?.points ?? [],
						macro.polstr?.points ?? [],
						wiborScope,
					)
				: null,
		[macro, wiborScope],
	);
	const wiborDefinition = wiborChart?.definition ?? null;
	const wiborWindow = wiborChart?.window ?? null;
	const realRatePoints = useMemo(
		() =>
			realRateSeries(
				macro,
				realRateScope,
				macro?.referenceRate?.points ?? [],
				macro?.cpi?.points ?? [],
			),
		[macro, realRateScope],
	);
	// Full series (months=0) used only for the fixed symmetric Y domain.
	const realRateFullPoints = useMemo(
		() =>
			realRateSeries(
				macro,
				0,
				macro?.referenceRate?.points ?? [],
				macro?.cpi?.points ?? [],
			),
		[macro],
	);
	const realRateDefinition = useMemo(
		() =>
			realRatePoints.length > 1
				? realRateChart(realRatePoints, realRateFullPoints, realRateScope)
				: null,
		[realRatePoints, realRateFullPoints, realRateScope],
	);
	const stressDefinition = useMemo(
		() => (macro?.creditStress ? stressChart(macro.creditStress) : null),
		[macro],
	);
	const yieldDefinition = useMemo(
		() => (macro?.rentYield ? yieldChart(macro.rentYield) : null),
		[macro],
	);
	const entryThresholdDefinition = useMemo(
		() =>
			macro?.entryThreshold
				? entryThresholdChart(macro.entryThreshold.cities)
				: null,
		[macro],
	);
	const supplyDefinition = useMemo(
		() => (macro?.supply ? supplyChart(macro.supply, supplyYears) : null),
		[macro, supplyYears],
	);
	const landPricesDefinition = useMemo(
		() =>
			macro?.landPrices ? landPricesChart(macro.landPrices.voivodeships) : null,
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
	const entry = macro?.entryThreshold ?? null;
	const supply = macro?.supply ?? null;
	const land = macro?.landPrices ?? null;
	const wages = macro?.wages ?? null;
	const krakowEntry =
		entry?.cities.find((row) => row.city.startsWith("Kraków")) ??
		entry?.cities[0];

	return (
		<>
			<ChartCard
				title="Stopa referencyjna NBP"
				subtitle="Stopa referencyjna Narodowego Banku Polskiego"
				badge="Makro"
				interpretation="Stopa referencyjna wyznacza koszt pieniądza. Spadek stóp obniża ratę i podnosi zdolność kredytową, co zwykle zwiększa popyt i ceny; wzrost działa odwrotnie."
				action={
					reference !== null ? (
						<Badge variant="outline">NBP {percent(reference, 2)}</Badge>
					) : null
				}
				table={{
					columns: ["Miesiąc", "Referencyjna"],
					rows: (() => {
						if (!macro) return [];
						return monthlyRates(macro)
							.reference.slice()
							.sort((a, b) => b.month.localeCompare(a.month))
							.slice(0, 60)
							.map((row) => [monthLabel(row.month), percent(row.value)]);
					})(),
				}}
			>
				<ChartScope
					value={rateScope as ChartScopeValue}
					onChange={(value) => setRateScope(value)}
				/>
				{ratesDefinition ? (
					<Chart
						definition={ratesDefinition}
						height={HEIGHT}
						ariaLabel="Stopa referencyjna NBP w czasie"
					/>
				) : (
					<ChartEmpty message="Brak danych o stopach — odśwież za chwilę." />
				)}
				{mortgageRate !== null && mortgageRate !== undefined ? (
					<p className="text-xs text-muted-foreground">
						Mediana RRSO kredytu hipotecznego: {percent(mortgageRate, 2)} ·
						marża: {percent(macro?.mortgage?.marginMedian ?? null, 2)}
						{macro?.mortgage?.sampleSize
							? ` · n = ${macro.mortgage.sampleSize} ofert`
							: ""}
					</p>
				) : null}
			</ChartCard>

			<ChartCard
				title="WIBOR 3M i POLSTR (ostatnie fixingi)"
				subtitle={
					macro?.wibor?.latest !== null && macro?.wibor?.latest !== undefined
						? `WIBOR 3M ${percent(macro.wibor.latest, 2)} · POLSTR 3M ${percent(macro.polstr?.threeMonth ?? null, 2)} (${macro.polstr?.date ?? macro.wibor.date ?? "—"}) · dane WIBOR od ${wiborWindow?.wiborStart ?? "—"} do ${wiborWindow?.wiborEnd ?? "—"}${wiborWindow?.capped ? " · zakres ograniczony do wspólnych danych WIBOR/POLSTR" : ""}`
						: "WIBOR i POLSTR: ostatnie fixingi GPW Benchmark"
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
				<ChartScope
					value={wiborScope as ChartScopeValue}
					onChange={(value) => setWiborScope(value)}
				/>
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
				<ChartScope
					value={bondScope as ChartScopeValue}
					onChange={(value) => setBondScope(value)}
				/>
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
						? `Ostatni odczyt ${percent(cpi)} (${macro?.cpi?.period ?? "—"}) · GUS, od 1995`
						: "GUS, miesięcznie · od 1995"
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
				<ChartScope
					value={cpiScope as ChartScopeValue}
					onChange={(value) => setCpiScope(value)}
				/>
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
				<ChartScope
					value={realRateScope as ChartScopeValue}
					onChange={(value) => setRealRateScope(value)}
				/>
				{realRateDefinition ? (
					<Chart
						definition={realRateDefinition}
						height={HEIGHT}
						ariaLabel="Realna stopa procentowa: stopa NBP minus inflacja"
					/>
				) : (
					<ChartEmpty message="Brak danych do policzenia realnej stopy." />
				)}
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

			<ChartCard
				title="Próg wejścia na mieszkanie"
				subtitle={
					entry
						? `${entry.flatAreaM2 ?? 50} m² · ${entry.downPaymentPct ?? 20}% wkładu · ${entry.termYears ?? 25} lat${wages?.medianPln ? ` · mediana pensji ${int(wages.medianPln)} zł` : ""}`
						: "Wymagany dochód i rata dla 50 m²"
				}
				hidden={!entry || entry.cities.length === 0}
				interpretation="Słupek pokazuje, ile metrów kwadratowych kupisz za medianę pensji brutto w danym mieście. Im wyżej, tym łatwiej o kredyt: niższa wymagana pensja i mniejsza rata względem dochodów."
				action={
					krakowEntry ? (
						<Badge variant="outline">
							Kraków {dec(krakowEntry.m2ForMedianWage)} m²
						</Badge>
					) : null
				}
				table={{
					columns: [
						"Miasto",
						"Wymagany dochód",
						"Rata",
						"Pensja powyżej",
						"m² za pensję",
					],
					rows: (entry?.cities ?? []).map((row) => [
						row.city,
						`${int(row.requiredGrossMonthly)} zł`,
						`${int(row.installment)} zł`,
						percent(row.employeesAbovePct, 0),
						`${dec(row.m2ForMedianWage)} m²`,
					]),
				}}
			>
				{entryThresholdDefinition ? (
					<Chart
						definition={entryThresholdDefinition}
						height={380}
						ariaLabel="Liczba metrów kwadratowych kupowanych za medianę pensji w miastach"
					/>
				) : (
					<ChartEmpty message="Brak danych o progu wejścia." />
				)}
			</ChartCard>

			<ChartCard
				title="Podaż mieszkań i demografia"
				subtitle={
					supply?.poland
						? `GUS BDL · ${int(supply.poland.dwellingsPer1000)} mieszkań / 1000 osób · ${dec(supply.poland.personsPerDwelling, 2)} osoby / mieszkanie`
						: "GUS BDL: mieszkania oddane, pozwolenia, ludność"
				}
				hidden={!supply || supply.history.length === 0}
				interpretation="Pozwolenia wyprzedzają podaż o rok–dwa, a liczba mieszkań na 1000 osób i prognoza ludności pokazują, czy rynek będzie się kurczył. Spadek ludności przy rosnącej podaży to słabszy popyt w przyszłości."
				action={
					supply?.poland?.populationForecast?.year2040 !== null &&
					supply?.poland?.populationForecast?.year2040 !== undefined ? (
						<Badge variant="outline">
							2040:{" "}
							{dec((supply.poland.populationForecast.year2040 ?? 0) / 1e6)} mln
						</Badge>
					) : null
				}
				table={{
					columns: ["Rok", "Oddane", "Pozwolenia", "Ludność"],
					rows: [...(supply?.history ?? [])]
						.slice(-supplyYears)
						.reverse()
						.map((row) => [
							String(row.year),
							int(row.completed),
							int(row.permits),
							row.population === null
								? "—"
								: `${dec(row.population / 1e6)} mln`,
						]),
				}}
			>
				<ChartScope
					value={supplyScope as ChartScopeValue}
					onChange={(value) => setSupplyScope(value)}
					scopes={[
						{ value: 36, label: "3L" },
						{ value: 60, label: "5L" },
						{ value: 120, label: "10L" },
						{ value: 0, label: "Max" },
					]}
				/>
				{supplyDefinition ? (
					<Chart
						definition={supplyDefinition}
						height={320}
						ariaLabel="Mieszkania oddane i pozwolenia na budowę według roku"
					/>
				) : (
					<ChartEmpty message="Brak danych o podaży mieszkań." />
				)}
			</ChartCard>

			<ChartCard
				title="Ceny działek budowlanych"
				subtitle={
					land?.country
						? `RCN · 12 miesięcy · mediana krajowa ${int(land.country.medianM2)} zł/m² (${int(land.country.transactions)} transakcji)`
						: "RCN: mediana zł/m² gruntów budowlanych"
				}
				hidden={!land || land.voivodeships.length === 0}
				interpretation="Cena metra działki budowlanej zależy od uzbrojenia, planu i lokalizacji. Małopolskie na tle kraju pokazuje premię lub dyskonto lokalnego rynku; P25–P75 w tabeli to realny przedział cen, nie pojedyncza średnia."
				table={{
					columns: ["Województwo", "Mediana", "P25", "P75", "Transakcje"],
					rows: (land?.voivodeships ?? []).map((row) => [
						row.name,
						`${int(row.medianM2)} zł/m²`,
						`${int(row.p25M2)} zł/m²`,
						`${int(row.p75M2)} zł/m²`,
						int(row.transactions),
					]),
				}}
			>
				{landPricesDefinition ? (
					<Chart
						definition={landPricesDefinition}
						height={380}
						ariaLabel="Mediana ceny metra działki budowlanej według województwa"
					/>
				) : (
					<ChartEmpty message="Brak danych o cenach działek." />
				)}
			</ChartCard>
		</>
	);
}
