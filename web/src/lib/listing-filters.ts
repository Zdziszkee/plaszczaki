/** Server-only Drizzle conditions shared by the listing endpoints. */

import {
	and,
	between,
	eq,
	gte,
	isNotNull,
	lte,
	type SQL,
	sql,
} from "drizzle-orm";
import { listing } from "#/db/schema";
import type {
	BBox,
	ListingFilters,
	PostedWithin,
} from "./listing-filter-types";
import { escapeLikePattern, foldSearchText } from "./listing-search";

type FilterKey = keyof ListingFilters;

const DAY_MS = 24 * 60 * 60 * 1000;

/** Newest-publication cutoff: start of the local day, or a rolling window. */
export function postedWithinCutoff(
	window: PostedWithin,
	now: Date = new Date(),
): number {
	if (window === "today") {
		const start = new Date(now);
		start.setHours(0, 0, 0, 0);
		return start.getTime();
	}
	if (window === "week") return now.getTime() - 7 * DAY_MS;
	return now.getTime() - 30 * DAY_MS;
}

/** Publication date with the scraper's discovery date as a fallback. */
export function postedAtExpression(): SQL<number> {
	return sql<number>`coalesce(${listing.publishedAt}, ${listing.firstSeenAt})`;
}

export function postedWithinCondition(window: PostedWithin, now?: Date): SQL {
	return gte(postedAtExpression(), postedWithinCutoff(window, now));
}

/** Listing filters applied directly in SQLite. */
export function buildListingConditions(
	filters: ListingFilters,
	bbox: BBox | null,
	omit: readonly FilterKey[] = [],
): SQL[] {
	const skip = new Set<FilterKey>(omit);
	const conditions: SQL[] = [isNotNull(listing.lat), isNotNull(listing.lng)];

	if (bbox) {
		conditions.push(
			between(listing.lat, bbox.minLat, bbox.maxLat),
			between(listing.lng, bbox.minLng, bbox.maxLng),
		);
	}

	if (filters.offerType && !skip.has("offerType")) {
		conditions.push(eq(listing.offerType, filters.offerType));
	}
	if (filters.propertyType && !skip.has("propertyType")) {
		conditions.push(eq(listing.propertyType, filters.propertyType));
	}
	if (filters.voivodeship && !skip.has("voivodeship")) {
		conditions.push(eq(listing.voivodeship, filters.voivodeship));
	}
	if (filters.sourceId && !skip.has("sourceId")) {
		conditions.push(eq(listing.sourceId, filters.sourceId));
	}
	if (filters.postedWithin && !skip.has("postedWithin")) {
		conditions.push(postedWithinCondition(filters.postedWithin));
	}
	if (filters.landCategory && !skip.has("landCategory")) {
		conditions.push(eq(listing.parcelLandCategory, filters.landCategory));
	}
	if (filters.mpzpStatus && !skip.has("mpzpStatus")) {
		conditions.push(eq(listing.parcelMpzpStatus, filters.mpzpStatus));
	}
	if (filters.pogStatus && !skip.has("pogStatus")) {
		conditions.push(eq(listing.parcelPogStatus, filters.pogStatus));
	}
	if (filters.minPrice !== undefined && !skip.has("minPrice")) {
		conditions.push(gte(listing.pricePln, filters.minPrice));
	}
	if (filters.maxPrice !== undefined && !skip.has("maxPrice")) {
		conditions.push(lte(listing.pricePln, filters.maxPrice));
	}

	return conditions;
}

export function combineConditions(conditions: SQL[]): SQL | undefined {
	return and(...conditions);
}

/**
 * Polish letters SQLite's ASCII-only lower() leaves untouched. Both cases are
 * replaced explicitly, mirroring `foldSearchText` in `listing-search.ts`.
 */
const SEARCH_FOLD_PAIRS = [
	["Ą", "a"],
	["ą", "a"],
	["Ć", "c"],
	["ć", "c"],
	["Ę", "e"],
	["ę", "e"],
	["Ł", "l"],
	["ł", "l"],
	["Ń", "n"],
	["ń", "n"],
	["Ó", "o"],
	["ó", "o"],
	["Ś", "s"],
	["ś", "s"],
	["Ź", "z"],
	["ź", "z"],
	["Ż", "z"],
	["ż", "z"],
] as const;

/** Case- and Polish-diacritic-insensitive version of a text column. */
function foldedColumn(column: SQL): SQL<string> {
	let expression = sql<string>`lower(coalesce(${column}, ''))`;
	for (const [from, to] of SEARCH_FOLD_PAIRS) {
		expression = sql<string>`replace(${expression}, ${from}, ${to})`;
	}
	return expression;
}

function likePattern(value: string): string {
	return `%${escapeLikePattern(value)}%`;
}

/**
 * One condition per token: the token must appear in the title, either id, or
 * the address fields. Tokens are already folded by `parseListingSearch`.
 *
 * The columns are concatenated into a single haystack so the fold chain runs
 * once per row instead of once per column.
 */
export function listingSearchConditions(tokens: string[]): SQL[] {
	const haystack = foldedColumn(sql`
		coalesce(${listing.title}, '') || ' ' ||
		coalesce(${listing.externalId}, '') || ' ' ||
		cast(${listing.id} as text) || ' ' ||
		coalesce(${listing.addressText}, '') || ' ' ||
		coalesce(${listing.city}, '') || ' ' ||
		coalesce(${listing.street}, '') || ' ' ||
		coalesce(${listing.district}, '')
	`);
	return tokens.map((token) => sql`instr(${haystack}, ${token}) > 0`);
}

/** Rank exact id matches, then exact external ids, then title matches. */
export function listingSearchRank(query: string): SQL<number> {
	const folded = foldSearchText(query);
	const parsedId = /^\d+$/.test(folded) ? Number(folded) : Number.NaN;
	const exactId =
		Number.isSafeInteger(parsedId) && parsedId > 0 ? parsedId : -1;
	const title = foldedColumn(sql`${listing.title}`);
	return sql<number>`case
		when ${listing.id} = ${exactId} then 0
		when lower(${listing.externalId}) = ${folded} then 1
		when ${title} like ${`${escapeLikePattern(folded)}%`} escape '!' then 2
		when ${title} like ${likePattern(folded)} escape '!' then 3
		else 4
	end`;
}
