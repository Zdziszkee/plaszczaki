import {
	listingAttributeGroups,
	quickListingAttributes,
} from "#/lib/listing-attributes";
import type { ListingDetails } from "#/lib/listing-details";
import {
	formatEnum,
	OFFER_LABELS,
	PROPERTY_LABELS,
	stringValue,
} from "#/lib/listing-labels";
import {
	dominantPlanZone,
	formatBuildablePct,
	landClassLabel,
	MPZP_OUTSIDE_LABEL,
	mpzpCoverage,
	mpzpTimeline,
	PLAN_CONFIDENCE_LABELS,
	PLAN_KIND_LABELS,
	PLAN_METHOD_LABELS,
	PLAN_ROLE_LABELS,
	pogZoneRows,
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

/** Polish plural form for a number of offers ("1 oferta", "2 oferty", "5 ofert"). */
export function offerCountLabel(count: number): string {
	if (count === 1) return "oferta";
	if (
		count % 10 >= 2 &&
		count % 10 <= 4 &&
		(count % 100 < 12 || count % 100 > 14)
	) {
		return "oferty";
	}
	return "ofert";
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

function formatDate(value: string | null, withTime = false): string | null {
	if (!value) return null;
	const date = new Date(value);
	if (Number.isNaN(date.getTime())) return null;
	return new Intl.DateTimeFormat("pl-PL", {
		dateStyle: "medium",
		...(withTime ? { timeStyle: "short" as const } : {}),
	}).format(date);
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

function attributesHtml(details: ListingDetails): string {
	const groups = listingAttributeGroups(details);
	if (groups.length === 0) {
		return `<p class="listing-popup-muted">Brak dodatkowych atrybutów.</p>`;
	}
	return groups
		.map(
			(group) => `<div class="listing-attribute-group">
				<h4 class="listing-attribute-group-title">${escapeHtml(group.title)}</h4>
				<dl class="listing-attribute-grid">${group.attributes
					.map(
						(attribute) =>
							`<div class="listing-attribute"><dt>${escapeHtml(attribute.label)}</dt><dd>${escapeHtml(attribute.value)}</dd></div>`,
					)
					.join("")}</dl>
			</div>`,
		)
		.join("");
}

/** Facts already present on the pin, shown while full details are loading. */
function quickAttributesHtml(properties: Record<string, unknown>): string {
	const attributes = quickListingAttributes(properties);
	if (attributes.length === 0) return "";
	return `<dl class="listing-attribute-grid">${attributes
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

function planZoneCell(value: string | null): string {
	return `<td>${value ? escapeHtml(value) : "—"}</td>`;
}

/** Zone table plus OUZ/status lines for a POG (or classified MPZP) row. */
function planDetailsHtml(plan: ListingPlan): string {
	const details = plan.details;
	if (!details) return "";

	const zones = pogZoneRows(details);
	const zonesHtml =
		zones.length > 0
			? `<table class="listing-plan-zones">
					<caption class="listing-plan-zones-caption">Strefy planu</caption>
					<thead><tr><th>Strefa</th><th>Oznaczenie</th><th>Maks. zabudowa</th><th>Intensywność</th><th>Wysokość</th><th>Min. bio</th></tr></thead>
					<tbody>${zones
						.map(
							(zone) => `<tr class="listing-plan-zone-row${
								zone.containing ? " listing-plan-zone-row--containing" : ""
							}">
								<td>${zone.symbol ? `<span class="listing-plan-zone">${escapeHtml(zone.symbol)}</span>` : "—"}${
									zone.containing
										? `<span class="listing-plan-zone-flag">działka</span>`
										: ""
								}</td>
								${planZoneCell(zone.oznaczenie)}
								${planZoneCell(zone.maxCoveragePct)}
								${planZoneCell(zone.maxIntensity)}
								${planZoneCell(zone.maxHeightM)}
								${planZoneCell(zone.minBioPct)}
							</tr>`,
						)
						.join("")}</tbody>
				</table>`
			: "";

	const meta: string[] = [];
	if (typeof details.ouz === "boolean") {
		meta.push(details.ouz ? "OUZ: w obszarze" : "OUZ: poza obszarem");
	}
	const detailStatus = stringValue(details.status);
	if (detailStatus && detailStatus !== stringValue(plan.status)) {
		const scope = plan.kind === "pog" ? "Status POG" : "Status aktu";
		meta.push(`${scope}: ${detailStatus}`);
	}
	const detailValidFrom = formatDate(stringValue(details.validFrom));
	if (detailValidFrom && !plan.validFrom) {
		meta.push(`Obowiązuje od: ${detailValidFrom}`);
	}
	const version = formatDate(stringValue(details.version), true);
	if (version) meta.push(`Wersja danych: ${version}`);

	const metaHtml =
		meta.length > 0
			? `<div class="listing-plan-details-meta">${meta
					.map(escapeHtml)
					.join(" · ")}</div>`
			: "";
	if (!zonesHtml && !metaHtml) return "";
	return `<div class="listing-plan-details">${zonesHtml}${metaHtml}</div>`;
}

function planCardHtml(plan: ListingPlan | null, emptyText: string): string {
	if (!plan) {
		return `<div class="listing-plan-card"><p class="listing-popup-muted">${escapeHtml(emptyText)}</p></div>`;
	}

	const kind = formatEnum(plan.kind, PLAN_KIND_LABELS) ?? "Plan";
	const role = formatEnum(plan.role, PLAN_ROLE_LABELS) ?? "brak danych";
	const dominantZone = dominantPlanZone(plan.details);
	const zone = stringValue(plan.zoneSymbol) ?? dominantZone?.symbol ?? null;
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
	const missingZoneNote =
		plan.kind === "mpzp" && plan.role === "binding" && !zone
			? `<p class="listing-plan-note">Strefa planu nie jest publikowana w API — wymaga wypisu/wyrysu z MPZP.</p>`
			: "";
	const detailsHtml = planDetailsHtml(plan);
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
		${missingZoneNote}
		${rowsHtml ? `<dl class="listing-plan-rows">${rowsHtml}</dl>` : ""}
		${detailsHtml}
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

/** One warning per distinct conflict reported by the scraper. */
function planConflictsHtml(plans: ListingPlan[]): string {
	const messages = [
		...new Set(
			plans
				.map((plan) => stringValue(plan.details?.conflict?.message))
				.filter((message): message is string => Boolean(message)),
		),
	];
	return messages
		.map(
			(message) =>
				`<div class="listing-plan-conflict" role="alert">Konflikt planów: ${escapeHtml(message)}</div>`,
		)
		.join("");
}

function mpzpPlanSection(details: ListingDetails): string {
	const plans = details.plans ?? [];
	const coverage = mpzpCoverage(plans, {
		hasParcel: Boolean(details.parcelId),
		parcelStatus: details.parcelMpzpStatus,
	});
	const timeline = mpzpTimeline(plans);
	const card =
		coverage === "outside"
			? mpzpOutsideCardHtml(details)
			: planCardHtml(timeline.current, "brak danych w sprawdzonych rejestrach");
	const change = timeline.changed
		? `<p class="listing-plan-change">Zmiana przeznaczenia: <strong>${escapeHtml(
				timeline.previousZone ?? "?",
			)}</strong> → <strong>${escapeHtml(timeline.currentZone ?? "?")}</strong></p>`
		: timeline.previous.length > 0 &&
				timeline.currentZone &&
				timeline.previousZone === timeline.currentZone
			? `<p class="listing-plan-note">Przeznaczenie bez zmian (${escapeHtml(
					timeline.currentZone,
				)}).</p>`
			: "";
	const history =
		timeline.previous.length > 0
			? `<div class="listing-plan-history">
				<p class="listing-plan-note">Wcześniejsze plany dla tej działki:</p>
				${timeline.previous.map((plan) => planCardHtml(plan, "")).join("")}
			</div>`
			: "";
	return `<section class="listing-popup-section" aria-labelledby="listing-mpzp-title">
		<h3 id="listing-mpzp-title" class="listing-popup-section-title">Obowiązujący MPZP</h3>
		${change}
		${card}
		${history}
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
	return `${planConflictsHtml(details.plans ?? [])}${mpzpPlanSection(details)}${pogPlanSection(details.plans ?? [])}`;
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

/** Price used for ordering stacked offers; unknown prices sort last. */
export function listingSortPrice(properties: Record<string, unknown>): number {
	const value =
		numberValue(properties.pricePln) ?? numberValue(properties.rentPln);
	return value ?? Number.POSITIVE_INFINITY;
}

function stackRowHtml(
	properties: Record<string, unknown>,
	index: number,
): string {
	const title =
		typeof properties.title === "string" ? properties.title : "Oferta";
	const source = typeof properties.source === "string" ? properties.source : "";
	const sourceLabel =
		typeof properties.sourceLabel === "string"
			? properties.sourceLabel
			: source;
	const color = safeColor(properties.color, sourceColor(source || "unknown"));
	const priceValue = listingSortPrice(properties);
	const price = Number.isFinite(priceValue)
		? formatPln(priceValue)
		: properties.priceKind === "call"
			? "Cena do uzgodnienia"
			: "Cena nieznana";
	const meta: string[] = [];
	if (typeof properties.offerType === "string") {
		meta.push(OFFER_LABELS[properties.offerType] ?? properties.offerType);
	}
	if (typeof properties.propertyType === "string") {
		meta.push(
			PROPERTY_LABELS[properties.propertyType] ?? properties.propertyType,
		);
	}
	const rooms = numberValue(properties.rooms);
	if (rooms !== null) meta.push(`${rooms} pok.`);
	const area = numberValue(properties.areaM2);
	if (area !== null) meta.push(`${numberFormatter.format(area)} m²`);

	return `<li class="listing-stack-item">
		<button type="button" class="listing-stack-row" data-stack-listing="${index}">
			<span class="listing-popup-source-dot" style="background:${escapeHtml(color)}"></span>
			<span class="listing-stack-main">
				<span class="listing-stack-line">
					<span class="listing-stack-price">${escapeHtml(price)}</span>
					${meta.length > 0 ? `<span class="listing-stack-meta">${escapeHtml(meta.join(" · "))}</span>` : ""}
				</span>
				<span class="listing-stack-title">${escapeHtml(title)}</span>
				${sourceLabel ? `<span class="listing-stack-source">${escapeHtml(sourceLabel)}</span>` : ""}
			</span>
		</button>
	</li>`;
}

/** Popup listing every offer drawn at one map point. */
export function listingStackPopupHtml(
	features: Record<string, unknown>[],
): string {
	return `<div class="listing-popup listing-stack-popup">
		<div class="listing-stack-header">${features.length} ${offerCountLabel(features.length)} w tym punkcie</div>
		<ul class="listing-stack-list">${features
			.map((properties, index) => stackRowHtml(properties, index))
			.join("")}</ul>
	</div>`;
}

/** Back control prepended to a stacked offer's full details popup. */
export function stackBackButtonHtml(count: number): string {
	return `<button type="button" class="listing-stack-back" data-stack-back>← Wróć do listy (${count})</button>`;
}
