import { describe, expect, it } from "bun:test";
import type { AlertDefinition } from "./alert-types";
import {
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
