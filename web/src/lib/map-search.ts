export type MapSearch = {
	listing?: number;
};

export function parseMapSearch(search: Record<string, unknown>): MapSearch {
	const raw = search.listing;
	const parsed = typeof raw === "number" ? raw : Number(raw);
	return Number.isSafeInteger(parsed) && parsed > 0 ? { listing: parsed } : {};
}
