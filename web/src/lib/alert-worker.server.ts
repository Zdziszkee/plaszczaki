/**
 * Background alert worker.
 *
 * One cycle:
 *  1. scan every enabled rule's cursor forward through new listings,
 *  2. insert in-app notifications for matches,
 *  3. group still-pending notifications per user and send one email each.
 *
 * The worker is safe to re-run: notifications are unique per rule/listing and
 * a cursor only advances after its batch (and notification inserts) succeed.
 */

import { and, asc, eq, gt, inArray, sql } from "drizzle-orm";
import { db } from "#/db";
import {
	alertNotification,
	alertRule,
	listing,
	source,
	user,
} from "#/db/schema";
import { sendAlertEmail, smtpConfigured } from "#/lib/alert-email.server";
import { matchesAlert } from "#/lib/alert-engine";
import { normalizeStoredAlertDefinition } from "#/lib/alert-validation";
import { formatAreaAr, plotAreaM2, pricePerArPln } from "#/lib/listing-format";
import { toListingRecord } from "#/lib/listing-record.server";
import type { ListingPreview, ListingRecord } from "#/lib/listing-types";

const DEFAULT_BATCH_SIZE = 500;
const INSERT_CHUNK_SIZE = 100;
const UPDATE_CHUNK_SIZE = 400;

export type AlertCycleOptions = {
	now?: Date;
	batchSize?: number;
	limitRules?: number;
};

export type AlertCycleSummary = {
	startedAt: string;
	finishedAt: string;
	rulesConsidered: number;
	rulesProcessed: number;
	rulesFailed: number;
	listingsScanned: number;
	notificationsCreated: number;
	emailsSent: number;
	emailsFailed: number;
	emailsSkipped: number;
	notificationsEmailed: number;
	notificationsFailed: number;
	notificationsSkipped: number;
	usersEmailed: number;
};

type RuleRow = typeof alertRule.$inferSelect;
type NotificationInsert = typeof alertNotification.$inferInsert;
type EmailItem = {
	id: number;
	ruleName: string;
	snapshot: ListingPreview;
};
type EmailGroup = {
	userId: string;
	email: string;
	name: string;
	items: EmailItem[];
};
type NotificationEmailState = "sent" | "failed" | "skipped";

const priceFormatter = new Intl.NumberFormat("pl-PL", {
	maximumFractionDigits: 0,
});

function chunk<T>(values: T[], size: number): T[][] {
	const parts: T[][] = [];
	for (let index = 0; index < values.length; index += size) {
		parts.push(values.slice(index, index + size));
	}
	return parts;
}

function errorMessage(error: unknown): string {
	return error instanceof Error ? error.message : String(error);
}

function trimForStorage(value: string, length = 2000): string {
	return value.length > length ? `${value.slice(0, length)}…` : value;
}

function isoDate(value: ListingRecord["publishedAt"]): string | null {
	if (value === null) return null;
	const date = new Date(value);
	return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function toPreview(record: ListingRecord): ListingPreview {
	return {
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
		publishedAt: isoDate(record.publishedAt),
		firstSeenAt: new Date(record.firstSeenAt).toISOString(),
	};
}

async function processRule(
	rule: RuleRow,
	runAt: Date,
	batchSize: number,
): Promise<{ scanned: number; created: number }> {
	let cursor = rule.cursorListingId;
	let scanned = 0;
	let created = 0;
	let processedBatch = false;
	// Rows saved before the flat-condition refactor still carry a group tree.
	const definition = normalizeStoredAlertDefinition(rule.definition);

	for (;;) {
		const rows = await db
			.select({ listing, sourceLabel: source.label })
			.from(listing)
			.leftJoin(source, eq(source.id, listing.sourceId))
			.where(gt(listing.id, cursor))
			.orderBy(asc(listing.id))
			.limit(batchSize);

		if (rows.length === 0) break;

		const pending: NotificationInsert[] = [];
		for (const row of rows) {
			const record = toListingRecord(row.listing, row.sourceLabel);
			if (!matchesAlert(definition, record, runAt)) continue;
			pending.push({
				userId: rule.userId,
				alertRuleId: rule.id,
				listingId: record.id,
				eventKey: `new:${record.id}`,
				listingSnapshot: toPreview(record),
				emailStatus: rule.emailEnabled ? "pending" : "skipped",
			});
		}

		const highest = rows.at(-1)?.listing.id ?? cursor;
		let inserted = 0;
		for (const part of chunk(pending, INSERT_CHUNK_SIZE)) {
			const insertedRows = await db
				.insert(alertNotification)
				.values(part)
				.onConflictDoNothing({
					target: [alertNotification.alertRuleId, alertNotification.listingId],
				})
				.returning({ id: alertNotification.id });
			inserted += insertedRows.length;
		}

		// Only advance after the notifications for this batch were written.
		await db
			.update(alertRule)
			.set({
				cursorListingId: highest,
				lastRunAt: runAt,
				lastError: null,
			})
			.where(eq(alertRule.id, rule.id));

		cursor = highest;
		scanned += rows.length;
		created += inserted;
		processedBatch = true;

		if (rows.length < batchSize) break;
	}

	if (!processedBatch) {
		await db
			.update(alertRule)
			.set({ lastRunAt: runAt, lastError: null })
			.where(eq(alertRule.id, rule.id));
	}

	return { scanned, created };
}

async function recordRuleFailure(
	ruleId: number,
	runAt: Date,
	error: unknown,
): Promise<void> {
	await db
		.update(alertRule)
		.set({ lastRunAt: runAt, lastError: trimForStorage(errorMessage(error)) })
		.where(eq(alertRule.id, ruleId));
}

async function markNotifications(
	ids: number[],
	state: NotificationEmailState,
	sentAt: Date | null,
	error: string | null,
): Promise<void> {
	for (const part of chunk(ids, UPDATE_CHUNK_SIZE)) {
		await db
			.update(alertNotification)
			.set({
				emailStatus: state,
				emailAttempts: sql`${alertNotification.emailAttempts} + 1`,
				emailSentAt: sentAt,
				emailError: error,
			})
			.where(inArray(alertNotification.id, part));
	}
}

async function loadPendingNotifications(
	userIds: string[],
): Promise<EmailGroup[]> {
	const groups = new Map<string, EmailGroup>();

	for (const part of chunk(userIds, UPDATE_CHUNK_SIZE)) {
		const rows = await db
			.select({
				id: alertNotification.id,
				userId: alertNotification.userId,
				snapshot: alertNotification.listingSnapshot,
				ruleName: alertRule.name,
				email: user.email,
				name: user.name,
			})
			.from(alertNotification)
			.innerJoin(alertRule, eq(alertRule.id, alertNotification.alertRuleId))
			.innerJoin(user, eq(user.id, alertNotification.userId))
			.where(
				and(
					eq(alertNotification.emailStatus, "pending"),
					eq(alertRule.emailEnabled, true),
					inArray(alertNotification.userId, part),
				),
			)
			.orderBy(asc(alertNotification.createdAt), asc(alertNotification.id));

		for (const row of rows) {
			let group = groups.get(row.userId);
			if (!group) {
				group = {
					userId: row.userId,
					email: row.email,
					name: row.name,
					items: [],
				};
				groups.set(row.userId, group);
			}
			group.items.push({
				id: row.id,
				ruleName: row.ruleName,
				snapshot: row.snapshot,
			});
		}
	}

	return [...groups.values()];
}

function notificationIds(group: EmailGroup): number[] {
	return group.items.map((item) => item.id);
}

function appBaseUrl(): string {
	const raw =
		process.env.APP_URL?.trim() ||
		process.env.BETTER_AUTH_URL?.trim() ||
		"http://localhost:3000";
	return raw.replace(/\/+$/, "");
}

function safeHttpUrl(value: string): string {
	try {
		const url = new URL(value);
		return url.protocol === "http:" || url.protocol === "https:"
			? url.toString()
			: "";
	} catch {
		return "";
	}
}

function escapeHtml(value: string): string {
	return value
		.replace(/&/g, "&amp;")
		.replace(/</g, "&lt;")
		.replace(/>/g, "&gt;")
		.replace(/"/g, "&quot;")
		.replace(/'/g, "&#39;");
}

function priceText(snapshot: ListingPreview): string {
	const parts: string[] = [];
	if (snapshot.pricePln !== null) {
		let price = `${priceFormatter.format(snapshot.pricePln)} zł`;
		if (snapshot.propertyType === "plot") {
			const perAr = pricePerArPln(snapshot.pricePln, plotAreaM2(snapshot));
			if (perAr !== null) {
				price += ` (${priceFormatter.format(perAr)} zł/ar)`;
			}
		}
		parts.push(price);
	}
	if (snapshot.rentPln !== null) {
		parts.push(`czynsz ${priceFormatter.format(snapshot.rentPln)} zł`);
	}
	return parts.length > 0 ? parts.join(" + ") : "cena na zapytanie";
}

/** Plot area in ar ("8,5 ar"); other types keep their m² area out of emails. */
function areaText(snapshot: ListingPreview): string | null {
	return snapshot.propertyType === "plot"
		? formatAreaAr(plotAreaM2(snapshot))
		: null;
}

function locationText(snapshot: ListingPreview): string {
	const parts = [snapshot.street, snapshot.district, snapshot.city]
		.map((value) => value?.trim())
		.filter((value): value is string => Boolean(value));
	return parts.length > 0 ? parts.join(", ") : "lokalizacja nieznana";
}

function titleText(snapshot: ListingPreview): string {
	return snapshot.title?.trim() || "Oferta bez tytułu";
}

function buildAlertEmailContent(
	userName: string,
	items: EmailItem[],
): { subject: string; text: string; html: string } {
	const base = appBaseUrl();
	const count = items.length;
	const subject = `Nowe oferty (${count}) - plaszczaki`;
	const greeting = userName.trim() ? `Cześć ${userName.trim()},` : "Cześć,";
	const textLines = [
		greeting,
		"",
		`Znaleźliśmy ${count} ${count === 1 ? "nową ofertę" : "nowych ofert"} pasujących do Twoich alertów:`,
		"",
	];
	const htmlItems: string[] = [];

	for (const item of items) {
		const snapshot = item.snapshot;
		const title = titleText(snapshot);
		const price = priceText(snapshot);
		const area = areaText(snapshot);
		const location =
			area === null
				? locationText(snapshot)
				: `${locationText(snapshot)} · ${area}`;
		const appLink = `${base}/map?listing=${snapshot.id}`;
		const sourceUrl = safeHttpUrl(snapshot.url);

		textLines.push(`- ${title} — ${price} — ${location}`);
		textLines.push(`  Alert: ${item.ruleName}`);
		textLines.push(`  Aplikacja: ${appLink}`);
		textLines.push(`  Źródło: ${snapshot.url}`);
		textLines.push("");

		htmlItems.push(
			[
				'<li style="margin:0 0 18px 0;">',
				`<a href="${escapeHtml(appLink)}" style="font-size:16px;font-weight:600;color:#0f766e;text-decoration:none;">${escapeHtml(title)}</a><br>`,
				`<span style="color:#334155;">${escapeHtml(price)} · ${escapeHtml(location)}</span><br>`,
				`<span style="color:#64748b;font-size:13px;">Alert: ${escapeHtml(item.ruleName)}</span><br>`,
				`<a href="${escapeHtml(sourceUrl || appLink)}" style="color:#0f766e;">Zobacz w źródle</a>`,
				"</li>",
			].join(""),
		);
	}

	textLines.push(
		"Powiadomienia pozostają też widoczne w aplikacji.",
		"",
		"— plaszczaki",
	);

	const html = [
		'<!DOCTYPE html><html lang="pl"><body style="margin:0;padding:24px;background:#f8fafc;font-family:Arial,Helvetica,sans-serif;color:#0f172a;">',
		'<div style="max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:24px;">',
		`<h1 style="margin:0 0 8px 0;font-size:20px;">Nowe oferty: ${count}</h1>`,
		`<p style="margin:0 0 16px 0;">${escapeHtml(greeting)}</p>`,
		`<p style="margin:0 0 16px 0;">Znaleźliśmy ${count} ${count === 1 ? "nową ofertę" : "nowych ofert"} pasujących do Twoich alertów:</p>`,
		`<ul style="margin:0;padding-left:20px;">${htmlItems.join("")}</ul>`,
		'<p style="margin:20px 0 0 0;color:#64748b;font-size:13px;">Powiadomienia pozostają też widoczne w aplikacji.</p>',
		"</div>",
		"</body></html>",
	].join("");

	return { subject, text: textLines.join("\n"), html };
}

async function deliverEmails(
	groups: EmailGroup[],
	runAt: Date,
	summary: AlertCycleSummary,
): Promise<void> {
	if (groups.length === 0) return;

	if (!smtpConfigured()) {
		const error =
			"SMTP is not configured (SMTP_HOST/SMTP_FROM); email alerts are paused";
		for (const group of groups) {
			await markNotifications(notificationIds(group), "skipped", null, error);
			summary.emailsSkipped += 1;
			summary.notificationsSkipped += notificationIds(group).length;
		}
		return;
	}

	for (const group of groups) {
		if (!group.email.trim()) {
			await markNotifications(
				notificationIds(group),
				"skipped",
				null,
				"User has no email address",
			);
			summary.emailsSkipped += 1;
			summary.notificationsSkipped += notificationIds(group).length;
			continue;
		}

		const content = buildAlertEmailContent(group.name, group.items);
		try {
			await sendAlertEmail({
				to: group.email,
				subject: content.subject,
				text: content.text,
				html: content.html,
			});
			await markNotifications(notificationIds(group), "sent", runAt, null);
			summary.emailsSent += 1;
			summary.usersEmailed += 1;
			summary.notificationsEmailed += notificationIds(group).length;
		} catch (error) {
			await markNotifications(
				notificationIds(group),
				"failed",
				null,
				trimForStorage(errorMessage(error), 1000),
			);
			summary.emailsFailed += 1;
			summary.notificationsFailed += notificationIds(group).length;
		}
	}
}

/** Run one full alert cycle. Safe to call from a cron/timer entry point. */
export async function runAlertCycle(
	options: AlertCycleOptions = {},
): Promise<AlertCycleSummary> {
	const runAt = options.now ?? new Date();
	if (Number.isNaN(runAt.getTime())) {
		throw new Error("runAlertCycle received an invalid clock value");
	}

	const batchSize = Math.max(
		1,
		Math.floor(options.batchSize ?? DEFAULT_BATCH_SIZE),
	);
	const summary: AlertCycleSummary = {
		startedAt: new Date().toISOString(),
		finishedAt: "",
		rulesConsidered: 0,
		rulesProcessed: 0,
		rulesFailed: 0,
		listingsScanned: 0,
		notificationsCreated: 0,
		emailsSent: 0,
		emailsFailed: 0,
		emailsSkipped: 0,
		notificationsEmailed: 0,
		notificationsFailed: 0,
		notificationsSkipped: 0,
		usersEmailed: 0,
	};

	const ruleQuery = db
		.select()
		.from(alertRule)
		.where(eq(alertRule.enabled, true))
		.orderBy(asc(alertRule.id));
	const rules =
		options.limitRules && options.limitRules > 0
			? await ruleQuery.limit(options.limitRules)
			: await ruleQuery;

	summary.rulesConsidered = rules.length;

	const emailUserIds = new Set<string>();
	for (const rule of rules) {
		if (rule.emailEnabled) emailUserIds.add(rule.userId);
	}

	for (const rule of rules) {
		try {
			const result = await processRule(rule, runAt, batchSize);
			summary.listingsScanned += result.scanned;
			summary.notificationsCreated += result.created;
			summary.rulesProcessed += 1;
		} catch (error) {
			await recordRuleFailure(rule.id, runAt, error);
			summary.rulesFailed += 1;
		}
	}

	if (emailUserIds.size > 0) {
		const groups = await loadPendingNotifications([...emailUserIds]);
		await deliverEmails(groups, runAt, summary);
	}

	summary.finishedAt = new Date().toISOString();
	return summary;
}
