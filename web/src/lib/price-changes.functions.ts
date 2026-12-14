import { createServerFn } from "@tanstack/react-start";
import { priceChangesPageData } from "#/lib/price-changes.server";
import {
	type PriceChangesPageData,
	parsePriceChangeFilter,
} from "#/lib/price-changes-types";

export const getPriceChangesPageData = createServerFn({ method: "GET" })
	.validator((value: unknown) =>
		parsePriceChangeFilter(
			value && typeof value === "object"
				? (value as Record<string, unknown>)
				: {},
		),
	)
	.handler(async ({ data }): Promise<PriceChangesPageData> => {
		return priceChangesPageData(data);
	});
