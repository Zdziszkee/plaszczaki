import { and, eq, gte, isNotNull, type SQL, sql } from "drizzle-orm";
import { db } from "#/db";
import {
	analyticsCpiMonth,
	analyticsRcnPoint,
	analyticsRcnVolume,
} from "#/db/schema";
import { TtlCache } from "#/lib/query-cache";
import { type CpiSnapshot, cpiSnapshot } from "./cpi.server";
import { ensureRcnRollup } from "./rollup.server";
import {
	countyLabel,
	foldCity,
	foldedCity,
	histogram,
	isMonthComplete,
	isQuarterComplete,
	MIN_SAMPLE,
	medianRows,
	monthsCutoffIso,
	scalarCount,
	toNumber,
} from "./sql";
import type {
	AnalyticsRooms,
	AnalyticsSearch,
	HistogramPayload,
	MedianPoint,
	RcnPayload,
	RcnQuarterPoint,
	RcnVolumePoint,
} from "./types";
import { ANALYTICS_RCN_REGION } from "./types";

const ROLLUP_FROM = sql`${analyticsRcnPoint} left join ${analyticsCpiMonth} on ${analyticsCpiMonth.month} = ${analyticsRcnPoint.documentMonth}`;
const ROOM_KEY = sql`case when ${analyticsRcnPoint.rooms} is null then '?' when ${analyticsRcnPoint.rooms} >= 5 then '5+' else cast(${analyticsRcnPoint.rooms} as text) end`;

const AREA_BUCKET_LABELS: Record<"flat" | "plot", Record<string, string>> = {
	flat: {
		"1": "< 40 m²",
		"2": "40–60 m²",
		"3": "60–90 m²",
		"4": "90–120 m²",
		"5": "≥ 120 m²",
	},
	plot: {
		"1": "< 500 m²",
		"2": "500–1000 m²",
		"3": "1000–5000 m²",
		"4": "≥ 5000 m²",
	},
};

function areaBucketKey(kind: "flat" | "plot"): SQL {
	if (kind === "plot") {
		return sql`case
			when ${analyticsRcnPoint.areaM2} < 500 then '1'
			when ${analyticsRcnPoint.areaM2} < 1000 then '2'
			when ${analyticsRcnPoint.areaM2} < 5000 then '3'
			else '4'
		end`;
	}
	return sql`case
		when ${analyticsRcnPoint.areaM2} < 40 then '1'
		when ${analyticsRcnPoint.areaM2} < 60 then '2'
		when ${analyticsRcnPoint.areaM2} < 90 then '3'
		when ${analyticsRcnPoint.areaM2} < 120 then '4'
		else '5'
	end`;
}

/** Expresses a historical nominal column in the latest month's PLN. */
function priceValue(column: SQL, real: boolean, snapshot: CpiSnapshot): SQL {
	if (!real || snapshot.latestLevel === null) return column;
	// The CPI level is joined per transaction month at query time, so a rebuilt
	// CPI series applies to every row instead of the level frozen at rollup time.
	// Rows without a CPI month cannot be deflated and are excluded rather than
	// silently mixed in as nominal prices.
	return sql`case when ${analyticsCpiMonth.indexLevel} > 0 then ${column} * ${snapshot.latestLevel} / ${analyticsCpiMonth.indexLevel} else null end`;
}

type RcnScope = {
	kind: "flat" | "plot";
	months: number;
	/** Calendar year of the document date; overrides `months` when set. */
	year?: number;
	market: "all" | "primary" | "secondary";
	city?: string;
	county?: string;
	rooms?: AnalyticsRooms;
};

function scopeConditions(scope: RcnScope): SQL[] {
	const conditions: SQL[] = [
		eq(analyticsRcnPoint.objectKind, scope.kind),
		scope.year !== undefined
			? sql`${analyticsRcnPoint.documentDate} between ${`${scope.year}-01-01`} and ${`${scope.year}-12-31`}`
			: gte(analyticsRcnPoint.documentDate, monthsCutoffIso(scope.months)),
		isNotNull(analyticsRcnPoint.pricePerM2Pln),
	];
	if (scope.market !== "all") {
		conditions.push(eq(analyticsRcnPoint.market, scope.market));
	}
	if (scope.city) {
		conditions.push(
			sql`${foldedCity(analyticsRcnPoint.city)} = ${foldCity(scope.city)}`,
		);
	}
	if (scope.county) {
		conditions.push(eq(analyticsRcnPoint.countyTeryt, scope.county));
	}
	// Rooms only exist for flats; the filter uses the same "5+" bucket as offers.
	if (scope.kind === "flat" && scope.rooms) {
		conditions.push(
			scope.rooms === "5+"
				? gte(analyticsRcnPoint.rooms, 5)
				: eq(analyticsRcnPoint.rooms, Number(scope.rooms)),
		);
	}
	return conditions;
}

function mergeQuarters(
	primary: MedianPoint[],
	secondary: MedianPoint[],
): RcnQuarterPoint[] {
	const map = new Map<string, RcnQuarterPoint>();
	const ensure = (key: string) => {
		const current = map.get(key);
		if (current) return current;
		const created: RcnQuarterPoint = {
			key,
			label: key.replace(" ", " · "),
			primary: null,
			secondary: null,
			primaryCount: 0,
			secondaryCount: 0,
		};
		map.set(key, created);
		return created;
	};
	for (const row of primary) {
		const entry = ensure(row.key);
		entry.primary = row.median;
		entry.primaryCount = row.count;
	}
	for (const row of secondary) {
		const entry = ensure(row.key);
		entry.secondary = row.median;
		entry.secondaryCount = row.count;
	}
	return [...map.values()].sort((a, b) => a.key.localeCompare(b.key));
}

function mergeVolume(rows: Record<string, unknown>[]): RcnVolumePoint[] {
	const map = new Map<string, RcnVolumePoint>();
	for (const row of rows) {
		const key = String(row.month ?? "");
		const kind = String(row.object_kind ?? "");
		let entry = map.get(key);
		if (!entry) {
			entry = {
				key,
				label: key,
				flat: 0,
				plot: 0,
				building: 0,
				premises: 0,
			};
			map.set(key, entry);
		}
		const total = toNumber(row.total);
		if (kind === "flat") entry.flat = total;
		else if (kind === "plot") entry.plot = total;
		else if (kind === "building") entry.building = total;
		else if (kind === "premises") entry.premises = total;
	}
	return [...map.values()].sort((a, b) => a.key.localeCompare(b.key));
}

function quarterlySeries(
	scope: RcnScope,
	market: "primary" | "secondary",
	value: SQL,
): Promise<MedianPoint[]> {
	return medianRows({
		key: sql`${analyticsRcnPoint.documentQuarter}`,
		value,
		from: ROLLUP_FROM,
		where: and(...scopeConditions({ ...scope, market })) as SQL,
		minCount: 15,
		orderBy: sql`key asc`,
	});
}

function totalPriceHistogram(
	where: SQL,
	value: SQL,
	kind: "flat" | "plot",
): Promise<HistogramPayload> {
	return histogram({
		value,
		from: ROLLUP_FROM,
		where,
		// Plot totals are an order of magnitude smaller than flat totals (the
		// median plot is ~80k zł), so the flat window would drop half of them.
		min: kind === "plot" ? 10_000 : 100_000,
		max: 2_000_000,
		bins: 20,
	});
}

const payloadCache = new TtlCache<RcnPayload>(60_000, 20);

export async function rcnPayload(
	filters: AnalyticsSearch,
): Promise<RcnPayload> {
	return payloadCache.wrap(JSON.stringify(filters), () =>
		computeRcnPayload(filters),
	);
}

async function computeRcnPayload(
	filters: AnalyticsSearch,
): Promise<RcnPayload> {
	await ensureRcnRollup();
	const snapshot = await cpiSnapshot();
	const real = filters.prices === "real";
	const m2 = priceValue(
		sql`${analyticsRcnPoint.pricePerM2Pln}`,
		real,
		snapshot,
	);
	const totalValue = priceValue(
		sql`${analyticsRcnPoint.totalPricePln}`,
		real,
		snapshot,
	);

	const scope: RcnScope = {
		kind: filters.rcnKind,
		months: filters.months,
		year: filters.year,
		market: filters.rcnMarket,
		city: filters.city,
		rooms: filters.rooms,
	};
	const where = and(...scopeConditions(scope)) as SQL;
	const volumeCutoff = monthsCutoffIso(filters.months).slice(0, 7);

	const [
		total,
		monthly,
		monthlyTotal,
		rooms,
		areaBuckets,
		primaryQuarters,
		secondaryQuarters,
		marketCountRows,
		volumeRows,
		priceHistogram,
		totalHistogram,
		counties,
		plotQuarterly,
		plotQuarterlyTotal,
		cities,
		imports,
		maxDateRows,
		yearRows,
	] = await Promise.all([
		scalarCount(ROLLUP_FROM, where),
		medianRows({
			key: sql`${analyticsRcnPoint.documentMonth}`,
			value: m2,
			from: ROLLUP_FROM,
			where,
			minCount: 10,
			orderBy: sql`key asc`,
		}),
		medianRows({
			key: sql`${analyticsRcnPoint.documentMonth}`,
			value: totalValue,
			from: ROLLUP_FROM,
			where: and(where, isNotNull(analyticsRcnPoint.totalPricePln)) as SQL,
			minCount: 10,
			orderBy: sql`key asc`,
		}),
		filters.rcnKind === "flat"
			? medianRows({
					key: ROOM_KEY,
					value: m2,
					from: ROLLUP_FROM,
					where: and(where, isNotNull(analyticsRcnPoint.rooms)) as SQL,
					minCount: MIN_SAMPLE.group,
					orderBy: sql`key asc`,
				})
			: Promise.resolve([]),
		medianRows({
			key: areaBucketKey(filters.rcnKind),
			value: m2,
			from: ROLLUP_FROM,
			where: and(where, isNotNull(analyticsRcnPoint.areaM2)) as SQL,
			minCount: 10,
			orderBy: sql`key asc`,
			label: (key) => AREA_BUCKET_LABELS[filters.rcnKind][key] ?? key,
		}),
		quarterlySeries(scope, "primary", m2),
		quarterlySeries(scope, "secondary", m2),
		db.all(sql`
			select ${analyticsRcnPoint.documentQuarter} as quarter,
				${analyticsRcnPoint.market} as market,
				count(*) as total
			from ${ROLLUP_FROM}
			where ${and(...scopeConditions({ ...scope, market: "all" }))}
			group by 1, 2
		`),
		db.all(sql`
			select month, object_kind, total
			from ${analyticsRcnVolume}
			where ${
				filters.year !== undefined
					? sql`month between ${`${filters.year}-01`} and ${`${filters.year}-12`}`
					: sql`month >= ${volumeCutoff}`
			}
			order by month asc
		`),
		histogram({
			value: m2,
			from: ROLLUP_FROM,
			where,
			min: filters.rcnKind === "plot" ? 1 : 3000,
			max: filters.rcnKind === "plot" ? 1000 : 35_000,
			bins: 20,
		}),
		// Same population as the per-m² histogram: switching modes must not
		// silently widen the sample to every market.
		totalPriceHistogram(
			and(where, isNotNull(analyticsRcnPoint.totalPricePln)) as SQL,
			totalValue,
			filters.rcnKind,
		),
		medianRows({
			key: sql`${analyticsRcnPoint.countyTeryt}`,
			value: m2,
			from: ROLLUP_FROM,
			where,
			minCount: MIN_SAMPLE.countyRcn,
			orderBy: sql`median desc`,
			limit: 20,
			label: countyLabel,
		}),
		medianRows({
			key: sql`${analyticsRcnPoint.documentQuarter}`,
			value: m2,
			from: ROLLUP_FROM,
			where: and(
				...scopeConditions({ ...scope, kind: "plot", market: "all" }),
			) as SQL,
			minCount: 10,
			orderBy: sql`key asc`,
		}),
		medianRows({
			key: sql`${analyticsRcnPoint.documentQuarter}`,
			value: totalValue,
			from: ROLLUP_FROM,
			where: and(
				...scopeConditions({ ...scope, kind: "plot", market: "all" }),
				isNotNull(analyticsRcnPoint.totalPricePln),
			) as SQL,
			minCount: 10,
			orderBy: sql`key asc`,
		}),
		db.all(sql`
			select ${analyticsRcnPoint.city} as name, count(*) as total
			from ${ROLLUP_FROM}
			where ${where}
				and ${analyticsRcnPoint.city} is not null
				and trim(${analyticsRcnPoint.city}) <> ''
			group by ${analyticsRcnPoint.city}
			order by total desc
			limit 40
		`),
		db.all(sql`
			select i.region_id, i.object_kind, i.finished_at, i.imported_rows, i.status
			from rcn_import i
			join (
				select region_id, object_kind, max(id) as id
				from rcn_import
				group by region_id, object_kind
			) latest on latest.id = i.id
			order by i.region_id, i.object_kind
		`),
		// Flats and plots are imported separately, so each kind has its own
		// newest document; a shared cutoff would mark a quarter complete while
		// that kind's import still lags behind.
		db.all(sql`
			select object_kind, max(document_date) as value
			from ${analyticsRcnPoint}
			group by object_kind
		`),
		// Years present in the rollup for the selected kind, newest first, for
		// the cross-section year pickers: one distinct scan of the rollup, cheap
		// next to the medians above. Filtering by kind keeps the picker free of
		// years that can only ever produce an empty card (e.g. plot-only years
		// while flats are selected).
		db.all(sql`
			select distinct cast(substr(document_month, 1, 4) as integer) as year
			from ${analyticsRcnPoint}
			where ${analyticsRcnPoint.objectKind} = ${filters.rcnKind}
			order by year desc
		`),
	]);

	const maxDateByKind = new Map<string, string>();
	for (const row of maxDateRows as unknown as Record<string, unknown>[]) {
		const kind = String(row.object_kind ?? "");
		const value = String(row.value ?? "");
		if (kind && value) maxDateByKind.set(kind, value);
	}
	const maxDate = [...maxDateByKind.values()].sort().at(-1) ?? "";
	const scopeMaxDate = maxDateByKind.get(filters.rcnKind) ?? maxDate;
	const plotMaxDate = maxDateByKind.get("plot") ?? maxDate;
	const years = (yearRows as unknown as Record<string, unknown>[])
		.map((row) => toNumber(row.year))
		.filter((year) => year > 0);
	const totalByQuarter = new Map(
		plotQuarterlyTotal.map((row) => [row.key, row.median]),
	);
	const quarterly = mergeQuarters(primaryQuarters, secondaryQuarters).filter(
		(row) => isQuarterComplete(row.key, scopeMaxDate),
	);
	// Shares need real counts: the median query drops quarters below its
	// sample threshold, which would fake 100% shares.
	const marketCounts = new Map<
		string,
		{ primary: number; secondary: number }
	>();
	for (const row of marketCountRows as unknown as Record<string, unknown>[]) {
		const key = String(row.quarter ?? "");
		if (!isQuarterComplete(key, scopeMaxDate)) continue;
		const market = String(row.market ?? "");
		const counts = marketCounts.get(key) ?? { primary: 0, secondary: 0 };
		if (market === "primary") counts.primary += toNumber(row.total);
		else if (market === "secondary") counts.secondary += toNumber(row.total);
		marketCounts.set(key, counts);
	}
	const marketShare = [...marketCounts.entries()]
		.filter(([, counts]) => counts.primary + counts.secondary > 0)
		.sort(([a], [b]) => a.localeCompare(b))
		.map(([key, counts]) => {
			const transactions = counts.primary + counts.secondary;
			return {
				key,
				label: key.replace(" ", " · "),
				primary: counts.primary,
				secondary: counts.secondary,
				sharePrimaryPct:
					Math.round((counts.primary / transactions) * 1000) / 10,
			};
		});

	return {
		generatedAt: new Date().toISOString(),
		prices: filters.prices,
		total,
		years,
		monthly: monthly.filter((row) => isMonthComplete(row.key, scopeMaxDate)),
		monthlyTotal: monthlyTotal.filter((row) =>
			isMonthComplete(row.key, scopeMaxDate),
		),
		rooms,
		areaBuckets,
		marketShare,
		quarterly,
		volume: mergeVolume(
			volumeRows as unknown as Record<string, unknown>[],
		).filter((row) => isMonthComplete(row.key, maxDate)),
		histogram: priceHistogram,
		histogramTotal: totalHistogram,
		counties,
		plotQuarterly: plotQuarterly
			.filter((row) => isQuarterComplete(row.key, plotMaxDate))
			.map((row) => ({
				key: row.key,
				label: row.label,
				median: row.median,
				medianTotal: totalByQuarter.get(row.key) ?? null,
				count: row.count,
			})),
		cities: (cities as unknown as Record<string, unknown>[]).map((row) => ({
			name: String(row.name ?? ""),
			count: toNumber(row.total),
		})),
		coverage: (imports as unknown as Record<string, unknown>[])
			.map((row) => ({
				regionId: String(row.region_id ?? ""),
				objectKind: String(row.object_kind ?? ""),
				finishedAt: row.finished_at
					? new Date(Number(row.finished_at)).toISOString()
					: null,
				importedRows:
					row.imported_rows === null ? null : toNumber(row.imported_rows),
				status: String(row.status ?? ""),
			}))
			.filter((row) => row.regionId === ANALYTICS_RCN_REGION),
	};
}
