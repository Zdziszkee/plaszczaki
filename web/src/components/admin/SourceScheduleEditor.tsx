import { useServerFn } from "@tanstack/react-start";
import { CircleAlertIcon, RotateCcwIcon, SaveIcon } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { Alert, AlertDescription } from "#/components/ui/alert";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Field, FieldDescription, FieldLabel } from "#/components/ui/field";
import { Input } from "#/components/ui/input";
import { Spinner } from "#/components/ui/spinner";
import {
	resetSourceSchedule,
	updateSourceSchedule,
} from "#/lib/source-admin.functions";

const WARSAW_PARTS = new Intl.DateTimeFormat("en-CA", {
	timeZone: "Europe/Warsaw",
	year: "numeric",
	month: "2-digit",
	day: "2-digit",
	hour: "2-digit",
	minute: "2-digit",
	second: "2-digit",
	hourCycle: "h23",
});

type DateInput = string | Date | null;

type SourceScheduleEditorProps = {
	sourceId: string;
	mode: string;
	scheduleVersion: number;
	configPeriodMinutes: number | null;
	effectivePeriodMinutes: number | null;
	periodMinutesOverride: number | null;
	nextRunAtOverride: DateInput;
	resetting?: boolean;
	onSaved: () => Promise<void> | void;
	onCancelled: () => void;
};

function dateValue(value: DateInput): Date | null {
	if (value === null) return null;
	const date = value instanceof Date ? value : new Date(value);
	return Number.isNaN(date.getTime()) ? null : date;
}

function warsawParts(date: Date) {
	const parts = WARSAW_PARTS.formatToParts(date);
	const values = Object.fromEntries(
		parts.map((part) => [part.type, part.value]),
	);
	return {
		year: Number(values.year),
		month: Number(values.month),
		day: Number(values.day),
		hour: Number(values.hour),
		minute: Number(values.minute),
		second: Number(values.second),
	};
}

function toDateTimeLocal(value: DateInput): string {
	const date = dateValue(value);
	if (!date) return "";
	const parts = warsawParts(date);
	return `${String(parts.year).padStart(4, "0")}-${String(parts.month).padStart(2, "0")}-${String(parts.day).padStart(2, "0")}T${String(parts.hour).padStart(2, "0")}:${String(parts.minute).padStart(2, "0")}`;
}

function warsawOffsetMs(date: Date): number {
	const parts = warsawParts(date);
	const wallTime = Date.UTC(
		parts.year,
		parts.month - 1,
		parts.day,
		parts.hour,
		parts.minute,
		parts.second,
	);
	return wallTime - date.getTime();
}

function warsawLocalToIso(value: string): string | null {
	const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value);
	if (!match) return null;
	const [, year, month, day, hour, minute] = match;
	const wallTime = Date.UTC(
		Number(year),
		Number(month) - 1,
		Number(day),
		Number(hour),
		Number(minute),
	);
	const initial = new Date(wallTime);
	let candidate = wallTime - warsawOffsetMs(initial);
	for (let index = 0; index < 2; index += 1) {
		candidate = wallTime - warsawOffsetMs(new Date(candidate));
	}
	const date = new Date(candidate);
	if (Number.isNaN(date.getTime()) || toDateTimeLocal(date) !== value)
		return null;
	return date.toISOString();
}

export default function SourceScheduleEditor({
	sourceId,
	mode,
	scheduleVersion,
	configPeriodMinutes,
	effectivePeriodMinutes,
	periodMinutesOverride,
	nextRunAtOverride,
	resetting = false,
	onSaved,
	onCancelled,
}: SourceScheduleEditorProps) {
	const updateSchedule = useServerFn(updateSourceSchedule);
	const resetSchedule = useServerFn(resetSourceSchedule);
	const id = useId();
	const [periodMinutes, setPeriodMinutes] = useState(
		String(
			periodMinutesOverride ??
				configPeriodMinutes ??
				effectivePeriodMinutes ??
				60,
		),
	);
	const [nextRunLocal, setNextRunLocal] = useState(() =>
		toDateTimeLocal(nextRunAtOverride),
	);
	const [reason, setReason] = useState("");
	const [submitting, setSubmitting] = useState(false);
	const [error, setError] = useState<string | null>(null);

	const submit = async (event: FormEvent<HTMLFormElement>) => {
		event.preventDefault();
		setError(null);
		const normalizedReason = reason.trim();
		if (normalizedReason.length < 3) {
			setError("Podaj powód zmiany (minimum 3 znaki).");
			return;
		}
		if (!resetting) {
			const period = Number(periodMinutes);
			if (!Number.isInteger(period) || period < 1 || period > 525600) {
				setError("Okres musi być liczbą całkowitą od 1 do 525600 minut.");
				return;
			}
			const nextRunAt = nextRunLocal ? warsawLocalToIso(nextRunLocal) : null;
			if (nextRunLocal && !nextRunAt) {
				setError("Wybrana data nie istnieje w strefie Europe/Warsaw.");
				return;
			}
			setSubmitting(true);
			try {
				await updateSchedule({
					data: {
						sourceId,
						mode,
						periodMinutes: period,
						nextRunAt,
						expectedVersion: scheduleVersion,
						reason: normalizedReason,
					},
				});
				await onSaved();
			} catch (cause) {
				setError(
					cause instanceof Error
						? cause.message
						: "Nie udało się zapisać harmonogramu.",
				);
			} finally {
				setSubmitting(false);
			}
			return;
		}
		setSubmitting(true);
		try {
			await resetSchedule({
				data: {
					sourceId,
					mode,
					expectedVersion: scheduleVersion,
					reason: normalizedReason,
				},
			});
			await onSaved();
		} catch (cause) {
			setError(
				cause instanceof Error
					? cause.message
					: "Nie udało się przywrócić harmonogramu.",
			);
		} finally {
			setSubmitting(false);
		}
	};

	return (
		<form
			onSubmit={submit}
			className="flex flex-col gap-5 rounded-lg border border-border bg-muted/30 p-4 sm:p-5"
		>
			<div className="flex flex-col gap-2">
				<div className="flex flex-wrap items-center gap-2">
					<h3 className="text-sm font-semibold">
						{resetting ? "Przywróć harmonogram" : "Edytuj harmonogram"}
					</h3>
					<Badge variant="outline" className="font-mono text-[10px]">
						{mode}
					</Badge>
					<span className="text-xs text-muted-foreground">Europe/Warsaw</span>
				</div>
				<p className="text-xs leading-5 text-muted-foreground">
					{resetting
						? "Usuniesz ręczne nadpisania okresu i następnego uruchomienia. Scraper wróci do konfiguracji katalogu."
						: "Pusty termin następnego uruchomienia przywróci obliczanie go na podstawie ostatniej próby i okresu."}
				</p>
			</div>
			{error && (
				<Alert variant="destructive">
					<CircleAlertIcon />
					<AlertDescription>{error}</AlertDescription>
				</Alert>
			)}
			{!resetting && (
				<div className="grid gap-4 sm:grid-cols-2">
					<Field>
						<FieldLabel htmlFor={`${id}-period`}>Okres (minuty)</FieldLabel>
						<Input
							id={`${id}-period`}
							type="number"
							inputMode="numeric"
							min={1}
							max={525600}
							step={1}
							value={periodMinutes}
							onChange={(event) => setPeriodMinutes(event.target.value)}
							required
							disabled={submitting}
						/>
						<FieldDescription>
							Konfiguracja: {configPeriodMinutes ?? "brak"} min · efektywny
							okres: {effectivePeriodMinutes ?? "brak"} min
						</FieldDescription>
					</Field>
					<Field>
						<FieldLabel htmlFor={`${id}-next-run`}>
							Następne uruchomienie (opcjonalnie)
						</FieldLabel>
						<Input
							id={`${id}-next-run`}
							type="datetime-local"
							step={60}
							value={nextRunLocal}
							onChange={(event) => setNextRunLocal(event.target.value)}
							disabled={submitting}
						/>
						<FieldDescription>
							Data i godzina w strefie Europe/Warsaw, niezależnie od strefy
							przeglądarki.
						</FieldDescription>
					</Field>
				</div>
			)}
			<Field>
				<FieldLabel htmlFor={`${id}-reason`}>Powód zmiany</FieldLabel>
				<Input
					id={`${id}-reason`}
					value={reason}
					onChange={(event) => setReason(event.target.value)}
					placeholder="np. Ręczna korekta po awarii portalu"
					maxLength={500}
					required
					disabled={submitting}
				/>
			</Field>
			<div className="flex flex-wrap justify-end gap-2">
				<Button
					type="button"
					variant="ghost"
					size="sm"
					onClick={onCancelled}
					disabled={submitting}
				>
					Anuluj
				</Button>
				<Button
					type="submit"
					variant={resetting ? "destructive" : "default"}
					size="sm"
					disabled={submitting}
				>
					{submitting ? (
						<Spinner />
					) : resetting ? (
						<RotateCcwIcon data-icon="inline-start" />
					) : (
						<SaveIcon data-icon="inline-start" />
					)}
					{resetting ? "Przywróć konfigurację" : "Zapisz harmonogram"}
				</Button>
			</div>
		</form>
	);
}
