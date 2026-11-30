/** Client-safe canonical listing types shared by the map, facts UI and alerts. */

export type ListingDate = Date | string | number;
export type PriceConfidence = "low" | "medium" | "high";

export type PriceComparableSummary = {
	median: number;
	p25: number;
	p75: number;
	count: number;
	radiusKm: number;
	confidence: PriceConfidence;
};

export type PriceEvidence = {
	listing: PriceComparableSummary | null;
	rcn: PriceComparableSummary | null;
	baseline: {
		low: number;
		median: number;
		high: number;
		count: number;
		level: string;
	} | null;
	benchmark: number | null;
	benchmarkSource: "rcn" | "listings" | "baseline" | null;
	discount: number | null;
	effectiveDiscount: number | null;
	confidence: PriceConfidence | null;
	overpriced: boolean;
};

export type ListingGeoFacts = {
	rail_station?: number | null;
	rail_station_km?: number | null;
	rail_station_name?: string | null;
	tram_stop?: number | null;
	tram_stop_km?: number | null;
	tram_stop_name?: string | null;
	lake?: number | null;
	lake_km?: number | null;
	river?: number | null;
	river_km?: number | null;
	forest?: number | null;
	forest_km?: number | null;
};

/** Objective, presentation-friendly facts extracted by the scraper. */
export type ListingFacts = {
	version: "facts-v1";
	/** Optional during the one-time migration from legacy signals. */
	geo?: ListingGeoFacts;
	metrics: {
		ceiling_height_m: number | null;
		large_windows: boolean | null;
	};
	features?: Partial<{
		insulation: boolean | null;
		new_windows: boolean | null;
		charm: boolean | null;
		building_plot: boolean | null;
		utilities: boolean | null;
		mountains: boolean | null;
		tourist_area: boolean | null;
	}>;
	priceEvidence: PriceEvidence | null;
};

/** Canonical listing fields used by alerts, filters, result cards and map popups. */
export type ListingRecord = {
	id: number;
	externalId: string;
	canonicalKey: string | null;
	url: string;
	title: string | null;
	description: string | null;
	offerType: string;
	propertyType: string;
	market: string | null;
	priceKind: string;
	priceUnit: string;
	pricePln: number | null;
	rentPln: number | null;
	depositPln: number | null;
	pricePerM2Pln: number | null;
	areaM2: number | null;
	landAreaM2: number | null;
	rooms: number | null;
	floor: number | null;
	floorLabel: string | null;
	buildYear: number | null;
	condition: string | null;
	buildingType: string | null;
	buildingMaterial: string | null;
	heating: string | null;
	windowsType: string | null;
	ownership: string | null;
	energyCertificate: string | null;
	ceilingHeightM: number | null;
	buildingFloors: number | null;
	elevator: boolean | null;
	parking: string | null;
	parkingSpaces: number | null;
	balcony: boolean | null;
	terrace: boolean | null;
	garden: boolean | null;
	furnished: boolean | null;
	petsAllowed: boolean | null;
	airConditioning: boolean | null;
	security: string | null;
	internet: boolean | null;
	fenced: boolean | null;
	administrativeRentPln: number | null;
	estimatePln: number | null;
	availableFrom: ListingDate | null;
	voivodeship: string | null;
	county: string | null;
	commune: string | null;
	city: string | null;
	district: string | null;
	street: string | null;
	addressText: string | null;
	lat: number | null;
	lng: number | null;
	geoSource: string | null;
	images: string[];
	sourceId: string;
	sourceLabel: string | null;
	sellerType: string | null;
	sellerName: string | null;
	publishedAt: ListingDate | null;
	modifiedAt: ListingDate | null;
	firstSeenAt: ListingDate;
	lastSeenAt: ListingDate;
	auctionDate: ListingDate | null;
	auctionRound: number | null;
	caseNumber: string | null;
	extractionMethod: string;
	extractionModel: string | null;
	extra: Record<string, unknown>;
	facts: ListingFacts | null;
};

export type ListingPreview = {
	id: number;
	title: string | null;
	url: string;
	image: string | null;
	sourceId: string;
	sourceLabel: string | null;
	offerType: string;
	propertyType: string;
	pricePln: number | null;
	rentPln: number | null;
	areaM2: number | null;
	landAreaM2: number | null;
	rooms: number | null;
	city: string | null;
	district: string | null;
	street: string | null;
	publishedAt: string | null;
	firstSeenAt: string;
};
