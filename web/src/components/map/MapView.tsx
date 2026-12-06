import mapboxgl from "mapbox-gl";
import { useEffect, useRef, useState } from "react";

import "mapbox-gl/dist/mapbox-gl.css";

import { Button } from "#/components/ui/button";
import {
	Card,
	CardContent,
	CardDescription,
	CardHeader,
	CardTitle,
} from "#/components/ui/card";
import type { ListingDetails } from "#/lib/listing-details";
import type { ListingFilters } from "#/lib/listing-filter-types";
import type {
	RcnComparables,
	RcnFeatureCollection,
	RcnMapFilters,
} from "#/lib/rcn-types";
import { sourceColor } from "#/lib/source-colors";
import {
	BASEMAP_CONFIG,
	BASEMAP_SATELLITE_CONFIG,
	LAYER_IDS,
	type LayerToggles,
	LISTINGS_POINTS_MIN_ZOOM,
	MAP_SATELLITE_STYLE_URL,
	MAP_STYLE_URL,
	MAPBOX_TOKEN,
	POLAND_BOUNDS,
	POLAND_CENTER,
	POLAND_MAX_BOUNDS,
	POLAND_MIN_ZOOM,
	RCN_POINTS_MIN_ZOOM,
} from "./constants";
import ListingsStatus from "./ListingsStatus";
import {
	addBoundaryLayers,
	addContourLayers,
	addHeatmapLayers,
	addKolejPlusLayers,
	addParcelLayers,
	addPlannedRailLayers,
	addPlannedStationLayers,
	addRailLayers,
	addTerrainLayers,
	applyToggles,
	LISTINGS_AGG_SOURCE,
	PLANNED_RAIL_LINE_LAYERS,
	PLANNED_STATION_LAYERS,
	RCN_SOURCE,
	sync3d,
	syncAggregateTheme,
	syncListingLayer,
	syncRcnLayer,
} from "./layers";
import {
	escapeHtml,
	formatPln,
	type ListingDetailsState,
	listingPopupHtml,
	listingSortPrice,
	listingStackPopupHtml,
	offerCountLabel,
	stackBackButtonHtml,
} from "./listing-popup";
import type { ListingFeatureCollection, ListingsMode } from "./listings-types";
import { rcnPopupHtml } from "./rcn-popup";
import { pruneBadTileCache, resetTileCache } from "./tile-cache";
import { useListingsLayer } from "./useListingsLayer";
import { useRcnLayer } from "./useRcnLayer";

const LISTING_DETAILS_CACHE_TTL_MS = 60_000;

type AggregateFeatureIdentifier = {
	source: string;
	id: string | number;
};

type AggregateHoverRef = {
	current: AggregateFeatureIdentifier | null;
};

function clearAggregateHover(
	map: mapboxgl.Map,
	hoverRef: AggregateHoverRef,
): void {
	const hovered = hoverRef.current;
	hoverRef.current = null;
	if (hovered && map.getSource(hovered.source)) {
		map.removeFeatureState(hovered);
	}
}

function featureProperties(feature: unknown): Record<string, unknown> | null {
	if (!feature || typeof feature !== "object" || !("properties" in feature)) {
		return null;
	}
	const { properties } = feature as { properties?: unknown };
	if (!properties || typeof properties !== "object") return null;
	return properties as Record<string, unknown>;
}

/** Popup content for a planned/under-construction rail segment. */
function plannedRailPopupHtml(properties: Record<string, unknown>): string {
	const status =
		properties.status === "construction"
			? "w budowie"
			: properties.status === "schematic"
				? "przebieg orientacyjny"
				: "planowana";
	const statusColor =
		properties.status === "construction"
			? "#f472b6"
			: properties.status === "schematic"
				? "#a3e635"
				: "#e879f9";
	const name = typeof properties.name === "string" ? properties.name : "";
	const ref = typeof properties.ref === "string" ? properties.ref : "";
	const project =
		typeof properties.project === "string" ? properties.project : null;
	const title =
		project || name || (ref ? `Linia kolejowa nr ${ref}` : "Linia kolejowa");

	const details: string[] = [];
	if (name && ref && !project) details.push(`Linia nr ${ref}`);
	if (properties.program === "port-polska") {
		details.push("Program: Port Polska (KDP)");
		details.push("Cel realizacji: 2035");
	} else if (properties.program === "kolej-plus") {
		details.push("Program: Kolej Plus");
		if (properties.status === "existing") {
			details.push("Modernizacja istniejącej linii");
		}
		if (properties.status === "schematic") {
			details.push("Brak oficjalnej geometrii — punkt orientacyjny");
		}
	}
	if (typeof properties.target === "string") {
		details.push(`Plan realizacji: ${properties.target}`);
	}
	if (typeof properties.stage === "string") {
		details.push(`Etap: ${properties.stage}`);
	}
	if (typeof properties.usage === "string") {
		details.push(
			properties.usage === "main"
				? "Linia magistralna"
				: properties.usage === "branch"
					? "Linia lokalna"
					: `Przeznaczenie: ${properties.usage}`,
		);
	}
	if (typeof properties.maxspeed === "string") {
		details.push(`Prędkość do ${properties.maxspeed} km/h`);
	}
	if (typeof properties.operator === "string") {
		details.push(`Inwestor: ${properties.operator}`);
	}

	const detailsHtml = details
		.map(
			(detail) =>
				`<div style="color:var(--muted-foreground)">${escapeHtml(detail)}</div>`,
		)
		.join("");

	const source = "Dane: OpenStreetMap (ODbL)";

	return `<div style="font:12px/1.45 system-ui,sans-serif;color:var(--popover-foreground);max-width:280px">
		<div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
			<span style="width:8px;height:8px;border-radius:9999px;background:${statusColor}"></span>
			<span style="font-size:10px;text-transform:uppercase;letter-spacing:0.06em;color:var(--muted-foreground)">${status}</span>
		</div>
		<div style="font-weight:600;margin-bottom:4px">${escapeHtml(title)}</div>
		${detailsHtml}
		<div style="margin-top:6px;font-size:10px;color:var(--muted-foreground)">${source}</div>
	</div>`;
}

/** Popup content for a planned/under-construction station or stop. */
function plannedStationPopupHtml(properties: Record<string, unknown>): string {
	const status =
		properties.status === "construction" ? "w budowie" : "planowana";
	const statusColor =
		properties.status === "construction" ? "#f472b6" : "#e879f9";
	const name =
		typeof properties.name === "string" ? properties.name : "Stacja kolejowa";

	const details: string[] = [];
	if (properties.kind === "station") details.push("Stacja");
	else if (properties.kind === "halt") details.push("Przystanek");
	if (properties.name_status === "robocza") details.push("Nazwa robocza");
	if (typeof properties.project === "string") {
		details.push(`Projekt: ${properties.project}`);
	}
	if (properties.program === "kolej-plus") {
		details.push("Program: Kolej Plus");
	} else if (properties.program === "pkp-plk") {
		details.push("Inwestor: PKP PLK");
	} else if (properties.program === "port-polska") {
		details.push("Program: Port Polska (KDP)");
	} else if (properties.program === "ska") {
		details.push("Program: Szybka Kolej Aglomeracyjna");
	}
	if (typeof properties.stage === "string") {
		details.push(`Etap: ${properties.stage}`);
	}
	if (typeof properties.target === "string") {
		details.push(`Plan realizacji: ${properties.target}`);
	}
	if (typeof properties.operator === "string") {
		details.push(`Zarządca: ${properties.operator}`);
	}

	const detailsHtml = details
		.map(
			(detail) =>
				`<div style="color:var(--muted-foreground)">${escapeHtml(detail)}</div>`,
		)
		.join("");

	return `<div style="font:12px/1.45 system-ui,sans-serif;color:var(--popover-foreground);max-width:280px">
		<div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
			<span style="width:8px;height:8px;border-radius:9999px;background:${statusColor}"></span>
			<span style="font-size:10px;text-transform:uppercase;letter-spacing:0.06em;color:var(--muted-foreground)">${status}</span>
		</div>
		<div style="font-weight:600;margin-bottom:4px">${escapeHtml(name)}</div>
		${detailsHtml}
		<div style="margin-top:6px;font-size:10px;color:var(--muted-foreground)">Migawka OSM; nie jest to oficjalny harmonogram. Dane: OpenStreetMap (ODbL)</div>
	</div>`;
}

/** Popup for a low-zoom aggregate cell. */
function aggregatePopupHtml(properties: Record<string, unknown>): string {
	const count = typeof properties.count === "number" ? properties.count : 0;
	const minPrice =
		typeof properties.minPrice === "number" ? properties.minPrice : null;
	const maxPrice =
		typeof properties.maxPrice === "number" ? properties.maxPrice : null;
	const priceRange =
		minPrice !== null && maxPrice !== null
			? minPrice === maxPrice
				? formatPln(minPrice)
				: `${formatPln(minPrice)} – ${formatPln(maxPrice)}`
			: "Brak danych o cenach";

	return `<div class="aggregate-popup">
		<div class="aggregate-popup-label">Oferty w obszarze</div>
		<div class="aggregate-popup-count">${count.toLocaleString("pl-PL")} ${offerCountLabel(count)}</div>
		<div class="aggregate-popup-range">${escapeHtml(priceRange)}</div>
		<button type="button" class="listing-popup-action aggregate-popup-action" data-aggregate-zoom="1">Przybliż</button>
	</div>`;
}

function MissingToken() {
	return (
		<div className="flex h-full items-center justify-center p-6">
			<Card className="max-w-md text-center">
				<CardHeader>
					<CardTitle>Brak klucza Mapbox</CardTitle>
					<CardDescription>
						Dodaj publiczny token do <code>.env.local</code> jako{" "}
						<code>VITE_MAPBOX_TOKEN=pk.…</code> i zrestartuj serwer.
					</CardDescription>
				</CardHeader>
				<CardContent>
					<Button asChild variant="link" className="px-0">
						<a
							href="https://account.mapbox.com"
							target="_blank"
							rel="noreferrer"
						>
							Utwórz token na account.mapbox.com
						</a>
					</Button>
				</CardContent>
			</Card>
		</div>
	);
}

export default function MapView({
	toggles,
	filters,
	rcnFilters,
	totalAll,
	selectedListingId,
}: {
	toggles: LayerToggles;
	filters: ListingFilters;
	rcnFilters: RcnMapFilters;
	totalAll: number;
	selectedListingId?: number;
}) {
	const containerRef = useRef<HTMLDivElement>(null);
	const mapRef = useRef<mapboxgl.Map | null>(null);
	const styleRef = useRef<"standard" | "satellite">("standard");
	const initialLoadRef = useRef(false);
	const popupRef = useRef<mapboxgl.Popup | null>(null);
	const showListingPopupRef = useRef<
		| ((properties: Record<string, unknown>, center: [number, number]) => void)
		| null
	>(null);
	const detailsRequestRef = useRef<AbortController | null>(null);
	const rcnRequestRef = useRef<AbortController | null>(null);
	const detailsCacheRef = useRef(
		new Map<number, { details: ListingDetails; cachedAt: number }>(),
	);
	const togglesRef = useRef(toggles);
	const listingsDataRef = useRef<ListingFeatureCollection | null>(null);
	const listingsModeRef = useRef<ListingsMode>("clusters");
	const aggregateHoverRef = useRef<AggregateFeatureIdentifier | null>(null);
	const rcnDataRef = useRef<RcnFeatureCollection | null>(null);
	const rcnModeRef = useRef<ListingsMode>("clusters");
	const [map, setMap] = useState<mapboxgl.Map | null>(null);
	const [elevation, setElevation] = useState<number | null>(null);
	const [selectionError, setSelectionError] = useState<string | null>(null);
	const listings = useListingsLayer({
		map,
		enabled: toggles.listings,
		filters,
	});
	const rcn = useRcnLayer({
		map,
		enabled: toggles.rcn,
		filters: rcnFilters,
	});

	useEffect(() => {
		togglesRef.current = toggles;
		if (!map) return;
		clearAggregateHover(map, aggregateHoverRef);
		// addSource/addLayer throw while the style is loading; the
		// `style.load` handler applies the current toggles once it is ready.
		if (!map.isStyleLoaded()) return;
		applyToggles(map, toggles);
	}, [map, toggles]);

	// Basemap switching: Standard and Standard Satellite are separate styles,
	// so the swap goes through setStyle. The `style.load` handler in the map
	// setup effect re-adds every custom source and layer afterwards.
	useEffect(() => {
		if (!map) return;
		const target = toggles.satellite ? "satellite" : "standard";
		if (styleRef.current === target) return;
		styleRef.current = target;
		popupRef.current?.remove();
		popupRef.current = null;
		map.setStyle(
			target === "satellite" ? MAP_SATELLITE_STYLE_URL : MAP_STYLE_URL,
			{
				config:
					target === "satellite" ? BASEMAP_SATELLITE_CONFIG : BASEMAP_CONFIG,
				// Keep Mapbox's defaults; the type requires the keys to be present.
				localFontFamily: undefined,
				localIdeographFontFamily: undefined,
			},
		);
	}, [map, toggles.satellite]);

	useEffect(() => {
		if (!map) return;
		listingsDataRef.current = listings.data;
		listingsModeRef.current = listings.mode;
		clearAggregateHover(map, aggregateHoverRef);
		const sync = () => {
			if (!map.isStyleLoaded()) return;
			syncListingLayer(
				map,
				toggles.listings,
				listings.mode,
				listings.data ?? undefined,
			);
			map.off("idle", sync);
		};
		sync();
		map.on("idle", sync);
		return () => {
			map.off("idle", sync);
		};
	}, [map, toggles.listings, listings.data, listings.mode]);

	useEffect(() => {
		if (!map) return;
		rcnDataRef.current = rcn.data;
		rcnModeRef.current = rcn.mode;
		clearAggregateHover(map, aggregateHoverRef);
		const sync = () => {
			if (!map.isStyleLoaded()) return;
			syncRcnLayer(map, toggles.rcn, rcn.mode, rcn.data ?? undefined);
			map.off("idle", sync);
		};
		sync();
		map.on("idle", sync);
		return () => {
			map.off("idle", sync);
		};
	}, [map, toggles.rcn, rcn.data, rcn.mode]);

	useEffect(() => {
		if (!MAPBOX_TOKEN || !containerRef.current || mapRef.current) return;

		const satellite = togglesRef.current.satellite;
		styleRef.current = satellite ? "satellite" : "standard";
		const map = new mapboxgl.Map({
			container: containerRef.current,
			accessToken: MAPBOX_TOKEN,
			style: satellite ? MAP_SATELLITE_STYLE_URL : MAP_STYLE_URL,
			projection: "mercator",
			center: POLAND_CENTER,
			zoom: 5.9,
			pitch: 0,
			bearing: 0,
			minZoom: POLAND_MIN_ZOOM,
			maxZoom: 19,
			maxBounds: POLAND_MAX_BOUNDS,
			touchPitch: false,
			attributionControl: true,
			config: satellite ? BASEMAP_SATELLITE_CONFIG : BASEMAP_CONFIG,
		});
		mapRef.current = map;
		setMap(map);
		// Debug hook for browser-console inspection.
		(window as unknown as { __map?: mapboxgl.Map }).__map = map;

		map.addControl(
			new mapboxgl.ScaleControl({ unit: "metric", maxWidth: 140 }),
			"bottom-left",
		);

		const mobileQuery = window.matchMedia("(max-width: 767px)");
		let navigationControl: mapboxgl.NavigationControl | null = null;
		let fullscreenControl: mapboxgl.FullscreenControl | null = null;
		const applyChrome = () => {
			const mobile = mobileQuery.matches;
			if (navigationControl) {
				map.removeControl(navigationControl);
				navigationControl = null;
			}
			if (fullscreenControl) {
				map.removeControl(fullscreenControl);
				fullscreenControl = null;
			}
			navigationControl = new mapboxgl.NavigationControl({
				visualizePitch: true,
			});
			map.addControl(navigationControl, mobile ? "bottom-right" : "top-right");
			if (!mobile) {
				fullscreenControl = new mapboxgl.FullscreenControl();
				map.addControl(fullscreenControl, "top-right");
			}
			if (mobile) {
				// Two-finger rotation is too easy to trigger accidentally while panning.
				map.touchZoomRotate.disableRotation();
			} else {
				map.touchZoomRotate.enableRotation();
			}
		};
		applyChrome();
		mobileQuery.addEventListener("change", applyChrome);

		const updateAggregateHover = (feature: unknown, source: string) => {
			const id =
				feature && typeof feature === "object" && "id" in feature
					? (feature as { id?: unknown }).id
					: undefined;
			if (
				(typeof id !== "string" && typeof id !== "number") ||
				!map.getSource(source)
			) {
				clearAggregateHover(map, aggregateHoverRef);
				return;
			}
			const current = aggregateHoverRef.current;
			if (current?.source === source && current.id === id) return;
			clearAggregateHover(map, aggregateHoverRef);
			aggregateHoverRef.current = { source, id };
			map.setFeatureState({ source, id }, { hover: true });
		};

		const syncDetail = () => sync3d(map, togglesRef.current.objects3d);

		// `style.load` fires after every style (re)load; custom sources and
		// layers must be (re)created there.
		map.on("style.load", () => {
			clearAggregateHover(map, aggregateHoverRef);
			addTerrainLayers(map);
			addContourLayers(map);
			addRailLayers(map);
			addPlannedRailLayers(map);
			addPlannedStationLayers(map);
			addKolejPlusLayers(map);
			addBoundaryLayers(map);
			addParcelLayers(map);
			addHeatmapLayers(map);
			applyToggles(map, togglesRef.current);
			syncListingLayer(
				map,
				togglesRef.current.listings,
				listingsModeRef.current,
				listingsDataRef.current ?? undefined,
			);
			syncRcnLayer(
				map,
				togglesRef.current.rcn,
				rcnModeRef.current,
				rcnDataRef.current ?? undefined,
			);
		});

		map.on("load", () => {
			initialLoadRef.current = true;
			// Fit once the style is ready: before `load` the transform still
			// uses the pre-resize canvas and fitBounds lands at town zoom.
			try {
				map.fitBounds(POLAND_BOUNDS, { padding: 24, duration: 0 });
			} catch {
				// The constructor center/zoom already frame the country.
			}
			pruneBadTileCache(true);
			syncDetail();
			map.on("zoomend", syncDetail);
		});

		map.on("idle", () => pruneBadTileCache());
		const onSourceData = (event: mapboxgl.MapSourceDataEvent) => {
			if (
				event.sourceId === LISTINGS_AGG_SOURCE ||
				event.sourceId === RCN_SOURCE
			) {
				clearAggregateHover(map, aggregateHoverRef);
			}
		};
		map.on("sourcedata", onSourceData);
		map.on("error", (event) => {
			const message = event.error?.message ?? "";
			if (message.includes("Expected varint not more than 10 bytes")) {
				resetTileCache();
			}
		});

		const closePopup = () => {
			detailsRequestRef.current?.abort();
			detailsRequestRef.current = null;
			rcnRequestRef.current?.abort();
			rcnRequestRef.current = null;
			const popup = popupRef.current;
			popupRef.current = null;
			popup?.remove();
		};

		type PopupEntry = { properties: Record<string, unknown> };

		const showListingPopup = (
			properties: Record<string, unknown>,
			center: [number, number],
			stack?: PopupEntry[],
		) => {
			closePopup();
			const popup = new mapboxgl.Popup({
				closeButton: true,
				offset: 12,
				maxWidth: "360px",
				className: "listing-popup-container",
			});
			const entries = stack && stack.length > 1 ? stack : null;
			/** Offer whose details are open; null while the stack list is shown. */
			let active: PopupEntry | null = null;
			let detailsController: AbortController | null = null;
			let rcnController: AbortController | null = null;

			function abortDetails() {
				detailsController?.abort();
				detailsController = null;
				rcnController?.abort();
				rcnController = null;
			}

			function renderDetails(
				entry: PopupEntry,
				state: ListingDetailsState,
			): void {
				if (popupRef.current !== popup || active !== entry) return;
				popup.setHTML(
					(entries ? stackBackButtonHtml(entries.length) : "") +
						listingPopupHtml(entry.properties, state),
				);
				const element = popup.getElement();
				element
					?.querySelector<HTMLButtonElement>("[data-stack-back]")
					?.addEventListener("click", () => {
						abortDetails();
						active = null;
						renderList();
					});
				if (state.status === "error") {
					element
						?.querySelector<HTMLButtonElement>("[data-listing-retry]")
						?.addEventListener("click", () => loadDetails(entry));
				}
				if (state.status === "ready") {
					if (!state.rcn) {
						element
							?.querySelector<HTMLButtonElement>("[data-listing-rcn]")
							?.addEventListener("click", () => {
								loadRcn(entry, state.details);
							});
					}
					const description = element?.querySelector<HTMLElement>(
						"[data-listing-description]",
					);
					const descriptionToggle = element?.querySelector<HTMLButtonElement>(
						"[data-listing-description-toggle]",
					);
					descriptionToggle?.addEventListener("click", () => {
						const expanded =
							description?.classList.toggle("is-expanded") ?? false;
						descriptionToggle.setAttribute("aria-expanded", String(expanded));
						descriptionToggle.textContent = expanded
							? "Pokaż mniej"
							: "Pokaż więcej";
					});
				}
			}

			function loadRcn(entry: PopupEntry, details: ListingDetails): void {
				rcnController?.abort();
				renderDetails(entry, {
					status: "ready",
					details,
					rcn: { status: "loading" },
				});
				const controller = new AbortController();
				rcnController = controller;
				rcnRequestRef.current = controller;
				fetch(`/api/listings/${details.id}/rcn`, {
					signal: controller.signal,
					headers: { Accept: "application/json" },
				})
					.then(async (response) => {
						if (!response.ok) throw new Error(`HTTP ${response.status}`);
						return (await response.json()) as RcnComparables;
					})
					.then((data) => {
						if (
							controller.signal.aborted ||
							popupRef.current !== popup ||
							active !== entry
						) {
							return;
						}
						if (rcnController === controller) rcnController = null;
						if (rcnRequestRef.current === controller) {
							rcnRequestRef.current = null;
						}
						renderDetails(entry, {
							status: "ready",
							details,
							rcn: { status: "ready", data },
						});
					})
					.catch(() => {
						if (
							controller.signal.aborted ||
							popupRef.current !== popup ||
							active !== entry
						) {
							return;
						}
						if (rcnController === controller) rcnController = null;
						if (rcnRequestRef.current === controller) {
							rcnRequestRef.current = null;
						}
						renderDetails(entry, {
							status: "ready",
							details,
							rcn: { status: "error" },
						});
					});
			}

			function loadDetails(entry: PopupEntry): void {
				detailsController?.abort();
				const rawId = entry.properties.id;
				const id = typeof rawId === "number" ? rawId : Number(rawId);
				if (!Number.isSafeInteger(id) || id <= 0) {
					renderDetails(entry, { status: "error" });
					return;
				}

				const cached = detailsCacheRef.current.get(id);
				if (
					cached &&
					Date.now() - cached.cachedAt < LISTING_DETAILS_CACHE_TTL_MS
				) {
					renderDetails(entry, { status: "ready", details: cached.details });
					return;
				}
				detailsCacheRef.current.delete(id);

				renderDetails(entry, { status: "loading" });
				const controller = new AbortController();
				detailsController = controller;
				detailsRequestRef.current = controller;
				fetch(`/api/listings/${id}`, {
					signal: controller.signal,
					headers: { Accept: "application/json" },
				})
					.then(async (response) => {
						if (!response.ok) throw new Error(`HTTP ${response.status}`);
						return (await response.json()) as ListingDetails;
					})
					.then((details) => {
						if (
							controller.signal.aborted ||
							popupRef.current !== popup ||
							active !== entry
						) {
							return;
						}
						detailsCacheRef.current.set(id, {
							details,
							cachedAt: Date.now(),
						});
						if (detailsController === controller) detailsController = null;
						if (detailsRequestRef.current === controller) {
							detailsRequestRef.current = null;
						}
						renderDetails(entry, { status: "ready", details });
					})
					.catch(() => {
						if (
							controller.signal.aborted ||
							popupRef.current !== popup ||
							active !== entry
						) {
							return;
						}
						if (detailsController === controller) detailsController = null;
						if (detailsRequestRef.current === controller) {
							detailsRequestRef.current = null;
						}
						renderDetails(entry, { status: "error" });
					});
			}

			function openEntry(entry: PopupEntry): void {
				abortDetails();
				active = entry;
				loadDetails(entry);
			}

			function renderList(): void {
				const list = entries;
				if (!list || popupRef.current !== popup) return;
				popup.setHTML(
					listingStackPopupHtml(list.map((entry) => entry.properties)),
				);
				const element = popup.getElement();
				for (const button of element?.querySelectorAll<HTMLButtonElement>(
					"[data-stack-listing]",
				) ?? []) {
					button.addEventListener("click", () => {
						const entry = list[Number(button.dataset.stackListing)];
						if (entry) openEntry(entry);
					});
				}
			}

			popup.on("close", () => {
				abortDetails();
				if (popupRef.current === popup) popupRef.current = null;
			});
			popupRef.current = popup;
			popup.setLngLat(center).addTo(map);
			if (entries) {
				renderList();
			} else {
				openEntry({ properties });
			}
		};
		showListingPopupRef.current = showListingPopup;

		let pending: mapboxgl.LngLat | null = null;
		let pendingPoint: mapboxgl.Point | null = null;
		let frame = 0;
		const onMouseMove = (event: mapboxgl.MapMouseEvent) => {
			pending = event.lngLat;
			pendingPoint = event.point;
			if (frame) return;
			frame = requestAnimationFrame(() => {
				frame = 0;
				const lngLat = pending;
				const point = pendingPoint;
				if (!lngLat) return;

				const plannedLayers = togglesRef.current.plannedRail
					? PLANNED_RAIL_LINE_LAYERS.filter((id) => map.getLayer(id))
					: [];
				const hoveringPlanned =
					point && plannedLayers.length > 0
						? map.queryRenderedFeatures(point, { layers: plannedLayers })
								.length > 0
						: false;
				const plannedStationLayers = togglesRef.current.plannedStations
					? PLANNED_STATION_LAYERS.filter((id) => map.getLayer(id))
					: [];
				const hoveringPlannedStation =
					point && plannedStationLayers.length > 0
						? map.queryRenderedFeatures(point, { layers: plannedStationLayers })
								.length > 0
						: false;
				const listingLayers = togglesRef.current.listings
					? [
							LAYER_IDS.listingPoint,
							LAYER_IDS.listingStackBadge,
							LAYER_IDS.listingStackBadgeCount,
						].filter((id) => map.getLayer(id))
					: [];
				const hoveringListing =
					point && listingLayers.length > 0
						? map.queryRenderedFeatures(point, { layers: listingLayers })
								.length > 0
						: false;
				const aggregateLayers = togglesRef.current.listings
					? [LAYER_IDS.listingAggregate].filter((id) => map.getLayer(id))
					: [];
				const aggregateFeature =
					point && aggregateLayers.length > 0
						? map.queryRenderedFeatures(point, { layers: aggregateLayers })[0]
						: undefined;
				const hoveringAggregate = aggregateFeature !== undefined;
				const rcnLayers = togglesRef.current.rcn
					? [LAYER_IDS.rcnCluster, LAYER_IDS.rcnPoint].filter((id) =>
							map.getLayer(id),
						)
					: [];
				const rcnClusterLayers = togglesRef.current.rcn
					? [LAYER_IDS.rcnCluster].filter((id) => map.getLayer(id))
					: [];
				const rcnClusterFeature =
					point && rcnClusterLayers.length > 0
						? map.queryRenderedFeatures(point, { layers: rcnClusterLayers })[0]
						: undefined;
				const hoveringRcn =
					point && rcnLayers.length > 0
						? map.queryRenderedFeatures(point, { layers: rcnLayers }).length > 0
						: false;
				updateAggregateHover(
					aggregateFeature ?? rcnClusterFeature,
					aggregateFeature ? LISTINGS_AGG_SOURCE : RCN_SOURCE,
				);
				map.getCanvas().style.cursor =
					hoveringPlanned ||
					hoveringPlannedStation ||
					hoveringListing ||
					hoveringAggregate ||
					hoveringRcn
						? "pointer"
						: "";

				if (!togglesRef.current.elevation) {
					setElevation(null);
					return;
				}
				const value = map.queryTerrainElevation(lngLat, {
					exaggerated: false,
				});
				setElevation(
					typeof value === "number" && Number.isFinite(value)
						? Math.round(value)
						: null,
				);
			});
		};
		const onMouseOut = () => {
			map.getCanvas().style.cursor = "";
			clearAggregateHover(map, aggregateHoverRef);
			setElevation(null);
		};
		map.on("mousemove", onMouseMove);
		map.on("mouseout", onMouseOut);

		map.on("click", (event) => {
			const aggregateLayers = togglesRef.current.listings
				? [LAYER_IDS.listingAggregate].filter((id) => map.getLayer(id))
				: [];
			const aggregateFeature =
				aggregateLayers.length > 0
					? map.queryRenderedFeatures(event.point, {
							layers: aggregateLayers,
						})[0]
					: undefined;
			if (aggregateFeature) {
				const geometry = (
					aggregateFeature as unknown as {
						geometry?: { type: string; coordinates: [number, number] };
					}
				).geometry;
				if (geometry?.type !== "Point") return;
				const properties = featureProperties(aggregateFeature);
				if (!properties) return;
				const [lng, lat] = geometry.coordinates;
				closePopup();
				const popup = new mapboxgl.Popup({
					closeButton: true,
					offset: 20,
					maxWidth: "240px",
					className: "aggregate-popup-container",
				})
					.setLngLat([lng, lat])
					.setHTML(aggregatePopupHtml(properties))
					.addTo(map);
				popupRef.current = popup;
				popup
					.getElement()
					?.querySelector<HTMLButtonElement>("[data-aggregate-zoom]")
					?.addEventListener("click", () => {
						popup.remove();
						map.easeTo({
							center: [lng, lat],
							zoom: LISTINGS_POINTS_MIN_ZOOM,
						});
					});
				return;
			}

			const listingLayers = togglesRef.current.listings
				? [
						LAYER_IDS.listingPoint,
						LAYER_IDS.listingStackBadge,
						LAYER_IDS.listingStackBadgeCount,
					].filter((id) => map.getLayer(id))
				: [];
			const clickPadding = 6;
			const listingFeatures =
				listingLayers.length > 0
					? map.queryRenderedFeatures(
							[
								[event.point.x - clickPadding, event.point.y - clickPadding],
								[event.point.x + clickPadding, event.point.y + clickPadding],
							],
							{ layers: listingLayers },
						)
					: [];
			const stack: Array<{
				properties: Record<string, unknown>;
				center: [number, number];
			}> = [];
			const seenIds = new Set<string>();
			for (const feature of listingFeatures) {
				const properties = featureProperties(feature);
				if (!properties) continue;
				if (properties.id !== undefined) {
					const key = String(properties.id);
					if (seenIds.has(key)) continue;
					seenIds.add(key);
				}
				const geometry = (
					feature as unknown as {
						geometry?: { type: string; coordinates: [number, number] };
					}
				).geometry;
				stack.push({
					properties,
					center:
						geometry?.type === "Point"
							? geometry.coordinates
							: [event.lngLat.lng, event.lngLat.lat],
				});
			}
			if (stack.length > 0) {
				// The topmost feature anchors the popup; the list is price-ordered.
				const anchor = stack[0];
				stack.sort(
					(a, b) =>
						listingSortPrice(a.properties) - listingSortPrice(b.properties),
				);
				showListingPopup(anchor.properties, anchor.center, stack);
				return;
			}

			const rcnLayers = togglesRef.current.rcn
				? [LAYER_IDS.rcnCluster, LAYER_IDS.rcnPoint].filter((id) =>
						map.getLayer(id),
					)
				: [];
			const rcnFeature =
				rcnLayers.length > 0
					? map.queryRenderedFeatures(event.point, { layers: rcnLayers })[0]
					: undefined;
			const rcnProperties = featureProperties(rcnFeature);
			if (rcnProperties) {
				const geometry = (
					rcnFeature as unknown as {
						geometry?: { type: string; coordinates: [number, number] };
					}
				)?.geometry;
				const center: [number, number] =
					geometry?.type === "Point"
						? geometry.coordinates
						: [event.lngLat.lng, event.lngLat.lat];
				closePopup();
				const popup = new mapboxgl.Popup({
					closeButton: true,
					offset: typeof rcnProperties.count === "number" ? 20 : 12,
					maxWidth: "300px",
					className:
						typeof rcnProperties.count === "number"
							? "aggregate-popup-container"
							: undefined,
				})
					.setLngLat(center)
					.setHTML(rcnPopupHtml(rcnProperties))
					.addTo(map);
				popupRef.current = popup;
				popup
					.getElement()
					?.querySelector<HTMLButtonElement>("[data-rcn-zoom]")
					?.addEventListener("click", () => {
						popup.remove();
						map.easeTo({
							center,
							zoom: Math.max(map.getZoom() + 2, RCN_POINTS_MIN_ZOOM + 1),
						});
					});
				return;
			}

			const plannedLayers = PLANNED_RAIL_LINE_LAYERS.filter((id) =>
				map.getLayer(id),
			);
			const plannedFeature =
				plannedLayers.length > 0
					? map.queryRenderedFeatures(event.point, { layers: plannedLayers })[0]
					: undefined;
			const plannedProperties = featureProperties(plannedFeature);
			if (plannedProperties) {
				closePopup();
				popupRef.current = new mapboxgl.Popup({
					closeButton: true,
					offset: 12,
					maxWidth: "320px",
				})
					.setLngLat(event.lngLat)
					.setHTML(plannedRailPopupHtml(plannedProperties))
					.addTo(map);
				return;
			}

			const plannedStationLayers = PLANNED_STATION_LAYERS.filter((id) =>
				map.getLayer(id),
			);
			const plannedStationFeature =
				plannedStationLayers.length > 0
					? map.queryRenderedFeatures(event.point, {
							layers: plannedStationLayers,
						})[0]
					: undefined;
			const plannedStationProperties = featureProperties(plannedStationFeature);
			if (plannedStationProperties) {
				closePopup();
				popupRef.current = new mapboxgl.Popup({
					closeButton: true,
					offset: 12,
					maxWidth: "320px",
				})
					.setLngLat(event.lngLat)
					.setHTML(plannedStationPopupHtml(plannedStationProperties))
					.addTo(map);
				return;
			}

			if (!togglesRef.current.elevation) return;
			const value = map.queryTerrainElevation(event.lngLat, {
				exaggerated: false,
			});
			const height =
				typeof value === "number" && Number.isFinite(value)
					? `${Math.round(value)} m n.p.m.`
					: "brak danych wysokościowych";
			const lat = event.lngLat.lat.toFixed(5);
			const lng = event.lngLat.lng.toFixed(5);
			closePopup();
			popupRef.current = new mapboxgl.Popup({ closeButton: true, offset: 12 })
				.setLngLat(event.lngLat)
				.setHTML(
					`<div style="font:12px/1.4 system-ui,sans-serif;color:var(--popover-foreground)">
						<div style="font-weight:600;margin-bottom:2px">${height}</div>
						<div style="color:var(--muted-foreground)">${lat}, ${lng}</div>
					</div>`,
				)
				.addTo(map);
		});

		return () => {
			mobileQuery.removeEventListener("change", applyChrome);
			if (frame) cancelAnimationFrame(frame);
			clearAggregateHover(map, aggregateHoverRef);
			map.off("sourcedata", onSourceData);
			closePopup();
			popupRef.current = null;
			showListingPopupRef.current = null;
			(window as unknown as { __map?: mapboxgl.Map }).__map = undefined;
			map.remove();
			mapRef.current = null;
			setMap(null);
		};
	}, []);

	useEffect(() => {
		setSelectionError(null);
		if (!map) return;
		detailsRequestRef.current?.abort();
		detailsRequestRef.current = null;
		rcnRequestRef.current?.abort();
		rcnRequestRef.current = null;
		popupRef.current?.remove();
		popupRef.current = null;
		if (!selectedListingId) return;
		const controller = new AbortController();
		let focus: (() => void) | null = null;
		fetch(`/api/listings/${selectedListingId}`, {
			signal: controller.signal,
			headers: { Accept: "application/json" },
		})
			.then(async (response) => {
				if (!response.ok) throw new Error(`HTTP ${response.status}`);
				return (await response.json()) as ListingDetails;
			})
			.then((details) => {
				if (controller.signal.aborted) return;
				if (details.lat === null || details.lng === null) {
					setSelectionError("Brak lokalizacji dla wybranej oferty.");
					return;
				}
				focus = () => {
					if (controller.signal.aborted || !showListingPopupRef.current) return;
					const reducedMotion = window.matchMedia(
						"(prefers-reduced-motion: reduce)",
					).matches;
					map.flyTo({
						center: [details.lng as number, details.lat as number],
						zoom: 15.5,
						duration: reducedMotion ? 0 : 1200,
						essential: true,
					});
					detailsCacheRef.current.set(details.id, {
						details,
						cachedAt: Date.now(),
					});
					showListingPopupRef.current(
						{
							...details,
							source: details.sourceId,
							color: sourceColor(details.sourceId),
						},
						[details.lng as number, details.lat as number],
					);
				};
				if (initialLoadRef.current) focus();
				else map.once("load", focus);
			})
			.catch((error: unknown) => {
				if (controller.signal.aborted) return;
				setSelectionError(
					error instanceof Error && error.message === "HTTP 404"
						? "Nie znaleziono wybranej oferty."
						: "Nie udało się otworzyć wybranej oferty.",
				);
			});
		return () => {
			controller.abort();
			if (focus) map.off("load", focus);
		};
	}, [map, selectedListingId]);

	useEffect(() => {
		if (!map) return;
		const syncTheme = () => syncAggregateTheme(map);
		syncTheme();
		const observer = new MutationObserver(syncTheme);
		observer.observe(document.documentElement, {
			attributes: true,
			attributeFilter: ["class", "data-theme", "style"],
		});
		const colorScheme = window.matchMedia("(prefers-color-scheme: dark)");
		colorScheme.addEventListener("change", syncTheme);
		map.on("style.load", syncTheme);
		return () => {
			observer.disconnect();
			colorScheme.removeEventListener("change", syncTheme);
			map.off("style.load", syncTheme);
		};
	}, [map]);

	if (!MAPBOX_TOKEN) return <MissingToken />;

	return (
		<div className="relative h-full w-full">
			<div ref={containerRef} className="h-full w-full" />
			{selectionError && (
				<Card
					role="status"
					className="absolute top-[calc(5.5rem+env(safe-area-inset-top))] left-1/2 z-30 w-[min(90vw,360px)] -translate-x-1/2 gap-0 bg-card/95 py-2 shadow-lg backdrop-blur md:top-20"
				>
					<CardContent className="px-3 text-sm text-muted-foreground">
						{selectionError}
					</CardContent>
				</Card>
			)}
			<ListingsStatus
				enabled={toggles.listings}
				loading={listings.loading}
				total={listings.total}
				totalAll={totalAll}
				mode={listings.mode}
				error={listings.error}
				onRetry={listings.refresh}
				onRefresh={listings.refresh}
			/>
			{toggles.elevation && (
				<Card className="pointer-events-none absolute right-4 bottom-24 z-20 hidden min-w-36 gap-0 bg-card/90 py-2 shadow-lg backdrop-blur md:flex">
					<CardContent className="px-3">
						<div className="text-xs text-muted-foreground">
							Wysokość (n.p.m.)
						</div>
						<div className="font-mono text-base tabular-nums">
							{elevation === null ? "—" : `${elevation} m`}
						</div>
					</CardContent>
				</Card>
			)}
		</div>
	);
}
