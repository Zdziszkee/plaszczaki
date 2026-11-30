import { describe, expect, it } from "bun:test";
import { parseMapSearch } from "./map-search";

describe("map search", () => {
	it("accepts positive listing ids from strings and numbers", () => {
		expect(parseMapSearch({ listing: "42" })).toEqual({ listing: 42 });
		expect(parseMapSearch({ listing: 42 })).toEqual({ listing: 42 });
	});

	it("rejects invalid ids", () => {
		expect(parseMapSearch({})).toEqual({});
		expect(parseMapSearch({ listing: "0" })).toEqual({});
		expect(parseMapSearch({ listing: -1 })).toEqual({});
		expect(parseMapSearch({ listing: "abc" })).toEqual({});
	});
});
