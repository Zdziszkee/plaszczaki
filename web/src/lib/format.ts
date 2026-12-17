/** Shared pl-PL display formatters for PLN amounts and calendar dates. */

const plnFormatter = new Intl.NumberFormat("pl-PL", {
	style: "currency",
	currency: "PLN",
	maximumFractionDigits: 0,
});

const dateFormatter = new Intl.DateTimeFormat("pl-PL", {
	dateStyle: "medium",
});

/** Whole-złoty PLN amount, e.g. "25 000 zł". */
export function formatPln(value: number): string {
	return plnFormatter.format(value);
}

/** Medium pl-PL calendar date, or null for an invalid input. */
export function formatDatePl(value: Date | number | string): string | null {
	const date = value instanceof Date ? value : new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return dateFormatter.format(date);
}
