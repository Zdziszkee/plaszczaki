import { sql } from "drizzle-orm";
import { db } from "#/db";

const CPI_URL =
	"https://public-api.finwire.pl/v1/series/cpi?type=monthly&limit=200";
const REFRESH_MS = 6 * 60 * 60 * 1000;
const FETCH_TIMEOUT_MS = 12_000;

let lastBuiltAt = 0;
let lastAttemptAt = 0;

type CpiRow = { month: string; yoy: number };

async function fetchCpi(): Promise<CpiRow[]> {
	const response = await fetch(CPI_URL, {
		signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
		headers: { accept: "application/json" },
	});
	if (!response.ok) throw new Error(`CPI HTTP ${response.status}`);
	const payload = (await response.json()) as {
		data?: { entries?: Array<{ period?: unknown; yoy?: unknown }> };
	};
	const entries = payload.data?.entries ?? [];
	const rows: CpiRow[] = [];
	for (const entry of entries) {
		const month = String(entry.period ?? "");
		const yoy = Number(entry.yoy);
		if (/^\d{4}-\d{2}$/.test(month) && Number.isFinite(yoy)) {
			rows.push({ month, yoy });
		}
	}
	return rows.sort((a, b) => a.month.localeCompare(b.month));
}

/**
 * Chains monthly GUS CPI readings into a price index. GUS publishes annual
 * YoY, so each level is anchored to the level twelve months earlier; the base
 * is arbitrary (100) and only ratios between months are used.
 */
function buildIndex(rows: CpiRow[]): Map<string, number> {
	const levels = new Map<string, number>();
	for (let index = 0; index < rows.length; index += 1) {
		const row = rows[index];
		const base =
			index >= 12 ? (levels.get(rows[index - 12].month) ?? 100) : 100;
		levels.set(row.month, base * (1 + row.yoy / 100));
	}
	return levels;
}

/** Refreshes the CPI table at most every 6 h. Failures keep the last snapshot. */
export async function ensureCpiSeries(): Promise<void> {
	if (Date.now() - lastBuiltAt < REFRESH_MS) return;
	if (Date.now() - lastAttemptAt < 30 * 60 * 1000) return;
	lastAttemptAt = Date.now();
	let rows: CpiRow[];
	try {
		rows = await fetchCpi();
	} catch {
		return;
	}
	if (rows.length === 0) return;

	const levels = buildIndex(rows);
	const updatedAt = Date.now();
	db.transaction((tx) => {
		tx.run(sql`delete from analytics_cpi_month`);
		for (const row of rows) {
			tx.run(sql`
				insert into analytics_cpi_month (month, yoy, index_level, updated_at)
				values (${row.month}, ${row.yoy}, ${levels.get(row.month) ?? 100}, ${updatedAt})
			`);
		}
	});
	lastBuiltAt = Date.now();
}

export type CpiSnapshot = {
	levels: Map<string, number>;
	latestMonth: string | null;
	latestLevel: number | null;
};

export async function cpiSnapshot(): Promise<CpiSnapshot> {
	const rows = await db.all(sql`
		select month, index_level from analytics_cpi_month order by month asc
	`);
	const levels = new Map<string, number>();
	let latestMonth: string | null = null;
	let latestLevel: number | null = null;
	for (const row of rows as unknown as Record<string, unknown>[]) {
		const month = String(row.month ?? "");
		const level = Number(row.index_level);
		if (!month || !Number.isFinite(level)) continue;
		levels.set(month, level);
		latestMonth = month;
		latestLevel = level;
	}
	return { levels, latestMonth, latestLevel };
}
