import type {
	ListingFacts,
	ListingParcelFacts,
	ListingPlan,
	ParcelLandCategory,
	ParcelPlanStatus,
	PlotBuildability,
} from "#/lib/listing-types";

/** Canonical listing fields returned by the map's on-demand detail endpoint. */
export type ListingDetails = {
	id: number;
	sourceId: string;
	sourceLabel: string;
	externalId: string;
	url: string;
	title: string | null;
	descriptionPreview: string | null;
	offerType: string;
	propertyType: string;
	market: string | null;
	priceKind: string;
	priceUnit: string;
	pricePln: number | null;
	rentPln: number | null;
	depositPln: number | null;
	pricePerM2Pln: number | null;
	areaM2: number | null;
	landAreaM2: number | null;
	rooms: number | null;
	floor: number | null;
	floorLabel: string | null;
	buildYear: number | null;
	condition: string | null;
	buildingType: string | null;
	buildingMaterial: string | null;
	heating: string | null;
	windowsType: string | null;
	ownership: string | null;
	energyCertificate: string | null;
	ceilingHeightM: number | null;
	buildingFloors: number | null;
	elevator: boolean | null;
	parking: string | null;
	parkingSpaces: number | null;
	balcony: boolean | null;
	terrace: boolean | null;
	garden: boolean | null;
	furnished: boolean | null;
	petsAllowed: boolean | null;
	airConditioning: boolean | null;
	security: string | null;
	internet: boolean | null;
	fenced: boolean | null;
	administrativeRentPln: number | null;
	estimatePln: number | null;
	availableFrom: string | null;
	voivodeship: string | null;
	county: string | null;
	commune: string | null;
	city: string | null;
	district: string | null;
	street: string | null;
	addressText: string | null;
	lat: number | null;
	lng: number | null;
	images: string[];
	sellerType: string | null;
	sellerName: string | null;
	publishedAt: string | null;
	firstSeenAt: string;
	auctionDate: string | null;
	auctionRound: number | null;
	caseNumber: string | null;
	facts: ListingFacts | null;
	plotBuildability: PlotBuildability | null;
	parcelId: string | null;
	parcelLandUse: string | null;
	parcelLandCategory: ParcelLandCategory | null;
	parcelMpzpStatus: ParcelPlanStatus | null;
	parcelMpzpRef: string | null;
	parcelMpzpChangedAt: string | null;
	parcelPogStatus: ParcelPlanStatus | null;
	parcelPogRef: string | null;
	parcelPogChangedAt: string | null;
	parcelCheckedAt: string | null;
	parcelSourceUpdatedAt: string | null;
	parcelFacts: ListingParcelFacts | null;
	plans: ListingPlan[];
};
