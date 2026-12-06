import { describe, expect, it } from "bun:test";
import {
	escapeLikePattern,
	foldSearchText,
	listingSearchQuery,
	parseListingSearch,
} from "./listing-search";

describe("listing search", () => {
	it("folds case and Polish diacritics", () => {
		expect(foldSearchText("Łódź")).toBe("lodz");
		expect(foldSearchText("Kraków")).toBe("krakow");
		expect(foldSearchText("ŻÓŁĆ")).toBe("zolc");
	});

	it("collapses whitespace and caps tokens", () => {
		const parsed = parseListingSearch("  mieszkanie   Kraków  ");
		expect(parsed.text).toBe("mieszkanie Kraków");
		expect(parsed.tokens).toEqual(["mieszkanie", "krakow"]);
		expect(parseListingSearch("a b c d e f g").tokens).toHaveLength(5);
	});

	it("ignores non-string input and too-short queries", () => {
		expect(parseListingSearch(null)).toEqual({ text: "", tokens: [] });
		expect(listingSearchQuery(" ")).toBeNull();
		expect(listingSearchQuery("k")).toBeNull();
		expect(listingSearchQuery("12")?.tokens).toEqual(["12"]);
	});

	it("escapes LIKE wildcards", () => {
		expect(escapeLikePattern("100%_!")).toBe("100!%!_!!");
	});
});
