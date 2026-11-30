CREATE TABLE `alert_notification` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`user_id` text NOT NULL,
	`alert_rule_id` integer NOT NULL,
	`listing_id` integer NOT NULL,
	`event_key` text NOT NULL,
	`listing_snapshot` text NOT NULL,
	`read_at` integer,
	`email_status` text DEFAULT 'pending' NOT NULL,
	`email_attempts` integer DEFAULT 0 NOT NULL,
	`email_sent_at` integer,
	`email_error` text,
	`created_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	FOREIGN KEY (`user_id`) REFERENCES `user`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`alert_rule_id`) REFERENCES `alert_rule`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`listing_id`) REFERENCES `listing`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE UNIQUE INDEX `alert_notification_rule_listing_idx` ON `alert_notification` (`alert_rule_id`,`listing_id`);--> statement-breakpoint
CREATE INDEX `alert_notification_user_created_idx` ON `alert_notification` (`user_id`,`created_at`);--> statement-breakpoint
CREATE INDEX `alert_notification_user_read_idx` ON `alert_notification` (`user_id`,`read_at`);--> statement-breakpoint
CREATE INDEX `alert_notification_email_idx` ON `alert_notification` (`email_status`,`created_at`);--> statement-breakpoint
CREATE TABLE `alert_rule` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`user_id` text NOT NULL,
	`name` text NOT NULL,
	`definition` text NOT NULL,
	`enabled` integer DEFAULT true NOT NULL,
	`email_enabled` integer DEFAULT true NOT NULL,
	`baseline_listing_id` integer DEFAULT 0 NOT NULL,
	`cursor_listing_id` integer DEFAULT 0 NOT NULL,
	`last_run_at` integer,
	`last_error` text,
	`created_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	`updated_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	FOREIGN KEY (`user_id`) REFERENCES `user`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE INDEX `alert_rule_user_idx` ON `alert_rule` (`user_id`,`enabled`);--> statement-breakpoint
CREATE INDEX `alert_rule_cursor_idx` ON `alert_rule` (`enabled`,`cursor_listing_id`);--> statement-breakpoint
CREATE TABLE `source_catalog` (
	`id` text PRIMARY KEY NOT NULL,
	`label` text NOT NULL,
	`homepage_url` text NOT NULL,
	`adapter` text,
	`kind` text NOT NULL,
	`tier` integer NOT NULL,
	`catalog_status` text NOT NULL,
	`config_enabled` integer DEFAULT false NOT NULL,
	`config_refresh_minutes` integer,
	`incremental` integer DEFAULT false NOT NULL,
	`notes` text DEFAULT '' NOT NULL,
	`blocker` text DEFAULT '' NOT NULL,
	`last_verified` text DEFAULT '' NOT NULL,
	`recheck_days` integer DEFAULT 30 NOT NULL,
	`config_hash` text DEFAULT '' NOT NULL,
	`config_synced_at` integer NOT NULL,
	`catalog_present` integer DEFAULT true NOT NULL,
	`period_minutes_override` integer,
	`next_run_at_override` integer,
	`schedule_version` integer DEFAULT 1 NOT NULL,
	`schedule_updated_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	`schedule_updated_by_user_id` text,
	FOREIGN KEY (`schedule_updated_by_user_id`) REFERENCES `user`(`id`) ON UPDATE no action ON DELETE set null
);
--> statement-breakpoint
CREATE INDEX `source_catalog_status_idx` ON `source_catalog` (`catalog_status`);--> statement-breakpoint
CREATE INDEX `source_catalog_enabled_idx` ON `source_catalog` (`config_enabled`);--> statement-breakpoint
CREATE TABLE `source_schedule` (
	`source_id` text NOT NULL,
	`mode` text NOT NULL,
	`next_run_at` integer NOT NULL,
	`is_override` integer DEFAULT false NOT NULL,
	`updated_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	PRIMARY KEY(`source_id`, `mode`),
	FOREIGN KEY (`source_id`) REFERENCES `source_catalog`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE INDEX `source_schedule_due_idx` ON `source_schedule` (`next_run_at`);--> statement-breakpoint
CREATE TABLE `source_schedule_audit` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`source_id` text NOT NULL,
	`actor_user_id` text NOT NULL,
	`actor_email_snapshot` text NOT NULL,
	`action` text NOT NULL,
	`before_json` text NOT NULL,
	`after_json` text NOT NULL,
	`reason` text NOT NULL,
	`request_id` text NOT NULL,
	`created_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	FOREIGN KEY (`source_id`) REFERENCES `source_catalog`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`actor_user_id`) REFERENCES `user`(`id`) ON UPDATE no action ON DELETE restrict
);
--> statement-breakpoint
CREATE INDEX `source_schedule_audit_source_idx` ON `source_schedule_audit` (`source_id`,`created_at`);--> statement-breakpoint
DROP INDEX `listing_signals_idx`;--> statement-breakpoint
ALTER TABLE `listing` ADD `listing_facts` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `listing_facts_version` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `listing_facts_at` integer;--> statement-breakpoint
UPDATE `listing` SET
	`listing_facts` = json_set(
		json_remove(
			json_remove(`score_signals`, '$.profiles'),
			'$.priceEvidence.topEligible'
		),
		'$.version',
		'facts-v1'
	),
	`listing_facts_version` = 'legacy-v1',
	`listing_facts_at` = `score_signals_at`
WHERE `score_signals` IS NOT NULL;--> statement-breakpoint
CREATE INDEX `listing_facts_idx` ON `listing` (`property_type`,`listing_facts_at`);--> statement-breakpoint
ALTER TABLE `scraper_run` ADD `lane` text;--> statement-breakpoint
ALTER TABLE `scraper_run` ADD `region_ids` text DEFAULT '[]' NOT NULL;--> statement-breakpoint
ALTER TABLE `scraper_run` ADD `offer_types` text DEFAULT '[]' NOT NULL;--> statement-breakpoint
ALTER TABLE `scraper_run` ADD `worker_id` text;--> statement-breakpoint
ALTER TABLE `scraper_run` ADD `heartbeat_at` integer;--> statement-breakpoint
CREATE INDEX `scraper_run_source_started_idx` ON `scraper_run` (`source_id`,`started_at`);--> statement-breakpoint
CREATE INDEX `scraper_run_status_heartbeat_idx` ON `scraper_run` (`status`,`heartbeat_at`);--> statement-breakpoint
ALTER TABLE `session` ADD `impersonated_by` text REFERENCES user(id);--> statement-breakpoint
ALTER TABLE `user` ADD `role` text DEFAULT 'user' NOT NULL;--> statement-breakpoint
ALTER TABLE `user` ADD `banned` integer DEFAULT false NOT NULL;--> statement-breakpoint
ALTER TABLE `user` ADD `ban_reason` text;--> statement-breakpoint
ALTER TABLE `user` ADD `ban_expires` integer;