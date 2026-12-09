import { describe, expect, it } from "bun:test";
import {
	filtersToSearchParams,
	parseListingFilters,
	sanitizeListingFilters,
} from "./listing-filter-types";

describe("listing market filter", () => {
	it("accepts the offered market values", () => {
		for (const market of ["primary", "secondary"] as const) {
			expect(sanitizeListingFilters({ market })).toEqual({ market });
		}
	});

	it("drops the no-data market and unknown values", () => {
		expect(sanitizeListingFilters({ market: "unknown" })).toEqual({});
		expect(sanitizeListingFilters({ market: "primary_market" })).toEqual({});
	});

	it("round-trips through the URL params", () => {
		const params = filtersToSearchParams({
			market: "primary",
			propertyType: "flat",
		});

		expect(params.get("market")).toBe("primary");
		expect(parseListingFilters(params)).toEqual({
			market: "primary",
			propertyType: "flat",
		});
	});
});
