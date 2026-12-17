import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { foldedListingHaystack } from "#/lib/listing-filters";
import { resolveDatabaseUrl } from "./database-url.ts";
import * as schema from "./schema.ts";

const sqlite = new Database(resolveDatabaseUrl());
sqlite.exec("PRAGMA journal_mode = WAL");
sqlite.exec("PRAGMA busy_timeout = 30000");
sqlite.exec("PRAGMA foreign_keys = ON");
sqlite.exec("PRAGMA synchronous = NORMAL");
// The defaults (2 MB page cache, no mmap) make every listing scan hit disk on
// a 6.5 GB database. The server has 7.7 GB RAM, shared with the scraper.
sqlite.exec("PRAGMA cache_size = -131072");
sqlite.exec("PRAGMA mmap_size = 1073741824");
sqlite.exec("PRAGMA temp_store = MEMORY");
// Bound the write-ahead log. A long-lived reader can hold an old snapshot for
// hours, which stops SQLite from resetting the WAL; without a size limit it
// grows without bound (it once reached 4.5 GB and filled the server disk).
sqlite.exec("PRAGMA journal_size_limit = 67108864");
// A passive checkpoint never blocks readers or writers; it merges whatever the
// current readers allow into the database so the log stays small.
const checkpointTimer = setInterval(() => {
	try {
		sqlite.exec("PRAGMA wal_checkpoint(PASSIVE)");
	} catch {
		// A busy database is fine: the next tick retries.
	}
}, 5 * 60_000);
checkpointTimer.unref();

/**
 * Full-text mirror of the folded search haystack. A plain scan folds every
 * listing on each keystroke query (~2 s on the full database); the index
 * answers the same tokens in milliseconds. Triggers keep it current for
 * writes from both the web app and the Python scraper. Falls back to the scan
 * when the bundled SQLite lacks FTS5.
 */
function ensureSearchIndex(): boolean {
	try {
		const existed =
			sqlite
				.query(
					"SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'listing_search'",
				)
				.get() !== null;
		sqlite.transaction(() => {
			sqlite.exec(
				"CREATE VIRTUAL TABLE IF NOT EXISTS listing_search USING fts5(haystack, content = '', tokenize = 'unicode61')",
			);
			sqlite.exec(`CREATE TRIGGER IF NOT EXISTS listing_search_insert AFTER INSERT ON listing BEGIN
				INSERT INTO listing_search(rowid, haystack) VALUES (new.id, ${foldedListingHaystack("new")});
			END`);
			sqlite.exec(`CREATE TRIGGER IF NOT EXISTS listing_search_delete AFTER DELETE ON listing BEGIN
				INSERT INTO listing_search(listing_search, rowid, haystack) VALUES ('delete', old.id, ${foldedListingHaystack("old")});
			END`);
			sqlite.exec(`CREATE TRIGGER IF NOT EXISTS listing_search_update
				AFTER UPDATE OF title, external_id, address_text, city, street, district, commune,
					county, voivodeship, parcel_id ON listing BEGIN
				INSERT INTO listing_search(listing_search, rowid, haystack) VALUES ('delete', old.id, ${foldedListingHaystack("old")});
				INSERT INTO listing_search(rowid, haystack) VALUES (new.id, ${foldedListingHaystack("new")});
			END`);
			if (!existed) {
				sqlite.exec(
					`INSERT INTO listing_search(rowid, haystack) SELECT id, ${foldedListingHaystack("")} FROM listing`,
				);
			}
		})();
		return true;
	} catch (error) {
		console.error(
			"listing search index unavailable, falling back to scans",
			error,
		);
		return false;
	}
}

export const searchIndexEnabled = ensureSearchIndex();

export const db = drizzle(sqlite, { schema });
