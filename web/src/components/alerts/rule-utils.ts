import {
	createCondition,
	createGroup,
	defaultAlertDefinition,
	getAlertField,
} from "#/lib/alert-fields";
import type {
	AlertCondition,
	AlertDefinition,
	AlertFieldDefinition,
	AlertGroup,
	AlertNode,
	AlertOperator,
	AlertRadiusValue,
	AlertRelativeDateValue,
} from "#/lib/alert-types";

export type AlertGroupOperator = AlertGroup["operator"];

export const GROUP_OPERATOR_LABELS: Record<AlertGroupOperator, string> = {
	and: "WSZYSTKIE (I)",
	or: "DOWOLNY (LUB)",
	not: "NIE (NEGACJA)",
};

export const OPERATOR_LABELS: Record<AlertOperator, string> = {
	eq: "jest równe",
	neq: "nie jest równe",
	lt: "mniejsze niż",
	lte: "mniejsze lub równe",
	gt: "większe niż",
	gte: "większe lub równe",
	between: "pomiędzy",
	contains: "zawiera",
	notContains: "nie zawiera",
	in: "jest jednym z",
	notIn: "nie jest żadnym z",
	present: "jest wypełnione",
	missing: "jest puste",
	withinRadius: "w promieniu",
	inLast: "w ciągu ostatnich",
	inNext: "w ciągu najbliższych",
};

export const RELATIVE_DATE_UNIT_LABELS: Record<
	AlertRelativeDateValue["unit"],
	string
> = {
	minutes: "minut",
	hours: "godzin",
	days: "dni",
	weeks: "tygodni",
	months: "miesięcy",
};

export const DEFAULT_RADIUS: AlertRadiusValue = {
	lat: 50.06143,
	lng: 19.93658,
	radiusKm: 5,
	label: "Kraków",
};

export const CITY_CENTRES: ReadonlyArray<AlertRadiusValue> = [
	{ lat: 50.06143, lng: 19.93658, radiusKm: 5, label: "Kraków" },
	{ lat: 50.2649, lng: 19.0238, radiusKm: 5, label: "Katowice" },
];

/** Polish plural form for 1 / 2-4 / other counts. */
export function pluralPl(
	count: number,
	one: string,
	few: string,
	many: string,
): string {
	const absolute = Math.abs(count);
	if (absolute === 1) return one;
	if (
		absolute % 10 >= 2 &&
		absolute % 10 <= 4 &&
		(absolute % 100 < 12 || absolute % 100 > 14)
	) {
		return few;
	}
	return many;
}

function today(): string {
	return new Date().toISOString().slice(0, 10);
}

export function defaultConditionValue(
	field: AlertFieldDefinition,
	operator: AlertOperator,
): Pick<AlertCondition, "value" | "valueTo"> {
	if (operator === "present" || operator === "missing") {
		return { value: undefined, valueTo: undefined };
	}
	if (operator === "withinRadius") {
		return { value: { ...DEFAULT_RADIUS } };
	}
	if (operator === "inLast" || operator === "inNext") {
		return { value: { amount: 30, unit: "days" } };
	}
	if (operator === "in" || operator === "notIn") {
		return { value: [] };
	}
	if (operator === "between") {
		if (field.kind === "number" || field.kind === "currency") {
			return { value: 0, valueTo: 0 };
		}
		if (field.kind === "date") return { value: today(), valueTo: today() };
		return { value: undefined, valueTo: undefined };
	}
	if (field.kind === "boolean") return { value: true };
	if (field.kind === "enum") {
		return { value: field.options?.[0]?.value ?? "" };
	}
	if (field.kind === "tokenList") {
		return { value: field.options?.[0]?.value ?? "" };
	}
	if (field.kind === "date") return { value: today() };
	if (field.kind === "text" || field.kind === "json") {
		return { value: "" };
	}
	return { value: undefined };
}

export function createConditionNode(fieldId = "pricePln"): AlertCondition {
	const condition = createCondition(fieldId);
	const field = getAlertField(condition.field);
	return field
		? { ...condition, ...defaultConditionValue(field, condition.operator) }
		: condition;
}

export function createGroupNode(
	operator: AlertGroupOperator = "and",
): AlertGroup {
	return createGroup(operator);
}

export function createDefaultDefinition(): AlertDefinition {
	return defaultAlertDefinition();
}

export function applyConditionField(
	condition: AlertCondition,
	field: AlertFieldDefinition,
): AlertCondition {
	const operator = field.operators[0] ?? "eq";
	return {
		...condition,
		field: field.id,
		operator,
		...defaultConditionValue(field, operator),
	};
}

export function applyConditionOperator(
	condition: AlertCondition,
	field: AlertFieldDefinition,
	operator: AlertOperator,
): AlertCondition {
	const previousValue = condition.value;
	const previousValueTo = condition.valueTo;

	if (operator === "present" || operator === "missing") {
		return { ...condition, operator, value: undefined, valueTo: undefined };
	}
	if (operator === "withinRadius") {
		const radius =
			previousValue &&
			typeof previousValue === "object" &&
			!Array.isArray(previousValue)
				? previousValue
				: { ...DEFAULT_RADIUS };
		return {
			...condition,
			operator,
			value: radius as AlertRadiusValue,
			valueTo: undefined,
		};
	}
	if (operator === "inLast" || operator === "inNext") {
		const relative =
			previousValue &&
			typeof previousValue === "object" &&
			!Array.isArray(previousValue) &&
			"amount" in previousValue
				? previousValue
				: { amount: 30, unit: "days" };
		return {
			...condition,
			operator,
			value: relative as AlertRelativeDateValue,
			valueTo: undefined,
		};
	}
	if (operator === "in" || operator === "notIn") {
		const values = Array.isArray(previousValue)
			? previousValue
			: typeof previousValue === "string" && previousValue.trim()
				? [previousValue]
				: [];
		return { ...condition, operator, value: values, valueTo: undefined };
	}
	if (operator === "between") {
		if (field.kind === "date") {
			const start =
				typeof previousValue === "string" && previousValue
					? previousValue
					: today();
			const end =
				typeof previousValueTo === "string" && previousValueTo
					? previousValueTo
					: start;
			return { ...condition, operator, value: start, valueTo: end };
		}
		if (field.kind === "number" || field.kind === "currency") {
			const start = typeof previousValue === "number" ? previousValue : 0;
			const end = typeof previousValueTo === "number" ? previousValueTo : start;
			return { ...condition, operator, value: start, valueTo: end };
		}
	}

	if (field.kind === "boolean") {
		return {
			...condition,
			operator,
			value: typeof previousValue === "boolean" ? previousValue : true,
			valueTo: undefined,
		};
	}
	if (field.kind === "number" || field.kind === "currency") {
		return {
			...condition,
			operator,
			value: typeof previousValue === "number" ? previousValue : undefined,
			valueTo: undefined,
		};
	}
	if (field.kind === "enum" || field.kind === "tokenList") {
		return {
			...condition,
			operator,
			value:
				typeof previousValue === "string" && previousValue
					? previousValue
					: (field.options?.[0]?.value ?? ""),
			valueTo: undefined,
		};
	}
	if (field.kind === "date") {
		return {
			...condition,
			operator,
			value:
				typeof previousValue === "string" && previousValue
					? previousValue
					: today(),
			valueTo: undefined,
		};
	}
	return {
		...condition,
		operator,
		value: typeof previousValue === "string" ? previousValue : "",
		valueTo: undefined,
	};
}

function mapNode(
	node: AlertNode,
	id: string,
	update: (node: AlertNode) => AlertNode,
): AlertNode {
	if (node.id === id) return update(node);
	if (node.type === "group") {
		return {
			...node,
			children: node.children.map((child) => mapNode(child, id, update)),
		};
	}
	return node;
}

export function updateNode(
	root: AlertGroup,
	id: string,
	update: (node: AlertNode) => AlertNode,
): AlertGroup {
	return mapNode(root, id, update) as AlertGroup;
}

export function updateGroup(
	root: AlertGroup,
	id: string,
	update: (group: AlertGroup) => AlertGroup,
): AlertGroup {
	return updateNode(root, id, (node) =>
		node.type === "group" ? update(node) : node,
	) as AlertGroup;
}

export function updateCondition(
	root: AlertGroup,
	id: string,
	update: (condition: AlertCondition) => AlertCondition,
): AlertGroup {
	return updateNode(root, id, (node) =>
		node.type === "condition" ? update(node) : node,
	) as AlertGroup;
}

export function appendNode(
	root: AlertGroup,
	groupId: string,
	node: AlertNode,
): AlertGroup {
	return updateGroup(root, groupId, (group) => ({
		...group,
		children: [...group.children, node],
	}));
}

export function removeNode(root: AlertGroup, nodeId: string): AlertGroup {
	return {
		...root,
		children: root.children
			.filter((child) => child.id !== nodeId)
			.map((child) =>
				child.type === "group" ? removeNode(child, nodeId) : child,
			),
	};
}

export function countConditions(node: AlertNode): number {
	if (node.type === "condition") return 1;
	return node.children.reduce(
		(total, child) => total + countConditions(child),
		0,
	);
}

function cloneNode(node: AlertNode): AlertNode {
	if (node.type === "condition") {
		return { ...node, id: createCondition(node.field).id };
	}
	return {
		...createGroup(node.operator),
		children: node.children.map(cloneNode),
	};
}

export function cloneDefinition(definition: AlertDefinition): AlertDefinition {
	return { version: 1, root: cloneNode(definition.root) as AlertGroup };
}

export function isConditionComplete(
	condition: AlertCondition,
	field: AlertFieldDefinition | undefined,
): boolean {
	if (!field) return false;
	const { operator, value, valueTo } = condition;
	if (operator === "present" || operator === "missing") return true;
	if (operator === "withinRadius") {
		const radius = value as AlertRadiusValue | null | undefined;
		return Boolean(
			radius &&
				Number.isFinite(radius.lat) &&
				Number.isFinite(radius.lng) &&
				Number.isFinite(radius.radiusKm) &&
				radius.radiusKm > 0 &&
				radius.radiusKm <= 100,
		);
	}
	if (operator === "inLast" || operator === "inNext") {
		const relative = value as AlertRelativeDateValue | null | undefined;
		return Boolean(
			relative &&
				Number.isInteger(relative.amount) &&
				relative.amount >= 1 &&
				relative.amount <= 120 &&
				relative.unit,
		);
	}
	if (operator === "in" || operator === "notIn") {
		return Array.isArray(value) && value.length > 0;
	}
	if (value === undefined || value === null || value === "") return false;
	if (operator === "between") {
		return valueTo !== undefined && valueTo !== null && valueTo !== "";
	}
	if (field.kind === "boolean") return typeof value === "boolean";
	if (field.kind === "number" || field.kind === "currency") {
		return typeof value === "number" && Number.isFinite(value);
	}
	if (field.kind === "date") return typeof value === "string";
	if (field.kind === "text" || field.kind === "enum" || field.kind === "json") {
		return typeof value === "string" && value.trim().length > 0;
	}
	if (field.kind === "tokenList") {
		return typeof value === "string" && value.trim().length > 0;
	}
	return false;
}

export function isDefinitionComplete(definition: AlertDefinition): boolean {
	let complete = true;
	const visit = (node: AlertNode) => {
		if (!complete) return;
		if (node.type === "condition") {
			if (!isConditionComplete(node, getAlertField(node.field))) {
				complete = false;
			}
			return;
		}
		if (node.operator === "not" && node.children.length !== 1) {
			complete = false;
			return;
		}
		for (const child of node.children) visit(child);
	};
	visit(definition.root);
	return complete && countConditions(definition.root) > 0;
}

export function toNumber(value: string): number | undefined {
	const normalized = value.replace(",", ".").trim();
	if (!normalized) return undefined;
	const parsed = Number(normalized);
	return Number.isFinite(parsed) ? parsed : undefined;
}
