import { Link } from "@tanstack/react-router";
import { useServerFn } from "@tanstack/react-start";
import {
	AlertTriangleIcon,
	CheckCircle2Icon,
	LoaderCircleIcon,
	PauseCircleIcon,
} from "lucide-react";
import { useEffect, useState } from "react";
import { Badge } from "#/components/ui/badge";
import { getScraperStatus } from "#/lib/scraper-monitor.functions";
import type { ScraperStatusDto } from "#/lib/scraper-monitor-types";

const STATUS_STYLES: Record<
	ScraperStatusDto["status"],
	{ className: string; icon: typeof CheckCircle2Icon }
> = {
	ok: {
		className:
			"border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300",
		icon: CheckCircle2Icon,
	},
	warning: {
		className:
			"border-amber-500/30 bg-amber-500/10 text-amber-700 dark:text-amber-300",
		icon: PauseCircleIcon,
	},
	error: {
		className: "border-destructive/30 bg-destructive/10 text-destructive",
		icon: AlertTriangleIcon,
	},
	stalled: {
		className: "border-destructive/30 bg-destructive/10 text-destructive",
		icon: AlertTriangleIcon,
	},
};

export default function ScraperStatusPill({ isAdmin }: { isAdmin: boolean }) {
	const loadStatus = useServerFn(getScraperStatus);
	const [status, setStatus] = useState<ScraperStatusDto | null>(null);

	useEffect(() => {
		let active = true;
		const load = async () => {
			try {
				const next = await loadStatus();
				if (active) setStatus(next);
			} catch {
				if (active) {
					setStatus({
						status: "stalled",
						label: "Scraper: brak danych",
						lastCycleAt: null,
						lastCycleStatus: null,
						failed24h: 0,
						due: 0,
						paused: 0,
						running: 0,
						isAdmin,
					});
				}
			}
		};
		void load();
		const timer = window.setInterval(() => {
			if (!document.hidden) void load();
		}, 60_000);
		return () => {
			active = false;
			window.clearInterval(timer);
		};
	}, [isAdmin, loadStatus]);

	if (!status) {
		return (
			<Badge variant="outline" className="gap-1 text-[10px]">
				<LoaderCircleIcon className="animate-spin" />
				Scraper
			</Badge>
		);
	}

	const style = STATUS_STYLES[status.status];
	const Icon = style.icon;
	const detail = [
		status.lastCycleAt
			? `Ostatni cykl: ${new Date(status.lastCycleAt).toLocaleString("pl-PL", { timeZone: "Europe/Warsaw" })}`
			: "Brak zapisanego cyklu",
		`W toku: ${status.running}`,
		`Do uruchomienia: ${status.due}`,
		`Wstrzymane: ${status.paused}`,
		`Błędy 24 h: ${status.failed24h}`,
	].join(" · ");

	const pill = (
		<Badge
			variant="outline"
			className={`gap-1 text-[10px] ${style.className}`}
			title={detail}
		>
			<Icon />
			{status.label}
		</Badge>
	);

	return isAdmin || status.isAdmin ? (
		<Link to="/admin/scraper" aria-label="Otwórz monitor scrapera">
			{pill}
		</Link>
	) : (
		pill
	);
}
