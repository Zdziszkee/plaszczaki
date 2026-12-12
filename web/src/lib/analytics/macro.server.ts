import { readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { resolveDatabaseUrl } from "#/db/database-url";
import { cached, readJsonCache, writeJsonCache } from "./cache";
import type { MacroPayload, MacroSeriesPoint } from "./types";

const FINWIRE = "https://public-api.finwire.pl";
const CACHE_TTL_MS = 15 * 60 * 1000;
const FILE_TTL_MS = 6 * 60 * 60 * 1000;
const FETCH_TIMEOUT_MS = 12_000;

export { MACRO_ATTRIBUTION } from "./types";

type Json = Record<string, unknown>;

function record(value: unknown): Json {
	return value && typeof value === "object" ? (value as Json) : {};
}

function dataOf(payload: unknown): Json {
	return record(record(payload).data);
}

/** A GUS-BDL style `{ year, value }` metric. */
function metricValue(value: unknown): number | null {
	return numberValue(record(value).value);
}

function textValue(value: unknown): string | null {
	return typeof value === "string" && value.trim() ? value : null;
}

const WIBOR_HISTORY_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

/**
 * First comparable GUS CPI month. The pre-1995 series was collected with a
 * different price basket and includes the 1989-90 hyperinflation, so mixing it
 * with today's y/y readings stretched the chart's Y axis past 1000%. From
 * 1995-01 the monthly y/y series is comparable with the current one.
 */
export const CPI_HISTORY_START = "1995-01";

/** Drop pre-1995 GUS CPI readings (see CPI_HISTORY_START). */
export function comparableCpiPoints(
	points: MacroSeriesPoint[],
): MacroSeriesPoint[] {
	return points.filter((point) => point.period >= CPI_HISTORY_START);
}

/** Merge GPW delayed fixings with Finwire's freshest ones (Finwire wins ties). */
export function mergeWiborPoints(
	gpwPoints: MacroSeriesPoint[],
	finwirePoints: MacroSeriesPoint[],
): MacroSeriesPoint[] {
	const byPeriod = new Map<string, number>();
	for (const point of gpwPoints) byPeriod.set(point.period, point.value);
	for (const point of finwirePoints) byPeriod.set(point.period, point.value);
	return [...byPeriod.entries()]
		.map(([period, value]) => ({ period, value }))
		.sort((a, b) => a.period.localeCompare(b.period));
}

/**
 * WIBOR 3M fixings fetched by the scraper (`wibor-history` command, stealth
 * browser) into the shared cache. GPW blocks plain HTTP from some egress
 * paths, so the history comes from the scraper instead of a web fetch.
 */
async function readGpwWiborPoints(): Promise<MacroSeriesPoint[]> {
	try {
		const path = join(
			dirname(resolveDatabaseUrl()),
			"cache",
			"wibor-history.json",
		);
		const payload = JSON.parse(await readFile(path, "utf8")) as {
			updatedAt?: unknown;
			points?: unknown;
		};
		const updatedAt = Date.parse(String(payload.updatedAt ?? ""));
		if (
			!Number.isFinite(updatedAt) ||
			Date.now() - updatedAt > WIBOR_HISTORY_MAX_AGE_MS
		) {
			return [];
		}
		if (!Array.isArray(payload.points)) return [];
		return payload.points.flatMap((row) => {
			const item = record(row);
			const period = String(item.period ?? "");
			const value = numberValue(item.value);
			return /^\d{4}-\d{2}-\d{2}$/.test(period) && value !== null
				? [{ period, value }]
				: [];
		});
	} catch {
		return [];
	}
}

/**
 * NBP reference-rate history from the scraper's shared cache
 * (`data/cache/nbp-rates.json`). nbp.pl is behind Incapsula and answers plain
 * HTTP clients with a JS challenge, so the archive cannot be fetched from the
 * web runtime; the scraper writes it here instead. Optional by design: with no
 * file the Finwire window (10 years) stays the whole series.
 *
 * Expected format:
 * {
 *   "updatedAt": "2026-12-12T09:00:00Z",
 *   "source": "https://nbp.pl/podstawowe-stopy-procentowe-archiwum/",
 *   "points": [{ "period": "1995-05-05", "value": 27.0 }, ...]
 * }
 * `period` is the date the rate took effect (YYYY-MM-DD), `value` the
 * reference rate in percent. The history is accepted regardless of age (it is
 * an archive); Finwire wins wherever the two overlap.
 */
async function readNbpRatePoints(): Promise<MacroSeriesPoint[]> {
	try {
		const path = join(dirname(resolveDatabaseUrl()), "cache", "nbp-rates.json");
		const payload = JSON.parse(await readFile(path, "utf8")) as {
			points?: unknown;
		};
		if (!Array.isArray(payload.points)) return [];
		return payload.points.flatMap((row) => {
			const item = record(row);
			const period = String(item.period ?? "");
			const value = numberValue(item.value);
			return /^\d{4}-\d{2}-\d{2}$/.test(period) && value !== null
				? [{ period, value }]
				: [];
		});
	} catch {
		return [];
	}
}

/** Merge the NBP archive with Finwire's window (Finwire wins ties). */
export function mergeReferenceRatePoints(
	historyPoints: MacroSeriesPoint[],
	finwirePoints: MacroSeriesPoint[],
): MacroSeriesPoint[] {
	const byPeriod = new Map<string, number>();
	for (const point of historyPoints) byPeriod.set(point.period, point.value);
	for (const point of finwirePoints) byPeriod.set(point.period, point.value);
	return [...byPeriod.entries()]
		.map(([period, value]) => ({ period, value }))
		.sort((a, b) => a.period.localeCompare(b.period));
}

function numberValue(value: unknown): number | null {
	if (value === null || value === undefined || value === "") return null;
	const parsed = typeof value === "number" ? value : Number(value);
	return Number.isFinite(parsed) ? parsed : null;
}

async function fetchJson(url: string): Promise<unknown> {
	const response = await fetch(url, {
		signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
		headers: { accept: "application/json" },
	});
	if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
	return response.json();
}

async function fetchText(url: string): Promise<string> {
	const response = await fetch(url, {
		signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
		headers: {
			accept: "text/html",
			"accept-language": "pl-PL,pl;q=0.9",
			"user-agent":
				"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
		},
	});
	if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
	return response.text();
}

/** GPW Benchmark resets rapid-fire connections, so retry with a pause. */
async function fetchTextWithRetry(url: string, attempts = 3): Promise<string> {
	let lastError: unknown;
	for (let attempt = 1; attempt <= attempts; attempt += 1) {
		try {
			return await fetchText(url);
		} catch (error) {
			lastError = error;
			if (attempt < attempts) {
				await new Promise((resolve) => setTimeout(resolve, 3000));
			}
		}
	}
	throw lastError;
}

const POLISH_MONTHS: Record<string, string> = {
	stycznia: "01",
	lutego: "02",
	marca: "03",
	kwietnia: "04",
	maja: "05",
	czerwca: "06",
	lipca: "07",
	sierpnia: "08",
	września: "09",
	października: "10",
	listopada: "11",
	grudnia: "12",
};

/**
 * WIBOR/POLSTR are licensed GPW Benchmark benchmarks and are not exposed by the
 * public JSON API; finwire publishes the latest WIBOR fixings on its page.
 */
function parseWiborPage(html: string): MacroSeriesPoint[] {
	const points: MacroSeriesPoint[] = [];
	for (const match of html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
		const text = (match[1] ?? "")
			.replace(/<[^>]*>/g, " ")
			.replace(/&nbsp;/g, " ")
			.replace(/\s+/g, " ")
			.trim();
		const date = /^(\d{1,2}) ([a-ząćęłńóśźż]+) (\d{4})\s+([\d,]+)%/.exec(text);
		if (!date) continue;
		const month = POLISH_MONTHS[date[2].toLowerCase()];
		const value = numberValue(date[4].replace(",", "."));
		if (!month || value === null) continue;
		points.push({
			period: `${date[3]}-${month}-${date[1].padStart(2, "0")}`,
			value,
		});
	}
	return points.sort((a, b) => a.period.localeCompare(b.period));
}

function stripHtml(html: string): string {
	return html
		.replace(/<[^>]*>/g, " ")
		.replace(/&nbsp;/g, " ")
		.replace(/\s+/g, " ")
		.trim();
}

function cellTexts(rowHtml: string): string[] {
	return [...rowHtml.matchAll(/<(?:td|th)[^>]*>([\s\S]*?)<\/(?:td|th)>/g)].map(
		(match) => stripHtml(match[1] ?? ""),
	);
}

function parseNumberText(text: string): number | null {
	const normalized = text.replace(/\s/g, "").replace(",", ".");
	if (!normalized || normalized === "-" || normalized === "–") return null;
	const value = Number(normalized);
	return Number.isFinite(value) ? value : null;
}

type PolstrFields = {
	oneMonth?: number | null;
	threeMonth?: number | null;
	sixMonth?: number | null;
};

const POLSTR_DATE = /^\d{4}-\d{2}-\d{2}$/;

function parsePolstrDelayed(html: string): Map<string, PolstrFields> {
	const rows = new Map<string, PolstrFields>();
	for (const match of html.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
		const cells = cellTexts(match[1] ?? "");
		const date = cells[0] ?? "";
		if (!POLSTR_DATE.test(date)) continue;
		// date, POLSTR, 1M, 3M, 6M, CI, <separator>, WIRON...
		const fields: PolstrFields = {
			oneMonth: parseNumberText(cells[2] ?? ""),
			threeMonth: parseNumberText(cells[3] ?? ""),
			sixMonth: parseNumberText(cells[4] ?? ""),
		};
		if (fields.threeMonth !== null) rows.set(date, fields);
	}
	return rows;
}

function parsePolstrStats(html: string): Map<string, PolstrFields> {
	const rows = new Map<string, PolstrFields>();
	for (const table of html.matchAll(/<table[^>]*>([\s\S]*?)<\/table>/g)) {
		const tableHtml = table[1] ?? "";
		const titleMatch = tableHtml.match(/<th[^>]*>([\s\S]*?)<\/th>/);
		const title = stripHtml(titleMatch?.[1] ?? "").toUpperCase();
		if (!title.startsWith("POLSTR")) continue;

		let dates: string[] = [];
		for (const row of tableHtml.matchAll(/<tr[^>]*>([\s\S]*?)<\/tr>/g)) {
			const cells = cellTexts(row[1] ?? "");
			if (cells.length < 2) continue;
			const label = cells[0] ?? "";
			if (label.startsWith("Data wska")) {
				dates = cells.slice(1).filter((cell) => POLSTR_DATE.test(cell));
				continue;
			}
			if (dates.length === 0) continue;
			const field = label.startsWith("1M")
				? "oneMonth"
				: label.startsWith("3M")
					? "threeMonth"
					: label.startsWith("6M")
						? "sixMonth"
						: null;
			if (!field) continue;
			const values = cells.slice(1);
			dates.forEach((date, index) => {
				const value = parseNumberText(values[index] ?? "");
				if (value === null) return;
				const current = rows.get(date) ?? {};
				current[field] = value;
				rows.set(date, current);
			});
		}
	}
	return rows;
}

function mergePolstr(
	delayed: Map<string, PolstrFields>,
	stats: Map<string, PolstrFields>,
): Map<string, PolstrFields> {
	const merged = new Map(delayed);
	for (const [date, fields] of stats) {
		merged.set(date, { ...(merged.get(date) ?? {}), ...fields });
	}
	return merged;
}

function polstrPayload(rows: Map<string, PolstrFields>) {
	const dates = [...rows.keys()].sort();
	// The newest row may publish only some tenors, so each value comes from the
	// newest row that actually has it; `date` tracks the 3M fixing, which is the
	// series shown on the chart.
	const newestWith = (field: keyof PolstrFields): string | null => {
		for (let index = dates.length - 1; index >= 0; index -= 1) {
			const value = rows.get(dates[index])?.[field];
			if (value !== null && value !== undefined) return dates[index];
		}
		return null;
	};
	const latestValue = (field: keyof PolstrFields): number | null => {
		const date = newestWith(field);
		return date === null ? null : (rows.get(date)?.[field] ?? null);
	};
	const points: MacroSeriesPoint[] = dates.flatMap((date) => {
		const value = rows.get(date)?.threeMonth;
		return value === null || value === undefined
			? []
			: [{ period: date, value }];
	});
	return {
		oneMonth: latestValue("oneMonth"),
		threeMonth: latestValue("threeMonth"),
		sixMonth: latestValue("sixMonth"),
		date: newestWith("threeMonth"),
		points,
	};
}

/** Newest 1M/3M/6M values from finwire when GPW's pages are unreachable. */
function parsePolstrFinwire(html: string): {
	oneMonth: number | null;
	threeMonth: number | null;
	sixMonth: number | null;
	date: string | null;
} {
	const match =
		/POLSTR notowania: 1M ([\d,]+)%, 3M ([\d,]+)%, 6M ([\d,]+)%[^)]*\((\d{2}\.\d{2}\.\d{4})\)/.exec(
			html,
		);
	if (!match) {
		return { oneMonth: null, threeMonth: null, sixMonth: null, date: null };
	}
	return {
		oneMonth: numberValue(match[1].replace(",", ".")),
		threeMonth: numberValue(match[2].replace(",", ".")),
		sixMonth: numberValue(match[3].replace(",", ".")),
		date: match[4]
			? `${match[4].slice(6, 10)}-${match[4].slice(3, 5)}-${match[4].slice(0, 2)}`
			: null,
	};
}

async function fetchFred(series: string): Promise<MacroSeriesPoint[]> {
	const response = await fetch(
		`https://fred.stlouisfed.org/graph/fredgraph.csv?id=${series}`,
		{ signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) },
	);
	if (!response.ok) throw new Error(`FRED HTTP ${response.status}`);
	const text = await response.text();
	const points: MacroSeriesPoint[] = [];
	for (const line of text.trim().split("\n").slice(1)) {
		const [date, raw] = line.split(",");
		const value = numberValue(raw);
		if (!date || value === null) continue;
		points.push({ period: date.slice(0, 7), value });
	}
	return points;
}

async function optional<T>(
	label: string,
	load: () => Promise<T>,
	errors: string[],
): Promise<T | null> {
	try {
		return await load();
	} catch (error) {
		errors.push(`${label}: ${(error as Error).message}`);
		return null;
	}
}

type Series = {
	points: MacroSeriesPoint[];
	latest: number | null;
	period: string | null;
};

function seriesFrom(points: MacroSeriesPoint[]): Series {
	const sorted = [...points].sort((a, b) => a.period.localeCompare(b.period));
	const last = sorted.at(-1) ?? null;
	return {
		points: sorted,
		latest: last?.value ?? null,
		period: last?.period ?? null,
	};
}

async function buildPayload(): Promise<MacroPayload> {
	const errors: string[] = [];

	const [
		reference,
		cpiRaw,
		bondRaw,
		mortgageRaw,
		stressRaw,
		yieldRaw,
		wiborRaw,
		polstrRaw,
		supplyRaw,
		entryThresholdRaw,
		wagesRaw,
		landPricesRaw,
	] = await Promise.all([
		optional(
			"stopa NBP",
			async () => {
				const history = await readNbpRatePoints();
				let finwire: MacroSeriesPoint[] = [];
				try {
					const payload = await fetchJson(
						`${FINWIRE}/v1/series/interest-rate/stopa-referencyjna?days=3650`,
					);
					const raw = dataOf(payload).points;
					const list = Array.isArray(raw) ? raw : [];
					finwire = list
						.map((row) => {
							const item = record(row);
							return {
								period: String(item.date ?? "").slice(0, 10),
								value: numberValue(item.value),
							};
						})
						.filter(
							(point): point is MacroSeriesPoint =>
								point.period.length === 10 && point.value !== null,
						);
				} catch (error) {
					// The cached archive alone is still a useful series.
					if (history.length === 0) throw error;
				}
				const points = mergeReferenceRatePoints(history, finwire);
				if (points.length === 0) throw new Error("no reference-rate points");
				return points;
			},
			errors,
		),
		optional(
			"CPI",
			async () => {
				const payload = await fetchJson(
					`${FINWIRE}/v1/series/cpi?type=monthly&limit=600`,
				);
				const entries = dataOf(payload).entries;
				const list = Array.isArray(entries) ? entries : [];
				return comparableCpiPoints(
					list
						.map((row) => {
							const item = record(row);
							return {
								period: String(item.period ?? ""),
								value: numberValue(item.yoy),
							};
						})
						.filter(
							(point): point is MacroSeriesPoint =>
								point.period.length === 7 && point.value !== null,
						),
				);
			},
			errors,
		),
		optional(
			"rentowność 10Y",
			async () => {
				let points: MacroSeriesPoint[] = [];
				try {
					const payload = await fetchJson(
						`${FINWIRE}/v1/series/bond-yields/PL`,
					);
					const raw = dataOf(payload).points;
					const list = Array.isArray(raw) ? raw : [];
					points = list
						.map((row) => {
							const item = record(row);
							return {
								period: String(item.period ?? ""),
								value: numberValue(item.value),
							};
						})
						.filter(
							(point): point is MacroSeriesPoint =>
								point.period.length === 7 && point.value !== null,
						);
				} catch {
					// Fall through to FRED below.
				}
				if (points.length > 0) return points;
				return await fetchFred("IRLTLT01PLM156N");
			},
			errors,
		),
		optional(
			"hipoteki",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/market/mortgage-rates`);
				const data = dataOf(payload);
				const rates = record(data.rates);
				const rrso = record(rates.rrso);
				const nominal = record(rates.nominalRate);
				const margin = record(rates.margin);
				return {
					rrsoMedian: numberValue(rrso.median),
					nominalMedian: numberValue(nominal.median),
					marginMedian: numberValue(margin.median),
					sampleSize: numberValue(data.sampleSize) ?? 0,
				};
			},
			errors,
		),
		optional(
			"stres kredytowy",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/index/credit-stress`);
				const data = dataOf(payload);
				const national = record(data.national);
				const regions = Array.isArray(data.regions) ? data.regions : [];
				return {
					national: numberValue(national.avgStressPct),
					regions: regions
						.map((row) => {
							const item = record(row);
							return {
								name: String(item.label ?? item.slug ?? ""),
								slug: String(item.slug ?? ""),
								stressPct: numberValue(item.stressPct) ?? 0,
							};
						})
						.filter((row) => row.name && row.stressPct > 0)
						.sort((a, b) => b.stressPct - a.stressPct),
				};
			},
			errors,
		),
		optional(
			"rentowność najmu",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/rent/yield`);
				const cities = Array.isArray(dataOf(payload).cities)
					? (dataOf(payload).cities as unknown[])
					: [];
				return {
					cities: cities
						.map((row) => {
							const item = record(row);
							return {
								name: String(item.name ?? ""),
								grossYieldPct: numberValue(item.grossYieldPct) ?? 0,
								netYieldPct: numberValue(item.netYieldPct),
								paybackYears: numberValue(item.paybackYears),
							};
						})
						.filter((row) => row.name && row.grossYieldPct > 0)
						.sort((a, b) => b.grossYieldPct - a.grossYieldPct),
				};
			},
			errors,
		),
		optional(
			"WIBOR 3M",
			async () => {
				const html = await fetchText(
					"https://finwire.pl/stopy-procentowe/wibor-3m",
				);
				const finwirePoints = parseWiborPage(html);
				const gpwPoints = await readGpwWiborPoints();
				const points = mergeWiborPoints(gpwPoints, finwirePoints);
				if (points.length === 0) throw new Error("no fixings found");
				return points;
			},
			errors,
		),
		optional(
			"POLSTR",
			async () => {
				try {
					const [delayed, stats] = await Promise.all([
						fetchTextWithRetry("https://gpwbenchmark.pl/dane_opoznione"),
						fetchTextWithRetry("https://gpwbenchmark.pl/wartosci_i_statystyki"),
					]);
					const rows = mergePolstr(
						parsePolstrDelayed(delayed),
						parsePolstrStats(stats),
					);
					const payload = polstrPayload(rows);
					if (payload.threeMonth !== null) return payload;
				} catch {
					// Fall back to the current finwire values below.
				}
				const html = await fetchText("https://finwire.pl/polstr");
				const parsed = parsePolstrFinwire(html);
				if (parsed.threeMonth === null) throw new Error("no fixing found");
				return { ...parsed, points: [] };
			},
			errors,
		),
		optional(
			"podaż mieszkań",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/housing/supply`);
				const data = dataOf(payload);
				const poland = record(data.poland);
				const forecast = record(poland.populationForecast);
				const yearToDate = record(poland.completedYearToDate);
				const history = Array.isArray(data.history) ? data.history : [];
				const regions = Array.isArray(data.regions) ? data.regions : [];
				const malopolskie = regions
					.map((row) => record(row))
					.find(
						(row) =>
							String(row.name ?? "").toLocaleLowerCase("pl") === "małopolskie",
					);
				return {
					updatedAt: textValue(data.updatedAt),
					poland:
						Object.keys(poland).length === 0
							? null
							: {
									dwellingsPer1000: metricValue(poland.dwellingsPer1000),
									floorAreaPerPersonM2: metricValue(
										poland.floorAreaPerPersonM2,
									),
									personsPerDwelling: metricValue(poland.personsPerDwelling),
									dwellingsStock: metricValue(poland.dwellingsStock),
									completed: metricValue(poland.completed),
									completedYearAgo: numberValue(poland.completedYearAgo),
									completedForSaleOrRent: metricValue(
										poland.completedForSaleOrRent,
									),
									permits: metricValue(poland.permits),
									population: metricValue(poland.population),
									populationChange: numberValue(poland.populationChange),
									netForeignMigration: metricValue(poland.netForeignMigration),
									medianAge: metricValue(poland.medianAge),
									populationForecast:
										Object.keys(forecast).length === 0
											? null
											: {
													year2030: numberValue(forecast.year2030),
													year2040: numberValue(forecast.year2040),
													year2050: numberValue(forecast.year2050),
												},
									completedYearToDate:
										Object.keys(yearToDate).length === 0
											? null
											: {
													year: numberValue(yearToDate.year) ?? 0,
													month: numberValue(yearToDate.month) ?? 0,
													completed: numberValue(yearToDate.completed) ?? 0,
													completedYearAgo:
														numberValue(yearToDate.completedYearAgo) ?? 0,
													changePct: numberValue(yearToDate.changePct) ?? 0,
												},
								},
					malopolskie: malopolskie
						? {
								name: String(malopolskie.name ?? "Małopolskie"),
								completed: metricValue(malopolskie.completed),
								permits: metricValue(malopolskie.permits),
								populationChange: numberValue(malopolskie.populationChange),
								dwellingsPer1000: metricValue(malopolskie.dwellingsPer1000),
							}
						: null,
					history: history
						.map((row) => record(row))
						.map((row) => ({
							year: numberValue(row.year) ?? 0,
							completed: numberValue(row.completed),
							permits: numberValue(row.permits),
							population: numberValue(row.population),
						}))
						.filter((row) => row.year > 0)
						// The chart takes `.slice(-years)`, so order is part of the contract.
						.sort((a, b) => a.year - b.year),
				};
			},
			errors,
		),
		optional(
			"próg wejścia",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/index/entry-threshold`);
				const data = dataOf(payload);
				const params = record(data.params);
				const cities = Array.isArray(data.cities) ? data.cities : [];
				return {
					asOf: textValue(data.asOf),
					flatAreaM2: numberValue(params.flatAreaM2),
					downPaymentPct: numberValue(params.downPaymentPct),
					termYears: numberValue(params.termYears),
					cities: cities
						.map((row) => record(row))
						.map((row) => ({
							city: String(row.city ?? ""),
							requiredGrossMonthly: numberValue(row.requiredGrossMonthly) ?? 0,
							installment: numberValue(row.installment) ?? 0,
							employeesAbovePct: numberValue(row.employeesAbovePct) ?? 0,
							pricePerM2: numberValue(row.pricePerM2) ?? 0,
							m2ForMedianWage: numberValue(row.m2ForMedianWage) ?? 0,
						}))
						.filter((row) => row.city && row.m2ForMedianWage > 0),
				};
			},
			errors,
		),
		optional(
			"wynagrodzenia",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/wages/enterprise`);
				const data = dataOf(payload);
				const latest = record(data.latest);
				const averages = record(data.officialAverages);
				const distribution = record(averages.distribution);
				return {
					period: textValue(latest.period),
					averagePln: numberValue(latest.wagePln),
					medianPln: numberValue(distribution.medianPln),
					medianPeriod: textValue(distribution.period),
					shareBelowMeanPct: numberValue(distribution.shareBelowMeanPct),
					realYoyPct: numberValue(latest.realYoyPct),
				};
			},
			errors,
		),
		optional(
			"ceny działek",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/housing/land-prices`);
				const data = dataOf(payload);
				const country = record(data.country);
				const window = record(data.window);
				const voivodeships = Array.isArray(data.voivodeships)
					? data.voivodeships
					: [];
				return {
					windowFrom: textValue(window.from),
					dataUntil: textValue(window.dataUntil),
					country:
						Object.keys(country).length === 0
							? null
							: {
									medianM2: numberValue(country.medianM2) ?? 0,
									p25M2: numberValue(country.p25M2) ?? 0,
									p75M2: numberValue(country.p75M2) ?? 0,
									medianAreaM2: numberValue(country.medianAreaM2) ?? 0,
									medianPricePln: numberValue(country.medianPricePln) ?? 0,
									transactions: numberValue(country.transactions) ?? 0,
								},
					voivodeships: voivodeships
						.map((row) => record(row))
						.map((row) => ({
							name: String(row.name ?? ""),
							medianM2: numberValue(row.medianM2) ?? 0,
							p25M2: numberValue(row.p25M2) ?? 0,
							p75M2: numberValue(row.p75M2) ?? 0,
							transactions: numberValue(row.transactions) ?? 0,
						}))
						.filter((row) => row.name && row.medianM2 > 0)
						.sort((a, b) => b.medianM2 - a.medianM2),
				};
			},
			errors,
		),
	]);

	const referenceSeries = reference ? seriesFrom(reference) : null;

	const bondSeries = bondRaw ? seriesFrom(bondRaw) : null;

	const interbank = await optional(
		"3M międzybankowa (FRED)",
		async () => seriesFrom(await fetchFred("IR3TIB01PLM156N")),
		errors,
	);

	const cpiSeries = cpiRaw ? seriesFrom(cpiRaw) : null;

	let bondSpread: MacroSeriesPoint[] = [];
	if (bondSeries) {
		const germany = await optional(
			"rentowność DE",
			async () => {
				const payload = await fetchJson(`${FINWIRE}/v1/series/bond-yields/DE`);
				const list = Array.isArray(dataOf(payload).points)
					? (dataOf(payload).points as unknown[])
					: [];
				return list
					.map((row) => {
						const item = record(row);
						return {
							period: String(item.period ?? ""),
							value: numberValue(item.value),
						};
					})
					.filter(
						(point): point is MacroSeriesPoint =>
							point.period.length === 7 && point.value !== null,
					);
			},
			errors,
		);
		if (germany) {
			const germanByPeriod = new Map(
				germany.map((point) => [point.period, point.value]),
			);
			bondSpread = bondSeries.points
				.map((point) => {
					const de = germanByPeriod.get(point.period);
					return de === undefined
						? null
						: {
								period: point.period,
								value: Math.round((point.value - de) * 100) / 100,
							};
				})
				.filter((point): point is MacroSeriesPoint => point !== null);
		}
	}

	return {
		generatedAt: new Date().toISOString(),
		stale: false,
		errors,
		referenceRate: referenceSeries
			? {
					latest: referenceSeries.latest,
					date: referenceSeries.period,
					points: referenceSeries.points,
				}
			: null,
		interbank,
		cpi: cpiSeries
			? {
					latest: cpiSeries.latest,
					period: cpiSeries.period,
					points: cpiSeries.points,
				}
			: null,
		bondYield: bondSeries
			? {
					latest: bondSeries.latest,
					period: bondSeries.period,
					points: bondSeries.points,
					spread: bondSpread,
				}
			: null,
		mortgage: mortgageRaw,
		creditStress: stressRaw,
		rentYield: yieldRaw,
		wibor: wiborRaw
			? {
					latest: wiborRaw.at(-1)?.value ?? null,
					date: wiborRaw.at(-1)?.period ?? null,
					points: wiborRaw,
				}
			: null,
		polstr: polstrRaw,
		supply: supplyRaw,
		entryThreshold: entryThresholdRaw,
		wages: wagesRaw,
		landPrices: landPricesRaw,
	};
}

/** Re-filter CPI in cached snapshots written before the 1995 cutoff existed. */
function normalizeCachedPayload(payload: MacroPayload): MacroPayload {
	if (!payload.cpi) return payload;
	const points = comparableCpiPoints(payload.cpi.points);
	if (points.length === payload.cpi.points.length) return payload;
	const latest = points.at(-1) ?? null;
	return {
		...payload,
		cpi: {
			...payload.cpi,
			points,
			latest: latest?.value ?? null,
			period: latest?.period ?? null,
		},
	};
}

/**
 * Macro indicators change daily at most, so a 6 h file cache plus a 15 min
 * memory cache is enough. A failed upstream call serves the previous snapshot.
 */
export async function macroPayload(): Promise<MacroPayload> {
	return cached("macro", CACHE_TTL_MS, async () => {
		const existing = await readJsonCache<MacroPayload>();
		if (existing && Date.now() - existing.savedAt < FILE_TTL_MS) {
			return normalizeCachedPayload(existing.value);
		}
		const payload = await buildPayload();
		const complete =
			payload.referenceRate?.latest !== null &&
			payload.referenceRate?.points.length &&
			payload.cpi?.latest !== null &&
			payload.cpi?.points.length &&
			payload.bondYield?.latest !== null &&
			payload.bondYield?.points.length;
		if (complete) {
			await writeJsonCache(payload);
			return payload;
		}
		if (existing) {
			return {
				...normalizeCachedPayload(existing.value),
				stale: true,
				errors: payload.errors,
			};
		}
		return payload;
	});
}
