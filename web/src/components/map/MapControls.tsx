import { ChevronDownIcon, XIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Card,
	CardAction,
	CardContent,
	CardDescription,
	CardFooter,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import { Checkbox } from "#/components/ui/checkbox";
import {
	Collapsible,
	CollapsibleContent,
	CollapsibleTrigger,
} from "#/components/ui/collapsible";
import {
	Field,
	FieldContent,
	FieldDescription,
	FieldGroup,
	FieldLabel,
	FieldLegend,
	FieldSet,
} from "#/components/ui/field";
import { Input } from "#/components/ui/input";
import { Separator } from "#/components/ui/separator";
import type {
	ListingFilters,
	ListingMarket,
	OfferType,
	PostedWithin,
} from "#/lib/listing-filter-types";
import {
	BUILDING_TYPE_FILTER_OPTIONS,
	HEATING_FILTER_OPTIONS,
	PLOT_BUILDABILITY_LABELS,
} from "#/lib/listing-labels";
import type { RcnMapFilters } from "#/lib/rcn-types";
import { sourceColor } from "#/lib/source-colors";
import { cn } from "#/lib/utils";
import type { LayerToggles } from "./constants";
import SourceLegend from "./SourceLegend";
import type { ListingsStats } from "./useListingsStats";

const OPTIONS: Array<{ key: keyof LayerToggles; label: string; hint: string }> =
	[
		{ key: "rail", label: "Kolej", hint: "Linie kolejowe" },
		{
			key: "plannedRail",
			label: "Kolej planowana",
			hint: "W budowie i planowana (OSM)",
		},
		{
			key: "plannedStations",
			label: "Planowane przystanki",
			hint: "Nowe stacje i przystanki (OSM)",
		},
		{
			key: "portPolska",
			label: "Port Polska (KDP)",
			hint: "Katowice–Ostrawa (CPK/PLK)",
		},
		{
			key: "kolejPlus",
			label: "Kolej Plus",
			hint: "Program Kolej Plus (PKP PLK)",
		},
		{ key: "tram", label: "Tramwaje", hint: "Od zbliżenia 10" },
		{ key: "stops", label: "Przystanki", hint: "Stacje i przystanki" },
		{ key: "boundaries", label: "Granice", hint: "Województwa i powiaty" },
		{
			key: "parcels",
			label: "Działki ewidencyjne",
			hint: "Granice działek (KIEG, od zbliżenia 16)",
		},
		{ key: "traffic", label: "Ruch drogowy", hint: "Korki (na żywo)" },
		{ key: "heatmap", label: "Gęstość POI", hint: "Mapa cieplna POI" },
		{ key: "listings", label: "Oferty", hint: "Mieszkania, domy, działki" },
		{ key: "rcn", label: "Transakcje RCN", hint: "Historyczne ceny z GUGiK" },
		{ key: "models3d", label: "Turbiny 3D", hint: "glTF (demo: Margonin)" },
		{ key: "contours", label: "Warstwice", hint: "Poziomice z etykietami" },
		{ key: "hillshade", label: "Hillshade", hint: "Cieniowanie rzeźby" },
		{ key: "terrain", label: "Rzeźba 3D", hint: "Teren w skali 1:1" },
		{ key: "objects3d", label: "Budynki 3D", hint: "Od zbliżenia 13" },
		{ key: "elevation", label: "Wysokość", hint: "Odczyt n.p.m." },
		{
			key: "satellite",
			label: "Zdjęcia satelitarne",
			hint: "Widok satelitarny pod warstwami",
		},
	];

const POSTED_WITHIN_OPTIONS: Array<{
	value: PostedWithin | undefined;
	countKey: "all" | PostedWithin;
	label: string;
}> = [
	{ value: undefined, countKey: "all", label: "Wszystkie" },
	{ value: "today", countKey: "today", label: "Dziś" },
	{ value: "week", countKey: "week", label: "7 dni" },
	{ value: "month", countKey: "month", label: "30 dni" },
];

const OFFER_TYPE_OPTIONS: Array<{
	value: OfferType | undefined;
	label: string;
}> = [
	{ value: "sale", label: "Sprzedaż" },
	{ value: "rent", label: "Wynajem" },
	{ value: "auction", label: "Aukcje" },
	{ value: undefined, label: "Wszystkie" },
];

const MARKET_OPTIONS: Array<{
	value: ListingMarket | undefined;
	label: string;
}> = [
	{ value: undefined, label: "Wszystkie" },
	{ value: "primary", label: "Pierwotny" },
	{ value: "secondary", label: "Wtórny" },
	{ value: "unknown", label: "Bez danych" },
];

const PLOT_BUILDABILITY_OPTIONS = [
	{ value: "", label: "Wszystkie" },
	{ value: "yes", label: PLOT_BUILDABILITY_LABELS.yes },
	{ value: "no", label: PLOT_BUILDABILITY_LABELS.no },
	{ value: "unknown", label: PLOT_BUILDABILITY_LABELS.unknown },
] as const;

export default function MapControls({
	open,
	onOpenChange,
	toggles,
	onChange,
	filters,
	onFiltersChange,
	rcnFilters,
	onRcnFiltersChange,
	stats,
	statsLoading,
}: {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	toggles: LayerToggles;
	onChange: (key: keyof LayerToggles, value: boolean) => void;
	filters: ListingFilters;
	onFiltersChange: (patch: Partial<ListingFilters> | "reset") => void;
	rcnFilters: RcnMapFilters;
	onRcnFiltersChange: (patch: Partial<RcnMapFilters> | "reset") => void;
	stats: ListingsStats | null;
	statsLoading: boolean;
}) {
	const [isMobile, setIsMobile] = useState(false);
	const [layersOpen, setLayersOpen] = useState(false);
	const selectClass =
		"h-10 w-full rounded-md border border-input bg-transparent px-2 text-base outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 md:h-9 md:text-sm dark:bg-input/30";

	useEffect(() => {
		const query = window.matchMedia("(max-width: 767px)");
		const sync = () => setIsMobile(query.matches);
		sync();
		query.addEventListener("change", sync);
		return () => query.removeEventListener("change", sync);
	}, []);

	useEffect(() => {
		if (!isMobile || !open) return;
		const previouslyFocused = document.activeElement as HTMLElement | null;
		document
			.getElementById("map-controls-panel")
			?.focus({ preventScroll: true });
		const onKeyDown = (event: KeyboardEvent) => {
			if (event.key === "Escape") onOpenChange(false);
		};
		document.addEventListener("keydown", onKeyDown);
		return () => {
			document.removeEventListener("keydown", onKeyDown);
			previouslyFocused?.focus({ preventScroll: true });
		};
	}, [isMobile, open, onOpenChange]);

	const priceValue = (value: string): number | undefined => {
		if (!value) return undefined;
		const parsed = Number(value);
		return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined;
	};

	const sourceOptions =
		stats?.bySource.filter(
			(row) => row.count > 0 || row.id === filters.sourceId,
		) ?? [];

	return (
		<>
			{open && (
				<button
					type="button"
					aria-label="Zamknij panel warstw"
					className="pointer-events-auto fixed inset-0 z-30 cursor-default bg-background/60 md:hidden"
					onClick={() => onOpenChange(false)}
				/>
			)}
			<Collapsible open={open} onOpenChange={onOpenChange}>
				<Card
					id="map-controls-panel"
					role={isMobile ? "dialog" : undefined}
					aria-modal={isMobile && open ? true : undefined}
					aria-labelledby="map-controls-title"
					tabIndex={-1}
					className={cn(
						"pointer-events-auto max-h-[calc(100dvh-7rem)] overflow-hidden bg-card/95 backdrop-blur",
						open
							? "w-72 gap-4 py-4 max-md:fixed max-md:inset-x-0 max-md:bottom-0 max-md:z-40 max-md:max-h-[85dvh] max-md:w-full max-md:rounded-b-none max-md:rounded-t-2xl max-md:border-x-0 max-md:border-b-0 max-md:pb-[calc(1rem+env(safe-area-inset-bottom))]"
							: "w-52 gap-0 py-2 max-md:hidden",
					)}
				>
					<CardHeader className={cn("shrink-0", !open && "px-3")}>
						<CardTitle id="map-controls-title">Warstwy</CardTitle>
						{open && (
							<CardDescription className="col-span-2">
								Wybierz warstwy mapy
							</CardDescription>
						)}
						<CardAction
							className={cn("flex items-center gap-1", open && "row-span-1")}
						>
							<Badge variant="secondary" className="max-md:hidden">
								{toggles.satellite ? "Satelita" : "Noc"}
							</Badge>
							<CollapsibleTrigger asChild>
								<Button
									variant="ghost"
									size="icon-sm"
									className="max-md:hidden"
									aria-label={open ? "Zwiń warstwy" : "Rozwiń warstwy"}
								>
									<ChevronDownIcon
										className={cn(
											"transition-transform duration-200",
											!open && "-rotate-90",
										)}
									/>
								</Button>
							</CollapsibleTrigger>
							<Button
								type="button"
								variant="ghost"
								size="icon-sm"
								className="md:hidden"
								aria-label="Zamknij warstwy"
								onClick={() => onOpenChange(false)}
							>
								<XIcon />
							</Button>
						</CardAction>
					</CardHeader>
					<CollapsibleContent className="flex min-h-0 flex-col gap-4 overflow-y-auto overscroll-contain">
						<CardContent className="min-h-0 shrink-0">
							<Collapsible open={layersOpen} onOpenChange={setLayersOpen}>
								<FieldSet className="gap-2">
									<FieldLegend variant="label" className="sr-only">
										Warstwy mapy
									</FieldLegend>
									<CollapsibleTrigger asChild>
										<Button
											variant="ghost"
											size="xs"
											className="-ml-1.5 w-fit text-xs font-medium text-muted-foreground"
										>
											<ChevronDownIcon
												className={cn(
													"transition-transform duration-200",
													!layersOpen && "-rotate-90",
												)}
											/>
											Warstwy mapy
										</Button>
									</CollapsibleTrigger>
									<CollapsibleContent>
										<FieldGroup className="grid grid-cols-2 gap-1.5 md:flex md:flex-col">
											{OPTIONS.map((option) => (
												<Field
													key={option.key}
													orientation="horizontal"
													className="items-start gap-2 md:gap-3"
												>
													<Checkbox
														id={`layer-${option.key}`}
														checked={toggles[option.key]}
														onCheckedChange={(checked) =>
															onChange(option.key, checked === true)
														}
													/>
													<FieldContent>
														<FieldLabel
															htmlFor={`layer-${option.key}`}
															className="min-w-0 flex-1 py-1 text-sm font-normal"
														>
															{option.label}
														</FieldLabel>
														<FieldDescription className="text-[10px] leading-tight md:text-xs">
															{option.hint}
														</FieldDescription>
													</FieldContent>
												</Field>
											))}
										</FieldGroup>
									</CollapsibleContent>
								</FieldSet>
							</Collapsible>
						</CardContent>
						{toggles.listings && (
							<CardContent className="flex shrink-0 flex-col gap-3 border-t pt-4">
								<div className="flex items-center justify-between">
									<span className="text-xs font-medium text-muted-foreground">
										Filtry ofert
									</span>
									<Button
										variant="ghost"
										size="xs"
										onClick={() => onFiltersChange("reset")}
									>
										Wyczyść
									</Button>
								</div>
								<div className="flex flex-col gap-1.5">
									<div className="flex items-center justify-between">
										<span className="text-xs text-muted-foreground">
											Dodano
										</span>
										{statsLoading && (
											<span className="text-[10px] text-muted-foreground">
												Ładowanie…
											</span>
										)}
									</div>
									<div className="grid grid-cols-2 gap-2">
										{POSTED_WITHIN_OPTIONS.map((option) => {
											const count = stats?.byPeriod[option.countKey];
											const active = filters.postedWithin === option.value;
											return (
												<Button
													key={option.countKey}
													variant={active ? "default" : "outline"}
													size="xs"
													className="h-9 w-full"
													aria-pressed={active}
													onClick={() =>
														onFiltersChange({
															postedWithin: option.value,
														})
													}
												>
													{option.label}
													{count === undefined
														? null
														: ` · ${count.toLocaleString("pl-PL")}`}
												</Button>
											);
										})}
									</div>
								</div>
								<div className="flex flex-col gap-1.5">
									<span className="text-xs text-muted-foreground">Rodzaj</span>
									<div className="grid grid-cols-2 gap-2">
										{OFFER_TYPE_OPTIONS.map((option) => {
											const count = option.value
												? stats?.byOfferType[option.value]
												: undefined;
											const active = filters.offerType === option.value;
											return (
												<Button
													key={option.label}
													variant={active ? "default" : "outline"}
													size="xs"
													className="h-9 w-full"
													aria-pressed={active}
													onClick={() =>
														onFiltersChange({
															offerType: option.value,
														})
													}
												>
													{option.label}
													{count === undefined
														? null
														: ` · ${count.toLocaleString("pl-PL")}`}
												</Button>
											);
										})}
									</div>
								</div>
								<div className="flex flex-col gap-1.5">
									<span className="text-xs text-muted-foreground">Rynek</span>
									<div className="grid grid-cols-2 gap-2">
										{MARKET_OPTIONS.map((option) => {
											const count = option.value
												? stats?.byMarket[option.value]
												: undefined;
											const active = filters.market === option.value;
											return (
												<Button
													key={option.label}
													variant={active ? "default" : "outline"}
													size="xs"
													className="h-9 w-full"
													aria-pressed={active}
													onClick={() =>
														onFiltersChange({ market: option.value })
													}
												>
													{option.label}
													{count === undefined
														? null
														: ` · ${count.toLocaleString("pl-PL")}`}
												</Button>
											);
										})}
									</div>
									<div className="flex items-center gap-3 text-[10px] text-muted-foreground">
										<span className="flex items-center gap-1">
											<span className="inline-block size-1.5 rotate-45 rounded-[1px] bg-muted-foreground" />
											pierwotny
										</span>
										<span className="flex items-center gap-1">
											<span className="inline-block size-1.5 rounded-full bg-muted-foreground" />
											wtórny / bez danych
										</span>
									</div>
								</div>
								<label
									htmlFor="listing-source"
									className="flex flex-col gap-1 text-xs"
								>
									<span className="text-muted-foreground">Źródło</span>
									<div className="flex items-center gap-2">
										<span
											className="size-2 shrink-0 rounded-full"
											style={{
												backgroundColor: filters.sourceId
													? sourceColor(filters.sourceId)
													: "var(--muted-foreground)",
											}}
										/>
										<select
											id="listing-source"
											className={selectClass}
											value={filters.sourceId ?? ""}
											disabled={stats === null && sourceOptions.length === 0}
											onChange={(event) =>
												onFiltersChange({
													sourceId: event.target.value || undefined,
												})
											}
										>
											<option value="">Wszystkie źródła</option>
											{sourceOptions.map((row) => (
												<option key={row.id} value={row.id}>
													{row.label} ({row.count.toLocaleString("pl-PL")})
												</option>
											))}
										</select>
									</div>
								</label>
								<label className="flex flex-col gap-1 text-xs">
									<span className="text-muted-foreground">Nieruchomość</span>
									<select
										id="listing-property-type"
										className={selectClass}
										value={filters.propertyType ?? ""}
										onChange={(event) =>
											onFiltersChange({
												propertyType: event.target.value
													? (event.target
															.value as ListingFilters["propertyType"])
													: undefined,
											})
										}
									>
										<option value="">Wszystkie</option>
										<option value="flat">Mieszkanie</option>
										<option value="house">Dom</option>
										<option value="plot">Działka</option>
										<option value="commercial">Lokal</option>
										<option value="garage">Garaż</option>
										<option value="room">Pokój</option>
									</select>
								</label>
								<div className="grid grid-cols-1 gap-2">
									<label className="flex flex-col gap-1 text-xs">
										<span className="text-muted-foreground">
											Możliwość zabudowy
										</span>
										<select
											id="listing-plot-buildability"
											className={selectClass}
											value={filters.plotBuildability ?? ""}
											onChange={(event) =>
												onFiltersChange({
													plotBuildability: event.target.value
														? (event.target
																.value as ListingFilters["plotBuildability"])
														: undefined,
												})
											}
										>
											{PLOT_BUILDABILITY_OPTIONS.map((option) => (
												<option key={option.label} value={option.value}>
													{option.label}
												</option>
											))}
										</select>
									</label>
									<label className="flex flex-col gap-1 text-xs">
										<span className="text-muted-foreground">Typ budynku</span>
										<select
											id="listing-building-type"
											className={selectClass}
											value={filters.buildingType ?? ""}
											onChange={(event) =>
												onFiltersChange({
													buildingType: event.target.value || undefined,
												})
											}
										>
											<option value="">Wszystkie typy</option>
											{BUILDING_TYPE_FILTER_OPTIONS.map((option) => (
												<option key={option.value} value={option.value}>
													{option.label}
												</option>
											))}
										</select>
									</label>
									<label className="flex flex-col gap-1 text-xs">
										<span className="text-muted-foreground">Ogrzewanie</span>
										<select
											id="listing-heating"
											className={selectClass}
											value={filters.heating ?? ""}
											onChange={(event) =>
												onFiltersChange({
													heating: event.target.value || undefined,
												})
											}
										>
											<option value="">Wszystkie rodzaje</option>
											{HEATING_FILTER_OPTIONS.map((option) => (
												<option key={option.value} value={option.value}>
													{option.label}
												</option>
											))}
										</select>
									</label>
								</div>
								<div className="grid grid-cols-2 gap-2">
									<label
										htmlFor="listing-min-price"
										className="flex flex-col gap-1 text-xs"
									>
										<span className="text-muted-foreground">Cena od</span>
										<Input
											id="listing-min-price"
											type="number"
											inputMode="numeric"
											min={0}
											placeholder="PLN"
											value={filters.minPrice ?? ""}
											onChange={(event) =>
												onFiltersChange({
													minPrice: priceValue(event.target.value),
												})
											}
										/>
									</label>
									<label
										htmlFor="listing-max-price"
										className="flex flex-col gap-1 text-xs"
									>
										<span className="text-muted-foreground">Cena do</span>
										<Input
											id="listing-max-price"
											type="number"
											inputMode="numeric"
											min={0}
											placeholder="PLN"
											value={filters.maxPrice ?? ""}
											onChange={(event) =>
												onFiltersChange({
													maxPrice: priceValue(event.target.value),
												})
											}
										/>
									</label>
								</div>
								<SourceLegend stats={stats} />
							</CardContent>
						)}
						{toggles.rcn && (
							<CardContent className="flex shrink-0 flex-col gap-3 border-t pt-4">
								<div className="flex items-center justify-between">
									<span className="text-xs font-medium text-muted-foreground">
										Filtry RCN
									</span>
									<Button
										variant="ghost"
										size="xs"
										onClick={() => onRcnFiltersChange("reset")}
									>
										Wyczyść
									</Button>
								</div>
								<label className="flex flex-col gap-1 text-xs">
									<span className="text-muted-foreground">Nieruchomość</span>
									<select
										id="rcn-kind"
										className={selectClass}
										value={rcnFilters.kind}
										onChange={(event) =>
											onRcnFiltersChange({
												kind: event.target.value as RcnMapFilters["kind"],
											})
										}
									>
										<option value="all">Wszystkie</option>
										<option value="flat">Mieszkania</option>
										<option value="building">Budynki</option>
										<option value="plot">Działki</option>
										<option value="premises">Inne lokale</option>
									</select>
								</label>
								<div className="grid grid-cols-2 gap-2">
									<label className="flex flex-col gap-1 text-xs">
										<span className="text-muted-foreground">Rynek</span>
										<select
											id="rcn-market"
											className={selectClass}
											value={rcnFilters.market}
											onChange={(event) =>
												onRcnFiltersChange({
													market: event.target.value as RcnMapFilters["market"],
												})
											}
										>
											<option value="all">Wszystkie</option>
											<option value="secondary">Wtórny</option>
											<option value="primary">Pierwotny</option>
										</select>
									</label>
									<label className="flex flex-col gap-1 text-xs">
										<span className="text-muted-foreground">Okres</span>
										<select
											id="rcn-months"
											className={selectClass}
											value={rcnFilters.months}
											onChange={(event) =>
												onRcnFiltersChange({
													months: Number(event.target.value),
												})
											}
										>
											<option value={12}>12 mies.</option>
											<option value={24}>24 mies.</option>
											<option value={60}>5 lat</option>
											<option value={120}>10 lat</option>
										</select>
									</label>
								</div>
							</CardContent>
						)}
						<CardFooter className="shrink-0 flex-col items-start gap-3">
							<Separator />
							<span className="text-xs font-medium text-muted-foreground">
								Legenda
							</span>
							<div className="grid grid-cols-2 gap-1.5">
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-orange-400" />
									kolej
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-pink-400" />w
									budowie
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-fuchsia-400" />
									planowana
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-teal-400" />
									Port Polska
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-lime-400" />
									Kolej Plus
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-sky-400" />
									tramwaje
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-amber-400" />
									stacje
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-sky-300" />
									przystanki
								</Badge>
								<Badge variant="outline">
									<span className="size-1.5 rounded-full bg-fuchsia-400" />
									planowane
								</Badge>
								{toggles.traffic && (
									<>
										<Badge variant="outline">
											<span className="size-1.5 rounded-full bg-green-500" />
											płynnie
										</Badge>
										<Badge variant="outline">
											<span className="size-1.5 rounded-full bg-amber-500" />
											umiarkowanie
										</Badge>
										<Badge variant="outline">
											<span className="size-1.5 rounded-full bg-red-500" />
											korki
										</Badge>
									</>
								)}
							</div>
							{(toggles.plannedRail || toggles.plannedStations) && (
								<a
									href="https://www.openstreetmap.org/copyright"
									target="_blank"
									rel="noreferrer"
									className="text-[10px] text-muted-foreground underline-offset-2 hover:underline"
								>
									Kolej planowana i planowane przystanki: dane © OpenStreetMap
									(ODbL)
								</a>
							)}
							{toggles.rcn && (
								<a
									href="https://www.geoportal.gov.pl/pl/dane/rejestr-cen-nieruchomosci-rcn"
									target="_blank"
									rel="noreferrer"
									className="text-[10px] leading-4 text-muted-foreground underline-offset-2 hover:underline"
								>
									RCN/GUGiK — Wykorzystano/opracowano na podstawie materiałów
									państwowego zasobu geodezyjnego i kartograficznego.
								</a>
							)}
							{toggles.parcels && (
								<a
									href="https://www.gov.pl/web/gugik/krajowa-integracja-ewidencji-gruntow"
									target="_blank"
									rel="noreferrer"
									className="text-[10px] leading-4 text-muted-foreground underline-offset-2 hover:underline"
								>
									Działki ewidencyjne — Krajowa Integracja Ewidencji Gruntów
									(KIEG/GUGiK), dane starostw. Pokrycie zależy od powiatu.
								</a>
							)}
						</CardFooter>
					</CollapsibleContent>
				</Card>
			</Collapsible>
		</>
	);
}
