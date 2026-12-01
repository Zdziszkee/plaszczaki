ALTER TABLE `listing` ADD `parcel_id` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_region` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_land_use` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_land_category` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_mpzp_status` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_mpzp_ref` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_mpzp_changed_at` integer;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_pog_status` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_pog_ref` text;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_pog_changed_at` integer;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_checked_at` integer;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_source_updated_at` integer;--> statement-breakpoint
ALTER TABLE `listing` ADD `parcel_facts` text;--> statement-breakpoint
CREATE INDEX `listing_parcel_land_idx` ON `listing` (`property_type`,`parcel_land_category`);--> statement-breakpoint
CREATE INDEX `listing_parcel_mpzp_idx` ON `listing` (`parcel_mpzp_status`);--> statement-breakpoint
CREATE INDEX `listing_parcel_pog_idx` ON `listing` (`parcel_pog_status`);--> statement-breakpoint
CREATE INDEX `listing_parcel_id_idx` ON `listing` (`parcel_id`);--> statement-breakpoint
CREATE INDEX `listing_parcel_checked_idx` ON `listing` (`parcel_checked_at`);