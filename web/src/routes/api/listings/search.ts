import { createFileRoute } from "@tanstack/react-router";
import { and, desc, eq } from "drizzle-orm";
import { db } from "#/db";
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
					.where(
						and(
							...listingSearchConditions(parsed.tokens),
							...publicSourceConditions,
						),
					)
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
