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
export type ParcelLandCategory =
	| "agricultural"
	| "forest"
	| "built_up"
	| "water"
	| "other"
	| "unknown";

export type ParcelPlanStatus =
	| "binding"
	| "adoption"
	| "in_progress"
	| "obsolete"
	| "none"
	| "unknown";

/**
 * Whether a plot is building land according to at least one source
 * (description, MPZP, POG or a plan in progress). `no` means no source
 * confirmed it and at least one source explicitly excluded it.
 */
export type PlotBuildability = "yes" | "no" | "unknown";

export type ListingParcelPlan = {
	id: string;
	title: string;
	status: ParcelPlanStatus;
	validFrom: string | null;
	validTo: string | null;
	publishDate: string | null;
	url: string;
};

export type ListingParcelPlanGroup = {
	key: string;
	group: string;
	label: string;
	status: ParcelPlanStatus;
	sourceDate: string | null;
	plans: ListingParcelPlan[];
};

/** Parcel identity, EGiB land class and local plans, as observed by the scraper. */
export type ListingParcelFacts = {
	version: "parcels-v1";
	parcelId: string | null;
	region: string | null;
	commune: string | null;
	landUse: string | null;
	landCategory: ParcelLandCategory;
	landSource: "egib_wfs" | "kieg_wms" | null;
	landSourceDate: string | null;
	areaHa: number | null;
	plans: Record<string, ListingParcelPlanGroup>;
	checkedAt: number;
	sourceUpdatedAt: number | null;
	confidence: "low" | "medium" | "high";
	notes: string[];
};

export type ListingPlanKind = "mpzp" | "pog" | "suikzp";
export type ListingPlanRole = "binding" | "project" | "study" | "archived";
export type ListingPlanMethod =
	| "vector"
	| "raster"
	| "declared"
	| "coverage_only";
export type ListingPlanConfidence = "low" | "medium" | "high";

/** What a plan zone allows: building, open land, or nothing we can prove. */
export type ListingPlanCategory = "building" | "open" | "unknown";

/** One POG planning zone covering (or near) the plot. */
export type ListingPlanZone = {
	symbol: string | null;
	/** Full designation as published, e.g. `217SO`. */
	oznaczenie: string | null;
	/** True for the zone that actually contains the plot. */
	containing: boolean;
	maxCoveragePct: number | null;
	maxIntensity: number | null;
	maxHeightM: number | null;
	minBioPct: number | null;
};

export type ListingPlanConflict = {
	type: string;
	message: string;
};

/** POG/MPZP details stored as a JSON column on `listing_plan`. */
export type ListingPlanDetails = {
	zones?: ListingPlanZone[];
	/** Whether the plot sits inside an OUZ (area uzupełnienia zabudowy). */
	ouz?: boolean | null;
	status?: string | null;
	version?: string | null;
	validFrom?: string | null;
	category?: ListingPlanCategory | null;
	conflict?: ListingPlanConflict | null;
};

/**
 * One plan document (MPZP, POG or study) covering a listing's plot.
 *
 * A plot can legitimately have several: the binding MPZP and the POG with its
 * project are independent documents, not versions of one another.
 */
export type ListingPlan = {
	id: number;
	/** Identifier of the source act, unique per listing. */
	planKey: string;
	kind: ListingPlanKind;
	role: ListingPlanRole;
	status: string | null;
	zoneSymbol: string | null;
	zoneLabel: string | null;
	/** Share of the plot that may be built on, in percent (0-100). */
	buildablePct: number | null;
	method: ListingPlanMethod | null;
	confidence: ListingPlanConfidence | null;
	source: string | null;
	sourceUrl: string | null;
	validFrom: string | null;
	validTo: string | null;
	observedAt: ListingDate | null;
	/** POG zone table / MPZP classification, parsed from the JSON column. */
	details: ListingPlanDetails | null;
};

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
	plotBuildability?: PlotBuildability | null;
	parcelId?: string | null;
	parcelLandUse?: string | null;
	parcelLandCategory?: ParcelLandCategory | null;
	parcelMpzpStatus?: ParcelPlanStatus | null;
	parcelMpzpRef?: string | null;
	parcelMpzpChangedAt?: ListingDate | null;
	parcelPogStatus?: ParcelPlanStatus | null;
	parcelPogRef?: string | null;
	parcelPogChangedAt?: ListingDate | null;
	parcelCheckedAt?: ListingDate | null;
	parcelSourceUpdatedAt?: ListingDate | null;
	parcelFacts?: ListingParcelFacts | null;
	plans?: ListingPlan[];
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
