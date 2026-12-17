import { useQuery } from "@tanstack/react-query";
import { createFileRoute, stripSearchParams } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import KpiStrip from "#/components/analytics/KpiStrip";
import MacroCharts from "#/components/analytics/MacroCharts";
import OfferCharts from "#/components/analytics/OfferCharts";
import RcnCharts from "#/components/analytics/RcnCharts";
import { Badge } from "#/components/ui/badge";
import { Skeleton } from "#/components/ui/skeleton";
import { int } from "#/lib/analytics/format";
import { parseAnalyticsSearch } from "#/lib/analytics/params";
import {
	gapQueryOptions,
	macroQueryOptions,
	offersQueryOptions,
	rcnQueryOptions,
} from "#/lib/analytics/queries";
import {
	type AnalyticsSearch,
	DEFAULT_ANALYTICS_SEARCH,
	MACRO_ATTRIBUTION,
} from "#/lib/analytics/types";
import { RCN_ATTRIBUTION } from "#/lib/rcn-comparables";

export const Route = createFileRoute("/analizy")({
	validateSearch: (search: Record<string, unknown>): AnalyticsSearch =>
		parseAnalyticsSearch(search),
	search: {
		middlewares: [stripSearchParams(DEFAULT_ANALYTICS_SEARCH)],
	},
	loaderDeps: ({ search }) => search,
	loader: ({ context, deps }) => {
		// Start the payload builds without blocking the first byte: the page
		// shell renders immediately and the charts stream in from the query
		// cache. Awaiting here made every cold load wait seconds for SQL.
		const mainFilters = { ...deps, months: 0 as const };
		void context.queryClient.prefetchQuery(offersQueryOptions(mainFilters));
		void context.queryClient.prefetchQuery(rcnQueryOptions(mainFilters));
		void context.queryClient.prefetchQuery(
			gapQueryOptions({ ...mainFilters, months: 12 as const }),
		);
		return {};
	},
	head: () => ({
		meta: [
			{ title: "Analizy rynku — Plaszczaki" },
			{
				name: "description",
				content:
					"Mediany cen ofertowych i transakcyjnych, rozkłady, luka ofertowa oraz otoczenie makro: stopy NBP, rentowność obligacji, inflacja i rentowność najmu.",
			},
		],
	}),
	component: AnalyticsPage,
});

function Section({
	title,
	description,
	controls,
	children,
}: {
	title: string;
	description: string;
	controls?: React.ReactNode;
	children: React.ReactNode;
}) {
	return (
		<section className="flex flex-col gap-4">
			<div className="flex flex-col gap-3">
				<div className="flex flex-col gap-1">
					<h2 className="text-lg font-semibold tracking-tight">{title}</h2>
					<p className="max-w-3xl text-sm text-muted-foreground">
						{description}
					</p>
				</div>
				{controls ? (
					<div className="rounded-xl border bg-card/80 p-4 shadow-sm backdrop-blur">
						{controls}
					</div>
				) : null}
			</div>
			<div className="grid gap-4 xl:grid-cols-2">{children}</div>
		</section>
	);
}

const KPI_SKELETONS = ["m1", "m2", "m3", "m4", "m5", "m6"] as const;

function ChartsSkeleton({ count = 4 }: { count?: number }) {
	const keys = Array.from({ length: count }, (_, index) => `skeleton-${index}`);
	return (
		<>
			{keys.map((key) => (
				<div
					key={key}
					className="flex h-[360px] flex-col gap-4 rounded-xl border bg-card p-5"
				>
					<Skeleton className="h-5 w-2/3" />
					<Skeleton className="h-3 w-1/2" />
					<Skeleton className="mt-2 flex-1" />
				</div>
			))}
		</>
	);
}

function AnalyticsPage() {
	const filters = Route.useSearch();
	const [mounted, setMounted] = useState(false);

	useEffect(() => {
		setMounted(true);
	}, []);

	const mainFilters = { ...filters, months: 0 as const };
	const offersQuery = useQuery(offersQueryOptions(mainFilters));
	const rcnQuery = useQuery(rcnQueryOptions(mainFilters));
	const gapQuery = useQuery(
		gapQueryOptions({ ...mainFilters, months: 12 as const }),
	);
	const macroQuery = useQuery({ ...macroQueryOptions(), enabled: mounted });

	const offers = offersQuery.data;
	const rcn = rcnQuery.data;
	const gap = gapQuery.data;
	const macro = macroQuery.data ?? null;

	const coverage = (rcn?.coverage ?? []).filter((row) => row.status === "ok");
	const lastImport = coverage
		.map((row) => row.finishedAt)
		.filter((value): value is string => Boolean(value))
		.sort()
		.at(-1);

	const ready = Boolean(offers && rcn && gap);

	return (
		<div className="mx-auto flex w-full max-w-7xl flex-col gap-8 px-4 py-8 md:px-6 lg:px-8">
			<header className="flex flex-col gap-3">
				<div className="flex flex-wrap items-center gap-2">
					<Badge variant="outline">Analizy</Badge>
					<Badge variant="secondary">Małopolskie · RCN</Badge>
					{lastImport ? (
						<span className="text-xs text-muted-foreground">
							Dane RCN: {new Date(lastImport).toLocaleDateString("pl-PL")}
						</span>
					) : null}
				</div>
				<h1 className="text-2xl font-semibold tracking-tight md:text-3xl">
					Rynek nieruchomości w liczbach
				</h1>
				<p className="max-w-3xl text-sm text-muted-foreground md:text-base">
					Mediany cen ofertowych z {offers ? int(offers.total) : "…"} ogłoszeń i
					transakcyjnych z rejestru cen nieruchomości, rozkłady, luka
					negocjacyjna oraz otoczenie makroekonomiczne. Każdy wykres pokazuje,
					jak go czytać i co z niego wynika.
				</p>
			</header>

			{offersQuery.isError ? (
				<p className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive">
					Nie udało się policzyć analiz ofert: {offersQuery.error.message}
				</p>
			) : ready && offers && rcn && gap ? (
				<KpiStrip
					offers={offers}
					rcn={rcn}
					gap={gap}
					macro={macro}
					city={filters.city}
				/>
			) : (
				<div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
					{KPI_SKELETONS.map((key) => (
						<Skeleton key={key} className="h-[74px] rounded-xl" />
					))}
				</div>
			)}

			<Section
				title="Rynek ofert"
				description="Nasze ogłoszenia: mieszkania, domy, działki, lokale i garaże. Każdy wykres ma własny zakres liczony od daty publikacji oferty; im dłuższy zakres, tym większa próba i stabilniejsza mediana."
			>
				{offers ? (
					<OfferCharts data={offers} filters={mainFilters} />
				) : (
					<ChartsSkeleton count={4} />
				)}
			</Section>

			<Section
				title="Rynek transakcyjny (RCN)"
				description="Akty notarialne z Rejestru Cen Nieruchomości dla Małopolski. To ceny faktycznie zapłacone — twardsze niż oferty, ale publikowane z opóźnieniem, więc ostatni miesiąc i kwartał mogą być niepełne."
			>
				{rcn && gap ? (
					<RcnCharts data={rcn} gap={gap} filters={mainFilters} />
				) : (
					<ChartsSkeleton count={4} />
				)}
			</Section>

			<Section
				title="Otoczenie makro"
				description="Stopy NBP, WIBOR i POLSTR, obligacje, inflacja, realna stopa i dostępność kredytu. Te wskaźniki nie są częścią ogłoszeń, ale wyznaczają popyt, zdolność kredytową i opłacalność najmu."
			>
				<MacroCharts macro={macro} months={mainFilters.months} />
			</Section>

			<footer className="flex flex-col gap-2 border-t pt-4 text-xs text-muted-foreground">
				<p>Zakres ofert: sprzedaż i najem mieszkań.</p>
				<p>{RCN_ATTRIBUTION}.</p>
				<p>{MACRO_ATTRIBUTION}</p>
			</footer>
		</div>
	);
}
