import type { ListingPreview } from "#/lib/listing-types";

/**
 * Display formatting for plot (działka) areas.
 *
 * Polish plot listings are quoted per ar (1 ar = 100 m²), not per m², so
 * alert cards and emails show the area in ar and the price per ar. Both
 * values are derived from the stored m² area and total price at display
 * time, which keeps already-sent alert snapshots readable with no backfill.
 */

const arFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 2,
});

const currencyFormatter = new Intl.NumberFormat("pl-PL", {
	style: "currency",
	currency: "PLN",
	maximumFractionDigits: 0,
});

/** Land area of a plot listing in m², falling back to the generic area. */
export function plotAreaM2(
	listing: Pick<ListingPreview, "landAreaM2" | "areaM2">,
): number | null {
	return listing.landAreaM2 ?? listing.areaM2;
}

/** Format an m² area as ar, e.g. 850 → "8,5 ar". Null for missing/non-positive. */
export function formatAreaAr(areaM2: number | null): string | null {
	if (areaM2 === null || !Number.isFinite(areaM2) || areaM2 <= 0) return null;
	return `${arFormatter.format(areaM2 / 100)} ar`;
}

/** Price per ar in PLN, or null when price or area is missing/non-positive. */
export function pricePerArPln(
	pricePln: number | null,
	areaM2: number | null,
): number | null {
	if (
		pricePln === null ||
		areaM2 === null ||
		!Number.isFinite(pricePln) ||
		!Number.isFinite(areaM2) ||
		areaM2 <= 0
	) {
		return null;
	}
	return (pricePln * 100) / areaM2;
}

/** Format a price per ar, e.g. "25 000 zł/ar", or null when not computable. */
export function formatPricePerAr(
	pricePln: number | null,
	areaM2: number | null,
): string | null {
	const perAr = pricePerArPln(pricePln, areaM2);
	return perAr === null ? null : `${currencyFormatter.format(perAr)}/ar`;
}
