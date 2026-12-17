import { createFileRoute } from "@tanstack/react-router";
import { count, eq, max, min, sql } from "drizzle-orm";
import { db } from "#/db";
import { listing, sourceCatalog } from "#/db/schema";
import { hexClusterFeatures } from "#/lib/hex-aggregation";
import { parseBbox, parseListingFilters } from "#/lib/listing-filter-types";
import {
	buildListingConditions,
	combineConditions,
} from "#/lib/listing-filters";
import { numberParam, parseLimit } from "#/lib/queries/params";
import { publicSourceConditions } from "#/lib/queries/public-sources";
import { searchCacheKey, TtlCache } from "#/lib/query-cache";

const DEFAULT_PRECISION = 0.25;
const MIN_PRECISION = 0.002;
const MAX_PRECISION = 1.0;

async function computeClusters(search: URLSearchParams) {
	const bbox = parseBbox(search);
	if (!bbox) throw new Error("bbox required");
	const filters = parseListingFilters(search);
	const conditions = [
		...buildListingConditions(filters, bbox),
		...publicSourceConditions,
	];
	const where = combineConditions(conditions);

	const requestedPrecision =
		numberParam(search.get("precision")) ?? DEFAULT_PRECISION;
	const precision = Math.min(
		MAX_PRECISION,
		Math.max(MIN_PRECISION, requestedPrecision),
	);

	const limit = parseLimit(search);

	// Reduce raw rows in SQLite before assigning hexagons in JS.
	// Fine bins at one quarter of the requested precision keep
	// centroids accurate without returning every raw point.
	const finePrecision = precision / 4;
	const latBin = sql<number>`floor(${listing.lat} / ${finePrecision}) * ${finePrecision}`;
	const lngBin = sql<number>`floor(${listing.lng} / ${finePrecision}) * ${finePrecision}`;

	const [totalRow] = await db
		.select({ total: count() })
		.from(listing)
		.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
		.where(where);

	const rows = await db
		.select({
			lat: sql<number>`avg(${listing.lat})`.mapWith(Number),
			lng: sql<number>`avg(${listing.lng})`.mapWith(Number),
			cellCount: count(),
			minPrice: min(listing.pricePln),
			maxPrice: max(listing.pricePln),
		})
		.from(listing)
		.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
		.where(where)
		.groupBy(latBin, lngBin);

	const aggregates = hexClusterFeatures(
		rows.flatMap((row) =>
			row.lat === null || row.lng === null
				? []
				: [
						{
							lat: row.lat,
							lng: row.lng,
							count: row.cellCount,
							minPrice: row.minPrice,
							maxPrice: row.maxPrice,
						},
					],
		),
		precision,
		limit,
	);

	return {
		type: "FeatureCollection" as const,
		features: aggregates,
		meta: {
			mode: "clusters" as const,
			total: totalRow?.total ?? 0,
			returned: aggregates.length,
			limit,
			precision,
			aggregation: "hex" as const,
		},
	};
}

// Panning refetches the same viewport repeatedly (the same URL was observed
// twice within a second), so short-lived reuse removes most of the DB work.
const clustersCache = new TtlCache<Awaited<ReturnType<typeof computeClusters>>>(
	30_000,
	100,
);

export const Route = createFileRoute("/api/listings/clusters")({
	server: {
		handlers: {
			GET: async ({ request }) => {
				const search = new URL(request.url).searchParams;
				if (!parseBbox(search)) {
					return Response.json(
						{ error: "minLat, maxLat, minLng and maxLng are required" },
						{ status: 400, headers: { "Cache-Control": "no-store" } },
					);
				}
				const payload = await clustersCache.wrap(searchCacheKey(search), () =>
					computeClusters(search),
				);
				return Response.json(payload, {
					headers: { "Cache-Control": "public, max-age=30" },
				});
			},
		},
	},
});
