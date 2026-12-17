import { createFileRoute } from "@tanstack/react-router";
import { count, desc, eq } from "drizzle-orm";
import { db } from "#/db";
import { listing, source, sourceCatalog } from "#/db/schema";
import { parseBbox, parseListingFilters } from "#/lib/listing-filter-types";
import {
	buildListingConditions,
	combineConditions,
} from "#/lib/listing-filters";
import { listingPlanSummary } from "#/lib/listing-plans";
import { loadListingPlansByListing } from "#/lib/listing-plans.server";
import { parseLimit } from "#/lib/queries/params";
import { publicSourceConditions } from "#/lib/queries/public-sources";
import { searchCacheKey, TtlCache } from "#/lib/query-cache";
import { sourceColor } from "#/lib/source-colors";

// The total is a full aggregate over 100k+ rows (~330 ms); it only changes
// when filters or the viewport change, so identical requests reuse it.
const countCache = new TtlCache<number>(30_000, 500);

export const Route = createFileRoute("/api/listings")({
	server: {
		handlers: {
			GET: async ({ request }) => {
				const search = new URL(request.url).searchParams;
				const filters = parseListingFilters(search);
				const bbox = parseBbox(search);
				const returnAll = search.get("all") === "true";
				if (returnAll && !bbox) {
					return Response.json(
						{ error: "all=true requires a viewport bounding box" },
						{ status: 400, headers: { "Cache-Control": "no-store" } },
					);
				}
				const conditions = [
					...buildListingConditions(filters, bbox),
					...publicSourceConditions,
				];
				const where = combineConditions(conditions);

				const limit = parseLimit(search);

				const total = await countCache.wrap(
					searchCacheKey(search, ["limit"]),
					async () => {
						const [totalRow] = await db
							.select({ total: count() })
							.from(listing)
							.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
							.where(where);
						return totalRow?.total ?? 0;
					},
				);

				const rowsQuery = db
					.select({
						id: listing.id,
						sourceId: listing.sourceId,
						sourceLabel: source.label,
						externalId: listing.externalId,
						url: listing.url,
						title: listing.title,
						offerType: listing.offerType,
						propertyType: listing.propertyType,
						pricePln: listing.pricePln,
						priceKind: listing.priceKind,
						pricePerM2Pln: listing.pricePerM2Pln,
						areaM2: listing.areaM2,
						landAreaM2: listing.landAreaM2,
						rooms: listing.rooms,
						floor: listing.floor,
						floorLabel: listing.floorLabel,
						city: listing.city,
						district: listing.district,
						street: listing.street,
						addressText: listing.addressText,
						voivodeship: listing.voivodeship,
						market: listing.market,
						sellerType: listing.sellerType,
						condition: listing.condition,
						ownership: listing.ownership,
						parking: listing.parking,
						balcony: listing.balcony,
						terrace: listing.terrace,
						lat: listing.lat,
						lng: listing.lng,
						geoSource: listing.geoSource,
						images: listing.images,
						publishedAt: listing.publishedAt,
						firstSeenAt: listing.firstSeenAt,
						facts: listing.facts,
						plotBuildability: listing.plotBuildability,
						buildingType: listing.buildingType,
						buildYear: listing.buildYear,
						heating: listing.heating,
						windowsType: listing.windowsType,
						parcelId: listing.parcelId,
						parcelLandUse: listing.parcelLandUse,
						parcelLandCategory: listing.parcelLandCategory,
						parcelMpzpStatus: listing.parcelMpzpStatus,
						parcelMpzpRef: listing.parcelMpzpRef,
						parcelMpzpChangedAt: listing.parcelMpzpChangedAt,
						parcelPogStatus: listing.parcelPogStatus,
						parcelPogRef: listing.parcelPogRef,
						parcelPogChangedAt: listing.parcelPogChangedAt,
						parcelCheckedAt: listing.parcelCheckedAt,
						parcelSourceUpdatedAt: listing.parcelSourceUpdatedAt,
						parcelFacts: listing.parcelFacts,
					})
					.from(listing)
					.innerJoin(source, eq(source.id, listing.sourceId))
					.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
					.where(where)
					.orderBy(desc(listing.lastSeenAt));

				const rows = returnAll ? await rowsQuery : await rowsQuery.limit(limit);

				// Plans are only meaningful for plots; skip the lookup otherwise.
				const plansByListing = await loadListingPlansByListing(
					rows
						.filter((row) => row.propertyType === "plot")
						.map((row) => row.id),
				);

				const features = rows.flatMap((row) => {
					if (row.lat === null || row.lng === null) return [];
					return [
						{
							type: "Feature" as const,
							geometry: {
								type: "Point" as const,
								coordinates: [row.lng, row.lat],
							},
							properties: {
								id: row.id,
								source: row.sourceId,
								sourceLabel: row.sourceLabel,
								color: sourceColor(row.sourceId),
								externalId: row.externalId,
								url: row.url,
								title: row.title,
								offerType: row.offerType,
								propertyType: row.propertyType,
								pricePln: row.pricePln,
								priceKind: row.priceKind,
								pricePerM2Pln: row.pricePerM2Pln,
								areaM2: row.areaM2,
								landAreaM2: row.landAreaM2,
								rooms: row.rooms,
								floor: row.floor,
								floorLabel: row.floorLabel,
								city: row.city,
								district: row.district,
								street: row.street,
								addressText: row.addressText,
								voivodeship: row.voivodeship,
								market: row.market,
								sellerType: row.sellerType,
								condition: row.condition,
								ownership: row.ownership,
								parking: row.parking,
								balcony: row.balcony,
								terrace: row.terrace,
								geoSource: row.geoSource,
								image: row.images?.[0] ?? null,
								publishedAt:
									row.publishedAt?.getTime() ?? row.firstSeenAt.getTime(),
								facts: row.facts,
								plotBuildability: row.plotBuildability,
								buildingType: row.buildingType,
								buildYear: row.buildYear,
								heating: row.heating,
								windowsType: row.windowsType,
								parcelId: row.parcelId,
								parcelLandUse: row.parcelLandUse,
								parcelLandCategory: row.parcelLandCategory,
								parcelMpzpStatus: row.parcelMpzpStatus,
								parcelMpzpRef: row.parcelMpzpRef,
								parcelMpzpChangedAt: row.parcelMpzpChangedAt?.getTime() ?? null,
								parcelPogStatus: row.parcelPogStatus,
								parcelPogRef: row.parcelPogRef,
								parcelPogChangedAt: row.parcelPogChangedAt?.getTime() ?? null,
								parcelCheckedAt: row.parcelCheckedAt?.getTime() ?? null,
								parcelSourceUpdatedAt:
									row.parcelSourceUpdatedAt?.getTime() ?? null,
								parcelFacts: row.parcelFacts,
								...(row.propertyType === "plot"
									? listingPlanSummary(plansByListing.get(row.id) ?? [])
									: {}),
							},
						},
					];
				});

				const visibleFeatures = returnAll ? features : features.slice(0, limit);

				return Response.json(
					{
						type: "FeatureCollection",
						features: visibleFeatures,
						meta: {
							mode: "points",
							total,
							returned: visibleFeatures.length,
							limit: returnAll ? undefined : limit,
						},
					},
					{ headers: { "Cache-Control": "private, max-age=10" } },
				);
			},
		},
	},
});
