/** Formatting helpers and the shared chart palette for /analizy. */

export const CHART_COLORS = [
	"var(--chart-1)",
	"var(--chart-2)",
	"var(--chart-3)",
	"var(--chart-4)",
	"var(--chart-5)",
] as const;

const integer = new Intl.NumberFormat("pl-PL", { maximumFractionDigits: 0 });
const compact = new Intl.NumberFormat("pl-PL", {
	notation: "compact",
	maximumFractionDigits: 1,
});
const monthFormat = new Intl.DateTimeFormat("pl-PL", {
	month: "short",
	year: "2-digit",
});

export function int(value: number | null | undefined): string {
	return value === null || value === undefined
		? "—"
		: integer.format(Math.round(value));
}

export function dec(value: number | null | undefined, digits = 1): string {
	return value === null || value === undefined
		? "—"
		: new Intl.NumberFormat("pl-PL", {
				maximumFractionDigits: digits,
				minimumFractionDigits: digits,
			}).format(value);
}

export function pln(value: number | null | undefined): string {
	return value === null || value === undefined ? "—" : `${int(value)} zł`;
}

export function plnM2(value: number | null | undefined): string {
	return value === null || value === undefined ? "—" : `${int(value)} zł/m²`;
}

export function percent(value: number | null | undefined, digits = 1): string {
	return value === null || value === undefined
		? "—"
		: `${new Intl.NumberFormat("pl-PL", {
				maximumFractionDigits: digits,
			}).format(value)}%`;
}

export function signedPercent(
	value: number | null | undefined,
	digits = 1,
): string {
	if (value === null || value === undefined) return "—";
	const formatted = new Intl.NumberFormat("pl-PL", {
		maximumFractionDigits: digits,
	}).format(value);
	return `${value > 0 ? "+" : ""}${formatted}%`;
}

export function compactNumber(value: number): string {
	return compact.format(value);
}

export function monthLabel(key: string): string {
	const match = /^(\d{4})-(\d{2})$/.exec(key);
	if (!match) return key;
	const month = Number(match[2]);
	// Date would silently roll "2026-13" into January 2027.
	if (month < 1 || month > 12) return key;
	return monthFormat.format(new Date(Number(match[1]), month - 1, 1));
}

export function quarterLabel(key: string): string {
	return key.replace(" Q", " · Q");
}

export function roomLabel(key: string): string {
	return key === "5+" ? "5+" : key;
}
