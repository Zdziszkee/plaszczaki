/** Server-only Drizzle conditions shared by the listing endpoints. */

import {
	and,
	between,
	eq,
	gte,
	inArray,
	isNotNull,
	lte,
	type SQL,
	sql,
} from "drizzle-orm";
import { listing } from "#/db/schema";
import {
	type BBox,
	type ListingFilters,
	type PostedWithin,
	PRIMARY_MARKET_SOURCE_IDS,
} from "./listing-filter-types";
import { buildingTypeAliases, heatingAliases } from "./listing-labels";
import {
	escapeLikePattern,
	foldSearchText,
	SEARCH_FOLD_PAIRS,
} from "./listing-search";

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

/**
 * Market as the offer filters see it: primary only for the dedicated new-home
 * catalogues, secondary when the source says so, unknown otherwise.
 */
export function effectiveMarketExpression(): SQL<string> {
	return sql<string>`case
		when ${inArray(listing.sourceId, [...PRIMARY_MARKET_SOURCE_IDS])} then 'primary'
		when coalesce(${listing.market}, 'unknown') = 'secondary' then 'secondary'
		else 'unknown'
	end`;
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
	if (filters.market && !skip.has("market")) {
		conditions.push(sql`${effectiveMarketExpression()} = ${filters.market}`);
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
	if (filters.plotBuildability && !skip.has("plotBuildability")) {
		conditions.push(eq(listing.plotBuildability, filters.plotBuildability));
	}
	if (filters.buildingType && !skip.has("buildingType")) {
		const aliases = buildingTypeAliases(filters.buildingType);
		if (aliases) conditions.push(inArray(listing.buildingType, [...aliases]));
	}
	if (filters.heating && !skip.has("heating")) {
		const aliases = heatingAliases(filters.heating);
		if (aliases) conditions.push(inArray(listing.heating, [...aliases]));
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
 * Case-, diacritic- and superscript-insensitive version of a text column.
 * Applies the same replacements as `foldSearchText`, built from the shared
 * `SEARCH_FOLD_PAIRS` list so the two sides stay in sync.
 */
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
 * Folded, concatenated haystack of every searchable listing column, for a
 * table alias (`listing`, `new`, `old`, or "" for the bare table). The fold
 * chain is built from the shared `SEARCH_FOLD_PAIRS` list so the FTS index,
 * the fallback scan and `foldSearchText` on the client stay in sync.
 */
export function foldedListingHaystack(prefix: string): string {
	const p = prefix ? `${prefix}.` : "";
	let expression = `lower(coalesce(${p}title, '') || ' ' ||
		coalesce(${p}external_id, '') || ' ' ||
		cast(${p}id as text) || ' ' ||
		coalesce(${p}address_text, '') || ' ' ||
		coalesce(${p}city, '') || ' ' ||
		coalesce(${p}street, '') || ' ' ||
		coalesce(${p}district, '') || ' ' ||
		coalesce(${p}commune, '') || ' ' ||
		coalesce(${p}county, '') || ' ' ||
		coalesce(${p}voivodeship, '') || ' ' ||
		coalesce(${p}parcel_id, ''))`;
	for (const [from, to] of SEARCH_FOLD_PAIRS) {
		expression = `replace(${expression}, '${from}', '${to}')`;
	}
	return expression;
}

/**
 * One condition per token: the token must appear in the title, either id, the
 * address fields or the parcel id. Tokens are already folded by
 * `parseListingSearch`.
 *
 * The columns are concatenated into a single haystack so the fold chain runs
 * once per row instead of once per column.
 */
export function listingSearchConditions(tokens: string[]): SQL[] {
	const haystack = sql.raw(foldedListingHaystack("listing"));
	return tokens.map((token) => sql`instr(${haystack}, ${token}) > 0`);
}

/**
 * Rank exact id matches, then exact parcel ids, then exact external ids, then
 * title matches.
 */
export function listingSearchRank(query: string): SQL<number> {
	const folded = foldSearchText(query);
	const parsedId = /^\d+$/.test(folded) ? Number(folded) : Number.NaN;
	const exactId =
		Number.isSafeInteger(parsedId) && parsedId > 0 ? parsedId : -1;
	const title = foldedColumn(sql`${listing.title}`);
	return sql<number>`case
		when ${listing.id} = ${exactId} then 0
		when lower(coalesce(${listing.parcelId}, '')) = ${folded} then 1
		when lower(${listing.externalId}) = ${folded} then 2
		when ${title} like ${`${escapeLikePattern(folded)}%`} escape '!' then 3
		when ${title} like ${likePattern(folded)} escape '!' then 4
		else 5
	end`;
}
