import {
	barX,
	barY,
	colorLegend,
	defineChart,
	dot,
	group,
	linearRegressionY,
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
import {
	CHART_COLORS,
	int,
	pln,
	plnM2,
	roomLabel,
} from "#/lib/analytics/format";
import { offersQueryOptions } from "#/lib/analytics/queries";
import { countDomain } from "#/lib/analytics/scale";
import type {
	AnalyticsSearch,
	MedianPoint,
	OffersPayload,
} from "#/lib/analytics/types";
import { LAND_CATEGORY_LABELS } from "#/lib/parcel-labels";

const BAR_HEIGHT = 260;

const categoryAxis = {
	scale: () => scaleBand<string>().padding(0.16),
} as const;

function elevatorLabel(elevator: boolean | null): string {
	return elevator === true
		? "z windą"
		: elevator === false
			? "bez windy"
			: "brak danych";
}

const ELEVATOR_SERIES = ["z windą", "bez windy", "brak danych"] as const;
const ELEVATOR_COLORS = [
	CHART_COLORS[0],
	CHART_COLORS[2],
	CHART_COLORS[4],
] as const;
/** Below this many offers a year×elevator median is noise, not a market signal. */
const ELEVATOR_MIN_COUNT = 20;

/**
 * 1st-99th percentile window for the scatter. The sample contains luxury
 * outliers (huge area, extreme zł/m²) that would otherwise squeeze the whole
 * cloud into one corner of a [0, max] axis. Clamping the visible domain keeps
 * the chart readable, and computing it from the full Max sample keeps the
 * domain fixed when a year is selected.
 */
function percentile(sorted: readonly number[], fraction: number): number {
	if (sorted.length === 0) return 0;
	const index = (sorted.length - 1) * fraction;
	const lower = Math.floor(index);
	const upper = Math.ceil(index);
	const weight = index - lower;
	return sorted[lower] + (sorted[upper] - sorted[lower]) * weight;
}

/**
 * 1st-99th percentile window with a guaranteed positive width. Small or
 * near-constant samples can collapse the percentile window to a point (all
 * areas equal), so fall back to the full range and finally to a padded point:
 * a zero-width domain would clip every mark and stack all tick labels.
 */
export function percentileDomain(values: readonly number[]): [number, number] {
	const sorted = values
		.filter((value) => Number.isFinite(value))
		.sort((a, b) => a - b);
	if (sorted.length === 0) return [0, 1];
	const min = sorted[0];
	const max = sorted[sorted.length - 1];
	const low = percentile(sorted, 0.01);
	const high = percentile(sorted, 0.99);
	// Below this width, integer tick labels collide into the same text. Scale
	// it to the percentile window, not to outliers outside it.
	const minSpan = Math.max(1, Math.max(Math.abs(low), Math.abs(high)) * 0.02);
	let [start, end] = high - low >= minSpan ? [low, high] : [min, max];
	if (end - start < minSpan) {
		const center = (start + end) / 2;
		start = center - minSpan / 2;
		end = center + minSpan / 2;
	}
	const pad = (end - start) * 0.02;
	return [
		// Non-negative measures (metraż, zł/m²) keep a non-negative axis even
		// when the 2% padding would push the lower bound below zero.
		start >= 0 ? Math.max(0, start - pad) : start - pad,
		end + pad,
	];
}

/** Least-squares price/m² at `area`; null when the sample has no x spread. */
function regressionAt(
	rows: readonly { area: number; pricePerM2: number }[],
	area: number,
): number | null {
	let count = 0;
	let meanArea = 0;
	let meanPrice = 0;
	let sumAreaSquares = 0;
	let sumAreaPrice = 0;
	for (const row of rows) {
		if (!Number.isFinite(row.area) || !Number.isFinite(row.pricePerM2))
			continue;
		count += 1;
		const deltaArea = row.area - meanArea;
		meanArea += deltaArea / count;
		meanPrice += (row.pricePerM2 - meanPrice) / count;
		sumAreaSquares += deltaArea * (row.area - meanArea);
		sumAreaPrice += deltaArea * (row.pricePerM2 - meanPrice);
	}
	if (count < 2 || !(sumAreaSquares > 0)) return null;
	const slope = sumAreaPrice / sumAreaSquares;
	if (!Number.isFinite(slope)) return null;
	return meanPrice + slope * (area - meanArea);
}

/**
 * Rows the trend line is fitted on and drawn across: the central 90% of the
 * visible window. The tails carry the outliers that would tilt a least-squares
 * line out of the plot; the middle describes the bulk of the market.
 */
function trendRows(
	rows: readonly { area: number; pricePerM2: number }[],
	areaDomain: [number, number],
	priceDomain: [number, number],
) {
	const areas = rows
		.map((row) => row.area)
		.filter((area) => Number.isFinite(area))
		.sort((a, b) => a - b);
	if (areas.length === 0) return [];
	const low = Math.max(areaDomain[0], percentile(areas, 0.05));
	const high = Math.min(areaDomain[1], percentile(areas, 0.95));
	return rows.filter(
		(row) =>
			row.area >= low &&
			row.area <= high &&
			row.pricePerM2 >= priceDomain[0] &&
			row.pricePerM2 <= priceDomain[1],
	);
}

/** Extends the price window so the fitted trend line is never clipped. */
export function trendPriceDomain(
	domain: [number, number],
	trend: readonly { area: number; pricePerM2: number }[],
): [number, number] {
	const areas = trend
		.map((row) => row.area)
		.filter((area) => Number.isFinite(area));
	if (areas.length === 0) return domain;
	const predictions = [Math.min(...areas), Math.max(...areas)]
		.map((area) => regressionAt(trend, area))
		.filter(
			(value): value is number => value !== null && Number.isFinite(value),
		);
	if (predictions.length === 0) return domain;
	const low = Math.min(domain[0], ...predictions);
	const high = Math.max(domain[1], ...predictions);
	const pad = (high - low) * 0.02;
	return [low - pad, high + pad];
}

/** Year×elevator cells worth plotting: stable sample, chronological order. */
function keptYearElevatorRows(rows: OffersPayload["byYearElevator"]) {
	return [...rows]
		.filter((row) => row.count >= ELEVATOR_MIN_COUNT)
		.sort(
			(a, b) =>
				a.year - b.year ||
				ELEVATOR_SERIES.indexOf(
					elevatorLabel(a.elevator) as (typeof ELEVATOR_SERIES)[number],
				) -
					ELEVATOR_SERIES.indexOf(
						elevatorLabel(b.elevator) as (typeof ELEVATOR_SERIES)[number],
					),
		);
}

function cityChart(rows: MedianPoint[]) {
	return defineChart({
		marks: [
			barX(rows, {
				x: "median",
				y: "label",
				fill: CHART_COLORS[0],
				radius: { end: 3 },
				key: "label",
			}),
		],
		scales: {
			// Quantized from the displayed rows: a short scope still fills the
			// chart, but the axis only moves in coarse steps.
			x: {
				scale: scaleLinear().domain(countDomain(rows.map((row) => row.median))),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
			y: { scale: () => scaleBand<string>().padding(0.22) },
		},
		tooltip,
	});
}

function verticalBarChart(
	rows: { label: string; value: number }[],
	color: string,
	options?: { rotateLabels?: boolean },
) {
	return defineChart({
		marks: [
			barY(rows, {
				x: "label",
				y: "value",
				fill: color,
				radius: { end: 3 },
				key: "label",
			}),
		],
		scales: {
			x: options?.rotateLabels
				? {
						scale: () => scaleBand<string>().padding(0.16),
						axis: {
							tickLabels: {
								rotate: -45,
								anchor: "end",
								fontSize: 10,
								// Long condition names still overlap at 45°, so let
								// the layout drop colliding labels (the table keeps
								// every row).
								thin: { minGap: 4 },
							},
						},
					}
				: categoryAxis,
			// Quantized from the displayed rows, so a year slice keeps readable
			// bar heights without the axis jittering on every toggle.
			y: {
				scale: scaleLinear().domain(countDomain(rows.map((row) => row.value))),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
		},
		tooltip,
	});
}

function histogramChart(rows: { label: string; count: number }[]) {
	return defineChart({
		marks: [
			barY(rows, {
				x: "label",
				y: "count",
				fill: CHART_COLORS[0],
				radius: { end: 2 },
				key: "label",
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0.06),
				axis: {
					tickLabels: { thin: { minGap: 16 }, fontSize: 10 },
				},
			},
			y: {
				scale: scaleLinear().domain(countDomain(rows.map((row) => row.count))),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
		},
		tooltip,
	});
}

/** Scatter definition; exported so the responsive axis can be tested at widths. */
export function scatterChart(
	rows: { area: number; pricePerM2: number }[],
	trend: { area: number; pricePerM2: number }[],
	areaDomain: [number, number],
	priceDomain: [number, number],
) {
	const data = rows.map((row, index) => ({ ...row, id: index }));
	return defineChart(
		({ width }) => {
			const narrow = width < 520;
			return {
				// Outlier dots may fall outside the clamped domain; clip them to the
				// plot box instead of drawing them over the axes and margins.
				clip: true,
				marks: [
					dot(data, {
						x: "area",
						y: "pricePerM2",
						r: 2.2,
						fill: CHART_COLORS[0],
						fillOpacity: 0.45,
						key: "id",
					}),
					linearRegressionY(trend, {
						x: "area",
						y: "pricePerM2",
						stroke: CHART_COLORS[3],
						strokeWidth: 2,
						ci: 0,
					}),
				],
				scales: {
					// Fixed 1st-99th percentile window from the fallback (Max) sample
					// so both axes stay put when a year is selected. Outlier dots are
					// clipped by the plot box instead of flattening the whole cloud;
					// the price window is widened so the trend line never is.
					x: {
						scale: scaleLinear().domain(areaDomain),
						nice: false,
						axis: {
							label: "metraż (m²)",
							ticks: {
								format: (v: number) => int(v),
								count: narrow ? 4 : undefined,
							},
							tickLabels: narrow
								? { rotate: -32, anchor: "end", thin: { minGap: 8 } }
								: { thin: { minGap: 12 } },
						},
					},
					y: {
						scale: scaleLinear().domain(priceDomain),
						nice: false,
						grid: true,
						axis: { label: "zł/m²", ticks: { format: (v: number) => int(v) } },
					},
				},
			};
		},
		{ tooltip },
	);
}

function yearElevatorChart(rows: OffersPayload["byYearElevator"]) {
	const data = keptYearElevatorRows(rows).map((row) => ({
		year: String(row.year),
		series: elevatorLabel(row.elevator),
		value: row.median,
	}));
	// Fixed from the complete payload: dropping thin cells must never
	// rescale the axis (it stays comparable across filters).
	const maxMedianFull = Math.max(0, ...rows.map((row) => row.median));
	return defineChart({
		marks: [
			// Grouped bars, one group per year: a series with a single valid
			// year still renders as a bar, unlike the old one-point lines.
			barY(data, {
				x: "year",
				y: "value",
				z: "series",
				layout: group({
					padding: 0.18,
					// Explicit order keeps bar slots (and the legend) stable
					// even when a series is missing from the payload.
					scale: scaleBand<string>().domain([...ELEVATOR_SERIES]),
				}),
				radius: { end: 2 },
			}),
		],
		scales: {
			x: {
				scale: () => scaleBand<string>().padding(0.18),
				axis: { label: "rok publikacji", tickLabels: { fontSize: 10 } },
			},
			y: {
				scale: scaleLinear().domain([0, maxMedianFull * 1.05 || 1]),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
		},
		color: {
			domain: [...ELEVATOR_SERIES],
			range: [...ELEVATOR_COLORS],
			legend: colorLegend({ placement: "bottom" }),
		},
		tooltip,
	});
}

const PROPERTY_LABELS: Record<OffersPayload["propertyType"], string> = {
	flat: "mieszkania",
	house: "domy",
	plot: "działki",
	commercial: "lokale",
	garage: "garaże",
};

const OFFER_LABELS: Record<OffersPayload["offerType"], string> = {
	sale: "sprzedaż",
	rent: "najem",
	auction: "aukcja",
	lease: "dzierżawa",
};

const PLOT_BUILDABILITY_LABELS: Record<string, string> = {
	yes: "budowlana",
	no: "niebudowlana",
	unknown: "brak danych",
};

type ScopedPayload = {
	payload: OffersPayload;
	pending: boolean;
	failed: boolean;
};

type MonthScopedOffers = ScopedPayload & {
	scope: ChartScopeValue;
	setScope: (value: ChartScopeValue) => void;
};

type YearScopedOffers = ScopedPayload & {
	year: number | null;
	setYear: (year: number | null) => void;
};

/**
 * Shared per-chart scoping. `override` is null for the unscoped state, which
 * reuses the page's main payload with no extra fetch and merely disables the
 * query (the hook stays mounted). Any override refetches the offers payload
 * for the same filters plus the override, and the card reads its slice from
 * that response. While a scoped fetch runs, keepPreviousData (in the query
 * options) keeps showing the previous slice; only the first scoped fetch is
 * pending, and cards render the loading empty state (with no table rows).
 */
function useScopedPayload(
	filters: AnalyticsSearch,
	fallback: OffersPayload,
	override: Partial<AnalyticsSearch> | null,
): ScopedPayload {
	const query = useQuery({
		...offersQueryOptions({ ...filters, ...override }),
		enabled: override !== null,
	});
	return {
		payload:
			override === null || query.data === undefined ? fallback : query.data,
		pending: override !== null && query.isPending,
		failed: override !== null && query.isError,
	};
}

/**
 * Rolling-months scope (city medians card). `year` is cleared because the
 * server gives a calendar year precedence over months; otherwise a year left
 * in the URL would silently ignore the chosen window.
 */
function useMonthScopedOffers(
	filters: AnalyticsSearch,
	fallback: OffersPayload,
): MonthScopedOffers {
	const [scope, setScope] = useState<ChartScopeValue>(0);
	const scoped = useScopedPayload(
		filters,
		fallback,
		scope === 0
			? null
			: { months: scope as AnalyticsSearch["months"], year: undefined },
	);
	return { scope, setScope, ...scoped };
}

/**
 * Calendar-year scope for cross-section cards. null ("all years") reuses the
 * page payload; a picked year refetches with `year` set, which the server
 * applies instead of `months`.
 */
function useYearScopedOffers(
	filters: AnalyticsSearch,
	fallback: OffersPayload,
): YearScopedOffers {
	const [pickedYear, setYear] = useState<number | null>(null);
	// A page-filter change can remove the picked year from the data; fall
	// back to "all years" instead of leaving the select without a matching
	// option and querying a year the current filter set cannot have.
	const year =
		pickedYear !== null && fallback.years.includes(pickedYear)
			? pickedYear
			: null;
	const scoped = useScopedPayload(
		filters,
		fallback,
		year === null ? null : { year },
	);
	return { year, setYear, ...scoped };
}

/** Uniform loading/error placeholder for a scoped card with no data yet. */
function ScopedFallback({ scoped }: { scoped: ScopedPayload }) {
	return (
		<ChartEmpty
			message={
				scoped.failed
					? "Nie udało się wczytać danych dla tego zakresu."
					: "Ładowanie danych…"
			}
		/>
	);
}

export default function OfferCharts({
	data,
	filters,
}: {
	data: OffersPayload;
	filters: AnalyticsSearch;
}) {
	// City medians keeps the rolling range switch (a snapshot of "how recent"
	// across cities); the other cross-section cards use a calendar year, which
	// is the natural slice for structural breakdowns. byDecade, byCondition,
	// plot buckets/buildability/land category, coverage and the per-year
	// elevator chart always read the main (Max) payload and mount no scoped
	// query at all.
	const cityScope = useMonthScopedOffers(filters, data);
	const histogramScope = useYearScopedOffers(filters, data);
	const scatterScope = useYearScopedOffers(filters, data);
	const roomsScope = useYearScopedOffers(filters, data);
	const rentRoomsScope = useYearScopedOffers(filters, data);

	const propertyLabel = PROPERTY_LABELS[data.propertyType];
	const offerLabel = OFFER_LABELS[data.offerType];
	const isPlot = data.propertyType === "plot";
	const cityRows = cityScope.payload.cityMedians;
	const cityDefinition = useMemo(() => cityChart(cityRows), [cityRows]);
	const histogramRows = useMemo(
		() =>
			histogramScope.payload.histogram.bins.map((bin) => ({
				label: `${int(bin.from)}–${int(bin.to)}`,
				count: bin.count,
			})),
		[histogramScope.payload.histogram.bins],
	);
	const histogramDefinition = useMemo(
		() => histogramChart(histogramRows),
		[histogramRows],
	);
	const scatterRows = scatterScope.payload.scatter;
	// Display window from the full (Max) sample only, so the axes stay fixed
	// across year scopes. The trend line is fitted on the visible window and
	// the price domain is widened to contain it. Memoized with the payload.
	const scatterView = useMemo(() => {
		const areaDomain = percentileDomain(data.scatter.map((row) => row.area));
		const priceBase = percentileDomain(
			data.scatter.map((row) => row.pricePerM2),
		);
		const trend = trendRows(data.scatter, areaDomain, priceBase);
		return {
			areaDomain,
			priceDomain: trendPriceDomain(priceBase, trend),
			trend,
		};
	}, [data.scatter]);
	const scatterDefinition = useMemo(
		() =>
			scatterChart(
				scatterRows,
				scatterView.trend,
				scatterView.areaDomain,
				scatterView.priceDomain,
			),
		[scatterRows, scatterView],
	);
	const roomsRows = roomsScope.payload.byRooms;
	const roomsDefinition = useMemo(
		() =>
			verticalBarChart(
				roomsRows.map((row) => ({
					label: roomLabel(row.key),
					value: row.median,
				})),
				CHART_COLORS[0],
			),
		[roomsRows],
	);
	const rentRows = rentRoomsScope.payload.rentByRooms;
	const rentDefinition = useMemo(
		() =>
			verticalBarChart(
				rentRows.map((row) => ({
					label: roomLabel(row.key),
					value: row.median,
				})),
				CHART_COLORS[1],
			),
		[rentRows],
	);
	const conditionRows = useMemo(
		() =>
			data.byCondition.map((row) => ({
				label: row.label,
				value: row.median,
			})),
		[data.byCondition],
	);
	const conditionDefinition = useMemo(
		() =>
			verticalBarChart(conditionRows, CHART_COLORS[3], { rotateLabels: true }),
		[conditionRows],
	);
	const decadeRows = useMemo(
		() =>
			data.byDecade.map((row) => ({
				label: `${row.key}s`,
				value: row.median,
			})),
		[data.byDecade],
	);
	const decadeDefinition = useMemo(
		() => verticalBarChart(decadeRows, CHART_COLORS[4]),
		[decadeRows],
	);
	const plotBucketData = data.plotBuckets;
	const plotBucketRows = useMemo(
		() =>
			plotBucketData.map((row) => ({
				label: row.label,
				value: row.median,
			})),
		[plotBucketData],
	);
	const plotBucketDefinition = useMemo(
		() => verticalBarChart(plotBucketRows, CHART_COLORS[2]),
		[plotBucketRows],
	);
	const yearElevatorRows = data.byYearElevator;
	const yearElevatorKept = useMemo(
		() => keptYearElevatorRows(yearElevatorRows),
		[yearElevatorRows],
	);
	const yearElevatorDefinition = useMemo(
		() => yearElevatorChart(yearElevatorRows),
		[yearElevatorRows],
	);
	const totalByRoom = useMemo(
		() =>
			new Map(
				roomsScope.payload.byRoomsTotal.map((row) => [row.key, row.median]),
			),
		[roomsScope.payload.byRoomsTotal],
	);
	const plotBuildabilityData = data.byPlotBuildability;
	const plotBuildabilityRows = useMemo(
		() =>
			plotBuildabilityData.map((row) => ({
				label: PLOT_BUILDABILITY_LABELS[row.key] ?? row.key,
				value: row.median,
			})),
		[plotBuildabilityData],
	);
	const plotBuildabilityDefinition = useMemo(
		() => verticalBarChart(plotBuildabilityRows, CHART_COLORS[1]),
		[plotBuildabilityRows],
	);
	const landCategoryData = data.byLandCategory;
	const landCategoryRows = useMemo(
		() =>
			landCategoryData.map((row) => ({
				label:
					LAND_CATEGORY_LABELS[row.key as keyof typeof LAND_CATEGORY_LABELS] ??
					row.key,
				value: row.median,
			})),
		[landCategoryData],
	);
	const landCategoryDefinition = useMemo(
		() => verticalBarChart(landCategoryRows, CHART_COLORS[2]),
		[landCategoryRows],
	);
	const coverageRows = data.coverage;

	const maxHistogram = Math.max(
		...histogramScope.payload.histogram.bins.map((bin) => bin.count),
	);

	return (
		<>
			<ChartCard
				title="Mediana ceny ofertowej zł/m² — największe rynki"
				subtitle={`${offerLabel} · ${propertyLabel} · ${int(cityScope.payload.total)} ofert po filtrach`}
				badge="Oferty"
				action={
					<ChartScope value={cityScope.scope} onChange={cityScope.setScope} />
				}
				interpretation="Mediana pokazuje cenę typowego metra, odporną na pojedyncze luksusowe ogłoszenia. Wysoka mediana przy małej liczbie ofert oznacza wąski rynek — taką wycenę traktuj ostrożniej."
				table={{
					columns: ["Miasto", "Ofert", "Mediana", "P25", "P75"],
					rows:
						cityScope.pending || cityScope.failed
							? []
							: cityRows.map((row) => [
									row.label,
									int(row.count),
									plnM2(row.median),
									plnM2(row.p25),
									plnM2(row.p75),
								]),
				}}
			>
				{cityScope.pending || cityScope.failed ? (
					<ScopedFallback scoped={cityScope} />
				) : cityRows.length > 0 ? (
					<Chart
						definition={cityDefinition}
						height={420}
						ariaLabel="Mediana ceny ofertowej za metr kwadratowy w największych miastach"
					/>
				) : (
					<ChartEmpty message="Brak miast z wystarczającą liczbą ofert." />
				)}
			</ChartCard>

			<ChartCard
				title="Rozkład cen ofertowych"
				subtitle={
					histogramScope.payload.histogram.quantiles
						? `${offerLabel} · ${propertyLabel} · n = ${int(histogramScope.payload.histogram.quantiles.count)} · mediana ${plnM2(histogramScope.payload.histogram.quantiles.median)}`
						: undefined
				}
				action={
					<ChartYearSelect
						value={histogramScope.year}
						years={data.years}
						onChange={histogramScope.setYear}
					/>
				}
				interpretation="Rozkład pokazuje, czy rynek jest jednorodny, czy rozpada się na tanie i drogie segmenty. Szeroki rozrzut oznacza większe pole negocjacji i większe ryzyko trafienia w skrajną cenę."
				table={{
					columns: ["Zakres zł/m²", "Ofert"],
					rows:
						histogramScope.pending || histogramScope.failed
							? []
							: histogramRows.map((row) => [row.label, int(row.count)]),
				}}
			>
				{histogramScope.pending || histogramScope.failed ? (
					<ScopedFallback scoped={histogramScope} />
				) : maxHistogram > 0 ? (
					<Chart
						definition={histogramDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Histogram cen ofertowych za metr kwadratowy"
					/>
				) : (
					<ChartEmpty message="Brak ofert w wybranych filtrach." />
				)}
			</ChartCard>

			<ChartCard
				title="Cena a metraż"
				subtitle={`Próbka 1500 ofert · ${offerLabel} · ${propertyLabel}`}
				action={
					<ChartYearSelect
						value={scatterScope.year}
						years={data.years}
						onChange={scatterScope.setYear}
					/>
				}
				interpretation="Punkty poniżej linii trendu są tańsze, niż wynika to z metrażu — to potencjalne okazje wymagające weryfikacji. Punkty powyżej oznaczają, że płacisz za lokalizację, standard lub inne cechy poza metrażem. Osie są przycięte do 1.–99. percentyla próbki, żeby pojedyncze skrajne oferty nie spłaszczyły chmury punktów."
			>
				{scatterScope.pending || scatterScope.failed ? (
					<ScopedFallback scoped={scatterScope} />
				) : scatterRows.length > 0 ? (
					<Chart
						definition={scatterDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Rozrzut ceny za metr kwadratowy względem metrażu"
					/>
				) : (
					<ChartEmpty message="Brak danych do wykresu." />
				)}
			</ChartCard>

			{isPlot && data.plotBuckets.length > 0 ? (
				<ChartCard
					title="Działki: cena metra według wielkości"
					subtitle={`${offerLabel} · mediana zł/m² w przedziałach powierzchni`}
					interpretation="Duże działki mają niższą cenę za metr, bo kupujący płaci za całość, a nie za każdy metr. Porównuj stawkę tylko między działkami o podobnej powierzchni."
					table={{
						columns: ["Powierzchnia", "Ofert", "Mediana"],
						rows: plotBucketData.map((row) => [
							row.label,
							int(row.count),
							plnM2(row.median),
						]),
					}}
				>
					{plotBucketRows.length > 0 ? (
						<Chart
							definition={plotBucketDefinition}
							height={BAR_HEIGHT}
							ariaLabel="Mediana ceny działki za metr według przedziału powierzchni"
						/>
					) : (
						<ChartEmpty message="Brak danych." />
					)}
				</ChartCard>
			) : null}

			{isPlot && data.byPlotBuildability.length > 0 ? (
				<ChartCard
					title="Działki: cena metra według możliwości zabudowy"
					subtitle={`${offerLabel} · mediana zł/m² z oceny planistycznej`}
					interpretation="Działka budowlana ma potwierdzone przeznaczenie (opis, MPZP, plan ogólny lub plan w opracowaniu), więc jej metr jest droższy od gruntu bez takiej oceny. Różnica to w przybliżeniu premia za gotowość do budowy."
					table={{
						columns: ["Możliwość zabudowy", "Ofert", "Mediana"],
						rows: plotBuildabilityData.map((row) => [
							PLOT_BUILDABILITY_LABELS[row.key] ?? row.key,
							int(row.count),
							plnM2(row.median),
						]),
					}}
				>
					{plotBuildabilityRows.length > 0 ? (
						<Chart
							definition={plotBuildabilityDefinition}
							height={BAR_HEIGHT}
							ariaLabel="Mediana ceny działki za metr według możliwości zabudowy"
						/>
					) : (
						<ChartEmpty message="Brak danych." />
					)}
				</ChartCard>
			) : null}

			{isPlot && data.byLandCategory.length > 0 ? (
				<ChartCard
					title="Działki: cena metra według klasy gruntu"
					subtitle={`${offerLabel} · kategoria z ewidencji gruntów (EGiB)`}
					interpretation="Grunt rolny czy leśny wymaga wyłączenia z produkcji i uzyskania zgody na budowę, więc jest tańszy od gruntu zabudowanego. Porównuj oferty w tej samej kategorii, bo inaczej porównujesz różne drogi do pozwolenia."
					table={{
						columns: ["Klasa gruntu", "Ofert", "Mediana"],
						rows: landCategoryData.map((row) => [
							LAND_CATEGORY_LABELS[
								row.key as keyof typeof LAND_CATEGORY_LABELS
							] ?? row.key,
							int(row.count),
							plnM2(row.median),
						]),
					}}
				>
					{landCategoryRows.length > 0 ? (
						<Chart
							definition={landCategoryDefinition}
							height={BAR_HEIGHT}
							ariaLabel="Mediana ceny działki za metr według klasy gruntu"
						/>
					) : (
						<ChartEmpty message="Brak danych." />
					)}
				</ChartCard>
			) : null}

			<ChartCard
				title="Mediana zł/m² według liczby pokoi"
				hidden={data.byRooms.length === 0}
				subtitle={`${offerLabel} · ${propertyLabel}`}
				action={
					<ChartYearSelect
						value={roomsScope.year}
						years={data.years}
						onChange={roomsScope.setYear}
					/>
				}
				interpretation="Cena za metr zwykle spada wraz z liczbą pokoi, bo duże mieszkania mają niższą cenę jednostkową. Odwrotny układ sygnalizuje niedobór dużych mieszkań w danym rynku."
				table={{
					columns: ["Pokoje", "Ofert", "Mediana", "Mediana ceny"],
					rows:
						roomsScope.pending || roomsScope.failed
							? []
							: roomsRows.map((row) => [
									roomLabel(row.key),
									int(row.count),
									plnM2(row.median),
									pln(totalByRoom.get(row.key) ?? null),
								]),
				}}
			>
				{roomsScope.pending || roomsScope.failed ? (
					<ScopedFallback scoped={roomsScope} />
				) : roomsRows.length > 0 ? (
					<Chart
						definition={roomsDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Mediana ceny za metr w podziale na liczbę pokoi"
					/>
				) : (
					<ChartEmpty message="Brak danych." />
				)}
			</ChartCard>

			<ChartCard
				title="Najem: mediana zł/m² według liczby pokoi"
				hidden={
					data.rentByRooms.length === 0 ||
					data.offerType === "rent" ||
					data.offerType === "lease"
				}
				subtitle={`Najem · ${propertyLabel}`}
				action={
					<ChartYearSelect
						value={rentRoomsScope.year}
						years={data.years}
						onChange={rentRoomsScope.setYear}
					/>
				}
				interpretation="Czynsz za metr maleje z liczbą pokoi — większe mieszkania są relatywnie tańsze w najmie. To bezpośrednio przekłada się na rentowność najmu i wybór metrażu inwestycyjnego."
				table={{
					columns: ["Pokoje", "Ofert", "Mediana"],
					rows:
						rentRoomsScope.pending || rentRoomsScope.failed
							? []
							: rentRows.map((row) => [
									roomLabel(row.key),
									int(row.count),
									`${int(row.median)} zł/m²`,
								]),
				}}
			>
				{rentRoomsScope.pending || rentRoomsScope.failed ? (
					<ScopedFallback scoped={rentRoomsScope} />
				) : rentRows.length > 0 ? (
					<Chart
						definition={rentDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Mediana czynszu najmu za metr w podziale na liczbę pokoi"
					/>
				) : (
					<ChartEmpty message="Brak ofert najmu." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według stanu"
				hidden={data.byCondition.length === 0}
				subtitle="Tylko oferty z podanym stanem"
				interpretation="Standard podnosi cenę za metr. Różnica między „do remontu” a „wysokim standardem” w przybliżeniu pokazuje, ile rynek wycenia remont — porównuj ją z kosztem faktycznej modernizacji."
				table={{
					columns: ["Stan", "Ofert", "Mediana"],
					rows: data.byCondition.map((row) => [
						row.label,
						int(row.count),
						plnM2(row.median),
					]),
				}}
			>
				{data.byCondition.length > 0 ? (
					<Chart
						definition={conditionDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Mediana ceny za metr w podziale na stan nieruchomości"
					/>
				) : (
					<ChartEmpty message="Za mało ofert ze stanem." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² według dekady budowy"
				hidden={data.byDecade.length === 0}
				subtitle={`${offerLabel} · ${propertyLabel}`}
				interpretation="Najstarsze i najnowsze budynki wyceniane są inaczej: kamienice za lokalizację, nowe za standard i energooszczędność. Skok między dekadami pomaga ocenić premię za wiek budynku."
				table={{
					columns: ["Dekada", "Ofert", "Mediana"],
					rows: data.byDecade.map((row) => [
						`${row.key}s`,
						int(row.count),
						plnM2(row.median),
					]),
				}}
			>
				{data.byDecade.length > 0 ? (
					<Chart
						definition={decadeDefinition}
						height={220}
						ariaLabel="Mediana ceny za metr w podziale na dekadę budowy"
					/>
				) : (
					<ChartEmpty message="Za mało ofert z rokiem budowy." />
				)}
			</ChartCard>

			<ChartCard
				title="Mediana zł/m² wg roku publikacji i windy"
				hidden={data.byYearElevator.length === 0}
				subtitle={`${offerLabel} · ${propertyLabel} · rok publikacji oferty`}
				interpretation="Różnica słupków „z windą” i „bez windy” w tym samym roku to premia za windę — rosnąca premia oznacza, że rynek coraz mocniej wycenia wygodę, malejąca, że różnica się zaciera. Pokazuję tylko komórki roku i windy z co najmniej 20 ofertami. Seria „brak danych” pokazuje oferty bez informacji o windzie i nie powinna być czytana jako osobny segment budynku."
				table={{
					columns: ["Rok", "Winda", "Ofert", "Mediana"],
					rows: yearElevatorKept.map((row) => [
						String(row.year),
						elevatorLabel(row.elevator),
						int(row.count),
						plnM2(row.median),
					]),
				}}
			>
				{yearElevatorKept.length > 0 ? (
					<Chart
						definition={yearElevatorDefinition}
						height={300}
						ariaLabel="Mediana ceny za metr według roku publikacji oferty i windy"
					/>
				) : (
					<ChartEmpty message="Za mało ofert z rokiem publikacji i informacją o windzie." />
				)}
			</ChartCard>

			<ChartCard
				title="Pokrycie danych według źródła"
				subtitle={`${offerLabel} · ${propertyLabel} w bazie`}
				interpretation="Więcej ofert z danego źródła oznacza większą reprezentację w medianach. Porównuj tylko źródła z wysokim udziałem ceny i geolokalizacji — inaczej wykresy mogą być przekrzywione."
				table={{
					columns: ["Źródło", "Ofert", "Geo", "Cena"],
					rows: coverageRows.map((row) => [
						row.label,
						int(row.count),
						row.count
							? `${Math.round((row.geocoded / row.count) * 100)}%`
							: "—",
						row.count ? `${Math.round((row.priced / row.count) * 100)}%` : "—",
					]),
				}}
			>
				{coverageRows.length > 0 ? (
					<CoverageChart rows={coverageRows} />
				) : (
					<ChartEmpty message="Brak danych o źródłach." />
				)}
			</ChartCard>
		</>
	);
}

function CoverageChart({ rows }: { rows: OffersPayload["coverage"] }) {
	const data = rows.flatMap((row) => [
		{ label: row.label, series: "z ceną", value: row.priced },
		{ label: row.label, series: "z geolokalizacją", value: row.geocoded },
	]);
	const definition = useMemo(
		() =>
			defineChart({
				marks: [
					barX(data, {
						x: "value",
						y: "label",
						z: "series",
						layout: group({ padding: 0.18 }),
						radius: { end: 2 },
					}),
				],
				scales: {
					x: {
						// A zero-valued coverage row would infer a [0, 0] domain and
						// stack every tick on one pixel; quantize from the rows.
						scale: scaleLinear().domain(
							countDomain(data.map((row) => row.value)),
						),
						nice: false,
						grid: true,
						axis: { ticks: { format: (value: number) => int(value) } },
					},
					y: { scale: () => scaleBand<string>().padding(0.22) },
				},
				color: {
					range: [CHART_COLORS[0], CHART_COLORS[2]],
					legend: colorLegend({ placement: "bottom" }),
				},
				tooltip,
			}),
		[data],
	);
	return (
		<Chart
			definition={definition}
			height={320}
			ariaLabel="Pokrycie danych: liczba ofert z ceną i geolokalizacją według źródła"
		/>
	);
}
