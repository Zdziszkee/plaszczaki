import { createFileRoute, redirect } from "@tanstack/react-router";

/**
 * Legacy offers URL. Scoring was removed, so this route now sends visitors to
 * the alerts page, which is the supported way to follow offers.
 */
export const Route = createFileRoute("/oferty")({
	beforeLoad: () => {
		throw redirect({ to: "/alerty" });
	},
});
