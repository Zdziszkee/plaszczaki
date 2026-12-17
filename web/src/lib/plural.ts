/** Polish plural form for a count: 1 → one, 2-4 → few, otherwise many. */
export function polishPlural(
	value: number,
	one: string,
	few: string,
	many: string,
): string {
	const mod10 = value % 10;
	const mod100 = value % 100;
	if (value === 1) return one;
	if (mod10 >= 2 && mod10 <= 4 && !(mod100 >= 12 && mod100 <= 14)) return few;
	return many;
}
