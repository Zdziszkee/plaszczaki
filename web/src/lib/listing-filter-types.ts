/** Client-safe listing filter types and validation. */

import { buildingTypeAliases, heatingAliases } from "./listing-labels";
import type { ParcelLandCategory, PlotBuildability } from "./listing-types";

export const OFFER_TYPES = [
	"sale",
	"rent",
	"auction",
	"lease",
	"other",
] as const;
export type OfferType = (typeof OFFER_TYPES)[number];

export const PROPERTY_TYPES = [
	"flat",
	"house",
	"plot",
	"commercial",
	"garage",
	"room",
	"other",
] as const;
export type PropertyType = (typeof PROPERTY_TYPES)[number];

export const LISTING_SORTS = ["newest"] as const;
export type ListingSort = (typeof LISTING_SORTS)[number];

/** Market values offered by the filters. */
export const LISTING_MARKETS = ["primary", "secondary"] as const;
export type ListingMarket = (typeof LISTING_MARKETS)[number];

/**
 * Sources whose offers make up the primary market. Only the dedicated
 * new-home catalogues count; everything else is secondary or unknown.
 */
export const PRIMARY_MARKET_SOURCE_IDS = [
	"investmap",
	"rynekpierwotny",
] as const;

/** Newest-publication windows for the offer filters. */
export const POSTED_WITHIN_VALUES = ["today", "week", "month"] as const;
export type PostedWithin = (typeof POSTED_WITHIN_VALUES)[number];

export const PARCEL_LAND_CATEGORIES = [
	"agricultural",
	"forest",
	"built_up",
	"water",
	"other",
	"unknown",
] as const satisfies readonly ParcelLandCategory[];

/** Values of the single plot building-land verdict. */
export const PLOT_BUILDABILITY_VALUES = [
	"yes",
	"no",
	"unknown",
] as const satisfies readonly PlotBuildability[];

export type ListingFilters = {
	offerType?: OfferType;
	propertyType?: PropertyType;
	market?: ListingMarket;
	voivodeship?: string;
	sourceId?: string;
	postedWithin?: PostedWithin;
	landCategory?: ParcelLandCategory;
	plotBuildability?: PlotBuildability;
	buildingType?: string;
	heating?: string;
	minPrice?: number;
	maxPrice?: number;
	sort?: ListingSort;
};

export type BBox = {
	minLat: number;
	maxLat: number;
	minLng: number;
	maxLng: number;
};

const OFFER_TYPE_SET = new Set<string>(OFFER_TYPES);
const PROPERTY_TYPE_SET = new Set<string>(PROPERTY_TYPES);
const LISTING_MARKET_SET = new Set<string>(LISTING_MARKETS);
const POSTED_WITHIN_SET = new Set<string>(POSTED_WITHIN_VALUES);
const LAND_CATEGORY_SET = new Set<string>(PARCEL_LAND_CATEGORIES);
const PLOT_BUILDABILITY_SET = new Set<string>(PLOT_BUILDABILITY_VALUES);
const LISTING_SORT_SET = new Set<string>(LISTING_SORTS);

function nonEmptyString(value: unknown): string | undefined {
	if (typeof value !== "string") return undefined;
	const text = value.trim();
	return text || undefined;
}

function positiveInt(value: unknown): number | undefined {
	if (value === null || value === undefined || value === "") return undefined;
	const parsed = typeof value === "number" ? value : Number(value);
	if (!Number.isFinite(parsed) || parsed <= 0) return undefined;
	return Math.trunc(parsed);
}

function numberValue(value: unknown): number | undefined {
	if (value === null || value === undefined || value === "") return undefined;
	const parsed = typeof value === "number" ? value : Number(value);
	return Number.isFinite(parsed) ? parsed : undefined;
}

export function sanitizeListingFilters(value: unknown): ListingFilters {
	if (!value || typeof value !== "object") return {};
	const input = value as Record<string, unknown>;
	const filters: ListingFilters = {};

	const offerType = nonEmptyString(input.offerType);
	if (offerType && OFFER_TYPE_SET.has(offerType)) {
		filters.offerType = offerType as OfferType;
	}

	const propertyType = nonEmptyString(input.propertyType);
	if (propertyType && PROPERTY_TYPE_SET.has(propertyType)) {
		filters.propertyType = propertyType as PropertyType;
	}

	const market = nonEmptyString(input.market);
	if (market && LISTING_MARKET_SET.has(market)) {
		filters.market = market as ListingMarket;
	}

	filters.voivodeship = nonEmptyString(input.voivodeship);
	filters.sourceId = nonEmptyString(input.sourceId);

	const postedWithin = nonEmptyString(input.postedWithin);
	if (postedWithin && POSTED_WITHIN_SET.has(postedWithin)) {
		filters.postedWithin = postedWithin as PostedWithin;
	}

	const landCategory = nonEmptyString(input.landCategory);
	if (landCategory && LAND_CATEGORY_SET.has(landCategory)) {
		filters.landCategory = landCategory as ParcelLandCategory;
	}

	const plotBuildability = nonEmptyString(input.plotBuildability);
	if (plotBuildability && PLOT_BUILDABILITY_SET.has(plotBuildability)) {
		filters.plotBuildability = plotBuildability as PlotBuildability;
	}

	const buildingType = nonEmptyString(input.buildingType);
	if (buildingType && buildingTypeAliases(buildingType)) {
		filters.buildingType = buildingType;
	}

	const heating = nonEmptyString(input.heating);
	if (heating && heatingAliases(heating)) {
		filters.heating = heating;
	}

	filters.minPrice = positiveInt(input.minPrice);
	filters.maxPrice = positiveInt(input.maxPrice);
	const sort = nonEmptyString(input.sort);
	if (sort && LISTING_SORT_SET.has(sort)) {
		filters.sort = sort as ListingSort;
	}
	if (
		filters.minPrice !== undefined &&
		filters.maxPrice !== undefined &&
		filters.minPrice > filters.maxPrice
	) {
		const swap = filters.minPrice;
		filters.minPrice = filters.maxPrice;
		filters.maxPrice = swap;
	}

	return filters;
}

export function parseListingFilters(search: URLSearchParams): ListingFilters {
	return sanitizeListingFilters({
		offerType: search.get("offerType"),
		propertyType: search.get("propertyType"),
		market: search.get("market"),
		voivodeship: search.get("voivodeship"),
		sourceId: search.get("sourceId"),
		postedWithin: search.get("postedWithin"),
		landCategory: search.get("landCategory"),
		plotBuildability: search.get("plotBuildability"),
		buildingType: search.get("buildingType"),
		heating: search.get("heating"),
		minPrice: search.get("minPrice"),
		maxPrice: search.get("maxPrice"),
		sort: search.get("sort"),
	});
}

export function parseBbox(search: URLSearchParams): BBox | null {
	const minLat = numberValue(search.get("minLat"));
	const maxLat = numberValue(search.get("maxLat"));
	const minLng = numberValue(search.get("minLng"));
	const maxLng = numberValue(search.get("maxLng"));
	if (
		minLat === undefined ||
		maxLat === undefined ||
		minLng === undefined ||
		maxLng === undefined
	) {
		return null;
	}

	const bbox: BBox = {
		minLat: Math.max(-90, Math.min(90, Math.min(minLat, maxLat))),
		maxLat: Math.max(-90, Math.min(90, Math.max(minLat, maxLat))),
		minLng: Math.max(-180, Math.min(180, Math.min(minLng, maxLng))),
		maxLng: Math.max(-180, Math.min(180, Math.max(minLng, maxLng))),
	};
	if (bbox.minLat >= bbox.maxLat || bbox.minLng >= bbox.maxLng) {
		return null;
	}
	return bbox;
}

export function filtersToSearchParams(
	filters: ListingFilters,
): URLSearchParams {
	const params = new URLSearchParams();
	if (filters.offerType) params.set("offerType", filters.offerType);
	if (filters.propertyType) {
		params.set("propertyType", filters.propertyType);
	}
	if (filters.market) params.set("market", filters.market);
	if (filters.voivodeship) params.set("voivodeship", filters.voivodeship);
	if (filters.sourceId) params.set("sourceId", filters.sourceId);
	if (filters.postedWithin) {
		params.set("postedWithin", filters.postedWithin);
	}
	if (filters.landCategory) {
		params.set("landCategory", filters.landCategory);
	}
	if (filters.plotBuildability) {
		params.set("plotBuildability", filters.plotBuildability);
	}
	if (filters.buildingType) params.set("buildingType", filters.buildingType);
	if (filters.heating) params.set("heating", filters.heating);
	if (filters.minPrice !== undefined) {
		params.set("minPrice", String(filters.minPrice));
	}
	if (filters.maxPrice !== undefined) {
		params.set("maxPrice", String(filters.maxPrice));
	}
	if (filters.sort) params.set("sort", filters.sort);
	return params;
}
