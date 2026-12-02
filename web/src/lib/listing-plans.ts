/** Client-safe helpers for the multiple plan documents attached to a plot. */

import type {
	ListingPlan,
	ListingPlanCategory,
	ListingPlanConfidence,
	ListingPlanDetails,
	ListingPlanKind,
	ListingPlanMethod,
	ListingPlanRole,
	ListingPlanZone,
	ParcelPlanStatus,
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

const PLAN_CATEGORIES: readonly ListingPlanCategory[] = [
	"building",
	"open",
	"unknown",
];

function isRecord(value: unknown): value is Record<string, unknown> {
	return typeof value === "object" && value !== null && !Array.isArray(value);
}

function detailText(value: unknown): string | null {
	if (typeof value !== "string") return null;
	const text = value.trim();
	return text || null;
}

function detailNumber(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function parseZone(value: unknown): ListingPlanZone | null {
	if (!isRecord(value)) return null;
	const symbol = detailText(value.symbol);
	const oznaczenie = detailText(value.oznaczenie);
	if (!symbol && !oznaczenie) return null;
	return {
		symbol,
		oznaczenie,
		containing: value.containing === true,
		maxCoveragePct: detailNumber(value.maxCoveragePct),
		maxIntensity: detailNumber(value.maxIntensity),
		maxHeightM: detailNumber(value.maxHeightM),
		minBioPct: detailNumber(value.minBioPct),
	};
}

function parseConflict(value: unknown): ListingPlanDetails["conflict"] {
	if (!isRecord(value)) return null;
	const message = detailText(value.message);
	if (!message) return null;
	return { type: detailText(value.type) ?? "plan_conflict", message };
}

/**
 * Tolerant reader for the `listing_plan.details` JSON column.
 *
 * The scraper owns the shape, so a stale or malformed value must never break
 * the popup: invalid JSON becomes `null`, unknown keys are ignored and a
 * recognised-but-empty object is treated as no details at all.
 */
export function parsePlanDetails(value: unknown): ListingPlanDetails | null {
	let raw: Record<string, unknown> | null = null;
	if (typeof value === "string") {
		const text = value.trim();
		if (text) {
			try {
				const parsed: unknown = JSON.parse(text);
				raw = isRecord(parsed) ? parsed : null;
			} catch {
				raw = null;
			}
		}
	} else if (isRecord(value)) {
		raw = value;
	}
	if (!raw) return null;

	const details: ListingPlanDetails = {};
	let recognized = false;

	if (Array.isArray(raw.zones)) {
		details.zones = raw.zones
			.map(parseZone)
			.filter((zone): zone is ListingPlanZone => zone !== null);
		recognized = true;
	}
	if (typeof raw.ouz === "boolean") {
		details.ouz = raw.ouz;
		recognized = true;
	}
	for (const key of ["status", "version", "validFrom"] as const) {
		const text = detailText(raw[key]);
		if (text) {
			details[key] = text;
			recognized = true;
		}
	}
	const category = detailText(raw.category);
	if (category && (PLAN_CATEGORIES as readonly string[]).includes(category)) {
		details.category = category as ListingPlanCategory;
		recognized = true;
	}
	const conflict = parseConflict(raw.conflict);
	if (conflict) {
		details.conflict = conflict;
		recognized = true;
	}

	return recognized ? details : null;
}

/** The zone that contains the plot, falling back to the only zone present. */
export function dominantPlanZone(
	details: ListingPlanDetails | null | undefined,
): ListingPlanZone | null {
	const zones = details?.zones ?? [];
	return (
		zones.find((zone) => zone.containing) ??
		(zones.length === 1 ? zones[0] : null)
	);
}

/**
 * Short descriptions of the common EGiB land classes (`użytek`).
 *
 * Codes are taken verbatim from the register, so the lookup is exact first and
 * case-insensitive second; anything unknown is shown as the raw value instead
 * of being guessed.
 */
export const LAND_CLASS_LABELS: Record<string, string> = {
	B: "tereny mieszkaniowe",
	Ba: "tereny przemysłowe",
	Bi: "inne tereny zabudowane",
	Bp: "zurbanizowane tereny niezabudowane",
	Bz: "tereny rekreacyjno-wypoczynkowe",
	K: "użytki kopalne",
	dr: "drogi",
	Tk: "tereny kolejowe",
	Ti: "inne tereny komunikacyjne",
	Tp: "tereny portów i przystani",
	R: "grunty orne",
	S: "sady",
	Ł: "łąki trwałe",
	Ps: "pastwiska trwałe",
	Br: "grunty rolne zabudowane",
	Wsr: "grunty rolne pod stawami",
	W: "rowy",
	Lzr: "grunty zadrzewione i zakrzewione na użytkach rolnych",
	Ls: "lasy",
	Lz: "grunty zadrzewione i zakrzewione",
	Wm: "grunty pod morskimi wodami wewnętrznymi",
	Wp: "grunty pod wodami powierzchniowymi płynącymi",
	Ws: "grunty pod wodami powierzchniowymi stojącymi",
	N: "nieużytki",
	Tr: "tereny różne",
};

const LAND_CLASS_KEYS = new Map(
	Object.keys(LAND_CLASS_LABELS).map((key) => [key.toLowerCase(), key]),
);

/** `B — tereny mieszkaniowe`; an unknown class falls back to the raw value. */
export function landClassLabel(
	value: string | null | undefined,
): string | null {
	const raw = value?.trim();
	if (!raw) return null;
	const key = LAND_CLASS_KEYS.get(raw.toLowerCase());
	const description = key ? LAND_CLASS_LABELS[key] : undefined;
	return description ? `${raw} — ${description}` : raw;
}

/** A plot with no MPZP row is either verifiably outside every plan or unknown. */
export type MpzpCoverage = "covered" | "outside" | "unknown";

/**
 * Whether a plot is covered by a local plan.
 *
 * A plot is `outside` every plan only when the parcel register explicitly says
 * `none`. A listing without a parcel, a null/unknown register status, or a
 * status that still claims a plan stays `unknown` (the old "brak danych"
 * card), so the popup never contradicts the register.
 */
export function mpzpCoverage(
	plans: ListingPlan[],
	options: { hasParcel: boolean; parcelStatus: ParcelPlanStatus | null },
): MpzpCoverage {
	if (plans.some((plan) => plan.kind === "mpzp")) return "covered";
	if (!options.hasParcel) return "unknown";
	return options.parcelStatus === "none" ? "outside" : "unknown";
}

/** Short badge for a plot that is not covered by any MPZP. */
export const MPZP_OUTSIDE_LABEL = "Poza MPZP";

export type MpzpTimeline = {
	/** The newest binding act, or the newest act when none is binding. */
	current: ListingPlan | null;
	/** Older/archived acts affecting the same plot, oldest first. */
	previous: ListingPlan[];
	/** Zone text of the newest and the previous act. */
	currentZone: string | null;
	previousZone: string | null;
	/** True when both zones are known and differ (a real designation change). */
	changed: boolean;
};

function planZone(plan: ListingPlan): string | null {
	return plan.zoneSymbol ?? plan.zoneLabel ?? null;
}

/**
 * Old vs new MPZP for one plot.
 *
 * A parcel can be covered by an older plan and a newer change at the same
 * time; both rows are kept in `listing_plan`. The timeline orders them by
 * validity so the popup can show "before" and "now" side by side.
 */
export function mpzpTimeline(plans: ListingPlan[]): MpzpTimeline {
	const mpzp = plans.filter((plan) => plan.kind === "mpzp");
	const sorted = [...mpzp].sort((a, b) =>
		(a.validFrom ?? "").localeCompare(b.validFrom ?? ""),
	);
	const current =
		[...sorted].reverse().find((plan) => plan.role === "binding") ??
		sorted.at(-1) ??
		null;
	const previous = current
		? sorted.filter((plan) => plan.id !== current.id)
		: [];
	const currentZone = current ? planZone(current) : null;
	const previousZone = previous.length
		? planZone(previous[previous.length - 1])
		: null;
	return {
		current,
		previous,
		currentZone,
		previousZone,
		changed: Boolean(
			currentZone && previousZone && currentZone !== previousZone,
		),
	};
}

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
	/** JSON text (or an already parsed object) from the `details` column. */
	details?: unknown;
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
		details: parsePlanDetails(row.details),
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

const numberFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 2,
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

export type BuildableTone = "yes" | "no" | "conditional" | "unknown";

export type BuildableSummary = {
	label: string;
	tone: BuildableTone;
	note: string | null;
};

function preferredMpzp(plans: ListingPlan[]): ListingPlan | null {
	return (
		plans.find((plan) => plan.kind === "mpzp" && plan.role === "binding") ??
		plans.find((plan) => plan.kind === "mpzp") ??
		null
	);
}

function preferredPog(plans: ListingPlan[]): ListingPlan | null {
	return (
		plans.find((plan) => plan.kind === "pog" && plan.role === "binding") ??
		plans.find((plan) => plan.kind === "pog") ??
		null
	);
}

function planZoneNote(plan: ListingPlan | null): string | null {
	if (!plan) return null;
	const zone = dominantPlanZone(plan.details);
	const symbol = plan.zoneSymbol ?? zone?.symbol ?? null;
	const label = plan.zoneLabel ?? null;
	if (symbol && label) return `Strefa ${symbol} — ${label}`;
	if (symbol) return `Strefa ${symbol}`;
	if (zone?.oznaczenie) return `Strefa ${zone.oznaczenie}`;
	return label;
}

/**
 * One-line answer to "can I build here?", derived only from what the registers
 * actually published.
 *
 * The MPZP wins over the POG when it classifies the zone; without a binding
 * MPZP the POG allows building only through a WZ decision in an OUZ. Anything
 * we cannot classify stays "brak danych" instead of guessing.
 */
export function buildableSummary(plans: ListingPlan[]): BuildableSummary {
	const mpzp = preferredMpzp(plans);
	const pog = preferredPog(plans);
	const mpzpCategory = mpzp?.details?.category ?? null;
	const pogCategory = pog?.details?.category ?? null;

	if (mpzpCategory === "building") {
		return {
			label: "Budowlana: tak",
			tone: "yes",
			note: planZoneNote(mpzp),
		};
	}
	if (mpzpCategory === "open") {
		return {
			label: "Budowlana: nie",
			tone: "no",
			note: planZoneNote(mpzp),
		};
	}
	if (!mpzp && pogCategory === "building") {
		return {
			label: "Budowlana: warunkowo (POG; wymaga WZ w OUZ)",
			tone: "conditional",
			note:
				pog?.details?.ouz === false
					? "Działka poza obszarem uzupełnienia zabudowy — decyzja WZ może być niedostępna."
					: "Plan ogólny dopuszcza zabudowę; wymagana decyzja o warunkach zabudowy w OUZ.",
		};
	}
	if (!mpzp && pogCategory === "open") {
		return {
			label: "Budowlana: nie (POG od 2027)",
			tone: "no",
			note: planZoneNote(pog),
		};
	}
	return { label: "Budowlana: brak danych", tone: "unknown", note: null };
}

export type PogZoneRow = {
	symbol: string | null;
	oznaczenie: string | null;
	containing: boolean;
	maxCoveragePct: string | null;
	maxIntensity: string | null;
	maxHeightM: string | null;
	minBioPct: string | null;
};

function formatPlanNumber(value: number | null): string | null {
	if (value === null || !Number.isFinite(value)) return null;
	return numberFormatter.format(value);
}

/** Display rows for the POG zone table; missing parameters stay `null`. */
export function pogZoneRows(
	details: ListingPlanDetails | null | undefined,
): PogZoneRow[] {
	return (details?.zones ?? []).map((zone) => ({
		symbol: zone.symbol,
		oznaczenie: zone.oznaczenie,
		containing: zone.containing,
		maxCoveragePct: formatBuildablePct(zone.maxCoveragePct),
		maxIntensity: formatPlanNumber(zone.maxIntensity),
		maxHeightM:
			zone.maxHeightM === null || !Number.isFinite(zone.maxHeightM)
				? null
				: `${numberFormatter.format(zone.maxHeightM)} m`,
		minBioPct: formatBuildablePct(zone.minBioPct),
	}));
}
