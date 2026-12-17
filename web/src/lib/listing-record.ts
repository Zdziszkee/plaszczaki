import type { ListingRecord } from "#/lib/listing-types";

type DateLike = Date | number | string | null;

function timestamp(value: DateLike): number | null {
	if (value === null) return null;
	if (value instanceof Date) return value.getTime();
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? null : date.getTime();
}

function requiredTimestamp(value: DateLike): number {
	return timestamp(value) ?? 0;
}

type ListingRow = {
	id: number;
	externalId: string;
	canonicalKey: string | null;
	url: string;
	title: string | null;
	description: string | null;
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
	availableFrom: DateLike;
	voivodeship: string | null;
	county: string | null;
	commune: string | null;
	city: string | null;
	district: string | null;
	street: string | null;
	addressText: string | null;
	lat: number | null;
	lng: number | null;
	geoSource: string | null;
	images: string[];
	sourceId: string;
	sellerType: string | null;
	sellerName: string | null;
	publishedAt: DateLike;
	modifiedAt: DateLike;
	firstSeenAt: DateLike;
	lastSeenAt: DateLike;
	auctionDate: DateLike;
	auctionRound: number | null;
	caseNumber: string | null;
	extractionMethod: string;
	extractionModel: string | null;
	extra: Record<string, unknown>;
	facts: ListingRecord["facts"];
	plotBuildability: ListingRecord["plotBuildability"];
	parcelId: string | null;
	parcelLandUse: string | null;
	parcelLandCategory: string | null;
	parcelMpzpStatus: string | null;
	parcelMpzpRef: string | null;
	parcelMpzpChangedAt: DateLike;
	parcelPogStatus: string | null;
	parcelPogRef: string | null;
	parcelPogChangedAt: DateLike;
	parcelCheckedAt: DateLike;
	parcelSourceUpdatedAt: DateLike;
	parcelFacts: ListingRecord["parcelFacts"];
};

export function toListingRecord(
	row: ListingRow,
	sourceLabel: string | null,
): ListingRecord {
	return {
		...row,
		parcelLandCategory:
			row.parcelLandCategory as ListingRecord["parcelLandCategory"],
		parcelMpzpStatus: row.parcelMpzpStatus as ListingRecord["parcelMpzpStatus"],
		parcelPogStatus: row.parcelPogStatus as ListingRecord["parcelPogStatus"],
		availableFrom: timestamp(row.availableFrom),
		publishedAt: timestamp(row.publishedAt),
		modifiedAt: timestamp(row.modifiedAt),
		firstSeenAt: requiredTimestamp(row.firstSeenAt),
		lastSeenAt: requiredTimestamp(row.lastSeenAt),
		auctionDate: timestamp(row.auctionDate),
		parcelMpzpChangedAt: timestamp(row.parcelMpzpChangedAt),
		parcelPogChangedAt: timestamp(row.parcelPogChangedAt),
		parcelCheckedAt: timestamp(row.parcelCheckedAt),
		parcelSourceUpdatedAt: timestamp(row.parcelSourceUpdatedAt),
		sourceLabel,
	};
}
