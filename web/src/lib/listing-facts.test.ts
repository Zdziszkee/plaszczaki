import { describe, expect, it } from "bun:test";
import {
	formatBuildYear,
	formatDistanceKm,
	listingDistanceFacts,
	listingPrimaryFacts,
	listingSecondaryFacts,
} from "./listing-facts";
import type { ListingFacts, ListingRecord } from "./listing-types";

function listing(overrides: Partial<ListingRecord> = {}): ListingRecord {
	return {
		id: 1,
		externalId: "test-1",
		canonicalKey: null,
		url: "https://example.com/1",
		title: "Oferta",
		description: null,
		offerType: "sale",
		propertyType: "flat",
		market: "secondary",
		priceKind: "total",
		priceUnit: "pln",
		pricePln: 800_000,
		rentPln: null,
		depositPln: null,
		pricePerM2Pln: null,
		areaM2: 40,
		landAreaM2: null,
		rooms: 2,
		floor: 1,
		floorLabel: null,
		buildYear: 1925,
		condition: null,
		buildingType: null,
		buildingMaterial: null,
		heating: null,
		windowsType: null,
		ownership: null,
		energyCertificate: null,
		ceilingHeightM: null,
		buildingFloors: null,
		elevator: null,
		parking: null,
		parkingSpaces: null,
		balcony: null,
		terrace: null,
		garden: null,
		furnished: null,
		petsAllowed: null,
		airConditioning: null,
		security: null,
		internet: null,
		fenced: null,
		administrativeRentPln: null,
		estimatePln: null,
		availableFrom: null,
		voivodeship: null,
		county: null,
		commune: null,
		city: null,
		district: null,
		street: null,
		addressText: null,
		lat: null,
		lng: null,
		geoSource: null,
		images: [],
		sourceId: "test",
		sourceLabel: "Test",
		sellerType: null,
		sellerName: null,
		publishedAt: 0,
		modifiedAt: null,
		firstSeenAt: 0,
		lastSeenAt: 0,
		auctionDate: null,
		auctionRound: null,
		caseNumber: null,
		extractionMethod: "deterministic",
		extractionModel: null,
		extra: {},
		facts: null,
		...overrides,
	};
}

function facts(overrides: Partial<ListingFacts> = {}): ListingFacts {
	return {
		version: "facts-v1",
		geo: {
			rail_station: null,
			rail_station_name: null,
			tram_stop: null,
			tram_stop_name: null,
			lake: null,
			river: null,
			forest: null,
		},
		metrics: { ceiling_height_m: null, large_windows: null },
		features: {
			insulation: null,
			new_windows: null,
			charm: null,
			building_plot: null,
			utilities: null,
			mountains: null,
			tourist_area: null,
		},
		priceEvidence: null,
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

	it("shows raw geo distances and names from listing facts", () => {
		const factsRows = listingDistanceFacts(
			listing({
				facts: facts({
					geo: {
						rail_station: null,
						rail_station_km: 0.42,
						rail_station_name: "Kraków Główny",
						tram_stop: null,
						tram_stop_km: 0.18,
						tram_stop_name: "Dworzec Główny",
						lake: null,
						lake_km: 1.2,
						river: null,
						river_km: null,
						forest: null,
						forest_km: 0.3,
					},
				}),
			}),
			2.14,
			"krakow",
		);
		expect(factsRows[0]).toEqual({
			label: "Stacja kolejowa",
			value: "420 m",
			detail: "Kraków Główny",
		});
		expect(factsRows[1]).toEqual({
			label: "Stacja tramwajowa",
			value: "180 m",
			detail: "Dworzec Główny",
		});
		expect(factsRows[5].value).toBe("2,14 km · Kraków");

		const missing = listingDistanceFacts(listing(), null, null);
		expect(missing[0].value).toBe("brak danych");
		expect(missing[5].value).toBe("nie wybrano centrum");
	});

	it("reads legacy geo distance keys with the _km suffix", () => {
		const rows = listingDistanceFacts(
			listing({
				facts: facts({
					geo: {
						rail_station: null,
						rail_station_km: 0.42,
						rail_station_name: "Kraków Główny",
						tram_stop: null,
						tram_stop_km: 0.18,
						tram_stop_name: "Dworzec Główny",
						lake: null,
						lake_km: 1.2,
						river: null,
						river_km: null,
						forest: null,
						forest_km: 0.3,
					},
				}),
			}),
			null,
			null,
		);
		expect(rows[0].value).toBe("420 m");
		expect(rows[1].value).toBe("180 m");
		expect(rows[2].value).toBe("1,2 km");
		expect(rows[4].value).toBe("300 m");
	});

	it("keeps compatibility with older no-suffix geo keys", () => {
		const rows = listingDistanceFacts(
			listing({
				facts: facts({
					geo: {
						rail_station: 0.42,
						rail_station_name: null,
						tram_stop: null,
						tram_stop_name: null,
						lake: null,
						river: null,
						forest: 0.3,
					},
				}),
			}),
			null,
			null,
		);
		expect(rows[0].value).toBe("420 m");
		expect(rows[4].value).toBe("300 m");
	});

	it("labels text-derived insulation and window evidence", () => {
		const factsRows = listingPrimaryFacts(
			listing({
				windowsType: "plastic",
				facts: facts({
					features: {
						insulation: true,
						new_windows: true,
						charm: null,
						building_plot: null,
						utilities: null,
						mountains: null,
						tourist_area: null,
					},
				}),
			}),
		);
		expect(factsRows.find((fact) => fact.label === "Okna")?.value).toBe(
			"plastikowe · wymienione/nowe",
		);
		expect(factsRows.find((fact) => fact.label === "Ocieplenie")?.value).toBe(
			"potwierdzone w opisie",
		);
	});

	it("uses explicit negative plot evidence and localizes certificates", () => {
		const plot = listing({
			propertyType: "plot",
			energyCertificate: "exempt",
			facts: facts({
				features: {
					insulation: null,
					new_windows: null,
					charm: null,
					building_plot: false,
					utilities: null,
					mountains: null,
					tourist_area: null,
				},
			}),
		});
		const primary = listingPrimaryFacts(plot);
		expect(primary.map((fact) => fact.label)).toEqual([
			"Typ gruntu (EGiB)",
			"MPZP",
			"Plan ogólny (POG)",
			"Możliwość zabudowy",
			"Media",
			"Ogrodzenie",
			"Rynek",
		]);
		expect(primary[3].value).toBe("ujemne w opisie");
		expect(
			listingSecondaryFacts(plot).find(
				(fact) => fact.label === "Certyfikat energetyczny",
			)?.value,
		).toBe("zwolniony");
	});

	it("shows unavailable geo facts when listing facts are missing", () => {
		const factsRows = listingPrimaryFacts(listing());
		expect(
			factsRows.find((fact) => fact.label === "Wysokość sufitów")?.value,
		).toBe("brak danych");
		expect(factsRows.find((fact) => fact.label === "Ocieplenie")?.value).toBe(
			"brak danych",
		);
	});
});
