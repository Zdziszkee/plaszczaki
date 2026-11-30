import { auth } from "#/lib/auth";

/**
 * Site-wide authentication gate.
 *
 * Every request that can read data or trigger mutations must carry a valid
 * Better Auth session: HTML documents redirect to `/login`, while API routes
 * and server functions answer `401`. Only the auth endpoints and the public
 * login/registration screens are exempt.
 */

const AUTH_ROUTE_PREFIX = "/api/auth";
const LOGIN_PATH = "/login";
const REGISTER_PATH = "/register";

export function publicSignupEnabled(): boolean {
	return process.env.BETTER_AUTH_ALLOW_PUBLIC_SIGNUP === "true";
}

function isAuthRoute(pathname: string): boolean {
	return (
		pathname === AUTH_ROUTE_PREFIX ||
		pathname.startsWith(`${AUTH_ROUTE_PREFIX}/`)
	);
}

function isDocumentRequest(request: Request): boolean {
	if (request.method !== "GET" && request.method !== "HEAD") return false;
	return (request.headers.get("accept") ?? "").includes("text/html");
}

function loginLocation(request: Request, next: string): URL {
	const target = new URL(LOGIN_PATH, request.url);
	if (
		next &&
		next !== "/" &&
		next !== LOGIN_PATH &&
		!next.startsWith(`${LOGIN_PATH}?`)
	) {
		target.searchParams.set("next", next);
	}
	return target;
}

export type AuthGateOptions = {
	request: Request;
	pathname: string;
	handlerType: "serverFn" | "router";
};

/**
 * Returns a blocking response when the request is unauthenticated, or `null`
 * when it may proceed. Asset requests (scripts, styles, fonts, images) are not
 * gated so the login screen itself can load.
 */
export async function authGateResponse({
	request,
	pathname,
	handlerType,
}: AuthGateOptions): Promise<Response | null> {
	if (isAuthRoute(pathname)) return null;

	const document = isDocumentRequest(request);
	const apiRoute = pathname.startsWith("/api/");
	const protectedRequest = document || apiRoute || handlerType === "serverFn";
	if (!protectedRequest) return null;

	if (document && (pathname === LOGIN_PATH || pathname === `${LOGIN_PATH}/`)) {
		return null;
	}

	if (
		document &&
		(pathname === REGISTER_PATH || pathname === `${REGISTER_PATH}/`)
	) {
		return publicSignupEnabled()
			? null
			: Response.redirect(loginLocation(request, "/").toString(), 302);
	}

	const session = await auth.api.getSession({
		headers: request.headers,
		query: { disableCookieCache: true },
	});
	if (session?.user) return null;

	if (document) {
		const url = new URL(request.url);
		const next = `${url.pathname}${url.search}`;
		return Response.redirect(loginLocation(request, next).toString(), 302);
	}

	return Response.json(
		{ error: "Wymagane logowanie." },
		{
			status: 401,
			headers: { "Cache-Control": "no-store" },
		},
	);
}
