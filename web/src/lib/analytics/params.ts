/** Query-string parsing shared by the analytics page and its endpoints. */

import {
	ANALYTICS_MARKETS,
	ANALYTICS_MONTH_OPTIONS,
	ANALYTICS_OFFER_TYPES,
	ANALYTICS_PRICE_MODES,
	ANALYTICS_PROPERTY_TYPES,
	ANALYTICS_RCN_KINDS,
	ANALYTICS_RCN_MARKETS,
	ANALYTICS_ROOM_OPTIONS,
	type AnalyticsMarket,
	type AnalyticsMonths,
	type AnalyticsOfferType,
	type AnalyticsPriceMode,
	type AnalyticsPropertyType,
	type AnalyticsRcnKind,
	type AnalyticsRcnMarket,
	type AnalyticsRooms,
	type AnalyticsSearch,
	DEFAULT_ANALYTICS_SEARCH,
} from "./types";

const OFFER_TYPE_SET = new Set<string>(ANALYTICS_OFFER_TYPES);
const PROPERTY_TYPE_SET = new Set<string>(ANALYTICS_PROPERTY_TYPES);
const PRICE_MODE_SET = new Set<string>(ANALYTICS_PRICE_MODES);
const MARKET_SET = new Set<string>(ANALYTICS_MARKETS);
const RCN_KIND_SET = new Set<string>(ANALYTICS_RCN_KINDS);
const RCN_MARKET_SET = new Set<string>(ANALYTICS_RCN_MARKETS);
const ROOM_SET = new Set<string>(ANALYTICS_ROOM_OPTIONS);
const MONTH_SET = new Set<string>(ANALYTICS_MONTH_OPTIONS.map(String));

function text(value: unknown): string | undefined {
	if (typeof value === "number" && Number.isFinite(value)) {
		return String(value);
	}
	if (typeof value !== "string") return undefined;
	const trimmed = value.trim();
	return trimmed || undefined;
}

export function parseAnalyticsSearch(
	search: Record<string, unknown>,
): AnalyticsSearch {
	const offerType = text(search.offerType);
	const propertyType = text(search.propertyType);
	const prices = text(search.prices);
	const city = text(search.city);
	const rooms = text(search.rooms);
	const market = text(search.market);
	const year = Number(text(search.year));
	const rcnKind = text(search.rcnKind);
	const rcnMarket = text(search.rcnMarket);
	const months = text(search.months);

	return {
		offerType:
			offerType && OFFER_TYPE_SET.has(offerType)
				? (offerType as AnalyticsOfferType)
				: DEFAULT_ANALYTICS_SEARCH.offerType,
		propertyType:
			propertyType && PROPERTY_TYPE_SET.has(propertyType)
				? (propertyType as AnalyticsPropertyType)
				: DEFAULT_ANALYTICS_SEARCH.propertyType,
		prices:
			prices && PRICE_MODE_SET.has(prices)
				? (prices as AnalyticsPriceMode)
				: DEFAULT_ANALYTICS_SEARCH.prices,
		city: city ? city.slice(0, 80) : undefined,
		rooms: rooms && ROOM_SET.has(rooms) ? (rooms as AnalyticsRooms) : undefined,
		market:
			market && MARKET_SET.has(market)
				? (market as AnalyticsMarket)
				: undefined,
		year:
			Number.isInteger(year) && year >= 2000 && year <= 2100 ? year : undefined,
		rcnKind:
			rcnKind && RCN_KIND_SET.has(rcnKind)
				? (rcnKind as AnalyticsRcnKind)
				: DEFAULT_ANALYTICS_SEARCH.rcnKind,
		rcnMarket:
			rcnMarket && RCN_MARKET_SET.has(rcnMarket)
				? (rcnMarket as AnalyticsRcnMarket)
				: DEFAULT_ANALYTICS_SEARCH.rcnMarket,
		months:
			months && MONTH_SET.has(months)
				? (Number(months) as AnalyticsMonths)
				: DEFAULT_ANALYTICS_SEARCH.months,
	};
}

/** Accepts the loose objects that server functions and API routes receive. */
export function parseAnalyticsInput(value: unknown): AnalyticsSearch {
	if (!value || typeof value !== "object")
		return { ...DEFAULT_ANALYTICS_SEARCH };
	return parseAnalyticsSearch(value as Record<string, unknown>);
}

export function analyticsSearchParams(
	filters: AnalyticsSearch,
): URLSearchParams {
	const params = new URLSearchParams();
	if (filters.offerType !== DEFAULT_ANALYTICS_SEARCH.offerType) {
		params.set("offerType", filters.offerType);
	}
	if (filters.propertyType !== DEFAULT_ANALYTICS_SEARCH.propertyType) {
		params.set("propertyType", filters.propertyType);
	}
	if (filters.prices !== DEFAULT_ANALYTICS_SEARCH.prices) {
		params.set("prices", filters.prices);
	}
	if (filters.city) params.set("city", filters.city);
	if (filters.rooms) params.set("rooms", filters.rooms);
	if (filters.market) params.set("market", filters.market);
	if (filters.year) params.set("year", String(filters.year));
	if (filters.rcnKind !== DEFAULT_ANALYTICS_SEARCH.rcnKind) {
		params.set("rcnKind", filters.rcnKind);
	}
	if (filters.rcnMarket !== DEFAULT_ANALYTICS_SEARCH.rcnMarket) {
		params.set("rcnMarket", filters.rcnMarket);
	}
	if (filters.months !== DEFAULT_ANALYTICS_SEARCH.months) {
		params.set("months", String(filters.months));
	}
	return params;
}

export function analyticsQueryKey(
	section: string,
	filters: AnalyticsSearch,
): readonly [string, string, AnalyticsSearch] {
	return ["analytics", section, filters] as const;
}
