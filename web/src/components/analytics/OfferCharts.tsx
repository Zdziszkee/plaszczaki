import {
	barX,
	barY,
	colorLegend,
	defineChart,
	dot,
	group,
	linearRegressionY,
	lineY,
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
import {
	CHART_COLORS,
	int,
	pln,
	plnM2,
	roomLabel,
} from "#/lib/analytics/format";
import { offersQueryOptions } from "#/lib/analytics/queries";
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

function cityChart(rows: MedianPoint[], maxMedianFull: number) {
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
			// Fixed from the fallback (Max) payload so the axis does not
			// rescale when a shorter scope is selected.
			x: {
				scale: scaleLinear().domain([0, maxMedianFull * 1.05 || 1]),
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
	options?: { rotateLabels?: boolean; yMaxFull?: number },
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
								rotate: -32,
								anchor: "end",
								fontSize: 10,
								thin: false,
							},
						},
					}
				: categoryAxis,
			// With yMaxFull the domain is fixed from the fallback (Max)
			// payload ([0, yMaxFull * 1.05]); without it the axis auto-scales
			// to the (always unscoped) rows.
			y:
				options?.yMaxFull !== undefined
					? {
							scale: scaleLinear().domain([0, options.yMaxFull * 1.05 || 1]),
							nice: false,
							grid: true,
							axis: { ticks: { format: (value: number) => int(value) } },
						}
					: {
							scale: scaleLinear,
							nice: true,
							grid: true,
							axis: { ticks: { format: (value: number) => int(value) } },
						},
		},
		tooltip,
	});
}

function histogramChart(
	rows: { label: string; count: number }[],
	maxBinCountFull: number,
) {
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
				scale: scaleLinear().domain([0, maxBinCountFull * 1.05 || 1]),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
		},
		tooltip,
	});
}

function scatterChart(
	rows: { area: number; pricePerM2: number }[],
	maxAreaFull: number,
	maxPricePerM2Full: number,
) {
	const data = rows.map((row, index) => ({ ...row, id: index }));
	return defineChart({
		marks: [
			dot(data, {
				x: "area",
				y: "pricePerM2",
				r: 2.2,
				fill: CHART_COLORS[0],
				fillOpacity: 0.45,
				key: "id",
			}),
			linearRegressionY(data, {
				x: "area",
				y: "pricePerM2",
				stroke: CHART_COLORS[3],
				strokeWidth: 2,
				ci: 0,
			}),
		],
		scales: {
			// Fixed from the fallback (Max) scatter sample so both axes stay
			// put when a shorter scope is selected.
			x: {
				scale: scaleLinear().domain([0, maxAreaFull || 1]),
				nice: false,
				axis: {
					label: "metraż (m²)",
					ticks: { format: (v: number) => int(v) },
				},
			},
			y: {
				scale: scaleLinear().domain([0, maxPricePerM2Full || 1]),
				nice: false,
				grid: true,
				axis: { label: "zł/m²", ticks: { format: (v: number) => int(v) } },
			},
		},
		tooltip,
	});
}

function yearElevatorChart(rows: OffersPayload["byYearElevator"]) {
	const seriesOrder = ["z windą", "bez windy", "brak danych"] as const;
	// lineY path order is input order within each group, so sort by series
	// then year to keep every line chronological.
	const data = rows
		.map((row) => ({
			year: row.year,
			series: elevatorLabel(row.elevator),
			value: row.median,
		}))
		.sort(
			(a, b) =>
				seriesOrder.indexOf(a.series as (typeof seriesOrder)[number]) -
					seriesOrder.indexOf(b.series as (typeof seriesOrder)[number]) ||
				a.year - b.year,
		);
	const maxMedianFull = Math.max(0, ...rows.map((row) => row.median));
	return defineChart({
		marks: [
			lineY(data, {
				x: "year",
				y: "value",
				z: "series",
				color: "series",
				strokeWidth: 2.5,
				points: true,
			}),
		],
		scales: {
			x: {
				scale: scaleLinear,
				nice: true,
				axis: {
					label: "rok publikacji",
					ticks: { format: (value: number) => int(value) },
				},
			},
			// Fixed from the full (only) payload: this chart has no scope
			// switch, so the domain is simply the data's maximum median.
			y: {
				scale: scaleLinear().domain([0, maxMedianFull * 1.05 || 1]),
				nice: false,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
		},
		color: {
			range: [CHART_COLORS[0], CHART_COLORS[2], CHART_COLORS[4]],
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

type ScopedOffers = {
	scope: ChartScopeValue;
	setScope: (value: ChartScopeValue) => void;
	payload: OffersPayload;
	pending: boolean;
	failed: boolean;
};

/**
 * Per-chart time scope. Scope 0 ("Max") reuses the page's main payload with
 * no extra fetch; any other scope refetches the offers payload for the same
 * filters with `months` overridden, and the card reads its slice from that
 * response. The hook is always mounted and the query merely disabled at
 * scope 0. While a scoped fetch runs, keepPreviousData (in the query
 * options) keeps showing the previous scope's slice; only the first scoped
 * fetch is pending, and cards render the loading empty state (with no table
 * rows) for it.
 */
function useScopedOffers(
	filters: AnalyticsSearch,
	fallback: OffersPayload,
): ScopedOffers {
	const [scope, setScope] = useState<ChartScopeValue>(0);
	const query = useQuery({
		...offersQueryOptions({
			...filters,
			months: scope as AnalyticsSearch["months"],
		}),
		enabled: scope !== 0,
	});
	return {
		scope,
		setScope,
		payload: scope === 0 || query.data === undefined ? fallback : query.data,
		pending: scope !== 0 && query.isPending,
		failed: scope !== 0 && query.isError,
	};
}

/** Uniform loading/error placeholder for a scoped card with no data yet. */
function ScopedFallback({ scoped }: { scoped: ScopedOffers }) {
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
	// Only these cards keep a per-chart range switch. The structural
	// cross-section cards (byDecade, byCondition, plot buckets/buildability/
	// land category, coverage and the per-year elevator trend) always read
	// the main (Max) payload from `data` and mount no scoped query at all.
	const cityScope = useScopedOffers(filters, data);
	const histogramScope = useScopedOffers(filters, data);
	const scatterScope = useScopedOffers(filters, data);
	const roomsScope = useScopedOffers(filters, data);
	const rentRoomsScope = useScopedOffers(filters, data);

	const propertyLabel = PROPERTY_LABELS[data.propertyType];
	const offerLabel = OFFER_LABELS[data.offerType];
	const isPlot = data.propertyType === "plot";
	const cityRows = cityScope.payload.cityMedians;
	// Fixed-domain sources: maxima of the fallback (Max) payload (`data`),
	// never of the scoped payload, so switching scope cannot move an axis.
	const maxCityMedianFull = Math.max(
		0,
		...data.cityMedians.map((row) => row.median),
	);
	const cityDefinition = useMemo(
		() => cityChart(cityRows, maxCityMedianFull),
		[cityRows, maxCityMedianFull],
	);
	const histogramRows = useMemo(
		() =>
			histogramScope.payload.histogram.bins.map((bin) => ({
				label: `${int(bin.from)}–${int(bin.to)}`,
				count: bin.count,
			})),
		[histogramScope.payload.histogram.bins],
	);
	const maxHistogramFull = Math.max(
		0,
		...data.histogram.bins.map((bin) => bin.count),
	);
	const histogramDefinition = useMemo(
		() => histogramChart(histogramRows, maxHistogramFull),
		[histogramRows, maxHistogramFull],
	);
	const scatterRows = scatterScope.payload.scatter;
	const maxScatterAreaFull = Math.max(
		0,
		...data.scatter.map((row) => row.area),
	);
	const maxScatterPriceFull = Math.max(
		0,
		...data.scatter.map((row) => row.pricePerM2),
	);
	const scatterDefinition = useMemo(
		() => scatterChart(scatterRows, maxScatterAreaFull, maxScatterPriceFull),
		[scatterRows, maxScatterAreaFull, maxScatterPriceFull],
	);
	const roomsRows = roomsScope.payload.byRooms;
	const maxRoomsFull = Math.max(0, ...data.byRooms.map((row) => row.median));
	const roomsDefinition = useMemo(
		() =>
			verticalBarChart(
				roomsRows.map((row) => ({
					label: roomLabel(row.key),
					value: row.median,
				})),
				CHART_COLORS[0],
				{ yMaxFull: maxRoomsFull },
			),
		[roomsRows, maxRoomsFull],
	);
	const rentRows = rentRoomsScope.payload.rentByRooms;
	const maxRentRoomsFull = Math.max(
		0,
		...data.rentByRooms.map((row) => row.median),
	);
	const rentDefinition = useMemo(
		() =>
			verticalBarChart(
				rentRows.map((row) => ({
					label: roomLabel(row.key),
					value: row.median,
				})),
				CHART_COLORS[1],
				{ yMaxFull: maxRentRoomsFull },
			),
		[rentRows, maxRentRoomsFull],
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
					<ChartScope
						value={histogramScope.scope}
						onChange={histogramScope.setScope}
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
					<ChartScope
						value={scatterScope.scope}
						onChange={scatterScope.setScope}
					/>
				}
				interpretation="Punkty poniżej linii trendu są tańsze, niż wynika to z metrażu — to potencjalne okazje wymagające weryfikacji. Punkty powyżej oznaczają, że płacisz za lokalizację, standard lub inne cechy poza metrażem."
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
					<ChartScope value={roomsScope.scope} onChange={roomsScope.setScope} />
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
					<ChartScope
						value={rentRoomsScope.scope}
						onChange={rentRoomsScope.setScope}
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
				interpretation="Rozjazd linii „z windą” i „bez windy” to premia za windę w danym roku publikacji — rosnąca premia oznacza, że rynek coraz mocniej wycenia wygodę, malejąca, że różnica się zaciera. Seria „brak danych” pokazuje oferty bez informacji o windzie i nie powinna być czytana jako osobny segment budynku."
				table={{
					columns: ["Rok", "Winda", "Ofert", "Mediana"],
					rows: [...yearElevatorRows]
						.sort(
							(a, b) =>
								a.year - b.year ||
								(a.elevator === b.elevator
									? 0
									: a.elevator === true
										? -1
										: a.elevator === null
											? 1
											: 0),
						)
						.map((row) => [
							String(row.year),
							row.elevator === null
								? "brak danych"
								: row.elevator
									? "tak"
									: "nie",
							int(row.count),
							plnM2(row.median),
						]),
				}}
			>
				{yearElevatorRows.length > 0 ? (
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
						scale: scaleLinear,
						nice: true,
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
