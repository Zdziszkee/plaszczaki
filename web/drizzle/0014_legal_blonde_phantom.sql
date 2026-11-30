CREATE TABLE `scraper_audit` (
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
	FOREIGN KEY (`source_id`) REFERENCES `source_catalog`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE INDEX `scraper_audit_source_idx` ON `scraper_audit` (`source_id`,`created_at`);--> statement-breakpoint
CREATE INDEX `scraper_audit_created_idx` ON `scraper_audit` (`created_at`);--> statement-breakpoint
CREATE TABLE `scraper_source_state` (
	`source_id` text PRIMARY KEY NOT NULL,
	`recrawl_minutes` integer DEFAULT 60 NOT NULL,
	`next_run_at` integer NOT NULL,
	`paused_until` integer,
	`last_run_at` integer,
	`last_finished_at` integer,
	`last_status` text,
	`consecutive_failures` integer DEFAULT 0 NOT NULL,
	`version` integer DEFAULT 1 NOT NULL,
	`updated_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	`updated_by_user_id` text,
	FOREIGN KEY (`source_id`) REFERENCES `source_catalog`(`id`) ON UPDATE no action ON DELETE cascade,
	FOREIGN KEY (`updated_by_user_id`) REFERENCES `user`(`id`) ON UPDATE no action ON DELETE set null
);
--> statement-breakpoint
CREATE INDEX `scraper_source_state_next_run_idx` ON `scraper_source_state` (`next_run_at`);--> statement-breakpoint
CREATE INDEX `scraper_source_state_paused_idx` ON `scraper_source_state` (`paused_until`);--> statement-breakpoint
CREATE TABLE `scraper_worker` (
	`kind` text PRIMARY KEY NOT NULL,
	`worker_id` text,
	`hostname` text,
	`status` text DEFAULT 'running' NOT NULL,
	`started_at` integer NOT NULL,
	`finished_at` integer,
	`heartbeat_at` integer NOT NULL,
	`report` text DEFAULT '{}' NOT NULL
);
--> statement-breakpoint
ALTER TABLE `scraper_run` ADD `trace` text;--> statement-breakpoint
CREATE INDEX `scraper_run_started_idx` ON `scraper_run` (`started_at`);--> statement-breakpoint
CREATE INDEX `scraper_run_status_started_idx` ON `scraper_run` (`status`,`started_at`);--> statement-breakpoint
INSERT OR IGNORE INTO `scraper_source_state` (
	`source_id`, `recrawl_minutes`, `next_run_at`, `consecutive_failures`,
	`version`, `updated_at`
)
SELECT
	c.`id`,
	coalesce(c.`period_minutes_override`, c.`config_refresh_minutes`, 60),
	coalesce(
		(SELECT min(s.`next_run_at`) FROM `source_schedule` s WHERE s.`source_id` = c.`id`),
		c.`next_run_at_override`,
		cast(unixepoch('subsecond') * 1000 as integer)
	),
	0,
	1,
	cast(unixepoch('subsecond') * 1000 as integer)
FROM `source_catalog` c
WHERE c.`adapter` IS NOT NULL;
