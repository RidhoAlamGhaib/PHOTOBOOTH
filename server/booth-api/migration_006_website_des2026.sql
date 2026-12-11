-- NEO PHOTO website: database changes of Nov-Dec 2026, for hosting where `php artisan migrate`
-- cannot be run. Paste the whole file into phpMyAdmin (database neophoto) > SQL > Go.
--
-- Works on MariaDB and MySQL. Safe to run more than once: every step first checks whether
-- it is already done. Only ADDS a table, an index and empty columns; existing rows are
-- untouched. Also records the steps in `migrations`, so a later `php artisan migrate`
-- skips them.
--
--   1. bca_qris_notifications   BCA QRIS payment notifications (same as migration_004)
--   2. order_items.code index    faster coupon / code checks
--   3. order_items.used_*        code usage: machine, outlet, layout, frame, photos, prints
--                                (for "Export pemakaian kode"; same as migration_005)

-- 1. BCA QRIS notifications --------------------------------------------------------------
CREATE TABLE IF NOT EXISTS `bca_qris_notifications` (
  `id` bigint(20) UNSIGNED NOT NULL AUTO_INCREMENT,
  `partner_reference_no` varchar(64) NOT NULL,
  `reference_no` varchar(64) DEFAULT NULL,
  `status` varchar(4) NOT NULL,
  `status_desc` varchar(64) DEFAULT NULL,
  `amount` int(11) DEFAULT NULL,
  `approval_code` varchar(32) DEFAULT NULL,
  `external_id` varchar(64) DEFAULT NULL,
  `payload` text DEFAULT NULL,
  `created_at` timestamp NULL DEFAULT NULL,
  `updated_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `bca_qris_partner_ref_unique` (`partner_reference_no`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. + 3. order_items: a column / index is added only when it is not there yet ------------
SET @db := DATABASE();

SET @q := IF((SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND INDEX_NAME = 'order_items_code_index') = 0,
  'ALTER TABLE `order_items` ADD INDEX `order_items_code_index` (`code`)', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_at') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_at` TIMESTAMP NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_machine') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_machine` VARCHAR(60) NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_outlet') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_outlet` VARCHAR(60) NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_layout') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_layout` VARCHAR(120) NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_frame') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_frame` VARCHAR(120) NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_photos') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_photos` SMALLINT UNSIGNED NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_prints') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_prints` SMALLINT UNSIGNED NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_done_at') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_done_at` TIMESTAMP NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_folder_url') = 0,
  'ALTER TABLE `order_items` ADD COLUMN `used_folder_url` VARCHAR(255) NULL DEFAULT NULL', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

SET @q := IF((SELECT COUNT(*) FROM information_schema.STATISTICS WHERE TABLE_SCHEMA = @db
              AND TABLE_NAME = 'order_items' AND COLUMN_NAME = 'used_at') = 0,
  'ALTER TABLE `order_items` ADD INDEX `order_items_used_at_index` (`used_at`)', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

-- Record the steps as done for Laravel (only when the migrations table exists) ------------
SET @has := (SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = @db
             AND TABLE_NAME = 'migrations');
SET @q := IF(@has = 1,
  'INSERT INTO `migrations` (`migration`, `batch`)
   SELECT n.m, (SELECT COALESCE(MAX(`batch`), 0) + 1 FROM `migrations` AS b)
   FROM (SELECT ''2026_11_30_191455_add_code_index_to_order_items_table'' AS m
         UNION ALL SELECT ''2026_12_02_100809_create_bca_qris_notifications_table''
         UNION ALL SELECT ''2026_12_03_231602_add_booth_usage_columns_to_order_items_table'') AS n
   WHERE NOT EXISTS (SELECT 1 FROM `migrations` AS x WHERE x.`migration` = n.m)', 'DO 0');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

-- Check: should list the 9 used_* columns, then the 3 migrations.
SELECT COLUMN_NAME, COLUMN_TYPE FROM information_schema.COLUMNS
 WHERE TABLE_SCHEMA = @db AND TABLE_NAME = 'order_items' AND COLUMN_NAME LIKE 'used\_%'
 ORDER BY ORDINAL_POSITION;
