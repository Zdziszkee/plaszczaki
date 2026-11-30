import { createServerFn } from "@tanstack/react-start";
import type { AlertPageData, AlertPreviewResult } from "#/lib/alert-types";
import {
	alertsPageData,
	createAlertRuleData,
	deleteAlertRuleData,
	markAllNotificationsData,
	markNotificationData,
	previewAlertData,
	toggleAlertRuleData,
	updateAlertRuleData,
} from "#/lib/alerts.server";
import {
	getSessionUser,
	requireSessionUser,
	type SessionUser,
} from "#/lib/session.server";

function objectValue(value: unknown): Record<string, unknown> {
	return value && typeof value === "object"
		? (value as Record<string, unknown>)
		: {};
}

function positiveId(value: unknown): number {
	const id = typeof value === "number" ? value : Number(value);
	if (!Number.isSafeInteger(id) || id <= 0) {
		throw new Error("Nieprawidłowy identyfikator.");
	}
	return id;
}

function trimmedName(value: unknown): string {
	const name = typeof value === "string" ? value.trim().slice(0, 80) : "";
	if (!name) throw new Error("Podaj nazwę alertu.");
	return name;
}

function flag(value: unknown, fallback: boolean): boolean {
	return typeof value === "boolean" ? value : fallback;
}

export const getCurrentUser = createServerFn({ method: "GET" }).handler(
	async (): Promise<SessionUser | null> => getSessionUser(),
);

export const getAlertsPageData = createServerFn({ method: "GET" }).handler(
	async (): Promise<AlertPageData> => {
		const user = await requireSessionUser();
		return alertsPageData(user.id);
	},
);

export const saveAlert = createServerFn({ method: "POST" })
	.validator((value: unknown) => {
		const input = objectValue(value);
		const id =
			input.id === undefined || input.id === null
				? undefined
				: positiveId(input.id);
		if (!("definition" in input)) throw new Error("Brak reguły alertu.");
		return {
			id,
			name: trimmedName(input.name),
			definition: input.definition,
			enabled: flag(input.enabled, true),
			emailEnabled: flag(input.emailEnabled, true),
		};
	})
	.handler(async ({ data }): Promise<{ id: number }> => {
		const user = await requireSessionUser();
		if (data.id === undefined) {
			return createAlertRuleData(user.id, data);
		}
		return updateAlertRuleData(user.id, {
			id: data.id,
			name: data.name,
			definition: data.definition,
			enabled: data.enabled,
			emailEnabled: data.emailEnabled,
		});
	});

export const deleteAlert = createServerFn({ method: "POST" })
	.validator((value: unknown) => ({ id: positiveId(objectValue(value).id) }))
	.handler(async ({ data }) => {
		const user = await requireSessionUser();
		return deleteAlertRuleData(user.id, data.id);
	});

export const toggleAlert = createServerFn({ method: "POST" })
	.validator((value: unknown) => {
		const input = objectValue(value);
		if (typeof input.enabled !== "boolean") {
			throw new Error("Brak stanu alertu.");
		}
		return { id: positiveId(input.id), enabled: input.enabled };
	})
	.handler(async ({ data }) => {
		const user = await requireSessionUser();
		return toggleAlertRuleData(user.id, data.id, data.enabled);
	});

export const markNotificationRead = createServerFn({ method: "POST" })
	.validator((value: unknown) => {
		const input = objectValue(value);
		return {
			id: positiveId(input.id),
			read: flag(input.read, true),
		};
	})
	.handler(async ({ data }) => {
		const user = await requireSessionUser();
		return markNotificationData(user.id, data.id, data.read);
	});

export const markAllNotificationsRead = createServerFn({
	method: "POST",
}).handler(async () => {
	const user = await requireSessionUser();
	return markAllNotificationsData(user.id);
});

export const previewAlert = createServerFn({ method: "POST" })
	.validator((value: unknown): { definition: unknown } => {
		const input = objectValue(value);
		if (!("definition" in input)) throw new Error("Brak reguły alertu.");
		return { definition: input.definition };
	})
	.handler(async ({ data }): Promise<AlertPreviewResult> => {
		await requireSessionUser();
		return previewAlertData(data.definition);
	});
