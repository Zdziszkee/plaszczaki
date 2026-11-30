/** Client-safe types for configurable listing alerts. */

import type { ListingPreview } from "#/lib/listing-types";

export type AlertOperator =
	| "eq"
	| "neq"
	| "lt"
	| "lte"
	| "gt"
	| "gte"
	| "between"
	| "contains"
	| "notContains"
	| "in"
	| "notIn"
	| "present"
	| "missing"
	| "withinRadius"
	| "inLast"
	| "inNext";

export type AlertRadiusValue = {
	lat: number;
	lng: number;
	radiusKm: number;
	label?: string;
};

export type AlertRelativeDateValue = {
	amount: number;
	unit: "minutes" | "hours" | "days" | "weeks" | "months";
};

export type AlertValue =
	| string
	| number
	| boolean
	| string[]
	| AlertRadiusValue
	| AlertRelativeDateValue
	| null;

export type AlertCondition = {
	id: string;
	type: "condition";
	field: string;
	operator: AlertOperator;
	value?: AlertValue;
	valueTo?: string | number | null;
};

export type AlertGroup = {
	id: string;
	type: "group";
	operator: "and" | "or" | "not";
	children: AlertNode[];
};

export type AlertNode = AlertCondition | AlertGroup;

export type AlertDefinition = {
	version: 1;
	root: AlertGroup;
};

export type AlertFieldKind =
	| "text"
	| "number"
	| "currency"
	| "boolean"
	| "enum"
	| "date"
	| "tokenList"
	| "geoRadius"
	| "json";

export type AlertFieldCategory =
	| "offer"
	| "price"
	| "property"
	| "building"
	| "amenities"
	| "location"
	| "dates"
	| "seller"
	| "facts"
	| "advanced";

export type AlertFieldOption = {
	value: string;
	label: string;
};

export type AlertFieldDefinition = {
	id: string;
	label: string;
	category: AlertFieldCategory;
	kind: AlertFieldKind;
	operators: AlertOperator[];
	options?: AlertFieldOption[];
	unit?: string;
	description?: string;
};

export type AlertRuleDto = {
	id: number;
	name: string;
	definition: AlertDefinition;
	enabled: boolean;
	emailEnabled: boolean;
	baselineListingId: number;
	cursorListingId: number;
	lastRunAt: string | null;
	lastError: string | null;
	createdAt: string;
	updatedAt: string;
	matchCount: number;
	unreadCount: number;
};

export type AlertNotificationDto = {
	id: number;
	alertRuleId: number;
	alertRuleName: string;
	listingId: number;
	listing: ListingPreview;
	readAt: string | null;
	emailStatus: string;
	createdAt: string;
};

export type AlertPageData = {
	rules: AlertRuleDto[];
	notifications: AlertNotificationDto[];
	unreadCount: number;
};

export type AlertPreviewResult = {
	total: number;
	items: ListingPreview[];
};
