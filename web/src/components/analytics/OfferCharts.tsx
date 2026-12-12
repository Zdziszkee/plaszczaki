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
import { useMemo } from "react";
import ChartCard, { ChartEmpty } from "#/components/analytics/ChartCard";
import {
	CHART_COLORS,
	int,
	pln,
	plnM2,
	roomLabel,
} from "#/lib/analytics/format";
import type { MedianPoint, OffersPayload } from "#/lib/analytics/types";
import { LAND_CATEGORY_LABELS } from "#/lib/parcel-labels";

const BAR_HEIGHT = 260;

const valueAxis = {
	scale: scaleLinear,
	nice: true,
	grid: true,
	axis: { ticks: { format: (value: number) => int(value) } },
} as const;

const categoryAxis = {
	scale: () => scaleBand<string>().padding(0.16),
} as const;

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
			x: valueAxis,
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
								rotate: -32,
								anchor: "end",
								fontSize: 10,
								thin: false,
							},
						},
					}
				: categoryAxis,
			y: {
				scale: scaleLinear,
				nice: true,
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
				scale: scaleLinear,
				nice: true,
				grid: true,
				axis: { ticks: { format: (value: number) => int(value) } },
			},
		},
		tooltip,
	});
}

function scatterChart(rows: { area: number; pricePerM2: number }[]) {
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
			x: {
				scale: scaleLinear,
				nice: true,
				axis: {
					label: "metraż (m²)",
					ticks: { format: (v: number) => int(v) },
				},
			},
			y: {
				scale: scaleLinear,
				nice: true,
				grid: true,
				axis: { label: "zł/m²", ticks: { format: (v: number) => int(v) } },
			},
		},
		tooltip,
	});
}

function buildingChart(
	rows: {
		label: string;
		elevator: boolean | null;
		median: number;
		count: number;
	}[],
) {
	const elevatorLabel = (elevator: boolean | null) =>
		elevator === true
			? "z windą"
			: elevator === false
				? "bez windy"
				: "brak danych";
	const data = rows
		.filter((row) => row.count >= 20)
		.slice(0, 8)
		.flatMap((row) => [
			{
				label: row.label,
				series: elevatorLabel(row.elevator),
				value: row.median,
			},
		]);
	return defineChart({
		marks: [
			barX(data, {
				x: "value",
				y: "label",
				z: "series",
				layout: group({ padding: 0.15 }),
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
			y: { scale: () => scaleBand<string>().padding(0.2) },
		},
		color: {
			range: [CHART_COLORS[0], CHART_COLORS[2]],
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

export default function OfferCharts({ data }: { data: OffersPayload }) {
	const propertyLabel = PROPERTY_LABELS[data.propertyType];
	const offerLabel = OFFER_LABELS[data.offerType];
	const isPlot = data.propertyType === "plot";
	const cityDefinition = useMemo(
		() => cityChart(data.cityMedians),
		[data.cityMedians],
	);
	const histogramRows = useMemo(
		() =>
			data.histogram.bins.map((bin) => ({
				label: `${int(bin.from)}–${int(bin.to)}`,
				count: bin.count,
			})),
		[data.histogram.bins],
	);
	const histogramDefinition = useMemo(
		() => histogramChart(histogramRows),
		[histogramRows],
	);
	const scatterDefinition = useMemo(
		() => scatterChart(data.scatter),
		[data.scatter],
	);
	const roomsDefinition = useMemo(
		() =>
			verticalBarChart(
				data.byRooms.map((row) => ({
					label: roomLabel(row.key),
					value: row.median,
				})),
				CHART_COLORS[0],
			),
		[data.byRooms],
	);
	const rentDefinition = useMemo(
		() =>
			verticalBarChart(
				data.rentByRooms.map((row) => ({
					label: roomLabel(row.key),
					value: row.median,
				})),
				CHART_COLORS[1],
			),
		[data.rentByRooms],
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
	const plotBucketRows = useMemo(
		() =>
			data.plotBuckets.map((row) => ({
				label: row.label,
				value: row.median,
			})),
		[data.plotBuckets],
	);
	const plotBucketDefinition = useMemo(
		() => verticalBarChart(plotBucketRows, CHART_COLORS[2]),
		[plotBucketRows],
	);
	const buildingDefinition = useMemo(
		() => buildingChart(data.byBuilding),
		[data.byBuilding],
	);
	const totalByRoom = useMemo(
		() => new Map(data.byRoomsTotal.map((row) => [row.key, row.median])),
		[data.byRoomsTotal],
	);
	const plotBuildabilityRows = useMemo(
		() =>
			data.byPlotBuildability.map((row) => ({
				label: PLOT_BUILDABILITY_LABELS[row.key] ?? row.key,
				value: row.median,
			})),
		[data.byPlotBuildability],
	);
	const plotBuildabilityDefinition = useMemo(
		() => verticalBarChart(plotBuildabilityRows, CHART_COLORS[1]),
		[plotBuildabilityRows],
	);
	const landCategoryRows = useMemo(
		() =>
			data.byLandCategory.map((row) => ({
				label:
					LAND_CATEGORY_LABELS[row.key as keyof typeof LAND_CATEGORY_LABELS] ??
					row.key,
				value: row.median,
			})),
		[data.byLandCategory],
	);
	const landCategoryDefinition = useMemo(
		() => verticalBarChart(landCategoryRows, CHART_COLORS[2]),
		[landCategoryRows],
	);

	const maxHistogram = Math.max(...data.histogram.bins.map((bin) => bin.count));

	return (
		<>
			<ChartCard
				title="Mediana ceny ofertowej zł/m² — największe rynki"
				subtitle={`${offerLabel} · ${propertyLabel} · ${int(data.total)} ofert po filtrach`}
				badge="Oferty"
				interpretation="Mediana pokazuje cenę typowego metra, odporną na pojedyncze luksusowe ogłoszenia. Wysoka mediana przy małej liczbie ofert oznacza wąski rynek — taką wycenę traktuj ostrożniej."
				table={{
					columns: ["Miasto", "Ofert", "Mediana", "P25", "P75"],
					rows: data.cityMedians.map((row) => [
						row.label,
						int(row.count),
						plnM2(row.median),
						plnM2(row.p25),
						plnM2(row.p75),
					]),
				}}
			>
				{data.cityMedians.length > 0 ? (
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
					data.histogram.quantiles
						? `${offerLabel} · ${propertyLabel} · n = ${int(data.histogram.quantiles.count)} · mediana ${plnM2(data.histogram.quantiles.median)}`
						: undefined
				}
				interpretation="Rozkład pokazuje, czy rynek jest jednorodny, czy rozpada się na tanie i drogie segmenty. Szeroki rozrzut oznacza większe pole negocjacji i większe ryzyko trafienia w skrajną cenę."
				table={{
					columns: ["Zakres zł/m²", "Ofert"],
					rows: histogramRows.map((row) => [row.label, int(row.count)]),
				}}
			>
				{maxHistogram > 0 ? (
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
				interpretation="Punkty poniżej linii trendu są tańsze, niż wynika to z metrażu — to potencjalne okazje wymagające weryfikacji. Punkty powyżej oznaczają, że płacisz za lokalizację, standard lub inne cechy poza metrażem."
			>
				{data.scatter.length > 0 ? (
					<Chart
						definition={scatterDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Rozrzut ceny za metr kwadratowy względem metrażu"
					/>
				) : (
					<ChartEmpty message="Brak danych do wykresu." />
				)}
			</ChartCard>

			{isPlot && plotBucketRows.length > 0 ? (
				<ChartCard
					title="Działki: cena metra według wielkości"
					subtitle={`${offerLabel} · mediana zł/m² w przedziałach powierzchni`}
					interpretation="Duże działki mają niższą cenę za metr, bo kupujący płaci za całość, a nie za każdy metr. Porównuj stawkę tylko między działkami o podobnej powierzchni."
					table={{
						columns: ["Powierzchnia", "Ofert", "Mediana"],
						rows: data.plotBuckets.map((row) => [
							row.label,
							int(row.count),
							plnM2(row.median),
						]),
					}}
				>
					<Chart
						definition={plotBucketDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Mediana ceny działki za metr według przedziału powierzchni"
					/>
				</ChartCard>
			) : null}

			{isPlot && plotBuildabilityRows.length > 0 ? (
				<ChartCard
					title="Działki: cena metra według możliwości zabudowy"
					subtitle={`${offerLabel} · mediana zł/m² z oceny planistycznej`}
					interpretation="Działka budowlana ma potwierdzone przeznaczenie (opis, MPZP, plan ogólny lub plan w opracowaniu), więc jej metr jest droższy od gruntu bez takiej oceny. Różnica to w przybliżeniu premia za gotowość do budowy."
					table={{
						columns: ["Możliwość zabudowy", "Ofert", "Mediana"],
						rows: data.byPlotBuildability.map((row) => [
							PLOT_BUILDABILITY_LABELS[row.key] ?? row.key,
							int(row.count),
							plnM2(row.median),
						]),
					}}
				>
					<Chart
						definition={plotBuildabilityDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Mediana ceny działki za metr według możliwości zabudowy"
					/>
				</ChartCard>
			) : null}

			{isPlot && landCategoryRows.length > 0 ? (
				<ChartCard
					title="Działki: cena metra według klasy gruntu"
					subtitle={`${offerLabel} · kategoria z ewidencji gruntów (EGiB)`}
					interpretation="Grunt rolny czy leśny wymaga wyłączenia z produkcji i uzyskania zgody na budowę, więc jest tańszy od gruntu zabudowanego. Porównuj oferty w tej samej kategorii, bo inaczej porównujesz różne drogi do pozwolenia."
					table={{
						columns: ["Klasa gruntu", "Ofert", "Mediana"],
						rows: data.byLandCategory.map((row) => [
							LAND_CATEGORY_LABELS[
								row.key as keyof typeof LAND_CATEGORY_LABELS
							] ?? row.key,
							int(row.count),
							plnM2(row.median),
						]),
					}}
				>
					<Chart
						definition={landCategoryDefinition}
						height={BAR_HEIGHT}
						ariaLabel="Mediana ceny działki za metr według klasy gruntu"
					/>
				</ChartCard>
			) : null}

			<ChartCard
				title="Mediana zł/m² według liczby pokoi"
				hidden={data.byRooms.length === 0}
				subtitle={`${offerLabel} · ${propertyLabel}`}
				interpretation="Cena za metr zwykle spada wraz z liczbą pokoi, bo duże mieszkania mają niższą cenę jednostkową. Odwrotny układ sygnalizuje niedobór dużych mieszkań w danym rynku."
				table={{
					columns: ["Pokoje", "Ofert", "Mediana", "Mediana ceny"],
					rows: data.byRooms.map((row) => [
						roomLabel(row.key),
						int(row.count),
						plnM2(row.median),
						pln(totalByRoom.get(row.key) ?? null),
					]),
				}}
			>
				{data.byRooms.length > 0 ? (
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
				interpretation="Czynsz za metr maleje z liczbą pokoi — większe mieszkania są relatywnie tańsze w najmie. To bezpośrednio przekłada się na rentowność najmu i wybór metrażu inwestycyjnego."
				table={{
					columns: ["Pokoje", "Ofert", "Mediana"],
					rows: data.rentByRooms.map((row) => [
						roomLabel(row.key),
						int(row.count),
						`${int(row.median)} zł/m²`,
					]),
				}}
			>
				{data.rentByRooms.length > 0 ? (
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
				title="Mediana zł/m² według typu budynku i windy"
				hidden={data.byBuilding.length === 0}
				subtitle={`${offerLabel} · ${propertyLabel} · najczęstsze typy`}
				interpretation="Winda i typ zabudowy różnicują cenę za metr. Brak windy obniża atrakcyjność najwyższych pięter, więc mieszkania na 4. piętrze bez windy bywają wyceniane z dyskontem."
				table={{
					columns: ["Typ", "Winda", "Ofert", "Mediana"],
					rows: data.byBuilding.map((row) => [
						row.label,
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
				{data.byBuilding.length > 0 ? (
					<Chart
						definition={buildingDefinition}
						height={300}
						ariaLabel="Mediana ceny za metr według typu budynku i windy"
					/>
				) : (
					<ChartEmpty message="Za mało danych o typie budynku." />
				)}
			</ChartCard>

			<ChartCard
				title="Pokrycie danych według źródła"
				subtitle={`${offerLabel} · ${propertyLabel} w bazie`}
				interpretation="Więcej ofert z danego źródła oznacza większą reprezentację w medianach. Porównuj tylko źródła z wysokim udziałem ceny i geolokalizacji — inaczej wykresy mogą być przekrzywione."
				table={{
					columns: ["Źródło", "Ofert", "Geo", "Cena"],
					rows: data.coverage.map((row) => [
						row.label,
						int(row.count),
						row.count
							? `${Math.round((row.geocoded / row.count) * 100)}%`
							: "—",
						row.count ? `${Math.round((row.priced / row.count) * 100)}%` : "—",
					]),
				}}
			>
				{data.coverage.length > 0 ? (
					<CoverageChart rows={data.coverage} />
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
