import {
	createFileRoute,
	Link,
	notFound,
	Outlet,
	redirect,
	useNavigate,
	useRouter,
} from "@tanstack/react-router";
import {
	ActivityIcon,
	HomeIcon,
	LogOutIcon,
	ShieldCheckIcon,
} from "lucide-react";
import { useState } from "react";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Button } from "#/components/ui/button";
import { Spinner } from "#/components/ui/spinner";
import { getAdminSession } from "#/lib/admin.functions";
import { authClient } from "#/lib/auth-client";
import { clearCurrentUser } from "#/lib/current-user";

export const Route = createFileRoute("/admin")({
	beforeLoad: async ({ location }) => {
		const session = await getAdminSession();
		if (!session.user) {
			throw redirect({
				to: "/login",
				search: { next: location.pathname },
			});
		}
		if (!session.isAdmin) throw notFound();
		if (location.pathname === "/admin") {
			throw redirect({ to: "/admin/scraper" });
		}
		return { adminSession: session };
	},
	head: () => ({
		meta: [
			{ title: "Administracja — Plaszczaki" },
			{ name: "robots", content: "noindex, nofollow" },
		],
	}),
	component: AdminLayout,
});

const NAV_ITEM_CLASS =
	"flex h-8 items-center gap-2 rounded-md px-2 text-sm text-muted-foreground transition-colors hover:bg-accent hover:text-accent-foreground";

function AdminLayout() {
	const { adminSession } = Route.useRouteContext();
	const router = useRouter();
	const navigate = useNavigate();
	const [signingOut, setSigningOut] = useState(false);
	const [error, setError] = useState<string | null>(null);

	const signOut = async () => {
		setSigningOut(true);
		setError(null);
		try {
			const result = await authClient.signOut();
			if (result.error) {
				throw new Error(result.error.message || "Nie udało się wylogować.");
			}
			clearCurrentUser();
			await router.invalidate();
			await navigate({
				to: "/login",
				search: { next: "/admin" },
				replace: true,
			});
		} catch {
			setError("Nie udało się wylogować. Spróbuj ponownie.");
		} finally {
			setSigningOut(false);
		}
	};

	return (
		<main className="w-full bg-sidebar">
			<div className="mx-auto flex w-full max-w-7xl flex-col gap-4 px-4 py-6 sm:px-6 sm:py-8 lg:flex-row lg:gap-6">
				<aside className="flex w-full shrink-0 flex-col gap-4 lg:w-60">
					<div className="flex flex-col gap-2">
						<div className="flex h-7 items-center gap-2 px-2">
							<ShieldCheckIcon className="size-4 text-muted-foreground" />
							<span className="text-3xs font-semibold uppercase tracking-[0.12em] text-muted-foreground">
								Panel administracyjny
							</span>
						</div>
						<nav className="flex flex-col gap-0.5">
							<Link
								to="/admin/scraper"
								className={NAV_ITEM_CLASS}
								activeProps={{
									className: "bg-accent font-medium text-accent-foreground",
								}}
							>
								<ActivityIcon className="size-4" />
								Monitor źródeł
							</Link>
							<Link to="/" className={NAV_ITEM_CLASS}>
								<HomeIcon className="size-4" />
								Wróć do serwisu
							</Link>
						</nav>
					</div>
					<div className="flex flex-col gap-2 border-t pt-4 lg:mt-auto">
						<span className="truncate px-2 text-xs text-muted-foreground">
							{adminSession.user.email}
						</span>
						<Button
							type="button"
							variant="outline"
							size="sm"
							className="justify-start"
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
				</aside>
				<section className="min-w-0 flex-1">
					{error && (
						<Alert variant="destructive" className="mb-4">
							<AlertDescription>{error}</AlertDescription>
						</Alert>
					)}
					<div className="rounded-xl border border-border/50 bg-card p-4 shadow-sm sm:p-6">
						<Outlet />
					</div>
				</section>
			</div>
		</main>
	);
}
