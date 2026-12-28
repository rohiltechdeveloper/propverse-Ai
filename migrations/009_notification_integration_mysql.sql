-- ============================================================================
-- PROPVERSE AI — Phase 2 Step 3: Centralized Notification & Outbox (MySQL 8.0)
-- ============================================================================
-- Additive migration extending `notifications` and creating durable
-- `notification_outbox` without dropping or overwriting existing records.
--
-- How to apply manually on MySQL 8.0:
--   1. Select target database: `USE propverse_ai;` (or isolated test DB).
--   2. Execute this script once.
-- ============================================================================

CREATE TABLE IF NOT EXISTS `notification_outbox` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `event_identifier` VARCHAR(128) NOT NULL,
  `event_key` VARCHAR(60) NOT NULL,
  `category` VARCHAR(40) NOT NULL DEFAULT 'system',
  `property_id` INT NULL,
  `booking_id` INT NULL,
  `actor_user_id` INT NULL,
  `payload` JSON NOT NULL,
  `status` VARCHAR(24) NOT NULL DEFAULT 'pending',
  `attempts` INT NOT NULL DEFAULT 0,
  `max_attempts` INT NOT NULL DEFAULT 3,
  `next_retry_at` DATETIME NULL,
  `last_error` TEXT NULL,
  `processed_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_notification_outbox_event_identifier` (`event_identifier`),
  INDEX `ix_notification_outbox_event_key` (`event_key`),
  INDEX `ix_notification_outbox_property_id` (`property_id`),
  INDEX `ix_notification_outbox_booking_id` (`booking_id`),
  INDEX `ix_notification_outbox_status` (`status`),
  INDEX `ix_notif_outbox_status_retry` (`status`, `next_retry_at`),
  CONSTRAINT `fk_notif_outbox_property_id`
    FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_notif_outbox_booking_id`
    FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_notif_outbox_actor_user_id`
    FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

ALTER TABLE `notifications`
  ADD COLUMN `property_id` INT NULL AFTER `user_id`,
  ADD COLUMN `booking_id` INT NULL AFTER `property_id`,
  ADD COLUMN `category` VARCHAR(40) NOT NULL DEFAULT 'system' AFTER `type`,
  ADD COLUMN `event_identifier` VARCHAR(128) NULL AFTER `event_key`,
  ADD COLUMN `metadata` JSON NULL AFTER `entity_id`,
  ADD COLUMN `outbox_event_id` INT NULL AFTER `metadata`,
  ADD INDEX `ix_notifications_property_id` (`property_id`),
  ADD INDEX `ix_notifications_booking_id` (`booking_id`),
  ADD INDEX `ix_notifications_user_category` (`user_id`, `category`),
  ADD UNIQUE KEY `uq_notifications_user_event_id` (`user_id`, `event_identifier`),
  ADD CONSTRAINT `fk_notifications_property_id`
    FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  ADD CONSTRAINT `fk_notifications_booking_id`
    FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE SET NULL,
  ADD CONSTRAINT `fk_notifications_outbox_event_id`
    FOREIGN KEY (`outbox_event_id`) REFERENCES `notification_outbox` (`id`) ON DELETE SET NULL;

-- Verification queries:
-- SHOW COLUMNS FROM `notifications`;
-- SHOW COLUMNS FROM `notification_outbox`;
-- SELECT COUNT(*) AS existing_notifications FROM `notifications`;

-- Rollback SQL (only if rolling back before Step 3 code relies on new columns):
-- ALTER TABLE `notifications`
--   DROP FOREIGN KEY `fk_notifications_outbox_event_id`,
--   DROP FOREIGN KEY `fk_notifications_booking_id`,
--   DROP FOREIGN KEY `fk_notifications_property_id`,
--   DROP INDEX `uq_notifications_user_event_id`,
--   DROP INDEX `ix_notifications_user_category`,
--   DROP INDEX `ix_notifications_booking_id`,
--   DROP INDEX `ix_notifications_property_id`,
--   DROP COLUMN `outbox_event_id`,
--   DROP COLUMN `metadata`,
--   DROP COLUMN `event_identifier`,
--   DROP COLUMN `category`,
--   DROP COLUMN `booking_id`,
--   DROP COLUMN `property_id`;
-- DROP TABLE IF EXISTS `notification_outbox`;
