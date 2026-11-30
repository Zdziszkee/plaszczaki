import { RefreshCwIcon } from "lucide-react";
import { Button } from "#/components/ui/button";
import { Spinner } from "#/components/ui/spinner";
import { cn } from "#/lib/utils";
import type { ListingsMode } from "./listings-types";

export default function ListingsStatus({
	enabled,
	loading,
	total,
	totalAll,
	mode,
	error,
	onRetry,
	onRefresh,
}: {
	enabled: boolean;
	loading: boolean;
	total: number;
	totalAll: number;
	mode: ListingsMode;
	error: string | null;
	onRetry: () => void;
	onRefresh: () => void;
}) {
	if (!enabled) return null;

	const showTotalAll = !(totalAll === 0 && loading);

	return (
		<div className="pointer-events-auto absolute bottom-[calc(4rem+env(safe-area-inset-bottom))] left-3 z-20 flex max-w-[calc(100vw-1.5rem)] flex-wrap items-center gap-2 rounded-md border bg-card/90 px-3 py-2 text-xs shadow-lg backdrop-blur md:bottom-16 md:left-4">
			{loading ? (
				<Spinner className="size-3.5" />
			) : (
				<span
					className={cn(
						"size-2 rounded-full",
						error
							? "bg-destructive"
							: total > 0
								? "bg-emerald-400"
								: "bg-muted-foreground",
					)}
				/>
			)}
			{error ? (
				<>
					<span className="text-destructive">Błąd wczytywania ofert</span>
					<Button variant="ghost" size="xs" onClick={onRetry}>
						Ponów
					</Button>
				</>
			) : (
				<>
					{showTotalAll && (
						<>
							<span className="hidden font-medium sm:inline">
								{totalAll.toLocaleString("pl-PL")} ofert łącznie
							</span>
							<span className="hidden text-muted-foreground sm:inline">·</span>
						</>
					)}
					<span className="whitespace-nowrap">
						{total.toLocaleString("pl-PL")} w widoku
					</span>
					{mode === "clusters" && total > 0 ? (
						<span className="hidden text-muted-foreground sm:inline">
							· zgrupowane
						</span>
					) : null}
				</>
			)}
			<Button
				variant="ghost"
				size="icon-xs"
				onClick={onRefresh}
				aria-label="Odśwież oferty"
			>
				<RefreshCwIcon className={loading ? "animate-spin" : undefined} />
			</Button>
		</div>
	);
}
