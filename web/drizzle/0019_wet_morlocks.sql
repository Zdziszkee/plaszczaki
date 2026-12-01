CREATE TABLE `listing_plan` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`listing_id` integer NOT NULL,
	`plan_key` text NOT NULL,
	`kind` text NOT NULL,
	`role` text NOT NULL,
	`status` text,
	`zone_symbol` text,
	`zone_label` text,
	`buildable_pct` real,
	`method` text,
	`confidence` text,
	`source` text,
	`source_url` text,
	`valid_from` text,
	`valid_to` text,
	`observed_at` integer,
	`created_at` integer DEFAULT (cast(unixepoch('subsecond') * 1000 as integer)) NOT NULL,
	FOREIGN KEY (`listing_id`) REFERENCES `listing`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE UNIQUE INDEX `listing_plan_listing_key_idx` ON `listing_plan` (`listing_id`,`plan_key`);--> statement-breakpoint
CREATE INDEX `listing_plan_listing_kind_idx` ON `listing_plan` (`listing_id`,`kind`);--> statement-breakpoint
CREATE INDEX `listing_plan_kind_role_idx` ON `listing_plan` (`kind`,`role`);--> statement-breakpoint
CREATE INDEX `listing_plan_listing_observed_idx` ON `listing_plan` (`listing_id`,`observed_at`);