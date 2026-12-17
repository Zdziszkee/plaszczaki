import { createServerFn } from "@tanstack/react-start";
import { cached, cacheKey } from "#/lib/analytics/cache";
import { gapPayload } from "#/lib/analytics/gap.server";
import { macroPayload } from "#/lib/analytics/macro.server";
import { offersPayload } from "#/lib/analytics/offers.server";
import { parseAnalyticsInput } from "#/lib/analytics/params";
import { rcnPayload } from "#/lib/analytics/rcn.server";
import type {
	AnalyticsSearch,
	GapPayload,
	MacroPayload,
	OffersPayload,
	RcnPayload,
} from "#/lib/analytics/types";

const TTL_MS = 30 * 60 * 1000;

export const getOffersAnalytics = createServerFn({ method: "GET" })
	.validator((value: unknown) => parseAnalyticsInput(value))
	.handler(async ({ data }): Promise<OffersPayload> => {
		const filters: AnalyticsSearch = data;
		return cached(cacheKey("offers", filters), TTL_MS, () =>
			offersPayload(filters),
		);
	});

export const getRcnAnalytics = createServerFn({ method: "GET" })
	.validator((value: unknown) => parseAnalyticsInput(value))
	.handler(async ({ data }): Promise<RcnPayload> => {
		const filters: AnalyticsSearch = data;
		return cached(cacheKey("rcn", filters), TTL_MS, () => rcnPayload(filters));
	});

export const getGapAnalytics = createServerFn({ method: "GET" })
	.validator((value: unknown) => parseAnalyticsInput(value))
	.handler(async ({ data }): Promise<GapPayload> => {
		const filters: AnalyticsSearch = data;
		return cached(
			cacheKey("gap", {
				months: filters.months,
				prices: filters.prices,
				year: filters.year,
			}),
			TTL_MS,
			() => gapPayload(filters),
		);
	});

export const getMacroAnalytics = createServerFn({ method: "GET" }).handler(
	async (): Promise<MacroPayload> => macroPayload(),
);
