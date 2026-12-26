-- ============================================================================
-- PROPVERSE AI — Dubai Property Registration Operational Fields
-- ============================================================================
-- Adds Dubai-specific operational, compliance & emergency-access fields to
-- `property_details`. Strictly excludes rental income, payment schedules,
-- IBAN/payouts, and Emirates ID / passport scans.
-- ============================================================================

ALTER TABLE `property_details`
  ADD COLUMN `ownership_scope` VARCHAR(40) NULL DEFAULT 'full_building' AFTER `district`,
  ADD COLUMN `title_deed_number` VARCHAR(80) NULL AFTER `makani_number`,
  ADD COLUMN `master_community` VARCHAR(120) NULL AFTER `title_deed_number`,
  ADD COLUMN `dewa_premise_number` VARCHAR(40) NULL AFTER `cooling_system`,
  ADD COLUMN `amc_expiry_date` DATE NULL AFTER `amc_status`,
  ADD COLUMN `security_desk_phone` VARCHAR(40) NULL AFTER `amc_expiry_date`,
  ADD COLUMN `emergency_access_notes` TEXT NULL AFTER `security_desk_phone`;
