CREATE TABLE `listing_event` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`listing_id` integer NOT NULL,
	`kind` text NOT NULL,
	`observed_at` integer NOT NULL,
	`old_price_pln` integer,
	`new_price_pln` integer,
	`old_rent_pln` integer,
	`new_rent_pln` integer,
	`changed` text DEFAULT '[]' NOT NULL,
	`meta` text DEFAULT '{}' NOT NULL,
	FOREIGN KEY (`listing_id`) REFERENCES `listing`(`id`) ON UPDATE no action ON DELETE cascade
);
--> statement-breakpoint
CREATE INDEX `listing_event_listing_idx` ON `listing_event` (`listing_id`,`observed_at`);--> statement-breakpoint
CREATE INDEX `listing_event_kind_idx` ON `listing_event` (`kind`,`observed_at`);--> statement-breakpoint
CREATE INDEX `listing_event_observed_idx` ON `listing_event` (`observed_at`);--> statement-breakpoint
ALTER TABLE `listing` ADD `status` text DEFAULT 'active' NOT NULL;--> statement-breakpoint
ALTER TABLE `listing` ADD `gone_at` integer;--> statement-breakpoint
ALTER TABLE `listing` ADD `last_checked_at` integer;--> statement-breakpoint
ALTER TABLE `listing` ADD `recheck_misses` integer DEFAULT 0 NOT NULL;--> statement-breakpoint
ALTER TABLE `listing` ADD `last_price_change_at` integer;--> statement-breakpoint
CREATE INDEX `listing_recheck_idx` ON `listing` (`source_id`,`status`,`last_checked_at`);--> statement-breakpoint
CREATE INDEX `listing_price_change_idx` ON `listing` (`last_price_change_at`);--> statement-breakpoint
CREATE INDEX `listing_snapshot_listing_observed_idx` ON `listing_snapshot` (`listing_id`,`observed_at`);