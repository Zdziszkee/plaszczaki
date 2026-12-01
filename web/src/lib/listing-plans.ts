/** Client-safe helpers for the multiple plan documents attached to a plot. */

import type {
	ListingPlan,
	ListingPlanConfidence,
	ListingPlanKind,
	ListingPlanMethod,
	ListingPlanRole,
} from "#/lib/listing-types";

export const PLAN_KIND_LABELS: Record<ListingPlanKind, string> = {
	mpzp: "MPZP",
	pog: "Plan ogólny (POG)",
	suikzp: "Studium (SUiKZP)",
};

export const PLAN_ROLE_LABELS: Record<ListingPlanRole, string> = {
	binding: "obowiązujący",
	project: "projekt",
	study: "studium",
	archived: "archiwalny",
};

export const PLAN_METHOD_LABELS: Record<ListingPlanMethod, string> = {
	vector: "wektor",
	raster: "rastr",
	declared: "deklaracja",
	coverage_only: "tylko pokrycie",
};

export const PLAN_CONFIDENCE_LABELS: Record<ListingPlanConfidence, string> = {
	low: "niska",
	medium: "średnia",
	high: "wysoka",
};

/** Shape of a `listing_plan` row as read from SQLite. */
export type ListingPlanRow = {
	id: number;
	planKey: string;
	kind: string;
	role: string;
	status: string | null;
	zoneSymbol: string | null;
	zoneLabel: string | null;
	buildablePct: number | null;
	method: string | null;
	confidence: string | null;
	source: string | null;
	sourceUrl: string | null;
	validFrom: string | null;
	validTo: string | null;
	observedAt: Date | number | string | null;
};

function isoDate(value: Date | number | string | null): string | null {
	if (value === null) return null;
	const date = value instanceof Date ? value : new Date(value);
	return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

/** Map a database row to the JSON-safe client type. */
export function toListingPlan(row: ListingPlanRow): ListingPlan {
	return {
		id: row.id,
		planKey: row.planKey,
		kind: row.kind as ListingPlanKind,
		role: row.role as ListingPlanRole,
		status: row.status,
		zoneSymbol: row.zoneSymbol,
		zoneLabel: row.zoneLabel,
		buildablePct: row.buildablePct,
		method: row.method as ListingPlanMethod | null,
		confidence: row.confidence as ListingPlanConfidence | null,
		source: row.source,
		sourceUrl: row.sourceUrl,
		validFrom: row.validFrom,
		validTo: row.validTo,
		observedAt: isoDate(row.observedAt),
	};
}

function planSortRank(plan: ListingPlan): number {
	// Product order: binding MPZP, then the POG and its project, then the rest.
	if (plan.kind === "mpzp" && plan.role === "binding") return 0;
	if (plan.kind === "pog" && plan.role === "binding") return 1;
	if (plan.kind === "pog" && plan.role === "project") return 2;

	const kindRank: Record<ListingPlanKind, number> = {
		mpzp: 0,
		pog: 1,
		suikzp: 2,
	};
	const roleRank: Record<ListingPlanRole, number> = {
		binding: 0,
		project: 1,
		study: 2,
		archived: 3,
	};
	return 10 + (kindRank[plan.kind] ?? 9) * 10 + (roleRank[plan.role] ?? 9);
}

function observedRank(plan: ListingPlan): number {
	if (!plan.observedAt) return 0;
	const date = new Date(plan.observedAt);
	return Number.isNaN(date.getTime()) ? 0 : date.getTime();
}

function validFromRank(plan: ListingPlan): number {
	if (!plan.validFrom) return 0;
	const date = new Date(plan.validFrom);
	return Number.isNaN(date.getTime()) ? 0 : date.getTime();
}

function zoneRank(plan: ListingPlan): number {
	return plan.zoneSymbol || plan.buildablePct !== null ? 1 : 0;
}

/** Newest first within the same product rank, then by stable key. */
export function sortListingPlans(plans: ListingPlan[]): ListingPlan[] {
	return [...plans].sort((left, right) => {
		const rank = planSortRank(left) - planSortRank(right);
		if (rank !== 0) return rank;
		// A newer act wins over an older binding act, even though both are
		// "binding": the 2017 change should not be hidden behind the 2014 base.
		const validFrom = validFromRank(right) - validFromRank(left);
		if (validFrom !== 0) return validFrom;
		const zone = zoneRank(right) - zoneRank(left);
		if (zone !== 0) return zone;
		const observed = observedRank(right) - observedRank(left);
		if (observed !== 0) return observed;
		return left.planKey.localeCompare(right.planKey);
	});
}

/** Compact plan shape used in the map feature payload. */
export type ListingPlanCompact = Pick<
	ListingPlan,
	| "kind"
	| "role"
	| "status"
	| "zoneSymbol"
	| "zoneLabel"
	| "buildablePct"
	| "confidence"
	| "method"
>;

export function compactListingPlan(plan: ListingPlan): ListingPlanCompact {
	return {
		kind: plan.kind,
		role: plan.role,
		status: plan.status,
		zoneSymbol: plan.zoneSymbol,
		zoneLabel: plan.zoneLabel,
		buildablePct: plan.buildablePct,
		confidence: plan.confidence,
		method: plan.method,
	};
}

export type ListingPlanSummary = {
	plans: ListingPlanCompact[];
	mpzpZone: string | null;
	mpzpBuildablePct: number | null;
	pogStatus: string | null;
};

/**
 * Compact plan properties for a map feature.
 *
 * The binding MPZP is preferred over other MPZP rows, and the binding POG over
 * a project, so the pin summary never presents a project as binding.
 */
export function listingPlanSummary(plans: ListingPlan[]): ListingPlanSummary {
	const mpzp =
		plans.find((plan) => plan.kind === "mpzp" && plan.role === "binding") ??
		plans.find((plan) => plan.kind === "mpzp");
	const pog =
		plans.find((plan) => plan.kind === "pog" && plan.role === "binding") ??
		plans.find((plan) => plan.kind === "pog" && plan.role === "project") ??
		plans.find((plan) => plan.kind === "pog");
	return {
		plans: plans.map(compactListingPlan),
		mpzpZone: mpzp?.zoneSymbol ?? mpzp?.zoneLabel ?? null,
		mpzpBuildablePct: mpzp?.buildablePct ?? null,
		pogStatus: pog?.status ?? pog?.role ?? null,
	};
}

const percentFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 1,
});

/** `buildablePct` is a 0-100 percentage; anything else is left unformatted. */
export function formatBuildablePct(
	value: number | null | undefined,
): string | null {
	if (value === null || value === undefined || !Number.isFinite(value)) {
		return null;
	}
	return `${percentFormatter.format(value)}%`;
}
