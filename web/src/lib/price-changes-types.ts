/** Client-safe types for the offer change feed (/zmiany-cen). */

export const PRICE_CHANGE_KINDS = [
	"all",
	"price_down",
	"price_up",
	"price_changed",
	"gone",
	"republished",
	"appeared",
] as const;

export type PriceChangeKind = (typeof PRICE_CHANGE_KINDS)[number];

export const PRICE_CHANGE_DAYS = [7, 30, 90, 365] as const;

export type PriceChangeFilter = {
	kind: PriceChangeKind;
	/** Source id, or "all". */
	source: string;
	days: number;
	offset: number;
};

export const DEFAULT_PRICE_CHANGE_FILTER: PriceChangeFilter = {
	kind: "all",
	source: "all",
	days: 30,
	offset: 0,
};

export type ListingChangeItem = {
	id: number;
	kind: string;
	observedAt: string;
	oldPricePln: number | null;
	newPricePln: number | null;
	oldRentPln: number | null;
	newRentPln: number | null;
	listingId: number;
	title: string | null;
	url: string;
	city: string | null;
	district: string | null;
	street: string | null;
	sourceId: string;
	sourceLabel: string | null;
	propertyType: string;
	offerType: string;
	areaM2: number | null;
	landAreaM2: number | null;
	status: string;
};

export type PriceChangeSummary = {
	drops: number;
	increases: number;
	gone: number;
	republished: number;
	appeared: number;
	total: number;
};

export type PriceChangesPageData = {
	items: ListingChangeItem[];
	summary: PriceChangeSummary;
	sources: { id: string; label: string }[];
	filter: PriceChangeFilter;
	hasMore: boolean;
};

function isKind(value: string): value is PriceChangeKind {
	return (PRICE_CHANGE_KINDS as readonly string[]).includes(value);
}

/** Normalize URL search params (or a server-fn payload) into a valid filter. */
export function parsePriceChangeFilter(
	raw: Record<string, unknown>,
): PriceChangeFilter {
	const kind =
		typeof raw.kind === "string" && isKind(raw.kind) ? raw.kind : "all";
	const source =
		typeof raw.source === "string" && raw.source.trim() !== ""
			? raw.source.trim().slice(0, 80)
			: "all";
	const daysNumber = Number(raw.days);
	const days = (PRICE_CHANGE_DAYS as readonly number[]).includes(daysNumber)
		? daysNumber
		: DEFAULT_PRICE_CHANGE_FILTER.days;
	const offsetNumber = Number(raw.offset);
	const offset =
		Number.isSafeInteger(offsetNumber) && offsetNumber > 0
			? Math.min(offsetNumber, 10_000)
			: 0;
	return { kind, source, days, offset };
}
