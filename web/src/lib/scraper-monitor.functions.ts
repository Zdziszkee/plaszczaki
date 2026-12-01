import { createServerFn } from "@tanstack/react-start";
import {
	adminSessionData,
	prepareAdminResponse,
	requireAdmin,
} from "#/lib/admin-auth.server";
import {
	getScraperMonitorData,
	getScraperStatusData,
} from "#/lib/scraper-monitor.server";
import type {
	ScraperMonitorDto,
	ScraperStatusDto,
} from "#/lib/scraper-monitor-types";

export type {
	ScraperMonitorDto,
	ScraperStatusDto,
} from "#/lib/scraper-monitor-types";

export const getScraperStatus = createServerFn({ method: "GET" }).handler(
	async (): Promise<ScraperStatusDto> => {
		prepareAdminResponse("GET");
		const session = await adminSessionData();
		return { ...getScraperStatusData(), isAdmin: session.isAdmin };
	},
);

export const getScraperMonitor = createServerFn({ method: "GET" }).handler(
	async (): Promise<ScraperMonitorDto> => {
		prepareAdminResponse("GET");
		await requireAdmin();
		return getScraperMonitorData();
	},
);
