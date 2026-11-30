import {
	and,
	between,
	count,
	desc,
	eq,
	gte,
	isNotNull,
	type SQL,
	sql,
} from "drizzle-orm";
import { db } from "#/db";
import { listing, source, sourceCatalog } from "#/db/schema";
import { BUILDING_TYPE_LABELS, CONDITION_LABELS } from "#/lib/listing-labels";
import { publicSourceConditions } from "#/lib/queries/public-sources";
import {
	histogram,
	MIN_SAMPLE,
	medianRows,
	scalarCount,
	toNumber,
} from "./sql";
import type {
	AnalyticsPropertyType,
	AnalyticsSearch,
	OffersPayload,
} from "./types";

const OFFERS_FROM = sql`${listing} inner join ${sourceCatalog} on ${sourceCatalog.id} = ${listing.sourceId}`;

/** Plausible ranges per property type; rent uses much lower per-m² values. */
const SALE_GUARDRAILS: Record<
	AnalyticsPropertyType,
	{ price: [number, number]; area: [number, number] }
> = {
	flat: { price: [1000, 60_000], area: [10, 300] },
	house: { price: [1000, 40_000], area: [30, 1000] },
	plot: { price: [5, 20_000], area: [30, 100_000] },
	commercial: { price: [300, 30_000], area: [10, 5000] },
	garage: { price: [100, 30_000], area: [5, 100] },
};

const RENT_GUARDRAILS: Record<
	AnalyticsPropertyType,
	{ price: [number, number]; area: [number, number] }
> = {
	flat: { price: [10, 400], area: [10, 300] },
	house: { price: [5, 300], area: [30, 1000] },
	plot: { price: [0.1, 100], area: [30, 100_000] },
	commercial: { price: [5, 500], area: [10, 5000] },
	garage: { price: [5, 300], area: [5, 100] },
};

const HISTOGRAM_RANGES: Record<
	AnalyticsPropertyType,
	{ sale: [number, number]; rent: [number, number] }
> = {
	flat: { sale: [2000, 40_000], rent: [10, 300] },
	house: { sale: [1000, 25_000], rent: [5, 200] },
	plot: { sale: [5, 2000], rent: [0.1, 100] },
	commercial: { sale: [300, 25_000], rent: [5, 500] },
	garage: { sale: [100, 20_000], rent: [5, 300] },
};

const PLOT_BUCKETS: Record<string, string> = {
	"1": "< 500 m²",
	"2": "500–1000 m²",
	"3": "1000–5000 m²",
	"4": "≥ 5000 m²",
};

function isRentLike(filters: AnalyticsSearch): boolean {
	return filters.offerType === "rent" || filters.offerType === "lease";
}

function areaExpression(propertyType: AnalyticsPropertyType): SQL {
	return propertyType === "plot"
		? sql`coalesce(${listing.areaM2}, ${listing.landAreaM2})`
		: sql`${listing.areaM2}`;
}

function baseConditions(filters: AnalyticsSearch): SQL[] {
	const guardrail = isRentLike(filters)
		? RENT_GUARDRAILS[filters.propertyType]
		: SALE_GUARDRAILS[filters.propertyType];
	const area = areaExpression(filters.propertyType);
	const conditions: SQL[] = [
		eq(listing.offerType, filters.offerType),
		eq(listing.propertyType, filters.propertyType),
		isNotNull(listing.pricePerM2Pln),
		sql`${listing.pricePerM2Pln} between ${guardrail.price[0]} and ${guardrail.price[1]}`,
		sql`${area} between ${guardrail.area[0]} and ${guardrail.area[1]}`,
		...publicSourceConditions,
	];
	if (filters.city) conditions.push(eq(listing.city, filters.city));
	if (
		filters.rooms &&
		(filters.propertyType === "flat" || filters.propertyType === "house")
	) {
		conditions.push(
			filters.rooms === "5+"
				? gte(listing.rooms, 5)
				: eq(listing.rooms, Number(filters.rooms)),
		);
	}
	return conditions;
}

const ROOM_KEY = sql`case when ${listing.rooms} is null then '?' when ${listing.rooms} >= 5 then '5+' else cast(${listing.rooms} as text) end`;
const DECADE_KEY = sql`cast((${listing.buildYear} / 10) * 10 as text)`;
const BUILDING_KEY = sql`${listing.buildingType} || '·' || case when ${listing.elevator} then '1' else '0' end`;
const PLOT_BUCKET_KEY = sql`case
	when coalesce(${listing.areaM2}, ${listing.landAreaM2}) < 500 then '1'
	when coalesce(${listing.areaM2}, ${listing.landAreaM2}) < 1000 then '2'
	when coalesce(${listing.areaM2}, ${listing.landAreaM2}) < 5000 then '3'
	else '4'
end`;

export async function offersPayload(
	filters: AnalyticsSearch,
): Promise<OffersPayload> {
	const where = and(...baseConditions(filters)) as SQL;
	const cityListWhere = and(
		eq(listing.offerType, filters.offerType),
		eq(listing.propertyType, filters.propertyType),
		isNotNull(listing.city),
		isNotNull(listing.pricePerM2Pln),
		...publicSourceConditions,
	) as SQL;
	const supportsRooms =
		filters.propertyType === "flat" || filters.propertyType === "house";
	const supportsBuilding =
		filters.propertyType === "flat" || filters.propertyType === "house";
	const supportsCondition =
		supportsBuilding || filters.propertyType === "commercial";
	const area = areaExpression(filters.propertyType);
	const range = HISTOGRAM_RANGES[filters.propertyType];
	const [histogramMin, histogramMax] = isRentLike(filters)
		? range.rent
		: range.sale;
	const rentGuardrail = RENT_GUARDRAILS[filters.propertyType];

	const [
		total,
		cities,
		cityMedians,
		histogramPayload,
		scatterRows,
		byRooms,
		rentByRooms,
		plotBuckets,
		byCondition,
		byDecade,
		byBuilding,
		coverage,
	] = await Promise.all([
		scalarCount(OFFERS_FROM, where),
		db
			.select({ name: listing.city, total: count() })
			.from(listing)
			.innerJoin(sourceCatalog, eq(sourceCatalog.id, listing.sourceId))
			.where(cityListWhere)
			.groupBy(listing.city)
			.orderBy(desc(count()), listing.city)
			.limit(40),
		medianRows({
			key: sql`${listing.city}`,
			value: sql`${listing.pricePerM2Pln}`,
			from: OFFERS_FROM,
			where,
			minCount: MIN_SAMPLE.cityOffers,
			orderBy: sql`count desc`,
			limit: 15,
		}),
		histogram({
			value: sql`${listing.pricePerM2Pln}`,
			from: OFFERS_FROM,
			where,
			min: histogramMin,
			max: histogramMax,
			bins: 20,
		}),
		db.all(sql`
			select
				${area} as area,
				${listing.pricePerM2Pln} as price_per_m2,
				${listing.pricePln} as price
			from ${OFFERS_FROM}
			where ${where} and ${area} is not null
			order by random()
			limit 1500
		`),
		supportsRooms
			? medianRows({
					key: ROOM_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, isNotNull(listing.rooms)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
				})
			: Promise.resolve([]),
		supportsRooms
			? medianRows({
					key: ROOM_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(
						eq(listing.offerType, "rent"),
						eq(listing.propertyType, filters.propertyType),
						isNotNull(listing.pricePerM2Pln),
						sql`${listing.pricePerM2Pln} between ${rentGuardrail.price[0]} and ${rentGuardrail.price[1]}`,
						sql`${area} between ${rentGuardrail.area[0]} and ${rentGuardrail.area[1]}`,
						isNotNull(listing.rooms),
						...publicSourceConditions,
					) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
				})
			: Promise.resolve([]),
		filters.propertyType === "plot"
			? medianRows({
					key: PLOT_BUCKET_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
					label: (key) => PLOT_BUCKETS[key] ?? key,
				})
			: Promise.resolve([]),
		supportsCondition
			? medianRows({
					key: sql`${listing.condition}`,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, isNotNull(listing.condition)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`median desc`,
					limit: 8,
					label: (key) => CONDITION_LABELS[key] ?? key,
				})
			: Promise.resolve([]),
		supportsCondition
			? medianRows({
					key: DECADE_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, between(listing.buildYear, 1900, 2035)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
				})
			: Promise.resolve([]),
		supportsBuilding
			? medianRows({
					key: BUILDING_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, isNotNull(listing.buildingType)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`count desc`,
					limit: 12,
				})
			: Promise.resolve([]),
		db.all(sql`
			select
				${listing.sourceId} as id,
				count(*) as total,
				sum(case when ${listing.lat} is not null then 1 else 0 end) as geocoded,
				sum(case when ${listing.pricePerM2Pln} is not null then 1 else 0 end) as priced
			from ${OFFERS_FROM}
			where ${where}
			group by ${listing.sourceId}
			order by total desc
			limit 12
		`),
	]);

	const labels = new Map(
		(await db.select({ id: source.id, label: source.label }).from(source)).map(
			(row) => [row.id, row.label],
		),
	);

	return {
		generatedAt: new Date().toISOString(),
		propertyType: filters.propertyType,
		offerType: filters.offerType,
		prices: filters.prices,
		total,
		cities: cities.map((row) => ({
			name: row.name ?? "",
			count: toNumber(row.total),
		})),
		cityMedians,
		histogram: histogramPayload,
		scatter: (scatterRows as unknown as Record<string, unknown>[]).map(
			(row) => ({
				area: toNumber(row.area),
				pricePerM2: toNumber(row.price_per_m2),
				price: toNumber(row.price),
			}),
		),
		byRooms,
		rentByRooms,
		plotBuckets,
		byCondition,
		byDecade,
		byBuilding: byBuilding
			.map((row) => {
				const [label, elevator] = row.key.split("·");
				return {
					label: BUILDING_TYPE_LABELS[label] ?? label,
					elevator: elevator === "1",
					count: row.count,
					median: row.median,
				};
			})
			.sort((a, b) => b.count - a.count),
		coverage: (coverage as unknown as Record<string, unknown>[]).map((row) => {
			const id = String(row.id ?? "");
			return {
				id,
				label: labels.get(id) ?? id,
				count: toNumber(row.total),
				geocoded: toNumber(row.geocoded),
				priced: toNumber(row.priced),
			};
		}),
	};
}
