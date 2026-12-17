import { describe, expect, it } from "bun:test";
import { searchCacheKey, TtlCache } from "./query-cache";

describe("TtlCache", () => {
	it("returns cached values until the TTL expires", async () => {
		let calls = 0;
		const cache = new TtlCache<number>(10_000);
		const load = async () => {
			calls += 1;
			return 42;
		};
		expect(await cache.wrap("key", load)).toBe(42);
		expect(await cache.wrap("key", load)).toBe(42);
		expect(calls).toBe(1);
	});

	it("coalesces concurrent loads for the same key", async () => {
		let calls = 0;
		const cache = new TtlCache<string>(10_000);
		const load = async () => {
			calls += 1;
			await new Promise((resolve) => setTimeout(resolve, 5));
			return "value";
		};
		const [first, second] = await Promise.all([
			cache.wrap("key", load),
			cache.wrap("key", load),
		]);
		expect(first).toBe("value");
		expect(second).toBe("value");
		expect(calls).toBe(1);
	});

	it("evicts the oldest entry when full", () => {
		const cache = new TtlCache<number>(10_000, 2);
		cache.set("a", 1);
		cache.set("b", 2);
		cache.set("c", 3);
		expect(cache.get("a")).toBeUndefined();
		expect(cache.get("b")).toBe(2);
		expect(cache.get("c")).toBe(3);
	});
});

describe("searchCacheKey", () => {
	it("is order independent and can ignore params", () => {
		const first = new URLSearchParams("b=2&a=1&limit=10");
		const second = new URLSearchParams("a=1&limit=99&b=2");
		expect(searchCacheKey(first, ["limit"])).toBe(
			searchCacheKey(second, ["limit"]),
		);
		expect(searchCacheKey(first, ["limit"])).toBe("a=1&b=2");
	});
});
