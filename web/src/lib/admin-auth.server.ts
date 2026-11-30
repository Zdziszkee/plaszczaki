import { getRequest, setResponseHeader } from "@tanstack/react-start/server";
import { eq } from "drizzle-orm";
import { db } from "#/db";
import { user } from "#/db/schema";
import { adminUserIds, auth } from "#/lib/auth";
import {
	type AdminSessionResult,
	type AdminSessionUser,
	SourceAdminError,
} from "#/lib/source-admin-types";

const ADMIN_ROLE = "admin";

function expectedOrigin(): string {
	const configuredBaseUrl = process.env.BETTER_AUTH_URL?.trim();
	if (configuredBaseUrl) {
		try {
			return new URL(configuredBaseUrl).origin;
		} catch {
			throw new SourceAdminError(
				"VALIDATION",
				"BETTER_AUTH_URL mała nieprawidłowy format",
				500,
			);
		}
	}
	return new URL(getRequest().url).origin;
}

export function assertSameOrigin(method: "GET" | "POST"): void {
	const request = getRequest();
	if (request.method !== method) {
		throw new SourceAdminError("CROSS_ORIGIN", "Niezgodna metoda żądania", 405);
	}

	const fetchSite = request.headers.get("sec-fetch-site");
	if (fetchSite && fetchSite !== "same-origin" && fetchSite !== "none") {
		throw new SourceAdminError(
			"CROSS_ORIGIN",
			"Żądanie musi pochodzić z tej samej witryny",
			403,
		);
	}

	const origin = request.headers.get("origin");
	if (method === "POST" && !origin) {
		throw new SourceAdminError("CROSS_ORIGIN", "Brak nagłówka Origin", 403);
	}
	if (origin && origin !== expectedOrigin()) {
		throw new SourceAdminError(
			"CROSS_ORIGIN",
			"Żądanie musi pochodzić z tej samej witryny",
			403,
		);
	}
}

export function prepareAdminResponse(method: "GET" | "POST"): void {
	setResponseHeader("Cache-Control", "no-store");
	setResponseHeader("Pragma", "no-cache");
	assertSameOrigin(method);
}

function hasAdminRole(role: string | null): boolean {
	return (role ?? "")
		.split(",")
		.map((value) => value.trim())
		.includes(ADMIN_ROLE);
}

export async function requireAdmin(): Promise<AdminSessionUser> {
	const session = await auth.api.getSession({
		headers: getRequest().headers,
		query: { disableCookieCache: true, disableRefresh: true },
	});
	if (!session) {
		throw new SourceAdminError("UNAUTHORIZED", "Wymagane logowanie", 401);
	}
	if (session.session.impersonatedBy) {
		throw new SourceAdminError(
			"FORBIDDEN",
			"Sesja impersonacji nie może zmieniać ustawień",
			403,
		);
	}

	const currentUser = await db.query.user.findFirst({
		where: eq(user.id, session.user.id),
	});
	if (!currentUser) {
		throw new SourceAdminError("UNAUTHORIZED", "Wymagane logowanie", 401);
	}

	const banIsActive =
		currentUser.banned &&
		(!currentUser.banExpires || currentUser.banExpires.getTime() > Date.now());
	if (banIsActive) {
		throw new SourceAdminError("FORBIDDEN", "Konto jest zablokowane", 403);
	}

	const configuredAdmin = adminUserIds?.includes(currentUser.id) ?? false;
	if (!configuredAdmin && !hasAdminRole(currentUser.role)) {
		throw new SourceAdminError(
			"FORBIDDEN",
			"Wymagane uprawnienia administratora",
			403,
		);
	}

	return {
		id: currentUser.id,
		email: currentUser.email,
		name: currentUser.name,
		role: currentUser.role,
	};
}

export async function adminSessionData(): Promise<AdminSessionResult> {
	try {
		const actor = await requireAdmin();
		return { user: actor, isAdmin: true };
	} catch (error) {
		if (error instanceof SourceAdminError) {
			if (error.code === "UNAUTHORIZED") return { user: null, isAdmin: false };
			if (error.code === "FORBIDDEN") return { user: null, isAdmin: false };
		}
		throw error;
	}
}
