import { getRequest } from "@tanstack/react-start/server";
import { auth } from "#/lib/auth";

export type SessionUser = {
	id: string;
	name: string;
	email: string;
};

export async function getSessionUser(): Promise<SessionUser | null> {
	const session = await auth.api.getSession({
		headers: getRequest().headers,
	});
	if (!session?.user) return null;
	return {
		id: session.user.id,
		name: session.user.name,
		email: session.user.email,
	};
}

export async function requireSessionUser(): Promise<SessionUser> {
	const user = await getSessionUser();
	if (!user) throw new Error("Zaloguj się, aby zarządzać alertami.");
	return user;
}
