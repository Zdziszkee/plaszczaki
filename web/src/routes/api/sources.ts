import { createFileRoute } from "@tanstack/react-router";
import { and, count, eq, max } from "drizzle-orm";
import { db } from "#/db";
import { listing, source, sourceCatalog } from "#/db/schema";
import { publicSourceConditions } from "#/lib/queries/public-sources";
import { sourceColor } from "#/lib/source-colors";

export const Route = createFileRoute("/api/sources")({
	server: {
		handlers: {
			GET: async () => {
				const rows = await db
					.select({
						id: source.id,
						label: source.label,
						homepageUrl: source.homepageUrl,
						adapter: source.adapter,
						enabled: sourceCatalog.configEnabled,
						listings: count(listing.id),
						lastSeenAt: max(listing.lastSeenAt),
					})
					.from(source)
					.innerJoin(sourceCatalog, eq(sourceCatalog.id, source.id))
					.leftJoin(listing, eq(listing.sourceId, source.id))
					.where(and(...publicSourceConditions))
					.groupBy(source.id)
					.orderBy(source.label);

				return Response.json(
					{
						sources: rows.map((row) => ({
							...row,
							color: sourceColor(row.id),
						})),
					},
					{ headers: { "Cache-Control": "no-store" } },
				);
			},
		},
	},
});
