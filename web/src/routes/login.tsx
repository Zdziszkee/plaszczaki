import {
	createFileRoute,
	stripSearchParams,
	useNavigate,
	useRouter,
} from "@tanstack/react-router";
import {
	CircleAlertIcon,
	EyeIcon,
	EyeOffIcon,
	LockKeyholeIcon,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import { Field, FieldDescription, FieldLabel } from "#/components/ui/field";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import { authClient } from "#/lib/auth-client";

const DEFAULT_NEXT = "/";

type LoginSearch = {
	next: string;
};

function safeNextPath(value: unknown): string {
	if (
		typeof value !== "string" ||
		!value.startsWith("/") ||
		value.startsWith("//") ||
		value.includes("\\") ||
		Array.from(value).some(
			(character) =>
				character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
		)
	) {
		return DEFAULT_NEXT;
	}
	try {
		const url = new URL(value, "https://plaszczaki.local");
		if (url.origin !== "https://plaszczaki.local") return DEFAULT_NEXT;
		return `${url.pathname}${url.search}${url.hash}`;
	} catch {
		return DEFAULT_NEXT;
	}
}

export const Route = createFileRoute("/login")({
	validateSearch: (search: Record<string, unknown>): LoginSearch => ({
		next: safeNextPath(search.next),
	}),
	search: {
		// Keep the canonical login URL clean: drop `next` when it points home.
		middlewares: [stripSearchParams({ next: "/" })],
	},
	head: () => ({
		meta: [
			{ title: "Logowanie — Plaszczaki" },
			{ name: "robots", content: "noindex, nofollow" },
		],
	}),
	component: LoginPage,
});

function LoginPage() {
	const { next } = Route.useSearch();
	const navigate = useNavigate();
	const router = useRouter();
	const [email, setEmail] = useState("");
	const [password, setPassword] = useState("");
	const [showPassword, setShowPassword] = useState(false);
	const [submitting, setSubmitting] = useState(false);
	const [error, setError] = useState<string | null>(null);

	const submit = async (event: FormEvent<HTMLFormElement>) => {
		event.preventDefault();
		setSubmitting(true);
		setError(null);
		try {
			const result = await authClient.signIn.email({
				email: email.trim(),
				password,
			});
			if (result.error || !result.data) {
				throw new Error("Invalid credentials");
			}
			await router.invalidate();
			await navigate({ to: next, replace: true });
		} catch {
			setError("Nieprawidłowy e-mail lub hasło. Spróbuj ponownie.");
		} finally {
			setSubmitting(false);
		}
	};

	return (
		<main className="mx-auto flex min-h-dvh w-full max-w-md items-center px-4 pt-[calc(2rem+env(safe-area-inset-top))] pb-[calc(2rem+env(safe-area-inset-bottom))] max-sm:items-start sm:py-12">
			<Card className="w-full gap-0 border-border/70 bg-card/80 py-0 backdrop-blur-sm">
				<CardHeader className="gap-3 border-b px-4 py-5 sm:px-6 sm:py-6">
					<Badge
						variant="outline"
						className="w-fit font-mono uppercase tracking-[0.16em]"
					>
						<LockKeyholeIcon />
						Dostęp do serwisu
					</Badge>
					<CardTitle>
						<h1 className="text-2xl tracking-tight sm:text-3xl">Zaloguj się</h1>
					</CardTitle>
					<CardDescription className="leading-6">
						Cały serwis jest prywatny. Zaloguj się, aby przeglądać oferty i mapę
						oraz zarządzać alertami.
					</CardDescription>
				</CardHeader>
				<CardContent className="px-4 py-5 sm:px-6 sm:py-6">
					<form className="flex flex-col gap-5" onSubmit={submit}>
						{error && (
							<Alert variant="destructive">
								<CircleAlertIcon />
								<AlertDescription>{error}</AlertDescription>
							</Alert>
						)}
						<Field>
							<FieldLabel htmlFor="login-email">Adres e-mail</FieldLabel>
							<Input
								id="login-email"
								type="email"
								inputMode="email"
								autoComplete="email"
								placeholder="admin@example.com"
								value={email}
								onChange={(event) => setEmail(event.target.value)}
								required
								disabled={submitting}
							/>
						</Field>
						<Field>
							<FieldLabel htmlFor="login-password">Hasło</FieldLabel>
							<div className="relative">
								<Input
									id="login-password"
									type={showPassword ? "text" : "password"}
									autoComplete="current-password"
									placeholder="Twoje hasło"
									value={password}
									onChange={(event) => setPassword(event.target.value)}
									required
									minLength={8}
									disabled={submitting}
									className="pr-11"
								/>
								<Button
									type="button"
									variant="ghost"
									size="icon-sm"
									className="absolute top-1/2 right-1 size-9 -translate-y-1/2"
									aria-label={showPassword ? "Ukryj hasło" : "Pokaż hasło"}
									aria-pressed={showPassword}
									onClick={() => setShowPassword((current) => !current)}
									disabled={submitting}
								>
									{showPassword ? <EyeOffIcon /> : <EyeIcon />}
								</Button>
							</div>
							<FieldDescription>Minimum 8 znaków.</FieldDescription>
						</Field>
						<Button type="submit" size="lg" disabled={submitting}>
							{submitting ? (
								<Spinner />
							) : (
								<LockKeyholeIcon data-icon="inline-start" />
							)}
							{submitting ? "Logowanie…" : "Zaloguj się"}
						</Button>
					</form>
				</CardContent>
			</Card>
		</main>
	);
}
