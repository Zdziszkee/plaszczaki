export const PROPERTY_LABELS: Record<string, string> = {
	flat: "mieszkanie",
	house: "dom",
	plot: "działka",
	commercial: "lokal",
	garage: "garaż",
	room: "pokój",
};

export const OFFER_LABELS: Record<string, string> = {
	sale: "sprzedaż",
	rent: "wynajem",
	auction: "aukcja",
	lease: "dzierżawa",
};

export const MARKET_LABELS: Record<string, string> = {
	primary: "rynek pierwotny",
	secondary: "rynek wtórny",
};

export const CONDITION_LABELS: Record<string, string> = {
	to_finish: "do wykończenia",
	move_in_ready: "do zamieszkania",
	do_zamieszkania: "do zamieszkania",
	budynek_w_stanie_do_zamieszkania: "do zamieszkania",
	mieszkanie_w_stanie_do_zamieszkania: "do zamieszkania",
	to_renovate: "do remontu",
	to_refresh: "do odświeżenia",
	very_good: "bardzo dobry",
	mieszkanie_w_bardzo_dobrym_stanie: "bardzo dobry",
	good: "dobry",
	high_standard: "wysoki standard",
	very_high_standard: "bardzo wysoki standard",
	shell_closed: "surowy zamknięty",
	budynek_w_stanie_surowym_zamknietym: "surowy zamknięty",
	shell_open: "surowy otwarty",
	budynek_w_stanie_surowym_otwartym: "surowy otwarty",
	developer: "deweloperski",
	stan_deweloperski: "deweloperski",
	standard: "standard",
	standardowy: "standardowy",
	idealny: "idealny",
	po_remoncie: "po remoncie",
	swiezo_po_remoncie: "świeżo po remoncie",
	wykonczone: "wykonczone",
};

export const BUILDING_TYPE_LABELS: Record<string, string> = {
	block: "blok",
	blok: "blok",
	apartment_building: "apartamentowiec",
	tenement: "kamienica",
	kamienica: "kamienica",
	detached_house: "dom wolnostojący",
	detached: "dom wolnostojący",
	wolnostojacy: "dom wolnostojący",
	budynek_wolnostojacy: "dom wolnostojący",
	semi_detached_house: "dom bliźniaczy",
	blizniak: "dom bliźniaczy",
	row_house: "dom szeregowy",
	szeregowy: "dom szeregowy",
	szeregowiec: "dom szeregowy",
	office: "biurowiec",
	office_building: "biurowiec",
	biurowiec: "biurowiec",
	wiezowiec: "wieżowiec",
	mieszkalno_biurowy: "mieszkalno-biurowy",
	budynek_wielorodzinny: "budynek wielorodzinny",
	warehouse: "magazyn",
	shopping_centre: "centrum handlowe",
	house: "dom",
	private_house: "dom prywatny",
	letniskowy: "dom letniskowy",
	obiekt_stylowy: "obiekt stylowy",
	nowe_budownictwo: "nowe budownictwo",
	infill: "plomba",
	separate: "wolnostojący",
	pozostale: "inny",
	other: "inny",
};

export const BUILDING_MATERIAL_LABELS: Record<string, string> = {
	brick: "cegła",
	aerated_concrete: "beton komórkowy",
	cellular_concrete: "beton komórkowy",
	beton_komorkowy: "beton komórkowy",
	prefabricated_concrete: "beton prefabrykowany",
	concrete: "beton",
	reinforced_concrete: "beton zbrojony",
	silicate: "silikat",
	wood: "drewno",
	mixed: "mieszany",
	mieszany: "mieszany",
	mieszana: "mieszany",
	konstrukcja_mieszana: "mieszana",
	bloczki: "bloczki",
	pustak_ceramiczny: "pustak ceramiczny",
	ytong: "ytong",
	hydroton: "hydroton",
	plyta: "płyta",
	rama_h: "rama H",
	ceramika: "ceramika",
	ceramiczny_porotherm: "ceramika",
	tradycyjna: "tradycyjna",
	beton_cegla: "beton / cegła",
	beton_ocieplony_plyta: "beton ocieplony płytą",
	other: "inny",
};

export const HEATING_LABELS: Record<string, string> = {
	district: "sieciowe",
	centralne_miejskie: "miejskie",
	gas: "gazowe",
	own_boiler_room: "własna kotłownia",
	wlasne_dla_budynku: "własne dla budynku",
	electric: "elektryczne",
	co_elektryczne: "elektryczne",
	heat_pump: "pompa ciepła",
	coal: "węglowe",
	solid_fuel_stove: "piec na paliwo stałe",
	kominkowe: "kominkowe",
	kominek: "kominkowe",
	olejowe: "olejowe",
	opal: "opal",
	centralne: "centralne",
	ogrzewanie_podlogowe: "podłogowe",
	podlogowe: "podłogowe",
	zroznicowane: "zróżnicowane",
	co_gazowe_c_o_wlasne: "gazowe / własne",
	klimatyzacja: "klimatyzacja",
	brak_ogrzewania: "brak",
	n: "brak",
	y: "tak",
	tak: "tak",
	other: "inne",
	brak: "brak",
};

export const WINDOWS_LABELS: Record<string, string> = {
	plastic: "plastikowe",
	wooden: "drewniane",
	wood: "drewniane",
	aluminium: "aluminiowe",
	partially_new: "częściowo nowe",
	new: "nowe",
	antywlamaniowe: "antywłamaniowe",
	witryna: "witryna",
	notany: "brak",
	brak: "brak",
};

export const OWNERSHIP_LABELS: Record<string, string> = {
	full_ownership: "pełna własność",
	limited_ownership: "ograniczona własność",
	share: "udział",
	udzial: "udział",
	usufruct: "użytkowanie",
	wieczyste_uzytkowanie: "użytek wieczysty",
	uzytkowanie_wieczyste: "użytek wieczysty",
	cooperative: "spółdzielcze",
	spoldzielcze_wlasnosciowe: "spółdzielcze własnościowe",
	spoldzielcze_wlasnosciowe_z_kw: "spółdzielcze własnościowe z KW",
	wlasnosc_z_kw: "własność z KW",
	odrebna_wlasnosc_lokalu: "odrębna własność lokalu",
	odrebna_wlasnosc: "odrębna własność",
	spoldzielcze_lokatorskie: "spółdzielcze lokatorskie",
	spol_wlasn_prawo_do_lokalu_z_kw: "spółdzielcze własnościowe z KW",
	wlasnosciowo_spoldzielcze_z_kw: "spółdzielcze własnościowe z KW",
	wspolwlasnosc: "współwłasność",
	wspolnota_malzenska: "wspólnota małżeńska",
	jeden_wlasciciel: "jeden właściciel",
	prawo_wlasnosci: "prawo własności",
	hipoteczne: "własność hipoteczna",
	wlasnosc_hipoteczna: "własność hipoteczna",
	umowa_z_deweloperem: "umowa z deweloperem",
	inna: "inna",
	other: "inna",
};

export const PARKING_LABELS: Record<string, string> = {
	none: "brak",
	street: "ulica",
	garage: "garaż",
	underground: "podziemne",
	surface: "naziemne",
	guarded: "strzeżone",
	parking: "parking",
	miejsce_postojowe: "miejsce postojowe",
	przy_ulicy: "przy ulicy",
	w_bryle: "w bryle budynku",
	inny: "inny",
	inna: "inna",
};

export const SECURITY_LABELS: Record<string, string> = {
	alarm: "alarm",
	gated_area: "ogrodzony teren",
	intercom: "domofon",
	monitoring: "monitoring",
	security_doors: "drzwi ochronne",
	security_guard: "ochrona",
	security_shutters: "role ochronne",
	window_grilles: "kraty w oknach",
	"24_7": "całodobowa ochrona",
};

export const SELLER_TYPE_LABELS: Record<string, string> = {
	agency: "agencja",
	private: "osoba prywatna",
	developer: "deweloper",
	government: "instytucja publiczna",
	bailiff: "komornik",
	insolvency: "syndyk",
	utility: "zakład",
	bank: "bank",
	company: "firma",
};

export function stringValue(value: unknown): string | null {
	if (typeof value !== "string") return null;
	const text = value.trim();
	return text || null;
}

export function formatEnum(
	value: string | null | undefined,
	labels: Record<string, string>,
): string | null {
	const text = stringValue(value);
	if (!text || text === "unknown" || text === "unspecified") return null;
	return labels[text] ?? text.replaceAll("_", " ");
}

export function formatTokenList(
	value: string | null | undefined,
	labels: Record<string, string>,
): string | null {
	const text = stringValue(value);
	if (!text || text === "unknown" || text === "unspecified") return null;
	const uniqueTokens = [
		...new Set(
			text
				.split("+")
				.map((token) => token.trim())
				.filter(Boolean),
		),
	];
	const tokens =
		uniqueTokens.length > 1
			? uniqueTokens.filter((token) => token !== "none")
			: uniqueTokens;
	return tokens
		.map((token) => labels[token] ?? token.replaceAll("_", " "))
		.join(", ");
}
