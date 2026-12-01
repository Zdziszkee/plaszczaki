/** Client-safe shapes for the /analizy page. */

export const ANALYTICS_OFFER_TYPES = [
	"sale",
	"rent",
	"auction",
	"lease",
] as const;
export type AnalyticsOfferType = (typeof ANALYTICS_OFFER_TYPES)[number];

export const ANALYTICS_PROPERTY_TYPES = [
	"flat",
	"house",
	"plot",
	"commercial",
	"garage",
] as const;
export type AnalyticsPropertyType = (typeof ANALYTICS_PROPERTY_TYPES)[number];

export const ANALYTICS_PRICE_MODES = ["real", "nominal"] as const;
export type AnalyticsPriceMode = (typeof ANALYTICS_PRICE_MODES)[number];

export const ANALYTICS_RCN_KINDS = ["flat", "plot"] as const;
export type AnalyticsRcnKind = (typeof ANALYTICS_RCN_KINDS)[number];

export const ANALYTICS_RCN_MARKETS = ["all", "primary", "secondary"] as const;
export type AnalyticsRcnMarket = (typeof ANALYTICS_RCN_MARKETS)[number];

export const ANALYTICS_MONTH_OPTIONS = [1, 3, 6, 12, 36, 60, 120] as const;
export type AnalyticsMonths = (typeof ANALYTICS_MONTH_OPTIONS)[number];

export const ANALYTICS_ROOM_OPTIONS = ["1", "2", "3", "4", "5+"] as const;
export type AnalyticsRooms = (typeof ANALYTICS_ROOM_OPTIONS)[number];

export type AnalyticsSearch = {
	offerType: AnalyticsOfferType;
	propertyType: AnalyticsPropertyType;
	prices: AnalyticsPriceMode;
	city?: string;
	rooms?: AnalyticsRooms;
	rcnKind: AnalyticsRcnKind;
	rcnMarket: AnalyticsRcnMarket;
	months: AnalyticsMonths;
};

export const DEFAULT_ANALYTICS_SEARCH: AnalyticsSearch = {
	offerType: "sale",
	propertyType: "flat",
	prices: "real",
	rcnKind: "flat",
	rcnMarket: "secondary",
	months: 12,
};

export type MedianPoint = {
	key: string;
	label: string;
	count: number;
	median: number;
	p25: number;
	p75: number;
};

export type HistogramBin = { from: number; to: number; count: number };

export type Quantiles = {
	count: number;
	median: number;
	p25: number;
	p75: number;
	min: number;
	max: number;
};

export type HistogramPayload = {
	bins: HistogramBin[];
	quantiles: Quantiles | null;
	binWidth: number;
};

export type OffersPayload = {
	generatedAt: string;
	propertyType: AnalyticsPropertyType;
	offerType: AnalyticsOfferType;
	prices: AnalyticsPriceMode;
	total: number;
	cities: { name: string; count: number }[];
	cityMedians: MedianPoint[];
	histogram: HistogramPayload;
	scatter: { area: number; pricePerM2: number; price: number }[];
	byRooms: MedianPoint[];
	rentByRooms: MedianPoint[];
	plotBuckets: MedianPoint[];
	byCondition: MedianPoint[];
	byDecade: MedianPoint[];
	byBuilding: {
		label: string;
		elevator: boolean;
		count: number;
		median: number;
	}[];
	coverage: {
		id: string;
		label: string;
		count: number;
		geocoded: number;
		priced: number;
	}[];
};

export type RcnQuarterPoint = {
	key: string;
	label: string;
	primary: number | null;
	secondary: number | null;
	primaryCount: number;
	secondaryCount: number;
};

export type RcnVolumePoint = {
	key: string;
	label: string;
	flat: number;
	plot: number;
	building: number;
	premises: number;
};

export type PlotQuarterPoint = {
	key: string;
	label: string;
	median: number | null;
	medianTotal: number | null;
	count: number;
};

export type RcnPayload = {
	generatedAt: string;
	prices: AnalyticsPriceMode;
	total: number;
	monthly: MedianPoint[];
	monthlyTotal: MedianPoint[];
	rooms: MedianPoint[];
	marketShare: {
		key: string;
		label: string;
		primary: number;
		secondary: number;
		sharePrimaryPct: number;
	}[];
	quarterly: RcnQuarterPoint[];
	volume: RcnVolumePoint[];
	histogram: HistogramPayload;
	histogramTotal: HistogramPayload;
	counties: MedianPoint[];
	plotQuarterly: PlotQuarterPoint[];
	cities: { name: string; count: number }[];
	coverage: {
		regionId: string;
		objectKind: string;
		finishedAt: string | null;
		importedRows: number | null;
		status: string;
	}[];
};

export type GapRow = {
	city: string;
	offerCount: number;
	offerMedian: number;
	rcnCount: number;
	rcnMedian: number;
	gapPct: number;
};

export type GapPayload = {
	generatedAt: string;
	months: number;
	rows: GapRow[];
};

export type MacroSeriesPoint = { period: string; value: number };

export type MacroPayload = {
	generatedAt: string;
	stale: boolean;
	errors: string[];
	referenceRate: {
		latest: number | null;
		date: string | null;
		points: MacroSeriesPoint[];
	} | null;
	interbank: { latest: number | null; points: MacroSeriesPoint[] } | null;
	cpi: {
		latest: number | null;
		period: string | null;
		points: MacroSeriesPoint[];
	} | null;
	bondYield: {
		latest: number | null;
		period: string | null;
		points: MacroSeriesPoint[];
		spread: MacroSeriesPoint[];
	} | null;
	mortgage: {
		rrsoMedian: number | null;
		nominalMedian: number | null;
		marginMedian: number | null;
		sampleSize: number;
	} | null;
	creditStress: {
		national: number | null;
		regions: { name: string; slug: string; stressPct: number }[];
	} | null;
	rentYield: {
		cities: {
			name: string;
			grossYieldPct: number;
			netYieldPct: number | null;
			paybackYears: number | null;
		}[];
	} | null;
	wibor: {
		latest: number | null;
		date: string | null;
		points: MacroSeriesPoint[];
	} | null;
	polstr: {
		oneMonth: number | null;
		threeMonth: number | null;
		sixMonth: number | null;
		date: string | null;
		points: MacroSeriesPoint[];
	} | null;
};

export const MACRO_ATTRIBUTION =
	"Źródło: finwire.pl (CC BY 4.0) na danych NBP, GUS, Eurostat i Ministerstwa Finansów; fallback: FRED.";

/**
 * Analytics currently cover one voivodeship. The rollup filters to it so a
 * future `rcn sync` of another region cannot silently change the medians.
 */
export const ANALYTICS_RCN_REGION = "malopolskie";
