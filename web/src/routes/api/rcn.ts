import { createFileRoute } from "@tanstack/react-router";
import { and, between, count, desc, eq, gte, max, min, sql } from "drizzle-orm";
import { db } from "#/db";
import { rcnImport, rcnTransaction, rcnTransactionObject } from "#/db/schema";
import { hexClusterFeatures } from "#/lib/hex-aggregation";
import { parseBbox } from "#/lib/listing-filter-types";
import { numberParam } from "#/lib/queries/params";
import { RCN_ATTRIBUTION, RCN_GRID_DEGREES } from "#/lib/rcn-comparables";
import { monthsCutoff, parseRcnFilters } from "#/lib/rcn-filters";
import type { RcnFeatureCollection } from "#/lib/rcn-types";

export const Route = createFileRoute("/api/rcn")({
	server: {
		handlers: {
			GET: async ({ request }) => {
				const search = new URL(request.url).searchParams;
				const bbox = parseBbox(search);
				if (!bbox) {
					return Response.json(
						{ error: "minLat, maxLat, minLng and maxLng are required" },
						{ status: 400 },
					);
				}
				const filters = parseRcnFilters(search);
				const requestedPrecision = numberParam(search.get("precision"));
				const precision = Math.min(
					0.5,
					Math.max(0.002, requestedPrecision ?? 0.05),
				);
				const mode = requestedPrecision === undefined ? "points" : "clusters";
				const requestedLimit = numberParam(search.get("limit")) ?? 2000;
				const limit = Math.min(5000, Math.max(1, Math.trunc(requestedLimit)));

				// Grid-snapped cell bounds shared by both modes.
				const minLat =
					Math.floor(bbox.minLat / RCN_GRID_DEGREES + 1e-9) * RCN_GRID_DEGREES;
				const maxLat =
					Math.floor(bbox.maxLat / RCN_GRID_DEGREES + 1e-9) * RCN_GRID_DEGREES;
				const minLng =
					Math.floor(bbox.minLng / RCN_GRID_DEGREES + 1e-9) * RCN_GRID_DEGREES;
				const maxLng =
					Math.floor(bbox.maxLng / RCN_GRID_DEGREES + 1e-9) * RCN_GRID_DEGREES;
				const cutoff = monthsCutoff(filters.months);
				const objectConditions = [
					between(rcnTransactionObject.geoCellLat, minLat, maxLat),
					between(rcnTransactionObject.geoCellLng, minLng, maxLng),
				];
				if (filters.kind !== "all") {
					objectConditions.push(
						eq(rcnTransactionObject.objectKind, filters.kind),
					);
				}
				const transactionConditions = [
					gte(rcnTransaction.documentDate, cutoff),
				];
				if (filters.market !== "all") {
					transactionConditions.push(eq(rcnTransaction.market, filters.market));
				}

				const [freshness] = await db
					.select({ importedAt: max(rcnImport.finishedAt) })
					.from(rcnImport)
					.where(eq(rcnImport.status, "ok"));

				// An exact total walks millions of joined rows (seconds to
				// minutes at country zoom) and no view displays it, so it is
				// only computed on request.
				let total: number | null = null;
				if (search.get("count") === "1") {
					const [totalRow] = await db
						.select({ total: count() })
						.from(rcnTransactionObject)
						.innerJoin(
							rcnTransaction,
							eq(rcnTransaction.id, rcnTransactionObject.transactionId),
						)
						.where(and(...objectConditions, ...transactionConditions));
					total = totalRow?.total ?? 0;
				}

				if (mode === "clusters") {
					const finePrecision = precision / 4;
					const latBin = sql<number>`floor(${rcnTransactionObject.lat} / ${finePrecision}) * ${finePrecision}`;
					const lngBin = sql<number>`floor(${rcnTransactionObject.lng} / ${finePrecision}) * ${finePrecision}`;
					const rows = await db
						.select({
							lat: sql<number>`avg(${rcnTransactionObject.lat})`.mapWith(
								Number,
							),
							lng: sql<number>`avg(${rcnTransactionObject.lng})`.mapWith(
								Number,
							),
							cellCount: count(),
							minPrice: min(rcnTransactionObject.comparablePricePln),
							maxPrice: max(rcnTransactionObject.comparablePricePln),
						})
						.from(rcnTransactionObject)
						.innerJoin(
							rcnTransaction,
							eq(rcnTransaction.id, rcnTransactionObject.transactionId),
						)
						.where(and(...objectConditions, ...transactionConditions))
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
					const payload: RcnFeatureCollection = {
						type: "FeatureCollection",
						features: aggregates,
						meta: {
							mode: "clusters",
							total: total ?? aggregates.length,
							returned: aggregates.length,
							limit,
							precision,
							aggregation: "hex",
							importedAt: freshness?.importedAt?.toISOString() ?? null,
							attribution: RCN_ATTRIBUTION,
						},
					};
					return Response.json(payload, {
						headers: { "Cache-Control": "public, max-age=60" },
					});
				}

				// Transaction-first join order: the date index drives the scan,
				// so the newest matching objects are found without sorting the
				// whole bounding box (23 s -> 8 ms at country zoom).
				const rows = await db
					.select({
						id: rcnTransactionObject.id,
						transactionId: rcnTransaction.id,
						objectKind: rcnTransactionObject.objectKind,
						lat: rcnTransactionObject.lat,
						lng: rcnTransactionObject.lng,
						pricePln: rcnTransactionObject.comparablePricePln,
						areaM2: rcnTransactionObject.comparableAreaM2,
						pricePerM2Pln: rcnTransactionObject.pricePerM2Pln,
						documentDate: rcnTransaction.documentDate,
						market: rcnTransaction.market,
						transactionType: rcnTransaction.transactionType,
						addressText: rcnTransactionObject.addressText,
						city: rcnTransactionObject.city,
						rooms: rcnTransactionObject.rooms,
						floor: rcnTransactionObject.floor,
					})
					.from(rcnTransaction)
					.crossJoin(rcnTransactionObject)
					.where(
						and(
							eq(rcnTransactionObject.transactionId, rcnTransaction.id),
							...objectConditions,
							...transactionConditions,
						),
					)
					.orderBy(
						desc(rcnTransaction.documentDate),
						desc(rcnTransactionObject.id),
					)
					.limit(limit);
				const payload: RcnFeatureCollection = {
					type: "FeatureCollection",
					features: rows.flatMap((row) =>
						row.lat === null || row.lng === null
							? []
							: [
									{
										type: "Feature" as const,
										geometry: {
											type: "Point" as const,
											coordinates: [row.lng, row.lat] as [number, number],
										},
										properties: {
											id: row.id,
											transactionId: row.transactionId,
											objectKind: row.objectKind,
											pricePln: row.pricePln,
											areaM2: row.areaM2,
											pricePerM2Pln: row.pricePerM2Pln,
											documentDate: row.documentDate,
											market: row.market,
											transactionType: row.transactionType,
											addressText: row.addressText,
											city: row.city,
											rooms: row.rooms,
											floor: row.floor,
										},
									},
								],
					),
					meta: {
						mode: "points",
						total: total ?? rows.length,
						returned: rows.length,
						limit,
						importedAt: freshness?.importedAt?.toISOString() ?? null,
						attribution: RCN_ATTRIBUTION,
					},
				};
				return Response.json(payload, {
					headers: { "Cache-Control": "public, max-age=60" },
				});
			},
		},
	},
});
