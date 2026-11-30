import { describe, expect, it } from "bun:test";
import {
	formatBuildYear,
	formatDistanceKm,
	listingDistanceFacts,
	listingPrimaryFacts,
	listingSecondaryFacts,
} from "./listing-facts";
import type { RankingListing } from "./ranking-types";

function listing(overrides: Partial<RankingListing> = {}): RankingListing {
	return {
		id: 1,
		sourceId: "test",
		sourceLabel: "Test",
		offerType: "sale",
		propertyType: "flat",
		pricePln: 800_000,
		pricePerM2Pln: null,
		areaM2: 40,
		landAreaM2: null,
		rooms: 2,
		buildYear: 1925,
		publishedAt: 0,
		firstSeenAt: 0,
		scoreSignals: null,
		...overrides,
	};
}

describe("listing facts", () => {
	it("formats distances as metres below one kilometre", () => {
		expect(formatDistanceKm(0.18)).toBe("180 m");
		expect(formatDistanceKm(1.234)).toBe("1,23 km");
		expect(formatDistanceKm(null)).toBe("brak danych");
	});

	it("formats building year with Polish age grammar", () => {
		expect(formatBuildYear(1925, 2026)).toBe("1925 · 101 lat");
		expect(formatBuildYear(2024, 2026)).toBe("2024 · 2 lata");
		expect(formatBuildYear(2027, 2026)).toBe("2027 · w budowie");
	});

	it("shows raw geo distances and names without reconstructing v1 values", () => {
		const facts = listingDistanceFacts(
			listing({
				scoreSignals: {
					version: "signals-v2",
					profiles: {},
					geo: {
						rail_station_km: 0.42,
						rail_station_name: "Kraków Główny",
						tram_stop_km: 0.18,
						tram_stop_name: "Dworzec Główny",
						lake_km: 1.2,
						river_km: null,
						forest_km: 0.3,
					},
					metrics: { ceiling_height_m: null, large_windows: null },
					priceEvidence: null,
				},
			}),
			2.14,
			"krakow",
		);
		expect(facts[0]).toEqual({
			label: "Stacja kolejowa",
			value: "420 m",
			detail: "Kraków Główny",
		});
		expect(facts[1]).toEqual({
			label: "Stacja tramwajowa",
			value: "180 m",
			detail: "Dworzec Główny",
		});
		expect(facts[5].value).toBe("2,14 km · Kraków");

		const legacy = listingDistanceFacts(
			listing({
				scoreSignals: {
					version: "signals-v1",
					profiles: {
						kamienica: { signals: { station: 0.5 }, penalties: {} },
					},
					metrics: { ceiling_height_m: null, large_windows: null },
					priceEvidence: null,
				},
			}),
			null,
			null,
		);
		expect(legacy[0].value).toBe("brak danych");
	});

	it("keeps compatibility with older no-suffix geo keys", () => {
		const facts = listingDistanceFacts(
			listing({
				scoreSignals: {
					version: "signals-v2",
					profiles: {},
					geo: { rail_station: 0.42, forest: 0.3 },
					metrics: { ceiling_height_m: null, large_windows: null },
					priceEvidence: null,
				},
			}),
			null,
			null,
		);
		expect(facts[0].value).toBe("420 m");
		expect(facts[4].value).toBe("300 m");
	});

	it("labels text-derived insulation and window evidence", () => {
		const facts = listingPrimaryFacts(
			listing({
				windowsType: "plastic",
				scoreSignals: {
					version: "signals-v1",
					profiles: {
						kamienica: {
							signals: { insulation: 1, windows: 1 },
							penalties: {},
						},
					},
					metrics: { ceiling_height_m: null, large_windows: null },
					priceEvidence: null,
				},
			}),
		);
		expect(facts.find((fact) => fact.label === "Okna")?.value).toBe(
			"plastikowe · wymienione/nowe",
		);
		expect(facts.find((fact) => fact.label === "Ocieplenie")?.value).toBe(
			"potwierdzone w opisie",
		);
	});

	it("uses explicit negative plot evidence and localizes certificates", () => {
		const plot = listing({
			propertyType: "plot",
			energyCertificate: "exempt",
			scoreSignals: {
				version: "signals-v1",
				profiles: {
					dzialka_kolej: {
						signals: {},
						penalties: { non_building_plot: 1 },
					},
				},
				metrics: { ceiling_height_m: null, large_windows: null },
				priceEvidence: null,
			},
		});
		const primary = listingPrimaryFacts(plot);
		expect(primary.map((fact) => fact.label)).toEqual([
			"Możliwość zabudowy",
			"Media",
			"Ogrodzenie",
			"Rynek",
		]);
		expect(primary[0].value).toBe("ujemne w opisie");
		expect(
			listingSecondaryFacts(plot).find(
				(fact) => fact.label === "Certyfikat energetyczny",
			)?.value,
		).toBe("zwolniony");
	});
});
