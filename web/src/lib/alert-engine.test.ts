import { describe, expect, it } from "bun:test";
import {
	alertConditionFields,
	describeAlert,
	listingFieldValue,
	matchesAlert,
	summarizeAlert,
} from "./alert-engine";
import {
	ALERT_FIELD_GROUPS,
	ALERT_FIELDS,
	createCondition,
	defaultAlertDefinition,
	getAlertField,
} from "./alert-fields";
import type {
	AlertCondition,
	AlertDefinition,
	AlertOperator,
	AlertValue,
} from "./alert-types";
import type { ListingFacts, ListingRecord } from "./listing-types";

const BASE_FACTS: ListingFacts = {
	version: "facts-v1",
	geo: {
		rail_station: 1.2,
		rail_station_name: "Kraków Główny",
		tram_stop: 0.4,
		tram_stop_name: "Mogilska",
		lake: 4.5,
		river: 0.8,
		forest: 2.2,
	},
	metrics: {
		ceiling_height_m: 3.1,
		large_windows: true,
	},
	features: {
		insulation: true,
		new_windows: true,
		charm: false,
		building_plot: null,
		utilities: null,
		mountains: null,
		tourist_area: null,
	},
	priceEvidence: {
		listing: null,
		rcn: null,
		baseline: null,
		benchmark: 850_000,
		benchmarkSource: "listings",
		discount: 0.06,
		effectiveDiscount: 0.1,
		confidence: "high",
		overpriced: false,
	},
};

function listing(overrides: Partial<ListingRecord> = {}): ListingRecord {
	return {
		id: 1,
		externalId: "ext-1",
		canonicalKey: "canonical-1",
		url: "https://example.com/1",
		title: "Słoneczne mieszkanie w Krakowie",
		description:
			"Słoneczne mieszkanie z balkonem, spokojna okolica, blisko parku.",
		offerType: "sale",
		propertyType: "flat",
		market: "secondary",
		priceKind: "asking",
		priceUnit: "total",
		pricePln: 800_000,
		rentPln: null,
		depositPln: null,
		pricePerM2Pln: null,
		areaM2: 50,
		landAreaM2: null,
		rooms: 2,
		floor: 1,
		floorLabel: null,
		buildYear: 2010,
		condition: "good",
		buildingType: "block",
		buildingMaterial: "brick",
		heating: "district",
		windowsType: "plastic",
		ownership: "full_ownership",
		energyCertificate: "C",
		ceilingHeightM: 2.6,
		buildingFloors: 4,
		elevator: true,
		parking: "garage+street",
		parkingSpaces: 1,
		balcony: true,
		terrace: false,
		garden: false,
		furnished: false,
		petsAllowed: true,
		airConditioning: false,
		security: "intercom+monitoring",
		internet: true,
		fenced: null,
		administrativeRentPln: 600,
		estimatePln: null,
		availableFrom: Date.UTC(2026, 11, 1),
		voivodeship: "małopolskie",
		county: "krakowski",
		commune: "Kraków",
		city: "Kraków",
		district: "Grzegórzki",
		street: "ul. Mogilska",
		addressText: "Kraków, ul. Mogilska 1",
		lat: 50.0614,
		lng: 19.9366,
		geoSource: "source",
		images: ["https://example.com/a.jpg", "https://example.com/b.jpg"],
		sourceId: "test",
		sourceLabel: "Test",
		sellerType: "agency",
		sellerName: "Biuro Nieruchomości",
		publishedAt: Date.UTC(2026, 11, 1),
		modifiedAt: Date.UTC(2026, 11, 5),
		firstSeenAt: Date.UTC(2026, 10, 20),
		lastSeenAt: Date.UTC(2026, 11, 10),
		auctionDate: null,
		auctionRound: null,
		caseNumber: null,
		extractionMethod: "adapter",
		extractionModel: null,
		extra: { pets: "tak", garden: "wspólny" },
		facts: BASE_FACTS,
		...overrides,
	};
}

let conditionSequence = 0;

function condition(
	field: string,
	operator: AlertOperator,
	value?: AlertValue,
	valueTo?: string | number | null,
): AlertCondition {
	conditionSequence += 1;
	return {
		id: `c-${conditionSequence}`,
		type: "condition",
		field,
		operator,
		...(value === undefined ? {} : { value }),
		...(valueTo === undefined ? {} : { valueTo }),
	};
}

/** A rule is a flat conjunction: every condition must match. */
function rule(
	...nodes: Array<AlertCondition | AlertCondition[]>
): AlertDefinition {
	return { version: 1, conditions: nodes.flat() };
}

function and(...children: AlertCondition[]): AlertCondition[] {
	return children;
}

describe("alert field catalog", () => {
	it("covers every canonical listing attribute exactly once", () => {
		const ids = ALERT_FIELDS.map((field) => field.id);
		expect(new Set(ids).size).toBe(ids.length);

		for (const key of Object.keys(listing())) {
			expect(ids).toContain(key);
		}
	});

	it("covers the derived fields and exposes labels, kinds and operators", () => {
		for (const id of [
			"effectivePrice",
			"pricePerM2",
			"ceilingHeight",
			"largeWindows",
			"featureInsulation",
			"featureNewWindows",
			"featureCharm",
			"featureBuildingPlot",
			"featureUtilities",
			"featureMountains",
			"featureTouristArea",
			"geoRailStationKm",
			"geoTramStopKm",
			"geoLakeKm",
			"geoRiverKm",
			"geoForestKm",
			"priceBenchmark",
			"priceDiscount",
			"priceEffectiveDiscount",
			"priceConfidence",
			"distanceFromPoint",
			"extraJson",
			"imageCount",
		]) {
			expect(getAlertField(id)).toBeDefined();
		}

		const price = getAlertField("pricePln");
		expect(price?.kind).toBe("currency");
		expect(price?.operators).toContain("between");
		expect(getAlertField("city")?.kind).toBe("text");
		expect(getAlertField("city")?.operators).toContain("contains");
		expect(getAlertField("elevator")?.kind).toBe("boolean");
		expect(getAlertField("publishedAt")?.operators).toContain("inLast");
		expect(getAlertField("distanceFromPoint")?.operators).toEqual([
			"withinRadius",
			"present",
			"missing",
		]);
		expect(getAlertField("pricePln")?.label).toBe("Cena");
		expect(getAlertField("nope")).toBeUndefined();
	});

	it("groups fields by category", () => {
		const grouped = ALERT_FIELD_GROUPS.flatMap((entry) => entry.fields);
		expect(grouped).toHaveLength(ALERT_FIELDS.length);
		expect(ALERT_FIELD_GROUPS.map((entry) => entry.id)).toContain("price");
		expect(ALERT_FIELD_GROUPS.every((entry) => entry.fields.length > 0)).toBe(
			true,
		);
	});

	it("keeps the geo distances in their own category", () => {
		const distances = ALERT_FIELD_GROUPS.find(
			(entry) => entry.id === "distances",
		);
		expect(distances?.fields.map((entry) => entry.id)).toEqual([
			"geoRailStationKm",
			"geoForestKm",
			"geoRiverKm",
			"geoLakeKm",
			"geoTramStopKm",
		]);
		for (const entry of distances?.fields ?? []) {
			expect(entry.kind).toBe("number");
			expect(entry.unit).toBe("km");
			expect(entry.operators).toContain("lte");
			expect(entry.description).toBeTruthy();
		}
	});

	it("creates usable defaults", () => {
		const defaultCondition = createCondition();
		expect(defaultCondition.type).toBe("condition");
		expect(defaultCondition.field).toBe("offerType");
		expect(defaultCondition.operator).toBe("eq");

		expect(createCondition("pricePln").operator).toBe("eq");
		expect(createCondition("parking").operator).toBe("contains");
		expect(createCondition("distanceFromPoint").operator).toBe("withinRadius");

		const definition = defaultAlertDefinition();
		expect(definition.version).toBe(1);
		expect(definition.conditions).toEqual([]);
	});
});

describe("alert matching semantics", () => {
	it("requires every condition to match", () => {
		expect(
			matchesAlert(
				rule(
					and(
						condition("offerType", "eq", "sale"),
						condition("pricePln", "lte", 800_000),
					),
				),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(
					and(
						condition("offerType", "eq", "rent"),
						condition("pricePln", "lte", 800_000),
					),
				),
				listing(),
			),
		).toBe(false);
		expect(
			matchesAlert(
				rule(
					condition("offerType", "eq", "sale"),
					condition("city", "eq", "Kraków"),
				),
				listing(),
			),
		).toBe(true);
	});

	it("treats a rule without conditions as false", () => {
		expect(matchesAlert(rule(and()), listing())).toBe(false);
		expect(matchesAlert(rule(), listing())).toBe(false);
		expect(defaultAlertDefinition().conditions).toEqual([]);
		expect(matchesAlert(defaultAlertDefinition(), listing())).toBe(false);
	});

	it("never satisfies comparisons on missing or empty values", () => {
		const empty = listing({
			pricePln: null,
			market: null,
			description: "",
			images: [],
		});

		expect(
			matchesAlert(rule(and(condition("pricePln", "neq", 1))), empty),
		).toBe(false);
		expect(
			matchesAlert(rule(and(condition("market", "notIn", ["primary"]))), empty),
		).toBe(false);
		expect(
			matchesAlert(
				rule(and(condition("description", "notContains", "nic"))),
				empty,
			),
		).toBe(false);

		expect(
			matchesAlert(rule(and(condition("pricePln", "missing"))), empty),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("pricePln", "present"))), empty),
		).toBe(false);
		expect(matchesAlert(rule(and(condition("images", "missing"))), empty)).toBe(
			true,
		);
		expect(matchesAlert(rule(and(condition("images", "present"))), empty)).toBe(
			false,
		);
	});

	it("treats explicit false and zero as present", () => {
		const explicit = listing({ elevator: false, parkingSpaces: 0 });
		expect(
			matchesAlert(rule(and(condition("elevator", "present"))), explicit),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("elevator", "eq", false))), explicit),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("elevator", "neq", true))), explicit),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("parkingSpaces", "present"))), explicit),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("parkingSpaces", "eq", 0))), explicit),
		).toBe(true);
	});

	it("matches text case-insensitively, including Polish letters", () => {
		expect(
			matchesAlert(rule(and(condition("city", "eq", "KRAKÓW"))), listing()),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("city", "contains", "krak"))), listing()),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("description", "contains", "SŁONECZNE"))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("district", "eq", "grzegórzki"))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("city", "neq", "Warszawa"))), listing()),
		).toBe(true);
	});

	it("supports any-of contains and all-absent notContains arrays", () => {
		expect(
			matchesAlert(
				rule(and(condition("description", "contains", ["basen", "balkon"]))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("description", "notContains", ["basen", "garaż"]))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("description", "notContains", ["basen", "balkon"]))),
				listing(),
			),
		).toBe(false);
	});

	it("matches in/notIn on scalar fields", () => {
		expect(
			matchesAlert(
				rule(and(condition("city", "in", ["Kraków", "Warszawa"]))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("city", "in", ["Warszawa"]))), listing()),
		).toBe(false);
		expect(
			matchesAlert(
				rule(and(condition("city", "notIn", ["Warszawa"]))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("city", "notIn", ["Kraków"]))),
				listing(),
			),
		).toBe(false);
	});

	it("treats only the new-home catalogues as the primary market", () => {
		const investmap = listing({ sourceId: "investmap", market: null });
		const rynekpierwotny = listing({
			sourceId: "rynekpierwotny",
			market: "secondary",
		});
		const otodom = listing({ sourceId: "otodom", market: "primary" });
		const secondary = listing({ sourceId: "otodom", market: "secondary" });

		expect(listingFieldValue(investmap, "market")).toBe("primary");
		expect(listingFieldValue(rynekpierwotny, "market")).toBe("primary");
		expect(listingFieldValue(otodom, "market")).toBe("unknown");
		expect(listingFieldValue(secondary, "market")).toBe("secondary");

		const primaryFlat = rule(
			condition("market", "eq", "primary"),
			condition("propertyType", "eq", "flat"),
		);
		expect(matchesAlert(primaryFlat, investmap)).toBe(true);
		expect(matchesAlert(primaryFlat, rynekpierwotny)).toBe(true);
		expect(matchesAlert(primaryFlat, otodom)).toBe(false);
		expect(matchesAlert(primaryFlat, secondary)).toBe(false);
	});

	it("splits token lists on +, commas and semicolons", () => {
		expect(
			matchesAlert(
				rule(and(condition("parking", "contains", "garage"))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("parking", "contains", "GARAGE"))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("parking", "notContains", "underground"))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("security", "contains", "monitoring"))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("parking", "in", ["street", "garage"]))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("parking", "notIn", ["underground", "surface"]))),
				listing(),
			),
		).toBe(true);
		const separated = listing({ parking: "garage, street; underground" });
		expect(
			matchesAlert(
				rule(and(condition("parking", "contains", "underground"))),
				separated,
			),
		).toBe(true);
	});

	it("compares numbers and inclusive between ranges", () => {
		expect(
			matchesAlert(
				rule(and(condition("areaM2", "between", 40, 60))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("areaM2", "between", 60, 40))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("areaM2", "between", 51, 60))),
				listing(),
			),
		).toBe(false);
		expect(
			matchesAlert(rule(and(condition("areaM2", "gte", 50))), listing()),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("areaM2", "gt", 50))), listing()),
		).toBe(false);
		expect(
			matchesAlert(rule(and(condition("areaM2", "lte", 50))), listing()),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("rooms", "eq", 2))), listing()),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("rooms", "neq", 2))), listing()),
		).toBe(false);
	});

	it("compares dates and relative windows against now", () => {
		const now = new Date(Date.UTC(2026, 11, 15, 12));
		const current = listing({
			publishedAt: Date.UTC(2026, 11, 1),
			auctionDate: Date.UTC(2026, 11, 20),
		});

		expect(
			matchesAlert(
				rule(
					and(condition("publishedAt", "inLast", { amount: 30, unit: "days" })),
				),
				current,
				now,
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(
					and(condition("publishedAt", "inLast", { amount: 10, unit: "days" })),
				),
				current,
				now,
			),
		).toBe(false);
		expect(
			matchesAlert(
				rule(
					and(condition("auctionDate", "inNext", { amount: 7, unit: "days" })),
				),
				current,
				now,
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(
					and(condition("auctionDate", "inLast", { amount: 7, unit: "days" })),
				),
				current,
				now,
			),
		).toBe(false);
		expect(
			matchesAlert(
				rule(
					and(
						condition(
							"publishedAt",
							"between",
							"2026-11-01T00:00:00.000Z",
							"2026-12-10T00:00:00.000Z",
						),
					),
				),
				current,
				now,
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("publishedAt", "eq", Date.UTC(2026, 11, 1)))),
				current,
				now,
			),
		).toBe(true);
	});

	it("matches points within a radius using haversine distance", () => {
		const center = { lat: 50.0614, lng: 19.9366, radiusKm: 1 };
		expect(
			matchesAlert(
				rule(and(condition("distanceFromPoint", "withinRadius", center))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(
					and(
						condition("distanceFromPoint", "withinRadius", {
							lat: 52.2297,
							lng: 21.0122,
							radiusKm: 10,
						}),
					),
				),
				listing(),
			),
		).toBe(false);
		expect(
			matchesAlert(
				rule(and(condition("distanceFromPoint", "withinRadius", center))),
				listing({ lat: null, lng: null }),
			),
		).toBe(false);
	});

	it("derives effective price and price per square metre", () => {
		const rental = listing({
			offerType: "rent",
			pricePln: null,
			rentPln: 3000,
			pricePerM2Pln: null,
		});
		expect(listingFieldValue(rental, "effectivePrice")).toBe(3000);
		expect(listingFieldValue(rental, "pricePerM2")).toBe(60);

		const sale = listing({ pricePln: 500_000, rentPln: 1000 });
		expect(listingFieldValue(sale, "effectivePrice")).toBe(500_000);

		const stored = listing({ pricePerM2Pln: 9000 });
		expect(listingFieldValue(stored, "pricePerM2")).toBe(9000);

		const plot = listing({
			propertyType: "plot",
			areaM2: null,
			landAreaM2: 1000,
			pricePln: 200_000,
		});
		expect(listingFieldValue(plot, "pricePerM2")).toBe(200);

		expect(
			listingFieldValue(
				listing({ areaM2: null, pricePerM2Pln: null, pricePln: 100 }),
				"pricePerM2",
			),
		).toBeNull();
	});

	it("derives facts, geo distances and benchmark fields", () => {
		expect(listingFieldValue(listing(), "ceilingHeight")).toBe(3.1);
		expect(
			listingFieldValue(
				listing({
					facts: {
						...BASE_FACTS,
						metrics: { ceiling_height_m: null, large_windows: null },
					},
				}),
				"ceilingHeight",
			),
		).toBe(2.6);
		expect(listingFieldValue(listing(), "largeWindows")).toBe(true);
		expect(listingFieldValue(listing(), "featureInsulation")).toBe(true);
		expect(listingFieldValue(listing(), "featureCharm")).toBe(false);
		expect(
			listingFieldValue(
				listing({ plotBuildability: "yes" }),
				"plotBuildability",
			),
		).toBe("yes");
		expect(listingFieldValue(listing(), "plotBuildability")).toBeNull();
		expect(listingFieldValue(listing(), "geoRailStationKm")).toBe(1.2);
		expect(listingFieldValue(listing(), "geoForestKm")).toBe(2.2);
		expect(listingFieldValue(listing(), "priceBenchmark")).toBe(850_000);
		expect(listingFieldValue(listing(), "priceDiscount")).toBe(0.06);
		expect(listingFieldValue(listing(), "priceEffectiveDiscount")).toBe(0.1);
		expect(listingFieldValue(listing(), "priceConfidence")).toBe("high");
		expect(listingFieldValue(listing(), "imageCount")).toBe(2);
		expect(listingFieldValue(listing(), "extraJson")).toEqual({
			pets: "tak",
			garden: "wspólny",
		});
		expect(
			matchesAlert(
				rule(and(condition("featureInsulation", "eq", true))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("geoRailStationKm", "lt", 2))),
				listing(),
			),
		).toBe(true);
		expect(
			matchesAlert(rule(and(condition("imageCount", "gte", 2))), listing()),
		).toBe(true);
		expect(
			matchesAlert(
				rule(and(condition("extraJson", "contains", "wspólny"))),
				listing(),
			),
		).toBe(true);
	});
});

describe("alert description and field extraction", () => {
	it("builds a concise Polish summary", () => {
		const definition = rule(
			and(
				condition("offerType", "eq", "sale"),
				condition("city", "contains", "Kraków"),
				condition("pricePln", "lte", 800_000),
			),
		);
		const description = describeAlert(definition);
		expect(description).toContain("Typ oferty");
		expect(description).toContain("Miasto");
		expect(description).toContain("Cena");
		expect(description).toContain(" i ");
		expect(description.length).toBeLessThanOrEqual(500);
		expect(summarizeAlert(definition)).toBe(description);
	});

	it("describes conjunction with relative/radius conditions", () => {
		const definition = rule(
			condition("offerType", "neq", "rent"),
			condition("publishedAt", "inLast", { amount: 3, unit: "days" }),
			condition("distanceFromPoint", "withinRadius", {
				lat: 50.0614,
				lng: 19.9366,
				radiusKm: 2,
				label: "Kraków",
			}),
		);
		const description = describeAlert(definition);
		expect(description).toContain("w ostatnich 3 dni");
		expect(description).toContain("2 km");
		expect(description).toContain(" i ");
	});

	it("truncates long descriptions", () => {
		const children = Array.from({ length: 70 }, (_, index) =>
			condition("city", "contains", `miasto-${index}`),
		);
		const description = describeAlert(rule(and(...children)));
		expect(description.length).toBeLessThanOrEqual(500);
	});

	it("lists condition fields once in traversal order", () => {
		const definition = rule(
			and(
				condition("city", "eq", "Kraków"),
				condition("pricePln", "lte", 800_000),
				condition("city", "contains", "Krak"),
			),
		);
		expect(alertConditionFields(definition)).toEqual(["city", "pricePln"]);
	});
});
