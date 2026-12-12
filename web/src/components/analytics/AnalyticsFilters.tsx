import { RotateCcwIcon } from "lucide-react";
import type * as React from "react";
import { NativeSelect } from "#/components/alerts/native-select";
import { Button } from "#/components/ui/button";
import { int } from "#/lib/analytics/format";
import type { AnalyticsSearch } from "#/lib/analytics/types";

type FilterProps = {
	filters: AnalyticsSearch;
	cities: string[];
	offerTotal: number;
	rcnTotal: number;
	onChange: (patch: Partial<AnalyticsSearch>) => void;
	onReset: () => void;
};

const ROOMS = ["1", "2", "3", "4", "5+"] as const;
const MONTHS = [
	{ value: 1, label: "1 miesiąc" },
	{ value: 3, label: "3 miesiące" },
	{ value: 6, label: "6 miesięcy" },
	{ value: 12, label: "1 rok" },
	{ value: 36, label: "3 lata" },
	{ value: 60, label: "5 lat" },
	{ value: 120, label: "10 lat" },
] as const;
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

export default function AnalyticsFilters({
	filters,
	cities,
	offerTotal,
	rcnTotal,
	onChange,
	onReset,
}: FilterProps) {
	return (
		<div className="rounded-xl border bg-card/80 p-4 shadow-sm backdrop-blur">
			<div className="flex flex-wrap items-end gap-3">
				<div className="flex flex-col gap-1">
					<span className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
						Oferty
					</span>
					<div className="flex flex-wrap gap-1">
						{OFFER_TYPES.map((type) => (
							<Button
								key={type.value}
								size="sm"
								variant={
									filters.offerType === type.value ? "default" : "outline"
								}
								onClick={() => onChange({ offerType: type.value })}
							>
								{type.label}
							</Button>
						))}
					</div>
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

				<div className="flex flex-col gap-1">
					<span className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
						Ceny RCN
					</span>
					<div className="flex gap-1">
						<Button
							size="sm"
							variant={filters.prices === "real" ? "default" : "outline"}
							onClick={() => onChange({ prices: "real" })}
						>
							Realne (CPI)
						</Button>
						<Button
							size="sm"
							variant={filters.prices === "nominal" ? "default" : "outline"}
							onClick={() => onChange({ prices: "nominal" })}
						>
							Nominalne
						</Button>
					</div>
				</div>

				<Field label="Miasto">
					<NativeSelect
						aria-label="Miasto"
						value={filters.city ?? ""}
						onChange={(event) =>
							onChange({ city: event.target.value || undefined })
						}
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

				<Field label="Zakres czasu">
					<NativeSelect
						aria-label="Zakres czasu"
						value={String(filters.months)}
						onChange={(event) =>
							onChange({
								months: Number(event.target.value) as AnalyticsSearch["months"],
							})
						}
					>
						{MONTHS.map((months) => (
							<option key={months.value} value={months.value}>
								{months.label}
							</option>
						))}
					</NativeSelect>
				</Field>

				<Button size="sm" variant="ghost" onClick={onReset} className="ml-auto">
					<RotateCcwIcon data-icon="inline-start" />
					Reset
				</Button>
			</div>

			<p className="mt-3 text-xs text-muted-foreground">
				Oferty: {int(offerTotal)} · obserwacje RCN w okresie: {int(rcnTotal)}
			</p>
		</div>
	);
}
