import type { SessionUser } from "#/lib/session.server";

/**
 * Short cache for the session lookup the root route runs on every
 * navigation. The server stays authoritative: entries expire quickly and are
 * cleared explicitly on sign-out. Nothing is cached during SSR, where module
 * state is shared by different visitors' requests.
 */
const TTL_MS = 30_000;
let cached: { user: SessionUser | null; at: number } | null = null;

export async function currentUser(
	load: () => Promise<SessionUser | null>,
): Promise<SessionUser | null> {
	if (
		typeof window !== "undefined" &&
		cached !== null &&
		Date.now() - cached.at < TTL_MS
	) {
		return cached.user;
	}
	const user = await load();
	if (typeof window !== "undefined") cached = { user, at: Date.now() };
	return user;
}

export function clearCurrentUser(): void {
	cached = null;
}
