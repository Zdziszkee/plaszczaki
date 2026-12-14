import { Link, useNavigate, useRouter } from "@tanstack/react-router";
import {
	BarChart3Icon,
	BellRingIcon,
	CircleUserRoundIcon,
	HomeIcon,
	LogOutIcon,
	MapIcon,
	ShieldCheckIcon,
	TrendingDownIcon,
} from "lucide-react";
import { useState } from "react";
import { Button } from "#/components/ui/button";
import {
	DropdownMenu,
	DropdownMenuContent,
	DropdownMenuItem,
	DropdownMenuLabel,
	DropdownMenuSeparator,
	DropdownMenuTrigger,
} from "#/components/ui/dropdown-menu";
import { Spinner } from "#/components/ui/spinner";
import { authClient } from "#/lib/auth-client";
import ScraperStatusPill from "./ScraperStatusPill";
import ThemeToggle from "./ThemeToggle";

const NAV_LINKS = [
	{ to: "/", label: "Start", exact: true, icon: HomeIcon },
	{ to: "/map", label: "Mapa", exact: false, icon: MapIcon },
	{ to: "/analizy", label: "Analizy", exact: false, icon: BarChart3Icon },
	{ to: "/zmiany-cen", label: "Zmiany", exact: false, icon: TrendingDownIcon },
	{ to: "/alerty", label: "Alerty", exact: false, icon: BellRingIcon },
] as const;

function NavLinks({ className }: { className?: string }) {
	return (
		<div className={className}>
			{NAV_LINKS.map((link) => {
				const Icon = link.icon;
				return (
					<Button
						key={link.to}
						asChild
						variant="ghost"
						size="sm"
						className="w-full justify-center max-md:h-10 md:w-auto"
					>
						<Link
							to={link.to}
							activeOptions={{ exact: link.exact }}
							activeProps={{ className: "bg-accent text-accent-foreground" }}
						>
							<Icon data-icon="inline-start" />
							{link.label}
						</Link>
					</Button>
				);
			})}
		</div>
	);
}

export default function Header() {
	const { data: session, isPending } = authClient.useSession();
	const router = useRouter();
	const navigate = useNavigate();
	const [signingOut, setSigningOut] = useState(false);
	const role = (session?.user as { role?: string | null } | undefined)?.role;
	const isAdmin = (role ?? "")
		.split(",")
		.map((value) => value.trim())
		.includes("admin");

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
		<header className="sticky top-0 z-50 border-b bg-background/80 backdrop-blur-lg">
			<div className="mx-auto w-full max-w-5xl px-4 pt-[env(safe-area-inset-top)]">
				<nav className="flex items-center gap-2 py-2.5 md:py-3">
					<Button
						asChild
						variant="ghost"
						className="gap-2 px-2 font-semibold max-md:h-10"
					>
						<Link to="/">
							<span className="size-2 rounded-full bg-primary" />
							Plaszczaki
						</Link>
					</Button>
					<NavLinks className="hidden items-center gap-1 md:flex" />
					<div className="ml-auto flex items-center gap-1.5 sm:gap-2">
						{isPending && <span aria-hidden className="size-10 md:hidden" />}
						{session?.user && (
							<div className="hidden md:block">
								<ScraperStatusPill isAdmin={isAdmin} />
							</div>
						)}
						{session?.user && (
							<span className="hidden max-w-44 truncate text-xs text-muted-foreground lg:inline">
								{session.user.email}
							</span>
						)}
						{session?.user && (
							<Button
								type="button"
								variant="ghost"
								size="icon-sm"
								aria-label="Wyloguj"
								className="hidden md:inline-flex"
								onClick={signOut}
								disabled={signingOut}
							>
								{signingOut ? <Spinner /> : <LogOutIcon />}
							</Button>
						)}
						{session?.user && (
							<DropdownMenu>
								<DropdownMenuTrigger asChild>
									<Button
										variant="outline"
										size="icon-sm"
										className="size-10 md:hidden"
										aria-label="Menu konta"
									>
										<CircleUserRoundIcon />
									</Button>
								</DropdownMenuTrigger>
								<DropdownMenuContent align="end" className="w-64">
									<DropdownMenuLabel>
										<span className="block truncate text-sm font-medium">
											{session.user.email}
										</span>
										<span className="mt-0.5 block text-xs font-normal text-muted-foreground">
											{isAdmin ? "Administrator" : "Twoje konto"}
										</span>
									</DropdownMenuLabel>
									<DropdownMenuSeparator />
									{isAdmin && (
										<DropdownMenuItem asChild>
											<Link to="/admin/scraper">
												<ShieldCheckIcon />
												Panel administracyjny
											</Link>
										</DropdownMenuItem>
									)}
									<DropdownMenuItem asChild>
										<Link to="/alerty">
											<BellRingIcon />
											Alerty ofert
										</Link>
									</DropdownMenuItem>
									<DropdownMenuSeparator />
									<DropdownMenuItem
										variant="destructive"
										disabled={signingOut}
										onSelect={() => void signOut()}
									>
										{signingOut ? <Spinner /> : <LogOutIcon />}
										Wyloguj
									</DropdownMenuItem>
								</DropdownMenuContent>
							</DropdownMenu>
						)}
						<ThemeToggle />
					</div>
				</nav>
				<NavLinks className="grid grid-cols-3 gap-1 pb-2 md:hidden" />
			</div>
		</header>
	);
}
