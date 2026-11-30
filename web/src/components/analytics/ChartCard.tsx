import { InfoIcon } from "lucide-react";
import type * as React from "react";
import { Badge } from "#/components/ui/badge";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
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

export function ChartEmpty({ message }: { message: string }) {
	return (
		<div className="flex h-[260px] items-center justify-center rounded-md border border-dashed text-center text-xs text-muted-foreground">
			{message}
		</div>
	);
}
