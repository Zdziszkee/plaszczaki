import { createFileRoute, redirect } from "@tanstack/react-router";

/**
 * The old per-lane schedule editor was superseded by the source-level monitor.
 * Keep the URL working for bookmarks and deep links.
 */
export const Route = createFileRoute("/admin/sources")({
	beforeLoad: () => {
		throw redirect({ to: "/admin/scraper" });
	},
});
