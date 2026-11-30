#!/usr/bin/env bun
/**
 * Warm `data/cache/analytics-macro.json` with the macro indicators used by
 * /analizy (NBP rates, CPI, 10Y yields, mortgages, credit stress, rent yields).
 *
 * Usage: bun run data:macro
 */

import { macroPayload } from "../src/lib/analytics/macro.server";

const macro = await macroPayload();

console.log(
	JSON.stringify(
		{
			generatedAt: macro.generatedAt,
			stale: macro.stale,
			errors: macro.errors,
			referenceRate: macro.referenceRate?.latest,
			interbank3m: macro.interbank?.latest,
			cpi: macro.cpi?.latest,
			bond10y: macro.bondYield?.latest,
			bondSpread: macro.bondYield?.spread.at(-1)?.value,
			mortgageRrso: macro.mortgage?.rrsoMedian,
			creditStress: macro.creditStress?.national,
			rentYieldCities: macro.rentYield?.cities.length,
			wibor3m: macro.wibor?.latest,
			wiborFixings: macro.wibor?.points.length,
			polstr: macro.polstr
				? {
						...macro.polstr,
						points: macro.polstr.points.length,
					}
				: null,
		},
		null,
		2,
	),
);
