import { describe, expect, it } from "bun:test";
import {
	formatAreaAr,
	formatPricePerAr,
	plotAreaM2,
	pricePerArPln,
} from "./listing-format";

describe("formatAreaAr", () => {
	it("formats whole ares without decimals", () => {
		expect(formatAreaAr(1000)).toBe("10 ar");
	});

	it("formats fractional ares with a Polish decimal comma", () => {
		expect(formatAreaAr(850)).toBe("8,5 ar");
		expect(formatAreaAr(333)).toBe("3,33 ar");
	});

	it("returns null for missing or non-positive areas", () => {
		expect(formatAreaAr(null)).toBeNull();
		expect(formatAreaAr(0)).toBeNull();
		expect(formatAreaAr(-100)).toBeNull();
	});
});

describe("pricePerArPln / formatPricePerAr", () => {
	it("computes price per ar from total price and m² area", () => {
		expect(pricePerArPln(250_000, 1000)).toBe(25_000);
		expect(formatPricePerAr(250_000, 1000)?.replace(/\s/g, "")).toBe(
			"25000zł/ar",
		);
	});

	it("rounds the displayed price per ar to whole złoty", () => {
		expect(formatPricePerAr(100_000, 333)?.replace(/\s/g, "")).toBe(
			"30030zł/ar",
		);
	});

	it("returns null when price or area is missing", () => {
		expect(pricePerArPln(null, 1000)).toBeNull();
		expect(pricePerArPln(250_000, null)).toBeNull();
		expect(pricePerArPln(250_000, 0)).toBeNull();
		expect(formatPricePerAr(null, 1000)).toBeNull();
	});
});

describe("plotAreaM2", () => {
	it("prefers land area and falls back to the generic area", () => {
		expect(plotAreaM2({ landAreaM2: 1200, areaM2: 900 })).toBe(1200);
		expect(plotAreaM2({ landAreaM2: null, areaM2: 900 })).toBe(900);
		expect(plotAreaM2({ landAreaM2: null, areaM2: null })).toBeNull();
	});
});
