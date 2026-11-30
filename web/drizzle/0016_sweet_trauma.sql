CREATE TABLE `analytics_meta` (
	`key` text PRIMARY KEY NOT NULL,
	`value` text NOT NULL,
	`updated_at` integer NOT NULL
);
--> statement-breakpoint
CREATE TABLE `analytics_rcn_point` (
	`id` integer PRIMARY KEY AUTOINCREMENT NOT NULL,
	`object_kind` text NOT NULL,
	`market` text,
	`document_date` text NOT NULL,
	`document_month` text NOT NULL,
	`document_quarter` text NOT NULL,
	`county_teryt` text,
	`city` text,
	`price_per_m2_pln` real,
	`total_price_pln` real,
	`area_m2` real
);
--> statement-breakpoint
CREATE INDEX `analytics_rcn_kind_market_date_idx` ON `analytics_rcn_point` (`object_kind`,`market`,`document_date`);--> statement-breakpoint
CREATE INDEX `analytics_rcn_kind_date_idx` ON `analytics_rcn_point` (`object_kind`,`document_date`);--> statement-breakpoint
CREATE INDEX `analytics_rcn_kind_city_idx` ON `analytics_rcn_point` (`object_kind`,`city`);--> statement-breakpoint
CREATE TABLE `analytics_rcn_volume` (
	`month` text NOT NULL,
	`object_kind` text NOT NULL,
	`total` integer NOT NULL,
	PRIMARY KEY(`month`, `object_kind`)
);
