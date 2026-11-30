CREATE TABLE `analytics_cpi_month` (
	`month` text PRIMARY KEY NOT NULL,
	`yoy` real NOT NULL,
	`index_level` real NOT NULL,
	`updated_at` integer NOT NULL
);
--> statement-breakpoint
ALTER TABLE `analytics_rcn_point` ADD `rooms` integer;--> statement-breakpoint
ALTER TABLE `analytics_rcn_point` ADD `cpi_index` real;