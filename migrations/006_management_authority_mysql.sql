-- ============================================================================
-- PROPVERSE AI — Phase 2 Step 1: Management Authority Column Migration (MySQL 8.0)
-- ============================================================================
-- Safe additive migration for existing `propverse_ai` databases.
-- Does NOT drop or recreate tables, modify unrelated columns, or alter FKs/indexes.
-- Defaults all existing and new properties to 'owner' (Type A: Owner-managed).
--
-- How to apply manually on MySQL 8.0:
--   1. Select your target database: `USE propverse_ai;`
--   2. Execute this script once (check `SHOW COLUMNS FROM properties LIKE 'management_authority';` first).
-- ============================================================================

ALTER TABLE `properties`
  ADD COLUMN `management_authority` ENUM('owner', 'manager') NOT NULL DEFAULT 'owner'
  AFTER `manager_id`;

-- Defensive normalization ensuring existing rows are explicitly 'owner'.
UPDATE `properties`
SET `management_authority` = 'owner'
WHERE `management_authority` IS NULL OR `management_authority` = '';
