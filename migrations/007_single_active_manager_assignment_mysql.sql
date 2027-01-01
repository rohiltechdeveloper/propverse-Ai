-- ============================================================================
-- PROPVERSE AI — Phase 2 Step 1.1: Single Active Manager Assignment Constraint
-- ============================================================================
-- Enforces at most ONE `status = 'active'` row per `property_id` in MySQL 8.0
-- using a STORED generated nullable column + UNIQUE index, while allowing
-- unlimited historical ('ended', 'removed', 'declined') and 'invited' rows.
--
-- How to apply manually on MySQL 8.0:
--   1. `USE propverse_ai;`
--   2. Run Step 1 + Step 2 below in a maintenance window or low-traffic period.
-- ============================================================================

-- Step 1: Defensive cleanup — if any property somehow has >1 'active' row,
-- keep only the latest 'active' row (highest `id`) and archive older ones.
UPDATE `manager_assignments` ma
JOIN (
  SELECT `property_id`, MAX(`id`) AS `keep_id`
  FROM `manager_assignments`
  WHERE `status` = 'active'
  GROUP BY `property_id`
  HAVING COUNT(*) > 1
) dup
  ON ma.`property_id` = dup.`property_id`
 AND ma.`status` = 'active'
 AND ma.`id` < dup.`keep_id`
SET ma.`status` = 'ended',
    ma.`ended_at` = COALESCE(ma.`ended_at`, UTC_TIMESTAMP()),
    ma.`end_reason` = COALESCE(
      ma.`end_reason`,
      'Archived duplicate active assignment during Step 1.1 migration'
    );

-- Step 2: Add generated nullable lock column and unique index.
ALTER TABLE `manager_assignments`
  ADD COLUMN `active_property_lock` INT
    GENERATED ALWAYS AS (CASE WHEN `status` = 'active' THEN `property_id` ELSE NULL END) VIRTUAL
    AFTER `status`,
  ADD UNIQUE KEY `uq_mgr_assign_one_active_per_property` (`active_property_lock`);

-- ============================================================================
-- Verification query:
--   SHOW INDEX FROM `manager_assignments` WHERE Key_name = 'uq_mgr_assign_one_active_per_property';
--
-- Rollback instructions (safe, preserves all rows and history):
--   ALTER TABLE `manager_assignments`
--     DROP INDEX `uq_mgr_assign_one_active_per_property`,
--     DROP COLUMN `active_property_lock`;
-- ============================================================================
