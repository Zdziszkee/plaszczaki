import { MapPinIcon, PlusIcon, Trash2Icon } from "lucide-react";
import { NativeSelect } from "#/components/alerts/native-select";
import {
	appendCondition,
	applyConditionField,
	applyConditionOperator,
	CITY_CENTRES,
	countConditions,
	createConditionNode,
	DEFAULT_RADIUS,
	OPERATOR_LABELS,
	pluralPl,
	RELATIVE_DATE_UNIT_LABELS,
	removeCondition,
	toNumber,
	updateCondition,
} from "#/components/alerts/rule-utils";
import { Badge } from "#/components/ui/badge";
import { Button } from "#/components/ui/button";
import { Checkbox } from "#/components/ui/checkbox";
import { FieldDescription } from "#/components/ui/field";
import { Input } from "#/components/ui/input";
import { Separator } from "#/components/ui/separator";
import { ALERT_FIELD_GROUPS, getAlertField } from "#/lib/alert-fields";
import type {
	AlertCondition,
	AlertDefinition,
	AlertFieldDefinition,
	AlertOperator,
	AlertRadiusValue,
	AlertRelativeDateValue,
} from "#/lib/alert-types";
import { cn } from "#/lib/utils";

type RuleBuilderProps = {
	definition: AlertDefinition;
	onChange: (definition: AlertDefinition) => void;
};

const INPUT_GRID =
	"grid gap-2 md:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)_minmax(0,1.5fr)_auto]";

function OperatorSelect({
	condition,
	field,
	onChange,
}: {
	condition: AlertCondition;
	field: AlertFieldDefinition;
	onChange: (operator: AlertOperator) => void;
}) {
	return (
		<NativeSelect
			value={condition.operator}
			onChange={(event) => onChange(event.target.value as AlertOperator)}
			aria-label={`Operator dla pola ${field.label}`}
		>
			{field.operators.map((operator) => (
				<option key={operator} value={operator}>
					{OPERATOR_LABELS[operator]}
				</option>
			))}
		</NativeSelect>
	);
}

function RadiusValueEditor({
	condition,
	onChange,
}: {
	condition: AlertCondition;
	onChange: (value: AlertRadiusValue) => void;
}) {
	const radius =
		condition.value &&
		typeof condition.value === "object" &&
		!Array.isArray(condition.value) &&
		"radiusKm" in condition.value
			? condition.value
			: DEFAULT_RADIUS;

	const update = (patch: Partial<AlertRadiusValue>) =>
		onChange({ ...radius, ...patch });

	return (
		<div className="flex flex-col gap-2">
			<div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,0.7fr)_minmax(0,1fr)]">
				<Input
					type="number"
					inputMode="decimal"
					step="any"
					min={-90}
					max={90}
					value={radius.lat}
					onChange={(event) =>
						update({ lat: toNumber(event.target.value) ?? 0 })
					}
					aria-label="Szerokość geograficzna"
					placeholder="Szer. geogr."
				/>
				<Input
					type="number"
					inputMode="decimal"
					step="any"
					min={-180}
					max={180}
					value={radius.lng}
					onChange={(event) =>
						update({ lng: toNumber(event.target.value) ?? 0 })
					}
					aria-label="Długość geograficzna"
					placeholder="Dług. geogr."
				/>
				<Input
					type="number"
					inputMode="decimal"
					step="0.5"
					min={0.5}
					max={100}
					value={radius.radiusKm}
					onChange={(event) =>
						update({ radiusKm: toNumber(event.target.value) ?? 0 })
					}
					aria-label="Promień w kilometrach"
					placeholder="km"
				/>
				<Input
					type="text"
					value={radius.label ?? ""}
					onChange={(event) => update({ label: event.target.value })}
					aria-label="Nazwa punktu"
					placeholder="Nazwa punktu (opcjonalnie)"
				/>
			</div>
			<div className="flex flex-wrap items-center gap-2">
				<MapPinIcon className="size-3.5 text-muted-foreground" />
				{CITY_CENTRES.map((centre) => (
					<Button
						key={centre.label}
						type="button"
						variant="outline"
						size="xs"
						onClick={() =>
							onChange({
								...centre,
								radiusKm: radius.radiusKm > 0 ? radius.radiusKm : 5,
							})
						}
					>
						{centre.label}
					</Button>
				))}
				<span className="font-mono text-[10px] text-muted-foreground">
					promień {radius.radiusKm} km
				</span>
			</div>
		</div>
	);
}

function RelativeDateEditor({
	condition,
	onChange,
}: {
	condition: AlertCondition;
	onChange: (value: AlertRelativeDateValue) => void;
}) {
	const relative =
		condition.value &&
		typeof condition.value === "object" &&
		!Array.isArray(condition.value) &&
		"amount" in condition.value
			? condition.value
			: { amount: 30, unit: "days" as const };

	return (
		<div className="flex flex-wrap items-center gap-2">
			<Input
				type="number"
				inputMode="numeric"
				min={1}
				max={120}
				step={1}
				value={relative.amount}
				onChange={(event) =>
					onChange({
						...relative,
						amount: Math.trunc(toNumber(event.target.value) ?? 1),
					})
				}
				aria-label="Liczba jednostek"
				className="w-24"
			/>
			<NativeSelect
				value={relative.unit}
				onChange={(event) =>
					onChange({
						...relative,
						unit: event.target.value as AlertRelativeDateValue["unit"],
					})
				}
				aria-label="Jednostka czasu"
				className="w-36"
			>
				{Object.entries(RELATIVE_DATE_UNIT_LABELS).map(([unit, label]) => (
					<option key={unit} value={unit}>
						{label}
					</option>
				))}
			</NativeSelect>
		</div>
	);
}

function MultiValueEditor({
	condition,
	field,
	onChange,
}: {
	condition: AlertCondition;
	field: AlertFieldDefinition;
	onChange: (values: string[]) => void;
}) {
	const selected = Array.isArray(condition.value)
		? condition.value.filter(
				(value): value is string => typeof value === "string",
			)
		: [];

	if (!field.options || field.options.length === 0) {
		return (
			<div className="flex flex-col gap-1.5">
				<Input
					type="text"
					value={selected.join(", ")}
					onChange={(event) =>
						onChange(
							event.target.value
								.split(",")
								.map((value) => value.trim())
								.filter(Boolean),
						)
					}
					placeholder="Wartości oddzielone przecinkami"
					aria-label={`Wartości dla pola ${field.label}`}
				/>
				<FieldDescription>
					Wpisz co najmniej jedną wartość; oddziel je przecinkami.
				</FieldDescription>
			</div>
		);
	}

	const toggle = (value: string, checked: boolean) => {
		const next = checked
			? [...selected, value]
			: selected.filter((item) => item !== value);
		onChange([...new Set(next)]);
	};

	const optionValues = new Set(field.options.map((option) => option.value));
	const customValues = selected.filter((value) => !optionValues.has(value));
	return (
		<div className="flex flex-col gap-2">
			<div className="flex max-h-40 flex-wrap gap-x-4 gap-y-2 overflow-y-auto rounded-md border border-border/70 bg-background/40 p-2.5">
				{field.options.map((option) => {
					const id = `${condition.id}-${option.value}`;
					return (
						<div key={option.value} className="flex items-center gap-2">
							<Checkbox
								id={id}
								checked={selected.includes(option.value)}
								onCheckedChange={(checked) =>
									toggle(option.value, checked === true)
								}
							/>
							<label htmlFor={id} className="text-xs leading-none">
								{option.label}
							</label>
						</div>
					);
				})}
			</div>
			<Input
				type="text"
				value={customValues.join(", ")}
				onChange={(event) => {
					const custom = event.target.value
						.split(",")
						.map((value) => value.trim())
						.filter(Boolean);
					onChange([
						...selected.filter((value) => optionValues.has(value)),
						...custom,
					]);
				}}
				placeholder="Dodatkowe wartości źródłowe, oddzielone przecinkami"
				aria-label={`Dodatkowe wartości dla pola ${field.label}`}
			/>
		</div>
	);
}

function ConditionValueEditor({
	condition,
	field,
	onChange,
}: {
	condition: AlertCondition;
	field: AlertFieldDefinition;
	onChange: (condition: AlertCondition) => void;
}) {
	const operator = condition.operator;

	if (operator === "present" || operator === "missing") {
		return (
			<div className="flex min-h-9 items-center rounded-md border border-dashed border-border/70 px-3 text-xs text-muted-foreground">
				Bez wartości — sprawdzane jest tylko wypełnienie pola.
			</div>
		);
	}

	if (operator === "withinRadius") {
		return (
			<RadiusValueEditor
				condition={condition}
				onChange={(value) => onChange({ ...condition, value })}
			/>
		);
	}

	if (operator === "inLast" || operator === "inNext") {
		return (
			<RelativeDateEditor
				condition={condition}
				onChange={(value) => onChange({ ...condition, value })}
			/>
		);
	}

	if (operator === "in" || operator === "notIn") {
		return (
			<MultiValueEditor
				condition={condition}
				field={field}
				onChange={(value) => onChange({ ...condition, value })}
			/>
		);
	}

	const unit =
		field.unit && (field.kind === "currency" || field.kind === "number") ? (
			<span className="shrink-0 text-xs text-muted-foreground">
				{field.unit}
			</span>
		) : null;

	if (operator === "between") {
		const isDate = field.kind === "date";
		return (
			<div className="flex flex-wrap items-center gap-2">
				<Input
					type={isDate ? "date" : "number"}
					inputMode={isDate ? undefined : "decimal"}
					step={isDate ? undefined : "any"}
					value={
						isDate
							? typeof condition.value === "string"
								? condition.value.slice(0, 10)
								: ""
							: typeof condition.value === "number"
								? condition.value
								: ""
					}
					onChange={(event) =>
						onChange({
							...condition,
							value: isDate ? event.target.value : toNumber(event.target.value),
						})
					}
					aria-label="Wartość początkowa"
					className="w-40"
				/>
				<span className="text-xs text-muted-foreground">i</span>
				<Input
					type={isDate ? "date" : "number"}
					inputMode={isDate ? undefined : "decimal"}
					step={isDate ? undefined : "any"}
					value={
						isDate
							? typeof condition.valueTo === "string"
								? condition.valueTo.slice(0, 10)
								: ""
							: typeof condition.valueTo === "number"
								? condition.valueTo
								: ""
					}
					onChange={(event) =>
						onChange({
							...condition,
							valueTo: isDate
								? event.target.value
								: toNumber(event.target.value),
						})
					}
					aria-label="Wartość końcowa"
					className="w-40"
				/>
				{unit}
			</div>
		);
	}

	if (field.kind === "boolean") {
		return (
			<NativeSelect
				value={condition.value === false ? "false" : "true"}
				onChange={(event) =>
					onChange({
						...condition,
						value: event.target.value === "true",
					})
				}
				aria-label={`Wartość dla pola ${field.label}`}
			>
				<option value="true">tak</option>
				<option value="false">nie</option>
			</NativeSelect>
		);
	}

	if (field.kind === "enum" || field.kind === "tokenList") {
		const current = typeof condition.value === "string" ? condition.value : "";
		const options = field.options ?? [];
		const hasCurrent = options.some((option) => option.value === current);
		return (
			<div className="flex flex-col gap-2">
				<NativeSelect
					value={hasCurrent ? current : ""}
					onChange={(event) =>
						onChange({ ...condition, value: event.target.value })
					}
					aria-label={`Wartość dla pola ${field.label}`}
				>
					<option value="">— wybierz —</option>
					{options.map((option) => (
						<option key={option.value} value={option.value}>
							{option.label}
						</option>
					))}
				</NativeSelect>
				<Input
					type="text"
					value={current}
					onChange={(event) =>
						onChange({ ...condition, value: event.target.value })
					}
					aria-label={`Własna wartość dla pola ${field.label}`}
					placeholder="lub wpisz wartość źródłową"
				/>
			</div>
		);
	}

	if (field.kind === "date") {
		return (
			<Input
				type="date"
				value={
					typeof condition.value === "string"
						? condition.value.slice(0, 10)
						: ""
				}
				onChange={(event) =>
					onChange({ ...condition, value: event.target.value })
				}
				aria-label={`Data dla pola ${field.label}`}
			/>
		);
	}

	if (field.kind === "number" || field.kind === "currency") {
		return (
			<div className="flex items-center gap-2">
				<Input
					type="number"
					inputMode="decimal"
					step="any"
					value={typeof condition.value === "number" ? condition.value : ""}
					onChange={(event) =>
						onChange({
							...condition,
							value: toNumber(event.target.value),
						})
					}
					aria-label={`Wartość dla pola ${field.label}`}
					placeholder="Wartość"
				/>
				{unit}
			</div>
		);
	}

	return (
		<Input
			type="text"
			value={
				typeof condition.value === "string"
					? condition.value
					: Array.isArray(condition.value)
						? condition.value.join(", ")
						: ""
			}
			onChange={(event) =>
				onChange({ ...condition, value: event.target.value })
			}
			aria-label={`Wartość dla pola ${field.label}`}
			placeholder={field.description ?? "Wartość"}
		/>
	);
}

function ConditionRow({
	condition,
	onChange,
	onRemove,
}: {
	condition: AlertCondition;
	onChange: (condition: AlertCondition) => void;
	onRemove: () => void;
}) {
	const field = getAlertField(condition.field);

	return (
		<div className={cn(INPUT_GRID, "items-start")}>
			<NativeSelect
				value={condition.field}
				onChange={(event) => {
					const nextField = getAlertField(event.target.value);
					if (nextField) onChange(applyConditionField(condition, nextField));
				}}
				aria-label="Pole warunku"
			>
				{!field ? (
					<option value={condition.field}>
						Nieznane pole: {condition.field}
					</option>
				) : null}
				{ALERT_FIELD_GROUPS.map((group) => (
					<optgroup key={group.id} label={group.label}>
						{group.fields.map((option) => (
							<option key={option.id} value={option.id}>
								{option.label}
							</option>
						))}
					</optgroup>
				))}
			</NativeSelect>
			{field ? (
				<OperatorSelect
					condition={condition}
					field={field}
					onChange={(operator) =>
						onChange(applyConditionOperator(condition, field, operator))
					}
				/>
			) : (
				<div className="flex min-h-9 items-center rounded-md border border-destructive/40 px-3 text-xs text-destructive">
					Wybierz znane pole
				</div>
			)}
			{field ? (
				<ConditionValueEditor
					condition={condition}
					field={field}
					onChange={onChange}
				/>
			) : (
				<div className="text-xs text-muted-foreground">
					To pole nie istnieje już w katalogu.
				</div>
			)}
			<Button
				type="button"
				variant="ghost"
				size="icon-sm"
				onClick={onRemove}
				aria-label="Usuń warunek"
				title="Usuń warunek"
				className="justify-self-start"
			>
				<Trash2Icon />
			</Button>
		</div>
	);
}

export default function AlertRuleBuilder({
	definition,
	onChange,
}: RuleBuilderProps) {
	const totalConditions = countConditions(definition);

	const handleAddCondition = () => {
		onChange(appendCondition(definition, createConditionNode()));
	};

	const handleConditionChange = (condition: AlertCondition) => {
		onChange(updateCondition(definition, condition.id, () => condition));
	};

	const handleRemoveCondition = (conditionId: string) => {
		onChange(removeCondition(definition, conditionId));
	};

	return (
		<div className="flex flex-col gap-3">
			<div className="flex flex-wrap items-center gap-2">
				<Badge variant="outline" className="font-mono text-[10px]">
					REGUŁA
				</Badge>
				<span className="text-xs text-muted-foreground">
					Wszystkie warunki muszą być spełnione.
				</span>
				<Button
					type="button"
					variant="outline"
					size="xs"
					className="ml-auto"
					onClick={handleAddCondition}
				>
					<PlusIcon data-icon="inline-start" />
					Warunek
				</Button>
			</div>
			{definition.conditions.length > 0 && <Separator />}
			<div className="flex flex-col gap-3">
				{definition.conditions.map((condition) => (
					<ConditionRow
						key={condition.id}
						condition={condition}
						onChange={handleConditionChange}
						onRemove={() => handleRemoveCondition(condition.id)}
					/>
				))}
			</div>
			{definition.conditions.length === 0 && (
				<div className="rounded-md border border-dashed border-border/70 px-4 py-6 text-center">
					<p className="text-sm text-muted-foreground">
						Ta reguła nie ma jeszcze warunków.
					</p>
					<Button
						type="button"
						variant="outline"
						size="sm"
						className="mt-3"
						onClick={handleAddCondition}
					>
						<PlusIcon data-icon="inline-start" />
						Dodaj pierwszy warunek
					</Button>
				</div>
			)}
			<p className="text-xs text-muted-foreground">
				Łącznie {totalConditions}{" "}
				{pluralPl(totalConditions, "warunek", "warunki", "warunków")}.
			</p>
		</div>
	);
}
