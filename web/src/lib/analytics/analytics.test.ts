import { describe, expect, test } from "bun:test";
import { monthLabel, quarterLabel, signedPercent } from "./format";
import { mergeWiborPoints } from "./macro.server";
import {
	analyticsQueryKey,
	analyticsSearchParams,
	parseAnalyticsInput,
	parseAnalyticsSearch,
} from "./params";
import { countDomain, niceCeil, percentDomain } from "./scale";
import {
	analyticsUpperBoundIso,
	countyLabel,
	foldCity,
	isMonthComplete,
	isQuarterComplete,
	monthsCutoffIso,
} from "./sql";
import { DEFAULT_ANALYTICS_SEARCH } from "./types";

describe("analytics search parsing", () => {
	test("fills defaults for an empty search", () => {
		expect(parseAnalyticsSearch({})).toEqual(DEFAULT_ANALYTICS_SEARCH);
	});

	test("rejects unknown enum values but keeps valid ones", () => {
		const parsed = parseAnalyticsSearch({
			offerType: "lease",
			propertyType: "castle",
			prices: "nominal",
			rooms: "9",
			rcnKind: "plot",
			rcnMarket: "primary",
			market: "primary",
			months: "36",
			city: "  Kraków  ",
		});
		expect(parsed.offerType).toBe("lease");
		expect(parsed.propertyType).toBe("flat");
		expect(parsed.prices).toBe("nominal");
		expect(parsed.rooms).toBeUndefined();
		expect(parsed.rcnKind).toBe("plot");
		expect(parsed.rcnMarket).toBe("primary");
		expect(parsed.market).toBe("primary");
		expect(parsed.months).toBe(36);
		expect(parsed.city).toBe("Kraków");
	});

	test("accepts loose server-function input", () => {
		expect(parseAnalyticsInput(null)).toEqual(DEFAULT_ANALYTICS_SEARCH);
		expect(parseAnalyticsInput({ months: 60 }).months).toBe(60);
		expect(parseAnalyticsInput({ months: 0 }).months).toBe(0);
		expect(parseAnalyticsInput({ months: 6 }).months).toBe(6);
	});

	test("omits default values from shareable URLs", () => {
		const params = analyticsSearchParams(DEFAULT_ANALYTICS_SEARCH);
		expect(params.toString()).toBe("");
		const custom = analyticsSearchParams({
			...DEFAULT_ANALYTICS_SEARCH,
			city: "Kraków",
			months: 36,
			rcnKind: "plot",
			propertyType: "house",
			prices: "nominal",
			market: "primary",
		});
		expect(custom.get("city")).toBe("Kraków");
		expect(custom.get("months")).toBe("36");
		expect(custom.get("rcnKind")).toBe("plot");
		expect(custom.get("propertyType")).toBe("house");
		expect(custom.get("prices")).toBe("nominal");
		expect(custom.get("market")).toBe("primary");
		expect(custom.get("offerType")).toBeNull();
	});

	test("query keys include the whole filter object", () => {
		expect(analyticsQueryKey("offers", DEFAULT_ANALYTICS_SEARCH)[0]).toBe(
			"analytics",
		);
	});
});

describe("city folding", () => {
	test("folds case, diacritics and spacing", () => {
		expect(foldCity("Kraków")).toBe("KRAKOW");
		expect(foldCity("KRAKÓW")).toBe("KRAKOW");
		expect(foldCity("KOśCIELISKO")).toBe("KOSCIELISKO");
		expect(foldCity("Kościelisko")).toBe("KOSCIELISKO");
		expect(foldCity("  Nowy   Sącz ")).toBe("NOWY SACZ");
		expect(foldCity("Łódź")).toBe("LODZ");
		expect(foldCity("")).toBe("");
	});

	test("maps Małopolskie TERYT codes to labels", () => {
		expect(countyLabel("1206")).toBe("krakowski");
		expect(countyLabel("1261")).toBe("Kraków (miasto)");
		expect(countyLabel("1215")).toBe("suski");
		expect(countyLabel("9999")).toBe("9999");
	});
});

describe("wibor fixing merge", () => {
	test("finwire wins ties and the result is sorted by date", () => {
		const merged = mergeWiborPoints(
			[
				{ period: "2026-01-02", value: 3.97 },
				{ period: "2026-12-10", value: 3.87 },
			],
			[
				{ period: "2026-12-11", value: 3.85 },
				{ period: "2026-12-10", value: 3.9 },
			],
		);
		expect(merged).toEqual([
			{ period: "2026-01-02", value: 3.97 },
			{ period: "2026-12-10", value: 3.9 },
			{ period: "2026-12-11", value: 3.85 },
		]);
	});

	test("empty inputs merge to an empty series", () => {
		expect(mergeWiborPoints([], [])).toEqual([]);
	});
});

describe("quantized axis domains", () => {
	test("rounds maxima up to stable 1/2/2.5/5 steps", () => {
		expect(niceCeil(0)).toBe(1);
		expect(niceCeil(0.8)).toBe(0.8);
		expect(niceCeil(1.2)).toBe(1.5);
		expect(niceCeil(2.1)).toBe(2.5);
		expect(niceCeil(4.4)).toBe(5);
		expect(niceCeil(7.3)).toBe(8);
		expect(niceCeil(11)).toBe(15);
		expect(niceCeil(1200)).toBe(1500);
	});

	test("count domains keep a zero baseline and handle empties", () => {
		expect(countDomain([])).toEqual([0, 1]);
		expect(countDomain([3, 120, 40])).toEqual([0, 150]);
	});

	test("percent domains extend below zero only for negative data", () => {
		expect(percentDomain([3.1])).toEqual([0, 4]);
		expect(percentDomain([-2, 4])).toEqual([-2.5, 5]);
		expect(percentDomain([])).toEqual([0, 1]);
	});
});

describe("date and format helpers", () => {
	test("month and quarter labels are human readable", () => {
		expect(monthLabel("2026-03")).toContain("26");
		expect(quarterLabel("2026 Q1")).toBe("2026 · Q1");
		expect(monthLabel("bad")).toBe("bad");
	});

	test("signed percent keeps the sign", () => {
		expect(signedPercent(5.24)).toBe("+5,2%");
		expect(signedPercent(-4.9)).toBe("-4,9%");
		expect(signedPercent(null)).toBe("—");
	});

	test("date bounds are valid ISO dates", () => {
		expect(monthsCutoffIso(24)).toMatch(/^\d{4}-\d{2}-\d{2}$/);
		expect(monthsCutoffIso(0)).toBe("1900-01-01");
		expect(
			analyticsUpperBoundIso() > new Date().toISOString().slice(0, 10),
		).toBe(true);
	});

	test("detects incomplete quarters against the newest transaction", () => {
		expect(isQuarterComplete("2026 Q3", "2026-11-10")).toBe(true);
		expect(isQuarterComplete("2026 Q4", "2026-11-10")).toBe(false);
		expect(isQuarterComplete("2025 Q1", "2026-11-10")).toBe(true);
	});

	test("detects incomplete months against the newest transaction", () => {
		expect(isMonthComplete("2026-10", "2026-11-10")).toBe(true);
		expect(isMonthComplete("2026-11", "2026-11-10")).toBe(false);
		expect(isMonthComplete("2026-11", "2026-12-01")).toBe(true);
		expect(isMonthComplete("bad", "2026-11-10")).toBe(true);
	});
});
