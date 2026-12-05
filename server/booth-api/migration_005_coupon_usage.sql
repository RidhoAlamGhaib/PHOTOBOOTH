-- Code usage for analysis (outlet, frame, photos per coupon code). Only needed when
-- `php artisan migrate` cannot be run on the hosting; the Laravel migration
-- 2026_12_03_231602_add_booth_usage_columns_to_order_items_table does the same.
-- Only adds empty columns; existing rows are untouched. Safe to run twice.
ALTER TABLE `order_items`
  ADD COLUMN IF NOT EXISTS `used_at` TIMESTAMP NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_machine` VARCHAR(60) NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_outlet` VARCHAR(60) NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_layout` VARCHAR(120) NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_frame` VARCHAR(120) NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_photos` SMALLINT UNSIGNED NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_prints` SMALLINT UNSIGNED NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_done_at` TIMESTAMP NULL DEFAULT NULL,
  ADD COLUMN IF NOT EXISTS `used_folder_url` VARCHAR(255) NULL DEFAULT NULL;
CREATE INDEX IF NOT EXISTS `order_items_used_at_index` ON `order_items` (`used_at`);
