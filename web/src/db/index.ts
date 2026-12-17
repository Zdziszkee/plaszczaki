import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { resolveDatabaseUrl } from "./database-url.ts";
import * as schema from "./schema.ts";

const sqlite = new Database(resolveDatabaseUrl());
sqlite.exec("PRAGMA journal_mode = WAL");
sqlite.exec("PRAGMA busy_timeout = 30000");
sqlite.exec("PRAGMA foreign_keys = ON");
sqlite.exec("PRAGMA synchronous = NORMAL");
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

export const db = drizzle(sqlite, { schema });
