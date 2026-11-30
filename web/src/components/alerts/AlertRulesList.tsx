import {
	BellOffIcon,
	BellRingIcon,
	CopyIcon,
	PauseIcon,
	PencilIcon,
	PlayIcon,
	PlusIcon,
	Trash2Icon,
} from "lucide-react";
import { pluralPl } from "#/components/alerts/rule-utils";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import { Spinner } from "#/components/ui/spinner";
import { describeAlert } from "#/lib/alert-engine";
import type { AlertRuleDto } from "#/lib/alert-types";
import { cn } from "#/lib/utils";

function relativeTime(value: string | null): string {
	if (!value) return "jeszcze nie sprawdzano";
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return "nieznana data";
	const minutes = Math.round((date.getTime() - Date.now()) / 60_000);
	const formatter = new Intl.RelativeTimeFormat("pl-PL", { numeric: "auto" });
	if (Math.abs(minutes) < 60) return formatter.format(minutes, "minute");
	const hours = Math.round(minutes / 60);
	if (Math.abs(hours) < 24) return formatter.format(hours, "hour");
	return formatter.format(Math.round(hours / 24), "day");
}

function summaryOf(rule: AlertRuleDto): string {
	try {
		return describeAlert(rule.definition);
	} catch {
		return "Nie można opisać tej reguły.";
	}
}

export default function AlertRulesList({
	rules,
	selectedId,
	busyId,
	onSelect,
	onNew,
	onDuplicate,
	onToggle,
	onDelete,
}: {
	rules: AlertRuleDto[];
	selectedId: number | "new" | null;
	busyId: number | null;
	onSelect: (id: number) => void;
	onNew: () => void;
	onDuplicate: (rule: AlertRuleDto) => void;
	onToggle: (rule: AlertRuleDto) => void;
	onDelete: (rule: AlertRuleDto) => void;
}) {
	return (
		<Card className="gap-0 border-border/70 bg-card/75 py-0 backdrop-blur-sm">
			<CardHeader className="gap-2 border-b px-4 py-4">
				<div className="flex items-center justify-between gap-2">
					<CardTitle className="text-base">Twoje reguły</CardTitle>
					<Badge variant="outline">{rules.length}</Badge>
				</div>
				<CardDescription>
					Wybierz regułę do edycji albo utwórz nową.
				</CardDescription>
				<Button type="button" size="sm" onClick={onNew} className="h-10 w-full">
					<PlusIcon data-icon="inline-start" />
					Nowy alert
				</Button>
			</CardHeader>
			<CardContent className="flex flex-col gap-2 px-3 py-3">
				{rules.length === 0 && (
					<div className="flex flex-col items-center gap-2 rounded-lg border border-dashed px-4 py-8 text-center">
						<BellOffIcon className="size-6 text-muted-foreground" />
						<p className="text-sm font-medium">Brak reguł</p>
						<p className="text-xs leading-5 text-muted-foreground">
							Utwórz pierwszy alert, aby dostawać powiadomienia o nowych
							ofertach.
						</p>
					</div>
				)}
				{rules.map((rule) => {
					const selected = selectedId === rule.id;
					const busy = busyId === rule.id;
					return (
						<div
							key={rule.id}
							className={cn(
								"flex flex-col gap-2 rounded-lg border p-3 transition-colors",
								selected
									? "border-primary/60 bg-accent/40"
									: "border-border/70 bg-background/30 hover:border-border",
							)}
						>
							<button
								type="button"
								onClick={() => onSelect(rule.id)}
								className="flex flex-col gap-1.5 rounded-md text-left focus-visible:ring-[3px] focus-visible:ring-ring/50"
							>
								<div className="flex flex-wrap items-center gap-1.5">
									<Badge variant={rule.enabled ? "secondary" : "outline"}>
										{rule.enabled ? (
											<>
												<BellRingIcon />
												aktywny
											</>
										) : (
											<>
												<BellOffIcon />
												wstrzymany
											</>
										)}
									</Badge>
									{rule.emailEnabled && (
										<Badge variant="outline" className="text-[10px]">
											e-mail
										</Badge>
									)}
									{busy && <Spinner className="ml-auto" />}
								</div>
								<span className="text-sm leading-5 font-semibold">
									{rule.name}
								</span>
								<span className="line-clamp-2 text-xs leading-5 text-muted-foreground">
									{summaryOf(rule)}
								</span>
								<div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[9px] uppercase tracking-[0.1em] text-muted-foreground">
									<span>
										{rule.matchCount}{" "}
										{pluralPl(
											rule.matchCount,
											"dopasowanie",
											"dopasowania",
											"dopasowań",
										)}
									</span>
									{rule.unreadCount > 0 && (
										<Badge className="text-[9px]">
											{rule.unreadCount} nowych
										</Badge>
									)}
									<span>{relativeTime(rule.lastRunAt)}</span>
								</div>
							</button>
							<div className="flex items-center gap-1">
								<Button
									type="button"
									variant="ghost"
									size="icon-xs"
									onClick={() => onSelect(rule.id)}
									aria-label={`Edytuj alert ${rule.name}`}
									title="Edytuj"
								>
									<PencilIcon />
								</Button>
								<Button
									type="button"
									variant="ghost"
									size="icon-xs"
									onClick={() => onDuplicate(rule)}
									aria-label={`Duplikuj alert ${rule.name}`}
									title="Duplikuj"
									disabled={busy}
								>
									<CopyIcon />
								</Button>
								<Button
									type="button"
									variant="ghost"
									size="icon-xs"
									onClick={() => onToggle(rule)}
									aria-label={
										rule.enabled
											? `Wstrzymaj alert ${rule.name}`
											: `Wznów alert ${rule.name}`
									}
									title={rule.enabled ? "Wstrzymaj" : "Wznów"}
									disabled={busy}
								>
									{rule.enabled ? <PauseIcon /> : <PlayIcon />}
								</Button>
								<Button
									type="button"
									variant="ghost"
									size="icon-xs"
									onClick={() => onDelete(rule)}
									aria-label={`Usuń alert ${rule.name}`}
									title="Usuń"
									disabled={busy}
									className="ml-auto text-destructive hover:text-destructive"
								>
									<Trash2Icon />
								</Button>
							</div>
						</div>
					);
				})}
			</CardContent>
		</Card>
	);
}
