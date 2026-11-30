import { Link } from "@tanstack/react-router";
import {
	BellIcon,
	CheckCheckIcon,
	CheckIcon,
	ExternalLinkIcon,
	InboxIcon,
	MapIcon,
} from "lucide-react";
import { useState } from "react";
import ListingPreviewCard from "#/components/alerts/ListingPreviewCard";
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
import type { AlertNotificationDto } from "#/lib/alert-types";
import { cn } from "#/lib/utils";

type Filter = "all" | "unread";

function formatWhen(value: string): string {
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return "";
	return new Intl.DateTimeFormat("pl-PL", {
		dateStyle: "medium",
		timeStyle: "short",
	}).format(date);
}

export default function AlertInbox({
	notifications,
	unreadCount,
	busyId,
	markingAll,
	onMarkRead,
	onMarkAll,
}: {
	notifications: AlertNotificationDto[];
	unreadCount: number;
	busyId: number | null;
	markingAll: boolean;
	onMarkRead: (notification: AlertNotificationDto) => void;
	onMarkAll: () => void;
}) {
	const [filter, setFilter] = useState<Filter>("all");
	const visible =
		filter === "unread"
			? notifications.filter((notification) => notification.readAt === null)
			: notifications;

	return (
		<Card className="gap-0 border-border/70 bg-card/75 py-0 backdrop-blur-sm">
			<CardHeader className="gap-3 border-b px-4 py-4 sm:px-5 sm:py-5">
				<div className="flex flex-wrap items-center justify-between gap-2">
					<CardTitle className="flex items-center gap-2 text-xl">
						<InboxIcon className="size-5" />
						Skrzynka powiadomień
					</CardTitle>
					<div className="flex items-center gap-2">
						{unreadCount > 0 && <Badge>{unreadCount} nieprzeczytanych</Badge>}
						<Button
							type="button"
							variant="outline"
							size="sm"
							onClick={onMarkAll}
							disabled={unreadCount === 0 || markingAll}
						>
							{markingAll ? (
								<Spinner />
							) : (
								<CheckCheckIcon data-icon="inline-start" />
							)}
							Oznacz wszystkie
						</Button>
					</div>
				</div>
				<CardDescription>
					Nowe oferty dopasowane do Twoich reguł. Kliknij ofertę, aby zobaczyć
					ją na mapie, albo otwórz ją bezpośrednio w źródle.
				</CardDescription>
				<div className="flex flex-wrap gap-2">
					<Button
						type="button"
						variant={filter === "all" ? "secondary" : "ghost"}
						size="xs"
						aria-pressed={filter === "all"}
						onClick={() => setFilter("all")}
					>
						Wszystkie ({notifications.length})
					</Button>
					<Button
						type="button"
						variant={filter === "unread" ? "secondary" : "ghost"}
						size="xs"
						aria-pressed={filter === "unread"}
						onClick={() => setFilter("unread")}
					>
						Nieprzeczytane ({unreadCount})
					</Button>
				</div>
			</CardHeader>
			<CardContent className="flex flex-col gap-2 px-4 py-4">
				{visible.length === 0 && (
					<div className="flex flex-col items-center gap-2 rounded-lg border border-dashed px-4 py-12 text-center">
						<BellIcon className="size-7 text-muted-foreground" />
						<p className="text-sm font-medium">
							{filter === "unread"
								? "Wszystko przeczytane"
								: "Brak powiadomień"}
						</p>
						<p className="max-w-sm text-xs leading-5 text-muted-foreground">
							{filter === "unread"
								? "Nie masz nowych dopasowań. Wróć tu po kolejnym sprawdzeniu ofert."
								: "Gdy nowa oferta spełni Twoją regułę, pojawi się tutaj."}
						</p>
					</div>
				)}
				{visible.map((notification) => {
					const unread = notification.readAt === null;
					const busy = busyId === notification.id;
					return (
						<div
							key={notification.id}
							className={cn(
								"flex flex-col gap-2 rounded-lg border p-3",
								unread
									? "border-primary/40 bg-accent/25"
									: "border-border/70 bg-background/30",
							)}
						>
							<div className="flex flex-wrap items-center gap-2">
								<Badge variant="outline" className="font-mono text-[9px]">
									{notification.alertRuleName}
								</Badge>
								{unread ? (
									<Badge variant="secondary">nowe</Badge>
								) : (
									<Badge variant="outline">przeczytane</Badge>
								)}
								<span className="font-mono text-[9px] uppercase tracking-[0.1em] text-muted-foreground">
									{formatWhen(notification.createdAt)}
								</span>
								{busy && <Spinner className="ml-auto" />}
							</div>
							<ListingPreviewCard
								listing={notification.listing}
								showSourceLink={false}
								className="border-0 bg-transparent p-0 focus-within:ring-0 hover:bg-transparent"
							/>
							<div className="grid grid-cols-1 gap-2 sm:flex sm:flex-wrap sm:items-center">
								<Button
									asChild
									size="sm"
									variant="outline"
									className="w-full sm:w-auto"
								>
									<Link to="/map" search={{ listing: notification.listingId }}>
										<MapIcon data-icon="inline-start" />
										Pokaż na mapie
									</Link>
								</Button>
								<Button
									asChild
									size="sm"
									variant="outline"
									className="w-full sm:w-auto"
								>
									<a
										href={notification.listing.url}
										target="_blank"
										rel="noreferrer"
									>
										<ExternalLinkIcon data-icon="inline-start" />
										Otwórz ofertę
									</a>
								</Button>
								<Button
									type="button"
									size="sm"
									variant="ghost"
									onClick={() => onMarkRead(notification)}
									disabled={busy}
									className="w-full sm:ml-auto sm:w-auto"
								>
									{unread ? (
										<CheckIcon data-icon="inline-start" />
									) : (
										<BellIcon data-icon="inline-start" />
									)}
									{unread
										? "Oznacz jako przeczytane"
										: "Oznacz jako nieprzeczytane"}
								</Button>
							</div>
						</div>
					);
				})}
			</CardContent>
		</Card>
	);
}
