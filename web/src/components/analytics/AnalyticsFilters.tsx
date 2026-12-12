import type * as React from "react";
import { NativeSelect } from "#/components/alerts/native-select";
import { ToggleGroup, ToggleGroupItem } from "#/components/ui/toggle-group";
import { int } from "#/lib/analytics/format";
import type { AnalyticsSearch } from "#/lib/analytics/types";

type FilterProps = {
	filters: AnalyticsSearch;
	cities: string[];
	onChange: (patch: Partial<AnalyticsSearch>) => void;
};

const ROOMS = ["1", "2", "3", "4", "5+"] as const;
const OFFER_TYPES = [
	{ value: "sale", label: "Sprzedaż" },
	{ value: "rent", label: "Najem" },
	{ value: "auction", label: "Aukcja" },
	{ value: "lease", label: "Dzierżawa" },
] as const;
const PROPERTY_TYPES = [
	{ value: "flat", label: "Mieszkanie" },
	{ value: "house", label: "Dom" },
	{ value: "plot", label: "Działka" },
	{ value: "commercial", label: "Lokal" },
	{ value: "garage", label: "Garaż" },
] as const;

function Field({
	label,
	children,
}: {
	label: string;
	children: React.ReactNode;
}) {
	return (
		<div className="flex min-w-0 flex-col gap-1">
			<span className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
				{label}
			</span>
			{children}
		</div>
	);
}

function CitySelect({
	cities,
	value,
	onChange,
}: {
	cities: string[];
	value?: string;
	onChange: (city: string | undefined) => void;
}) {
	return (
		<Field label="Miasto">
			<NativeSelect
				aria-label="Miasto"
				value={value ?? ""}
				onChange={(event) => onChange(event.target.value || undefined)}
				className="min-w-44"
			>
				<option value="">Wszystkie miasta</option>
				{cities.map((city) => (
					<option key={city} value={city}>
						{city}
					</option>
				))}
			</NativeSelect>
		</Field>
	);
}

/** Offer filters, shown above the offers chart section. */
export function OffersFilters({
	filters,
	cities,
	total,
	onChange,
}: FilterProps & { total: number }) {
	return (
		<div className="flex flex-wrap items-end gap-3">
			<div className="flex flex-col gap-1">
				<span className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
					Oferta
				</span>
				<ToggleGroup
					type="single"
					variant="outline"
					size="sm"
					spacing={1}
					value={filters.offerType}
					onValueChange={(value) => {
						if (value) {
							onChange({ offerType: value as AnalyticsSearch["offerType"] });
						}
					}}
				>
					{OFFER_TYPES.map((type) => (
						<ToggleGroupItem key={type.value} value={type.value}>
							{type.label}
						</ToggleGroupItem>
					))}
				</ToggleGroup>
			</div>

			<Field label="Typ nieruchomości">
				<NativeSelect
					aria-label="Typ nieruchomości"
					value={filters.propertyType}
					onChange={(event) =>
						onChange({
							propertyType: event.target
								.value as AnalyticsSearch["propertyType"],
						})
					}
				>
					{PROPERTY_TYPES.map((type) => (
						<option key={type.value} value={type.value}>
							{type.label}
						</option>
					))}
				</NativeSelect>
			</Field>

			<Field label="Rynek">
				<NativeSelect
					aria-label="Rynek ofert"
					value={filters.market ?? ""}
					onChange={(event) =>
						onChange({
							market: (event.target.value || undefined) as
								| AnalyticsSearch["market"]
								| undefined,
						})
					}
				>
					<option value="">Wszystkie</option>
					<option value="primary">Pierwotny</option>
					<option value="secondary">Wtórny</option>
				</NativeSelect>
			</Field>

			<CitySelect
				cities={cities}
				value={filters.city}
				onChange={(city) => onChange({ city })}
			/>

			<Field label="Pokoje">
				<NativeSelect
					aria-label="Pokoje"
					value={filters.rooms ?? ""}
					onChange={(event) =>
						onChange({
							rooms: (event.target.value || undefined) as
								| AnalyticsSearch["rooms"]
								| undefined,
						})
					}
				>
					<option value="">Wszystkie</option>
					{ROOMS.map((room) => (
						<option key={room} value={room}>
							{room}
						</option>
					))}
				</NativeSelect>
			</Field>

			<p className="w-full text-xs text-muted-foreground">
				Oferty w bazie: {int(total)}
			</p>
		</div>
	);
}

/** RCN and price filters, shown above the transaction section. */
export function RcnFilters({
	filters,
	cities,
	total,
	onChange,
}: FilterProps & { total: number }) {
	return (
		<div className="flex flex-wrap items-end gap-3">
			<Field label="RCN">
				<NativeSelect
					aria-label="Typ danych RCN"
					value={filters.rcnKind}
					onChange={(event) =>
						onChange({
							rcnKind: event.target.value as AnalyticsSearch["rcnKind"],
						})
					}
				>
					<option value="flat">Mieszkania</option>
					<option value="plot">Działki</option>
				</NativeSelect>
			</Field>

			<Field label="Rynek">
				<NativeSelect
					aria-label="Rynek RCN"
					value={filters.rcnMarket}
					onChange={(event) =>
						onChange({
							rcnMarket: event.target.value as AnalyticsSearch["rcnMarket"],
						})
					}
				>
					<option value="all">Wszystkie</option>
					<option value="secondary">Wtórny</option>
					<option value="primary">Pierwotny</option>
				</NativeSelect>
			</Field>

			<div className="flex flex-col gap-1">
				<span className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
					Ceny
				</span>
				<ToggleGroup
					type="single"
					variant="outline"
					size="sm"
					spacing={1}
					value={filters.prices}
					onValueChange={(value) => {
						if (value) {
							onChange({ prices: value as AnalyticsSearch["prices"] });
						}
					}}
				>
					<ToggleGroupItem value="real">Realne (CPI)</ToggleGroupItem>
					<ToggleGroupItem value="nominal">Nominalne</ToggleGroupItem>
				</ToggleGroup>
			</div>

			<CitySelect
				cities={cities}
				value={filters.city}
				onChange={(city) => onChange({ city })}
			/>

			<p className="w-full text-xs text-muted-foreground">
				Obserwacje RCN: {int(total)}
			</p>
		</div>
	);
}
