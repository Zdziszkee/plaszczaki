/** Client-safe parsing and normalization for the listing search box. */

export const LISTING_SEARCH_MIN_LENGTH = 2;
export const LISTING_SEARCH_MAX_LENGTH = 100;
export const LISTING_SEARCH_MAX_TOKENS = 5;
export const LISTING_SEARCH_TOKEN_MAX_LENGTH = 40;

export type ParsedListingSearch = {
	/** Trimmed query as typed, used for ranking and display. */
	text: string;
	/** Folded tokens; every token must match for a listing to be returned. */
	tokens: string[];
};

export type ListingSearchResult = {
	id: number;
	title: string | null;
	externalId: string;
	sourceId: string;
	sourceLabel: string;
	city: string | null;
	district: string | null;
	street: string | null;
	addressText: string | null;
	parcelId: string | null;
	pricePln: number | null;
	propertyType: string;
	offerType: string;
	lat: number | null;
	lng: number | null;
};

/**
 * Characters SQLite's ASCII-only `lower()` leaves untouched, each mapped to
 * what `foldSearchText` produces for it. The server-side search builds its SQL
 * fold chain from this list, so the two sides cannot drift apart: Polish
 * letters (both cases), superscripts such as the `m²` in offer titles, and the
 * `ﬁ`/`ﬂ` ligatures.
 */
export const SEARCH_FOLD_PAIRS = [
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
	["¹", "1"],
	["²", "2"],
	["³", "3"],
	["ﬁ", "fi"],
	["ﬂ", "fl"],
] as const;

/**
 * Lowercase and strip diacritics so `lodz` matches `Łódź` and `krakow`
 * matches `Kraków`. NFKD handles most Polish marks; `ł` has no decomposition
 * and is mapped explicitly. Trailing ellipses from truncated offer titles are
 * dropped so the remaining prefix still matches. The SQL side mirrors the
 * results through `SEARCH_FOLD_PAIRS`.
 */
export function foldSearchText(value: string): string {
	return value
		.toLowerCase()
		.normalize("NFKD")
		.replace(/[\u0300-\u036f]/g, "")
		.replace(/ł/g, "l")
		.replace(/…/g, "")
		.replace(/\.{3,}/g, "")
		.replace(/\s+/g, " ")
		.trim();
}

/** Collapse whitespace, cap length and split into at most five tokens. */
export function parseListingSearch(raw: unknown): ParsedListingSearch {
	if (typeof raw !== "string") return { text: "", tokens: [] };
	const text = raw
		.replace(/\s+/g, " ")
		.trim()
		.slice(0, LISTING_SEARCH_MAX_LENGTH);
	if (!text) return { text: "", tokens: [] };
	const tokens = text
		.split(" ")
		.map((token) => token.slice(0, LISTING_SEARCH_TOKEN_MAX_LENGTH))
		.map(foldSearchText)
		.filter(Boolean)
		.slice(0, LISTING_SEARCH_MAX_TOKENS);
	return { text, tokens };
}

/** Parsed query, or null when it is too short to be worth searching. */
export function listingSearchQuery(raw: unknown): ParsedListingSearch | null {
	const parsed = parseListingSearch(raw);
	return parsed.text.length >= LISTING_SEARCH_MIN_LENGTH ? parsed : null;
}

/** Escape LIKE wildcards for a pattern using `!` as the escape character. */
export function escapeLikePattern(value: string): string {
	return value.replace(/[!%_]/g, (character) => `!${character}`);
}
