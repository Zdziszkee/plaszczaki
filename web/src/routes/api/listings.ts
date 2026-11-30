import { createFileRoute } from "@tanstack/react-router";
import { count, desc, eq } from "drizzle-orm";
import { db } from "#/db";
import { listing, source, sourceCatalog } from "#/db/schema";
import { parseBbox, parseListingFilters } from "#/lib/listing-filter-types";
import {
	buildListingConditions,
	combineConditions,
} from "#/lib/listing-filters";
import { sourceColor } from "#/lib/source-colors";

const publicSourceConditions = [
	eq(sourceCatalog.catalogPresent, true),
	eq(sourceCatalog.configEnabled, true),
	eq(sourceCatalog.catalogStatus, "implemented"),
];

function numberParam(value: string | null): number | undefined {
	if (!value) return undefined;
	const parsed = Number(value);
	return Number.isFinite(parsed) ? parsed : undefined;
}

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

				const requestedLimit = numberParam(search.get("limit")) ?? 2000;
				const limit = Math.min(Math.max(Math.trunc(requestedLimit), 1), 5000);

				const [totalRow] = await db
					.select({ total: count() })
					.from(listing)
					.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
					.where(where);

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
						buildingType: listing.buildingType,
						buildYear: listing.buildYear,
						heating: listing.heating,
						windowsType: listing.windowsType,
					})
					.from(listing)
					.innerJoin(source, eq(source.id, listing.sourceId))
					.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
					.where(where)
					.orderBy(desc(listing.lastSeenAt));

				const rows = returnAll ? await rowsQuery : await rowsQuery.limit(limit);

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
								buildingType: row.buildingType,
								buildYear: row.buildYear,
								heating: row.heating,
								windowsType: row.windowsType,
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
							total: totalRow?.total ?? 0,
							returned: visibleFeatures.length,
							limit: returnAll ? undefined : limit,
						},
					},
					{ headers: { "Cache-Control": "no-store" } },
				);
			},
		},
	},
});
