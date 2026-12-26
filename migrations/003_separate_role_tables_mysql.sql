-- ============================================================================
-- PROPVERSE AI — Separate Role Tables (Class Table Inheritance Pattern)
-- ============================================================================
-- Keeps `users` as the single authentication & foreign-key identity table so
-- Mobile, AI, JWT auth, and all existing foreign keys continue working with
-- ZERO breakage, while storing each role cleanly in its own dedicated table:
--   - `owners`
--   - `property_managers`
--   - `tenants`
--   - `technicians`
--
-- Engine: InnoDB | Charset: utf8mb4_unicode_ci
-- Safe & idempotent: uses CREATE TABLE IF NOT EXISTS + UPSERT backfill.
-- ============================================================================

CREATE TABLE IF NOT EXISTS `owners` (
  `user_id` INT NOT NULL,
  `name` VARCHAR(100) NOT NULL,
  `email` VARCHAR(150) NOT NULL,
  `phone` VARCHAR(30) NULL,
  `company_name` VARCHAR(160) NULL,
  `rera_owner_id` VARCHAR(80) NULL,
  `city` VARCHAR(100) NULL DEFAULT 'Dubai, UAE',
  `timezone` VARCHAR(64) NOT NULL DEFAULT 'Asia/Dubai',
  `approval_threshold_aed` DECIMAL(12,2) NOT NULL DEFAULT 5000.00,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  UNIQUE KEY `uq_owners_email` (`email`),
  CONSTRAINT `fk_owners_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `property_managers` (
  `user_id` INT NOT NULL,
  `name` VARCHAR(100) NOT NULL,
  `email` VARCHAR(150) NOT NULL,
  `phone` VARCHAR(30) NULL,
  `company_name` VARCHAR(160) NULL,
  `certification_id` VARCHAR(80) NULL,
  `specialization` VARCHAR(200) NULL,
  `certifications` VARCHAR(255) NULL,
  `managed_years` INT NULL,
  `bio` TEXT NULL,
  `city` VARCHAR(100) NULL DEFAULT 'Dubai, UAE',
  `timezone` VARCHAR(64) NOT NULL DEFAULT 'Asia/Dubai',
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  UNIQUE KEY `uq_property_managers_email` (`email`),
  CONSTRAINT `fk_property_managers_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `tenants` (
  `user_id` INT NOT NULL,
  `name` VARCHAR(100) NOT NULL,
  `email` VARCHAR(150) NOT NULL,
  `phone` VARCHAR(30) NULL,
  `city` VARCHAR(100) NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  UNIQUE KEY `uq_tenants_email` (`email`),
  CONSTRAINT `fk_tenants_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `technicians` (
  `user_id` INT NOT NULL,
  `name` VARCHAR(100) NOT NULL,
  `email` VARCHAR(150) NOT NULL,
  `phone` VARCHAR(30) NULL,
  `service_type` VARCHAR(255) NULL,
  `service_area` VARCHAR(200) NULL,
  `experience_years` INT NULL,
  `available` TINYINT(1) NOT NULL DEFAULT 1,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  UNIQUE KEY `uq_technicians_email` (`email`),
  CONSTRAINT `fk_technicians_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- ---------------------------------------------------------------------------
-- Backfill existing rows from `users` + `user_portal_profiles` + `pro_profiles`
-- ---------------------------------------------------------------------------

INSERT INTO `owners` (
  `user_id`, `name`, `email`, `phone`, `company_name`, `rera_owner_id`,
  `city`, `timezone`, `approval_threshold_aed`, `is_active`, `created_at`
)
SELECT
  u.`id`, u.`name`, u.`email`, u.`phone`, p.`company_name`, p.`rera_id`,
  COALESCE(p.`city`, 'Dubai, UAE'), COALESCE(p.`timezone`, 'Asia/Dubai'),
  COALESCE(p.`approval_threshold_aed`, 5000.00), u.`is_active`, u.`created_at`
FROM `users` u
LEFT JOIN `user_portal_profiles` p ON p.`user_id` = u.`id`
WHERE u.`role` = 'owner'
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `email` = VALUES(`email`),
  `phone` = VALUES(`phone`),
  `company_name` = COALESCE(VALUES(`company_name`), `owners`.`company_name`),
  `rera_owner_id` = COALESCE(VALUES(`rera_owner_id`), `owners`.`rera_owner_id`),
  `city` = VALUES(`city`),
  `timezone` = VALUES(`timezone`),
  `approval_threshold_aed` = VALUES(`approval_threshold_aed`),
  `is_active` = VALUES(`is_active`);

INSERT INTO `property_managers` (
  `user_id`, `name`, `email`, `phone`, `company_name`, `certification_id`,
  `specialization`, `certifications`, `managed_years`, `bio`,
  `city`, `timezone`, `is_active`, `created_at`
)
SELECT
  u.`id`, u.`name`, u.`email`, u.`phone`, p.`company_name`, p.`rera_id`,
  p.`specialization`, p.`certifications`, p.`managed_years`, p.`bio`,
  COALESCE(p.`city`, 'Dubai, UAE'), COALESCE(p.`timezone`, 'Asia/Dubai'),
  u.`is_active`, u.`created_at`
FROM `users` u
LEFT JOIN `user_portal_profiles` p ON p.`user_id` = u.`id`
WHERE u.`role` = 'manager'
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `email` = VALUES(`email`),
  `phone` = VALUES(`phone`),
  `company_name` = COALESCE(VALUES(`company_name`), `property_managers`.`company_name`),
  `certification_id` = COALESCE(VALUES(`certification_id`), `property_managers`.`certification_id`),
  `specialization` = COALESCE(VALUES(`specialization`), `property_managers`.`specialization`),
  `certifications` = COALESCE(VALUES(`certifications`), `property_managers`.`certifications`),
  `managed_years` = COALESCE(VALUES(`managed_years`), `property_managers`.`managed_years`),
  `bio` = COALESCE(VALUES(`bio`), `property_managers`.`bio`),
  `city` = VALUES(`city`),
  `timezone` = VALUES(`timezone`),
  `is_active` = VALUES(`is_active`);

INSERT INTO `tenants` (`user_id`, `name`, `email`, `phone`, `is_active`, `created_at`)
SELECT u.`id`, u.`name`, u.`email`, u.`phone`, u.`is_active`, u.`created_at`
FROM `users` u
WHERE u.`role` = 'tenant'
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `email` = VALUES(`email`),
  `phone` = VALUES(`phone`),
  `is_active` = VALUES(`is_active`);

INSERT INTO `technicians` (
  `user_id`, `name`, `email`, `phone`, `service_type`, `service_area`,
  `experience_years`, `available`, `is_active`, `created_at`
)
SELECT
  u.`id`, u.`name`, u.`email`, u.`phone`, u.`service_type`,
  JSON_UNQUOTE(JSON_EXTRACT(pp.`data`, '$.service_area')),
  CASE
    WHEN JSON_TYPE(JSON_EXTRACT(pp.`data`, '$.experience_years')) = 'INTEGER'
      THEN CAST(JSON_UNQUOTE(JSON_EXTRACT(pp.`data`, '$.experience_years')) AS SIGNED)
    ELSE NULL
  END,
  CASE
    WHEN JSON_EXTRACT(pp.`data`, '$.available') IS NULL THEN 1
    WHEN JSON_UNQUOTE(JSON_EXTRACT(pp.`data`, '$.available')) IN ('false', '0') THEN 0
    ELSE 1
  END,
  u.`is_active`,
  u.`created_at`
FROM `users` u
LEFT JOIN `pro_profiles` pp ON pp.`user_id` = u.`id`
WHERE u.`role` = 'service_provider'
ON DUPLICATE KEY UPDATE
  `name` = VALUES(`name`),
  `email` = VALUES(`email`),
  `phone` = VALUES(`phone`),
  `service_type` = VALUES(`service_type`),
  `service_area` = COALESCE(VALUES(`service_area`), `technicians`.`service_area`),
  `experience_years` = COALESCE(VALUES(`experience_years`), `technicians`.`experience_years`),
  `available` = VALUES(`available`),
  `is_active` = VALUES(`is_active`);
