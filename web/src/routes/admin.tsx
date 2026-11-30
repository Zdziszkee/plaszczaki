import {
	createFileRoute,
	Link,
	notFound,
	Outlet,
	redirect,
	useNavigate,
	useRouter,
} from "@tanstack/react-router";
import { LogOutIcon, ShieldCheckIcon } from "lucide-react";
import { useState } from "react";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Spinner } from "#/components/ui/spinner";
import { getAdminSession } from "#/lib/admin.functions";
import { authClient } from "#/lib/auth-client";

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
		<main className="mx-auto w-full max-w-[1600px] px-4 py-6 sm:px-6 sm:py-10">
			<header className="flex flex-col gap-5 border-b border-border pb-6 lg:flex-row lg:items-center lg:justify-between">
				<div className="flex flex-col gap-3">
					<Badge
						variant="outline"
						className="w-fit font-mono uppercase tracking-[0.16em]"
					>
						<ShieldCheckIcon />
						Panel administracyjny
					</Badge>
					<div>
						<h1 className="text-2xl font-semibold tracking-tight sm:text-4xl">
							Zarządzanie scraperem
						</h1>
						<p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
							Sprawdzaj kondycję źródeł, harmonogramy i historię prób pobierania
							ogłoszeń.
						</p>
					</div>
				</div>
				<div className="flex flex-wrap items-center gap-2">
					<Button asChild variant="outline" size="sm">
						<Link
							to="/admin/scraper"
							activeProps={{ className: "bg-accent text-accent-foreground" }}
						>
							Przebieg
						</Link>
					</Button>
					<span className="hidden max-w-56 truncate text-xs text-muted-foreground sm:inline">
						{adminSession.user.email}
					</span>
					<Button
						type="button"
						variant="ghost"
						size="sm"
						className="hidden md:inline-flex"
						onClick={signOut}
						disabled={signingOut}
					>
						{signingOut ? <Spinner /> : <LogOutIcon data-icon="inline-start" />}
						Wyloguj
					</Button>
				</div>
			</header>
			{error && (
				<Alert variant="destructive" className="mt-5">
					<AlertDescription>{error}</AlertDescription>
				</Alert>
			)}
			<div className="pt-6">
				<Outlet />
			</div>
		</main>
	);
}
