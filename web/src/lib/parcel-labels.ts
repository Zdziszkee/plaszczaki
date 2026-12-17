/** Client-safe labels for parcel land classes and local-plan statuses. */

import type { ParcelLandCategory } from "#/lib/listing-types";

export const LAND_CATEGORY_LABELS: Record<ParcelLandCategory, string> = {
	agricultural: "rolna",
	forest: "leśna",
	built_up: "budowlana",
	water: "wodna",
	other: "inna",
	unknown: "nieznana",
};

export function landCategoryLabel(
	value: ParcelLandCategory | null | undefined,
): string {
	return LAND_CATEGORY_LABELS[value ?? "unknown"];
}

export function formatParcelDate(
	value: Date | number | string | null | undefined,
): string | null {
	if (value === null || value === undefined || value === "") return null;
	const date = value instanceof Date ? value : new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return new Intl.DateTimeFormat("pl-PL", {
		day: "2-digit",
		month: "2-digit",
		year: "numeric",
	}).format(date);
}
