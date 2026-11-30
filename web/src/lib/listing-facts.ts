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
import {
	getListingPenaltyValue,
	getListingSignalValue,
	getRawListingGeoDistance,
} from "#/lib/ranking-engine";
import { CITY_CENTERS } from "#/lib/ranking-spec";
import type {
	RankingCenterCity,
	RankingDate,
	RankingListing,
} from "#/lib/ranking-types";

export type ListingFact = {
	label: string;
	value: string;
	detail?: string;
};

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

function formatFloor(listing: RankingListing): string | null {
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

function formatDate(value: RankingDate | null | undefined): string | null {
	if (value === null || value === undefined) return null;
	const date = value instanceof Date ? value : new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return dateFormatter.format(date);
}

function formatBoolean(value: boolean | null | undefined): string | null {
	if (value === null || value === undefined) return null;
	return value ? "tak" : "nie";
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
	listing: RankingListing,
	distanceKm: number | null,
	centerCity: RankingCenterCity | null,
): ListingFact[] {
	const geo = listing.scoreSignals?.geo;
	const centerLabel = centerCity
		? `${formatDistanceKm(distanceKm)} · ${CITY_CENTERS[centerCity].city}`
		: "nie wybrano centrum";
	return [
		{
			label: "Stacja kolejowa",
			value: formatDistanceKm(
				getRawListingGeoDistance(listing, "rail_station"),
			),
			detail: geo?.rail_station_name ?? undefined,
		},
		{
			label: "Stacja tramwajowa",
			value: formatDistanceKm(getRawListingGeoDistance(listing, "tram_stop")),
			detail: geo?.tram_stop_name ?? undefined,
		},
		{
			label: "Jezioro / zbiornik",
			value: formatDistanceKm(getRawListingGeoDistance(listing, "lake")),
		},
		{
			label: "Rzeka / strumień",
			value: formatDistanceKm(getRawListingGeoDistance(listing, "river")),
		},
		{
			label: "Las",
			value: formatDistanceKm(getRawListingGeoDistance(listing, "forest")),
		},
		{ label: "Centrum miasta", value: centerLabel },
	];
}

export function listingPrimaryFacts(listing: RankingListing): ListingFact[] {
	const ceiling =
		listing.scoreSignals?.metrics?.ceiling_height_m ?? listing.ceilingHeightM;
	const windowsType = formatEnum(listing.windowsType, WINDOWS_LABELS);
	const windowsSignal = getListingSignalValue(listing, "windows");
	const windows =
		windowsType ??
		(windowsSignal === null
			? "brak danych"
			: windowsSignal >= 1
				? "nowe / wymienione"
				: "brak danych");
	const newWindows =
		windowsType && windowsSignal !== null && windowsSignal >= 1
			? `${windows} · wymienione/nowe`
			: windows;
	const insulation = getListingSignalValue(listing, "insulation");
	const buildingPlot = getListingSignalValue(listing, "building_plot");
	const nonBuildingPlot = getListingPenaltyValue(listing, "non_building_plot");
	const utilities = getListingSignalValue(listing, "utilities");

	const facts: ListingFact[] = [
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
		{
			label: "Ocieplenie",
			value:
				insulation === null
					? "brak danych"
					: insulation >= 1
						? "potwierdzone w opisie"
						: "nie potwierdzone",
		},
	];

	if (listing.propertyType === "plot") {
		return [
			{
				label: "Możliwość zabudowy",
				value:
					buildingPlot !== null && buildingPlot >= 1
						? "potwierdzone w opisie"
						: nonBuildingPlot !== null && nonBuildingPlot >= 1
							? "ujemne w opisie"
							: "brak danych",
			},
			{
				label: "Media",
				value:
					utilities === null
						? "brak danych"
						: utilities >= 1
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
		];
	}

	return facts;
}

export function listingSecondaryFacts(listing: RankingListing): ListingFact[] {
	const largeWindows = getListingSignalValue(listing, "large_windows");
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
			value:
				largeWindows === null
					? (formatBoolean(listing.scoreSignals?.metrics?.large_windows) ?? "")
					: largeWindows >= 1
						? "tak"
						: "nie",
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
