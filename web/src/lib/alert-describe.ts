/** Polish description and formatting of alert rules. */

import { getAlertField } from "#/lib/alert-fields";
import {
	isRadiusValue,
	isRelativeDateValue,
	normalizeText,
	toTimestamp,
} from "#/lib/alert-match";
import type {
	AlertCondition,
	AlertDefinition,
	AlertOperator,
	AlertRelativeDateValue,
	AlertValue,
} from "#/lib/alert-types";
import { formatDatePl } from "#/lib/format";
import { polishPlural } from "#/lib/plural";

const OPERATOR_SYMBOLS: Record<AlertOperator, string> = {
	eq: "=",
	neq: "≠",
	lt: "<",
	lte: "≤",
	gt: ">",
	gte: "≥",
	between: "między",
	contains: "zawiera",
	notContains: "nie zawiera",
	in: "jest jednym z",
	notIn: "nie jest żadnym z",
	present: "jest uzupełnione",
	missing: "brak",
	withinRadius: "w promieniu",
	inLast: "w ostatnich",
	inNext: "w najbliższych",
};

const RELATIVE_UNIT_FORMS: Record<
	AlertRelativeDateValue["unit"],
	[one: string, few: string, many: string]
> = {
	minutes: ["minutę", "minuty", "minut"],
	hours: ["godzinę", "godziny", "godzin"],
	days: ["dzień", "dni", "dni"],
	weeks: ["tydzień", "tygodnie", "tygodni"],
	months: ["miesiąc", "miesiące", "miesięcy"],
};

const numberFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 2,
});

function formatRelativeDate(value: AlertRelativeDateValue): string {
	const forms = RELATIVE_UNIT_FORMS[value.unit] ?? RELATIVE_UNIT_FORMS.days;
	return `${value.amount} ${polishPlural(value.amount, ...forms)}`;
}

function optionLabel(fieldId: string, value: string): string | undefined {
	const definition = getAlertField(fieldId);
	const normalized = normalizeText(value);
	return definition?.options?.find(
		(option) => normalizeText(option.value) === normalized,
	)?.label;
}

function formatFieldValue(
	value: AlertValue | undefined,
	fieldId: string,
): string {
	if (value === undefined || value === null) return "—";

	if (typeof value === "boolean") return value ? "tak" : "nie";
	if (Array.isArray(value)) {
		return value
			.map((item) => formatFieldValue(item as AlertValue, fieldId))
			.join(", ");
	}
	if (typeof value === "object") {
		if (isRadiusValue(value)) {
			const label = typeof value.label === "string" ? value.label : null;
			const where = label
				? label
				: `${numberFormatter.format(value.lat)}, ${numberFormatter.format(value.lng)}`;
			return `${numberFormatter.format(value.radiusKm)} km (${where})`;
		}
		if (isRelativeDateValue(value)) return formatRelativeDate(value);
		return JSON.stringify(value);
	}

	const field = getAlertField(fieldId);
	if (typeof value === "number") {
		if (
			field?.kind === "currency" ||
			field?.unit === "zł" ||
			field?.unit === "zł/m²"
		) {
			return `${numberFormatter.format(value)} ${field.unit ?? "zł"}`;
		}
		return field?.unit
			? `${numberFormatter.format(value)} ${field.unit}`
			: numberFormatter.format(value);
	}

	if (field?.kind === "date") {
		const timestamp = toTimestamp(value);
		const formatted = timestamp === null ? null : formatDatePl(timestamp);
		if (formatted) return formatted;
	}

	const mapped = optionLabel(fieldId, value);
	if (mapped) return mapped;

	if (field?.kind === "text" || field?.kind === "json") {
		return `„${value}”`;
	}
	return value;
}

function describeCondition(condition: AlertCondition): string {
	const field = getAlertField(condition.field);
	const label = field?.label ?? condition.field;

	switch (condition.operator) {
		case "present":
			return `${label} jest uzupełnione`;
		case "missing":
			return `${label} brak`;
		case "between":
			return `${label} między ${formatFieldValue(condition.value, condition.field)} a ${formatFieldValue(condition.valueTo as AlertValue, condition.field)}`;
		case "withinRadius": {
			const radius = condition.value;
			if (isRadiusValue(radius)) {
				const labelText = radius.label
					? radius.label
					: `${numberFormatter.format(radius.lat)}, ${numberFormatter.format(radius.lng)}`;
				return `${label} w promieniu ${numberFormatter.format(radius.radiusKm)} km od ${labelText}`;
			}
			return `${label} ${OPERATOR_SYMBOLS.withinRadius}`;
		}
		case "inLast":
		case "inNext": {
			const prefix =
				condition.operator === "inLast" ? "w ostatnich" : "w najbliższych";
			if (isRelativeDateValue(condition.value)) {
				return `${label} ${prefix} ${formatRelativeDate(condition.value)}`;
			}
			return `${label} ${prefix}`;
		}
		case "in":
		case "notIn":
			return `${label} ${OPERATOR_SYMBOLS[condition.operator]} ${formatFieldValue(condition.value, condition.field)}`;
		case "contains":
		case "notContains":
			return `${label} ${OPERATOR_SYMBOLS[condition.operator]} ${formatFieldValue(condition.value, condition.field)}`;
		case "eq":
			return `${label}: ${formatFieldValue(condition.value, condition.field)}`;
		default:
			return `${label} ${OPERATOR_SYMBOLS[condition.operator]} ${formatFieldValue(condition.value, condition.field)}`;
	}
}

/** Short Polish summary suitable for a rule list or notification. */
export function describeAlert(definition: AlertDefinition): string {
	const description = definition.conditions
		.map((condition) => describeCondition(condition))
		.join(" i ")
		.trim();
	const text = description || "brak warunków";
	return text.length > 500 ? `${text.slice(0, 499)}…` : text;
}
