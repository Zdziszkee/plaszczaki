import { type SQL, sql } from "drizzle-orm";
import { db } from "#/db";
import { ensureCpiSeries } from "./cpi.server";
import { analyticsUpperBoundIso, monthsCutoffIso } from "./sql";
import { ANALYTICS_RCN_REGION } from "./types";

const SOURCE_KEY = "rcn_rollup_source";
const CPI_KEY = "rcn_rollup_cpi";
const VERSION_KEY = "rcn_rollup_version";
/** Bump when the rollup SQL or price normalization changes. */
const ROLLUP_VERSION = "6";
let refreshing: Promise<void> | null = null;

async function latestStatus(objectKind: string): Promise<string | null> {
	const rows = await db.all(sql`
		select status as value
		from rcn_import
		where object_kind = ${objectKind}
			and region_id = ${ANALYTICS_RCN_REGION}
		order by id desc
		limit 1
	`);
	const row = (rows as unknown as Record<string, unknown>[])[0];
	return row?.value === undefined ? null : String(row.value);
}

async function scalar(query: SQL): Promise<string | null> {
	const rows = await db.all(query);
	const row = (rows as unknown as Record<string, unknown>[])[0];
	const value = row?.value;
	return value === null || value === undefined ? null : String(value);
}

function currentSource(): Promise<string | null> {
	return scalar(sql`
		select cast(max(id) as text) as value
		from rcn_import
		where status in ('ok', 'partial')
	`);
}

function currentCpiMonth(): Promise<string | null> {
	return scalar(sql`select max(month) as value from analytics_cpi_month`);
}

async function builtMeta(): Promise<{
	source: string | null;
	cpi: string | null;
	version: string | null;
}> {
	const rows = await db.all(sql`
		select key, value from analytics_meta
		where key in (${SOURCE_KEY}, ${CPI_KEY}, ${VERSION_KEY})
	`);
	const values = new Map<string, string>();
	for (const row of rows as unknown as Record<string, unknown>[]) {
		values.set(String(row.key), String(row.value));
	}
	return {
		source: values.get(SOURCE_KEY) ?? null,
		cpi: values.get(CPI_KEY) ?? null,
		version: values.get(VERSION_KEY) ?? null,
	};
}

async function rebuild(): Promise<void> {
	const [source, cpiMonth, lokale, dzialki, budynki] = await Promise.all([
		currentSource(),
		currentCpiMonth(),
		latestStatus("lokale"),
		latestStatus("dzialki"),
		latestStatus("budynki"),
	]);
	/** Never analyze a layer whose latest import failed or is incomplete. */
	const flatReady = lokale === "ok";
	const plotReady = dzialki === "ok";
	const buildingReady = budynki === "ok";
	// Volume keeps the full recorded history so the Max scope can show every
	// year; the price rollup above is already unbounded from 2000.
	const volumeCutoff = monthsCutoffIso(0);
	const upperBound = analyticsUpperBoundIso();

	db.transaction((tx) => {
		// Keep the previous rollup for a layer whose latest import is still
		// running or failed; wiping it would blank the charts until the next
		// successful full import.
		if (flatReady) {
			tx.run(sql`delete from analytics_rcn_point where object_kind = 'flat'`);
		}
		if (plotReady) {
			tx.run(sql`delete from analytics_rcn_point where object_kind = 'plot'`);
		}
		tx.run(sql`
			insert into analytics_rcn_point (
				object_kind, market, document_date, document_month, document_quarter,
				county_teryt, city, rooms, price_per_m2_pln, total_price_pln, area_m2,
				cpi_index
			)
			select
				o.object_kind,
				t.market,
				t.document_date,
				substr(t.document_date, 1, 7),
				substr(t.document_date, 1, 4) || ' Q' ||
					cast((cast(substr(t.document_date, 6, 2) as integer) + 2) / 3 as text),
				t.county_teryt,
				upper(o.city),
				o.rooms,
				o.price_per_m2_pln,
				coalesce(nullif(o.object_price_pln, 0), o.comparable_price_pln),
				coalesce(o.usable_area_m2, o.plot_area_m2),
				coalesce(c.index_level, 1)
			from rcn_transaction t
			join rcn_transaction_object o on o.transaction_id = t.id
			left join analytics_cpi_month c
				on c.month = substr(t.document_date, 1, 7)
			where o.exclusion_reason is null
				and t.region_id = ${ANALYTICS_RCN_REGION}
				and t.document_date between '2000-01-01' and ${upperBound}
				and (
					(${flatReady ? 1 : 0} = 1 and o.object_kind = 'flat')
					or (${plotReady ? 1 : 0} = 1 and o.object_kind = 'plot')
				)
				and (
					(o.object_kind = 'flat'
						and o.price_per_m2_pln between 1000 and 60000
						and o.usable_area_m2 between 10 and 300)
					or
					(o.object_kind = 'plot'
						and o.price_per_m2_pln between 1 and 5000
						and o.plot_area_m2 >= 100
						and (t.share_fraction is null or abs(t.share_fraction - 1) < 0.001))
				)
		`);

		if (flatReady) {
			tx.run(
				sql`delete from analytics_rcn_volume where object_kind in ('flat', 'premises')`,
			);
		}
		if (plotReady) {
			tx.run(sql`delete from analytics_rcn_volume where object_kind = 'plot'`);
		}
		if (buildingReady) {
			tx.run(
				sql`delete from analytics_rcn_volume where object_kind = 'building'`,
			);
		}
		// Volume counts every transaction exactly once, under one primary object
		// kind (priority: flat, plot, building, premises). A sale that covers a
		// flat and a premises is therefore one flat transaction, so the stacked
		// mix can never exceed the number of transactions, and the chart matches
		// the table, which lists all four kinds. Classification ignores import
		// readiness so a partially failed import cannot move a transaction into
		// another kind while its old row is preserved; only ready kinds are
		// (re)written. Flat and plot rows follow the same exclusions and
		// guardrails as the price rollup above.
		tx.run(sql`
			insert into analytics_rcn_volume (month, object_kind, total)
			with candidates as (
				select
					t.id as transaction_id,
					substr(t.document_date, 1, 7) as month,
					o.object_kind
				from rcn_transaction t
				join rcn_transaction_object o on o.transaction_id = t.id
				where t.region_id = ${ANALYTICS_RCN_REGION}
					and t.document_date between ${volumeCutoff} and ${upperBound}
					and o.exclusion_reason is null
					and (
						(o.object_kind = 'flat'
							and o.price_per_m2_pln between 1000 and 60000
							and o.usable_area_m2 between 10 and 300)
						or
						(o.object_kind = 'plot'
							and o.price_per_m2_pln between 1 and 5000
							and o.plot_area_m2 >= 100
							and (t.share_fraction is null or abs(t.share_fraction - 1) < 0.001))
						or o.object_kind in ('building', 'premises')
					)
			),
			primary_kind as (
				select
					transaction_id,
					month,
					case
						when max(case when object_kind = 'flat' then 1 else 0 end) = 1 then 'flat'
						when max(case when object_kind = 'plot' then 1 else 0 end) = 1 then 'plot'
						when max(case when object_kind = 'building' then 1 else 0 end) = 1 then 'building'
						else 'premises'
					end as object_kind
				from candidates
				group by transaction_id, month
			)
			select month, object_kind, count(*) as total
			from primary_kind
			where (object_kind in ('flat', 'premises') and ${flatReady ? 1 : 0} = 1)
				or (object_kind = 'plot' and ${plotReady ? 1 : 0} = 1)
				or (object_kind = 'building' and ${buildingReady ? 1 : 0} = 1)
			group by month, object_kind
		`);

		for (const [key, value] of [
			[SOURCE_KEY, source ?? ""],
			[CPI_KEY, cpiMonth ?? ""],
			[VERSION_KEY, ROLLUP_VERSION],
		] as const) {
			tx.run(sql`
				insert into analytics_meta (key, value, updated_at)
				values (${key}, ${value}, ${Date.now()})
				on conflict (key) do update set
					value = excluded.value,
					updated_at = excluded.updated_at
			`);
		}
	});
}

/**
 * Rebuilds the RCN rollup when a newer import or CPI month lands. Build cost is
 * ~5 s for ~180k observations, so a stale rollup is refreshed in the background
 * and requests keep serving the previous snapshot. A cold rollup blocks.
 */
export async function ensureRcnRollup(): Promise<void> {
	await ensureCpiSeries();

	const [source, cpi, built] = await Promise.all([
		currentSource(),
		currentCpiMonth(),
		builtMeta(),
	]);
	if (
		source === null ||
		(source === built.source &&
			(cpi ?? "") === (built.cpi ?? "") &&
			built.version === ROLLUP_VERSION)
	) {
		return;
	}
	if (refreshing) return refreshing;

	const run = (): Promise<void> => {
		refreshing = rebuild().finally(() => {
			refreshing = null;
		});
		return refreshing;
	};

	const existing = await db.all(sql`select 1 from analytics_rcn_point limit 1`);
	if (existing.length === 0) return run();

	void run().catch(() => {
		// Keep serving the previous rollup if a rebuild fails.
	});
}
