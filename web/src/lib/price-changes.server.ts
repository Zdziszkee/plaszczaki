/** Server-side queries for the offer change feed. */

import { and, desc, eq, gte, sql } from "drizzle-orm";
import { db } from "#/db";
import { listing, listingEvent, source } from "#/db/schema";
import type {
	ListingChangeItem,
	PriceChangeFilter,
	PriceChangeSummary,
	PriceChangesPageData,
} from "#/lib/price-changes-types";

const PAGE_SIZE = 60;
const DAY_MS = 24 * 60 * 60 * 1000;

export async function priceChangesPageData(
	filter: PriceChangeFilter,
	now: Date = new Date(),
): Promise<PriceChangesPageData> {
	const since = new Date(now.getTime() - filter.days * DAY_MS);

	const conditions = [gte(listingEvent.observedAt, since)];
	if (filter.kind !== "all") {
		conditions.push(eq(listingEvent.kind, filter.kind));
	}
	if (filter.source !== "all") {
		conditions.push(eq(listing.sourceId, filter.source));
	}

	const rows = await db
		.select({
			id: listingEvent.id,
			kind: listingEvent.kind,
			observedAt: listingEvent.observedAt,
			oldPricePln: listingEvent.oldPricePln,
			newPricePln: listingEvent.newPricePln,
			oldRentPln: listingEvent.oldRentPln,
			newRentPln: listingEvent.newRentPln,
			listingId: listing.id,
			title: listing.title,
			url: listing.url,
			city: listing.city,
			district: listing.district,
			street: listing.street,
			sourceId: listing.sourceId,
			sourceLabel: source.label,
			propertyType: listing.propertyType,
			offerType: listing.offerType,
			areaM2: listing.areaM2,
			landAreaM2: listing.landAreaM2,
			status: listing.status,
		})
		.from(listingEvent)
		.innerJoin(listing, eq(listing.id, listingEvent.listingId))
		.leftJoin(source, eq(source.id, listing.sourceId))
		.where(and(...conditions))
		.orderBy(desc(listingEvent.observedAt), desc(listingEvent.id))
		.limit(PAGE_SIZE + 1)
		.offset(filter.offset);

	const summaryRows = await db
		.select({ kind: listingEvent.kind, count: sql<number>`count(*)` })
		.from(listingEvent)
		.where(gte(listingEvent.observedAt, since))
		.groupBy(listingEvent.kind);

	const sourceRows = await db
		.select({ id: source.id, label: source.label })
		.from(source)
		.orderBy(source.label);

	const counts = new Map(
		summaryRows.map((row) => [row.kind, Number(row.count)]),
	);
	const summary: PriceChangeSummary = {
		drops: counts.get("price_down") ?? 0,
		increases: counts.get("price_up") ?? 0,
		gone: counts.get("gone") ?? 0,
		republished: counts.get("republished") ?? 0,
		appeared: counts.get("appeared") ?? 0,
		total: summaryRows.reduce((sum, row) => sum + Number(row.count), 0),
	};

	const items: ListingChangeItem[] = rows.slice(0, PAGE_SIZE).map((row) => ({
		...row,
		observedAt: row.observedAt.toISOString(),
	}));

	return {
		items,
		summary,
		sources: sourceRows,
		filter,
		hasMore: rows.length > PAGE_SIZE,
	};
}
