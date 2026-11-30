import {
	createFileRoute,
	type ErrorComponentProps,
	useRouter,
} from "@tanstack/react-router";
import { CircleAlertIcon, RefreshCwIcon } from "lucide-react";
import SourcesAdmin from "#/components/admin/SourcesAdmin";
import { Alert, AlertDescription, AlertTitle } from "#/components/ui/alert";
import { Button } from "#/components/ui/button";
import { Skeleton } from "#/components/ui/skeleton";
import { listAdminSources } from "#/lib/source-admin.functions";

const SUMMARY_SLOTS = [
	"summary-1",
	"summary-2",
	"summary-3",
	"summary-4",
	"summary-5",
];
const ROW_SLOTS = ["row-1", "row-2", "row-3", "row-4", "row-5", "row-6"];

export const Route = createFileRoute("/admin/sources")({
	head: () => ({
		meta: [
			{ title: "Źródła scrapera — Plaszczaki" },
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
		return await listAdminSources();
	},
	staleTime: 0,
	gcTime: 0,
	pendingMs: 150,
	pendingComponent: AdminSourcesPending,
	errorComponent: AdminSourcesError,
	component: AdminSourcesPage,
});

function AdminSourcesPage() {
	const sources = Route.useLoaderData();
	return <SourcesAdmin sources={sources} />;
}

function AdminSourcesPending() {
	return (
		<section
			className="flex flex-col gap-6"
			aria-label="Ładowanie źródeł scrapera"
		>
			<div className="flex flex-col gap-3">
				<Skeleton className="h-3 w-40" />
				<Skeleton className="h-9 w-72 max-w-full" />
				<Skeleton className="h-5 w-full max-w-xl" />
			</div>
			<div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
				{SUMMARY_SLOTS.map((slot) => (
					<Skeleton key={slot} className="h-28 w-full" />
				))}
			</div>
			<Skeleton className="h-20 w-full" />
			<div className="overflow-hidden rounded-xl border border-border">
				<Skeleton className="h-12 w-full rounded-none" />
				{ROW_SLOTS.map((slot) => (
					<Skeleton
						key={slot}
						className="h-24 w-full rounded-none border-t border-border"
					/>
				))}
			</div>
			<span className="sr-only">Ładowanie źródeł scrapera…</span>
		</section>
	);
}

function AdminSourcesError({ error }: ErrorComponentProps) {
	const router = useRouter();
	return (
		<section className="flex flex-col gap-4">
			<Alert variant="destructive">
				<CircleAlertIcon />
				<AlertTitle>Nie udało się pobrać źródeł</AlertTitle>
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
