import { relations, sql } from "drizzle-orm";
import {
	index,
	integer,
	primaryKey,
	real,
	sqliteTable,
	text,
	uniqueIndex,
} from "drizzle-orm/sqlite-core";
import type { SourceScheduleJsonObject } from "#/lib/admin-types";
import type { AlertDefinition } from "#/lib/alert-types";
import type {
	ListingFacts,
	ListingParcelFacts,
	ListingPreview,
	PlotBuildability,
} from "#/lib/listing-types";

export const user = sqliteTable("user", {
	id: text("id").primaryKey(),
	name: text("name").notNull(),
	email: text("email").notNull().unique(),
	emailVerified: integer("email_verified", { mode: "boolean" })
		.default(false)
		.notNull(),
	image: text("image"),
	role: text("role").default("user").notNull(),
	banned: integer("banned", { mode: "boolean" }).default(false).notNull(),
	banReason: text("ban_reason"),
	banExpires: integer("ban_expires", { mode: "timestamp_ms" }),
	createdAt: integer("created_at", { mode: "timestamp_ms" })
		.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
		.notNull(),
	updatedAt: integer("updated_at", { mode: "timestamp_ms" })
		.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
		.$onUpdate(() => new Date())
		.notNull(),
});

export const session = sqliteTable(
	"session",
	{
		id: text("id").primaryKey(),
		expiresAt: integer("expires_at", { mode: "timestamp_ms" }).notNull(),
		token: text("token").notNull().unique(),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" })
			.$onUpdate(() => new Date())
			.notNull(),
		ipAddress: text("ip_address"),
		userAgent: text("user_agent"),
		impersonatedBy: text("impersonated_by").references(() => user.id, {
			onDelete: "set null",
		}),
		userId: text("user_id")
			.notNull()
			.references(() => user.id, { onDelete: "cascade" }),
	},
	(table) => [index("session_userId_idx").on(table.userId)],
);

export const account = sqliteTable(
	"account",
	{
		id: text("id").primaryKey(),
		accountId: text("account_id").notNull(),
		providerId: text("provider_id").notNull(),
		userId: text("user_id")
			.notNull()
			.references(() => user.id, { onDelete: "cascade" }),
		accessToken: text("access_token"),
		refreshToken: text("refresh_token"),
		idToken: text("id_token"),
		accessTokenExpiresAt: integer("access_token_expires_at", {
			mode: "timestamp_ms",
		}),
		refreshTokenExpiresAt: integer("refresh_token_expires_at", {
			mode: "timestamp_ms",
		}),
		scope: text("scope"),
		password: text("password"),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" })
			.$onUpdate(() => new Date())
			.notNull(),
	},
	(table) => [index("account_userId_idx").on(table.userId)],
);

export const verification = sqliteTable(
	"verification",
	{
		id: text("id").primaryKey(),
		identifier: text("identifier").notNull(),
		value: text("value").notNull(),
		expiresAt: integer("expires_at", { mode: "timestamp_ms" }).notNull(),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.$onUpdate(() => new Date())
			.notNull(),
	},
	(table) => [index("verification_identifier_idx").on(table.identifier)],
);

export const source = sqliteTable("source", {
	id: text("id").primaryKey(),
	label: text("label").notNull(),
	homepageUrl: text("homepage_url").notNull(),
	adapter: text("adapter").notNull(),
	enabled: integer("enabled", { mode: "boolean" }).default(true).notNull(),
	createdAt: integer("created_at", { mode: "timestamp_ms" }).notNull(),
});

export const sourceCatalog = sqliteTable(
	"source_catalog",
	{
		id: text("id").primaryKey(),
		label: text("label").notNull(),
		homepageUrl: text("homepage_url").notNull(),
		adapter: text("adapter"),
		kind: text("kind").notNull(),
		tier: integer("tier").notNull(),
		catalogStatus: text("catalog_status").notNull(),
		configEnabled: integer("config_enabled", { mode: "boolean" })
			.default(false)
			.notNull(),
		configRefreshMinutes: integer("config_refresh_minutes"),
		incremental: integer("incremental", { mode: "boolean" })
			.default(false)
			.notNull(),
		notes: text("notes").default("").notNull(),
		blocker: text("blocker").default("").notNull(),
		lastVerified: text("last_verified").default("").notNull(),
		recheckDays: integer("recheck_days").default(30).notNull(),
		configHash: text("config_hash").default("").notNull(),
		configSyncedAt: integer("config_synced_at", {
			mode: "timestamp_ms",
		}).notNull(),
		catalogPresent: integer("catalog_present", { mode: "boolean" })
			.default(true)
			.notNull(),
		periodMinutesOverride: integer("period_minutes_override"),
		nextRunAtOverride: integer("next_run_at_override", {
			mode: "timestamp_ms",
		}),
		scheduleVersion: integer("schedule_version").default(1).notNull(),
		scheduleUpdatedAt: integer("schedule_updated_at", {
			mode: "timestamp_ms",
		})
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
		scheduleUpdatedByUserId: text("schedule_updated_by_user_id").references(
			() => user.id,
			{ onDelete: "set null" },
		),
	},
	(table) => [
		index("source_catalog_status_idx").on(table.catalogStatus),
		index("source_catalog_enabled_idx").on(table.configEnabled),
	],
);

export const sourceSchedule = sqliteTable(
	"source_schedule",
	{
		sourceId: text("source_id")
			.notNull()
			.references(() => sourceCatalog.id, { onDelete: "cascade" }),
		mode: text("mode").notNull(),
		nextRunAt: integer("next_run_at", { mode: "timestamp_ms" }).notNull(),
		isOverride: integer("is_override", { mode: "boolean" })
			.default(false)
			.notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
	},
	(table) => [
		primaryKey({ columns: [table.sourceId, table.mode] }),
		index("source_schedule_due_idx").on(table.nextRunAt),
	],
);

export const sourceScheduleAudit = sqliteTable(
	"source_schedule_audit",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		sourceId: text("source_id")
			.notNull()
			.references(() => sourceCatalog.id, { onDelete: "cascade" }),
		actorUserId: text("actor_user_id")
			.notNull()
			.references(() => user.id, { onDelete: "restrict" }),
		actorEmailSnapshot: text("actor_email_snapshot").notNull(),
		action: text("action").notNull(),
		beforeJson: text("before_json", { mode: "json" })
			.$type<SourceScheduleJsonObject>()
			.notNull(),
		afterJson: text("after_json", { mode: "json" })
			.$type<SourceScheduleJsonObject>()
			.notNull(),
		reason: text("reason").notNull(),
		requestId: text("request_id").notNull(),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
	},
	(table) => [
		index("source_schedule_audit_source_idx").on(
			table.sourceId,
			table.createdAt,
		),
	],
);

/**
 * Authoritative, source-level recrawl state.
 *
 * Lanes (region/offer shards) are execution details recorded in `scraper_run`;
 * operators configure one interval per source here.
 */
export const scraperSourceState = sqliteTable(
	"scraper_source_state",
	{
		sourceId: text("source_id")
			.primaryKey()
			.references(() => sourceCatalog.id, { onDelete: "cascade" }),
		recrawlMinutes: integer("recrawl_minutes").default(60).notNull(),
		nextRunAt: integer("next_run_at", { mode: "timestamp_ms" }).notNull(),
		pausedUntil: integer("paused_until", { mode: "timestamp_ms" }),
		lastRunAt: integer("last_run_at", { mode: "timestamp_ms" }),
		lastFinishedAt: integer("last_finished_at", { mode: "timestamp_ms" }),
		lastStatus: text("last_status"),
		consecutiveFailures: integer("consecutive_failures").default(0).notNull(),
		version: integer("version").default(1).notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
		updatedByUserId: text("updated_by_user_id").references(() => user.id, {
			onDelete: "set null",
		}),
	},
	(table) => [
		index("scraper_source_state_next_run_idx").on(table.nextRunAt),
		index("scraper_source_state_paused_idx").on(table.pausedUntil),
	],
);

/** Last heartbeat and report for each scraper job kind. */
export const scraperWorker = sqliteTable("scraper_worker", {
	kind: text("kind").primaryKey(),
	workerId: text("worker_id"),
	hostname: text("hostname"),
	status: text("status").default("running").notNull(),
	startedAt: integer("started_at", { mode: "timestamp_ms" }).notNull(),
	finishedAt: integer("finished_at", { mode: "timestamp_ms" }),
	heartbeatAt: integer("heartbeat_at", { mode: "timestamp_ms" }).notNull(),
	report: text("report", { mode: "json" })
		.$type<Record<string, unknown>>()
		.default(sql`'{}'`)
		.notNull(),
});

/** Immutable audit trail for source-level schedule and cooldown changes. */
export const scraperAudit = sqliteTable(
	"scraper_audit",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		sourceId: text("source_id")
			.notNull()
			.references(() => sourceCatalog.id, { onDelete: "cascade" }),
		actorUserId: text("actor_user_id").notNull(),
		actorEmailSnapshot: text("actor_email_snapshot").notNull(),
		action: text("action").notNull(),
		beforeJson: text("before_json", { mode: "json" })
			.$type<SourceScheduleJsonObject>()
			.notNull(),
		afterJson: text("after_json", { mode: "json" })
			.$type<SourceScheduleJsonObject>()
			.notNull(),
		reason: text("reason").notNull(),
		requestId: text("request_id").notNull(),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
	},
	(table) => [
		index("scraper_audit_source_idx").on(table.sourceId, table.createdAt),
		index("scraper_audit_created_idx").on(table.createdAt),
	],
);

export const listing = sqliteTable(
	"listing",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		sourceId: text("source_id")
			.notNull()
			.references(() => source.id, { onDelete: "cascade" }),
		externalId: text("external_id").notNull(),
		url: text("url").notNull(),
		title: text("title"),
		description: text("description"),

		offerType: text("offer_type").notNull(),
		propertyType: text("property_type").notNull(),
		market: text("market"),
		priceKind: text("price_kind").default("asking").notNull(),
		priceUnit: text("price_unit").default("total").notNull(),

		pricePln: integer("price_pln"),
		rentPln: integer("rent_pln"),
		depositPln: integer("deposit_pln"),
		pricePerM2Pln: integer("price_per_m2_pln"),

		areaM2: real("area_m2"),
		landAreaM2: real("land_area_m2"),
		rooms: integer("rooms"),
		floor: integer("floor"),
		floorLabel: text("floor_label"),
		buildYear: integer("build_year"),

		condition: text("condition"),
		buildingType: text("building_type"),
		buildingMaterial: text("building_material"),
		heating: text("heating"),
		windowsType: text("windows_type"),
		ownership: text("ownership"),
		energyCertificate: text("energy_certificate"),
		ceilingHeightM: real("ceiling_height_m"),
		buildingFloors: integer("building_floors"),
		elevator: integer("elevator", { mode: "boolean" }),
		parking: text("parking"),
		parkingSpaces: integer("parking_spaces"),
		balcony: integer("balcony", { mode: "boolean" }),
		terrace: integer("terrace", { mode: "boolean" }),
		garden: integer("garden", { mode: "boolean" }),
		furnished: integer("furnished", { mode: "boolean" }),
		petsAllowed: integer("pets_allowed", { mode: "boolean" }),
		airConditioning: integer("air_conditioning", { mode: "boolean" }),
		security: text("security"),
		internet: integer("internet", { mode: "boolean" }),
		fenced: integer("fenced", { mode: "boolean" }),
		administrativeRentPln: integer("administrative_rent_pln"),
		estimatePln: integer("estimate_pln"),
		availableFrom: integer("available_from", { mode: "timestamp_ms" }),

		voivodeship: text("voivodeship"),
		county: text("county"),
		commune: text("commune"),
		city: text("city"),
		district: text("district"),
		street: text("street"),
		addressText: text("address_text"),
		lat: real("lat"),
		lng: real("lng"),
		geoSource: text("geo_source"),

		images: text("images", { mode: "json" }).$type<string[]>().notNull(),
		sellerType: text("seller_type"),
		sellerName: text("seller_name"),

		publishedAt: integer("published_at", { mode: "timestamp_ms" }),
		modifiedAt: integer("modified_at", { mode: "timestamp_ms" }),

		firstSeenAt: integer("first_seen_at", { mode: "timestamp_ms" }).notNull(),
		lastSeenAt: integer("last_seen_at", { mode: "timestamp_ms" }).notNull(),

		// Offer lifecycle: "active" while the source still serves the offer,
		// "gone" once repeated rechecks returned 404/410. A later successful
		// observation flips it back and records a republished event.
		status: text("status").default("active").notNull(),
		goneAt: integer("gone_at", { mode: "timestamp_ms" }),
		// Last recheck attempt (success, 304, 404 or parse failure), so a broken
		// detail page is not retried every cycle.
		lastCheckedAt: integer("last_checked_at", { mode: "timestamp_ms" }),
		recheckMisses: integer("recheck_misses").default(0).notNull(),
		lastPriceChangeAt: integer("last_price_change_at", {
			mode: "timestamp_ms",
		}),

		extractionMethod: text("extraction_method").default("adapter").notNull(),
		extractionModel: text("extraction_model"),

		auctionDate: integer("auction_date", { mode: "timestamp_ms" }),
		auctionRound: integer("auction_round"),
		caseNumber: text("case_number"),

		extra: text("extra", { mode: "json" })
			.$type<Record<string, unknown>>()
			.notNull(),

		canonicalKey: text("canonical_key"),

		// Objective facts extracted by the scraper. No rankings, weights or scores.
		facts: text("listing_facts", { mode: "json" }).$type<ListingFacts>(),
		factsVersion: text("listing_facts_version"),
		factsAt: integer("listing_facts_at", { mode: "timestamp_ms" }),

		// One verdict for "is this plot building land?", driven by the
		// description and every plan row (MPZP, POG, plan in progress).
		plotBuildability: text("plot_buildability").$type<PlotBuildability>(),

		// Parcel enrichment (EGiB land class + local plan), refreshed in postprocess.
		parcelId: text("parcel_id"),
		parcelRegion: text("parcel_region"),
		parcelLandUse: text("parcel_land_use"),
		parcelLandCategory: text("parcel_land_category"),
		parcelMpzpStatus: text("parcel_mpzp_status"),
		parcelMpzpRef: text("parcel_mpzp_ref"),
		parcelMpzpChangedAt: integer("parcel_mpzp_changed_at", {
			mode: "timestamp_ms",
		}),
		parcelPogStatus: text("parcel_pog_status"),
		parcelPogRef: text("parcel_pog_ref"),
		parcelPogChangedAt: integer("parcel_pog_changed_at", {
			mode: "timestamp_ms",
		}),
		parcelCheckedAt: integer("parcel_checked_at", {
			mode: "timestamp_ms",
		}),
		parcelSourceUpdatedAt: integer("parcel_source_updated_at", {
			mode: "timestamp_ms",
		}),
		parcelFacts: text("parcel_facts", {
			mode: "json",
		}).$type<ListingParcelFacts>(),
	},
	(table) => [
		uniqueIndex("listing_source_external_idx").on(
			table.sourceId,
			table.externalId,
		),
		index("listing_canonical_idx").on(table.canonicalKey),
		index("listing_region_idx").on(
			table.voivodeship,
			table.propertyType,
			table.offerType,
		),
		index("listing_geo_idx").on(table.lat, table.lng),
		index("listing_offer_type_idx").on(table.offerType, table.propertyType),
		index("listing_offer_price_idx").on(
			table.offerType,
			table.propertyType,
			table.pricePerM2Pln,
		),
		index("listing_facts_idx").on(table.propertyType, table.factsAt),
		index("listing_first_seen_idx").on(table.firstSeenAt),
		index("listing_plot_buildability_idx").on(
			table.propertyType,
			table.plotBuildability,
		),
		index("listing_parcel_land_idx").on(
			table.propertyType,
			table.parcelLandCategory,
		),
		index("listing_parcel_mpzp_idx").on(table.parcelMpzpStatus),
		index("listing_parcel_pog_idx").on(table.parcelPogStatus),
		index("listing_parcel_id_idx").on(table.parcelId),
		index("listing_parcel_checked_idx").on(table.parcelCheckedAt),
		// Recheck lane: oldest unchecked active offers of one source first.
		index("listing_recheck_idx").on(
			table.sourceId,
			table.status,
			table.lastCheckedAt,
		),
		index("listing_price_change_idx").on(table.lastPriceChangeAt),
	],
);

/**
 * One row per plan document covering a listing's plot.
 *
 * A single plot can be covered by several independent documents at once: the
 * binding local plan (`mpzp`), the gmina's general plan (`pog`) and its
 * in-preparation project, plus studies (`suikzp`). `planKey` is the identifier
 * of the source act, so re-observing the same document updates this row instead
 * of duplicating it.
 */
export const listingPlan = sqliteTable(
	"listing_plan",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		listingId: integer("listing_id")
			.notNull()
			.references(() => listing.id, { onDelete: "cascade" }),
		planKey: text("plan_key").notNull(),
		kind: text("kind").notNull(),
		role: text("role").notNull(),
		status: text("status"),
		zoneSymbol: text("zone_symbol"),
		zoneLabel: text("zone_label"),
		buildablePct: real("buildable_pct"),
		method: text("method"),
		confidence: text("confidence"),
		source: text("source"),
		sourceUrl: text("source_url"),
		validFrom: text("valid_from"),
		validTo: text("valid_to"),
		/** JSON with POG zones/parameters (see scraper `plans/pog_wfs.py`). */
		details: text("details"),
		observedAt: integer("observed_at", { mode: "timestamp_ms" }),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
	},
	(table) => [
		uniqueIndex("listing_plan_listing_key_idx").on(
			table.listingId,
			table.planKey,
		),
		index("listing_plan_listing_kind_idx").on(table.listingId, table.kind),
		index("listing_plan_kind_role_idx").on(table.kind, table.role),
		index("listing_plan_listing_observed_idx").on(
			table.listingId,
			table.observedAt,
		),
	],
);

export const alertRule = sqliteTable(
	"alert_rule",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		userId: text("user_id")
			.notNull()
			.references(() => user.id, { onDelete: "cascade" }),
		name: text("name").notNull(),
		definition: text("definition", {
			mode: "json",
		})
			.$type<AlertDefinition>()
			.notNull(),
		enabled: integer("enabled", { mode: "boolean" }).default(true).notNull(),
		emailEnabled: integer("email_enabled", { mode: "boolean" })
			.default(true)
			.notNull(),
		baselineListingId: integer("baseline_listing_id").default(0).notNull(),
		cursorListingId: integer("cursor_listing_id").default(0).notNull(),
		lastRunAt: integer("last_run_at", { mode: "timestamp_ms" }),
		lastError: text("last_error"),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.$onUpdate(() => new Date())
			.notNull(),
	},
	(table) => [
		index("alert_rule_user_idx").on(table.userId, table.enabled),
		index("alert_rule_cursor_idx").on(table.enabled, table.cursorListingId),
	],
);

export const alertNotification = sqliteTable(
	"alert_notification",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		userId: text("user_id")
			.notNull()
			.references(() => user.id, { onDelete: "cascade" }),
		alertRuleId: integer("alert_rule_id")
			.notNull()
			.references(() => alertRule.id, { onDelete: "cascade" }),
		listingId: integer("listing_id")
			.notNull()
			.references(() => listing.id, { onDelete: "cascade" }),
		eventKey: text("event_key").notNull(),
		listingSnapshot: text("listing_snapshot", {
			mode: "json",
		})
			.$type<ListingPreview>()
			.notNull(),
		readAt: integer("read_at", { mode: "timestamp_ms" }),
		emailStatus: text("email_status").default("pending").notNull(),
		emailAttempts: integer("email_attempts").default(0).notNull(),
		emailSentAt: integer("email_sent_at", { mode: "timestamp_ms" }),
		emailError: text("email_error"),
		createdAt: integer("created_at", { mode: "timestamp_ms" })
			.default(sql`(cast(unixepoch('subsecond') * 1000 as integer))`)
			.notNull(),
	},
	(table) => [
		uniqueIndex("alert_notification_rule_listing_idx").on(
			table.alertRuleId,
			table.listingId,
		),
		index("alert_notification_user_created_idx").on(
			table.userId,
			table.createdAt,
		),
		index("alert_notification_user_read_idx").on(table.userId, table.readAt),
		index("alert_notification_email_idx").on(
			table.emailStatus,
			table.createdAt,
		),
	],
);

export const listingSnapshot = sqliteTable(
	"listing_snapshot",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		listingId: integer("listing_id")
			.notNull()
			.references(() => listing.id, { onDelete: "cascade" }),
		observedAt: integer("observed_at", { mode: "timestamp_ms" }).notNull(),
		pricePln: integer("price_pln"),
		changed: text("changed", { mode: "json" }).$type<string[]>().notNull(),
	},
	(table) => [
		index("listing_snapshot_listing_observed_idx").on(
			table.listingId,
			table.observedAt,
		),
	],
);

/**
 * Lifecycle journal for an offer: one row per meaningful change.
 *
 * `appeared`, `price_up`, `price_down`, `gone` and `republished` are written by
 * the scraper; the price fields hold the values before and after the change.
 */
export const listingEvent = sqliteTable(
	"listing_event",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		listingId: integer("listing_id")
			.notNull()
			.references(() => listing.id, { onDelete: "cascade" }),
		kind: text("kind").notNull(),
		observedAt: integer("observed_at", { mode: "timestamp_ms" }).notNull(),
		oldPricePln: integer("old_price_pln"),
		newPricePln: integer("new_price_pln"),
		oldRentPln: integer("old_rent_pln"),
		newRentPln: integer("new_rent_pln"),
		changed: text("changed", { mode: "json" })
			.$type<string[]>()
			.default(sql`'[]'`)
			.notNull(),
		meta: text("meta", { mode: "json" })
			.$type<Record<string, unknown>>()
			.default(sql`'{}'`)
			.notNull(),
	},
	(table) => [
		index("listing_event_listing_idx").on(table.listingId, table.observedAt),
		index("listing_event_kind_idx").on(table.kind, table.observedAt),
		index("listing_event_observed_idx").on(table.observedAt),
	],
);

export const scraperRun = sqliteTable(
	"scraper_run",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		sourceId: text("source_id").notNull(),
		mode: text("mode").notNull(),
		lane: text("lane"),
		regionIds: text("region_ids", { mode: "json" })
			.$type<string[]>()
			.default(sql`'[]'`)
			.notNull(),
		offerTypes: text("offer_types", { mode: "json" })
			.$type<string[]>()
			.default(sql`'[]'`)
			.notNull(),
		workerId: text("worker_id"),
		startedAt: integer("started_at", { mode: "timestamp_ms" }).notNull(),
		finishedAt: integer("finished_at", { mode: "timestamp_ms" }),
		status: text("status").default("running").notNull(),
		stats: text("stats", { mode: "json" })
			.$type<Record<string, unknown>>()
			.notNull(),
		error: text("error"),
		trace: text("trace"),
		heartbeatAt: integer("heartbeat_at", { mode: "timestamp_ms" }),
	},
	(table) => [
		index("scraper_run_source_started_idx").on(table.sourceId, table.startedAt),
		index("scraper_run_source_mode_started_idx").on(
			table.sourceId,
			table.mode,
			table.startedAt,
			table.id,
		),
		index("scraper_run_status_heartbeat_idx").on(
			table.status,
			table.heartbeatAt,
		),
		index("scraper_run_started_idx").on(table.startedAt),
		index("scraper_run_status_started_idx").on(table.status, table.startedAt),
	],
);

export const scraperCheckpoint = sqliteTable(
	"scraper_checkpoint",
	{
		sourceId: text("source_id").notNull(),
		queryKey: text("query_key").notNull(),
		cursor: text("cursor"),
		etag: text("etag"),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" }).notNull(),
	},
	(table) => [primaryKey({ columns: [table.sourceId, table.queryKey] })],
);

export const llmJob = sqliteTable(
	"llm_job",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		sourceId: text("source_id").notNull(),
		url: text("url").notNull(),
		kind: text("kind").notNull(),
		inputHash: text("input_hash").notNull(),
		model: text("model"),
		promptVersion: text("prompt_version").notNull(),
		status: text("status").default("pending").notNull(),
		attempts: integer("attempts").default(0).notNull(),
		costUsd: real("cost_usd"),
		inputTokens: integer("input_tokens"),
		outputTokens: integer("output_tokens"),
		responseJson: text("response_json", { mode: "json" }).$type<
			Record<string, unknown>
		>(),
		error: text("error"),
		createdAt: integer("created_at", { mode: "timestamp_ms" }).notNull(),
		updatedAt: integer("updated_at", { mode: "timestamp_ms" }).notNull(),
	},
	(table) => [
		uniqueIndex("llm_job_input_idx").on(
			table.inputHash,
			table.promptVersion,
			table.model,
		),
		index("llm_job_status_idx").on(table.status, table.createdAt),
	],
);

export const rcnImport = sqliteTable(
	"rcn_import",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		regionId: text("region_id").notNull(),
		objectKind: text("object_kind").notNull(),
		sourceUrl: text("source_url").notNull(),
		etag: text("etag"),
		lastModified: text("last_modified"),
		fileSha256: text("file_sha256"),
		status: text("status").default("running").notNull(),
		startedAt: integer("started_at", { mode: "timestamp_ms" }).notNull(),
		finishedAt: integer("finished_at", { mode: "timestamp_ms" }),
		sourceRows: integer("source_rows"),
		importedRows: integer("imported_rows"),
		skippedRows: integer("skipped_rows"),
		error: text("error"),
	},
	(table) => [
		index("rcn_import_region_kind_idx").on(
			table.regionId,
			table.objectKind,
			table.startedAt,
		),
	],
);

export const rcnTransaction = sqliteTable(
	"rcn_transaction",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		transactionKey: text("transaction_key").notNull(),
		countyTeryt: text("county_teryt").notNull(),
		regionId: text("region_id").notNull(),
		iipNamespace: text("iip_namespace").notNull(),
		localId: text("local_id").notNull(),
		versionAt: integer("version_at", { mode: "timestamp_ms" }),
		designation: text("designation"),
		transactionType: text("transaction_type"),
		market: text("market"),
		sellerType: text("seller_type"),
		buyerType: text("buyer_type"),
		grossPricePln: integer("gross_price_pln"),
		vatPln: integer("vat_pln"),
		documentRef: text("document_ref"),
		documentDate: text("document_date"),
		documentCreator: text("document_creator"),
		propertyKind: text("property_kind"),
		rightKind: text("right_kind"),
		shareRaw: text("share_raw"),
		shareFraction: real("share_fraction"),
		landAreaM2: real("land_area_m2"),
		propertyPricePln: integer("property_price_pln"),
		propertyVatPln: integer("property_vat_pln"),
		description: text("description"),
		sourceUrl: text("source_url"),
		recordHash: text("record_hash"),
		firstSeenAt: integer("first_seen_at", { mode: "timestamp_ms" }).notNull(),
		lastSeenAt: integer("last_seen_at", { mode: "timestamp_ms" }).notNull(),
	},
	(table) => [
		uniqueIndex("rcn_transaction_key_idx").on(table.transactionKey),
		index("rcn_transaction_date_market_idx").on(
			table.documentDate,
			table.market,
		),
		index("rcn_transaction_region_idx").on(table.regionId),
	],
);

export const rcnTransactionObject = sqliteTable(
	"rcn_transaction_object",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		transactionId: integer("transaction_id")
			.notNull()
			.references(() => rcnTransaction.id, { onDelete: "cascade" }),
		objectKey: text("object_key").notNull(),
		regionId: text("region_id").notNull(),
		objectKind: text("object_kind").notNull(),
		objectId: text("object_id"),
		objectNumber: text("object_number"),
		addressText: text("address_text"),
		city: text("city"),
		street: text("street"),
		functionRaw: text("function_raw"),
		rooms: integer("rooms"),
		floor: integer("floor"),
		usableAreaM2: real("usable_area_m2"),
		ancillaryAreaM2: real("ancillary_area_m2"),
		plotAreaM2: real("plot_area_m2"),
		mpzpPurpose: text("mpzp_purpose"),
		landUse: text("land_use"),
		buildingTypeRaw: text("building_type_raw"),
		objectPricePln: integer("object_price_pln"),
		objectVatPln: integer("object_vat_pln"),
		info: text("info"),
		lat: real("lat"),
		lng: real("lng"),
		geoCellLat: real("geo_cell_lat"),
		geoCellLng: real("geo_cell_lng"),
		sourceLayer: text("source_layer").notNull(),
		sourceGid: integer("source_gid"),
		comparablePricePln: integer("comparable_price_pln"),
		comparableAreaM2: real("comparable_area_m2"),
		pricePerM2Pln: real("price_per_m2_pln"),
		exclusionReason: text("exclusion_reason"),
		recordHash: text("record_hash"),
		lastSeenImportId: integer("last_seen_import_id"),
		firstSeenAt: integer("first_seen_at", { mode: "timestamp_ms" }).notNull(),
		lastSeenAt: integer("last_seen_at", { mode: "timestamp_ms" }).notNull(),
	},
	(table) => [
		uniqueIndex("rcn_transaction_object_key_idx").on(table.objectKey),
		index("rcn_object_transaction_idx").on(table.transactionId),
		index("rcn_object_region_layer_idx").on(
			table.regionId,
			table.sourceLayer,
			table.lastSeenImportId,
		),
		index("rcn_object_geo_idx").on(
			table.geoCellLat,
			table.geoCellLng,
			table.objectKind,
		),
		index("rcn_object_comparable_geo_idx").on(
			table.objectKind,
			table.geoCellLat,
			table.geoCellLng,
			table.exclusionReason,
		),
		index("rcn_object_comparable_idx").on(
			table.objectKind,
			table.exclusionReason,
			table.pricePerM2Pln,
		),
	],
);

/**
 * Denormalized, guardrailed RCN observations used by /analizy.
 *
 * Aggregating the 2.9M-row RCN object table on every chart request costs
 * seconds because each filter re-reads the source join. This table holds only
 * market-plausible rows (whole shares, ordinary areas, sane zł/m²) and is
 * rebuilt whenever a new RCN import finishes.
 */
export const analyticsRcnPoint = sqliteTable(
	"analytics_rcn_point",
	{
		id: integer("id").primaryKey({ autoIncrement: true }),
		objectKind: text("object_kind").notNull(),
		market: text("market"),
		documentDate: text("document_date").notNull(),
		documentMonth: text("document_month").notNull(),
		documentQuarter: text("document_quarter").notNull(),
		countyTeryt: text("county_teryt"),
		city: text("city"),
		rooms: integer("rooms"),
		pricePerM2Pln: real("price_per_m2_pln"),
		totalPricePln: real("total_price_pln"),
		areaM2: real("area_m2"),
		/** CPI level for the transaction month, used to deflate to today's PLN. */
		cpiIndex: real("cpi_index"),
	},
	(table) => [
		index("analytics_rcn_kind_market_date_idx").on(
			table.objectKind,
			table.market,
			table.documentDate,
		),
		index("analytics_rcn_kind_date_idx").on(
			table.objectKind,
			table.documentDate,
		),
		index("analytics_rcn_kind_city_idx").on(table.objectKind, table.city),
	],
);

/** Monthly transaction volume per object kind, for the mix chart. */
export const analyticsRcnVolume = sqliteTable(
	"analytics_rcn_volume",
	{
		month: text("month").notNull(),
		objectKind: text("object_kind").notNull(),
		total: integer("total").notNull(),
	},
	(table) => [primaryKey({ columns: [table.month, table.objectKind] })],
);

/** Small key/value state, e.g. which RCN import the rollup reflects. */
export const analyticsMeta = sqliteTable("analytics_meta", {
	key: text("key").primaryKey(),
	value: text("value").notNull(),
	updatedAt: integer("updated_at", { mode: "timestamp_ms" }).notNull(),
});

/** Monthly GUS CPI used to express historical RCN prices in today's PLN. */
export const analyticsCpiMonth = sqliteTable("analytics_cpi_month", {
	month: text("month").primaryKey(),
	yoy: real("yoy").notNull(),
	indexLevel: real("index_level").notNull(),
	updatedAt: integer("updated_at", { mode: "timestamp_ms" }).notNull(),
});

export const userRelations = relations(user, ({ many }) => ({
	sessions: many(session),
	accounts: many(account),
}));

export const sessionRelations = relations(session, ({ one }) => ({
	user: one(user, {
		fields: [session.userId],
		references: [user.id],
	}),
}));

export const accountRelations = relations(account, ({ one }) => ({
	user: one(user, {
		fields: [account.userId],
		references: [user.id],
	}),
}));
