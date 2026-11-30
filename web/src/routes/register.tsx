import { createFileRoute, Link, useNavigate } from "@tanstack/react-router";
import {
	ArrowLeftIcon,
	BellRingIcon,
	CircleAlertIcon,
	EyeIcon,
	EyeOffIcon,
	UserPlusIcon,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { Alert, AlertDescription, AlertTitle } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardFooter,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import { Field, FieldDescription, FieldLabel } from "#/components/ui/field";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import { authClient } from "#/lib/auth-client";

export const Route = createFileRoute("/register")({
	head: () => ({
		meta: [
			{ title: "Rejestracja — Plaszczaki" },
			{ name: "robots", content: "noindex, nofollow" },
		],
	}),
	component: RegisterPage,
});

function RegisterPage() {
	const navigate = useNavigate();
	const [name, setName] = useState("");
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
			const result = await authClient.signUp.email({
				name: name.trim(),
				email: email.trim(),
				password,
			});
			if (result.error) {
				throw new Error(
					result.error.message || "Nie udało się utworzyć konta.",
				);
			}
			await navigate({ to: "/alerty", replace: true });
		} catch (unknownError) {
			const message = unknownError instanceof Error ? unknownError.message : "";
			if (/disabled|sign.?up/i.test(message)) {
				setError(
					"Publiczna rejestracja jest obecnie wyłączona. Skontaktuj się z administratorem serwisu, aby otrzymać konto.",
				);
			} else {
				setError(
					message ||
						"Nie udało się utworzyć konta. Sprawdź dane i spróbuj ponownie.",
				);
			}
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
						<BellRingIcon />
						Alerty ofert
					</Badge>
					<CardTitle>
						<h1 className="text-2xl tracking-tight sm:text-3xl">
							Utwórz konto
						</h1>
					</CardTitle>
					<CardDescription className="leading-6">
						Zapisuj reguły wyszukiwania i odbieraj powiadomienia o nowych
						ofertach dopasowanych do Twoich kryteriów.
					</CardDescription>
				</CardHeader>
				<CardContent className="flex flex-col gap-5 px-4 py-5 sm:px-6 sm:py-6">
					<Alert>
						<CircleAlertIcon />
						<AlertTitle>Rejestracja może być wyłączona</AlertTitle>
						<AlertDescription>
							Publiczne zakładanie kont jest dostępne tylko wtedy, gdy włączy je
							administrator serwisu. Jeśli formularz zwróci błąd, poproś go o
							konto.
						</AlertDescription>
					</Alert>
					<form className="flex flex-col gap-5" onSubmit={submit}>
						{error && (
							<Alert variant="destructive">
								<CircleAlertIcon />
								<AlertDescription>{error}</AlertDescription>
							</Alert>
						)}
						<Field>
							<FieldLabel htmlFor="register-name">Imię lub nazwa</FieldLabel>
							<Input
								id="register-name"
								type="text"
								autoComplete="name"
								placeholder="Jan Kowalski"
								value={name}
								onChange={(event) => setName(event.target.value)}
								required
								maxLength={120}
								disabled={submitting}
							/>
						</Field>
						<Field>
							<FieldLabel htmlFor="register-email">Adres e-mail</FieldLabel>
							<Input
								id="register-email"
								type="email"
								inputMode="email"
								autoComplete="email"
								placeholder="jan@example.com"
								value={email}
								onChange={(event) => setEmail(event.target.value)}
								required
								disabled={submitting}
							/>
						</Field>
						<Field>
							<FieldLabel htmlFor="register-password">Hasło</FieldLabel>
							<div className="relative">
								<Input
									id="register-password"
									type={showPassword ? "text" : "password"}
									autoComplete="new-password"
									placeholder="Minimum 8 znaków"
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
								<UserPlusIcon data-icon="inline-start" />
							)}
							{submitting ? "Tworzenie konta…" : "Utwórz konto"}
						</Button>
					</form>
				</CardContent>
				<CardFooter className="flex flex-col items-stretch gap-2 border-t px-4 py-4 sm:px-6">
					<p className="text-sm text-muted-foreground">
						Masz już konto?{" "}
						<Link
							to="/login"
							search={{ next: "/alerty" }}
							className="font-medium text-foreground underline underline-offset-4 hover:text-primary"
						>
							Zaloguj się
						</Link>
					</p>
					<Button asChild variant="ghost" size="sm" className="-ml-3 w-fit">
						<Link to="/">
							<ArrowLeftIcon data-icon="inline-start" />
							Wróć do strony głównej
						</Link>
					</Button>
				</CardFooter>
			</Card>
		</main>
	);
}
