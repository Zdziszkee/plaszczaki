/** Pure, deterministic alert matcher shared by live preview and the worker. */

import { getAlertField } from "#/lib/alert-fields";
import type {
	AlertCondition,
	AlertDefinition,
	AlertNode,
	AlertOperator,
	AlertRadiusValue,
	AlertRelativeDateValue,
	AlertValue,
} from "#/lib/alert-types";
import type { ListingRecord } from "#/lib/listing-types";

const EARTH_RADIUS_KM = 6371.0088;
const MONTH_MS = 30 * 24 * 60 * 60 * 1000;

function toFiniteNumber(value: unknown): number | null {
	if (typeof value === "number") {
		return Number.isFinite(value) ? value : null;
	}
	if (typeof value === "string" && value.trim() !== "") {
		const parsed = Number(value);
		return Number.isFinite(parsed) ? parsed : null;
	}
	return null;
}

function positiveNumber(value: unknown): number | null {
	const number = toFiniteNumber(value);
	return number !== null && number > 0 ? number : null;
}

function toTimestamp(value: unknown): number | null {
	if (value instanceof Date) {
		const time = value.getTime();
		return Number.isFinite(time) ? time : null;
	}
	if (typeof value === "number") {
		return Number.isFinite(value) ? value : null;
	}
	if (typeof value === "string" && value.trim() !== "") {
		const time = Date.parse(value);
		return Number.isNaN(time) ? null : time;
	}
	return null;
}

function normalizeText(value: string): string {
	return value.normalize("NFKC").trim().toLocaleLowerCase("pl");
}

function textOf(value: unknown): string {
	if (typeof value === "string") return value;
	if (Array.isArray(value)) {
		return value
			.map((item) => (typeof item === "string" ? item : JSON.stringify(item)))
			.join("\n");
	}
	if (typeof value === "object" && value !== null) {
		try {
			return JSON.stringify(value);
		} catch {
			return "";
		}
	}
	return String(value);
}

function isEmptyValue(value: unknown): boolean {
	if (value === null || value === undefined) return true;
	if (typeof value === "string") return value.trim() === "";
	if (Array.isArray(value)) return value.length === 0;
	return false;
}

function queryStrings(value: AlertValue | undefined): string[] {
	if (typeof value === "string") {
		const query = normalizeText(value);
		return query ? [query] : [];
	}
	if (Array.isArray(value)) {
		return value
			.map((item) => (typeof item === "string" ? normalizeText(item) : ""))
			.filter(Boolean);
	}
	return [];
}

function tokenStrings(value: unknown): string[] {
	if (Array.isArray(value)) {
		return value.flatMap((item) => tokenStrings(item));
	}
	if (typeof value === "string") {
		return value
			.split(/[+;,]/)
			.map((token) => normalizeText(token))
			.filter(Boolean);
	}
	return [];
}

function isRadiusValue(value: unknown): value is AlertRadiusValue {
	return (
		typeof value === "object" &&
		value !== null &&
		!Array.isArray(value) &&
		toFiniteNumber((value as Record<string, unknown>).lat) !== null &&
		toFiniteNumber((value as Record<string, unknown>).lng) !== null &&
		toFiniteNumber((value as Record<string, unknown>).radiusKm) !== null
	);
}

function isRelativeDateValue(value: unknown): value is AlertRelativeDateValue {
	return (
		typeof value === "object" &&
		value !== null &&
		!Array.isArray(value) &&
		toFiniteNumber((value as Record<string, unknown>).amount) !== null &&
		typeof (value as Record<string, unknown>).unit === "string"
	);
}

function relativeDateMs(value: AlertRelativeDateValue): number {
	const amount = toFiniteNumber(value.amount) ?? 0;
	switch (value.unit) {
		case "minutes":
			return amount * 60 * 1000;
		case "hours":
			return amount * 60 * 60 * 1000;
		case "days":
			return amount * 24 * 60 * 60 * 1000;
		case "weeks":
			return amount * 7 * 24 * 60 * 60 * 1000;
		case "months":
			return amount * MONTH_MS;
		default:
			return 0;
	}
}

function haversineKm(
	lat1: number,
	lng1: number,
	lat2: number,
	lng2: number,
): number {
	const toRadians = (degrees: number) => (degrees * Math.PI) / 180;
	const deltaLat = toRadians(lat2 - lat1);
	const deltaLng = toRadians(lng2 - lng1);
	const startLat = toRadians(lat1);
	const endLat = toRadians(lat2);
	const haversine =
		Math.sin(deltaLat / 2) ** 2 +
		Math.cos(startLat) * Math.cos(endLat) * Math.sin(deltaLng / 2) ** 2;
	return 2 * EARTH_RADIUS_KM * Math.asin(Math.sqrt(Math.min(1, haversine)));
}

function coordinateOf(value: unknown): { lat: number; lng: number } | null {
	if (typeof value !== "object" || value === null || Array.isArray(value)) {
		return null;
	}
	const record = value as Record<string, unknown>;
	const lat = toFiniteNumber(record.lat);
	const lng = toFiniteNumber(record.lng);
	if (
		lat === null ||
		lng === null ||
		lat < -90 ||
		lat > 90 ||
		lng < -180 ||
		lng > 180
	) {
		return null;
	}
	return { lat, lng };
}

/**
 * Resolve a catalog field against a canonical listing.
 *
 * Direct fields are returned untouched (except for the documented derived
 * fields), so callers can distinguish explicit `false`/`0` from missing data.
 */
export function listingFieldValue(
	listing: ListingRecord,
	fieldId: string,
): unknown {
	switch (fieldId) {
		case "effectivePrice": {
			const price = positiveNumber(listing.pricePln);
			if (price !== null) return price;
			if (listing.offerType === "rent") return positiveNumber(listing.rentPln);
			return null;
		}
		case "pricePerM2": {
			const stored = positiveNumber(listing.pricePerM2Pln);
			if (stored !== null) return stored;
			const price =
				positiveNumber(listing.pricePln) ??
				(listing.offerType === "rent" ? positiveNumber(listing.rentPln) : null);
			const area =
				positiveNumber(listing.areaM2) ??
				(listing.propertyType === "plot"
					? positiveNumber(listing.landAreaM2)
					: null);
			if (price === null || area === null) return null;
			const derived = price / area;
			return Number.isFinite(derived) && derived > 0 ? derived : null;
		}
		case "ceilingHeight": {
			const factsValue = positiveNumber(
				listing.facts?.metrics?.ceiling_height_m,
			);
			return factsValue ?? positiveNumber(listing.ceilingHeightM);
		}
		case "largeWindows":
			return listing.facts?.metrics?.large_windows ?? null;
		case "featureInsulation":
			return listing.facts?.features?.insulation ?? null;
		case "featureNewWindows":
			return listing.facts?.features?.new_windows ?? null;
		case "featureCharm":
			return listing.facts?.features?.charm ?? null;
		case "featureBuildingPlot":
			return listing.facts?.features?.building_plot ?? null;
		case "featureUtilities":
			return listing.facts?.features?.utilities ?? null;
		case "featureMountains":
			return listing.facts?.features?.mountains ?? null;
		case "featureTouristArea":
			return listing.facts?.features?.tourist_area ?? null;
		case "geoRailStationKm":
			return (
				listing.facts?.geo?.rail_station ??
				listing.facts?.geo?.rail_station_km ??
				null
			);
		case "geoTramStopKm":
			return (
				listing.facts?.geo?.tram_stop ??
				listing.facts?.geo?.tram_stop_km ??
				null
			);
		case "geoLakeKm":
			return listing.facts?.geo?.lake ?? listing.facts?.geo?.lake_km ?? null;
		case "geoRiverKm":
			return listing.facts?.geo?.river ?? listing.facts?.geo?.river_km ?? null;
		case "geoForestKm":
			return (
				listing.facts?.geo?.forest ?? listing.facts?.geo?.forest_km ?? null
			);
		case "priceBenchmark":
			return positiveNumber(listing.facts?.priceEvidence?.benchmark);
		case "priceDiscount":
			return listing.facts?.priceEvidence?.discount ?? null;
		case "priceEffectiveDiscount":
			return listing.facts?.priceEvidence?.effectiveDiscount ?? null;
		case "priceConfidence":
			return listing.facts?.priceEvidence?.confidence ?? null;
		case "distanceFromPoint": {
			const lat = toFiniteNumber(listing.lat);
			const lng = toFiniteNumber(listing.lng);
			return lat === null || lng === null ? null : { lat, lng };
		}
		case "imageCount":
			return Array.isArray(listing.images) ? listing.images.length : null;
		case "extraJson":
			return listing.extra ?? null;
		default:
			return (listing as unknown as Record<string, unknown>)[fieldId];
	}
}

function matchScalar(
	raw: unknown,
	operator: AlertOperator,
	operand: AlertValue | undefined,
): boolean {
	const text = normalizeText(textOf(raw));
	const single = typeof operand === "string" ? normalizeText(operand) : null;

	switch (operator) {
		case "eq":
			return single !== null && text === single;
		case "neq":
			return single !== null && text !== single;
		case "in": {
			const queries = queryStrings(operand);
			return queries.length > 0 && queries.includes(text);
		}
		case "notIn": {
			const queries = queryStrings(operand);
			return queries.length > 0 && !queries.includes(text);
		}
		case "contains": {
			const queries = queryStrings(operand);
			return queries.some((query) => text.includes(query));
		}
		case "notContains": {
			const queries = queryStrings(operand);
			return (
				queries.length > 0 && !queries.some((query) => text.includes(query))
			);
		}
		default:
			return false;
	}
}

function matchTokenList(
	raw: unknown,
	operator: AlertOperator,
	operand: AlertValue | undefined,
): boolean {
	const tokens = tokenStrings(raw);
	const queries = queryStrings(operand);

	if (operator === "eq" || operator === "neq") {
		const whole = normalizeText(textOf(raw));
		const single = typeof operand === "string" ? normalizeText(operand) : null;
		if (single === null) return false;
		return operator === "eq" ? whole === single : whole !== single;
	}

	if (operator === "in" || operator === "notIn") {
		if (queries.length === 0) return false;
		const included = tokens.some((token) => queries.includes(token));
		return operator === "in" ? included : !included;
	}

	if (operator === "contains" || operator === "notContains") {
		if (queries.length === 0) return false;
		const included = tokens.some((token) =>
			queries.some((query) => token === query || token.includes(query)),
		);
		return operator === "contains" ? included : !included;
	}

	return false;
}

function matchNumber(
	raw: unknown,
	operator: AlertOperator,
	condition: AlertCondition,
): boolean {
	const value = toFiniteNumber(raw);
	if (value === null) return false;
	const operand = toFiniteNumber(condition.value);
	if (operand === null) return false;

	switch (operator) {
		case "eq":
			return value === operand;
		case "neq":
			return value !== operand;
		case "lt":
			return value < operand;
		case "lte":
			return value <= operand;
		case "gt":
			return value > operand;
		case "gte":
			return value >= operand;
		case "between": {
			const upper = toFiniteNumber(condition.valueTo);
			if (upper === null) return false;
			const low = Math.min(operand, upper);
			const high = Math.max(operand, upper);
			return value >= low && value <= high;
		}
		default:
			return false;
	}
}

function matchBoolean(
	raw: unknown,
	operator: AlertOperator,
	operand: AlertValue | undefined,
): boolean {
	if (typeof raw !== "boolean" || typeof operand !== "boolean") return false;
	return operator === "eq" ? raw === operand : raw !== operand;
}

function matchDate(
	raw: unknown,
	operator: AlertOperator,
	condition: AlertCondition,
	nowMs: number,
): boolean {
	const value = toTimestamp(raw);
	if (value === null) return false;

	if (operator === "inLast" || operator === "inNext") {
		if (!isRelativeDateValue(condition.value)) return false;
		const span = relativeDateMs(condition.value);
		if (span <= 0) return false;
		return operator === "inLast"
			? value <= nowMs && value >= nowMs - span
			: value >= nowMs && value <= nowMs + span;
	}

	if (operator === "between") {
		const start = toTimestamp(condition.value);
		const end = toTimestamp(condition.valueTo);
		if (start === null || end === null) return false;
		const low = Math.min(start, end);
		const high = Math.max(start, end);
		return value >= low && value <= high;
	}

	const operand = toTimestamp(condition.value);
	if (operand === null) return false;
	switch (operator) {
		case "eq":
			return value === operand;
		case "neq":
			return value !== operand;
		case "lt":
			return value < operand;
		case "lte":
			return value <= operand;
		case "gt":
			return value > operand;
		case "gte":
			return value >= operand;
		default:
			return false;
	}
}

function matchRadius(
	listing: ListingRecord,
	raw: unknown,
	condition: AlertCondition,
): boolean {
	if (!isRadiusValue(condition.value)) return false;
	const radiusKm = toFiniteNumber(condition.value.radiusKm);
	const centerLat = toFiniteNumber(condition.value.lat);
	const centerLng = toFiniteNumber(condition.value.lng);
	if (radiusKm === null || centerLat === null || centerLng === null) {
		return false;
	}
	if (radiusKm <= 0 || radiusKm > 100) return false;

	const listingPoint =
		coordinateOf(raw) ?? coordinateOf({ lat: listing.lat, lng: listing.lng });
	if (!listingPoint) return false;

	return (
		haversineKm(listingPoint.lat, listingPoint.lng, centerLat, centerLng) <=
		radiusKm
	);
}

function evaluateCondition(
	condition: AlertCondition,
	listing: ListingRecord,
	nowMs: number,
): boolean {
	const field = getAlertField(condition.field);
	if (!field) return false;
	const raw = listingFieldValue(listing, condition.field);

	if (condition.operator === "present") return !isEmptyValue(raw);
	if (condition.operator === "missing") return isEmptyValue(raw);
	if (isEmptyValue(raw)) return false;

	switch (field.kind) {
		case "number":
		case "currency":
			return matchNumber(raw, condition.operator, condition);
		case "boolean":
			return matchBoolean(raw, condition.operator, condition.value);
		case "date":
			return matchDate(raw, condition.operator, condition, nowMs);
		case "tokenList":
			return matchTokenList(raw, condition.operator, condition.value);
		case "geoRadius":
			return matchRadius(listing, raw, condition);
		case "text":
		case "enum":
		case "json":
			return matchScalar(raw, condition.operator, condition.value);
		default:
			return false;
	}
}

function evaluateNode(
	node: AlertNode,
	listing: ListingRecord,
	nowMs: number,
): boolean {
	if (node.type === "condition") {
		return evaluateCondition(node, listing, nowMs);
	}
	if (node.type !== "group") return false;

	if (node.operator === "not") {
		const child = node.children[0];
		return child ? !evaluateNode(child, listing, nowMs) : false;
	}
	if (node.children.length === 0) return false;
	if (node.operator === "and") {
		return node.children.every((child) => evaluateNode(child, listing, nowMs));
	}
	if (node.operator === "or") {
		return node.children.some((child) => evaluateNode(child, listing, nowMs));
	}
	return false;
}

/** Evaluate an alert definition against one canonical listing. */
export function matchesAlert(
	definition: AlertDefinition,
	listing: ListingRecord,
	now: Date = new Date(),
): boolean {
	if (!definition || definition.version !== 1 || !definition.root) return false;
	const time = now.getTime();
	const nowMs = Number.isFinite(time) ? time : Date.now();
	return evaluateNode(definition.root, listing, nowMs);
}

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

const dateFormatter = new Intl.DateTimeFormat("pl-PL", {
	dateStyle: "medium",
});

function pluralForm(
	amount: number,
	one: string,
	few: string,
	many: string,
): string {
	const mod10 = amount % 10;
	const mod100 = amount % 100;
	if (amount === 1) return one;
	if (mod10 >= 2 && mod10 <= 4 && !(mod100 >= 12 && mod100 <= 14)) return few;
	return many;
}

function formatRelativeDate(value: AlertRelativeDateValue): string {
	const forms = RELATIVE_UNIT_FORMS[value.unit] ?? RELATIVE_UNIT_FORMS.days;
	return `${value.amount} ${pluralForm(value.amount, ...forms)}`;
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
		if (timestamp !== null) return dateFormatter.format(new Date(timestamp));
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

function describeNode(node: AlertNode, isRoot = false): string {
	if (node.type === "condition") return describeCondition(node);
	if (node.type !== "group") return "";

	if (node.operator === "not") {
		const child = node.children[0];
		return child ? `nie (${describeNode(child)})` : "nie (brak warunków)";
	}

	if (node.children.length === 0) return "brak warunków";

	const joiner = node.operator === "or" ? " lub " : " i ";
	const description = node.children
		.map((child) => describeNode(child))
		.join(joiner);
	return !isRoot && node.children.length > 1 ? `(${description})` : description;
}

/** Short Polish summary suitable for a rule list or notification. */
export function describeAlert(definition: AlertDefinition): string {
	const description = describeNode(definition.root, true).trim();
	const text = description || "brak warunków";
	return text.length > 500 ? `${text.slice(0, 499)}…` : text;
}

export const summarizeAlert = describeAlert;

/** Field IDs referenced by the definition, in traversal order without duplicates. */
export function alertConditionFields(definition: AlertDefinition): string[] {
	const fields = new Set<string>();
	const visit = (node: AlertNode) => {
		if (node.type === "condition") {
			fields.add(node.field);
			return;
		}
		if (node.type === "group") {
			for (const child of node.children) visit(child);
		}
	};
	visit(definition.root);
	return [...fields];
}
