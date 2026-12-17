import { createFileRoute } from "@tanstack/react-router";
import { and, desc, eq, sql } from "drizzle-orm";
import { db, searchIndexEnabled } from "#/db";
import { listing, source, sourceCatalog } from "#/db/schema";
import {
	listingSearchConditions,
	listingSearchRank,
} from "#/lib/listing-filters";
import {
	type ListingSearchResult,
	listingSearchQuery,
} from "#/lib/listing-search";
import { parseLimit } from "#/lib/queries/params";
import { publicSourceConditions } from "#/lib/queries/public-sources";

export const Route = createFileRoute("/api/listings/search")({
	server: {
		handlers: {
			GET: async ({ request }) => {
				const search = new URL(request.url).searchParams;
				const parsed = listingSearchQuery(search.get("q"));
				const headers = { "Cache-Control": "no-store" };
				if (!parsed) {
					return Response.json({ query: "", results: [] }, { headers });
				}

				const limit = parseLimit(search, 8, 20);
				// FTS5 prefix match per folded token, same AND semantics as the
				// instr() scan it replaces.
				const match = parsed.tokens
					.map((token) => `"${token.replaceAll('"', '""')}"*`)
					.join(" AND ");
				const textCondition = searchIndexEnabled
					? sql`${listing.id} IN (SELECT rowid FROM listing_search WHERE listing_search MATCH ${match})`
					: and(...listingSearchConditions(parsed.tokens));
				const rows = await db
					.select({
						id: listing.id,
						title: listing.title,
						externalId: listing.externalId,
						sourceId: listing.sourceId,
						sourceLabel: source.label,
						city: listing.city,
						district: listing.district,
						street: listing.street,
						addressText: listing.addressText,
						parcelId: listing.parcelId,
						pricePln: listing.pricePln,
						propertyType: listing.propertyType,
						offerType: listing.offerType,
						lat: listing.lat,
						lng: listing.lng,
					})
					.from(listing)
					.innerJoin(source, eq(source.id, listing.sourceId))
					.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
					.where(and(textCondition, ...publicSourceConditions))
					.orderBy(
						listingSearchRank(parsed.text),
						desc(listing.lastSeenAt),
						desc(listing.id),
					)
					.limit(limit);

				const results: ListingSearchResult[] = rows;
				return Response.json({ query: parsed.text, results }, { headers });
			},
		},
	},
});
