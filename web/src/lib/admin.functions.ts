import { createServerFn } from "@tanstack/react-start";
import {
	adminSessionData,
	prepareAdminResponse,
} from "#/lib/admin-auth.server";
import type { AdminSessionResult } from "#/lib/admin-types";

/** Session probe for the admin layout guard. */
export const getAdminSession = createServerFn({ method: "GET" }).handler(
	async (): Promise<AdminSessionResult> => {
		prepareAdminResponse("GET");
		return adminSessionData();
	},
);
