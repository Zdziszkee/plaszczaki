/**
 * Process-local cache for expensive read-only query results.
 *
 * The web server is a single long-lived process, so a short TTL absorbs the
 * repeated identical requests a map view makes while panning or zooming
 * (the same viewport is often fetched twice within a second). Entries are
 * evicted oldest-first once the cap is reached; values must be immutable
 * snapshots (the DTOs returned by the API handlers are).
 */
export class TtlCache<T> {
	private entries = new Map<string, { value: T; expiresAt: number }>();
	private inflight = new Map<string, Promise<T>>();

	constructor(
		private readonly ttlMs: number,
		private readonly maxEntries = 200,
	) {}

	get(key: string): T | undefined {
		const entry = this.entries.get(key);
		if (!entry) return undefined;
		if (entry.expiresAt <= Date.now()) {
			this.entries.delete(key);
			return undefined;
		}
		return entry.value;
	}

	set(key: string, value: T): void {
		if (this.entries.size >= this.maxEntries) {
			const oldest = this.entries.keys().next().value;
			if (oldest !== undefined) this.entries.delete(oldest);
		}
		this.entries.set(key, { value, expiresAt: Date.now() + this.ttlMs });
	}

	/** Return a cached value or run `load`, coalescing concurrent callers. */
	async wrap(key: string, load: () => Promise<T>): Promise<T> {
		const hit = this.get(key);
		if (hit !== undefined) return hit;
		const pending = this.inflight.get(key);
		if (pending) return pending;
		const promise = load()
			.then((value) => {
				this.set(key, value);
				return value;
			})
			.finally(() => this.inflight.delete(key));
		this.inflight.set(key, promise);
		return promise;
	}
}

/** Canonical cache key for a query string, optionally ignoring some params. */
export function searchCacheKey(
	search: URLSearchParams,
	ignore: readonly string[] = [],
): string {
	return [...search.entries()]
		.filter(([name]) => !ignore.includes(name))
		.sort(([a], [b]) => a.localeCompare(b))
		.map(([name, value]) => `${name}=${value}`)
		.join("&");
}
