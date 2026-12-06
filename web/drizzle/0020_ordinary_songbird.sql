ALTER TABLE `listing` ADD `plot_buildability` text;--> statement-breakpoint
CREATE INDEX `listing_plot_buildability_idx` ON `listing` (`property_type`,`plot_buildability`);
