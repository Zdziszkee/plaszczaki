/** Client-safe labels for parcel land classes and local-plan statuses. */

import type { ParcelLandCategory, ParcelPlanStatus } from "#/lib/listing-types";

export const LAND_CATEGORY_LABELS: Record<ParcelLandCategory, string> = {
	agricultural: "rolna",
	forest: "leśna",
	built_up: "budowlana",
	water: "wodna",
	other: "inna",
	unknown: "nieznana",
};

export const LAND_CATEGORY_DESCRIPTIONS: Record<ParcelLandCategory, string> = {
	agricultural: "grunty rolne (R, S, Ł, Ps, Br, Wsr, W, Lzr)",
	forest: "grunty leśne (Ls, Lz)",
	built_up:
		"grunty zabudowane i zurbanizowane (B, Ba, Bi, Bp, Bz, K, dr, Tk, Ti, Tp)",
	water: "grunty pod wodami (Wm, Wp, Ws)",
	other: "nieużytki i tereny różne (N, Tr)",
	unknown: "brak danych ewidencyjnych",
};

export const PLAN_STATUS_LABELS: Record<ParcelPlanStatus, string> = {
	binding: "obowiązuje",
	adoption: "w trakcie przyjmowania",
	in_progress: "w opracowaniu",
	obsolete: "nieaktualny",
	none: "brak planu",
	unknown: "brak danych",
};

export function landCategoryLabel(
	value: ParcelLandCategory | null | undefined,
): string {
	return LAND_CATEGORY_LABELS[value ?? "unknown"];
}

export function planStatusLabel(
	value: ParcelPlanStatus | null | undefined,
): string {
	return PLAN_STATUS_LABELS[value ?? "unknown"];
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
