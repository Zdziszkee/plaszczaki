import { RotateCcwIcon, SearchIcon } from "lucide-react";
import { NativeSelect } from "#/components/alerts/native-select";
import { Button } from "#/components/ui/button";
import { Input } from "#/components/ui/input";
import { type Filter, formatNumber } from "./utils";

export default function ScraperFilters({
	query,
	onQueryChange,
	filter,
	onFilterChange,
	onReset,
	visible,
	total,
}: {
	query: string;
	onQueryChange: (value: string) => void;
	filter: Filter;
	onFilterChange: (value: Filter) => void;
	onReset: () => void;
	visible: number;
	total: number;
}) {
	return (
		<div className="rounded-xl border bg-card/80 p-4 shadow-sm backdrop-blur">
			<div className="flex flex-wrap items-end gap-3">
				<div className="relative w-full sm:w-72">
					<SearchIcon className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
					<Input
						value={query}
						onChange={(event) => onQueryChange(event.target.value)}
						placeholder="Szukaj źródła, błędu, URL-a…"
						aria-label="Szukaj źródeł"
						className="pl-9"
					/>
				</div>
				<div className="flex w-full flex-col gap-1 sm:w-48">
					<span className="text-[11px] font-medium tracking-wide text-muted-foreground uppercase">
						Status
					</span>
					<NativeSelect
						aria-label="Filtr źródeł"
						value={filter}
						onChange={(event) => onFilterChange(event.target.value as Filter)}
					>
						<option value="active">Aktywne</option>
						<option value="all">Wszystkie</option>
						<option value="errors">Błędy</option>
						<option value="due">Do uruchomienia</option>
						<option value="paused">Wstrzymane</option>
						<option value="disabled">Wyłączone</option>
					</NativeSelect>
				</div>
				<Button
					type="button"
					variant="ghost"
					size="sm"
					onClick={onReset}
					className="sm:ml-auto"
				>
					<RotateCcwIcon data-icon="inline-start" />
					Reset
				</Button>
			</div>
			<p className="mt-3 text-xs text-muted-foreground">
				Widoczne{" "}
				<span className="font-mono text-foreground">
					{formatNumber(visible)}
				</span>{" "}
				z{" "}
				<span className="font-mono text-foreground">{formatNumber(total)}</span>{" "}
				źródeł
			</p>
		</div>
	);
}
