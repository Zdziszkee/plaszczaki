import { Database } from "bun:sqlite";
import { describe, expect, test } from "bun:test";
import { sql } from "drizzle-orm";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { representativeListingIds } from "./offers-dedupe";

type Row = {
	id: number;
	canonical_key: string | null;
	price_pln: number | null;
	area_m2: number | null;
	land_area_m2: number | null;
	last_seen_at: number;
	city: string | null;
};

function database(rows: Row[]) {
	const client = new Database(":memory:");
	client.exec(`
		create table listing (
			id integer primary key,
			canonical_key text,
			price_pln integer,
			area_m2 real,
			land_area_m2 real,
			last_seen_at integer not null,
			city text
		)
	`);
	const insert = client.prepare(
		`insert into listing
			(id, canonical_key, price_pln, area_m2, land_area_m2, last_seen_at, city)
		 values (?, ?, ?, ?, ?, ?, ?)`,
	);
	for (const row of rows) {
		insert.run(
			row.id,
			row.canonical_key,
			row.price_pln,
			row.area_m2,
			row.land_area_m2,
			row.last_seen_at,
			row.city,
		);
	}
	return drizzle(client);
}

function row(id: number, overrides: Partial<Row> = {}): Row {
	return {
		id,
		canonical_key: `key-${id}`,
		price_pln: 500_000,
		area_m2: 50,
		land_area_m2: null,
		last_seen_at: 100,
		city: "Kraków",
		...overrides,
	};
}

async function representativeIds(rows: Row[]): Promise<number[]> {
	const db = database(rows);
	const result = await db.all(
		sql`select id from (${representativeListingIds()}) order by id`,
	);
	return (result as unknown as { id: number }[]).map((entry) => entry.id);
}

describe("offers deduplication", () => {
	test("keeps one row per canonical key", async () => {
		expect(
			await representativeIds([
				row(1, { canonical_key: "a" }),
				row(2, { canonical_key: "b" }),
			]),
		).toEqual([1, 2]);
	});

	test("prefers a row with price and area over a fresher bare duplicate", async () => {
		expect(
			await representativeIds([
				row(1, { canonical_key: "k", last_seen_at: 100 }),
				row(2, {
					canonical_key: "k",
					price_pln: null,
					area_m2: null,
					last_seen_at: 200,
				}),
			]),
		).toEqual([1]);
	});

	test("treats land area as area for plots", async () => {
		expect(
			await representativeIds([
				row(1, {
					canonical_key: "k",
					price_pln: 200_000,
					area_m2: null,
					land_area_m2: 800,
					last_seen_at: 100,
				}),
				row(2, {
					canonical_key: "k",
					price_pln: 200_000,
					area_m2: null,
					land_area_m2: null,
					last_seen_at: 200,
				}),
			]),
		).toEqual([1]);
	});

	test("prefers the most recently seen complete row", async () => {
		expect(
			await representativeIds([
				row(1, { canonical_key: "k", last_seen_at: 100 }),
				row(2, { canonical_key: "k", last_seen_at: 200 }),
			]),
		).toEqual([2]);
	});

	test("breaks last_seen ties by the highest id", async () => {
		expect(
			await representativeIds([
				row(1, { canonical_key: "k", last_seen_at: 100 }),
				row(2, { canonical_key: "k", last_seen_at: 100 }),
			]),
		).toEqual([2]);
	});

	test("never folds keyless rows together", async () => {
		expect(
			await representativeIds([
				row(1, { canonical_key: null }),
				row(2, { canonical_key: null }),
			]),
		).toEqual([1, 2]);
	});

	test("joins back to the listing row it represents", async () => {
		const db = database([
			row(1, { canonical_key: "k", city: "Kraków", last_seen_at: 200 }),
			row(2, { canonical_key: "k", city: "Tarnów", last_seen_at: 100 }),
			row(3, { canonical_key: "j", city: "Tarnów" }),
		]);
		const result = await db.all(sql`
			select listing.id
			from listing
			inner join (${representativeListingIds()}) as reps on reps.id = listing.id
			where listing.city = 'Kraków'
			order by listing.id
		`);
		expect(
			(result as unknown as { id: number }[]).map((entry) => entry.id),
		).toEqual([1]);
	});
});
