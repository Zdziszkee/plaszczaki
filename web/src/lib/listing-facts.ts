import {
	BUILDING_MATERIAL_LABELS,
	BUILDING_TYPE_LABELS,
	CONDITION_LABELS,
	formatEnum,
	formatTokenList,
	HEATING_LABELS,
	MARKET_LABELS,
	OWNERSHIP_LABELS,
	PARKING_LABELS,
	SECURITY_LABELS,
	WINDOWS_LABELS,
} from "#/lib/listing-labels";
import type { ListingDate, ListingRecord } from "#/lib/listing-types";
import {
	formatParcelDate,
	landCategoryLabel,
	planStatusLabel,
} from "#/lib/parcel-labels";

export type ListingFact = {
	label: string;
	value: string;
	detail?: string;
};

/** City centres the listing distance facts can be measured against. */
export const LISTING_CENTER_CITIES = {
	krakow: "Kraków",
	katowice: "Katowice",
} as const;

export type ListingCenterCity = keyof typeof LISTING_CENTER_CITIES;

const numberFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 2,
});

const dateFormatter = new Intl.DateTimeFormat("pl-PL", {
	dateStyle: "medium",
});

export function formatDistanceKm(distanceKm: number | null): string {
	if (distanceKm === null || !Number.isFinite(distanceKm)) {
		return "brak danych";
	}
	if (distanceKm < 1) {
		return `${Math.round(distanceKm * 1000).toLocaleString("pl-PL")} m`;
	}
	return `${numberFormatter.format(distanceKm)} km`;
}

export function formatBuildYear(
	buildYear: number | null,
	currentYear = new Date().getFullYear(),
): string {
	if (buildYear === null) return "brak danych";
	if (buildYear > currentYear) return `${buildYear} · w budowie`;
	const age = currentYear - buildYear;
	if (age === 0) return `${buildYear} · nowy`;
	const ageLabel =
		age === 1
			? "1 rok"
			: age % 10 >= 2 && age % 10 <= 4 && !(age % 100 >= 12 && age % 100 <= 14)
				? `${age} lata`
				: `${age} lat`;
	return `${buildYear} · ${ageLabel}`;
}

function formatFloor(listing: ListingRecord): string | null {
	const label = listing.floorLabel?.trim();
	if (label) {
		const numbered = /^(?:floor_)?(\d+)$/i.exec(label);
		if (numbered) {
			const floor = Number(numbered[1]);
			return floor === 0 ? "parter" : `${floor}. piętro`;
		}
		if (["ground_floor", "parter"].includes(label.toLowerCase())) {
			return "parter";
		}
		return label;
	}
	const floor = listing.floor;
	if (floor === null || floor === undefined) return null;
	if (floor === 0) return "parter";
	if (floor < 0) return `${Math.abs(floor)}. piętro podziemne`;
	return `${floor}. piętro`;
}

function formatDate(value: ListingDate | null | undefined): string | null {
	if (value === null || value === undefined) return null;
	const date = value instanceof Date ? value : new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return dateFormatter.format(date);
}

function formatBoolean(value: boolean | null | undefined): string | null {
	if (value === null || value === undefined) return null;
	return value ? "tak" : "nie";
}

function formatTextEvidence(value: boolean | null | undefined): string {
	if (value === null || value === undefined) return "brak danych";
	return value ? "potwierdzone w opisie" : "nie potwierdzone";
}

function formatEnergyCertificate(value: string | null | undefined): string {
	const text = value?.trim();
	if (!text) return "";
	return text.toUpperCase() === "EXEMPT" ? "zwolniony" : text.toUpperCase();
}

function formatNumber(
	value: number | null | undefined,
	suffix = "",
): string | null {
	if (value === null || value === undefined || !Number.isFinite(value)) {
		return null;
	}
	return `${numberFormatter.format(value)}${suffix}`;
}

export function listingDistanceFacts(
	listing: ListingRecord,
	distanceKm: number | null,
	centerCity: ListingCenterCity | null,
): ListingFact[] {
	const geo = listing.facts?.geo;
	const centerLabel = centerCity
		? `${formatDistanceKm(distanceKm)} · ${LISTING_CENTER_CITIES[centerCity]}`
		: "nie wybrano centrum";
	return [
		{
			label: "Stacja kolejowa",
			value: formatDistanceKm(
				geo?.rail_station ?? geo?.rail_station_km ?? null,
			),
			detail: geo?.rail_station_name ?? undefined,
		},
		{
			label: "Stacja tramwajowa",
			value: formatDistanceKm(geo?.tram_stop ?? geo?.tram_stop_km ?? null),
			detail: geo?.tram_stop_name ?? undefined,
		},
		{
			label: "Jezioro / zbiornik",
			value: formatDistanceKm(geo?.lake ?? geo?.lake_km ?? null),
		},
		{
			label: "Rzeka / strumień",
			value: formatDistanceKm(geo?.river ?? geo?.river_km ?? null),
		},
		{
			label: "Las",
			value: formatDistanceKm(geo?.forest ?? geo?.forest_km ?? null),
		},
		{ label: "Centrum miasta", value: centerLabel },
	];
}

export function listingPrimaryFacts(listing: ListingRecord): ListingFact[] {
	const facts = listing.facts;
	const features = facts?.features;
	const ceiling = facts?.metrics.ceiling_height_m ?? listing.ceilingHeightM;
	const windowsType = formatEnum(listing.windowsType, WINDOWS_LABELS);
	const windows =
		windowsType ??
		(features?.new_windows === true ? "nowe / wymienione" : "brak danych");
	const newWindows =
		windowsType && features?.new_windows === true
			? `${windows} · wymienione/nowe`
			: windows;

	const factsList: ListingFact[] = [
		{ label: "Rok budowy", value: formatBuildYear(listing.buildYear) },
		{
			label: "Wysokość sufitów",
			value: formatNumber(ceiling, " m") ?? "brak danych",
		},
		{
			label: "Typ budynku",
			value:
				formatEnum(listing.buildingType, BUILDING_TYPE_LABELS) ?? "brak danych",
		},
		{
			label: "Materiał",
			value:
				formatEnum(listing.buildingMaterial, BUILDING_MATERIAL_LABELS) ??
				"brak danych",
		},
		{
			label: "Stan",
			value: formatEnum(listing.condition, CONDITION_LABELS) ?? "brak danych",
		},
		{
			label: "Rynek",
			value: formatEnum(listing.market, MARKET_LABELS) ?? "brak danych",
		},
		{ label: "Piętro", value: formatFloor(listing) ?? "brak danych" },
		{
			label: "Ogrzewanie",
			value: formatEnum(listing.heating, HEATING_LABELS) ?? "brak danych",
		},
		{ label: "Okna", value: newWindows },
		{ label: "Ocieplenie", value: formatTextEvidence(features?.insulation) },
	];

	if (listing.propertyType === "plot") {
		const buildingPlot = features?.building_plot;
		const utilities = features?.utilities;
		const landValue = listing.parcelLandCategory
			? [landCategoryLabel(listing.parcelLandCategory), listing.parcelLandUse]
					.filter(Boolean)
					.join(" · ")
			: "brak danych";
		const checkedAt = formatParcelDate(listing.parcelCheckedAt);
		return [
			{
				label: "Typ gruntu (EGiB)",
				value: landValue,
				detail: listing.parcelFacts?.landSourceDate
					? `dane z ${formatParcelDate(listing.parcelFacts.landSourceDate)}`
					: undefined,
			},
			{
				label: "MPZP",
				value: listing.parcelMpzpStatus
					? planStatusLabel(listing.parcelMpzpStatus)
					: "brak danych",
				detail: listing.parcelMpzpChangedAt
					? `zmiana ${formatParcelDate(listing.parcelMpzpChangedAt)}`
					: undefined,
			},
			{
				label: "Plan ogólny (POG)",
				value: listing.parcelPogStatus
					? planStatusLabel(listing.parcelPogStatus)
					: "brak danych",
				detail: listing.parcelPogChangedAt
					? `zmiana ${formatParcelDate(listing.parcelPogChangedAt)}`
					: undefined,
			},
			{
				label: "Możliwość zabudowy",
				value:
					buildingPlot === null || buildingPlot === undefined
						? "brak danych"
						: buildingPlot
							? "potwierdzone w opisie"
							: "ujemne w opisie",
			},
			{
				label: "Media",
				value:
					utilities === null || utilities === undefined
						? "brak danych"
						: utilities
							? "wzmianka w opisie"
							: "brak wzmianki",
			},
			{
				label: "Ogrodzenie",
				value: formatBoolean(listing.fenced) ?? "brak danych",
			},
			{
				label: "Rynek",
				value: formatEnum(listing.market, MARKET_LABELS) ?? "brak danych",
			},
			...(checkedAt ? [{ label: "Dane sprawdzone", value: checkedAt }] : []),
		];
	}

	return factsList;
}

export function listingSecondaryFacts(listing: ListingRecord): ListingFact[] {
	const facts = listing.facts;
	const features = facts?.features;
	const outdoor = [
		listing.balcony === true ? "balkon" : null,
		listing.terrace === true ? "taras" : null,
		listing.garden === true ? "ogród" : null,
	].filter((value): value is string => value !== null);
	const candidates: Array<ListingFact | null> = [
		{
			label: "Własność",
			value: formatEnum(listing.ownership, OWNERSHIP_LABELS) ?? "",
		},
		{
			label: "Certyfikat energetyczny",
			value: formatEnergyCertificate(listing.energyCertificate),
		},
		{
			label: "Kondygnacje budynku",
			value: formatNumber(listing.buildingFloors) ?? "",
		},
		{ label: "Winda", value: formatBoolean(listing.elevator) ?? "" },
		{
			label: "Parking",
			value: formatTokenList(listing.parking, PARKING_LABELS) ?? "",
		},
		{
			label: "Miejsca parkingowe",
			value: formatNumber(listing.parkingSpaces) ?? "",
		},
		{ label: "Balkon / taras / ogród", value: outdoor.join(", ") },
		{ label: "Internet", value: formatBoolean(listing.internet) ?? "" },
		{
			label: "Klimatyzacja",
			value: formatBoolean(listing.airConditioning) ?? "",
		},
		{
			label: "Zabezpieczenia",
			value: formatTokenList(listing.security, SECURITY_LABELS) ?? "",
		},
		{ label: "Umeblowane", value: formatBoolean(listing.furnished) ?? "" },
		{ label: "Zwierzęta", value: formatBoolean(listing.petsAllowed) ?? "" },
		{
			label: "Czynsz administracyjny",
			value: formatNumber(listing.administrativeRentPln, " zł") ?? "",
		},
		{ label: "Kaucja", value: formatNumber(listing.depositPln, " zł") ?? "" },
		{ label: "Dostępne od", value: formatDate(listing.availableFrom) ?? "" },
		{
			label: "Duże okna",
			value: formatBoolean(facts?.metrics.large_windows) ?? "",
		},
		{ label: "Urok / klimat", value: formatBoolean(features?.charm) ?? "" },
		{ label: "Góry", value: formatBoolean(features?.mountains) ?? "" },
		{
			label: "Okolica turystyczna",
			value: formatBoolean(features?.tourist_area) ?? "",
		},
		{
			label: "Data aukcji",
			value: formatDate(listing.auctionDate) ?? "",
		},
		{
			label: "Tura aukcji",
			value: formatNumber(listing.auctionRound) ?? "",
		},
	];
	return candidates.filter(
		(fact): fact is ListingFact => fact !== null && Boolean(fact.value),
	);
}
