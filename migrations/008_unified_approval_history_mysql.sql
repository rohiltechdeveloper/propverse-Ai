-- ============================================================================
-- PROPVERSE AI — Phase 2 Step 2: Immutable Authority Approval History (MySQL 8.0)
-- ============================================================================
-- Safe additive migration preserving existing `repair_approvals` and
-- `approval_events` rows while recording decision-time role and authority.
--
-- How to apply manually on MySQL 8.0:
--   1. Select target database: `USE propverse_ai;` (or isolated test DB).
--   2. Execute this script once.
-- ============================================================================

ALTER TABLE `repair_approvals`
  ADD COLUMN `decided_by_role` VARCHAR(20) NULL AFTER `decided_by_user_id`,
  ADD COLUMN `management_authority_at_decision` VARCHAR(20) NULL AFTER `decided_by_role`;

ALTER TABLE `approval_events`
  ADD COLUMN `booking_id` INT NULL AFTER `approval_id`,
  ADD COLUMN `property_id` INT NULL AFTER `booking_id`,
  ADD COLUMN `management_authority_at_decision` VARCHAR(20) NULL AFTER `actor_role`,
  ADD INDEX `ix_approval_events_booking_id` (`booking_id`),
  ADD INDEX `ix_approval_events_property_id` (`property_id`),
  ADD CONSTRAINT `fk_approval_events_booking_id`
    FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE SET NULL,
  ADD CONSTRAINT `fk_approval_events_property_id`
    FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE;

-- Verification queries:
-- SHOW COLUMNS FROM `repair_approvals`;
-- SHOW COLUMNS FROM `approval_events`;

-- Rollback SQL (if needed before data relies on columns):
-- ALTER TABLE `approval_events`
--   DROP FOREIGN KEY `fk_approval_events_property_id`,
--   DROP FOREIGN KEY `fk_approval_events_booking_id`,
--   DROP INDEX `ix_approval_events_property_id`,
--   DROP INDEX `ix_approval_events_booking_id`,
--   DROP COLUMN `management_authority_at_decision`,
--   DROP COLUMN `property_id`,
--   DROP COLUMN `booking_id`;
-- ALTER TABLE `repair_approvals`
--   DROP COLUMN `management_authority_at_decision`,
--   DROP COLUMN `decided_by_role`;
