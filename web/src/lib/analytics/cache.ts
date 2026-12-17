/** Small TTL cache shared by the analytics aggregates. */

import { mkdir, readFile, rename, writeFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { resolveDatabaseUrl } from "#/db/database-url";

type Entry = {
	value: unknown;
	expiresAt: number;
};

const store = new Map<string, Entry>();
const inflight = new Map<string, Promise<unknown>>();

/** Cache key includes every filter so different slices never collide. */
export function cacheKey(namespace: string, filters: object): string {
	const entries = Object.entries(filters)
		.filter(([, value]) => value !== undefined && value !== null)
		.sort(([a], [b]) => a.localeCompare(b));
	return `${namespace}:${JSON.stringify(entries)}`;
}

export async function cached<T>(
	key: string,
	ttlMs: number,
	load: () => Promise<T>,
): Promise<T> {
	const now = Date.now();
	const entry = store.get(key);
	if (entry && entry.expiresAt > now) return entry.value as T;
	if (entry) store.delete(key);

	const pending = inflight.get(key);
	if (pending) return pending as Promise<T>;

	const task = load()
		.then((value) => {
			store.set(key, { value, expiresAt: Date.now() + ttlMs });
			return value;
		})
		.finally(() => {
			inflight.delete(key);
		});
	inflight.set(key, task);
	return task as Promise<T>;
}

// Next to the database (the shared /data volume in production), not relative
// to the bundled module: after bundling import.meta.dirname points inside the
// container image, where the cache would silently vanish on every restart.
const JSON_CACHE_PATH = join(
	dirname(resolveDatabaseUrl()),
	"cache",
	"analytics-macro.json",
);

export type CachedJson<T> = {
	version?: number;
	savedAt: number;
	value: T;
} | null;

/** Bump when the cached payload shape changes. */
const CACHE_VERSION = 7;

export async function readJsonCache<T>(): Promise<CachedJson<T>> {
	try {
		const raw = await readFile(JSON_CACHE_PATH, "utf8");
		const parsed = JSON.parse(raw) as CachedJson<T>;
		if (!parsed || typeof parsed.savedAt !== "number") return null;
		if (parsed.savedAt > Date.now()) return null;
		if (parsed.version !== CACHE_VERSION) return null;
		return parsed;
	} catch {
		return null;
	}
}

export async function writeJsonCache<T>(value: T): Promise<void> {
	try {
		await mkdir(dirname(JSON_CACHE_PATH), { recursive: true });
		const tmp = `${JSON_CACHE_PATH}.${process.pid}.tmp`;
		await writeFile(
			tmp,
			JSON.stringify({ version: CACHE_VERSION, savedAt: Date.now(), value }),
			"utf8",
		);
		await rename(tmp, JSON_CACHE_PATH);
	} catch {
		// Cache writes are best-effort; the request already has its payload.
	}
}
