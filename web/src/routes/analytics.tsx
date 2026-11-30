import { createFileRoute, redirect } from "@tanstack/react-router";
import type { AnalyticsSearch } from "#/lib/analytics/types";

/** English alias kept for shared links. */
export const Route = createFileRoute("/analytics")({
	beforeLoad: ({ search }) => {
		throw redirect({ to: "/analizy", search: search as AnalyticsSearch });
	},
});
