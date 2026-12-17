import { useRouter } from "@tanstack/react-router";
import {
	BellIcon,
	CircleAlertIcon,
	EyeIcon,
	RotateCcwIcon,
	SaveIcon,
	SparklesIcon,
	XIcon,
} from "lucide-react";
import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import AlertRuleBuilder from "#/components/alerts/AlertRuleBuilder";
import ListingPreviewCard from "#/components/alerts/ListingPreviewCard";
import {
	countConditions,
	createDefaultDefinition,
	isDefinitionComplete,
	OPERATOR_LABELS,
	pluralPl,
} from "#/components/alerts/rule-utils";
import { Alert, AlertDescription, AlertTitle } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import { Checkbox } from "#/components/ui/checkbox";
import { Field, FieldDescription, FieldLabel } from "#/components/ui/field";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import { describeAlert } from "#/lib/alert-engine";
import type {
	AlertDefinition,
	AlertPreviewResult,
	AlertRuleDto,
} from "#/lib/alert-types";
import {
	AlertValidationError,
	validateAlertDefinition,
} from "#/lib/alert-validation";
import { previewAlert, saveAlert } from "#/lib/alerts.functions";

function messageOf(error: unknown, fallback: string): string {
	if (error instanceof Error && error.message) return error.message;
	return fallback;
}

function humanizeValidation(error: AlertValidationError): string {
	const rawMessage =
		error.path && error.message.startsWith(`${error.path}: `)
			? error.message.slice(error.path.length + 2)
			: error.message;
	const operator = rawMessage.match(/^operator (\w+) wymaga wartości$/);
	if (operator?.[1]) {
		const label =
			OPERATOR_LABELS[operator[1] as keyof typeof OPERATOR_LABELS] ??
			operator[1];
		return `Uzupełnij wartość dla operatora „${label}”.`;
	}
	const replacements: Array<[RegExp, string]> = [
		[/^tekst nie może być pusty$/, "Uzupełnij pole tekstowe."],
		[/^tablica nie może być pusta$/, "Wybierz co najmniej jedną wartość."],
		[
			/^grupa not musi mieć dokładnie jedno dziecko$/,
			"Grupa NIE wymaga dokładnie jednego elementu.",
		],
		[
			/^oczekiwano wartości logicznej true\/false$/,
			"Wybierz wartość tak lub nie.",
		],
		[/^oczekiwano skończonej liczby$/, "Podaj poprawną liczbę."],
		[/^operator (\w+) wymaga wartości$/, "Uzupełnij wartość warunku."],
		[
			/^operator between wymaga wartości początkowej$/,
			"Operator „pomiędzy” wymaga wartości początkowej.",
		],
		[
			/^operator between wymaga wartości końcowej$/,
			"Operator „pomiędzy” wymaga wartości końcowej.",
		],
		[
			/^operator between nie jest dostępny dla tego pola$/,
			"Operator „pomiędzy” nie jest dostępny dla tego pola.",
		],
		[/^nieznane pole (.+)$/, "Reguła zawiera nieznane pole ($1)."],
	];
	for (const [pattern, replacement] of replacements) {
		if (pattern.test(rawMessage)) {
			return rawMessage.replace(pattern, replacement);
		}
	}
	const element = error.path.match(/children\[(\d+)\]/);
	const prefix = element?.[1] ? `Element ${Number(element[1]) + 1}: ` : "";
	return `${prefix}${rawMessage}`;
}

function formatDateTime(value: string | null): string | null {
	if (!value) return null;
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return new Intl.DateTimeFormat("pl-PL", {
		dateStyle: "medium",
		timeStyle: "short",
	}).format(date);
}

export type AlertEditorProps = {
	rule: AlertRuleDto | null;
	initialDefinition?: AlertDefinition;
	initialName?: string;
	onSaved: (id: number, created: boolean) => void;
	onCancel: () => void;
};

type PreviewState = "idle" | "loading" | "incomplete" | "error";

export default function AlertEditor({
	rule,
	initialDefinition,
	initialName,
	onSaved,
	onCancel,
}: AlertEditorProps) {
	const router = useRouter();
	const baseline = useMemo(
		() => ({
			name: rule?.name ?? initialName ?? "",
			definition:
				rule?.definition ?? initialDefinition ?? createDefaultDefinition(),
			enabled: rule?.enabled ?? true,
			emailEnabled: rule?.emailEnabled ?? true,
		}),
		[rule, initialDefinition, initialName],
	);

	const [name, setName] = useState(baseline.name);
	const [definition, setDefinition] = useState<AlertDefinition>(
		baseline.definition,
	);
	const [enabled, setEnabled] = useState(baseline.enabled);
	const [emailEnabled, setEmailEnabled] = useState(baseline.emailEnabled);
	const [issues, setIssues] = useState<string[]>([]);
	const [saveError, setSaveError] = useState<string | null>(null);
	const [saving, setSaving] = useState(false);
	const [preview, setPreview] = useState<AlertPreviewResult | null>(null);
	const [previewState, setPreviewState] = useState<PreviewState>("incomplete");
	const previewRequest = useRef(0);
	const baselineKey = useMemo(
		() => JSON.stringify(baseline.definition),
		[baseline],
	);

	const summary = useMemo(() => {
		try {
			return describeAlert(definition);
		} catch {
			return "Nie można opisać tej reguły.";
		}
	}, [definition]);

	const conditionCount = countConditions(definition);
	const complete = isDefinitionComplete(definition);
	const lastRun = formatDateTime(rule?.lastRunAt ?? null);

	useEffect(() => {
		const requestId = previewRequest.current + 1;
		previewRequest.current = requestId;

		if (conditionCount === 0) {
			setPreview(null);
			setPreviewState("incomplete");
			return;
		}

		let normalized: AlertDefinition;
		try {
			normalized = validateAlertDefinition(definition);
		} catch {
			setPreview(null);
			setPreviewState("incomplete");
			return;
		}

		// An untouched rule needs no live preview: it scans every listing
		// server-side (~3 s on the full database) and its result is already
		// known from the saved matches.
		if (JSON.stringify(normalized) === baselineKey) {
			setPreview(null);
			setPreviewState("idle");
			return;
		}

		setPreviewState("loading");

		const timer = setTimeout(() => {
			void previewAlert({ data: { definition: normalized } })
				.then((result) => {
					if (previewRequest.current !== requestId) return;
					setPreview(result);
					setPreviewState("idle");
				})
				.catch(() => {
					if (previewRequest.current !== requestId) return;
					setPreview(null);
					setPreviewState("error");
				});
		}, 350);

		return () => {
			clearTimeout(timer);
			// Ignore a response that arrives after unmount or a newer edit.
			if (previewRequest.current === requestId) previewRequest.current += 1;
		};
	}, [definition, conditionCount, baselineKey]);

	const submit = async (event: FormEvent<HTMLFormElement>) => {
		event.preventDefault();
		setIssues([]);
		setSaveError(null);

		const trimmedName = name.trim();
		if (!trimmedName) {
			setIssues(["Podaj nazwę alertu."]);
			return;
		}

		let normalized: AlertDefinition;
		try {
			normalized = validateAlertDefinition(definition);
		} catch (error) {
			if (error instanceof AlertValidationError) {
				setIssues([humanizeValidation(error)]);
			} else {
				setSaveError(messageOf(error, "Reguła alertu jest nieprawidłowa."));
			}
			return;
		}

		if (normalized.conditions.length === 0) {
			setIssues(["Dodaj co najmniej jeden warunek."]);
			return;
		}

		setSaving(true);
		try {
			const result = await saveAlert({
				data: {
					...(rule ? { id: rule.id } : {}),
					name: trimmedName,
					definition: normalized,
					enabled,
					emailEnabled,
				},
			});
			await router.invalidate();
			onSaved(result.id, !rule);
		} catch (error) {
			setSaveError(
				messageOf(error, "Nie udało się zapisać alertu. Spróbuj ponownie."),
			);
		} finally {
			setSaving(false);
		}
	};

	const reset = () => {
		setName(baseline.name);
		setDefinition(baseline.definition);
		setEnabled(baseline.enabled);
		setEmailEnabled(baseline.emailEnabled);
		setIssues([]);
		setSaveError(null);
	};

	return (
		<form className="flex flex-col gap-5" onSubmit={submit}>
			<Card className="gap-0 border-border/70 bg-card/75 py-0 backdrop-blur-sm">
				<CardHeader className="gap-3 border-b px-4 py-4 sm:px-5 sm:py-5">
					<div className="flex flex-wrap items-center gap-2">
						<Badge
							variant="outline"
							className="font-mono text-[10px] uppercase tracking-[0.14em]"
						>
							<BellIcon />
							{rule ? "Edycja alertu" : "Nowy alert"}
						</Badge>
						<Badge variant={enabled ? "secondary" : "outline"}>
							{enabled ? "aktywny" : "wstrzymany"}
						</Badge>
						{rule && (
							<span className="font-mono text-[10px] uppercase tracking-[0.12em] text-muted-foreground">
								#{rule.id}
							</span>
						)}
					</div>
					<div>
						<CardTitle>
							<h2 className="text-xl tracking-tight sm:text-2xl">
								{rule ? rule.name : "Zbuduj regułę alertu"}
							</h2>
						</CardTitle>
						<CardDescription className="mt-1.5 leading-6">
							Reguła sprawdza nowe oferty i zapisuje dopasowania w skrzynce
							powiadomień. Możesz łączyć warunki w grupy I / LUB / NIE.
						</CardDescription>
					</div>
				</CardHeader>
				<CardContent className="flex flex-col gap-5 px-4 py-4 sm:px-5 sm:py-5">
					{rule?.lastError && (
						<Alert variant="destructive">
							<CircleAlertIcon />
							<AlertTitle>Ostatnie uruchomienie zgłosiło błąd</AlertTitle>
							<AlertDescription>{rule.lastError}</AlertDescription>
						</Alert>
					)}

					<Field>
						<FieldLabel htmlFor="alert-name">Nazwa alertu</FieldLabel>
						<Input
							id="alert-name"
							value={name}
							onChange={(event) => setName(event.target.value)}
							placeholder="np. Mieszkanie 3 pokoje w Krakowie"
							maxLength={80}
							required
							disabled={saving}
						/>
						<FieldDescription>
							Krótka nazwa widoczna na liście reguł i w powiadomieniach.
						</FieldDescription>
					</Field>

					<div className="flex flex-col gap-2">
						<div className="flex flex-wrap items-end justify-between gap-2">
							<div>
								<h3 className="text-sm font-medium">Warunki</h3>
								<p className="text-xs text-muted-foreground">
									{conditionCount}{" "}
									{pluralPl(conditionCount, "warunek", "warunki", "warunków")} w
									regule
								</p>
							</div>
							<Badge variant={complete ? "secondary" : "outline"}>
								{complete ? "kompletna" : "uzupełnij warunki"}
							</Badge>
						</div>
						<AlertRuleBuilder
							definition={definition}
							onChange={setDefinition}
						/>
					</div>

					<div className="rounded-lg border border-border/70 bg-muted/20 p-3">
						<p className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.14em] text-muted-foreground">
							<SparklesIcon className="size-3.5" />
							Podsumowanie
						</p>
						<p className="mt-1.5 text-sm leading-6">{summary}</p>
					</div>

					<div className="grid gap-3 sm:grid-cols-2">
						<label
							htmlFor="alert-enabled"
							className="flex items-start gap-3 rounded-lg border border-border/70 p-3"
						>
							<Checkbox
								id="alert-enabled"
								checked={enabled}
								onCheckedChange={(checked) => setEnabled(checked === true)}
								disabled={saving}
								className="mt-0.5"
							/>
							<span className="flex flex-col gap-0.5">
								<span className="text-sm font-medium">Alert aktywny</span>
								<span className="text-xs text-muted-foreground">
									Po wyłączeniu reguła nie sprawdza nowych ofert.
								</span>
							</span>
						</label>
						<label
							htmlFor="alert-email"
							className="flex items-start gap-3 rounded-lg border border-border/70 p-3"
						>
							<Checkbox
								id="alert-email"
								checked={emailEnabled}
								onCheckedChange={(checked) => setEmailEnabled(checked === true)}
								disabled={saving}
								className="mt-0.5"
							/>
							<span className="flex flex-col gap-0.5">
								<span className="text-sm font-medium">
									Powiadomienia e-mail
								</span>
								<span className="text-xs text-muted-foreground">
									Wysyłka zależy od konfiguracji poczty w serwisie.
								</span>
							</span>
						</label>
					</div>
				</CardContent>
			</Card>

			<Card className="gap-0 border-border/70 bg-card/75 py-0 backdrop-blur-sm">
				<CardHeader className="gap-2 border-b px-4 py-4 sm:px-5">
					<div className="flex flex-wrap items-center justify-between gap-2">
						<CardTitle className="flex items-center gap-2 text-base">
							<EyeIcon className="size-4" />
							Podgląd na żywo
						</CardTitle>
						<div className="flex items-center gap-2">
							{previewState === "loading" && <Spinner />}
							{preview && (
								<Badge variant="secondary">
									{preview.total}{" "}
									{pluralPl(
										preview.total,
										"dopasowanie",
										"dopasowania",
										"dopasowań",
									)}
								</Badge>
							)}
						</div>
					</div>
					<CardDescription>
						Oferty z bazy, które spełniają obecną regułę. Kliknij ofertę, aby
						zobaczyć ją na mapie, albo otwórz ją w źródle. Podgląd odświeża się
						automatycznie po zmianach.
					</CardDescription>
				</CardHeader>
				<CardContent className="px-4 py-4 sm:px-5">
					{previewState === "incomplete" && (
						<p className="rounded-lg border border-dashed border-border/70 px-4 py-6 text-center text-sm text-muted-foreground">
							Uzupełnij warunki, aby zobaczyć dopasowane oferty.
						</p>
					)}
					{previewState === "error" && (
						<Alert variant="destructive">
							<CircleAlertIcon />
							<AlertDescription>
								Nie udało się pobrać podglądu. Spróbuj ponownie za chwilę.
							</AlertDescription>
						</Alert>
					)}
					{previewState !== "incomplete" && preview && preview.total === 0 && (
						<p className="rounded-lg border border-dashed border-border/70 px-4 py-6 text-center text-sm text-muted-foreground">
							Brak ofert spełniających tę regułę. Spróbuj poluzować warunki.
						</p>
					)}
					{preview && preview.items.length > 0 && (
						<div className="grid gap-2 lg:grid-cols-2">
							{preview.items.map((listing) => (
								<ListingPreviewCard key={listing.id} listing={listing} />
							))}
						</div>
					)}
				</CardContent>
			</Card>

			{issues.length > 0 && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertTitle>Popraw regułę</AlertTitle>
					<AlertDescription>
						<ul className="list-disc pl-4">
							{issues.map((issue) => (
								<li key={issue}>{issue}</li>
							))}
						</ul>
					</AlertDescription>
				</Alert>
			)}
			{saveError && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertDescription>{saveError}</AlertDescription>
				</Alert>
			)}

			<div className="grid gap-2 sm:flex sm:flex-wrap sm:items-center">
				<Button
					type="submit"
					size="lg"
					className="w-full sm:w-auto"
					disabled={saving}
				>
					{saving ? <Spinner /> : <SaveIcon data-icon="inline-start" />}
					{saving ? "Zapisywanie…" : rule ? "Zapisz zmiany" : "Utwórz alert"}
				</Button>
				<Button
					type="button"
					variant="outline"
					size="lg"
					className="w-full sm:w-auto"
					onClick={reset}
					disabled={saving}
				>
					<RotateCcwIcon data-icon="inline-start" />
					Przywróć
				</Button>
				<Button
					type="button"
					variant="ghost"
					size="lg"
					className="w-full sm:w-auto"
					onClick={onCancel}
					disabled={saving}
				>
					<XIcon data-icon="inline-start" />
					Anuluj
				</Button>
				{lastRun && (
					<span className="font-mono text-[10px] uppercase tracking-[0.1em] text-muted-foreground sm:ml-auto">
						Ostatnie sprawdzenie: {lastRun}
					</span>
				)}
			</div>
		</form>
	);
}
