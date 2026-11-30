import { Link, useNavigate, useRouter } from "@tanstack/react-router";
import { BellRingIcon, LogOutIcon, MapIcon } from "lucide-react";
import { useState } from "react";
import { Button } from "#/components/ui/button";
import { Spinner } from "#/components/ui/spinner";
import { authClient } from "#/lib/auth-client";
import ScraperStatusPill from "./ScraperStatusPill";
import ThemeToggle from "./ThemeToggle";

const NAV_LINKS = [
	{ to: "/", label: "Start", exact: true },
	{ to: "/map", label: "Mapa", exact: false },
	{ to: "/alerty", label: "Alerty ofert", exact: false },
] as const;

export default function Header() {
	const { data: session } = authClient.useSession();
	const router = useRouter();
	const navigate = useNavigate();
	const [signingOut, setSigningOut] = useState(false);
	const role = (session?.user as { role?: string | null } | undefined)?.role;
	const isAdmin =
		(role ?? "")
			.split(",")
			.map((value) => value.trim())
			.includes("admin") ?? false;

	const signOut = async () => {
		setSigningOut(true);
		try {
			await authClient.signOut();
			await router.invalidate();
			await navigate({ to: "/login", search: { next: "/" }, replace: true });
		} finally {
			setSigningOut(false);
		}
	};

	return (
		<header className="sticky top-0 z-50 border-b bg-background/80 px-4 backdrop-blur-lg">
			<nav className="mx-auto flex w-full max-w-5xl items-center gap-2 py-3">
				<Button asChild variant="ghost" className="gap-2 px-2 font-semibold">
					<Link to="/">
						<span className="size-2 rounded-full bg-primary" />
						Plaszczaki
					</Link>
				</Button>
				<div className="flex items-center gap-1">
					{NAV_LINKS.map((link) => (
						<Button key={link.to} asChild variant="ghost" size="sm">
							<Link
								to={link.to}
								activeOptions={{ exact: link.exact }}
								activeProps={{ className: "bg-accent text-accent-foreground" }}
							>
								{link.to === "/map" && <MapIcon data-icon="inline-start" />}
								{link.to === "/alerty" && (
									<BellRingIcon data-icon="inline-start" />
								)}
								{link.label}
							</Link>
						</Button>
					))}
				</div>
				<div className="ml-auto flex items-center gap-2">
					{session?.user && <ScraperStatusPill isAdmin={isAdmin} />}
					{session?.user && (
						<>
							<span className="hidden max-w-44 truncate text-xs text-muted-foreground sm:inline">
								{session.user.email}
							</span>
							<Button
								type="button"
								variant="ghost"
								size="icon-sm"
								aria-label="Wyloguj"
								onClick={signOut}
								disabled={signingOut}
							>
								{signingOut ? <Spinner /> : <LogOutIcon />}
							</Button>
						</>
					)}
					<ThemeToggle />
				</div>
			</nav>
		</header>
	);
}
