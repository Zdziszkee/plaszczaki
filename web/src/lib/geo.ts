/** Great-circle distance shared by RCN comparables and alert matching. */

const EARTH_RADIUS_KM = 6371.0088;

/** Haversine distance in kilometres between two WGS84 points. */
export function haversineKm(
	lat1: number,
	lng1: number,
	lat2: number,
	lng2: number,
): number {
	const toRadians = (degrees: number) => (degrees * Math.PI) / 180;
	const deltaLat = toRadians(lat2 - lat1);
	const deltaLng = toRadians(lng2 - lng1);
	const startLat = toRadians(lat1);
	const endLat = toRadians(lat2);
	const haversine =
		Math.sin(deltaLat / 2) ** 2 +
		Math.cos(startLat) * Math.cos(endLat) * Math.sin(deltaLng / 2) ** 2;
	return 2 * EARTH_RADIUS_KM * Math.asin(Math.sqrt(Math.min(1, haversine)));
}
