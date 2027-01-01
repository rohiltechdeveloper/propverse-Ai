-- PROPVERSE AI — Migration 016: Unified Owner + Broker Marketplace Automation (MySQL 8.0)
-- Additive & backward-compatible migration preserving all existing Broker viewing,
-- follow-up, automation event, and Marketplace rows.
--
-- Manual application ONLY after backup. DO NOT execute automatically.
--
-- Rollback reference (only before new Owner rows rely on columns):
--   DROP TABLE IF EXISTS `marketplace_ai_insights`;
--   ALTER TABLE `broker_automation_runs` DROP FOREIGN KEY `fk_bar_owner`, DROP INDEX `ix_bar_owner_status`, DROP COLUMN `handler_role`, DROP COLUMN `owner_id`;
--   ALTER TABLE `broker_automation_events` DROP FOREIGN KEY `fk_bae_owner`, DROP INDEX `ix_bae_owner_status`, DROP COLUMN `handler_role`, DROP COLUMN `owner_id`;
--   ALTER TABLE `broker_followup_reminders` DROP FOREIGN KEY `fk_bfr_owner`, DROP COLUMN `handler_role`, DROP COLUMN `owner_id`;
--   ALTER TABLE `broker_followup_tasks` DROP FOREIGN KEY `fk_bft_owner`, DROP INDEX `ix_bft_owner_status_due`, DROP INDEX `ix_bft_handler_role`, DROP COLUMN `handler_role`, DROP COLUMN `owner_id`;
--   ALTER TABLE `property_viewings` DROP INDEX `ix_pv_handler_role`, DROP COLUMN `handler_role`;

ALTER TABLE `property_viewings`
  MODIFY COLUMN `broker_id` INT NULL,
  ADD COLUMN `handler_role` VARCHAR(20) NOT NULL DEFAULT 'broker' AFTER `broker_id`,
  ADD INDEX `ix_pv_handler_role` (`handler_role`, `status`);

ALTER TABLE `broker_followup_tasks`
  MODIFY COLUMN `broker_id` INT NULL,
  ADD COLUMN `owner_id` INT NULL AFTER `broker_id`,
  ADD COLUMN `handler_role` VARCHAR(20) NOT NULL DEFAULT 'broker' AFTER `owner_id`,
  ADD INDEX `ix_bft_owner_status_due` (`owner_id`, `status`, `due_at`),
  ADD INDEX `ix_bft_handler_role` (`handler_role`, `status`),
  ADD CONSTRAINT `fk_bft_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE SET NULL;

UPDATE `broker_followup_tasks` t
JOIN `properties` p ON t.`property_id` = p.`id`
SET t.`owner_id` = p.`owner_id`
WHERE t.`owner_id` IS NULL AND p.`owner_id` IS NOT NULL;

ALTER TABLE `broker_followup_reminders`
  MODIFY COLUMN `broker_id` INT NULL,
  ADD COLUMN `owner_id` INT NULL AFTER `broker_id`,
  ADD COLUMN `handler_role` VARCHAR(20) NOT NULL DEFAULT 'broker' AFTER `owner_id`,
  ADD CONSTRAINT `fk_bfr_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE SET NULL;

ALTER TABLE `broker_automation_events`
  ADD COLUMN `owner_id` INT NULL AFTER `broker_id`,
  ADD COLUMN `handler_role` VARCHAR(20) NOT NULL DEFAULT 'broker' AFTER `owner_id`,
  ADD INDEX `ix_bae_owner_status` (`owner_id`, `status`),
  ADD CONSTRAINT `fk_bae_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE SET NULL;

ALTER TABLE `broker_automation_runs`
  ADD COLUMN `owner_id` INT NULL AFTER `broker_id`,
  ADD COLUMN `handler_role` VARCHAR(20) NOT NULL DEFAULT 'broker' AFTER `owner_id`,
  ADD INDEX `ix_bar_owner_status` (`owner_id`, `status`),
  ADD CONSTRAINT `fk_bar_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS `marketplace_ai_insights` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `listing_id` INT NULL,
  `enquiry_id` INT NULL,
  `verification_run_id` VARCHAR(128) NULL,
  `owner_id` INT NULL,
  `broker_id` INT NULL,
  `handler_role` VARCHAR(20) NOT NULL DEFAULT 'owner',
  `insight_type` VARCHAR(40) NOT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'completed',
  `summary_text` TEXT NULL,
  `result_json` JSON NOT NULL,
  `idempotency_key` VARCHAR(180) NOT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_mai_idempotency_key` (`idempotency_key`),
  KEY `ix_mai_prop_type` (`property_id`, `insight_type`),
  KEY `ix_mai_enquiry` (`enquiry_id`),
  KEY `ix_mai_listing` (`listing_id`),
  CONSTRAINT `fk_mai_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_mai_listing` FOREIGN KEY (`listing_id`) REFERENCES `property_listings` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mai_enquiry` FOREIGN KEY (`enquiry_id`) REFERENCES `property_enquiries` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mai_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mai_broker` FOREIGN KEY (`broker_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
