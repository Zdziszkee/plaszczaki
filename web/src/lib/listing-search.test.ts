import { describe, expect, it } from "bun:test";
import {
	escapeLikePattern,
	foldSearchText,
	listingSearchQuery,
	parseListingSearch,
	SEARCH_FOLD_PAIRS,
} from "./listing-search";

describe("listing search", () => {
	it("folds case and Polish diacritics", () => {
		expect(foldSearchText("Łódź")).toBe("lodz");
		expect(foldSearchText("Kraków")).toBe("krakow");
		expect(foldSearchText("ŻÓŁĆ")).toBe("zolc");
	});

	it("folds superscripts so copied offer titles match", () => {
		expect(foldSearchText("47,21 m²")).toBe("47,21 m2");
		expect(parseListingSearch("3 pokoje 47,21 m² Balkon").tokens).toEqual([
			"3",
			"pokoje",
			"47,21",
			"m2",
			"balkon",
		]);
	});

	it("keeps every SQL fold pair in sync with the JS folding", () => {
		for (const [from, to] of SEARCH_FOLD_PAIRS) {
			expect(foldSearchText(from)).toBe(to);
		}
	});

	it("drops ellipses from truncated titles", () => {
		expect(foldSearchText("Mieszkanie z ogrodem…")).toBe(
			"mieszkanie z ogrodem",
		);
		expect(foldSearchText("Mieszkanie z ogrodem...")).toBe(
			"mieszkanie z ogrodem",
		);
	});

	it("collapses whitespace and caps tokens", () => {
		const parsed = parseListingSearch("  mieszkanie   Kraków  ");
		expect(parsed.text).toBe("mieszkanie Kraków");
		expect(parsed.tokens).toEqual(["mieszkanie", "krakow"]);
		expect(parseListingSearch("a b c d e f g").tokens).toHaveLength(5);
	});

	it("keeps a parcel id intact as a search token", () => {
		expect(parseListingSearch("121105_2.0001.1").tokens).toEqual([
			"121105_2.0001.1",
		]);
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
