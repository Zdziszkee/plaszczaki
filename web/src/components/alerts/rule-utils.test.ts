import { describe, expect, it } from "bun:test";
import type { AlertCondition, AlertDefinition } from "#/lib/alert-types";
import {
	createConditionNode,
	createDefaultDefinition,
	removeCondition,
	updateCondition,
} from "./rule-utils";

function condition(id: string): AlertCondition {
	return {
		id,
		type: "condition",
		field: "city",
		operator: "eq",
		value: "Kraków",
	};
}

function definition(...conditions: AlertCondition[]): AlertDefinition {
	return { version: 1, conditions };
}

describe("createConditionNode", () => {
	it("never repeats an id", () => {
		const ids = new Set(
			Array.from({ length: 200 }, () => createConditionNode().id),
		);
		expect(ids.size).toBe(200);
	});
});

describe("updateCondition", () => {
	it("updates only the first condition when ids collide", () => {
		const result = updateCondition(
			definition(condition("duplicate"), condition("duplicate")),
			"duplicate",
			(current) => ({ ...current, value: "Warszawa" }),
		);
		expect(result.conditions[0]?.value).toBe("Warszawa");
		expect(result.conditions[1]?.value).toBe("Kraków");
	});
});

describe("removeCondition", () => {
	it("removes only the first condition when ids collide", () => {
		const result = removeCondition(
			definition(
				condition("duplicate"),
				condition("other"),
				condition("duplicate"),
			),
			"duplicate",
		);
		expect(result.conditions.map((item) => item.id)).toEqual([
			"other",
			"duplicate",
		]);
	});
});

describe("createDefaultDefinition", () => {
	it("starts empty", () => {
		expect(createDefaultDefinition()).toEqual({ version: 1, conditions: [] });
	});
});
