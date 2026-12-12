/** Cross-source deduplication for the offers analytics. */

import { type SQL, sql } from "drizzle-orm";
import { db } from "#/db";
import { listing } from "#/db/schema";

/**
 * Selects the id of the representative row for every `canonical_key`.
 *
 * The scraper never merges cross-posted offers: every source keeps its own row
 * and each row carries a `canonical_key` (see scraper `canonical.py`). The web
 * app is expected to show one representative per key, and analytics must count
 * an offer once - otherwise a flat syndicated on three portals weighs three
 * times in every median, histogram bucket and city count.
 *
 * Representative policy, in order:
 *
 * 1. Rows with both a price and an area first. Incomplete rows are excluded by
 *    the price/area guardrails anyway, so preferring complete ones keeps the
 *    deduplicated sample as large as possible.
 * 2. Then the most recently seen row (`last_seen_at` desc): the freshest
 *    observation of the offer, with the most current price.
 * 3. Then the highest id, only to make the choice deterministic when two
 *    sources were last seen at the same moment.
 *
 * Rows without a canonical key (importers, legacy rows) are keyed by their own
 * id because SQL treats NULLs as equal in `partition by` - without this every
 * keyless row would collapse into a single partition.
 *
 * The representative is picked once for all charts, independent of the active
 * filters, so every card counts the same offer.
 *
 * Only the id is selected so SQLite's window sorter carries a narrow row: the
 * listing table holds wide text/JSON columns and sorting them once per
 * aggregate is several times slower than sorting ids alone.
 */
export function representativeListingIds(): SQL {
	return sql`select id
		from (
			select
				l.id,
				row_number() over (
					partition by coalesce(l.canonical_key, 'row:' || l.id)
					order by
						case
							when l.price_pln is not null
								and (l.area_m2 is not null or l.land_area_m2 is not null)
							then 0
							else 1
						end,
						l.last_seen_at desc,
						l.id desc
				) as dedupe_rank
			from ${listing} as l
		)
		where dedupe_rank = 1`;
}

const REPRESENTATIVES_PREFIX = "analytics_representatives_";

/**
 * Materializes the representative listing ids in a temp table once per
 * payload, so the deduplication window runs once instead of once per aggregate
 * query. Temp tables are per connection; the random suffix keeps concurrent
 * requests on the shared connection apart.
 */
export async function createRepresentatives(): Promise<string> {
	const name = `${REPRESENTATIVES_PREFIX}${crypto.randomUUID().replaceAll("-", "")}`;
	await db.run(
		sql`create temp table ${sql.identifier(name)} as ${representativeListingIds()}`,
	);
	try {
		await db.run(
			sql`create index ${sql.identifier(`${name}_id`)} on ${sql.identifier(name)}(id)`,
		);
	} catch (error) {
		await dropRepresentatives(name);
		throw error;
	}
	return name;
}

export async function dropRepresentatives(name: string): Promise<void> {
	await db.run(sql`drop table if exists ${sql.identifier(name)}`);
}
