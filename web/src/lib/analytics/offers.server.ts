import {
	and,
	between,
	eq,
	gte,
	isNotNull,
	type SQL,
	type SQLWrapper,
	sql,
} from "drizzle-orm";
import { db } from "#/db";
import { listing, source, sourceCatalog } from "#/db/schema";
import { effectiveMarketExpression } from "#/lib/listing-filters";
import { CONDITION_LABELS } from "#/lib/listing-labels";
import { publicSourceConditions } from "#/lib/queries/public-sources";
import { TtlCache } from "#/lib/query-cache";
import { createRepresentatives, dropRepresentatives } from "./offers-dedupe";
import {
	foldCity,
	foldedCity,
	histogram,
	MIN_SAMPLE,
	medianRows,
	monthsCutoffIso,
	scalarCount,
	toNumber,
} from "./sql";
import type {
	AnalyticsPropertyType,
	AnalyticsSearch,
	OffersPayload,
} from "./types";

/**
 * Raw source rows, one per listing. Kept for the source-coverage card, which
 * measures what each source provides (volume, geocoding, prices): folding
 * cross-posts would credit a syndicated offer to one source only and understate
 * the others, turning a data-quality metric into a deduplication artifact.
 */
const RAW_OFFERS_FROM = sql`${listing} inner join ${sourceCatalog} on ${sourceCatalog.id} = ${listing.sourceId}`;

const CITY_KEY = foldedCity(listing.city);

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

/** Inclusive published_at bounds worth trusting; outside them first_seen_at wins. */
const PUBLISHED_AT_MIN_MS = Date.UTC(2000, 0, 1);
const PUBLISHED_AT_FUTURE_SKEW_MS = 32 * 24 * 60 * 60 * 1000;

/**
 * Timestamp a listing belongs to for time windows. published_at is the offer's
 * real publication date (back to 2017), but it can be missing (about a fifth
 * of rows; first_seen_at is then only days old because scraping started
 * recently) or, defensively, corrupted. Trust published_at only inside
 * [2000-01-01, now + 32 days] and fall back to first_seen_at otherwise, so a
 * missing/garbage publication date never silently drops the row from recent
 * windows or admits it into every window.
 */
function effectiveListingTimeSql(nowMs: number): SQL {
	const maxMs = nowMs + PUBLISHED_AT_FUTURE_SKEW_MS;
	return sql`case when ${listing.publishedAt} >= ${PUBLISHED_AT_MIN_MS} and ${listing.publishedAt} <= ${maxMs} then ${listing.publishedAt} else ${listing.firstSeenAt} end`;
}

/**
 * Composite `year·elevator` key (year + '·' + 1/0/?). The year is the
 * publication year from the same effective-time CASE above, extracted with
 * strftime on the epoch-ms value (converted to epoch seconds for SQLite's
 * 'unixepoch' modifier).
 */
function yearElevatorKey(nowMs: number): SQL {
	return sql`strftime('%Y', (${effectiveListingTimeSql(nowMs)}) / 1000, 'unixepoch') || '·' || case when ${listing.elevator} is null then '?' when ${listing.elevator} then '1' else '0' end`;
}

/**
 * Time window for the effective publication timestamp. A calendar year
 * ([Jan 1, next Jan 1), i.e. exactly the year's 12 months) takes precedence
 * over the rolling `months` lookback and ignores it. Without a year, months
 * 0 ("Max") adds no condition, keeping the unscoped payload byte-identical
 * to the pre-window behavior. monthsCutoffIso is day-granular, so convert
 * its YYYY-MM-DD to epoch ms to compare against the timestamp_ms columns.
 */
function timeWindowCondition(filters: AnalyticsSearch, nowMs: number): SQL[] {
	if (filters.year) {
		const startMs = Date.UTC(filters.year, 0, 1);
		const endMs = Date.UTC(filters.year + 1, 0, 1);
		return [
			sql`${effectiveListingTimeSql(nowMs)} >= ${startMs}`,
			sql`${effectiveListingTimeSql(nowMs)} < ${endMs}`,
		];
	}
	if (!filters.months) return [];
	const cutoffMs = Date.parse(
		`${monthsCutoffIso(filters.months)}T00:00:00.000Z`,
	);
	return [sql`${effectiveListingTimeSql(nowMs)} >= ${cutoffMs}`];
}

function baseConditions(
	filters: AnalyticsSearch,
	nowMs: number = Date.now(),
): SQL[] {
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
	if (filters.city) {
		conditions.push(sql`${CITY_KEY} = ${foldCity(filters.city)}`);
	}
	if (filters.market) {
		conditions.push(sql`${effectiveMarketExpression()} = ${filters.market}`);
	}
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
	conditions.push(...timeWindowCondition(filters, nowMs));
	return conditions;
}

/** Group aliases under one display label so a category is not split in two. */
function canonicalLabelKey(
	column: SQLWrapper,
	labels: Record<string, string>,
): SQL {
	let expression = sql`case`;
	for (const [raw, label] of Object.entries(labels)) {
		expression = sql`${expression} when ${column} = ${raw} then ${label}`;
	}
	return sql`${expression} else ${column} end`;
}

const ROOM_KEY = sql`case when ${listing.rooms} is null then '?' when ${listing.rooms} >= 5 then '5+' else cast(${listing.rooms} as text) end`;
const DECADE_KEY = sql`cast((${listing.buildYear} / 10) * 10 as text)`;
const CONDITION_KEY = canonicalLabelKey(listing.condition, CONDITION_LABELS);
const PLOT_BUCKET_KEY = sql`case
	when coalesce(${listing.areaM2}, ${listing.landAreaM2}) < 500 then '1'
	when coalesce(${listing.areaM2}, ${listing.landAreaM2}) < 1000 then '2'
	when coalesce(${listing.areaM2}, ${listing.landAreaM2}) < 5000 then '3'
	else '4'
end`;

// Analytics payloads take seconds to build over the full database and only
// change when the scraper writes, so identical filter sets are reused briefly.
const payloadCache = new TtlCache<OffersPayload>(60_000, 20);

export async function offersPayload(
	filters: AnalyticsSearch,
): Promise<OffersPayload> {
	return payloadCache.wrap(JSON.stringify(filters), () =>
		computeOffersPayload(filters),
	);
}

async function computeOffersPayload(
	filters: AnalyticsSearch,
): Promise<OffersPayload> {
	const representatives = await createRepresentatives();
	try {
		return await offersPayloadDeduped(filters, representatives);
	} finally {
		await dropRepresentatives(representatives);
	}
}

async function offersPayloadDeduped(
	filters: AnalyticsSearch,
	representatives: string,
): Promise<OffersPayload> {
	/** Deduplicated rows for every market aggregate: one representative per key. */
	const OFFERS_FROM = sql`${listing} inner join ${sql.identifier(representatives)} as reps on reps.id = ${listing.id} inner join ${sourceCatalog} on ${sourceCatalog.id} = ${listing.sourceId}`;
	const nowMs = Date.now();
	const where = and(...baseConditions(filters, nowMs)) as SQL;
	// Year picker source: the same offer/property/city/market filters but with
	// the time window removed, so selecting a year does not collapse the list
	// to that one year (the UI could never switch back otherwise).
	const yearsWhere = and(
		...baseConditions({ ...filters, year: undefined, months: 0 }, nowMs),
	) as SQL;
	const cityListWhere = and(
		...baseConditions({ ...filters, city: undefined, rooms: undefined }, nowMs),
		isNotNull(listing.city),
		sql`${CITY_KEY} <> ''`,
	) as SQL;
	// Coverage deliberately honors the same months window as the market
	// aggregates, so per-source volumes describe the selected period rather
	// than all history. It keeps counting raw (non-deduplicated) rows via
	// RAW_OFFERS_FROM: folding cross-posts would understate syndicated sources.
	const coverageWhere = and(
		eq(listing.offerType, filters.offerType),
		eq(listing.propertyType, filters.propertyType),
		...(filters.city ? [sql`${CITY_KEY} = ${foldCity(filters.city)}`] : []),
		...(filters.market
			? [sql`${effectiveMarketExpression()} = ${filters.market}`]
			: []),
		...publicSourceConditions,
		...timeWindowCondition(filters, nowMs),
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

	const [
		total,
		yearsRows,
		cityRows,
		cityMedians,
		histogramPayload,
		scatterRows,
		byRooms,
		byRoomsTotal,
		rentByRooms,
		plotBuckets,
		byPlotBuildability,
		byLandCategory,
		byCondition,
		byDecade,
		byYearElevator,
		coverage,
	] = await Promise.all([
		scalarCount(OFFERS_FROM, where),
		db.all(sql`
			select distinct
				cast(strftime('%Y', (${effectiveListingTimeSql(nowMs)}) / 1000, 'unixepoch') as integer) as year
			from ${OFFERS_FROM}
			where ${yearsWhere}
			order by year desc
		`),
		db.all(sql`
			select key, label, total from (
				select key, label,
					sum(total) over (partition by key) as total,
					row_number() over (partition by key order by total desc, label) as rn
				from (
					select ${CITY_KEY} as key, ${listing.city} as label, count(*) as total
					from ${OFFERS_FROM}
					where ${cityListWhere}
					group by key, label
				)
			)
			where rn = 1
			order by total desc, label asc
			limit 40
		`),
		medianRows({
			key: CITY_KEY,
			value: sql`${listing.pricePerM2Pln}`,
			from: OFFERS_FROM,
			where: and(where, isNotNull(listing.city), sql`${CITY_KEY} <> ''`) as SQL,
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
			order by ((${listing.id} * 1103515245 + 12345) % 2147483647)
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
					value: sql`${listing.pricePln}`,
					from: OFFERS_FROM,
					where: and(
						where,
						isNotNull(listing.rooms),
						isNotNull(listing.pricePln),
					) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
				})
			: Promise.resolve([]),
		supportsRooms
			? medianRows({
					key: ROOM_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					// The rent comparison card: always the rent market, but under
					// the same property/city/market/rooms/time filters as every
					// other aggregate, so it cannot silently ignore one of them.
					where: and(
						...baseConditions({ ...filters, offerType: "rent" }, nowMs),
						isNotNull(listing.rooms),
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
		filters.propertyType === "plot"
			? medianRows({
					key: sql`${listing.plotBuildability}`,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, isNotNull(listing.plotBuildability)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`median desc`,
				})
			: Promise.resolve([]),
		filters.propertyType === "plot"
			? medianRows({
					key: sql`${listing.parcelLandCategory}`,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, isNotNull(listing.parcelLandCategory)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`median desc`,
				})
			: Promise.resolve([]),
		supportsCondition
			? medianRows({
					key: CONDITION_KEY,
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where: and(where, isNotNull(listing.condition)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`median desc`,
					limit: 8,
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
					key: yearElevatorKey(nowMs),
					value: sql`${listing.pricePerM2Pln}`,
					from: OFFERS_FROM,
					where,
					// MIN_SAMPLE.group is 20: thin year×elevator cells are dropped.
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
				})
			: Promise.resolve([]),
		db.all(sql`
			select
				${listing.sourceId} as id,
				count(*) as total,
				sum(case when ${listing.lat} is not null and ${listing.lng} is not null then 1 else 0 end) as geocoded,
				sum(case when ${listing.pricePln} is not null or ${listing.pricePerM2Pln} is not null then 1 else 0 end) as priced
			from ${RAW_OFFERS_FROM}
			where ${coverageWhere}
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
	const cityLabels = new Map(
		(cityRows as unknown as Record<string, unknown>[]).map((row) => [
			String(row.key ?? ""),
			String(row.label ?? ""),
		]),
	);

	return {
		generatedAt: new Date().toISOString(),
		propertyType: filters.propertyType,
		offerType: filters.offerType,
		prices: filters.prices,
		total,
		years: (yearsRows as unknown as Record<string, unknown>[])
			.map((row) => toNumber(row.year))
			.filter((year) => year > 0)
			.sort((a, b) => b - a),
		cities: (cityRows as unknown as Record<string, unknown>[])
			.map((row) => ({
				name: String(row.label ?? ""),
				count: toNumber(row.total),
			}))
			.filter((row) => row.name),
		cityMedians: cityMedians.map((row) => ({
			...row,
			label: cityLabels.get(row.key) ?? row.key,
		})),
		histogram: histogramPayload,
		scatter: (scatterRows as unknown as Record<string, unknown>[]).map(
			(row) => ({
				area: toNumber(row.area),
				pricePerM2: toNumber(row.price_per_m2),
				price: toNumber(row.price),
			}),
		),
		byRooms,
		byRoomsTotal,
		rentByRooms,
		plotBuckets,
		byPlotBuildability,
		byLandCategory,
		byCondition,
		byDecade,
		byYearElevator: byYearElevator
			.map((row) => {
				const [year, elevator] = row.key.split("·");
				return {
					year: Number(year),
					elevator: elevator === "1" ? true : elevator === "0" ? false : null,
					count: row.count,
					median: row.median,
				};
			})
			.sort((a, b) => a.year - b.year),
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
