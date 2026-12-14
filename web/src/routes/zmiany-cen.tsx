import {
	createFileRoute,
	Link,
	stripSearchParams,
	useNavigate,
} from "@tanstack/react-router";
import {
	ArrowLeftRightIcon,
	ArrowRightIcon,
	ChevronLeftIcon,
	ChevronRightIcon,
	EyeOffIcon,
	RotateCcwIcon,
	SparklesIcon,
	TrendingDownIcon,
	TrendingUpIcon,
} from "lucide-react";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Card } from "#/components/ui/card";
import { Skeleton } from "#/components/ui/skeleton";
import { ToggleGroup, ToggleGroupItem } from "#/components/ui/toggle-group";
import { formatAreaAr, plotAreaM2 } from "#/lib/listing-format";
import { getPriceChangesPageData } from "#/lib/price-changes.functions";
import {
	DEFAULT_PRICE_CHANGE_FILTER,
	type ListingChangeItem,
	type PriceChangeFilter,
	type PriceChangeKind,
	parsePriceChangeFilter,
} from "#/lib/price-changes-types";
import { cn } from "#/lib/utils";

export const Route = createFileRoute("/zmiany-cen")({
	validateSearch: (search: Record<string, unknown>): PriceChangeFilter =>
		parsePriceChangeFilter(search),
	search: {
		middlewares: [stripSearchParams(DEFAULT_PRICE_CHANGE_FILTER)],
	},
	loaderDeps: ({ search }) => search,
	loader: async ({ deps }) => getPriceChangesPageData({ data: deps }),
	head: () => ({
		meta: [
			{ title: "Zmiany ofert — Plaszczaki" },
			{
				name: "description",
				content:
					"Historia cen ofert nieruchomości: spadki, wzrosty, zniknięcia i powroty ofert z Małopolski i Śląska.",
			},
			{ name: "robots", content: "noindex, nofollow" },
		],
	}),
	pendingComponent: ChangesSkeleton,
	component: PriceChangesPage,
});

const PAGE_STEP = 60;

const SKELETON_TILES = ["tile-1", "tile-2", "tile-3", "tile-4"] as const;
const SKELETON_ROWS = [
	"row-1",
	"row-2",
	"row-3",
	"row-4",
	"row-5",
	"row-6",
] as const;

const KIND_OPTIONS: {
	value: PriceChangeKind;
	label: string;
	icon: typeof TrendingDownIcon;
	className: string;
}[] = [
	{ value: "all", label: "Wszystko", icon: ArrowLeftRightIcon, className: "" },
	{
		value: "price_down",
		label: "Spadki",
		icon: TrendingDownIcon,
		className: "text-emerald-600 dark:text-emerald-400",
	},
	{
		value: "price_up",
		label: "Wzrosty",
		icon: TrendingUpIcon,
		className: "text-rose-600 dark:text-rose-400",
	},
	{
		value: "republished",
		label: "Wróciły",
		icon: RotateCcwIcon,
		className: "text-sky-600 dark:text-sky-400",
	},
	{
		value: "gone",
		label: "Zniknęły",
		icon: EyeOffIcon,
		className: "text-muted-foreground",
	},
	{
		value: "appeared",
		label: "Nowe",
		icon: SparklesIcon,
		className: "text-violet-600 dark:text-violet-400",
	},
];

const KIND_META = new Map(KIND_OPTIONS.map((option) => [option.value, option]));

const DAY_OPTIONS = [7, 30, 90, 365] as const;

const SUMMARY_TILES = [
	{
		key: "drops",
		label: "Spadki cen",
		icon: TrendingDownIcon,
		className: "text-emerald-600 dark:text-emerald-400",
	},
	{
		key: "increases",
		label: "Wzrosty cen",
		icon: TrendingUpIcon,
		className: "text-rose-600 dark:text-rose-400",
	},
	{
		key: "republished",
		label: "Wróciły do oferty",
		icon: RotateCcwIcon,
		className: "text-sky-600 dark:text-sky-400",
	},
	{
		key: "gone",
		label: "Zniknęły z oferty",
		icon: EyeOffIcon,
		className: "text-muted-foreground",
	},
] as const;

const priceFormatter = new Intl.NumberFormat("pl-PL", {
	style: "currency",
	currency: "PLN",
	maximumFractionDigits: 0,
});

const percentFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 1,
	signDisplay: "exceptZero",
});

const dateFormatter = new Intl.DateTimeFormat("pl-PL", {
	dateStyle: "medium",
	timeStyle: "short",
});

const areaFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 1,
});

function formatPrice(value: number | null): string {
	return value === null ? "brak ceny" : priceFormatter.format(value);
}

function areaText(item: ListingChangeItem): string | null {
	if (item.propertyType === "plot") {
		return formatAreaAr(plotAreaM2(item));
	}
	return item.areaM2 === null
		? null
		: `${areaFormatter.format(item.areaM2)} m²`;
}

function locationText(item: ListingChangeItem): string {
	const parts = [item.street, item.district, item.city].filter(
		(value): value is string => Boolean(value?.trim()),
	);
	return parts.length > 0 ? parts.join(", ") : "lokalizacja nieznana";
}

function PriceTransition({ item }: { item: ListingChangeItem }) {
	const oldPrice = item.oldPricePln ?? item.oldRentPln;
	const newPrice = item.newPricePln ?? item.newRentPln;
	const label =
		item.oldPricePln !== null || item.newPricePln !== null ? "cena" : "czynsz";
	if (oldPrice === null && newPrice === null) {
		return <span className="text-sm text-muted-foreground">brak ceny</span>;
	}
	const delta =
		oldPrice !== null && newPrice !== null ? newPrice - oldPrice : null;
	const pct =
		delta !== null && oldPrice !== null && oldPrice > 0
			? (delta / oldPrice) * 100
			: null;
	const tone =
		delta === null || delta === 0
			? ""
			: delta < 0
				? "text-emerald-600 dark:text-emerald-400"
				: "text-rose-600 dark:text-rose-400";

	return (
		<div className="flex flex-col items-end gap-1">
			<div className="flex items-baseline gap-1.5 text-sm">
				{oldPrice !== null && (
					<span className="text-muted-foreground line-through">
						{formatPrice(oldPrice)}
					</span>
				)}
				{oldPrice !== null && newPrice !== null && (
					<ArrowRightIcon className="size-3 text-muted-foreground" />
				)}
				{newPrice !== null && (
					<span className={cn("font-semibold", tone)}>
						{formatPrice(newPrice)}
					</span>
				)}
			</div>
			<div className="flex items-center gap-1.5">
				<span className="text-[11px] uppercase tracking-wide text-muted-foreground">
					{label}
				</span>
				{delta !== null && delta !== 0 && (
					<Badge variant="outline" className={cn("tabular-nums", tone)}>
						{pct !== null
							? `${percentFormatter.format(pct)}%`
							: formatPrice(delta)}
					</Badge>
				)}
			</div>
		</div>
	);
}

function ChangeItem({ item }: { item: ListingChangeItem }) {
	const meta = KIND_META.get(item.kind as PriceChangeKind) ?? {
		label: item.kind,
		icon: ArrowLeftRightIcon,
		className: "",
	};
	const Icon = meta.icon;
	const area = areaText(item);
	const location = locationText(item);

	return (
		<Card className="gap-0 py-4">
			<div className="flex items-start gap-3 px-4">
				<span
					className={cn(
						"mt-0.5 flex size-9 shrink-0 items-center justify-center rounded-full border bg-muted/40",
						meta.className,
					)}
				>
					<Icon className="size-4" />
				</span>
				<div className="min-w-0 flex-1">
					<div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
						<span className="font-medium text-foreground">{meta.label}</span>
						<span>{dateFormatter.format(new Date(item.observedAt))}</span>
						<span>·</span>
						<span>{item.sourceLabel ?? item.sourceId}</span>
						{item.status === "gone" && (
							<Badge variant="outline" className="text-muted-foreground">
								nieaktywna
							</Badge>
						)}
					</div>
					<a
						href={item.url}
						target="_blank"
						rel="noopener noreferrer"
						className="mt-1 block truncate font-medium hover:underline"
					>
						{item.title?.trim() || "Oferta bez tytułu"}
					</a>
					<p className="truncate text-sm text-muted-foreground">
						{location}
						{area ? ` · ${area}` : ""}
					</p>
				</div>
				<PriceTransition item={item} />
			</div>
		</Card>
	);
}

function SummaryTile({
	label,
	value,
	icon: Icon,
	className,
}: {
	label: string;
	value: number;
	icon: typeof TrendingDownIcon;
	className: string;
}) {
	return (
		<div className="flex items-center gap-3 rounded-xl border bg-card p-4">
			<span
				className={cn(
					"flex size-10 items-center justify-center rounded-full border bg-muted/40",
					className,
				)}
			>
				<Icon className="size-5" />
			</span>
			<div>
				<div className="text-xl font-semibold tabular-nums">{value}</div>
				<div className="text-xs text-muted-foreground">{label}</div>
			</div>
		</div>
	);
}

function ChangesSkeleton() {
	return (
		<div className="mx-auto flex w-full max-w-5xl flex-col gap-4 px-4 py-8">
			<Skeleton className="h-8 w-56" />
			<Skeleton className="h-4 w-96 max-w-full" />
			<div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
				{SKELETON_TILES.map((key) => (
					<Skeleton key={key} className="h-20 rounded-xl" />
				))}
			</div>
			{SKELETON_ROWS.map((key) => (
				<Skeleton key={key} className="h-24 rounded-xl" />
			))}
		</div>
	);
}

function PriceChangesPage() {
	const data = Route.useLoaderData();
	const search = Route.useSearch();
	const navigate = useNavigate();

	const setFilter = (patch: Partial<PriceChangeFilter>) => {
		void navigate({
			to: "/zmiany-cen",
			search: { ...search, ...patch, offset: 0 },
		});
	};

	const goToOffset = (offset: number) => {
		void navigate({
			to: "/zmiany-cen",
			search: { ...search, offset: Math.max(0, offset) },
		});
	};

	return (
		<main className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-4 py-8">
			<div className="flex flex-col gap-2">
				<h1 className="text-2xl font-semibold tracking-tight md:text-3xl">
					Zmiany ofert
				</h1>
				<p className="max-w-3xl text-sm text-muted-foreground">
					Historia cen i statusu zapisanych ofert: spadki, wzrosty, zniknięcia z
					portalu i powroty do oferty. Istniejące oferty są odświeżane co 24 h w
					ramach normalnego limitu zapytań źródła.
				</p>
			</div>

			<div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
				{SUMMARY_TILES.map((tile) => (
					<SummaryTile
						key={tile.key}
						label={tile.label}
						value={data.summary[tile.key]}
						icon={tile.icon}
						className={tile.className}
					/>
				))}
			</div>

			<div className="flex flex-col gap-3 rounded-xl border bg-card/70 p-4">
				<ToggleGroup
					type="single"
					variant="outline"
					size="sm"
					value={search.kind}
					onValueChange={(value) => {
						if (value) setFilter({ kind: value as PriceChangeKind });
					}}
					className="flex-wrap"
				>
					{KIND_OPTIONS.map((option) => {
						const Icon = option.icon;
						return (
							<ToggleGroupItem key={option.value} value={option.value}>
								<Icon className={option.className} />
								{option.label}
							</ToggleGroupItem>
						);
					})}
				</ToggleGroup>

				<div className="flex flex-wrap items-center gap-3">
					<ToggleGroup
						type="single"
						variant="outline"
						size="sm"
						value={String(search.days)}
						onValueChange={(value) => {
							if (value) setFilter({ days: Number(value) });
						}}
					>
						{DAY_OPTIONS.map((days) => (
							<ToggleGroupItem key={days} value={String(days)}>
								{days === 365 ? "rok" : `${days} dni`}
							</ToggleGroupItem>
						))}
					</ToggleGroup>

					<label className="flex items-center gap-2 text-sm text-muted-foreground">
						Źródło
						<select
							value={search.source}
							onChange={(event) => setFilter({ source: event.target.value })}
							className="h-8 rounded-md border bg-background px-2 text-sm text-foreground"
						>
							<option value="all">wszystkie</option>
							{data.sources.map((source) => (
								<option key={source.id} value={source.id}>
									{source.label}
								</option>
							))}
						</select>
					</label>
				</div>
			</div>

			<div className="flex flex-col gap-3">
				{data.items.length === 0 ? (
					<div className="rounded-xl border border-dashed p-10 text-center text-sm text-muted-foreground">
						Brak zdarzeń w wybranym zakresie. Oferty pojawiają się tutaj, gdy
						tylko recheck wykryje zmianę ceny lub statusu.
					</div>
				) : (
					data.items.map((item) => <ChangeItem key={item.id} item={item} />)
				)}
			</div>

			<div className="flex items-center justify-between gap-3">
				<Button
					type="button"
					variant="outline"
					size="sm"
					disabled={search.offset === 0}
					onClick={() => goToOffset(search.offset - PAGE_STEP)}
				>
					<ChevronLeftIcon />
					Nowsze
				</Button>
				<span className="text-xs text-muted-foreground">
					{data.summary.total} zdarzeń w ostatnich {search.days} dniach
				</span>
				<Button
					type="button"
					variant="outline"
					size="sm"
					disabled={!data.hasMore}
					onClick={() => goToOffset(search.offset + PAGE_STEP)}
				>
					Starsze
					<ChevronRightIcon />
				</Button>
			</div>

			<p className="text-xs text-muted-foreground">
				Chcesz dostawać powiadomienia o zmianach?{" "}
				<Link to="/alerty" className="underline underline-offset-4">
					Skonfiguruj alerty
				</Link>
				.
			</p>
		</main>
	);
}
