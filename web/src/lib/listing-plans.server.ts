import { inArray } from "drizzle-orm";
import { db } from "#/db";
import { listingPlan } from "#/db/schema";
import {
	parsePlanDetails,
	sortListingPlans,
	toListingPlan,
} from "#/lib/listing-plans";
import type { ListingPlan } from "#/lib/listing-types";

/** SQLite binds a limited number of parameters, so load plans in chunks. */
const LISTING_ID_CHUNK = 400;

function isMissingPlanTable(error: unknown): boolean {
	return (
		error instanceof Error &&
		/no such table:\s*listing_plan/i.test(error.message)
	);
}

const planColumns = {
	id: listingPlan.id,
	listingId: listingPlan.listingId,
	planKey: listingPlan.planKey,
	kind: listingPlan.kind,
	role: listingPlan.role,
	status: listingPlan.status,
	zoneSymbol: listingPlan.zoneSymbol,
	zoneLabel: listingPlan.zoneLabel,
	buildablePct: listingPlan.buildablePct,
	method: listingPlan.method,
	confidence: listingPlan.confidence,
	source: listingPlan.source,
	sourceUrl: listingPlan.sourceUrl,
	validFrom: listingPlan.validFrom,
	validTo: listingPlan.validTo,
	observedAt: listingPlan.observedAt,
	details: listingPlan.details,
};

/** Load plans for many listings at once, grouped and ordered for display. */
export async function loadListingPlansByListing(
	listingIds: number[],
): Promise<Map<number, ListingPlan[]>> {
	const grouped = new Map<number, ListingPlan[]>();
	const uniqueIds = [...new Set(listingIds)];
	if (uniqueIds.length === 0) return grouped;

	for (let index = 0; index < uniqueIds.length; index += LISTING_ID_CHUNK) {
		const chunk = uniqueIds.slice(index, index + LISTING_ID_CHUNK);
		try {
			const rows = await db
				.select(planColumns)
				.from(listingPlan)
				.where(inArray(listingPlan.listingId, chunk));

			for (const row of rows) {
				const plans = grouped.get(row.listingId) ?? [];
				plans.push(
					toListingPlan({
						...row,
						// The column stores JSON text; parse it here so a bad value
						// degrades to "no details" instead of leaking a raw string.
						details: parsePlanDetails(row.details),
					}),
				);
				grouped.set(row.listingId, plans);
			}
		} catch (error) {
			// The scraper owns this table and may not have created it yet (or an
			// un-migrated dev DB). Plans are optional, so degrade to an empty list
			// instead of failing the whole listings response.
			if (isMissingPlanTable(error)) return grouped;
			throw error;
		}
	}

	for (const [listingId, plans] of grouped) {
		grouped.set(listingId, sortListingPlans(plans));
	}
	return grouped;
}

/** Load the plans of a single listing, ordered for display. */
export async function loadListingPlans(
	listingId: number,
): Promise<ListingPlan[]> {
	const plans = await loadListingPlansByListing([listingId]);
	return plans.get(listingId) ?? [];
}
