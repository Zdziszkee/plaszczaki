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

function numberValue(value: unknown): number | null {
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
			"user-agent": "Mozilla/5.0 (compatible; plaszczaki-analytics)",
		},
	});
	if (!response.ok) throw new Error(`HTTP ${response.status} for ${url}`);
	return response.text();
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

function parsePolstrPage(html: string): {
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
	] = await Promise.all([
		optional(
			"stopa NBP",
			async () => {
				const payload = await fetchJson(
					`${FINWIRE}/v1/series/interest-rate/stopa-referencyjna?days=1500`,
				);
				const raw = dataOf(payload).points;
				const list = Array.isArray(raw) ? raw : [];
				return list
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
			},
			errors,
		),
		optional(
			"CPI",
			async () => {
				const payload = await fetchJson(
					`${FINWIRE}/v1/series/cpi?type=monthly&limit=36`,
				);
				const entries = dataOf(payload).entries;
				const list = Array.isArray(entries) ? entries : [];
				return list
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
						)
						.slice(-120);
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
				const points = parseWiborPage(html);
				if (points.length === 0) throw new Error("no fixings found");
				return points;
			},
			errors,
		),
		optional(
			"POLSTR",
			async () => {
				const html = await fetchText("https://finwire.pl/polstr");
				const parsed = parsePolstrPage(html);
				if (parsed.threeMonth === null) throw new Error("no fixing found");
				return parsed;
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
				.filter((point): point is MacroSeriesPoint => point !== null)
				.slice(-120);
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
					points: wiborRaw.slice(-30),
				}
			: null,
		polstr: polstrRaw,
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
			return existing.value;
		}
		const payload = await buildPayload();
		const complete =
			payload.referenceRate !== null &&
			payload.cpi !== null &&
			payload.bondYield !== null;
		if (complete) {
			await writeJsonCache(payload);
			return payload;
		}
		if (existing) {
			return { ...existing.value, stale: true, errors: payload.errors };
		}
		return payload;
	});
}
