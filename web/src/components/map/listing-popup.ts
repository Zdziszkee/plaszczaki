import type { ListingDetails } from "#/lib/listing-details";
import {
	BUILDING_MATERIAL_LABELS,
	BUILDING_TYPE_LABELS,
	CONDITION_LABELS,
	formatEnum,
	formatTokenList,
	HEATING_LABELS,
	MARKET_LABELS,
	OFFER_LABELS,
	OWNERSHIP_LABELS,
	PARKING_LABELS,
	PROPERTY_LABELS,
	SECURITY_LABELS,
	stringValue,
	WINDOWS_LABELS,
} from "#/lib/listing-labels";
import {
	formatBuildablePct,
	landClassLabel,
	MPZP_OUTSIDE_LABEL,
	mpzpCoverage,
	PLAN_CONFIDENCE_LABELS,
	PLAN_KIND_LABELS,
	PLAN_METHOD_LABELS,
	PLAN_ROLE_LABELS,
} from "#/lib/listing-plans";
import type { ListingPlan } from "#/lib/listing-types";
import { formatParcelDate, landCategoryLabel } from "#/lib/parcel-labels";
import type { RcnComparables } from "#/lib/rcn-types";
import { sourceColor } from "#/lib/source-colors";

export type ListingRcnState =
	| { status: "loading" }
	| { status: "error" }
	| { status: "ready"; data: RcnComparables };

export type ListingDetailsState =
	| { status: "loading" }
	| { status: "error" }
	| { status: "ready"; details: ListingDetails; rcn?: ListingRcnState };

type ListingAttribute = {
	label: string;
	value: string;
};

const HTML_ESCAPES: Record<string, string> = {
	"&": "&amp;",
	"<": "&lt;",
	">": "&gt;",
	'"': "&quot;",
	"'": "&#39;",
};

export function escapeHtml(value: unknown): string {
	return String(value ?? "").replace(
		/[&<>"']/g,
		(character) => HTML_ESCAPES[character] ?? character,
	);
}

const currencyFormatter = new Intl.NumberFormat("pl-PL", {
	style: "currency",
	currency: "PLN",
	maximumFractionDigits: 0,
});

const numberFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 2,
});

export function formatPln(value: number): string {
	return currencyFormatter.format(value);
}

function numberValue(value: unknown): number | null {
	return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function safeHttpUrl(value: unknown): string | null {
	if (typeof value !== "string" || !value.trim()) return null;
	try {
		const url = new URL(value);
		return url.protocol === "http:" || url.protocol === "https:"
			? url.href
			: null;
	} catch {
		return null;
	}
}

function safeColor(value: unknown, fallback: string): string {
	return typeof value === "string" && /^#[\da-f]{6}$/i.test(value)
		? value
		: fallback;
}

function formatArea(value: number | null): string | null {
	return value === null ? null : `${numberFormatter.format(value)} m²`;
}

function formatBoolean(value: boolean | null): string | null {
	return value === null ? null : value ? "Tak" : "Nie";
}

function formatFloor(listing: ListingDetails): string | null {
	const label = stringValue(listing.floorLabel);
	if (label) {
		const numbered = /^(?:floor_)?(\d+)$/i.exec(label);
		if (numbered) {
			const floor = Number(numbered[1]);
			return floor === 0 ? "parter" : `${floor}. piętro`;
		}
		if (["ground_floor", "parter"].includes(label.toLowerCase())) {
			return "parter";
		}
		return label;
	}
	if (listing.floor === null) return null;
	if (listing.floor === 0) return "parter";
	if (listing.floor < 0) return `${Math.abs(listing.floor)}. piętro podziemne`;
	return `${listing.floor}. piętro`;
}

function formatDate(value: string | null, withTime = false): string | null {
	if (!value) return null;
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return new Intl.DateTimeFormat("pl-PL", {
		dateStyle: "medium",
		...(withTime ? { timeStyle: "short" as const } : {}),
	}).format(date);
}

function formatOutdoor(listing: ListingDetails): string | null {
	const features = [
		listing.balcony === true ? "balkon" : null,
		listing.terrace === true ? "taras" : null,
	].filter((feature): feature is string => feature !== null);
	if (features.length > 0) return features.join(" i ");
	return listing.balcony === false && listing.terrace === false ? "brak" : null;
}

function withListingDetails(
	properties: Record<string, unknown>,
	details: ListingDetails,
): Record<string, unknown> {
	const merged = { ...properties };
	for (const [key, value] of Object.entries(details)) {
		if (value !== null && value !== undefined && value !== "") {
			merged[key] = value;
		}
	}
	const image = details.images.map(safeHttpUrl).find((url) => url !== null);
	if (image) merged.image = image;
	return merged;
}

function topListingAttributes(listing: ListingDetails): ListingAttribute[] {
	const attributes: ListingAttribute[] = [];
	const seen = new Set<string>();
	const add = (label: string, value: string | null) => {
		const text = value?.trim();
		if (
			attributes.length >= 10 ||
			!text ||
			text === "unknown" ||
			seen.has(label)
		) {
			return;
		}
		seen.add(label);
		attributes.push({ label, value: text });
	};

	const propertyType = listing.propertyType;
	const residential = ["flat", "house", "room"].includes(propertyType);

	if (propertyType === "plot") {
		add(
			"Powierzchnia działki",
			formatArea(listing.landAreaM2 ?? listing.areaM2),
		);
	} else {
		add("Powierzchnia użytkowa", formatArea(listing.areaM2));
		if (propertyType === "house") {
			add("Powierzchnia działki", formatArea(listing.landAreaM2));
		}
	}
	if (residential && listing.rooms !== null) {
		add("Liczba pokoi", `${listing.rooms} pok.`);
	}
	if (["flat", "commercial", "room"].includes(propertyType)) {
		add("Piętro", formatFloor(listing));
	}
	if (["flat", "house", "commercial"].includes(propertyType)) {
		add("Rok budowy", listing.buildYear?.toString() ?? null);
	}
	add("Rynek", formatEnum(listing.market, MARKET_LABELS));

	if (["rent", "lease"].includes(listing.offerType)) {
		add(
			"Kaucja",
			listing.depositPln === null ? null : formatPln(listing.depositPln),
		);
		add(
			"Czynsz administracyjny",
			listing.administrativeRentPln === null
				? null
				: formatPln(listing.administrativeRentPln),
		);
		add("Dostępne od", formatDate(listing.availableFrom));
		add("Wyposażone", formatBoolean(listing.furnished));
		add("Zwierzęta", formatBoolean(listing.petsAllowed));
	}
	if (listing.offerType === "auction") {
		add("Data aukcji", formatDate(listing.auctionDate, true));
		add(
			"Wartość szacunkowa",
			listing.estimatePln === null ? null : formatPln(listing.estimatePln),
		);
		add(
			"Runda aukcji",
			listing.auctionRound === null ? null : `${listing.auctionRound}. runda`,
		);
		add("Numer sprawy", listing.caseNumber);
	}

	if (propertyType === "flat") {
		add("Stan", formatEnum(listing.condition, CONDITION_LABELS));
		add("Typ budynku", formatEnum(listing.buildingType, BUILDING_TYPE_LABELS));
		add("Własność", formatEnum(listing.ownership, OWNERSHIP_LABELS));
		add("Ogrzewanie", formatEnum(listing.heating, HEATING_LABELS));
		add("Winda", formatBoolean(listing.elevator));
		add("Parking", formatTokenList(listing.parking, PARKING_LABELS));
		add("Balkon / taras", formatOutdoor(listing));
	} else if (propertyType === "house") {
		add("Stan", formatEnum(listing.condition, CONDITION_LABELS));
		add(
			"Materiał budynku",
			formatEnum(listing.buildingMaterial, BUILDING_MATERIAL_LABELS),
		);
		add("Ogrzewanie", formatEnum(listing.heating, HEATING_LABELS));
		add("Ogród", formatBoolean(listing.garden));
		add("Ogrodzenie", formatBoolean(listing.fenced));
		add("Parking", formatTokenList(listing.parking, PARKING_LABELS));
		add("Balkon / taras", formatOutdoor(listing));
	} else if (propertyType === "plot") {
		add(
			"Użytek (EGiB)",
			listing.parcelLandCategory
				? [listing.parcelLandUse, landCategoryLabel(listing.parcelLandCategory)]
						.filter(Boolean)
						.join(" · ")
				: null,
		);
		add("Dane z", formatParcelDate(listing.parcelCheckedAt));
		add("Własność", formatEnum(listing.ownership, OWNERSHIP_LABELS));
		add("Ogrodzenie", formatBoolean(listing.fenced));
		add("Internet", formatBoolean(listing.internet));
	} else if (propertyType === "commercial") {
		add("Stan", formatEnum(listing.condition, CONDITION_LABELS));
		add("Typ budynku", formatEnum(listing.buildingType, BUILDING_TYPE_LABELS));
		add("Własność", formatEnum(listing.ownership, OWNERSHIP_LABELS));
		add("Ogrzewanie", formatEnum(listing.heating, HEATING_LABELS));
		add("Parking", formatTokenList(listing.parking, PARKING_LABELS));
		add("Bezpieczeństwo", formatTokenList(listing.security, SECURITY_LABELS));
		add("Internet", formatBoolean(listing.internet));
		add("Klimatyzacja", formatBoolean(listing.airConditioning));
		add("Winda", formatBoolean(listing.elevator));
	} else if (propertyType === "garage") {
		add("Stan", formatEnum(listing.condition, CONDITION_LABELS));
		add("Własność", formatEnum(listing.ownership, OWNERSHIP_LABELS));
		add("Ogrzewanie", formatEnum(listing.heating, HEATING_LABELS));
		add(
			"Miejsca parkingowe",
			listing.parkingSpaces === null ? null : `${listing.parkingSpaces} miejsc`,
		);
	} else if (propertyType === "room") {
		add("Stan", formatEnum(listing.condition, CONDITION_LABELS));
		add("Typ budynku", formatEnum(listing.buildingType, BUILDING_TYPE_LABELS));
		add("Wyposażone", formatBoolean(listing.furnished));
		add("Internet", formatBoolean(listing.internet));
		add("Ogrzewanie", formatEnum(listing.heating, HEATING_LABELS));
	}

	add(
		"Liczba pięter",
		listing.buildingFloors === null ? null : `${listing.buildingFloors} pięter`,
	);
	add("Stan", formatEnum(listing.condition, CONDITION_LABELS));
	add("Typ budynku", formatEnum(listing.buildingType, BUILDING_TYPE_LABELS));
	add(
		"Materiał budynku",
		formatEnum(listing.buildingMaterial, BUILDING_MATERIAL_LABELS),
	);
	add("Ogrzewanie", formatEnum(listing.heating, HEATING_LABELS));
	add("Okna", formatEnum(listing.windowsType, WINDOWS_LABELS));
	add("Własność", formatEnum(listing.ownership, OWNERSHIP_LABELS));
	add(
		"Certyfikat energetyczny",
		stringValue(listing.energyCertificate)?.toUpperCase() === "EXEMPT"
			? "zwolniony"
			: (stringValue(listing.energyCertificate)?.toUpperCase() ?? null),
	);
	add(
		"Wysokość sufitu",
		listing.ceilingHeightM === null
			? null
			: `${numberFormatter.format(listing.ceilingHeightM)} m`,
	);
	add("Winda", formatBoolean(listing.elevator));
	add("Parking", formatTokenList(listing.parking, PARKING_LABELS));
	add(
		"Miejsca parkingowe",
		listing.parkingSpaces === null ? null : `${listing.parkingSpaces} miejsc`,
	);
	add("Balkon / taras", formatOutdoor(listing));
	add("Ogród", formatBoolean(listing.garden));
	add("Klimatyzacja", formatBoolean(listing.airConditioning));
	add("Bezpieczeństwo", formatTokenList(listing.security, SECURITY_LABELS));
	add("Internet", formatBoolean(listing.internet));
	add("Ogrodzenie", formatBoolean(listing.fenced));
	add("Sprzedawca", listing.sellerName);
	add("Opublikowano", formatDate(listing.publishedAt));

	return attributes;
}

function attributesHtml(details: ListingDetails): string {
	const attributes = topListingAttributes(details);
	if (attributes.length === 0) {
		return `<p class="listing-popup-muted">Brak dodatkowych atrybutów.</p>`;
	}
	return `<dl class="listing-attribute-grid">${attributes
		.map(
			(attribute) =>
				`<div class="listing-attribute"><dt>${escapeHtml(attribute.label)}</dt><dd>${escapeHtml(attribute.value)}</dd></div>`,
		)
		.join("")}</dl>`;
}

function quickFloorValue(properties: Record<string, unknown>): string | null {
	const label = stringValue(properties.floorLabel);
	if (label) {
		const numbered = /^(?:floor_)?(\d+)$/i.exec(label);
		if (numbered) {
			const floor = Number(numbered[1]);
			return floor === 0 ? "parter" : `${floor}. piętro`;
		}
		if (["ground_floor", "parter"].includes(label.toLowerCase())) {
			return "parter";
		}
		return label;
	}
	const floor = numberValue(properties.floor);
	if (floor === null) return null;
	if (floor === 0) return "parter";
	if (floor < 0) return `${Math.abs(floor)}. piętro podziemne`;
	return `${floor}. piętro`;
}

/** Facts already present on the pin, shown while full details are loading. */
function quickAttributesHtml(properties: Record<string, unknown>): string {
	const candidates: Array<{ label: string; value: string | null }> = [
		{ label: "Piętro", value: quickFloorValue(properties) },
		{
			label: "Typ budynku",
			value: formatEnum(
				stringValue(properties.buildingType),
				BUILDING_TYPE_LABELS,
			),
		},
		{
			label: "Rok budowy",
			value: numberValue(properties.buildYear)?.toString() ?? null,
		},
		{
			label: "Rynek",
			value: formatEnum(stringValue(properties.market), MARKET_LABELS),
		},
		{
			label: "Stan",
			value: formatEnum(stringValue(properties.condition), CONDITION_LABELS),
		},
		{
			label: "Ogrzewanie",
			value: formatEnum(stringValue(properties.heating), HEATING_LABELS),
		},
		{
			label: "Własność",
			value: formatEnum(stringValue(properties.ownership), OWNERSHIP_LABELS),
		},
		{
			label: "Parking",
			value: formatTokenList(stringValue(properties.parking), PARKING_LABELS),
		},
	].filter(
		(attribute): attribute is { label: string; value: string } =>
			Boolean(attribute.value) && attribute.value !== "unknown",
	);
	if (candidates.length === 0) return "";
	return `<dl class="listing-attribute-grid">${candidates
		.slice(0, 8)
		.map(
			(attribute) =>
				`<div class="listing-attribute"><dt>${escapeHtml(attribute.label)}</dt><dd>${escapeHtml(attribute.value)}</dd></div>`,
		)
		.join("")}</dl>`;
}

function rcnComparablesHtml(state: ListingRcnState | undefined): string {
	if (!state) {
		return `<section class="listing-popup-section" aria-labelledby="listing-rcn-title"><h3 id="listing-rcn-title" class="listing-popup-section-title">Porównanie RCN</h3><button type="button" class="listing-popup-action" data-listing-rcn>Porównaj z RCN</button></section>`;
	}
	if (state.status === "loading") {
		return `<section class="listing-popup-section"><h3 class="listing-popup-section-title">Porównanie RCN</h3><div class="listing-popup-loading" role="status"><span class="listing-popup-spinner" aria-hidden="true"></span>Szukam porównywalnych transakcji…</div></section>`;
	}
	if (state.status === "error") {
		return `<section class="listing-popup-section"><h3 class="listing-popup-section-title">Porównanie RCN</h3><p class="listing-popup-muted">Nie udało się pobrać transakcji RCN.</p></section>`;
	}
	const data = state.data;
	if (data.status === "unavailable") {
		return `<section class="listing-popup-section"><h3 class="listing-popup-section-title">Porównanie RCN</h3><p class="listing-popup-muted">Brak wystarczającej liczby porównywalnych transakcji w okolicy.</p></section>`;
	}
	const median = data.weightedPricePerM2Pln ?? data.medianPricePerM2Pln;
	const low = data.p25PricePerM2Pln;
	const high = data.p75PricePerM2Pln;
	const range =
		low !== null && high !== null
			? `${formatPln(low)} – ${formatPln(high)}/m²`
			: "brak przedziału";
	const samples = data.samples
		.map(
			(sample) =>
				`<li><span>${formatPln(sample.pricePerM2Pln)}/m²</span> · ${numberFormatter.format(sample.areaM2)} m² · ${formatDate(sample.documentDate)} · ${sample.distanceKm.toFixed(1)} km</li>`,
		)
		.join("");
	const imported = data.importedAt ? new Date(data.importedAt) : null;
	const importedLabel =
		imported && !Number.isNaN(imported.getTime())
			? new Intl.DateTimeFormat("pl-PL", { dateStyle: "short" }).format(
					imported,
				)
			: null;
	const sameAddress =
		data.sameAddress.length > 0
			? `<div class="listing-popup-muted">Ten sam adres: ${data.sameAddress.length} wcześniejszych transakcji.</div>`
			: "";
	const confidenceLabels = { high: "wysoka", medium: "średnia", low: "niska" };
	const confidence = data.confidence
		? ` · pewność ${confidenceLabels[data.confidence]}`
		: "";
	return `<section class="listing-popup-section" aria-labelledby="listing-rcn-title">
		<h3 id="listing-rcn-title" class="listing-popup-section-title">Porównanie RCN</h3>
		<div class="listing-popup-rcn-summary"><strong>${median === null ? "—" : `${formatPln(median)}/m²`}</strong><span>mediana ważona · ${data.count} transakcji</span></div>
		<div class="listing-popup-muted">${escapeHtml(range)} · promień ${data.radiusKm} km · ${data.months} mies.${confidence}</div>
		${sameAddress}
		${samples ? `<ul class="listing-popup-rcn-samples">${samples}</ul>` : ""}
		${importedLabel ? `<div class="listing-popup-muted">Import RCN: ${escapeHtml(importedLabel)}</div>` : ""}
		<div class="listing-popup-rcn-source">RCN/GUGiK — ${escapeHtml(data.attribution)}</div>
		<div class="listing-popup-muted">Dane poglądowe, nie wycena. Cena transakcji może obejmować więcej nieruchomości.</div>
	</section>`;
}

function planCardHtml(plan: ListingPlan | null, emptyText: string): string {
	if (!plan) {
		return `<div class="listing-plan-card"><p class="listing-popup-muted">${escapeHtml(emptyText)}</p></div>`;
	}

	const kind = formatEnum(plan.kind, PLAN_KIND_LABELS) ?? "Plan";
	const role = formatEnum(plan.role, PLAN_ROLE_LABELS) ?? "brak danych";
	const zone = stringValue(plan.zoneSymbol);
	const zoneLabel = stringValue(plan.zoneLabel);
	const headingText = zoneLabel ?? (zone ? null : plan.planKey);
	const buildable = formatBuildablePct(plan.buildablePct);
	const rows: Array<[string, string | null]> = [
		["Status", stringValue(plan.status)],
		["Zabudowa", buildable ? `${buildable} powierzchni` : null],
		["Obowiązuje od", formatDate(plan.validFrom)],
		["Obowiązuje do", formatDate(plan.validTo)],
	];
	if (headingText !== plan.planKey) rows.push(["Akt", plan.planKey]);

	const rowsHtml = rows
		.filter((row): row is [string, string] => Boolean(row[1]))
		.map(
			([label, value]) =>
				`<div class="listing-plan-row"><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd></div>`,
		)
		.join("");

	const sourceUrl = safeHttpUrl(plan.sourceUrl);
	const sourceName = stringValue(plan.source);
	const sourceHtml = sourceUrl
		? `<a class="listing-plan-source" href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(sourceName ?? "źródło")}</a>`
		: sourceName
			? `<span class="listing-plan-source">${escapeHtml(sourceName)}</span>`
			: "";
	const observed = formatParcelDate(plan.observedAt);
	const confidence =
		formatEnum(plan.confidence, PLAN_CONFIDENCE_LABELS) ?? plan.confidence;
	const method = formatEnum(plan.method, PLAN_METHOD_LABELS) ?? plan.method;
	const metaParts = [
		sourceHtml,
		observed ? `dane z ${escapeHtml(observed)}` : "",
		confidence ? `pewność ${escapeHtml(confidence)}` : "",
		method ? `metoda ${escapeHtml(method)}` : "",
	].filter(Boolean);
	const metaHtml =
		metaParts.length > 0
			? `<div class="listing-plan-meta">${metaParts.join(" · ")}</div>`
			: "";
	const warning =
		plan.role === "project"
			? `<div class="listing-plan-warning" role="note">${escapeHtml(
					plan.kind === "pog"
						? "projekt — niewiążący, nie zastępuje MPZP"
						: "projekt — niewiążący",
				)}</div>`
			: "";
	const heading = [
		zone ? `<span class="listing-plan-zone">${escapeHtml(zone)}</span>` : "",
		headingText
			? `<span class="listing-plan-title">${escapeHtml(headingText)}</span>`
			: "",
	].join("");

	return `<div class="listing-plan-card">
		<div class="listing-plan-role">${escapeHtml(kind)} · ${escapeHtml(role)}</div>
		${heading ? `<div class="listing-plan-heading">${heading}</div>` : ""}
		${warning}
		${rowsHtml ? `<dl class="listing-plan-rows">${rowsHtml}</dl>` : ""}
		${metaHtml}
	</div>`;
}

/** EGiB land use for the parcel, e.g. `B — tereny mieszkaniowe · budowlana`. */
function parcelLandUseValue(details: ListingDetails): string | null {
	const landClass = landClassLabel(details.parcelLandUse);
	const category =
		details.parcelLandCategory && details.parcelLandCategory !== "unknown"
			? landCategoryLabel(details.parcelLandCategory)
			: null;
	const value = [landClass, category]
		.filter((part): part is string => Boolean(part))
		.join(" · ");
	return value || null;
}

/** Explicit "outside every MPZP" card, with the land class we do have. */
function mpzpOutsideCardHtml(details: ListingDetails): string {
	const landUse = parcelLandUseValue(details);
	const landRows = landUse
		? `<dl class="listing-plan-rows"><div class="listing-plan-row"><dt>Użytek (EGiB)</dt><dd>${escapeHtml(landUse)}</dd></div></dl>`
		: `<p class="listing-plan-note">Brak danych ewidencyjnych o użytku tej działki.</p>`;
	return `<div class="listing-plan-card listing-plan-card--none">
		<div class="listing-plan-role">MPZP · brak planu</div>
		<div class="listing-plan-heading"><span class="listing-plan-title">${escapeHtml(MPZP_OUTSIDE_LABEL)}</span></div>
		<p class="listing-plan-note">Działka nie jest objęta miejscowym planem zagospodarowania przestrzennego w sprawdzonych rejestrach.</p>
		${landRows}
	</div>`;
}

function mpzpPlanSection(details: ListingDetails): string {
	const plans = details.plans ?? [];
	const coverage = mpzpCoverage(plans, {
		hasParcel: Boolean(details.parcelId),
		parcelStatus: details.parcelMpzpStatus,
	});
	const mpzpPlans = plans.filter((plan) => plan.kind === "mpzp");
	const binding = mpzpPlans.find((plan) => plan.role === "binding") ?? null;
	const fallback = binding ?? mpzpPlans[0] ?? null;
	const note =
		fallback && !binding
			? `<p class="listing-plan-note">Brak obowiązującego MPZP w sprawdzonych rejestrach.</p>`
			: "";
	const others = binding
		? mpzpPlans.filter(
				(plan) => plan.id !== binding.id && plan.role === "binding",
			)
		: [];
	const othersNote =
		others.length > 0
			? `<p class="listing-plan-note">Dodatkowe obowiązujące plany: ${others
					.map(
						(plan) =>
							`${escapeHtml(plan.planKey)}${plan.validFrom ? ` (od ${escapeHtml(plan.validFrom)})` : ""}`,
					)
					.join(", ")}.</p>`
			: "";
	const card =
		coverage === "outside"
			? mpzpOutsideCardHtml(details)
			: planCardHtml(fallback, "brak danych w sprawdzonych rejestrach");
	return `<section class="listing-popup-section" aria-labelledby="listing-mpzp-title">
		<h3 id="listing-mpzp-title" class="listing-popup-section-title">Obowiązujący MPZP</h3>
		${card}
		${note}
		${othersNote}
	</section>`;
}

function pogPlanSection(plans: ListingPlan[]): string {
	const pogPlans = plans.filter((plan) => plan.kind === "pog");
	const content =
		pogPlans.length > 0
			? pogPlans.map((plan) => planCardHtml(plan, "")).join("")
			: planCardHtml(null, "brak danych w sprawdzonych rejestrach");
	return `<section class="listing-popup-section" aria-labelledby="listing-pog-title">
		<h3 id="listing-pog-title" class="listing-popup-section-title">Plan ogólny (POG)</h3>
		${content}
	</section>`;
}

/** Two independent plan cards for a plot: the binding MPZP and the POG. */
function plotPlanSectionsHtml(details: ListingDetails): string {
	if (details.propertyType !== "plot") return "";
	return `${mpzpPlanSection(details)}${pogPlanSection(details.plans ?? [])}`;
}

function descriptionHtml(details: ListingDetails): string {
	const description = details.descriptionPreview;
	if (!description) {
		return `<section class="listing-popup-section" aria-labelledby="listing-description-title"><h3 id="listing-description-title" class="listing-popup-section-title">Opis</h3><p class="listing-popup-muted">Brak opisu.</p></section>`;
	}
	return `<section class="listing-popup-section" aria-labelledby="listing-description-title"><h3 id="listing-description-title" class="listing-popup-section-title">Opis</h3><p id="listing-description-text" class="listing-description-preview" data-listing-description>${escapeHtml(description)}</p><button type="button" class="listing-description-toggle" data-listing-description-toggle aria-expanded="false" aria-controls="listing-description-text">Pokaż więcej</button></section>`;
}

/** Popup content for a scraped property listing. */
export function listingPopupHtml(
	properties: Record<string, unknown>,
	state: ListingDetailsState = { status: "loading" },
): string {
	const summary =
		state.status === "ready"
			? withListingDetails(properties, state.details)
			: properties;
	const title = typeof summary.title === "string" ? summary.title : "Oferta";
	const url = safeHttpUrl(summary.url);
	const source = typeof summary.source === "string" ? summary.source : "";
	const sourceLabel =
		typeof summary.sourceLabel === "string" ? summary.sourceLabel : source;
	const color = safeColor(summary.color, sourceColor(source || "unknown"));
	const priceValue =
		numberValue(summary.pricePln) ?? numberValue(summary.rentPln);
	const price =
		priceValue !== null
			? formatPln(priceValue)
			: summary.priceKind === "call"
				? "Cena do uzgodnienia"
				: "Cena nieznana";
	const pricePerM2 =
		numberValue(summary.pricePerM2Pln) === null
			? ""
			: `${formatPln(numberValue(summary.pricePerM2Pln) ?? 0)}/m²`;

	const details: string[] = [];
	const offerType =
		typeof summary.offerType === "string"
			? (OFFER_LABELS[summary.offerType] ?? summary.offerType)
			: "";
	if (offerType) details.push(offerType);
	if (typeof summary.propertyType === "string") {
		details.push(PROPERTY_LABELS[summary.propertyType] ?? summary.propertyType);
	}
	if (numberValue(summary.rooms) !== null) {
		details.push(`${numberValue(summary.rooms)} pok.`);
	}
	if (numberValue(summary.areaM2) !== null) {
		details.push(
			`${numberFormatter.format(numberValue(summary.areaM2) ?? 0)} m²`,
		);
	}
	const address = stringValue(summary.addressText);
	const location =
		address ??
		[
			stringValue(summary.street),
			stringValue(summary.district),
			stringValue(summary.city),
		]
			.filter((part): part is string => Boolean(part))
			.join(" · ");
	if (location) details.push(location);

	const imageUrl = safeHttpUrl(summary.image);
	const image = imageUrl
		? `<img src="${escapeHtml(imageUrl)}" alt="" class="listing-popup-image" loading="lazy" />`
		: "";
	const link = url
		? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" class="listing-popup-link">${sourceLabel ? `Otwórz na ${escapeHtml(sourceLabel)}` : "Otwórz ofertę"}</a>`
		: "";
	const sourceLine = sourceLabel
		? `<div class="listing-popup-source"><span class="listing-popup-source-dot" style="background:${escapeHtml(color)}"></span><span>${escapeHtml(sourceLabel)}</span></div>`
		: "";

	const quickAttributes = quickAttributesHtml(summary);
	const quickContent = quickAttributes
		? `<section class="listing-popup-section" aria-labelledby="listing-quick-attributes-title"><h3 id="listing-quick-attributes-title" class="listing-popup-section-title">Najważniejsze cechy</h3>${quickAttributes}</section>`
		: "";
	const detailContent =
		state.status === "ready"
			? `<section class="listing-popup-section" aria-labelledby="listing-attributes-title"><h3 id="listing-attributes-title" class="listing-popup-section-title">Najważniejsze cechy</h3>${attributesHtml(state.details)}</section>${descriptionHtml(state.details)}`
			: state.status === "error"
				? `${quickContent}<div class="listing-popup-error" role="status"><span>Nie udało się pobrać szczegółów.</span><button type="button" class="listing-popup-retry" data-listing-retry>Spróbuj ponownie</button></div>`
				: `${quickContent}<div class="listing-popup-loading" role="status"><span class="listing-popup-spinner" aria-hidden="true"></span>Ładowanie szczegółów…</div>`;
	const rcnContent =
		state.status === "ready" ? rcnComparablesHtml(state.rcn) : "";
	const planContent =
		state.status === "ready" ? plotPlanSectionsHtml(state.details) : "";

	return `<div class="listing-popup">
		${image}
		${sourceLine}
		<div class="listing-popup-price">${escapeHtml(price)}</div>
		${pricePerM2 ? `<div class="listing-popup-price-per-m2">${escapeHtml(pricePerM2)}</div>` : ""}
		<div class="listing-popup-title">${escapeHtml(title)}</div>
		<div class="listing-popup-summary">${details.map(escapeHtml).join(" · ")}</div>
		${detailContent}
		${planContent}
		${rcnContent}
		${link}
	</div>`;
}
