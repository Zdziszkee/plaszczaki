#!/usr/bin/env bun
/**
 * Timer entry point for alert delivery.
 *
 * Bundled into the web image as `web/.output/alerts.mjs` and run by the
 * plaszczaki-alerts Quadlet. Prints a JSON summary for journald and exits
 * non-zero when the cycle itself could not run.
 */

import { runAlertCycle } from "#/lib/alert-worker.server";

async function main(): Promise<void> {
	const summary = await runAlertCycle();
	console.log(JSON.stringify(summary, null, 2));
}

try {
	await main();
	process.exit(0);
} catch (error) {
	const message =
		error instanceof Error ? (error.stack ?? error.message) : String(error);
	console.error(`alert cycle failed: ${message}`);
	process.exit(1);
}
