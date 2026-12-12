/** Shared SQL building blocks for the analytics aggregates. */

import { and, type SQL, type SQLWrapper, sql } from "drizzle-orm";
import { db } from "#/db";
import type { HistogramPayload, MedianPoint, Quantiles } from "./types";

/**
 * Median percentile guardrails. Included rows must be whole, ordinary market
 * units: partial shares and tiny areas otherwise produce absurd zł/m² values
 * (the RCN plot table reaches 6.6 bn zł/m² without them).
 */
export const GUARDRAILS = {
	flat: {
		pricePerM2: [1000, 60_000] as const,
		area: [10, 300] as const,
	},
	plot: {
		pricePerM2: [1, 5000] as const,
		minArea: 100,
	},
	rent: {
		pricePerM2: [5, 500] as const,
		area: [10, 300] as const,
	},
} as const;

/** Minimum sample sizes below which a bar is not shown. */
export const MIN_SAMPLE = {
	cityOffers: 15,
	cityRcn: 30,
	countyRcn: 30,
	group: 20,
} as const;

export function toNumber(value: unknown): number {
	const parsed = typeof value === "number" ? value : Number(value);
	return Number.isFinite(parsed) ? parsed : 0;
}

type MedianQuery = {
	key: SQL;
	value: SQL;
	from: SQL;
	where: SQL;
	minCount: number;
	orderBy?: SQL;
	limit?: number;
	label?: (key: string) => string;
};

/**
 * Grouped median/P25/P75 using window functions. The middle pair is averaged
 * only when the group size is even, so odd groups return a real observation.
 */
export async function medianRows({
	key,
	value,
	from,
	where,
	minCount,
	orderBy = sql`median desc`,
	limit,
	label,
}: MedianQuery): Promise<MedianPoint[]> {
	const limitClause = limit ? sql`limit ${limit}` : sql``;
	const rows = await db.all(sql`
		with base as (
			select ${key} as k, ${value} as v
			from ${from}
			where ${where} and ${value} is not null
		),
		ranked as (
			select
				k,
				v,
				row_number() over (partition by k order by v) as rn,
				count(*) over (partition by k) as c
			from base
		)
		select
			k as key,
			c as count,
			avg(case when rn in ((c + 1) / 2, (c + 2) / 2) then v end) as median,
			avg(case when rn = max(1, (c + 3) / 4) then v end) as p25,
			avg(case when rn = max(1, (3 * c + 3) / 4) then v end) as p75
		from ranked
		group by k
		having c >= ${minCount}
		order by ${orderBy}
		${limitClause}
	`);

	return (rows as unknown as Record<string, unknown>[]).map((row) => {
		const keyValue = String(row.key ?? "");
		return {
			key: keyValue,
			label: label ? label(keyValue) : keyValue,
			count: toNumber(row.count),
			median: Math.round(toNumber(row.median)),
			p25: Math.round(toNumber(row.p25)),
			p75: Math.round(toNumber(row.p75)),
		};
	});
}

export async function scalarCount(from: SQL, where: SQL): Promise<number> {
	const rows = await db.all(sql`
		select count(*) as c from ${from} where ${where}
	`);
	const row = (rows as unknown as Record<string, unknown>[])[0];
	return toNumber(row?.c);
}

type QuantileQuery = {
	value: SQL;
	from: SQL;
	where: SQL;
};

export async function quantiles({
	value,
	from,
	where,
}: QuantileQuery): Promise<Quantiles | null> {
	const rows = await db.all(sql`
		with base as (
			select ${value} as v
			from ${from}
			where ${where} and ${value} is not null
		),
		ranked as (
			select
				v,
				row_number() over (order by v) as rn,
				count(*) over () as c
			from base
		)
		select
			max(c) as count,
			min(v) as min,
			max(v) as max,
			avg(case when rn in ((c + 1) / 2, (c + 2) / 2) then v end) as median,
			avg(case when rn = max(1, (c + 3) / 4) then v end) as p25,
			avg(case when rn = max(1, (3 * c + 3) / 4) then v end) as p75
		from ranked
	`);
	const row = (rows as unknown as Record<string, unknown>[])[0];
	if (!row || toNumber(row.count) === 0) return null;
	return {
		count: toNumber(row.count),
		min: Math.round(toNumber(row.min)),
		max: Math.round(toNumber(row.max)),
		median: Math.round(toNumber(row.median)),
		p25: Math.round(toNumber(row.p25)),
		p75: Math.round(toNumber(row.p75)),
	};
}

type HistogramQuery = {
	value: SQL;
	from: SQL;
	where: SQL;
	min: number;
	max: number;
	bins?: number;
};

/**
 * Histogram computed in SQL so a 350k-row distribution never crosses the wire.
 * Bins are filled in JS because SQL only returns the occupied ones.
 */
export async function histogram({
	value,
	from,
	where,
	min,
	max,
	bins = 18,
}: HistogramQuery): Promise<HistogramPayload> {
	const binWidth = (max - min) / bins;
	const rows = await db.all(sql`
		with base as (
			select ${value} as v
			from ${from}
			where ${where} and ${value} between ${min} and ${max}
		),
		binned as (
			select cast((v - ${min}) / ${binWidth} as integer) as b
			from base
		)
		select b as bin, count(*) as c
		from binned
		group by b
		order by b
	`);
	const counts = new Map<number, number>();
	for (const row of rows as unknown as Record<string, unknown>[]) {
		const index = Math.min(bins - 1, Math.max(0, toNumber(row.bin)));
		counts.set(index, (counts.get(index) ?? 0) + toNumber(row.c));
	}
	const result: HistogramPayload = {
		binWidth,
		bins: Array.from({ length: bins }, (_, index) => ({
			from: Math.round(min + index * binWidth),
			to: Math.round(min + (index + 1) * binWidth),
			count: counts.get(index) ?? 0,
		})),
		// Same range as the bars, so the subtitle's n/median describe the
		// visible distribution instead of the whole guarded table.
		quantiles: await quantiles({
			value,
			from,
			where: and(where, sql`${value} between ${min} and ${max}`) as SQL,
		}),
	};
	return result;
}

const CITY_FOLD_PAIRS: readonly [string, string][] = [
	["ą", "a"],
	["ć", "c"],
	["ę", "e"],
	["ł", "l"],
	["ń", "n"],
	["ó", "o"],
	["ś", "s"],
	["ź", "z"],
	["ż", "z"],
];

/** SQL twin of `foldCity`, for grouping and comparing city names in queries. */
export function foldedCity(column: SQLWrapper): SQL<string> {
	let expression = sql`trim(coalesce(${column}, ''))`;
	for (const [from, to] of CITY_FOLD_PAIRS) {
		expression = sql`replace(${expression}, ${from}, ${to})`;
		expression = sql`replace(${expression}, ${from.toUpperCase()}, ${to})`;
	}
	return sql<string>`upper(${expression})`;
}

/**
 * Folds Polish diacritics and case so listing and RCN city names can be joined
 * ("Kraków"/"KRAKÓW", "Kościelisko"/"KOśCIELISKO").
 */
export function foldCity(value: string | null | undefined): string {
	if (!value) return "";
	return value
		.normalize("NFD")
		.replace(/[\u0300-\u036f]/g, "")
		.replace(/ł/gi, "l")
		.replace(/Ł/g, "L")
		.replace(/\s+/g, " ")
		.trim()
		.toUpperCase();
}

/** TERYT codes for the Małopolskie counties present in the imported RCN data. */
export const MALOPOLSKIE_COUNTIES: Record<string, string> = {
	"1201": "bocheński",
	"1202": "brzeski",
	"1203": "chrzanowski",
	"1204": "dąbrowski",
	"1205": "gorlicki",
	"1206": "krakowski",
	"1207": "limanowski",
	"1208": "miechowski",
	"1209": "myślenicki",
	"1210": "nowosądecki",
	"1211": "nowotarski",
	"1212": "olkuski",
	"1213": "oświęcimski",
	"1214": "proszowicki",
	"1215": "suski",
	"1216": "tarnowski",
	"1217": "tatrzański",
	"1218": "wadowicki",
	"1219": "wielicki",
	"1261": "Kraków (miasto)",
	"1262": "Tarnów (miasto)",
	"1263": "Nowy Sącz (miasto)",
};

export function countyLabel(code: string): string {
	return MALOPOLSKIE_COUNTIES[code] ?? code;
}

export function monthsCutoffIso(months: number): string {
	// 0 is the "max" scope: the whole imported history.
	if (months <= 0) return "1900-01-01";
	const cutoff = new Date(
		Date.now() - Math.round(months * 30.44 * 24 * 60 * 60 * 1000),
	);
	return cutoff.toISOString().slice(0, 10);
}

/** "2026-12" is incomplete until the imported data passes its end date. */
export function isMonthComplete(key: string, maxDate: string): boolean {
	const match = /^(\d{4})-(\d{2})$/.exec(key);
	if (!match) return true;
	const year = Number(match[1]);
	const month = Number(match[2]);
	const end = new Date(Date.UTC(year, month, 0));
	return end.toISOString().slice(0, 10) < maxDate;
}

/** "2026 Q4" is incomplete until the imported data passes its end date. */
export function isQuarterComplete(key: string, maxDate: string): boolean {
	const match = /^(\d{4}) Q([1-4])$/.exec(key);
	if (!match) return true;
	const quarter = Number(match[2]);
	const endMonth = String(quarter * 3).padStart(2, "0");
	const endDay =
		quarter === 1 ? "31" : quarter === 2 ? "30" : quarter === 3 ? "30" : "31";
	return `${match[1]}-${endMonth}-${endDay}` < maxDate;
}

/** Upper bound for text dates, guarding against RCN's corrupted future years. */
export function analyticsUpperBoundIso(): string {
	return new Date(Date.now() + 32 * 24 * 60 * 60 * 1000)
		.toISOString()
		.slice(0, 10);
}

/** "2024-03-14" -> "2024-03" */
export const monthKey = (column: SQL): SQL => sql`substr(${column}, 1, 7)`;

/** "2024-03-14" -> "2024 Q1" (sorts lexicographically). */
export const quarterKey = (column: SQL): SQL =>
	sql`substr(${column}, 1, 4) || ' Q' || cast((cast(substr(${column}, 6, 2) as integer) + 2) / 3 as text)`;
