/** Shared predicates for the public listing endpoints. */

import { eq } from "drizzle-orm";
import { sourceCatalog } from "#/db/schema";

/**
 * Sources the public API may expose: implemented, present in the config and
 * enabled. Kept in one place so every listing endpoint filters the same way.
 */
export const publicSourceConditions = [
	eq(sourceCatalog.catalogPresent, true),
	eq(sourceCatalog.configEnabled, true),
	eq(sourceCatalog.catalogStatus, "implemented"),
];
