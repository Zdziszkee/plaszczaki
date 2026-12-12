/** Quantized axis domains for the analytics charts. */

/**
 * Round a positive maximum up to a 1/1.5/2/2.5/3/4/5/6/8 x 10^k step.
 *
 * Chart axes follow the displayed rows (a single year has far fewer
 * transactions than the full history), but only in these coarse steps, so
 * switching scopes does not jitter the axis on every small change.
 */
export function niceCeil(value: number): number {
	if (!Number.isFinite(value) || value <= 0) return 1;
	const exponent = Math.floor(Math.log10(value));
	const base = 10 ** exponent;
	const fraction = value / base;
	const step =
		fraction <= 1
			? 1
			: fraction <= 1.5
				? 1.5
				: fraction <= 2
					? 2
					: fraction <= 2.5
						? 2.5
						: fraction <= 3
							? 3
							: fraction <= 4
								? 4
								: fraction <= 5
									? 5
									: fraction <= 6
										? 6
										: fraction <= 8
											? 8
											: 10;
	return step * base;
}

/** [0, niceCeil(max * 1.05)] for counts and bar heights; empty input -> [0, 1]. */
export function countDomain(values: Iterable<number>): [number, number] {
	let max = 0;
	for (const value of values) {
		if (Number.isFinite(value) && value > max) max = value;
	}
	return [0, max > 0 ? niceCeil(max * 1.05) : 1];
}

/**
 * Percent/value domain from the displayed values: a zero baseline, extended
 * below zero only when the data itself is negative (e.g. real rate, deflation).
 */
export function percentDomain(values: Iterable<number>): [number, number] {
	let min = Number.POSITIVE_INFINITY;
	let max = Number.NEGATIVE_INFINITY;
	for (const value of values) {
		if (!Number.isFinite(value)) continue;
		if (value < min) min = value;
		if (value > max) max = value;
	}
	if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
	const high = max > 0 ? niceCeil(max * 1.05) : 0;
	const low = min < 0 ? -niceCeil(-min * 1.05) : 0;
	return high > low ? [low, high] : [0, 1];
}
