import { betterAuth } from "better-auth";
import { drizzleAdapter } from "better-auth/adapters/drizzle";
import { admin } from "better-auth/plugins/admin";
import { tanstackStartCookies } from "better-auth/tanstack-start";
import { db } from "#/db";

function adminUserIdsFromEnvironment(): string[] | undefined {
	const value = process.env.BETTER_AUTH_ADMIN_USER_IDS?.trim();
	if (!value) return undefined;
	return value
		.split(",")
		.map((id) => id.trim())
		.filter(Boolean);
}

export const adminUserIds = adminUserIdsFromEnvironment();

export const auth = betterAuth({
	baseURL: process.env.BETTER_AUTH_URL,
	database: drizzleAdapter(db, { provider: "sqlite" }),
	emailAndPassword: {
		enabled: true,
		// Enable only while provisioning the first account, then remove the flag.
		disableSignUp: process.env.BETTER_AUTH_ALLOW_PUBLIC_SIGNUP !== "true",
	},
	plugins: [
		admin({
			defaultRole: "user",
			adminRoles: ["admin"],
			adminUserIds,
		}),
		// Keep the cookie integration last so auth responses reach TanStack Start.
		tanstackStartCookies(),
	],
});
