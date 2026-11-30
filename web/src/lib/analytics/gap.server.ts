import { and, between, eq, isNotNull, type SQL, sql } from "drizzle-orm";
import { analyticsRcnPoint, listing, sourceCatalog } from "#/db/schema";
import { publicSourceConditions } from "#/lib/queries/public-sources";
import { cpiSnapshot } from "./cpi.server";
import { ensureRcnRollup } from "./rollup.server";
import {
	foldCity,
	GUARDRAILS,
	MIN_SAMPLE,
	medianRows,
	monthsCutoffIso,
} from "./sql";
import type { AnalyticsSearch, GapPayload, GapRow } from "./types";

const OFFERS_FROM = sql`${listing} inner join ${sourceCatalog} on ${sourceCatalog.id} = ${listing.sourceId}`;
const RCN_FROM = sql`${analyticsRcnPoint}`;

/**
 * Offer-vs-transaction gap by city. Both sides must clear a sample minimum and
 * are joined on a diacritic-folded city key, because RCN stores names in
 * inconsistent case ("KRAKÓW", "KOśCIELISKO").
 */
export async function gapPayload(
	filters: AnalyticsSearch,
): Promise<GapPayload> {
	await ensureRcnRollup();
	const snapshot = await cpiSnapshot();
	const realRcnValue =
		filters.prices === "real" && snapshot.latestLevel !== null
			? sql`${analyticsRcnPoint.pricePerM2Pln} * ${snapshot.latestLevel} / case when ${analyticsRcnPoint.cpiIndex} > 1 then ${analyticsRcnPoint.cpiIndex} else ${snapshot.latestLevel} end`
			: sql`${analyticsRcnPoint.pricePerM2Pln}`;

	const offerWhere = and(
		eq(listing.offerType, "sale"),
		eq(listing.propertyType, "flat"),
		isNotNull(listing.city),
		isNotNull(listing.pricePerM2Pln),
		between(
			listing.pricePerM2Pln,
			GUARDRAILS.flat.pricePerM2[0],
			GUARDRAILS.flat.pricePerM2[1],
		),
		between(listing.areaM2, GUARDRAILS.flat.area[0], GUARDRAILS.flat.area[1]),
		...publicSourceConditions,
	) as SQL;

	const rcnWhere = and(
		eq(analyticsRcnPoint.objectKind, "flat"),
		eq(analyticsRcnPoint.market, "secondary"),
		isNotNull(analyticsRcnPoint.city),
		isNotNull(analyticsRcnPoint.pricePerM2Pln),
		sql`trim(${analyticsRcnPoint.city}) <> ''`,
		sql`${analyticsRcnPoint.documentDate} >= ${monthsCutoffIso(12)}`,
	) as SQL;

	const [offers, rcn] = await Promise.all([
		medianRows({
			key: sql`${listing.city}`,
			value: sql`${listing.pricePerM2Pln}`,
			from: OFFERS_FROM,
			where: offerWhere,
			minCount: MIN_SAMPLE.group,
			orderBy: sql`count desc`,
			limit: 60,
		}),
		medianRows({
			key: sql`${analyticsRcnPoint.city}`,
			value: realRcnValue,
			from: RCN_FROM,
			where: rcnWhere,
			minCount: MIN_SAMPLE.cityRcn,
			orderBy: sql`count desc`,
			limit: 60,
		}),
	]);

	const rcnByKey = new Map<string, { median: number; count: number }>();
	for (const row of rcn) {
		const key = foldCity(row.key);
		if (!key) continue;
		const existing = rcnByKey.get(key);
		if (!existing || row.count > existing.count) {
			rcnByKey.set(key, { median: row.median, count: row.count });
		}
	}

	const rows: GapRow[] = [];
	for (const offer of offers) {
		const key = foldCity(offer.key);
		const transaction = rcnByKey.get(key);
		if (!transaction || transaction.median <= 0) continue;
		rows.push({
			city: offer.key,
			offerCount: offer.count,
			offerMedian: offer.median,
			rcnCount: transaction.count,
			rcnMedian: transaction.median,
			gapPct:
				Math.round(
					((offer.median - transaction.median) / transaction.median) * 1000,
				) / 10,
		});
	}

	rows.sort((a, b) => b.offerCount - a.offerCount);
	return {
		generatedAt: new Date().toISOString(),
		months: 12,
		rows: rows.slice(0, 15),
	};
}
