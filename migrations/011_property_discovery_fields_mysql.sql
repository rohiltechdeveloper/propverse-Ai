-- ============================================================================
-- PROPVERSE AI — Property Discovery Listing Fields (Agent 1 Phase 2)
-- ============================================================================
-- Additive MySQL 8.0 migration extending `properties` with listing_type,
-- sale_price, area, furnishing, parking, amenities, land_use_category, and
-- public discovery visibility flag while preserving all existing records.
-- ============================================================================

ALTER TABLE `properties`
  ADD COLUMN `listing_type` VARCHAR(20) NOT NULL DEFAULT 'rent' AFTER `management_authority`,
  ADD COLUMN `sale_price` DECIMAL(14, 2) NULL AFTER `listing_type`,
  ADD COLUMN `currency` VARCHAR(8) NOT NULL DEFAULT 'AED' AFTER `sale_price`,
  ADD COLUMN `budget_period` VARCHAR(20) NULL AFTER `currency`,
  ADD COLUMN `bathrooms` INT NULL AFTER `budget_period`,
  ADD COLUMN `area_sqft` DECIMAL(12, 2) NULL AFTER `bathrooms`,
  ADD COLUMN `furnishing` VARCHAR(30) NULL AFTER `area_sqft`,
  ADD COLUMN `parking_spaces` INT NULL AFTER `furnishing`,
  ADD COLUMN `amenities_json` JSON NULL AFTER `parking_spaces`,
  ADD COLUMN `land_use_category` VARCHAR(40) NULL AFTER `amenities_json`,
  ADD COLUMN `is_published` TINYINT(1) NOT NULL DEFAULT 1 AFTER `land_use_category`;

CREATE INDEX `ix_properties_discovery_filter`
  ON `properties` (`listing_type`, `status`, `is_published`);
