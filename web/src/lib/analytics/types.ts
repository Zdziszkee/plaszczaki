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

export const ANALYTICS_MARKETS = ["primary", "secondary"] as const;
export type AnalyticsMarket = (typeof ANALYTICS_MARKETS)[number];

/** Time scopes offered by the page; 0 means the whole available history. */
export const ANALYTICS_MONTH_OPTIONS = [1, 3, 6, 12, 36, 60, 120, 0] as const;
export type AnalyticsMonths = (typeof ANALYTICS_MONTH_OPTIONS)[number];

export const ANALYTICS_ROOM_OPTIONS = ["1", "2", "3", "4", "5+"] as const;
export type AnalyticsRooms = (typeof ANALYTICS_ROOM_OPTIONS)[number];

export type AnalyticsSearch = {
	offerType: AnalyticsOfferType;
	propertyType: AnalyticsPropertyType;
	prices: AnalyticsPriceMode;
	city?: string;
	rooms?: AnalyticsRooms;
	market?: AnalyticsMarket;
	/** Calendar year filter (document date / publication); overrides `months`. */
	year?: number;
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
	months: 0,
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

/** Per-chart time scope for the /analizy charts (independent of the global RCN/macrowindow). */
export const CHART_MONTH_OPTIONS = [1, 3, 12, 36, 60, 120, 0] as const;
export type ChartMonths = (typeof CHART_MONTH_OPTIONS)[number];
export type ChartScope = { [key: string]: ChartMonths };

export type OffersPayload = {
	generatedAt: string;
	propertyType: AnalyticsPropertyType;
	offerType: AnalyticsOfferType;
	prices: AnalyticsPriceMode;
	total: number;
	years: number[];
	cities: { name: string; count: number }[];
	cityMedians: MedianPoint[];
	histogram: HistogramPayload;
	scatter: { area: number; pricePerM2: number; price: number }[];
	byRooms: MedianPoint[];
	byRoomsTotal: MedianPoint[];
	rentByRooms: MedianPoint[];
	plotBuckets: MedianPoint[];
	byPlotBuildability: MedianPoint[];
	byLandCategory: MedianPoint[];
	byCondition: MedianPoint[];
	byDecade: MedianPoint[];
	byYearElevator: {
		year: number;
		elevator: boolean | null;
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
	years: number[];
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
	areaBuckets: MedianPoint[];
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

export type MacroSupplyPoint = {
	year: number;
	completed: number | null;
	permits: number | null;
	population: number | null;
};

export type MacroHousingSupply = {
	updatedAt: string | null;
	poland: {
		dwellingsPer1000: number | null;
		floorAreaPerPersonM2: number | null;
		personsPerDwelling: number | null;
		dwellingsStock: number | null;
		completed: number | null;
		completedYearAgo: number | null;
		completedForSaleOrRent: number | null;
		permits: number | null;
		population: number | null;
		populationChange: number | null;
		netForeignMigration: number | null;
		medianAge: number | null;
		populationForecast: {
			year2030: number | null;
			year2040: number | null;
			year2050: number | null;
		} | null;
		completedYearToDate: {
			year: number;
			month: number;
			completed: number;
			completedYearAgo: number;
			changePct: number;
		} | null;
	} | null;
	malopolskie: {
		name: string;
		completed: number | null;
		permits: number | null;
		populationChange: number | null;
		dwellingsPer1000: number | null;
	} | null;
	history: MacroSupplyPoint[];
};

export type MacroEntryThreshold = {
	asOf: string | null;
	flatAreaM2: number | null;
	downPaymentPct: number | null;
	termYears: number | null;
	cities: {
		city: string;
		requiredGrossMonthly: number;
		installment: number;
		employeesAbovePct: number;
		pricePerM2: number;
		m2ForMedianWage: number;
	}[];
};

export type MacroWages = {
	period: string | null;
	averagePln: number | null;
	medianPln: number | null;
	medianPeriod: string | null;
	shareBelowMeanPct: number | null;
	realYoyPct: number | null;
};

export type MacroLandPrices = {
	windowFrom: string | null;
	dataUntil: string | null;
	country: {
		medianM2: number;
		p25M2: number;
		p75M2: number;
		medianAreaM2: number;
		medianPricePln: number;
		transactions: number;
	} | null;
	voivodeships: {
		name: string;
		medianM2: number;
		p25M2: number;
		p75M2: number;
		transactions: number;
	}[];
};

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
	supply: MacroHousingSupply | null;
	entryThreshold: MacroEntryThreshold | null;
	wages: MacroWages | null;
	landPrices: MacroLandPrices | null;
};

export const MACRO_ATTRIBUTION =
	"Źródło: finwire.pl (CC BY 4.0) na danych NBP, GUS, Eurostat i Ministerstwa Finansów; fallback: FRED.";

/**
 * Analytics currently cover one voivodeship. The rollup filters to it so a
 * future `rcn sync` of another region cannot silently change the medians.
 */
export const ANALYTICS_RCN_REGION = "malopolskie";
