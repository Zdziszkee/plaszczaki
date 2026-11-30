import { useQuery } from "@tanstack/react-query";
import {
	createFileRoute,
	stripSearchParams,
	useNavigate,
} from "@tanstack/react-router";
import { useEffect, useMemo, useState } from "react";
import AnalyticsFilters from "#/components/analytics/AnalyticsFilters";
import KpiStrip from "#/components/analytics/KpiStrip";
import MacroCharts from "#/components/analytics/MacroCharts";
import OfferCharts from "#/components/analytics/OfferCharts";
import RcnCharts from "#/components/analytics/RcnCharts";
import { Badge } from "#/components/ui/badge";
import { Skeleton } from "#/components/ui/skeleton";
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
	loader: async ({ context, deps }) => {
		const [offers, rcn, gap] = await Promise.all([
			context.queryClient.ensureQueryData(offersQueryOptions(deps)),
			context.queryClient.ensureQueryData(rcnQueryOptions(deps)),
			context.queryClient.ensureQueryData(gapQueryOptions(deps)),
		]);
		return { offers, rcn, gap };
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
	children,
}: {
	title: string;
	description: string;
	children: React.ReactNode;
}) {
	return (
		<section className="flex flex-col gap-4">
			<div className="flex flex-col gap-1">
				<h2 className="text-lg font-semibold tracking-tight">{title}</h2>
				<p className="max-w-3xl text-sm text-muted-foreground">{description}</p>
			</div>
			<div className="grid gap-4 xl:grid-cols-2">{children}</div>
		</section>
	);
}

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
	const loaderData = Route.useLoaderData();
	const navigate = useNavigate({ from: "/analizy" });
	const [mounted, setMounted] = useState(false);

	useEffect(() => {
		setMounted(true);
	}, []);

	const offersQuery = useQuery(offersQueryOptions(filters));
	const rcnQuery = useQuery(rcnQueryOptions(filters));
	const gapQuery = useQuery(gapQueryOptions(filters));
	const macroQuery = useQuery({ ...macroQueryOptions(), enabled: mounted });

	const offers = offersQuery.data ?? loaderData.offers;
	const rcn = rcnQuery.data ?? loaderData.rcn;
	const gap = gapQuery.data ?? loaderData.gap;
	const macro = macroQuery.data ?? null;

	const cities = useMemo(
		() =>
			[...new Set(offers.cities.map((city) => city.name))]
				.filter(Boolean)
				.sort((a, b) => a.localeCompare(b, "pl")),
		[offers.cities],
	);

	const onChange = (patch: Partial<AnalyticsSearch>) => {
		void navigate({
			search: (previous) => ({ ...previous, ...patch }),
			replace: false,
		});
	};

	const onReset = () => {
		void navigate({ search: { ...DEFAULT_ANALYTICS_SEARCH }, replace: false });
	};

	const histogram = offers.histogram.quantiles;
	const coverage = rcn.coverage.filter((row) => row.status === "ok");
	const lastImport = coverage
		.map((row) => row.finishedAt)
		.filter((value): value is string => Boolean(value))
		.sort()
		.at(-1);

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
					Mediany cen ofertowych z 42 tys. ogłoszeń i transakcyjnych z rejestru
					cen nieruchomości, rozkłady, luka negocjacyjna oraz otoczenie
					makroekonomiczne. Każdy wykres pokazuje, jak go czytać i co z niego
					wynika.
				</p>
			</header>

			<AnalyticsFilters
				filters={filters}
				cities={cities}
				offerTotal={offers.total}
				rcnTotal={rcn.total}
				onChange={onChange}
				onReset={onReset}
			/>

			{offersQuery.isError ? (
				<p className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive">
					Nie udało się policzyć analiz ofert: {offersQuery.error.message}
				</p>
			) : (
				<KpiStrip offers={offers} rcn={rcn} gap={gap} macro={macro} />
			)}

			<Section
				title="Rynek ofert"
				description="Nasze ogłoszenia: mieszkania, domy, działki, lokale i garaże — sprzedaż, najem, aukcje i dzierżawa. Historia ofert jest krótka, więc sekcja pokazuje przekrój rynku, a nie trendy czasowe."
			>
				{offersQuery.isPending ? (
					<ChartsSkeleton count={4} />
				) : (
					<OfferCharts data={offers} />
				)}
			</Section>

			<Section
				title="Rynek transakcyjny (RCN)"
				description="Akty notarialne z Rejestru Cen Nieruchomości dla Małopolski. To ceny faktycznie zapłacone — twardsze niż oferty, ale publikowane z opóźnieniem, więc ostatni miesiąc i kwartał mogą być niepełne."
			>
				{rcnQuery.isPending ? (
					<ChartsSkeleton count={4} />
				) : (
					<RcnCharts data={rcn} gap={gap} />
				)}
			</Section>

			<Section
				title="Otoczenie makro"
				description="Stopy NBP, WIBOR i POLSTR, obligacje, inflacja, realna stopa i dostępność kredytu. Te wskaźniki nie są częścią ogłoszeń, ale wyznaczają popyt, zdolność kredytową i opłacalność najmu."
			>
				<MacroCharts macro={macro} months={filters.months} />
			</Section>

			<footer className="flex flex-col gap-2 border-t pt-4 text-xs text-muted-foreground">
				<p>
					{histogram
						? `Mediana ofert: ${Math.round(histogram.median).toLocaleString("pl-PL")} zł/m² (n = ${histogram.count.toLocaleString("pl-PL")}). `
						: ""}
					Zakres ofert: sprzedaż i najem mieszkań, filtry jak wyżej.
				</p>
				<p>{RCN_ATTRIBUTION}.</p>
				<p>{MACRO_ATTRIBUTION}</p>
			</footer>
		</div>
	);
}
