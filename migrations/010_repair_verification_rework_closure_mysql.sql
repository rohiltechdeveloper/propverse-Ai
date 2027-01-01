-- ============================================================================
-- PROPVERSE AI — Phase 2 Step 4: Repair Verification, Rework & Safe Closure
-- ============================================================================
-- Additive MySQL 8.0 migration introducing:
--   1. Closure & submission tracking columns on `repair_jobs`
--   2. `repair_completion_submissions` (immutable completion & rework evidence)
--   3. `tenant_repair_verifications` (immutable tenant approval/rejection log)
--
-- How to apply manually on MySQL 8.0:
--   1. Select target database: `USE propverse_ai;` (or isolated test DB).
--   2. Execute this script once.
-- ============================================================================

ALTER TABLE `repair_jobs`
  ADD COLUMN `closed_at` DATETIME NULL AFTER `verified_by_user_id`,
  ADD COLUMN `closed_by_user_id` INT NULL AFTER `closed_at`,
  ADD COLUMN `closure_reason` TEXT NULL AFTER `closed_by_user_id`,
  ADD COLUMN `last_submission_id` INT NULL AFTER `closure_reason`,
  ADD COLUMN `last_verification_id` INT NULL AFTER `last_submission_id`,
  ADD CONSTRAINT `fk_repair_jobs_closed_by_user_id`
    FOREIGN KEY (`closed_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL;

CREATE TABLE IF NOT EXISTS `repair_completion_submissions` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `repair_job_id` INT NOT NULL,
  `booking_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `technician_id` INT NOT NULL,
  `submission_type` VARCHAR(20) NOT NULL DEFAULT 'initial',
  `round_number` INT NOT NULL DEFAULT 1,
  `work_summary` TEXT NOT NULL,
  `technician_notes` TEXT NULL,
  `actual_cost_aed` DECIMAL(12, 2) NULL,
  `evidence_image_ids_json` JSON NOT NULL,
  `visual_evidence_snapshot` JSON NOT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending_verification',
  `active_pending_lock` INT GENERATED ALWAYS AS (
    CASE WHEN `status` = 'pending_verification' THEN `repair_job_id` ELSE NULL END
  ) VIRTUAL,
  `submitted_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `reviewed_at` DATETIME NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_rcs_job_round` (`repair_job_id`, `round_number`),
  UNIQUE KEY `uq_rcs_one_pending_per_job` (`active_pending_lock`),
  INDEX `ix_rcs_repair_job_id` (`repair_job_id`),
  INDEX `ix_rcs_booking_id` (`booking_id`),
  INDEX `ix_rcs_property_id` (`property_id`),
  INDEX `ix_rcs_technician_id` (`technician_id`),
  INDEX `ix_rcs_status` (`status`),
  INDEX `ix_rcs_job_status` (`repair_job_id`, `status`),
  CONSTRAINT `fk_rcs_repair_job_id`
    FOREIGN KEY (`repair_job_id`) REFERENCES `repair_jobs` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rcs_booking_id`
    FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rcs_property_id`
    FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rcs_technician_id`
    FOREIGN KEY (`technician_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `tenant_repair_verifications` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `repair_job_id` INT NOT NULL,
  `submission_id` INT NOT NULL,
  `booking_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `tenant_id` INT NOT NULL,
  `decision` VARCHAR(20) NOT NULL,
  `rating` INT NULL,
  `rejection_category` VARCHAR(60) NULL,
  `reason` TEXT NULL,
  `comments` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_trv_one_verification_per_submission` (`submission_id`),
  INDEX `ix_trv_repair_job_id` (`repair_job_id`),
  INDEX `ix_trv_booking_id` (`booking_id`),
  INDEX `ix_trv_property_id` (`property_id`),
  INDEX `ix_trv_tenant_id` (`tenant_id`),
  INDEX `ix_trv_job_created` (`repair_job_id`, `created_at`),
  CONSTRAINT `fk_trv_repair_job_id`
    FOREIGN KEY (`repair_job_id`) REFERENCES `repair_jobs` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trv_submission_id`
    FOREIGN KEY (`submission_id`) REFERENCES `repair_completion_submissions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trv_booking_id`
    FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trv_property_id`
    FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trv_tenant_id`
    FOREIGN KEY (`tenant_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ============================================================================
-- Optional Rollback Reference (for isolated testing only — NOT for production)
-- ============================================================================
-- DROP TABLE IF EXISTS `tenant_repair_verifications`;
-- DROP TABLE IF EXISTS `repair_completion_submissions`;
-- ALTER TABLE `repair_jobs`
--   DROP FOREIGN KEY `fk_repair_jobs_closed_by_user_id`,
--   DROP COLUMN `last_verification_id`,
--   DROP COLUMN `last_submission_id`,
--   DROP COLUMN `closure_reason`,
--   DROP COLUMN `closed_by_user_id`,
--   DROP COLUMN `closed_at`;
