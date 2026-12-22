-- PROPOSED MIGRATION ONLY (NOT EXECUTED)
-- Purpose: Dedicated relational persistence for Phase 1+ AI triage results.
-- Note: Phase 1 currently persists AI triage JSON safely in the existing `job_extras` table
--       (linked via `job_extras.booking_id -> maintenance_requests.id`) so zero existing
--       MySQL tables are altered without explicit approval.

CREATE TABLE IF NOT EXISTS `ai_triage_records` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `booking_id` INT NOT NULL,
  `property_id` INT NULL,
  `unit_id` INT NULL,
  `processing_status` VARCHAR(20) NOT NULL DEFAULT 'completed',
  `issue_type` VARCHAR(30) NULL,
  `ai_severity` VARCHAR(20) NULL,
  `required_skill` VARCHAR(60) NULL,
  `safety_risk` TINYINT(1) NULL,
  `confidence` DECIMAL(4,3) NULL,
  `recommended_action` TEXT NULL,
  `is_emergency` TINYINT(1) NULL,
  `emergency_type` VARCHAR(80) NULL,
  `tier` VARCHAR(30) NULL,
  `immediate_safety_guidance` TEXT NULL,
  `escalation_required` TINYINT(1) NOT NULL DEFAULT 0,
  `safety_floor_applied` TINYINT(1) NOT NULL DEFAULT 0,
  `error_message` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_ai_triage_booking` (`booking_id`),
  KEY `ix_ai_triage_property` (`property_id`),
  KEY `ix_ai_triage_unit` (`unit_id`),
  KEY `ix_ai_triage_tier` (`tier`),
  CONSTRAINT `fk_ai_triage_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`),
  CONSTRAINT `fk_ai_triage_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`),
  CONSTRAINT `fk_ai_triage_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
