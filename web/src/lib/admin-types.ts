/** Types shared by the admin session guard and the scraper monitor. */

export type SourceAdminErrorCode =
	| "UNAUTHORIZED"
	| "FORBIDDEN"
	| "CROSS_ORIGIN"
	| "VALIDATION"
	| "NOT_FOUND"
	| "VERSION_CONFLICT";

export class SourceAdminError extends Error {
	override readonly name = "SourceAdminError";

	constructor(
		readonly code: SourceAdminErrorCode,
		message: string,
		readonly status: number,
	) {
		super(message);
	}
}

export type AdminSessionUser = {
	id: string;
	email: string;
	name: string;
	role: string;
};

export type AdminSessionResult =
	| { user: AdminSessionUser; isAdmin: true }
	| { user: null; isAdmin: false };

export type SourceScheduleJsonValue =
	| string
	| number
	| boolean
	| null
	| SourceScheduleJsonValue[]
	| { [key: string]: SourceScheduleJsonValue };

export type SourceScheduleJsonObject = {
	[key: string]: SourceScheduleJsonValue;
};
