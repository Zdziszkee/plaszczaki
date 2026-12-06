import {
	createFileRoute,
	type ErrorComponentProps,
	useRouter,
} from "@tanstack/react-router";
import { CircleAlertIcon, RefreshCwIcon } from "lucide-react";
import ScraperMonitor from "#/components/admin/scraper/ScraperMonitor";
import { Alert, AlertDescription, AlertTitle } from "#/components/ui/alert";
import { Button } from "#/components/ui/button";
import { Skeleton } from "#/components/ui/skeleton";
import { getScraperMonitor } from "#/lib/scraper-monitor.functions";

const KPI_SLOTS = ["kpi-1", "kpi-2", "kpi-3", "kpi-4", "kpi-5", "kpi-6"];
const CARD_SLOTS = ["card-1", "card-2", "card-3", "card-4"];

export const Route = createFileRoute("/admin/scraper")({
	head: () => ({
		meta: [
			{ title: "Monitor źródeł — Plaszczaki" },
			{ name: "robots", content: "noindex, nofollow" },
		],
	}),
	loader: async () => {
		if (import.meta.env.SSR) {
			const { setResponseHeader } = await import(
				"@tanstack/react-start/server"
			);
			setResponseHeader("Cache-Control", "private, no-store");
			setResponseHeader("Pragma", "no-cache");
			setResponseHeader("Vary", "Cookie");
		}
		return await getScraperMonitor();
	},
	staleTime: 0,
	gcTime: 0,
	pendingMs: 150,
	pendingComponent: ScraperPending,
	errorComponent: ScraperError,
	component: ScraperPage,
});

function ScraperPage() {
	const monitor = Route.useLoaderData();
	return <ScraperMonitor monitor={monitor} />;
}

function ScraperPending() {
	return (
		<section className="flex flex-col gap-6" aria-label="Ładowanie monitora">
			<div className="flex flex-col gap-3">
				<Skeleton className="h-5 w-44" />
				<Skeleton className="h-9 w-80 max-w-full" />
				<Skeleton className="h-5 w-full max-w-xl" />
			</div>
			<div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
				{KPI_SLOTS.map((slot) => (
					<Skeleton key={slot} className="h-20 w-full rounded-xl" />
				))}
			</div>
			<Skeleton className="h-28 w-full rounded-xl" />
			<div className="grid gap-4 xl:grid-cols-2">
				{CARD_SLOTS.map((slot) => (
					<Skeleton key={slot} className="h-64 w-full rounded-xl" />
				))}
			</div>
			<span className="sr-only">Ładowanie monitora scrapera…</span>
		</section>
	);
}

function ScraperError({ error }: ErrorComponentProps) {
	const router = useRouter();
	return (
		<section className="flex flex-col gap-4">
			<Alert variant="destructive">
				<CircleAlertIcon />
				<AlertTitle>Nie udało się pobrać monitora źródeł</AlertTitle>
				<AlertDescription>
					{import.meta.env.DEV && error instanceof Error
						? error.message
						: "Odśwież stronę i spróbuj ponownie."}
				</AlertDescription>
			</Alert>
			<Button
				type="button"
				variant="outline"
				size="sm"
				className="w-fit"
				onClick={() => router.invalidate()}
			>
				<RefreshCwIcon data-icon="inline-start" />
				Spróbuj ponownie
			</Button>
		</section>
	);
}
