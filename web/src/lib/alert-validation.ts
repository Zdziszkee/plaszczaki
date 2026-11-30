/** Strict, pure validation for alert definitions received from clients or JSON. */

import { getAlertField } from "#/lib/alert-fields";
import type {
	AlertCondition,
	AlertDefinition,
	AlertGroup,
	AlertNode,
	AlertOperator,
	AlertRadiusValue,
	AlertRelativeDateValue,
	AlertValue,
} from "#/lib/alert-types";

export const ALERT_MAX_DEPTH = 6;
export const ALERT_MAX_CONDITIONS = 80;
export const ALERT_MAX_STRING_LENGTH = 500;
export const ALERT_MAX_ARRAY_LENGTH = 50;
export const ALERT_MAX_RADIUS_KM = 100;
export const ALERT_MAX_RELATIVE_DATE_AMOUNT = 120;

const RELATIVE_DATE_UNITS: readonly AlertRelativeDateValue["unit"][] = [
	"minutes",
	"hours",
	"days",
	"weeks",
	"months",
];

const RELATIVE_DATE_UNIT_SET = new Set<string>(RELATIVE_DATE_UNITS);

export class AlertValidationError extends Error {
	readonly path: string;

	constructor(message: string, path = "definition") {
		super(`${path}: ${message}`);
		this.name = "AlertValidationError";
		this.path = path;
	}
}

function fail(path: string, message: string): never {
	throw new AlertValidationError(message, path);
}

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function assertKnownKeys(
	value: Record<string, unknown>,
	allowed: readonly string[],
	path: string,
): void {
	const allowedSet = new Set(allowed);
	for (const key of Object.keys(value)) {
		if (!allowedSet.has(key)) fail(`${path}.${key}`, "nieznane pole");
	}
}

function boundedString(
	value: unknown,
	path: string,
	options: { allowEmpty?: boolean } = {},
): string {
	if (typeof value !== "string") fail(path, "oczekiwano tekstu");
	const text = value.trim();
	if (!options.allowEmpty && text.length === 0) {
		fail(path, "tekst nie może być pusty");
	}
	if (text.length > ALERT_MAX_STRING_LENGTH) {
		fail(path, `tekst przekracza ${ALERT_MAX_STRING_LENGTH} znaków`);
	}
	return text;
}

let generatedIdSequence = 0;

function normalizeNodeId(value: unknown, path: string): string {
	if (value === undefined || value === null) {
		generatedIdSequence += 1;
		return `node-${generatedIdSequence.toString(36)}`;
	}
	const text = boundedString(value, path);
	return text;
}

function finiteNumber(value: unknown, path: string): number {
	if (typeof value !== "number" || !Number.isFinite(value)) {
		fail(path, "oczekiwano skończonej liczby");
	}
	return value;
}

function parseDateValue(value: unknown, path: string): string | number {
	if (typeof value === "number") {
		if (!Number.isFinite(value)) fail(path, "oczekiwano poprawnej daty");
		return value;
	}
	if (typeof value === "string") {
		const text = boundedString(value, path);
		if (Number.isNaN(Date.parse(text))) {
			fail(path, "oczekiwano poprawnej daty");
		}
		return text;
	}
	fail(path, "oczekiwano daty jako tekstu ISO lub znacznika czasu");
}

function stringArray(value: unknown, path: string): string[] {
	if (!Array.isArray(value)) fail(path, "oczekiwano tablicy tekstów");
	if (value.length === 0) fail(path, "tablica nie może być pusta");
	if (value.length > ALERT_MAX_ARRAY_LENGTH) {
		fail(
			path,
			`tablica może mieć najwyżej ${ALERT_MAX_ARRAY_LENGTH} elementów`,
		);
	}
	const seen = new Set<string>();
	const result: string[] = [];
	for (let index = 0; index < value.length; index += 1) {
		const text = boundedString(value[index], `${path}[${index}]`);
		if (!seen.has(text)) {
			seen.add(text);
			result.push(text);
		}
	}
	return result;
}

function containsOperand(value: unknown, path: string): string | string[] {
	if (Array.isArray(value)) return stringArray(value, path);
	return boundedString(value, path);
}

function validateRadius(value: unknown, path: string): AlertRadiusValue {
	if (!isRecord(value)) fail(path, "oczekiwano obiektu promienia");
	assertKnownKeys(value, ["lat", "lng", "radiusKm", "label"], path);
	const lat = finiteNumber(value.lat, `${path}.lat`);
	const lng = finiteNumber(value.lng, `${path}.lng`);
	const radiusKm = finiteNumber(value.radiusKm, `${path}.radiusKm`);
	if (lat < -90 || lat > 90)
		fail(`${path}.lat`, "szerokość geograficzna musi być w zakresie -90..90");
	if (lng < -180 || lng > 180)
		fail(`${path}.lng`, "długość geograficzna musi być w zakresie -180..180");
	if (radiusKm <= 0 || radiusKm > ALERT_MAX_RADIUS_KM) {
		fail(
			`${path}.radiusKm`,
			`promień musi być większy od 0 i nie większy niż ${ALERT_MAX_RADIUS_KM} km`,
		);
	}
	const result: AlertRadiusValue = { lat, lng, radiusKm };
	if (value.label !== undefined && value.label !== null) {
		const label = boundedString(value.label, `${path}.label`, {
			allowEmpty: true,
		});
		if (label) result.label = label;
	}
	return result;
}

function validateRelativeDate(
	value: unknown,
	path: string,
): AlertRelativeDateValue {
	if (!isRecord(value)) fail(path, "oczekiwano obiektu daty względnej");
	assertKnownKeys(value, ["amount", "unit"], path);
	const amount = finiteNumber(value.amount, `${path}.amount`);
	if (
		!Number.isInteger(amount) ||
		amount < 1 ||
		amount > ALERT_MAX_RELATIVE_DATE_AMOUNT
	) {
		fail(
			`${path}.amount`,
			`liczba musi być całkowita w zakresie 1..${ALERT_MAX_RELATIVE_DATE_AMOUNT}`,
		);
	}
	if (
		typeof value.unit !== "string" ||
		!RELATIVE_DATE_UNIT_SET.has(value.unit)
	) {
		fail(
			`${path}.unit`,
			`jednostka musi być jedną z: ${RELATIVE_DATE_UNITS.join(", ")}`,
		);
	}
	return { amount, unit: value.unit as AlertRelativeDateValue["unit"] };
}

function validateBetween(
	fieldKind: string,
	value: unknown,
	valueTo: unknown,
	path: string,
): { value: AlertValue; valueTo: string | number } {
	if (value === undefined || value === null) {
		fail(`${path}.value`, "operator between wymaga wartości początkowej");
	}
	if (valueTo === undefined || valueTo === null) {
		fail(`${path}.valueTo`, "operator between wymaga wartości końcowej");
	}
	if (fieldKind === "number" || fieldKind === "currency") {
		return {
			value: finiteNumber(value, `${path}.value`),
			valueTo: finiteNumber(valueTo, `${path}.valueTo`),
		};
	}
	if (fieldKind === "date") {
		return {
			value: parseDateValue(value, `${path}.value`),
			valueTo: parseDateValue(valueTo, `${path}.valueTo`),
		};
	}
	fail(path, "operator between nie jest dostępny dla tego pola");
}

function validateOperatorValue(
	fieldKind: string,
	operator: AlertOperator,
	value: unknown,
	valueTo: unknown,
	path: string,
): { value?: AlertValue; valueTo?: string | number } {
	if (operator === "present" || operator === "missing") {
		return {};
	}

	if (operator === "withinRadius") {
		return { value: validateRadius(value, `${path}.value`) };
	}

	if (operator === "inLast" || operator === "inNext") {
		return { value: validateRelativeDate(value, `${path}.value`) };
	}

	if (operator === "in" || operator === "notIn") {
		return { value: stringArray(value, `${path}.value`) };
	}

	if (operator === "between") {
		return validateBetween(fieldKind, value, valueTo, path);
	}

	if (value === undefined || value === null) {
		fail(`${path}.value`, `operator ${operator} wymaga wartości`);
	}

	if (operator === "contains" || operator === "notContains") {
		return { value: containsOperand(value, `${path}.value`) };
	}

	if (fieldKind === "boolean") {
		if (typeof value !== "boolean") {
			fail(`${path}.value`, "oczekiwano wartości logicznej true/false");
		}
		return { value };
	}

	if (fieldKind === "number" || fieldKind === "currency") {
		return { value: finiteNumber(value, `${path}.value`) };
	}

	if (fieldKind === "date") {
		return { value: parseDateValue(value, `${path}.value`) };
	}

	if (
		fieldKind === "text" ||
		fieldKind === "enum" ||
		fieldKind === "tokenList" ||
		fieldKind === "json"
	) {
		return { value: boundedString(value, `${path}.value`) };
	}

	fail(`${path}.value`, "nieobsługiwany rodzaj pola");
}

function validateCondition(
	value: Record<string, unknown>,
	path: string,
	state: { conditions: number },
): AlertCondition {
	assertKnownKeys(
		value,
		["id", "type", "field", "operator", "value", "valueTo"],
		path,
	);
	if (value.type !== "condition")
		fail(`${path}.type`, "typ musi mieć wartość condition");
	if (typeof value.field !== "string")
		fail(`${path}.field`, "oczekiwano identyfikatora pola");
	const field = getAlertField(value.field);
	if (!field) fail(`${path}.field`, `nieznane pole ${value.field}`);
	if (typeof value.operator !== "string") {
		fail(`${path}.operator`, "oczekiwano operatora");
	}
	const operator = value.operator as AlertOperator;
	if (!field.operators.includes(operator)) {
		fail(
			`${path}.operator`,
			`operator ${operator} nie jest dostępny dla pola ${field.id}`,
		);
	}

	state.conditions += 1;
	if (state.conditions > ALERT_MAX_CONDITIONS) {
		fail(path, `reguła może mieć najwyżej ${ALERT_MAX_CONDITIONS} warunków`);
	}

	const normalizedValue = validateOperatorValue(
		field.kind,
		operator,
		value.value,
		value.valueTo,
		path,
	);

	const condition: AlertCondition = {
		id: normalizeNodeId(value.id, `${path}.id`),
		type: "condition",
		field: field.id,
		operator,
	};
	if (normalizedValue.value !== undefined) {
		condition.value = normalizedValue.value;
	}
	if (normalizedValue.valueTo !== undefined) {
		condition.valueTo = normalizedValue.valueTo;
	}
	return condition;
}

function validateGroup(
	value: Record<string, unknown>,
	path: string,
	depth: number,
	state: { conditions: number },
): AlertGroup {
	assertKnownKeys(value, ["id", "type", "operator", "children"], path);
	if (depth > ALERT_MAX_DEPTH) {
		fail(path, `maksymalna głębokość grupy to ${ALERT_MAX_DEPTH}`);
	}
	if (value.type !== "group")
		fail(`${path}.type`, "typ musi mieć wartość group");
	if (
		value.operator !== "and" &&
		value.operator !== "or" &&
		value.operator !== "not"
	) {
		fail(
			`${path}.operator`,
			"operator grupy musi mieć wartość and, or lub not",
		);
	}
	if (!Array.isArray(value.children))
		fail(`${path}.children`, "oczekiwano tablicy");
	if (value.operator === "not" && value.children.length !== 1) {
		fail(`${path}.children`, "grupa not musi mieć dokładnie jedno dziecko");
	}
	const children: AlertNode[] = value.children.map((child, index) =>
		validateNode(child, `${path}.children[${index}]`, depth + 1, state),
	);
	return {
		id: normalizeNodeId(value.id, `${path}.id`),
		type: "group",
		operator: value.operator,
		children,
	};
}

function validateNode(
	value: unknown,
	path: string,
	depth: number,
	state: { conditions: number },
): AlertNode {
	if (!isRecord(value)) fail(path, "oczekiwano obiektu warunku lub grupy");
	if (value.type === "group") {
		return validateGroup(value, path, depth, state);
	}
	if (value.type === "condition") {
		return validateCondition(value, path, state);
	}
	fail(`${path}.type`, "typ musi mieć wartość condition lub group");
}

/**
 * Validate and normalize an untrusted alert definition.
 *
 * Unknown keys are rejected, values are trimmed, arrays are de-duplicated and
 * every field/operator pair must come from the catalog.
 */
export function validateAlertDefinition(value: unknown): AlertDefinition {
	if (!isRecord(value)) fail("definition", "definicja musi być obiektem");
	assertKnownKeys(value, ["version", "root"], "definition");
	if (value.version !== 1)
		fail("definition.version", "wersja musi mieć wartość 1");
	if (!isRecord(value.root)) fail("definition.root", "oczekiwano grupy");
	const root = validateGroup(value.root, "definition.root", 1, {
		conditions: 0,
	});
	return { version: 1, root };
}

export function isValidAlertDefinition(value: unknown): boolean {
	try {
		validateAlertDefinition(value);
		return true;
	} catch {
		return false;
	}
}
