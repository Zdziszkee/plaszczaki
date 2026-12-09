import { describe, expect, it } from "bun:test";
import type { AlertDefinition } from "./alert-types";
import {
	AlertValidationError,
	isValidAlertDefinition,
	normalizeStoredAlertDefinition,
	validateAlertDefinition,
} from "./alert-validation";

const FLAT: AlertDefinition = {
	version: 1,
	conditions: [
		{
			id: "c1",
			type: "condition",
			field: "city",
			operator: "eq",
			value: "Kraków",
		},
	],
};

describe("normalizeStoredAlertDefinition", () => {
	it("keeps a flat definition", () => {
		expect(normalizeStoredAlertDefinition(FLAT)).toEqual(
			validateAlertDefinition(FLAT),
		);
	});

	it("flattens the legacy and-only tree stored by the old editor", () => {
		const legacy = {
			version: 1,
			root: {
				id: "group-1",
				type: "group",
				operator: "and",
				children: [
					{
						id: "condition-2",
						type: "condition",
						field: "buildingType",
						operator: "eq",
						value: "tenement",
					},
					{
						id: "group-2",
						type: "group",
						operator: "and",
						children: [
							{
								id: "condition-3",
								type: "condition",
								field: "pricePln",
								operator: "lte",
								value: 1000000,
							},
						],
					},
					{
						id: "condition-4",
						type: "condition",
						field: "heating",
						operator: "eq",
						value: "district",
					},
				],
			},
		};

		const normalized = normalizeStoredAlertDefinition(legacy);
		expect(normalized.conditions.map((condition) => condition.field)).toEqual([
			"buildingType",
			"pricePln",
			"heating",
		]);
		expect(normalized.conditions.map((condition) => condition.id)).toEqual([
			"condition-2",
			"condition-3",
			"condition-4",
		]);
	});

	it("does not turn an or-branch into a narrower or wider flat rule", () => {
		const legacy = {
			version: 1,
			root: {
				id: "group-1",
				type: "group",
				operator: "or",
				children: [
					{
						id: "c1",
						type: "condition",
						field: "pricePln",
						operator: "lte",
						value: 1,
					},
					{
						id: "c2",
						type: "condition",
						field: "pricePln",
						operator: "gte",
						value: 2,
					},
				],
			},
		};

		expect(normalizeStoredAlertDefinition(legacy)).toEqual({
			version: 1,
			conditions: [],
		});
	});

	it("repairs duplicate condition ids in a stored definition", () => {
		const normalized = normalizeStoredAlertDefinition({
			version: 1,
			conditions: [
				{
					id: "condition-1",
					type: "condition",
					field: "city",
					operator: "eq",
					value: "Kraków",
				},
				{
					id: "condition-1",
					type: "condition",
					field: "city",
					operator: "eq",
					value: "Kraków",
				},
			],
		});
		expect(normalized.conditions).toHaveLength(2);
		expect(normalized.conditions[0].id).toBe("condition-1");
		expect(normalized.conditions[1].id).not.toBe("condition-1");
	});

	it("returns an empty definition for unreadable or stale payloads", () => {
		expect(normalizeStoredAlertDefinition(null)).toEqual({
			version: 1,
			conditions: [],
		});
		expect(normalizeStoredAlertDefinition("{}")).toEqual({
			version: 1,
			conditions: [],
		});
		expect(
			normalizeStoredAlertDefinition({
				version: 1,
				conditions: [
					{
						id: "c1",
						type: "condition",
						field: "removedField",
						operator: "eq",
					},
				],
			}),
		).toEqual({ version: 1, conditions: [] });
	});
});

type RawCondition = Record<string, unknown>;

function rawCondition(overrides: RawCondition = {}): RawCondition {
	return {
		id: "condition-1",
		type: "condition",
		field: "city",
		operator: "eq",
		value: "Kraków",
		...overrides,
	};
}

function rawDefinition(...conditions: RawCondition[]): Record<string, unknown> {
	return { version: 1, conditions };
}

function reject(definition: unknown): void {
	expect(() => validateAlertDefinition(definition)).toThrow(
		AlertValidationError,
	);
}

describe("validateAlertDefinition", () => {
	it("accepts a flat rule and normalizes text, ids and arrays", () => {
		const validated = validateAlertDefinition(
			rawDefinition(
				{
					type: "condition",
					field: "city",
					operator: "contains",
					value: "  Kraków  ",
				},
				rawCondition({
					field: "pricePln",
					operator: "between",
					value: 100_000,
					valueTo: 200_000,
				}),
				rawCondition({
					field: "parking",
					operator: "in",
					value: ["garage", "garage", "street"],
				}),
			),
		);

		expect(validated.version).toBe(1);
		expect(validated.conditions).toHaveLength(3);
		expect(validated.conditions[0].id).toBeTruthy();
		expect(validated.conditions[0].value).toBe("Kraków");
		expect(validated.conditions[1].value).toBe(100_000);
		expect(validated.conditions[1].valueTo).toBe(200_000);
		expect(validated.conditions[2].value).toEqual(["garage", "street"]);
	});

	it("gives repeated condition ids a unique id", () => {
		const validated = validateAlertDefinition(
			rawDefinition(rawCondition(), rawCondition()),
		);
		expect(validated.conditions).toHaveLength(2);
		expect(validated.conditions[0].id).toBe("condition-1");
		expect(validated.conditions[1].id).not.toBe("condition-1");
	});

	it("generates an id for a condition stored without one", () => {
		const validated = validateAlertDefinition(
			rawDefinition({
				type: "condition",
				field: "city",
				operator: "eq",
				value: "Kraków",
			}),
		);
		expect(validated.conditions[0].id.startsWith("node-")).toBe(true);
	});

	it("strips values from present/missing operators", () => {
		const validated = validateAlertDefinition(
			rawDefinition(
				rawCondition({
					id: "p",
					field: "elevator",
					operator: "present",
					value: true,
					valueTo: 1,
				}),
			),
		);
		expect(validated.conditions[0]).toEqual({
			id: "p",
			type: "condition",
			field: "elevator",
			operator: "present",
		});
	});

	it("accepts date, relative date and radius operands", () => {
		const validated = validateAlertDefinition(
			rawDefinition(
				rawCondition({
					field: "publishedAt",
					operator: "between",
					value: "2026-01-01",
					valueTo: "2026-12-31",
				}),
				rawCondition({
					field: "lastSeenAt",
					operator: "inLast",
					value: { amount: 3, unit: "days" },
				}),
				rawCondition({
					field: "distanceFromPoint",
					operator: "withinRadius",
					value: {
						lat: 50.0614,
						lng: 19.9366,
						radiusKm: 5,
						label: "Kraków",
					},
				}),
			),
		);
		expect(validated.conditions).toHaveLength(3);
		expect(validated.conditions[2].value).toEqual({
			lat: 50.0614,
			lng: 19.9366,
			radiusKm: 5,
			label: "Kraków",
		});
	});

	it("rejects the wrong version, shape or unknown keys", () => {
		reject({ version: 2, conditions: [] });
		reject({ version: 1 });
		reject({ version: 1, conditions: "nope" });
		reject({ version: 1, conditions: [], root: {} });
		reject(rawDefinition(rawCondition({ extra: true })));
		reject(rawDefinition({ type: "group", operator: "and", children: [] }));
	});

	it("rejects unknown fields, unknown operators and invalid field/operator pairs", () => {
		reject(rawDefinition(rawCondition({ field: "removedField" })));
		reject(rawDefinition(rawCondition({ operator: "like" })));
		reject(rawDefinition(rawCondition({ field: "elevator", operator: "lt" })));
		reject(
			rawDefinition(rawCondition({ field: "pricePln", operator: "contains" })),
		);
		reject(rawDefinition(rawCondition({ field: "city", operator: "between" })));
		reject(
			rawDefinition(
				rawCondition({ field: "distanceFromPoint", operator: "eq" }),
			),
		);
	});

	it("rejects missing, non-finite and wrongly typed values", () => {
		reject(
			rawDefinition(
				rawCondition({ field: "pricePln", operator: "lte", value: undefined }),
			),
		);
		reject(
			rawDefinition(
				rawCondition({
					field: "pricePln",
					operator: "between",
					value: 10,
					valueTo: undefined,
				}),
			),
		);
		reject(
			rawDefinition(
				rawCondition({
					field: "pricePln",
					operator: "gte",
					value: Number.POSITIVE_INFINITY,
				}),
			),
		);
		reject(
			rawDefinition(
				rawCondition({ field: "elevator", operator: "eq", value: "true" }),
			),
		);
		reject(
			rawDefinition(
				rawCondition({
					field: "publishedAt",
					operator: "eq",
					value: "not-a-date",
				}),
			),
		);
	});

	it("enforces string, array and condition-count limits", () => {
		reject(
			rawDefinition(
				rawCondition({
					field: "city",
					operator: "eq",
					value: "x".repeat(501),
				}),
			),
		);
		reject(
			rawDefinition(
				rawCondition({
					field: "city",
					operator: "in",
					value: Array.from({ length: 51 }, (_, index) => `city-${index}`),
				}),
			),
		);
		reject(
			rawDefinition(
				rawCondition({
					field: "city",
					operator: "in",
					value: [],
				}),
			),
		);
		reject(
			rawDefinition(
				...Array.from({ length: 81 }, (_, index) =>
					rawCondition({ id: `c-${index}` }),
				),
			),
		);
	});

	it("validates relative dates and radius bounds", () => {
		for (const amount of [0, 121, 1.5]) {
			reject(
				rawDefinition(
					rawCondition({
						field: "publishedAt",
						operator: "inLast",
						value: { amount, unit: "days" },
					}),
				),
			);
		}
		reject(
			rawDefinition(
				rawCondition({
					field: "publishedAt",
					operator: "inNext",
					value: { amount: 1, unit: "years" },
				}),
			),
		);
		reject(
			rawDefinition(
				rawCondition({
					field: "publishedAt",
					operator: "inLast",
					value: { amount: 1, unit: "days", extra: true },
				}),
			),
		);

		for (const radius of [
			{ lat: 91, lng: 0, radiusKm: 1 },
			{ lat: 0, lng: 181, radiusKm: 1 },
			{ lat: 0, lng: 0, radiusKm: 0 },
			{ lat: 0, lng: 0, radiusKm: 101 },
		]) {
			reject(
				rawDefinition(
					rawCondition({
						field: "distanceFromPoint",
						operator: "withinRadius",
						value: radius,
					}),
				),
			);
		}
		reject(
			rawDefinition(
				rawCondition({
					field: "distanceFromPoint",
					operator: "withinRadius",
					value: { lat: 0, lng: 0, radiusKm: 1, extra: true },
				}),
			),
		);
	});

	it("exposes a boolean validity helper", () => {
		expect(isValidAlertDefinition(FLAT)).toBe(true);
		expect(
			isValidAlertDefinition(
				rawDefinition(rawCondition({ field: "removedField" })),
			),
		).toBe(false);
	});
});
