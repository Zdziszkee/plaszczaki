#!/usr/bin/env bun
/**
 * Regenerate `web/public/data/planned-stations.geojson` from OpenStreetMap.
 *
 * Planned and under-construction railway stations/stops in Śląskie (PL-24)
 * and Małopolskie (PL-12): heavy-rail stations and halts tagged with
 * `railway=construction|proposed` plus a `construction`/`proposed` subtype,
 * `public_transport=station`, or the lifecycle-prefix form
 * `construction:railway`/`proposed:railway`. Platforms and tram stops are
 * skipped.
 *
 * Project names, stages and provisional-name flags come from
 * `planned-stations-projects.ts`; OSM stays the only source of coordinates.
 *
 * Usage: bun run data:planned-stations
 */

import { mkdir } from "node:fs/promises";
import { dirname, join } from "node:path";

import {
	ANNOUNCED_STATIONS,
	matchPlannedStationProject,
} from "./planned-stations-projects";

const OUTPUT_FILE = join(
	import.meta.dir,
	"..",
	"public",
	"data",
	"planned-stations.geojson",
);
const VERSION_FILE = join(
	import.meta.dir,
	"..",
	"src",
	"components",
	"map",
	"planned-stations-snapshot.ts",
);

/** Tried in order; public Overpass instances are often busy. */
const OVERPASS_ENDPOINTS = [
	"https://overpass.openstreetmap.fr/api/interpreter",
	"https://overpass-api.de/api/interpreter",
	"https://overpass.kumi.systems/api/interpreter",
	"https://overpass.private.coffee/api/interpreter",
];

const OVERPASS_QUERY = `[out:json][timeout:240];
area["ISO3166-2"="PL-24"]->.slaskie;
area["ISO3166-2"="PL-12"]->.malopolskie;
(
  nwr["railway"~"^(construction|proposed)$"]["construction"~"^(station|halt)$"](area.slaskie);
  nwr["railway"~"^(construction|proposed)$"]["proposed"~"^(station|halt)$"](area.slaskie);
  nwr["railway"~"^(construction|proposed)$"]["public_transport"="station"](area.slaskie);
  nwr["construction:railway"~"^(station|halt)$"](area.slaskie);
  nwr["proposed:railway"~"^(station|halt)$"](area.slaskie);
  nwr["railway"~"^(construction|proposed)$"]["construction"~"^(station|halt)$"](area.malopolskie);
  nwr["railway"~"^(construction|proposed)$"]["proposed"~"^(station|halt)$"](area.malopolskie);
  nwr["railway"~"^(construction|proposed)$"]["public_transport"="station"](area.malopolskie);
  nwr["construction:railway"~"^(station|halt)$"](area.malopolskie);
  nwr["proposed:railway"~"^(station|halt)$"](area.malopolskie);
);
out tags center;`;

type OsmElement = {
	type: "node" | "way" | "relation";
	id: number;
	lat?: number;
	lon?: number;
	center?: { lat: number; lon: number };
	tags?: Record<string, string>;
};

type OverpassResponse = { elements?: OsmElement[] };

type PlannedStationFeature = {
	type: "Feature";
	id: string;
	properties: {
		name: string | null;
		/** `robocza` when the investor still calls the stop a working name. */
		name_status: "oficjalna" | "robocza" | null;
		status: "construction" | "proposed";
		kind: "station" | "halt";
		operator: string | null;
		ref: string | null;
		program: string | null;
		project: string | null;
		stage: string | null;
		target: string | null;
		source_url: string | null;
	};
	geometry: { type: "Point"; coordinates: [number, number] };
};

function stationKind(tags: Record<string, string>): "station" | "halt" | null {
	const subtype =
		tags["construction:railway"] ??
		tags["proposed:railway"] ??
		tags.construction ??
		tags.proposed;
	if (subtype === "station") return "station";
	if (subtype === "halt") return "halt";
	if (tags.public_transport === "station" && tags.train !== "no") {
		return tags.train === "yes" ? "station" : "halt";
	}
	return null;
}

function stationStatus(tags: Record<string, string>): "construction" | "proposed" {
	if (
		tags["construction:railway"] ||
		tags.railway === "construction" ||
		tags.construction
	) {
		return "construction";
	}
	return "proposed";
}

function coordinates(element: OsmElement): [number, number] | null {
	if (typeof element.lat === "number" && typeof element.lon === "number") {
		return [element.lon, element.lat];
	}
	if (element.center) return [element.center.lon, element.center.lat];
	return null;
}

async function fetchOverpass(): Promise<OverpassResponse> {
	let lastError: unknown;
	for (const endpoint of OVERPASS_ENDPOINTS) {
		// Busy public instances answer with HTML error pages or short JSON
		// fragments; a second attempt on the same endpoint usually clears it.
		for (let attempt = 1; attempt <= 2; attempt += 1) {
			try {
				console.log(
					`Pobieranie OSM: ${endpoint}${attempt > 1 ? " (ponowienie)" : ""}`,
				);
				const response = await fetch(endpoint, {
					method: "POST",
					headers: {
						"content-type": "application/x-www-form-urlencoded",
						"user-agent": "plaszczaki-map-planned-stations/1.0",
					},
					body: new URLSearchParams({ data: OVERPASS_QUERY }),
					signal: AbortSignal.timeout(240_000),
				});
				if (!response.ok) {
					throw new Error(`HTTP ${response.status} ${response.statusText}`);
				}
				const payload = (await response.json()) as OverpassResponse;
				if (!Array.isArray(payload.elements)) {
					throw new Error("odpowiedź bez listy elementów");
				}
				return payload;
			} catch (error) {
				lastError = error;
				console.warn(
					`Nie udało się pobrać z ${endpoint}: ${
						error instanceof Error ? error.message : String(error)
					}`,
				);
				if (attempt === 1) await Bun.sleep(5_000);
			}
		}
	}
	throw new Error(
		`Nie udało się pobrać danych OSM: ${
			lastError instanceof Error ? lastError.message : String(lastError)
		}`,
	);
}

const payload = await fetchOverpass();
const elements = payload.elements ?? [];
console.log(`Otrzymano ${elements.length} elementów OSM.`);

const features: PlannedStationFeature[] = [];
let skipped = 0;

for (const element of elements) {
	const tags = element.tags ?? {};
	const point = coordinates(element);
	const kind = stationKind(tags);
	const name = tags.name?.trim();
	if (!point || !kind || !name || tags.tram === "yes") {
		skipped += 1;
		continue;
	}

	const curated = matchPlannedStationProject(name);
	features.push({
		type: "Feature",
		id: `${element.type}/${element.id}`,
		properties: {
			name,
			name_status: curated?.nameStatus ?? null,
			status: stationStatus(tags),
			kind,
			operator: tags["operator:short"] ?? tags.operator ?? null,
			ref: tags.ref ?? null,
			program: curated?.program ?? null,
			project: curated?.project ?? null,
			stage: curated?.stage ?? null,
			target: curated?.target ?? null,
			source_url: curated?.sourceUrl ?? null,
		},
		geometry: { type: "Point", coordinates: point },
	});
}

features.sort((a, b) =>
	(a.properties.name ?? "").localeCompare(b.properties.name ?? "", "pl"),
);

const statusCounts = features.reduce<Record<string, number>>((counts, feature) => {
	counts[feature.properties.status] =
		(counts[feature.properties.status] ?? 0) + 1;
	return counts;
}, {});

// Announcements name stops that OSM may not map yet; keep the gap visible.
const normalizeStationName = (name: string) =>
	name
		.toLowerCase()
		// "ł" has no canonical decomposition, so map it before stripping marks.
		.replace(/ł/g, "l")
		.normalize("NFD")
		.replace(/\p{M}/gu, "")
		.replace(/[^\p{L}\p{N}]+/gu, " ")
		// Announcements abbreviate "koło" as "k."; OSM usually spells it out.
		.replace(/\b(kolo|k)\b/g, " ")
		.replace(/\s+/g, " ")
		.trim();
const mappedNames = features.map((feature) =>
	normalizeStationName(feature.properties.name ?? ""),
);
const missingAnnounced = ANNOUNCED_STATIONS.filter((name) => {
	const announced = normalizeStationName(name);
	return !mappedNames.some(
		(mapped) => mapped.startsWith(announced) || announced.startsWith(mapped),
	);
});

const generatedAt = new Date().toISOString();
const collection = {
	type: "FeatureCollection",
	metadata: {
		source: "OpenStreetMap contributors",
		sourceUrl: "https://www.openstreetmap.org",
		license: "ODbL-1.0",
		licenseUrl: "https://www.openstreetmap.org/copyright",
		generatedAt,
		voivodeships: ["PL-24", "PL-12"],
		query:
			"railway=construction|proposed + construction/proposed=station|halt, public_transport=station, construction:railway/proposed:railway=station|halt",
		note: "Migawka danych OSM planowanych stacji i przystanków; nie jest to oficjalny harmonogram inwestycji. Nazwy oznaczone jako robocze mogą się zmienić.",
	},
	features,
};

await mkdir(dirname(OUTPUT_FILE), { recursive: true });
await mkdir(dirname(VERSION_FILE), { recursive: true });
await Bun.write(OUTPUT_FILE, JSON.stringify(collection));
// Changing the URL invalidates browser caches that still hold an older snapshot.
await Bun.write(
	VERSION_FILE,
	`/** Generated by \`bun run data:planned-stations\`. Do not edit. */\nexport const PLANNED_STATIONS_SNAPSHOT_VERSION = ${JSON.stringify(generatedAt)};\n`,
);

console.log(
	`Zapisano ${features.length} przystanków (${statusCounts.construction ?? 0} w budowie, ${
		statusCounts.proposed ?? 0
	} planowanych), pominięto ${skipped}.`,
);
if (missingAnnounced.length > 0) {
	console.log(
		`Brak geometrii OSM dla ${missingAnnounced.length} ogłoszonych przystanków: ${missingAnnounced.join(", ")}`,
	);
}
console.log(`Plik: ${OUTPUT_FILE}`);
