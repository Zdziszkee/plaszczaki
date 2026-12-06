import type { ListingDetails } from "#/lib/listing-details";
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
	PLOT_BUILDABILITY_LABELS,
	SECURITY_LABELS,
	SELLER_TYPE_LABELS,
	stringValue,
	WINDOWS_LABELS,
} from "#/lib/listing-labels";
import { formatParcelDate, landCategoryLabel } from "#/lib/parcel-labels";

export type ListingAttribute = {
	label: string;
	value: string;
};

export type ListingAttributeGroup = {
	title: string;
	attributes: ListingAttribute[];
};

const numberFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 2,
});

const currencyFormatter = new Intl.NumberFormat("pl-PL", {
	style: "currency",
	currency: "PLN",
	maximumFractionDigits: 0,
});

const distanceFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 1,
});

function numberValue(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export function formatAreaValue(value: number | null): string | null {
	return value === null ? null : `${numberFormatter.format(value)} m²`;
}

export function formatRoomsValue(value: number | null): string | null {
	return value === null ? null : `${value} pok.`;
}

export function formatFloorValue(
	floor: number | null,
	floorLabel: string | null,
): string | null {
	const label = stringValue(floorLabel);
	if (label) {
		const numbered = /^(?:floor_)?(\d+)$/i.exec(label);
		if (numbered) {
			const parsed = Number(numbered[1]);
			return parsed === 0 ? "parter" : `${parsed}. piętro`;
		}
		if (["ground_floor", "parter"].includes(label.toLowerCase())) {
			return "parter";
		}
		return label;
	}
	if (floor === null) return null;
	if (floor === 0) return "parter";
	if (floor < 0) return `${Math.abs(floor)}. piętro podziemne`;
	return `${floor}. piętro`;
}

function formatMoney(value: number | null): string | null {
	return value === null ? null : currencyFormatter.format(value);
}

function formatDateValue(
	value: string | null,
	withTime = false,
): string | null {
	if (!value) return null;
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return new Intl.DateTimeFormat("pl-PL", {
		dateStyle: "medium",
		...(withTime ? { timeStyle: "short" as const } : {}),
	}).format(date);
}

function formatBoolean(value: boolean | null): string | null {
	return value === null ? null : value ? "Tak" : "Nie";
}

function plural(value: number, one: string, few: string, many: string): string {
	const mod10 = value % 10;
	const mod100 = value % 100;
	if (value === 1) return one;
	if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
	return many;
}

function formatCount(
	value: number | null,
	one: string,
	few: string,
	many: string,
): string | null {
	return value === null ? null : `${value} ${plural(value, one, few, many)}`;
}

function formatDistanceKm(value: number | null): string | null {
	if (value === null || !Number.isFinite(value)) return null;
	if (value < 1) return `${Math.round(value * 1000)} m`;
	return `${distanceFormatter.format(value)} km`;
}

function formatOutdoor(
	details: Pick<ListingDetails, "balcony" | "terrace">,
): string | null {
	const features = [
		details.balcony === true ? "balkon" : null,
		details.terrace === true ? "taras" : null,
	].filter((feature): feature is string => feature !== null);
	if (features.length > 0) return features.join(" i ");
	return details.balcony === false && details.terrace === false ? "brak" : null;
}

function formatEnergyCertificate(value: string | null): string | null {
	const text = stringValue(value);
	if (!text) return null;
	return text.toUpperCase() === "EXEMPT" ? "zwolniony" : text.toUpperCase();
}

/** Which sources contributed to the single building-land verdict. */
function plotBuildabilityDetail(details: ListingDetails): string | null {
	const sources = new Set<string>();
	if (details.facts?.features?.building_plot === true) {
		sources.add("opis ogłoszenia");
	}
	for (const plan of details.plans ?? []) {
		if (plan.details?.category !== "building") continue;
		if (plan.kind === "mpzp") sources.add("MPZP");
		else if (plan.kind === "pog") sources.add("plan ogólny");
		else sources.add("studium");
	}
	if (details.plotBuildability === "yes") {
		return sources.size > 0 ? `źródło: ${[...sources].join(", ")}` : null;
	}
	if (details.plotBuildability === "no") {
		return "brak potwierdzenia w źródłach";
	}
	return null;
}

/**
 * Every attribute group worth showing for this listing.
 *
 * The map popup used to stop at ten rows, which hid heating, parking, windows
 * and the publication date. Groups keep the same facts readable now that all
 * of them are rendered.
 */
export function listingAttributeGroups(
	details: ListingDetails,
): ListingAttributeGroup[] {
	const groups: ListingAttributeGroup[] = [];
	const seen = new Set<string>();

	const push = (title: string): ListingAttributeGroup => {
		const group: ListingAttributeGroup = { title, attributes: [] };
		groups.push(group);
		return group;
	};

	const add = (
		group: ListingAttributeGroup,
		label: string,
		value: string | null | undefined,
		detail?: string | null,
		options: { placeholder?: boolean } = {},
	) => {
		if (seen.has(label)) return;
		const text = stringValue(value);
		if (!text || text === "unknown" || text === "unspecified") {
			if (!options.placeholder) return;
			seen.add(label);
			group.attributes.push({ label, value: "brak" });
			return;
		}
		const extra = stringValue(detail);
		seen.add(label);
		group.attributes.push({
			label,
			value: extra ? `${text} · ${extra}` : text,
		});
	};

	/** Core attributes: an absent source value is shown as "brak". */
	const addRequired = (
		group: ListingAttributeGroup,
		label: string,
		value: string | null | undefined,
		detail?: string | null,
	) => add(group, label, value, detail, { placeholder: true });

	const propertyType = details.propertyType;
	const isPlot = propertyType === "plot";
	const hasBuilding = [
		"flat",
		"house",
		"commercial",
		"room",
		"garage",
	].includes(propertyType);

	const basics = push("Podstawowe");
	if (isPlot) {
		addRequired(
			basics,
			"Powierzchnia działki",
			formatAreaValue(details.landAreaM2 ?? details.areaM2),
		);
	} else {
		addRequired(
			basics,
			"Powierzchnia użytkowa",
			formatAreaValue(details.areaM2),
		);
		if (details.landAreaM2 !== null) {
			add(basics, "Powierzchnia działki", formatAreaValue(details.landAreaM2));
		}
	}
	addRequired(basics, "Liczba pokoi", formatRoomsValue(details.rooms));
	if (!isPlot && propertyType !== "house") {
		addRequired(
			basics,
			"Piętro",
			formatFloorValue(details.floor, details.floorLabel),
		);
	}
	addRequired(
		basics,
		"Liczba pięter",
		formatCount(details.buildingFloors, "piętro", "piętra", "pięter"),
	);
	if (!isPlot) {
		addRequired(
			basics,
			"Rok budowy",
			details.buildYear === null ? null : String(details.buildYear),
		);
	}
	addRequired(basics, "Rynek", formatEnum(details.market, MARKET_LABELS));
	if (isPlot) {
		addRequired(
			basics,
			"Użytek (EGiB)",
			details.parcelLandCategory
				? [details.parcelLandUse, landCategoryLabel(details.parcelLandCategory)]
						.filter(Boolean)
						.join(" · ")
				: null,
		);
		add(
			basics,
			"Możliwość zabudowy",
			isPlot
				? (PLOT_BUILDABILITY_LABELS[details.plotBuildability ?? ""] ??
						"brak danych")
				: null,
			isPlot ? plotBuildabilityDetail(details) : null,
		);
		add(basics, "Dane z", formatParcelDate(details.parcelCheckedAt));
	}
	addRequired(
		basics,
		"Własność",
		formatEnum(details.ownership, OWNERSHIP_LABELS),
	);
	if (["rent", "lease"].includes(details.offerType)) {
		addRequired(basics, "Dostępne od", formatDateValue(details.availableFrom));
	}
	addRequired(basics, "Opublikowano", formatDateValue(details.publishedAt));

	if (hasBuilding) {
		const building = push("Budynek");
		addRequired(
			building,
			"Typ budynku",
			formatEnum(details.buildingType, BUILDING_TYPE_LABELS),
		);
		addRequired(
			building,
			"Materiał budynku",
			formatEnum(details.buildingMaterial, BUILDING_MATERIAL_LABELS),
		);
		addRequired(
			building,
			"Stan",
			formatEnum(details.condition, CONDITION_LABELS),
		);
		addRequired(
			building,
			"Ogrzewanie",
			formatEnum(details.heating, HEATING_LABELS),
		);
		addRequired(
			building,
			"Okna",
			formatEnum(details.windowsType, WINDOWS_LABELS),
		);
		addRequired(
			building,
			"Certyfikat energetyczny",
			formatEnergyCertificate(details.energyCertificate),
		);
		const ceiling =
			details.ceilingHeightM ?? details.facts?.metrics.ceiling_height_m ?? null;
		addRequired(
			building,
			"Wysokość sufitu",
			ceiling === null ? null : `${numberFormatter.format(ceiling)} m`,
		);
		addRequired(building, "Winda", formatBoolean(details.elevator));
		if (details.facts?.features?.insulation === true) {
			add(building, "Ocieplenie", "tak");
		}
		if (details.facts?.features?.new_windows === true) {
			add(building, "Nowe okna", "tak");
		}
		if (details.facts?.metrics.large_windows === true) {
			add(building, "Duże okna", "tak");
		}
	}

	const amenities = push("Wyposażenie");
	addRequired(
		amenities,
		"Parking",
		formatTokenList(details.parking, PARKING_LABELS),
	);
	addRequired(
		amenities,
		"Miejsca parkingowe",
		formatCount(details.parkingSpaces, "miejsce", "miejsca", "miejsc"),
	);
	if (["flat", "house", "commercial", "room"].includes(propertyType)) {
		addRequired(amenities, "Balkon / taras", formatOutdoor(details));
	}
	if (["house", "plot"].includes(propertyType)) {
		addRequired(amenities, "Ogród", formatBoolean(details.garden));
	}
	if (["rent", "lease"].includes(details.offerType)) {
		addRequired(amenities, "Umeblowane", formatBoolean(details.furnished));
		addRequired(amenities, "Zwierzęta", formatBoolean(details.petsAllowed));
	} else {
		add(amenities, "Umeblowane", formatBoolean(details.furnished));
		add(amenities, "Zwierzęta", formatBoolean(details.petsAllowed));
	}
	add(amenities, "Klimatyzacja", formatBoolean(details.airConditioning));
	add(amenities, "Internet", formatBoolean(details.internet));
	add(
		amenities,
		"Zabezpieczenia",
		formatTokenList(details.security, SECURITY_LABELS),
	);
	if (["house", "plot"].includes(propertyType)) {
		addRequired(amenities, "Ogrodzenie", formatBoolean(details.fenced));
	}
	if (["rent", "lease"].includes(details.offerType)) {
		addRequired(amenities, "Kaucja", formatMoney(details.depositPln));
		addRequired(
			amenities,
			"Czynsz administracyjny",
			formatMoney(details.administrativeRentPln),
		);
	}
	if (isPlot) {
		if (details.facts?.features?.utilities === true) {
			add(amenities, "Media", "wzmianka w opisie");
		}
	}

	const neighbourhood = push("Okolica");
	const geo = details.facts?.geo;
	add(
		neighbourhood,
		"Stacja kolejowa",
		formatDistanceKm(geo?.rail_station_km ?? geo?.rail_station ?? null),
		geo?.rail_station_name,
	);
	add(
		neighbourhood,
		"Tramwaj",
		formatDistanceKm(geo?.tram_stop_km ?? geo?.tram_stop ?? null),
		geo?.tram_stop_name,
	);
	add(
		neighbourhood,
		"Las",
		formatDistanceKm(geo?.forest_km ?? geo?.forest ?? null),
	);
	add(
		neighbourhood,
		"Jezioro / zbiornik",
		formatDistanceKm(geo?.lake_km ?? geo?.lake ?? null),
	);
	add(
		neighbourhood,
		"Rzeka / strumień",
		formatDistanceKm(geo?.river_km ?? geo?.river ?? null),
	);
	if (details.facts?.features?.mountains === true) {
		add(neighbourhood, "Góry", "tak");
	}
	if (details.facts?.features?.tourist_area === true) {
		add(neighbourhood, "Okolica turystyczna", "tak");
	}
	if (details.facts?.features?.charm === true) {
		add(neighbourhood, "Urok / klimat", "tak");
	}

	const offer = push("Ogłoszenie");
	const sellerName = stringValue(details.sellerName);
	const sellerType = formatEnum(details.sellerType, SELLER_TYPE_LABELS);
	addRequired(offer, "Sprzedawca", sellerName ?? sellerType);
	if (sellerName) addRequired(offer, "Typ sprzedawcy", sellerType);
	addRequired(offer, "Źródło", stringValue(details.sourceLabel));
	add(offer, "ID w źródle", stringValue(details.externalId));

	return groups.filter((group) => group.attributes.length > 0);
}

/** Facts already present on the map pin, shown while details are loading. */
export function quickListingAttributes(
	properties: Record<string, unknown>,
): ListingAttribute[] {
	const attributes: ListingAttribute[] = [];
	const seen = new Set<string>();
	const add = (label: string, value: string | null) => {
		const text = stringValue(value);
		if (
			!text ||
			text === "unknown" ||
			text === "unspecified" ||
			seen.has(label)
		) {
			return;
		}
		seen.add(label);
		attributes.push({ label, value: text });
	};

	const propertyType = stringValue(properties.propertyType);
	const isPlot = propertyType === "plot";
	const buildYear = numberValue(properties.buildYear);

	if (isPlot) {
		add(
			"Powierzchnia działki",
			formatAreaValue(
				numberValue(properties.landAreaM2) ?? numberValue(properties.areaM2),
			),
		);
		const buildability = stringValue(properties.plotBuildability);
		add(
			"Możliwość zabudowy",
			buildability
				? (PLOT_BUILDABILITY_LABELS[buildability] ?? buildability)
				: null,
		);
	} else {
		add(
			"Powierzchnia użytkowa",
			formatAreaValue(numberValue(properties.areaM2)),
		);
	}
	add("Liczba pokoi", formatRoomsValue(numberValue(properties.rooms)));
	if (!isPlot && propertyType !== "house") {
		add(
			"Piętro",
			formatFloorValue(
				numberValue(properties.floor),
				stringValue(properties.floorLabel),
			),
		);
	}
	add("Rok budowy", buildYear === null ? null : String(buildYear));
	add("Rynek", formatEnum(stringValue(properties.market), MARKET_LABELS));
	add(
		"Typ budynku",
		formatEnum(stringValue(properties.buildingType), BUILDING_TYPE_LABELS),
	);
	add(
		"Ogrzewanie",
		formatEnum(stringValue(properties.heating), HEATING_LABELS),
	);
	add("Stan", formatEnum(stringValue(properties.condition), CONDITION_LABELS));
	add(
		"Własność",
		formatEnum(stringValue(properties.ownership), OWNERSHIP_LABELS),
	);
	add(
		"Parking",
		formatTokenList(stringValue(properties.parking), PARKING_LABELS),
	);

	return attributes;
}
