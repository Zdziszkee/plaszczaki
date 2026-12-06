/**
 * Curated metadata for planned railway stations and stops in Śląskie and
 * Małopolskie.
 *
 * OpenStreetMap supplies the geometry and the raw station tags; this file adds
 * the public-facing project name, programme, stage and whether a name is still
 * provisional. Announcements come from PKP PLK, city and voivodeship press
 * releases; keep `sourceUrl` pointing at the announcement that names the stop.
 *
 * `ANNOUNCED_STATIONS` is only a coverage checklist: the snapshot script
 * reports entries that have no matching OSM point yet, so missing geometry is
 * visible instead of silently absent from the map.
 */

export type PlannedStationNameStatus = "oficjalna" | "robocza";

export type PlannedStationProject = {
	/** First matching entry wins, so put the most specific patterns first. */
	match: RegExp;
	project: string;
	program: "kolej-plus" | "pkp-plk" | "port-polska" | "ska" | null;
	stage: string | null;
	target: string | null;
	nameStatus: PlannedStationNameStatus | null;
	sourceUrl: string | null;
};

const PLK_PRESS = "https://www.plk-sa.pl/o-spolce/biuro-prasowe/informacje-prasowe";

export const PLANNED_STATION_PROJECTS: PlannedStationProject[] = [
	// Tychy – Bieruń Stary (LK 179). Working names per Tychy/Bieruń notices.
	{
		match: /^Tychy (Urbanowice|Potok)$/i,
		project: "Tychy – Bieruń Stary",
		program: "pkp-plk",
		stage: "przetarg na roboty budowlane",
		target: "2027–2029",
		nameStatus: "robocza",
		sourceUrl: "https://www.tychy.pl/2026/09/07/18-ofert-na-kolej-do-bierunia",
	},
	{
		match: /^Bieruń (Domy Polne|Mleczarnia)$/i,
		project: "Tychy – Bieruń Stary",
		program: "pkp-plk",
		stage: "przetarg na roboty budowlane",
		target: "2027–2029",
		nameStatus: "robocza",
		sourceUrl: "https://kolejowyportal.pl/18-ofert-na-modernizacje-trasy-tychy-bierun-stary",
	},
	{
		match: /^(Tychy Miasto|Tychy Lodowisko|Bieruń Stary)$/i,
		project: "Tychy – Bieruń Stary",
		program: "pkp-plk",
		stage: "przetarg na roboty budowlane",
		target: "2027–2029",
		nameStatus: "oficjalna",
		sourceUrl: "https://www.tychy.pl/2026/09/07/18-ofert-na-kolej-do-bierunia",
	},

	// Orzesze Jaśkowice – Tychy (LK 140/169).
	{
		match: /^Wyry Pszczyńska$/i,
		project: "Orzesze Jaśkowice – Tychy",
		program: "pkp-plk",
		stage: "przetarg na roboty budowlane",
		target: "2027–2029",
		nameStatus: "robocza",
		sourceUrl: "https://kolejowyportal.pl/13-ofert-na-modernizacje-odcinka-orzesze-jaskowice-tychy",
	},
	{
		match: /^(Orzesze Zawiść|Łaziska Kopanina)$/i,
		project: "Orzesze Jaśkowice – Tychy",
		program: "pkp-plk",
		stage: "przywrócenie nieczynnych przystanków",
		target: "2027–2029",
		nameStatus: "oficjalna",
		sourceUrl: "https://kolejowyportal.pl/13-ofert-na-modernizacje-odcinka-orzesze-jaskowice-tychy",
	},

	// Jastrzębie-Zdrój – Pawłowice Śląskie (Kolej Plus).
	{
		match: /^(Jastrzębie-Zdrój|Żory (Wschodnie|Baranowice))/i,
		project: "Jastrzębie-Zdrój – Pawłowice Śląskie",
		program: "kolej-plus",
		stage: "przetarg na roboty budowlane",
		target: "2027–2030",
		nameStatus: "oficjalna",
		sourceUrl: `${PLK_PRESS}/szczegoly/pociagi-wroca-do-jastrzebia-zdroju-plk-sa-oglosily-przetarg-na-roboty-budowlane-11786`,
	},

	// Podłęże–Piekiełko (PKP PLK, KPO).
	{
		match: /^(Gdów|Podłęże Balachówka|Zagórze|Wiatowice|Stróża)/i,
		project: "Podłęże–Piekiełko",
		program: "pkp-plk",
		stage: "w budowie",
		target: "2030–2031",
		nameStatus: "oficjalna",
		sourceUrl: `${PLK_PRESS}/szczegoly/podleze-piekielko-czas-na-najdluzszy-tunel-11772`,
	},

	// Kraków Prądnik Czerwony (SKA, city + PLK).
	{
		match: /^Kraków Prądnik Czerwony$/i,
		project: "SKA Kraków Prądnik Czerwony",
		program: "ska",
		stage: "umowa z wykonawcą",
		target: null,
		nameStatus: "oficjalna",
		sourceUrl:
			"https://krakow.pl/dzielnica_iii_pradnik_czerwony/343924,2316,komunikat,ska_krakow_pradnik_czerwony_coraz_blizej__umowa_podpisana.html",
	},

	// Sucha Beskidzka – Żywiec (LK 97, KPO).
	{
		match: /^Żywiec Amfiteatr$/i,
		project: "Sucha Beskidzka – Żywiec",
		program: "pkp-plk",
		stage: "oddany do ruchu 12.2026",
		target: "2026",
		nameStatus: "oficjalna",
		sourceUrl: `${PLK_PRESS}/szczegoly/szybciej-i-komfortowo-koleja-w-beskidy-jeszcze-w-tym-roku-11659`,
	},
];

export function matchPlannedStationProject(
	name: string,
): PlannedStationProject | null {
	for (const project of PLANNED_STATION_PROJECTS) {
		if (project.match.test(name)) return project;
	}
	return null;
}

/**
 * Stops named in public announcements. Used only to report OSM coverage gaps;
 * nothing is plotted from this list because it has no coordinates.
 */
export const ANNOUNCED_STATIONS: string[] = [
	"Jastrzębie-Zdrój",
	"Jastrzębie-Zdrój Osiedle Barbary",
	"Jastrzębie-Zdrój Bzie",
	"Żory Wschodnie",
	"Żory Baranowice",
	"Tychy Urbanowice",
	"Tychy Potok",
	"Bieruń Domy Polne",
	"Bieruń Mleczarnia",
	"Wyry Pszczyńska",
	"Orzesze Zawiść",
	"Łaziska Kopanina",
	"Gdów",
	"Podłęże Balachówka",
	"Zagórze k. Niepołomic",
	"Wiatowice",
	"Stróża k. Dobrej",
	"Kraków Prądnik Czerwony",
];
