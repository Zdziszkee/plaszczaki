import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import {
	getGapAnalytics,
	getMacroAnalytics,
	getOffersAnalytics,
	getRcnAnalytics,
} from "./analytics.functions";
import type { AnalyticsSearch } from "./types";

const STALE_MS = 30 * 60 * 1000;

export const offersQueryOptions = (filters: AnalyticsSearch) =>
	queryOptions({
		queryKey: ["analytics", "offers", filters],
		queryFn: () => getOffersAnalytics({ data: filters }),
		staleTime: STALE_MS,
		placeholderData: keepPreviousData,
	});

export const rcnQueryOptions = (filters: AnalyticsSearch) =>
	queryOptions({
		queryKey: ["analytics", "rcn", filters],
		queryFn: () => getRcnAnalytics({ data: filters }),
		staleTime: STALE_MS,
		placeholderData: keepPreviousData,
	});

export const gapQueryOptions = (filters: AnalyticsSearch) =>
	queryOptions({
		queryKey: [
			"analytics",
			"gap",
			filters.months,
			filters.prices,
			filters.year,
		],
		queryFn: () => getGapAnalytics({ data: filters }),
		staleTime: STALE_MS,
		placeholderData: keepPreviousData,
	});

export const macroQueryOptions = () =>
	queryOptions({
		queryKey: ["analytics", "macro"],
		queryFn: () => getMacroAnalytics(),
		staleTime: 15 * 60 * 1000,
		retry: false,
	});
