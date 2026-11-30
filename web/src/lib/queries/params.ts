/** Query-string parsing shared by the map and listing endpoints. */

export function numberParam(value: string | null): number | undefined {
	if (!value) return undefined;
	const parsed = Number(value);
	return Number.isFinite(parsed) ? parsed : undefined;
}

/** Clamped, integer row limit for a listing/transaction query. */
export function parseLimit(
	search: URLSearchParams,
	fallback = 2000,
	max = 5000,
): number {
	const requested = numberParam(search.get("limit")) ?? fallback;
	return Math.min(Math.max(Math.trunc(requested), 1), max);
}
