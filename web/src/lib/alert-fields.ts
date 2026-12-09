/** Client-safe catalog of every listing field that alert rules may target. */

import type {
	AlertCondition,
	AlertDefinition,
	AlertFieldCategory,
	AlertFieldDefinition,
	AlertFieldKind,
	AlertFieldOption,
	AlertOperator,
} from "#/lib/alert-types";
import {
	BUILDING_MATERIAL_LABELS,
	BUILDING_TYPE_LABELS,
	CONDITION_LABELS,
	HEATING_LABELS,
	OWNERSHIP_LABELS,
	PARKING_LABELS,
	SECURITY_LABELS,
	WINDOWS_LABELS,
} from "#/lib/listing-labels";

/** Operators accepted by each field kind. Keep these lists in sync with alert-validation. */
export const TEXT_OPERATORS: readonly AlertOperator[] = [
	"contains",
	"notContains",
	"eq",
	"neq",
	"in",
	"notIn",
	"present",
	"missing",
];

export const ENUM_OPERATORS: readonly AlertOperator[] = [
	"eq",
	"neq",
	"in",
	"notIn",
	"present",
	"missing",
];

export const TOKEN_OPERATORS: readonly AlertOperator[] = [
	"contains",
	"notContains",
	"eq",
	"neq",
	"in",
	"notIn",
	"present",
	"missing",
];

export const NUMBER_OPERATORS: readonly AlertOperator[] = [
	"eq",
	"neq",
	"lt",
	"lte",
	"gt",
	"gte",
	"between",
	"present",
	"missing",
];

export const DATE_OPERATORS: readonly AlertOperator[] = [
	"eq",
	"neq",
	"lt",
	"lte",
	"gt",
	"gte",
	"between",
	"inLast",
	"inNext",
	"present",
	"missing",
];

export const BOOLEAN_OPERATORS: readonly AlertOperator[] = [
	"eq",
	"neq",
	"present",
	"missing",
];

export const GEO_OPERATORS: readonly AlertOperator[] = [
	"withinRadius",
	"present",
	"missing",
];

export const JSON_OPERATORS: readonly AlertOperator[] = [
	"contains",
	"notContains",
	"present",
	"missing",
];

const CATEGORY_LABELS: Record<AlertFieldCategory, string> = {
	offer: "Oferta",
	price: "Cena",
	property: "Nieruchomość",
	building: "Budynek",
	amenities: "Udogodnienia",
	location: "Lokalizacja",
	distances: "Odległości (przyroda i kolej)",
	dates: "Daty",
	seller: "Sprzedawca",
	facts: "Fakty i cechy",
	advanced: "Zaawansowane",
};

const CATEGORY_ORDER: readonly AlertFieldCategory[] = [
	"offer",
	"price",
	"property",
	"building",
	"amenities",
	"location",
	"distances",
	"dates",
	"seller",
	"facts",
	"advanced",
];

function option(value: string, label: string): AlertFieldOption {
	return { value, label };
}

function optionsFromLabels(
	labels: Record<string, string>,
	extra: readonly AlertFieldOption[] = [],
): AlertFieldOption[] {
	return [
		...Object.entries(labels).map(([value, label]) => option(value, label)),
		...extra,
	];
}

function field(
	id: string,
	label: string,
	category: AlertFieldCategory,
	kind: AlertFieldKind,
	operators: readonly AlertOperator[],
	extra: Partial<
		Pick<AlertFieldDefinition, "options" | "unit" | "description">
	> = {},
): AlertFieldDefinition {
	return {
		id,
		label,
		category,
		kind,
		operators: [...operators],
		...extra,
	};
}

const OFFER_TYPE_OPTIONS = [
	option("sale", "sprzedaż"),
	option("rent", "wynajem"),
	option("auction", "aukcja"),
	option("lease", "dzierżawa"),
	option("other", "inna"),
];

const PROPERTY_TYPE_OPTIONS = [
	option("flat", "mieszkanie"),
	option("house", "dom"),
	option("plot", "działka"),
	option("commercial", "lokal"),
	option("garage", "garaż"),
	option("room", "pokój"),
	option("other", "inna"),
];

const MARKET_OPTIONS = [
	option("primary", "rynek pierwotny"),
	option("secondary", "rynek wtórny"),
	option("unknown", "nieznany"),
];

const PRICE_KIND_OPTIONS = [
	option("asking", "cena ofertowa"),
	option("starting", "cena wywoławcza"),
	option("call", "cena do negocjacji / zapytaj"),
	option("unknown", "nieznana"),
];

const PRICE_UNIT_OPTIONS = [
	option("total", "łączna"),
	option("monthly", "miesięczna"),
	option("per_m2", "za m²"),
];

const SELLER_TYPE_OPTIONS = [
	option("private", "osoba prywatna"),
	option("agency", "agencja"),
	option("developer", "deweloper"),
	option("government", "instytucja publiczna"),
	option("bailiff", "komornik"),
	option("bank", "bank"),
	option("company", "firma"),
	option("utility", "spółka komunalna"),
	option("other", "inny"),
];

const GEO_SOURCE_OPTIONS = [
	option("source", "dane źródłowe"),
	option("geocoded_address", "geokodowany adres"),
	option("geocoder", "geokoder"),
	option("manual", "ręcznie"),
];

const EXTRACTION_METHOD_OPTIONS = [
	option("adapter", "adapter"),
	option("llm", "model językowy"),
	option("hybrid", "hybrydowa"),
];

const PRICE_CONFIDENCE_OPTIONS = [
	option("low", "niska"),
	option("medium", "średnia"),
	option("high", "wysoka"),
];

const ENERGY_CERTIFICATE_OPTIONS = [
	option("A", "A"),
	option("B", "B"),
	option("C", "C"),
	option("D", "D"),
	option("E", "E"),
	option("F", "F"),
	option("G", "G"),
	option("EXEMPT", "zwolniony"),
];

/**
 * Every canonical `ListingRecord` attribute plus the derived fields used by
 * live preview. IDs deliberately mirror `ListingRecord` property names.
 */
export const ALERT_FIELDS: readonly AlertFieldDefinition[] = [
	// Offer
	field("id", "ID oferty", "offer", "number", NUMBER_OPERATORS),
	field("externalId", "ID źródłowe", "offer", "text", TEXT_OPERATORS),
	field("canonicalKey", "Klucz kanoniczny", "offer", "text", TEXT_OPERATORS),
	field("url", "URL oferty", "offer", "text", TEXT_OPERATORS),
	field("title", "Tytuł", "offer", "text", TEXT_OPERATORS),
	field("sourceId", "Źródło", "offer", "text", TEXT_OPERATORS),
	field("sourceLabel", "Nazwa źródła", "offer", "text", TEXT_OPERATORS),
	field("offerType", "Typ oferty", "offer", "enum", ENUM_OPERATORS, {
		options: OFFER_TYPE_OPTIONS,
	}),
	field("propertyType", "Typ nieruchomości", "offer", "enum", ENUM_OPERATORS, {
		options: PROPERTY_TYPE_OPTIONS,
	}),
	field("market", "Rynek", "offer", "enum", ENUM_OPERATORS, {
		options: MARKET_OPTIONS,
	}),
	field("priceKind", "Rodzaj ceny", "offer", "enum", ENUM_OPERATORS, {
		options: PRICE_KIND_OPTIONS,
	}),
	field("priceUnit", "Jednostka ceny", "offer", "enum", ENUM_OPERATORS, {
		options: PRICE_UNIT_OPTIONS,
	}),

	// Price
	field("pricePln", "Cena", "price", "currency", NUMBER_OPERATORS, {
		unit: "zł",
	}),
	field("rentPln", "Czynsz", "price", "currency", NUMBER_OPERATORS, {
		unit: "zł",
	}),
	field("depositPln", "Kaucja", "price", "currency", NUMBER_OPERATORS, {
		unit: "zł",
	}),
	field(
		"administrativeRentPln",
		"Czynsz administracyjny",
		"price",
		"currency",
		NUMBER_OPERATORS,
		{
			unit: "zł",
		},
	),
	field("estimatePln", "Wycena", "price", "currency", NUMBER_OPERATORS, {
		unit: "zł",
	}),
	field("pricePerM2Pln", "Cena za m²", "price", "currency", NUMBER_OPERATORS, {
		unit: "zł/m²",
	}),
	field(
		"effectivePrice",
		"Cena efektywna",
		"price",
		"currency",
		NUMBER_OPERATORS,
		{
			unit: "zł",
			description: "Cena ofertowa, a dla wynajmu jej brakujący czynsz.",
		},
	),
	field(
		"pricePerM2",
		"Cena za m² (efektywna)",
		"price",
		"currency",
		NUMBER_OPERATORS,
		{ unit: "zł/m²" },
	),
	field(
		"priceBenchmark",
		"Benchmark cenowy",
		"price",
		"currency",
		NUMBER_OPERATORS,
		{
			unit: "zł/m²",
		},
	),
	field(
		"priceDiscount",
		"Rabat względem benchmarku",
		"price",
		"number",
		NUMBER_OPERATORS,
	),
	field(
		"priceEffectiveDiscount",
		"Efektywny rabat",
		"price",
		"number",
		NUMBER_OPERATORS,
	),
	field("priceConfidence", "Pewność wyceny", "price", "enum", ENUM_OPERATORS, {
		options: PRICE_CONFIDENCE_OPTIONS,
	}),

	// Property
	field("areaM2", "Powierzchnia", "property", "number", NUMBER_OPERATORS, {
		unit: "m²",
	}),
	field(
		"landAreaM2",
		"Powierzchnia działki",
		"property",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "m²",
		},
	),
	field("rooms", "Liczba pokoi", "property", "number", NUMBER_OPERATORS),
	field("floor", "Piętro", "property", "number", NUMBER_OPERATORS),
	field("floorLabel", "Piętro (opis)", "property", "text", TEXT_OPERATORS),
	field("buildYear", "Rok budowy", "property", "number", NUMBER_OPERATORS),
	field(
		"plotBuildability",
		"Możliwość zabudowy",
		"property",
		"enum",
		ENUM_OPERATORS,
		{
			options: [
				option("yes", "budowlana"),
				option("no", "niebudowlana"),
				option("unknown", "brak danych"),
			],
			description:
				"Jedna ocena działki: potwierdzona przez opis, MPZP, plan ogólny lub plan w opracowaniu.",
		},
	),
	field("condition", "Stan", "property", "enum", ENUM_OPERATORS, {
		options: optionsFromLabels(CONDITION_LABELS),
	}),

	// Building
	field("buildingType", "Typ budynku", "building", "enum", ENUM_OPERATORS, {
		options: optionsFromLabels(BUILDING_TYPE_LABELS, [
			option("detached", "dom wolnostojący"),
			option("terraced", "dom szeregowy"),
			option("villa", "willa"),
		]),
	}),
	field(
		"buildingMaterial",
		"Materiał budynku",
		"building",
		"enum",
		ENUM_OPERATORS,
		{ options: optionsFromLabels(BUILDING_MATERIAL_LABELS) },
	),
	field("heating", "Ogrzewanie", "building", "enum", ENUM_OPERATORS, {
		options: optionsFromLabels(HEATING_LABELS),
	}),
	field("windowsType", "Okna", "building", "enum", ENUM_OPERATORS, {
		options: optionsFromLabels(WINDOWS_LABELS),
	}),
	field("ownership", "Własność", "building", "enum", ENUM_OPERATORS, {
		options: optionsFromLabels(OWNERSHIP_LABELS),
	}),
	field(
		"energyCertificate",
		"Certyfikat energetyczny",
		"building",
		"enum",
		ENUM_OPERATORS,
		{ options: ENERGY_CERTIFICATE_OPTIONS },
	),
	field(
		"ceilingHeightM",
		"Wysokość sufitu",
		"building",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "m",
		},
	),
	field(
		"buildingFloors",
		"Liczba kondygnacji",
		"building",
		"number",
		NUMBER_OPERATORS,
	),
	field("elevator", "Winda", "building", "boolean", BOOLEAN_OPERATORS),

	// Amenities
	field("parking", "Parking", "amenities", "tokenList", TOKEN_OPERATORS, {
		options: optionsFromLabels(PARKING_LABELS),
	}),
	field(
		"parkingSpaces",
		"Miejsca parkingowe",
		"amenities",
		"number",
		NUMBER_OPERATORS,
	),
	field("balcony", "Balkon", "amenities", "boolean", BOOLEAN_OPERATORS),
	field("terrace", "Taras", "amenities", "boolean", BOOLEAN_OPERATORS),
	field("garden", "Ogród", "amenities", "boolean", BOOLEAN_OPERATORS),
	field("furnished", "Umeblowanie", "amenities", "boolean", BOOLEAN_OPERATORS),
	field("petsAllowed", "Zwierzęta", "amenities", "boolean", BOOLEAN_OPERATORS),
	field(
		"airConditioning",
		"Klimatyzacja",
		"amenities",
		"boolean",
		BOOLEAN_OPERATORS,
	),
	field(
		"security",
		"Zabezpieczenia",
		"amenities",
		"tokenList",
		TOKEN_OPERATORS,
		{
			options: optionsFromLabels(SECURITY_LABELS),
		},
	),
	field("internet", "Internet", "amenities", "boolean", BOOLEAN_OPERATORS),
	field("fenced", "Ogrodzenie", "amenities", "boolean", BOOLEAN_OPERATORS),

	// Location
	field("voivodeship", "Województwo", "location", "text", TEXT_OPERATORS),
	field("county", "Powiat", "location", "text", TEXT_OPERATORS),
	field("commune", "Gmina", "location", "text", TEXT_OPERATORS),
	field("city", "Miasto", "location", "text", TEXT_OPERATORS),
	field("district", "Dzielnica", "location", "text", TEXT_OPERATORS),
	field("street", "Ulica", "location", "text", TEXT_OPERATORS),
	field("addressText", "Adres", "location", "text", TEXT_OPERATORS),
	field(
		"lat",
		"Szerokość geograficzna",
		"location",
		"number",
		NUMBER_OPERATORS,
	),
	field("lng", "Długość geograficzna", "location", "number", NUMBER_OPERATORS),
	field(
		"geoSource",
		"Źródło geolokalizacji",
		"location",
		"enum",
		ENUM_OPERATORS,
		{
			options: GEO_SOURCE_OPTIONS,
		},
	),
	field(
		"distanceFromPoint",
		"Odległość od punktu",
		"location",
		"geoRadius",
		GEO_OPERATORS,
		{ unit: "km" },
	),

	// Distances to nature and rail, measured by the scraper for geocoded offers
	// and stored in `facts.geo`. A missing value means "nothing within reach",
	// not "zero", so `missing` and `lte` behave differently.
	field(
		"geoRailStationKm",
		"Odległość od stacji kolejowej",
		"distances",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "km",
			description:
				"Mieszkania, domy i działki. Dane do 10 km; brak wartości oznacza brak stacji w tym zasięgu.",
		},
	),
	field(
		"geoForestKm",
		"Odległość od lasu",
		"distances",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "km",
			description:
				"Tylko domy i działki. Dane do 10 km; brak wartości oznacza brak lasu w tym zasięgu.",
		},
	),
	field(
		"geoRiverKm",
		"Odległość od rzeki",
		"distances",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "km",
			description:
				"Tylko domy i działki. Dane do 10 km; brak wartości oznacza brak rzeki w tym zasięgu.",
		},
	),
	field(
		"geoLakeKm",
		"Odległość od jeziora",
		"distances",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "km",
			description:
				"Tylko domy i działki. Dane do 10 km; brak wartości oznacza brak jeziora w tym zasięgu.",
		},
	),
	field(
		"geoTramStopKm",
		"Odległość od przystanku tramwajowego",
		"distances",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "km",
			description:
				"Mieszkania, domy i działki. Dane do 3 km; brak wartości oznacza brak przystanku w tym zasięgu.",
		},
	),

	// Dates
	field("availableFrom", "Dostępne od", "dates", "date", DATE_OPERATORS),
	field("publishedAt", "Data publikacji", "dates", "date", DATE_OPERATORS),
	field("modifiedAt", "Data modyfikacji", "dates", "date", DATE_OPERATORS),
	field("firstSeenAt", "Pierwsze wykrycie", "dates", "date", DATE_OPERATORS),
	field("lastSeenAt", "Ostatnie wykrycie", "dates", "date", DATE_OPERATORS),
	field("auctionDate", "Data aukcji", "dates", "date", DATE_OPERATORS),

	// Seller
	field("sellerType", "Typ sprzedającego", "seller", "enum", ENUM_OPERATORS, {
		options: SELLER_TYPE_OPTIONS,
	}),
	field("sellerName", "Sprzedający", "seller", "text", TEXT_OPERATORS),

	// Extracted facts and derived measurements
	field("largeWindows", "Duże okna", "facts", "boolean", BOOLEAN_OPERATORS),
	field(
		"featureInsulation",
		"Ocieplenie",
		"facts",
		"boolean",
		BOOLEAN_OPERATORS,
	),
	field(
		"featureNewWindows",
		"Nowe okna",
		"facts",
		"boolean",
		BOOLEAN_OPERATORS,
	),
	field(
		"featureCharm",
		"Klimat / charakter",
		"facts",
		"boolean",
		BOOLEAN_OPERATORS,
	),
	field(
		"featureBuildingPlot",
		"Możliwość zabudowy (sam opis)",
		"facts",
		"boolean",
		BOOLEAN_OPERATORS,
		{
			description:
				"Wyłącznie wzmianka w opisie oferty; pełna ocena jest w polu „Możliwość zabudowy”.",
		},
	),
	field("featureUtilities", "Media", "facts", "boolean", BOOLEAN_OPERATORS),
	field("featureMountains", "Góry", "facts", "boolean", BOOLEAN_OPERATORS),
	field(
		"featureTouristArea",
		"Obszar turystyczny",
		"facts",
		"boolean",
		BOOLEAN_OPERATORS,
	),
	field(
		"ceilingHeight",
		"Wysokość sufitu (fakty)",
		"facts",
		"number",
		NUMBER_OPERATORS,
		{
			unit: "m",
			description: "Metryka z faktów, z fallbackiem do pola oferty.",
		},
	),

	// Advanced / raw payloads
	field("description", "Opis", "advanced", "text", TEXT_OPERATORS),
	field("images", "Zdjęcia", "advanced", "json", JSON_OPERATORS),
	field("imageCount", "Liczba zdjęć", "advanced", "number", NUMBER_OPERATORS),
	field("auctionRound", "Tura aukcji", "advanced", "number", NUMBER_OPERATORS),
	field("caseNumber", "Sygnatura sprawy", "advanced", "text", TEXT_OPERATORS),
	field(
		"extractionMethod",
		"Metoda ekstrakcji",
		"advanced",
		"enum",
		ENUM_OPERATORS,
		{
			options: EXTRACTION_METHOD_OPTIONS,
		},
	),
	field(
		"extractionModel",
		"Model ekstrakcji",
		"advanced",
		"text",
		TEXT_OPERATORS,
	),
	field("extra", "Dodatkowe dane", "advanced", "json", JSON_OPERATORS),
	field(
		"extraJson",
		"Dodatkowe dane (JSON)",
		"advanced",
		"json",
		JSON_OPERATORS,
	),
	field("facts", "Fakty", "advanced", "json", JSON_OPERATORS),
];

const FIELD_BY_ID = new Map(
	ALERT_FIELDS.map((definition) => [definition.id, definition] as const),
);

export function getAlertField(id: string): AlertFieldDefinition | undefined {
	return FIELD_BY_ID.get(id);
}

export type AlertFieldGroup = {
	id: AlertFieldCategory;
	label: string;
	fields: readonly AlertFieldDefinition[];
};

export const ALERT_FIELD_GROUPS: readonly AlertFieldGroup[] =
	CATEGORY_ORDER.map((category) => ({
		id: category,
		label: CATEGORY_LABELS[category],
		fields: ALERT_FIELDS.filter(
			(definition) => definition.category === category,
		),
	}));

/**
 * Node ids are persisted with the definition, so a counter that restarts with
 * every page load would hand a new condition the id of an already stored one.
 * Random ids stay unique across sessions.
 */
export function createNodeId(prefix: string): string {
	const random =
		typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
			? crypto.randomUUID()
			: `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
	return `${prefix}-${random}`;
}

/** Build a condition with a sensible default operator for the chosen field. */
export function createCondition(fieldId = "offerType"): AlertCondition {
	const definition = getAlertField(fieldId) ?? getAlertField("offerType");
	const fieldName = definition?.id ?? fieldId;
	const operator = definition?.operators[0] ?? "eq";
	return {
		id: createNodeId("condition"),
		type: "condition",
		field: fieldName,
		operator,
	};
}

/** The default rule: version 1 with no conditions. */
export function defaultAlertDefinition(): AlertDefinition {
	return {
		version: 1,
		conditions: [],
	};
}
