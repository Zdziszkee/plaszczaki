import {
	and,
	count,
	desc,
	eq,
	getTableColumns,
	isNull,
	lt,
	sql,
} from "drizzle-orm";
import { db } from "#/db";
import { alertNotification, alertRule, listing, source } from "#/db/schema";
import { alertConditionFields, matchesAlert } from "#/lib/alert-engine";
import type {
	AlertDefinition,
	AlertNotificationDto,
	AlertPageData,
	AlertPreviewResult,
	AlertRuleDto,
} from "#/lib/alert-types";
import {
	normalizeStoredAlertDefinition,
	validateAlertDefinition,
} from "#/lib/alert-validation";
import { toListingRecord } from "#/lib/listing-record";
import type { ListingPreview } from "#/lib/listing-types";
import { TtlCache } from "#/lib/query-cache";

function iso(value: Date | null | undefined): string | null {
	return value ? value.toISOString() : null;
}

function currentListingId(): Promise<number> {
	return db
		.select({ value: sql<number>`coalesce(max(${listing.id}), 0)` })
		.from(listing)
		.then(([row]) => Number(row?.value ?? 0));
}

function ruleDto(
	row: typeof alertRule.$inferSelect,
	matchCount: number,
	unreadCount: number,
): AlertRuleDto {
	return {
		id: row.id,
		name: row.name,
		definition: normalizeStoredAlertDefinition(row.definition),
		enabled: row.enabled,
		emailEnabled: row.emailEnabled,
		baselineListingId: row.baselineListingId,
		cursorListingId: row.cursorListingId,
		lastRunAt: iso(row.lastRunAt),
		lastError: row.lastError,
		createdAt: row.createdAt.toISOString(),
		updatedAt: row.updatedAt.toISOString(),
		matchCount,
		unreadCount,
	};
}

export async function alertsPageData(userId: string): Promise<AlertPageData> {
	const ruleRows = await db
		.select()
		.from(alertRule)
		.where(eq(alertRule.userId, userId))
		.orderBy(desc(alertRule.updatedAt));

	const matchRows = await db
		.select({
			alertRuleId: alertNotification.alertRuleId,
			total: count(),
		})
		.from(alertNotification)
		.where(eq(alertNotification.userId, userId))
		.groupBy(alertNotification.alertRuleId);
	const unreadRows = await db
		.select({
			alertRuleId: alertNotification.alertRuleId,
			total: count(),
		})
		.from(alertNotification)
		.where(
			and(
				eq(alertNotification.userId, userId),
				isNull(alertNotification.readAt),
			),
		)
		.groupBy(alertNotification.alertRuleId);

	const matchCounts = new Map(
		matchRows.map((row) => [row.alertRuleId, Number(row.total)]),
	);
	const unreadCounts = new Map(
		unreadRows.map((row) => [row.alertRuleId, Number(row.total)]),
	);

	const notificationRows = await db
		.select({
			notification: alertNotification,
			ruleName: alertRule.name,
		})
		.from(alertNotification)
		.innerJoin(alertRule, eq(alertRule.id, alertNotification.alertRuleId))
		.where(eq(alertNotification.userId, userId))
		.orderBy(desc(alertNotification.createdAt))
		.limit(100);

	const notifications: AlertNotificationDto[] = notificationRows.map((row) => ({
		id: row.notification.id,
		alertRuleId: row.notification.alertRuleId,
		alertRuleName: row.ruleName,
		listingId: row.notification.listingId,
		listing: row.notification.listingSnapshot,
		readAt: iso(row.notification.readAt),
		emailStatus: row.notification.emailStatus,
		createdAt: row.notification.createdAt.toISOString(),
	}));

	return {
		rules: ruleRows.map((row) =>
			ruleDto(row, matchCounts.get(row.id) ?? 0, unreadCounts.get(row.id) ?? 0),
		),
		notifications,
		unreadCount: unreadRows.reduce((sum, row) => sum + Number(row.total), 0),
	};
}

export async function createAlertRuleData(
	userId: string,
	input: {
		name: string;
		definition: unknown;
		enabled?: boolean;
		emailEnabled?: boolean;
	},
): Promise<{ id: number }> {
	const definition = validateAlertDefinition(input.definition);
	if (definition.conditions.length === 0) {
		throw new Error("Dodaj co najmniej jeden warunek.");
	}
	const baseline = await currentListingId();
	const [row] = await db
		.insert(alertRule)
		.values({
			userId,
			name: input.name,
			definition,
			enabled: input.enabled ?? true,
			emailEnabled: input.emailEnabled ?? true,
			baselineListingId: baseline,
			cursorListingId: baseline,
		})
		.returning({ id: alertRule.id });
	if (!row) throw new Error("Nie udało się zapisać alertu.");
	return row;
}

export async function updateAlertRuleData(
	userId: string,
	input: {
		id: number;
		name: string;
		definition: unknown;
		enabled: boolean;
		emailEnabled: boolean;
	},
): Promise<{ id: number }> {
	const definition = validateAlertDefinition(input.definition);
	if (definition.conditions.length === 0) {
		throw new Error("Dodaj co najmniej jeden warunek.");
	}
	const [existing] = await db
		.select()
		.from(alertRule)
		.where(and(eq(alertRule.id, input.id), eq(alertRule.userId, userId)))
		.limit(1);
	if (!existing) throw new Error("Alert nie istnieje.");
	const cursorReset =
		existing.enabled !== input.enabled ? await currentListingId() : null;
	const [row] = await db
		.update(alertRule)
		.set({
			name: input.name,
			definition,
			enabled: input.enabled,
			emailEnabled: input.emailEnabled,
			...(cursorReset === null ? {} : { cursorListingId: cursorReset }),
		})
		.where(and(eq(alertRule.id, input.id), eq(alertRule.userId, userId)))
		.returning({ id: alertRule.id });
	if (!row) throw new Error("Nie udało się zapisać alertu.");
	return row;
}

export async function toggleAlertRuleData(
	userId: string,
	id: number,
	enabled: boolean,
): Promise<{ id: number; enabled: boolean }> {
	const cursor = enabled ? undefined : await currentListingId();
	const [row] = await db
		.update(alertRule)
		.set({
			enabled,
			...(cursor === undefined ? {} : { cursorListingId: cursor }),
		})
		.where(and(eq(alertRule.id, id), eq(alertRule.userId, userId)))
		.returning({ id: alertRule.id });
	if (!row) throw new Error("Alert nie istnieje.");
	return { id: row.id, enabled };
}

export async function deleteAlertRuleData(
	userId: string,
	id: number,
): Promise<{ id: number }> {
	const [row] = await db
		.delete(alertRule)
		.where(and(eq(alertRule.id, id), eq(alertRule.userId, userId)))
		.returning({ id: alertRule.id });
	if (!row) throw new Error("Alert nie istnieje.");
	return row;
}

export async function markNotificationData(
	userId: string,
	id: number,
	read: boolean,
): Promise<{ id: number }> {
	const [row] = await db
		.update(alertNotification)
		.set({ readAt: read ? new Date() : null })
		.where(
			and(eq(alertNotification.id, id), eq(alertNotification.userId, userId)),
		)
		.returning({ id: alertNotification.id });
	if (!row) throw new Error("Powiadomienie nie istnieje.");
	return row;
}

export async function markAllNotificationsData(
	userId: string,
): Promise<{ count: number }> {
	const rows = await db
		.update(alertNotification)
		.set({ readAt: new Date() })
		.where(
			and(
				eq(alertNotification.userId, userId),
				isNull(alertNotification.readAt),
			),
		)
		.returning({ id: alertNotification.id });
	return { count: rows.length };
}

const PREVIEW_PAGE_SIZE = 500;
const PREVIEW_ITEM_LIMIT = 12;
// A preview walks every listing, so identical definitions (re-editing,
// reverting an edit, several tabs) reuse the previous scan for a minute.
const previewCache = new TtlCache<AlertPreviewResult>(60_000, 50);

export async function previewAlertData(
	definitionInput: unknown,
): Promise<AlertPreviewResult> {
	const definition: AlertDefinition = validateAlertDefinition(definitionInput);
	return previewCache.wrap(JSON.stringify(definition), () =>
		scanAlertPreview(definition),
	);
}

async function scanAlertPreview(
	definition: AlertDefinition,
): Promise<AlertPreviewResult> {
	const usedFields = new Set(alertConditionFields(definition));
	const now = new Date();
	const items: ListingPreview[] = [];
	let total = 0;
	// Scan newest first in bounded pages: a live preview runs against every
	// listing, and loading the whole table at once exhausted the web container's
	// memory on large databases (the request died and the proxy answered 502).
	let cursor: number | null = null;
	for (;;) {
		const rows = await db
			.select({
				...getTableColumns(listing),
				description: usedFields.has("description")
					? listing.description
					: sql<string | null>`null`,
				extra:
					usedFields.has("extraJson") || usedFields.has("extra")
						? listing.extra
						: sql<Record<string, unknown>>`'{}'`,
				sourceLabel: source.label,
			})
			.from(listing)
			.innerJoin(source, eq(source.id, listing.sourceId))
			.where(cursor === null ? undefined : lt(listing.id, cursor))
			.orderBy(desc(listing.id))
			.limit(PREVIEW_PAGE_SIZE);
		if (rows.length === 0) break;
		for (const row of rows) {
			const record = toListingRecord(row, row.sourceLabel);
			if (!matchesAlert(definition, record, now)) continue;
			total += 1;
			if (items.length >= PREVIEW_ITEM_LIMIT) continue;
			items.push({
				id: record.id,
				title: record.title,
				url: record.url,
				image: record.images[0] ?? null,
				sourceId: record.sourceId,
				sourceLabel: record.sourceLabel,
				offerType: record.offerType,
				propertyType: record.propertyType,
				pricePln: record.pricePln,
				rentPln: record.rentPln,
				areaM2: record.areaM2,
				landAreaM2: record.landAreaM2,
				rooms: record.rooms,
				city: record.city,
				district: record.district,
				street: record.street,
				publishedAt:
					record.publishedAt === null
						? null
						: new Date(record.publishedAt).toISOString(),
				firstSeenAt: new Date(record.firstSeenAt).toISOString(),
			});
		}
		if (rows.length < PREVIEW_PAGE_SIZE) break;
		cursor = rows[rows.length - 1]?.id ?? null;
		if (cursor === null) break;
	}
	return { total, items };
}
