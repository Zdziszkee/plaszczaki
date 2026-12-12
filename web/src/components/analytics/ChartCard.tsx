import { InfoIcon } from "lucide-react";
import type * as React from "react";
import { NativeSelect } from "#/components/alerts/native-select";
import { Badge } from "#/components/ui/badge";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import { ToggleGroup, ToggleGroupItem } from "#/components/ui/toggle-group";
import { cn } from "#/lib/utils";

export type ChartTable = {
	columns: string[];
	rows: (string | number)[][];
};

type ChartCardProps = {
	title: string;
	subtitle?: string;
	badge?: string;
	action?: React.ReactNode;
	hidden?: boolean;
	/** One or two sentences: how to read it and what the value implies. */
	interpretation: string;
	table?: ChartTable;
	children: React.ReactNode;
	className?: string;
};

export default function ChartCard({
	title,
	subtitle,
	badge,
	action,
	hidden,
	interpretation,
	table,
	children,
	className,
}: ChartCardProps) {
	if (hidden) return null;
	return (
		<Card className={cn("gap-4 py-5", className)}>
			<CardHeader className="gap-1 px-5">
				<div className="flex items-start justify-between gap-3">
					<CardTitle className="text-base">{title}</CardTitle>
					<div className="flex shrink-0 items-center gap-2">
						{action}
						{badge ? <Badge variant="secondary">{badge}</Badge> : null}
					</div>
				</div>
				{subtitle ? (
					<CardDescription className="text-xs">{subtitle}</CardDescription>
				) : null}
			</CardHeader>
			<CardContent className="flex flex-col gap-3 px-5">
				{children}
				<p className="flex gap-2 rounded-md border border-border/60 bg-muted/30 px-3 py-2 text-xs leading-relaxed text-muted-foreground">
					<InfoIcon className="mt-0.5 size-3.5 shrink-0" />
					<span>{interpretation}</span>
				</p>
				{table && table.rows.length > 0 ? (
					<details className="group">
						<summary className="cursor-pointer select-none text-xs text-muted-foreground hover:text-foreground">
							Pokaż dane
						</summary>
						<div className="mt-2 max-h-64 overflow-auto rounded-md border">
							<table className="w-full border-collapse text-xs">
								<thead className="sticky top-0 bg-card">
									<tr>
										{table.columns.map((column) => (
											<th
												key={column}
												className="border-b px-2 py-1.5 text-left font-medium text-muted-foreground"
											>
												{column}
											</th>
										))}
									</tr>
								</thead>
								<tbody>
									{table.rows.map((row) => (
										<tr
											key={row.map(String).join("|")}
											className="odd:bg-muted/20"
										>
											{row.map((cell, cellIndex) => (
												<td
													key={`${table.columns[cellIndex]}-${String(cell)}`}
													className="border-b border-border/50 px-2 py-1 tabular-nums last:text-right"
												>
													{cell}
												</td>
											))}
										</tr>
									))}
								</tbody>
							</table>
						</div>
					</details>
				) : null}
			</CardContent>
		</Card>
	);
}

export type ChartScopeValue = 1 | 3 | 6 | 12 | 36 | 60 | 120 | 0;

export const CHART_SCOPES: readonly {
	value: ChartScopeValue;
	label: string;
}[] = [
	{ value: 1, label: "1M" },
	{ value: 3, label: "3M" },
	{ value: 6, label: "6M" },
	{ value: 12, label: "1R" },
	{ value: 60, label: "5L" },
	{ value: 120, label: "10L" },
	{ value: 0, label: "Max" },
];

export function ChartScope({
	value,
	onChange,
	scopes = CHART_SCOPES,
}: {
	value: ChartScopeValue;
	onChange: (value: ChartScopeValue) => void;
	scopes?: readonly { value: ChartScopeValue; label: string }[];
}) {
	return (
		<ToggleGroup
			type="single"
			variant="outline"
			size="sm"
			spacing={1}
			value={String(value)}
			onValueChange={(next) => {
				if (next) onChange(Number(next) as ChartScopeValue);
			}}
			aria-label="Zakres czasu wykresu"
		>
			{scopes.map((scope) => (
				<ToggleGroupItem
					key={scope.value}
					value={String(scope.value)}
					className="px-2 text-[11px]"
				>
					{scope.label}
				</ToggleGroupItem>
			))}
		</ToggleGroup>
	);
}

export function ChartEmpty({ message }: { message: string }) {
	return (
		<div className="flex h-[260px] items-center justify-center rounded-md border border-dashed text-center text-xs text-muted-foreground">
			{message}
		</div>
	);
}

/** Year picker for cross-section charts: ``null`` means every year. */
export function ChartYearSelect({
	value,
	years,
	onChange,
}: {
	value: number | null;
	years: number[];
	onChange: (year: number | null) => void;
}) {
	const sorted = [...new Set(years)].sort((a, b) => b - a);
	return (
		<NativeSelect
			aria-label="Rok danych"
			className="h-7 w-auto text-xs"
			value={value === null ? "" : String(value)}
			onChange={(event) => {
				const next = event.target.value;
				onChange(next ? Number(next) : null);
			}}
		>
			<option value="">Wszystkie lata</option>
			{sorted.map((year) => (
				<option key={year} value={year}>
					{year}
				</option>
			))}
		</NativeSelect>
	);
}
