import { type SQL, sql } from "drizzle-orm";
import { db } from "#/db";
import { ensureCpiSeries } from "./cpi.server";
import { analyticsUpperBoundIso, monthsCutoffIso } from "./sql";
import { ANALYTICS_RCN_REGION } from "./types";

const SOURCE_KEY = "rcn_rollup_source";
const CPI_KEY = "rcn_rollup_cpi";
let refreshing: Promise<void> | null = null;

async function latestStatus(objectKind: string): Promise<string | null> {
	const rows = await db.all(sql`
		select status as value
		from rcn_import
		where object_kind = ${objectKind}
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
}> {
	const rows = await db.all(sql`
		select key, value from analytics_meta
		where key in (${SOURCE_KEY}, ${CPI_KEY})
	`);
	const values = new Map<string, string>();
	for (const row of rows as unknown as Record<string, unknown>[]) {
		values.set(String(row.key), String(row.value));
	}
	return {
		source: values.get(SOURCE_KEY) ?? null,
		cpi: values.get(CPI_KEY) ?? null,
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
	const volumeCutoff = monthsCutoffIso(120);
	const upperBound = analyticsUpperBoundIso();

	db.transaction((tx) => {
		tx.run(sql`delete from analytics_rcn_point`);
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

		tx.run(sql`delete from analytics_rcn_volume`);
		tx.run(sql`
			insert into analytics_rcn_volume (month, object_kind, total)
			select
				substr(t.document_date, 1, 7) as month,
				o.object_kind,
				count(distinct t.id)
			from rcn_transaction t
			join rcn_transaction_object o on o.transaction_id = t.id
			where t.document_date between ${volumeCutoff} and ${upperBound}
				and t.region_id = ${ANALYTICS_RCN_REGION}
				and (
					(${flatReady ? 1 : 0} = 1 and o.object_kind in ('flat', 'premises'))
					or (${plotReady ? 1 : 0} = 1 and o.object_kind = 'plot')
					or (${buildingReady ? 1 : 0} = 1 and o.object_kind = 'building')
				)
			group by month, o.object_kind
		`);

		for (const [key, value] of [
			[SOURCE_KEY, source ?? ""],
			[CPI_KEY, cpiMonth ?? ""],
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
	if (source === null || (source === built.source && cpi === built.cpi)) return;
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
