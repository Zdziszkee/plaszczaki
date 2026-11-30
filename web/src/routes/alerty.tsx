import {
	createFileRoute,
	Link,
	redirect,
	useNavigate,
	useRouter,
} from "@tanstack/react-router";
import {
	BellRingIcon,
	CheckCircle2Icon,
	InboxIcon,
	ListIcon,
	LogOutIcon,
	MapIcon,
	PencilRulerIcon,
	SparklesIcon,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import AlertEditor from "#/components/alerts/AlertEditor";
import AlertInbox from "#/components/alerts/AlertInbox";
import AlertRulesList from "#/components/alerts/AlertRulesList";
import { cloneDefinition, pluralPl } from "#/components/alerts/rule-utils";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Spinner } from "#/components/ui/spinner";
import type {
	AlertDefinition,
	AlertNotificationDto,
	AlertRuleDto,
} from "#/lib/alert-types";
import {
	deleteAlert,
	getAlertsPageData,
	getCurrentUser,
	markAllNotificationsRead,
	markNotificationRead,
	toggleAlert,
} from "#/lib/alerts.functions";
import { authClient } from "#/lib/auth-client";
import { cn } from "#/lib/utils";

export const Route = createFileRoute("/alerty")({
	beforeLoad: async () => {
		const user = await getCurrentUser();
		if (!user) {
			throw redirect({ to: "/login", search: { next: "/alerty" } });
		}
		return { user };
	},
	loader: async () => getAlertsPageData(),
	head: () => ({
		meta: [
			{ title: "Alerty ofert — Plaszczaki" },
			{
				name: "description",
				content:
					"Twórz reguły alertów dla ofert nieruchomości i odbieraj powiadomienia o nowych dopasowaniach.",
			},
			{ name: "robots", content: "noindex, nofollow" },
		],
	}),
	component: AlertsPage,
});

type Tab = "editor" | "inbox";

type MobilePane = "rules" | "editor" | "inbox";

type DraftState = {
	definition: AlertDefinition;
	name: string;
	token: number;
};

function AlertsPage() {
	const data = Route.useLoaderData();
	const { user } = Route.useRouteContext();
	const router = useRouter();
	const navigate = useNavigate();
	const [selected, setSelected] = useState<number | "new">(
		data.rules[0]?.id ?? "new",
	);
	const [tab, setTab] = useState<Tab>("editor");
	const [mobilePane, setMobilePane] = useState<MobilePane>(
		data.rules.length > 0 ? "rules" : "editor",
	);
	const [draft, setDraft] = useState<DraftState | null>(null);
	const [busyRuleId, setBusyRuleId] = useState<number | null>(null);
	const [busyNotificationId, setBusyNotificationId] = useState<number | null>(
		null,
	);
	const [markingAll, setMarkingAll] = useState(false);
	const [signingOut, setSigningOut] = useState(false);
	const [message, setMessage] = useState<string | null>(null);
	const [editorVersion, setEditorVersion] = useState(0);
	const paneNavRef = useRef<HTMLDivElement>(null);
	const paneInitialized = useRef(false);

	const selectedRule: AlertRuleDto | null =
		typeof selected === "number"
			? (data.rules.find((rule) => rule.id === selected) ?? null)
			: null;

	useEffect(() => {
		if (!message) return;
		const timer = setTimeout(() => setMessage(null), 5000);
		return () => clearTimeout(timer);
	}, [message]);

	// biome-ignore lint/correctness/useExhaustiveDependencies: a pane change is the trigger
	useEffect(() => {
		if (!paneInitialized.current) {
			paneInitialized.current = true;
			return;
		}
		if (!window.matchMedia("(max-width: 1023px)").matches) return;
		paneNavRef.current?.scrollIntoView({ block: "start", behavior: "smooth" });
	}, [mobilePane]);

	const editorKey =
		selected === "new"
			? `new-${draft?.token ?? 0}-${editorVersion}`
			: `rule-${selectedRule?.id ?? 0}-${selectedRule?.updatedAt ?? ""}-${editorVersion}`;

	const startNew = () => {
		setDraft(null);
		setSelected("new");
		setTab("editor");
		setMobilePane("editor");
		setEditorVersion((version) => version + 1);
	};

	const duplicateRule = (rule: AlertRuleDto) => {
		setDraft({
			definition: cloneDefinition(rule.definition),
			name: `${rule.name} (kopia)`.slice(0, 80),
			token: Date.now(),
		});
		setSelected("new");
		setTab("editor");
		setMobilePane("editor");
	};

	const handleSaved = (id: number) => {
		setDraft(null);
		setSelected(id);
		setTab("editor");
		setMobilePane("editor");
		setMessage("Reguła alertu została zapisana.");
		setEditorVersion((version) => version + 1);
	};

	const handleCancel = () => {
		setDraft(null);
		const fallback = selected === "new" ? data.rules[0]?.id : selected;
		setSelected(fallback ?? "new");
		setMobilePane("rules");
		setEditorVersion((version) => version + 1);
	};

	const handleToggle = async (rule: AlertRuleDto) => {
		setBusyRuleId(rule.id);
		setMessage(null);
		try {
			await toggleAlert({ data: { id: rule.id, enabled: !rule.enabled } });
			await router.invalidate();
			setMessage(
				rule.enabled ? "Alert został wstrzymany." : "Alert został wznowiony.",
			);
		} catch {
			setMessage("Nie udało się zmienić stanu alertu.");
		} finally {
			setBusyRuleId(null);
		}
	};

	const handleDelete = async (rule: AlertRuleDto) => {
		const confirmed = window.confirm(
			`Usunąć alert „${rule.name}”? Powiązane powiadomienia również zostaną usunięte.`,
		);
		if (!confirmed) return;
		setBusyRuleId(rule.id);
		setMessage(null);
		try {
			await deleteAlert({ data: { id: rule.id } });
			await router.invalidate();
			if (selected === rule.id) {
				setSelected(
					data.rules.find((item) => item.id !== rule.id)?.id ?? "new",
				);
				setDraft(null);
			}
			setMessage("Alert został usunięty.");
		} catch {
			setMessage("Nie udało się usunąć alertu.");
		} finally {
			setBusyRuleId(null);
		}
	};

	const handleMarkRead = async (notification: AlertNotificationDto) => {
		setBusyNotificationId(notification.id);
		try {
			await markNotificationRead({
				data: { id: notification.id, read: notification.readAt === null },
			});
			await router.invalidate();
		} catch {
			setMessage("Nie udało się zaktualizować powiadomienia.");
		} finally {
			setBusyNotificationId(null);
		}
	};

	const handleMarkAll = async () => {
		setMarkingAll(true);
		try {
			await markAllNotificationsRead();
			await router.invalidate();
			setMessage("Wszystkie powiadomienia oznaczone jako przeczytane.");
		} catch {
			setMessage("Nie udało się oznaczyć powiadomień.");
		} finally {
			setMarkingAll(false);
		}
	};

	const signOut = async () => {
		setSigningOut(true);
		try {
			await authClient.signOut();
			await router.invalidate();
			await navigate({
				to: "/login",
				search: { next: "/alerty" },
				replace: true,
			});
		} catch {
			setMessage("Nie udało się wylogować.");
			setSigningOut(false);
		}
	};

	return (
		<main className="mx-auto w-full max-w-6xl px-4 py-8 sm:py-10">
			<header className="flex flex-col gap-5 border-b border-border pb-6">
				<div className="flex flex-col gap-3">
					<Badge
						variant="outline"
						className="w-fit font-mono uppercase tracking-[0.16em]"
					>
						<BellRingIcon />
						Alerty / powiadomienia
					</Badge>
					<h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
						Alerty ofert
					</h1>
					<p className="max-w-2xl text-sm leading-6 text-muted-foreground">
						Zdefiniuj kryteria nowych ofert i odbieraj powiadomienia, gdy coś
						pojawi się na mapie. Reguły możesz łączyć w grupy, wstrzymywać i
						duplikować.
					</p>
				</div>
				<div className="flex flex-wrap items-center gap-2">
					<Button asChild variant="outline" size="sm">
						<Link to="/map">
							<MapIcon data-icon="inline-start" />
							Mapa ofert
						</Link>
					</Button>
					<div className="ml-auto hidden flex-wrap items-center gap-2 lg:flex">
						<span className="max-w-56 truncate text-xs text-muted-foreground">
							{user.name} · {user.email}
						</span>
						<Button
							type="button"
							variant="ghost"
							size="sm"
							onClick={signOut}
							disabled={signingOut}
						>
							{signingOut ? (
								<Spinner />
							) : (
								<LogOutIcon data-icon="inline-start" />
							)}
							Wyloguj
						</Button>
					</div>
				</div>
			</header>

			{message && (
				<Alert className="mt-5">
					<CheckCircle2Icon />
					<AlertDescription>{message}</AlertDescription>
				</Alert>
			)}

			<div
				ref={paneNavRef}
				className="mt-5 grid scroll-mt-32 grid-cols-3 gap-1 rounded-lg border border-border/70 bg-card/60 p-1 lg:hidden"
			>
				<Button
					type="button"
					variant={mobilePane === "rules" ? "secondary" : "ghost"}
					size="sm"
					className="h-10 gap-1 px-1 text-xs"
					onClick={() => setMobilePane("rules")}
					aria-pressed={mobilePane === "rules"}
				>
					<ListIcon data-icon="inline-start" />
					Reguły
					<Badge variant="outline" className="ml-1 text-[10px]">
						{data.rules.length}
					</Badge>
				</Button>
				<Button
					type="button"
					variant={mobilePane === "editor" ? "secondary" : "ghost"}
					size="sm"
					className="h-10 gap-1 px-1 text-xs"
					onClick={() => {
						setTab("editor");
						setMobilePane("editor");
					}}
					aria-pressed={mobilePane === "editor"}
				>
					<PencilRulerIcon data-icon="inline-start" />
					Edytor
				</Button>
				<Button
					type="button"
					variant={mobilePane === "inbox" ? "secondary" : "ghost"}
					size="sm"
					className="h-10 gap-1 px-1 text-xs"
					onClick={() => {
						setTab("inbox");
						setMobilePane("inbox");
					}}
					aria-pressed={mobilePane === "inbox"}
				>
					<InboxIcon data-icon="inline-start" />
					Skrzynka
					{data.unreadCount > 0 && (
						<Badge className="ml-1">{data.unreadCount}</Badge>
					)}
				</Button>
			</div>

			<div className="mt-3 grid items-start gap-5 lg:mt-6 lg:grid-cols-[340px_minmax(0,1fr)]">
				<div
					className={cn(
						"lg:sticky lg:top-20",
						mobilePane !== "rules" && "max-lg:hidden",
					)}
				>
					<AlertRulesList
						rules={data.rules}
						selectedId={selected}
						busyId={busyRuleId}
						onSelect={(id) => {
							setDraft(null);
							setSelected(id);
							setTab("editor");
							setMobilePane("editor");
						}}
						onNew={startNew}
						onDuplicate={duplicateRule}
						onToggle={handleToggle}
						onDelete={handleDelete}
					/>
				</div>

				<div
					className={cn(
						"flex min-w-0 flex-col gap-4",
						mobilePane === "rules" && "max-lg:hidden",
					)}
				>
					<div className="hidden flex-wrap items-center gap-2 lg:flex">
						<Button
							type="button"
							variant={tab === "editor" ? "secondary" : "ghost"}
							size="sm"
							onClick={() => setTab("editor")}
							aria-pressed={tab === "editor"}
						>
							<PencilRulerIcon data-icon="inline-start" />
							Edytor reguł
						</Button>
						<Button
							type="button"
							variant={tab === "inbox" ? "secondary" : "ghost"}
							size="sm"
							onClick={() => setTab("inbox")}
							aria-pressed={tab === "inbox"}
						>
							<InboxIcon data-icon="inline-start" />
							Skrzynka
							{data.unreadCount > 0 && (
								<Badge className="ml-1">{data.unreadCount}</Badge>
							)}
						</Button>
						<span
							className={cn(
								"ml-auto hidden items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.12em] text-muted-foreground sm:flex",
							)}
						>
							<SparklesIcon className="size-3.5" />
							{data.rules.length}{" "}
							{pluralPl(data.rules.length, "reguła", "reguły", "reguł")} ·{" "}
							{data.unreadCount} nowych
						</span>
					</div>

					{tab === "editor" ? (
						<AlertEditor
							key={editorKey}
							rule={selectedRule}
							initialDefinition={draft?.definition}
							initialName={draft?.name}
							onSaved={handleSaved}
							onCancel={handleCancel}
						/>
					) : (
						<AlertInbox
							notifications={data.notifications}
							unreadCount={data.unreadCount}
							busyId={busyNotificationId}
							markingAll={markingAll}
							onMarkRead={handleMarkRead}
							onMarkAll={handleMarkAll}
						/>
					)}
				</div>
			</div>
		</main>
	);
}
