-- ============================================================================
-- PROPVERSE AI — Full MySQL 8.0 Schema Bootstrap (Base + Owner & Manager Portal)
-- ============================================================================
-- Use this script in MySQL Workbench when initializing a BRAND-NEW empty
-- database/schema for PropVerse AI (select your schema first with `USE ...;`).
--
-- If your MySQL database ALREADY has the base tables (`users`, `properties`,
-- `units`, `maintenance_requests`, etc.), run `002_owner_manager_upgrade_mysql.sql`
-- instead.
--
-- Safe & idempotent: every statement uses `CREATE TABLE IF NOT EXISTS`.
-- Engine: InnoDB | Charset: utf8mb4_unicode_ci
-- ============================================================================

-- 1. Core Shared Tables (matching app/models.py & app/pro_models.py)

CREATE TABLE IF NOT EXISTS `users` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `name` VARCHAR(100) NOT NULL,
  `email` VARCHAR(150) NOT NULL,
  `phone` VARCHAR(30) NULL,
  `password_hash` VARCHAR(255) NOT NULL,
  `role` ENUM('super_admin','admin','manager','owner','tenant','agent','service_provider') NOT NULL DEFAULT 'tenant',
  `service_type` VARCHAR(255) NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_users_email` (`email`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `properties` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `title` VARCHAR(200) NOT NULL,
  `property_type` VARCHAR(50) NOT NULL,
  `area` VARCHAR(100) NOT NULL,
  `address` TEXT NULL,
  `bedrooms` INT NOT NULL DEFAULT 0,
  `rent_amount` DECIMAL(12,2) NOT NULL DEFAULT 0.00,
  `status` ENUM('available','rented','maintenance') NOT NULL DEFAULT 'available',
  `owner_id` INT NULL,
  `manager_id` INT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_properties_owner_id` (`owner_id`),
  KEY `ix_properties_manager_id` (`manager_id`),
  CONSTRAINT `fk_properties_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_properties_manager` FOREIGN KEY (`manager_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `units` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `unit_number` VARCHAR(30) NOT NULL,
  `floor` INT NULL,
  PRIMARY KEY (`id`),
  KEY `ix_units_property_id` (`property_id`),
  CONSTRAINT `fk_units_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `leases` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `unit_id` INT NOT NULL,
  `tenant_id` INT NOT NULL,
  `start_date` DATE NOT NULL,
  `end_date` DATE NOT NULL,
  `rent_amount` DECIMAL(12,2) NOT NULL,
  `ejari_number` VARCHAR(50) NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (`id`),
  KEY `ix_leases_unit_id` (`unit_id`),
  KEY `ix_leases_tenant_id` (`tenant_id`),
  CONSTRAINT `fk_leases_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`),
  CONSTRAINT `fk_leases_tenant` FOREIGN KEY (`tenant_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `payments` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `lease_id` INT NOT NULL,
  `amount` DECIMAL(12,2) NOT NULL,
  `due_date` DATE NOT NULL,
  `paid_date` DATE NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'pending',
  PRIMARY KEY (`id`),
  KEY `ix_payments_lease_id` (`lease_id`),
  CONSTRAINT `fk_payments_lease` FOREIGN KEY (`lease_id`) REFERENCES `leases` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `maintenance_requests` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NULL,
  `raised_by` INT NOT NULL,
  `title` VARCHAR(200) NOT NULL,
  `description` TEXT NULL,
  `priority` VARCHAR(20) NOT NULL DEFAULT 'normal',
  `service_type` VARCHAR(50) NOT NULL DEFAULT 'general',
  `address` VARCHAR(300) NULL,
  `scheduled_date` DATE NULL,
  `time_slot` VARCHAR(20) NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'open',
  `assigned_to` INT NULL,
  `rating` INT NULL,
  `review` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_mr_property_id` (`property_id`),
  KEY `ix_mr_raised_by` (`raised_by`),
  KEY `ix_mr_assigned_to` (`assigned_to`),
  KEY `ix_mr_status` (`status`),
  CONSTRAINT `fk_mr_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`),
  CONSTRAINT `fk_mr_raised_by` FOREIGN KEY (`raised_by`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_mr_assigned_to` FOREIGN KEY (`assigned_to`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `ai_conversations` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `user_id` INT NOT NULL,
  `question` TEXT NOT NULL,
  `answer` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_ai_conv_user_id` (`user_id`),
  CONSTRAINT `fk_ai_conv_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `pro_profiles` (
  `user_id` INT NOT NULL,
  `data` JSON NOT NULL,
  PRIMARY KEY (`user_id`),
  CONSTRAINT `fk_pro_profiles_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `job_extras` (
  `booking_id` INT NOT NULL,
  `data` JSON NOT NULL,
  PRIMARY KEY (`booking_id`),
  CONSTRAINT `fk_job_extras_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. Owner & Manager Portal Extension Tables

CREATE TABLE IF NOT EXISTS `user_portal_profiles` (
  `user_id` INT NOT NULL,
  `company_name` VARCHAR(160) NULL,
  `rera_id` VARCHAR(80) NULL,
  `specialization` VARCHAR(200) NULL,
  `certifications` VARCHAR(255) NULL,
  `bio` TEXT NULL,
  `city` VARCHAR(100) NULL DEFAULT 'Dubai, UAE',
  `timezone` VARCHAR(64) NOT NULL DEFAULT 'Asia/Dubai',
  `approval_threshold_aed` DECIMAL(12,2) NOT NULL DEFAULT 5000.00,
  `managed_years` INT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  CONSTRAINT `fk_upp_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `property_details` (
  `property_id` INT NOT NULL,
  `district` VARCHAR(100) NULL,
  `floors` INT NULL,
  `total_units_override` INT NULL,
  `year_built` INT NULL,
  `total_area_sqft` INT NULL,
  `makani_number` VARCHAR(40) NULL,
  `cooling_system` VARCHAR(120) NULL,
  `amc_status` VARCHAR(120) NULL,
  `maintenance_status` VARCHAR(40) NOT NULL DEFAULT 'healthy',
  `health_score` INT NOT NULL DEFAULT 100,
  `risk_level` VARCHAR(20) NOT NULL DEFAULT 'low',
  `summary` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`property_id`),
  CONSTRAINT `fk_pd_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `unit_details` (
  `unit_id` INT NOT NULL,
  `unit_type` VARCHAR(40) NULL,
  `condition` VARCHAR(30) NOT NULL DEFAULT 'good',
  `notes` TEXT NULL,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`unit_id`),
  CONSTRAINT `fk_ud_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `tenant_occupancies` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `unit_id` INT NOT NULL,
  `tenant_id` INT NOT NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'active',
  `move_in_date` DATE NOT NULL,
  `move_out_date` DATE NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tenant_occ_prop_status` (`property_id`, `status`),
  KEY `ix_tenant_occ_unit_status` (`unit_id`, `status`),
  KEY `ix_tenant_occ_tenant_id` (`tenant_id`),
  CONSTRAINT `fk_to_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_to_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_to_tenant` FOREIGN KEY (`tenant_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `manager_assignments` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `owner_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `manager_id` INT NOT NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'active',
  `assigned_by_user_id` INT NULL,
  `assigned_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `responded_at` DATETIME NULL,
  `ended_at` DATETIME NULL,
  `notes` TEXT NULL,
  `end_reason` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_mgr_assign_prop_status` (`property_id`, `status`),
  KEY `ix_mgr_assign_mgr_status` (`manager_id`, `status`),
  KEY `ix_mgr_assign_owner_status` (`owner_id`, `status`),
  CONSTRAINT `fk_ma_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_ma_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ma_manager` FOREIGN KEY (`manager_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_ma_assigned_by` FOREIGN KEY (`assigned_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `complaint_meta` (
  `booking_id` INT NOT NULL,
  `unit_id` INT NULL,
  `category` VARCHAR(60) NOT NULL DEFAULT 'General',
  `tier` VARCHAR(20) NULL,
  `severity` VARCHAR(20) NULL,
  `is_emergency` TINYINT(1) NOT NULL DEFAULT 0,
  `safety_locked` TINYINT(1) NOT NULL DEFAULT 0,
  `workflow_status` VARCHAR(40) NOT NULL DEFAULT 'submitted',
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`booking_id`),
  KEY `ix_cm_unit_id` (`unit_id`),
  KEY `ix_cm_tier` (`tier`),
  KEY `ix_cm_workflow_status` (`workflow_status`),
  CONSTRAINT `fk_cm_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_cm_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `complaint_notes` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `booking_id` INT NOT NULL,
  `author_user_id` INT NOT NULL,
  `author_role` VARCHAR(40) NOT NULL,
  `note` TEXT NOT NULL,
  `visibility` VARCHAR(20) NOT NULL DEFAULT 'internal',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_cn_booking_id` (`booking_id`),
  CONSTRAINT `fk_cn_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_cn_author` FOREIGN KEY (`author_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `repair_jobs` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `booking_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `unit_id` INT NULL,
  `technician_id` INT NULL,
  `title` VARCHAR(200) NOT NULL,
  `description` TEXT NULL,
  `priority` VARCHAR(20) NOT NULL DEFAULT 'tier_3',
  `status` VARCHAR(32) NOT NULL DEFAULT 'awaiting_assignment',
  `estimated_cost_aed` DECIMAL(12,2) NULL,
  `actual_cost_aed` DECIMAL(12,2) NULL,
  `technician_notes` TEXT NULL,
  `scheduled_at` DATETIME NULL,
  `started_at` DATETIME NULL,
  `completed_at` DATETIME NULL,
  `verified_at` DATETIME NULL,
  `verified_by_user_id` INT NULL,
  `rework_count` INT NOT NULL DEFAULT 0,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_repair_jobs_booking_id` (`booking_id`),
  KEY `ix_repair_jobs_prop_status` (`property_id`, `status`),
  KEY `ix_repair_jobs_tech_status` (`technician_id`, `status`),
  CONSTRAINT `fk_rj_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rj_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rj_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_rj_tech` FOREIGN KEY (`technician_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_rj_verified_by` FOREIGN KEY (`verified_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `repair_status_events` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `repair_job_id` INT NOT NULL,
  `from_status` VARCHAR(32) NULL,
  `to_status` VARCHAR(32) NOT NULL,
  `actor_user_id` INT NULL,
  `actor_role` VARCHAR(40) NULL,
  `note` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_rse_repair_job_id` (`repair_job_id`),
  CONSTRAINT `fk_rse_repair_job` FOREIGN KEY (`repair_job_id`) REFERENCES `repair_jobs` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_rse_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `technician_assignments` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `repair_job_id` INT NOT NULL,
  `technician_id` INT NOT NULL,
  `assigned_by_user_id` INT NOT NULL,
  `status` VARCHAR(20) NOT NULL DEFAULT 'active',
  `notes` TEXT NULL,
  `assigned_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `ended_at` DATETIME NULL,
  PRIMARY KEY (`id`),
  KEY `ix_ta_repair_job_id` (`repair_job_id`),
  KEY `ix_ta_technician_id` (`technician_id`),
  CONSTRAINT `fk_ta_repair_job` FOREIGN KEY (`repair_job_id`) REFERENCES `repair_jobs` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ta_tech` FOREIGN KEY (`technician_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_ta_assigned_by` FOREIGN KEY (`assigned_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `repair_approvals` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `owner_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `booking_id` INT NULL,
  `repair_job_id` INT NULL,
  `requested_by_user_id` INT NOT NULL,
  `request_type` VARCHAR(60) NOT NULL DEFAULT 'major_repair_approval',
  `priority` VARCHAR(20) NOT NULL DEFAULT 'tier_2',
  `title` VARCHAR(200) NOT NULL,
  `description` TEXT NOT NULL,
  `estimated_amount_aed` DECIMAL(12,2) NULL,
  `is_emergency_post_review` TINYINT(1) NOT NULL DEFAULT 0,
  `technician_notes` TEXT NULL,
  `ai_recommendation` TEXT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `decided_by_user_id` INT NULL,
  `decision_comment` TEXT NULL,
  `decided_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_approvals_owner_status` (`owner_id`, `status`),
  KEY `ix_approvals_prop_status` (`property_id`, `status`),
  CONSTRAINT `fk_ra_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_ra_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ra_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_ra_repair_job` FOREIGN KEY (`repair_job_id`) REFERENCES `repair_jobs` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_ra_requested_by` FOREIGN KEY (`requested_by_user_id`) REFERENCES `users` (`id`),
  CONSTRAINT `fk_ra_decided_by` FOREIGN KEY (`decided_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `approval_events` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `approval_id` INT NOT NULL,
  `event_type` VARCHAR(40) NOT NULL,
  `actor_user_id` INT NOT NULL,
  `actor_role` VARCHAR(40) NOT NULL,
  `comment` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_ae_approval_id` (`approval_id`),
  CONSTRAINT `fk_ae_approval` FOREIGN KEY (`approval_id`) REFERENCES `repair_approvals` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ae_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `property_assets` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `unit_id` INT NULL,
  `name` VARCHAR(160) NOT NULL,
  `category` VARCHAR(60) NOT NULL,
  `manufacturer` VARCHAR(120) NULL,
  `model` VARCHAR(120) NULL,
  `serial_number` VARCHAR(120) NULL,
  `installation_date` DATE NULL,
  `warranty_expiry` DATE NULL,
  `warranty_provider` VARCHAR(160) NULL,
  `last_maintenance_date` DATE NULL,
  `condition` VARCHAR(30) NOT NULL DEFAULT 'good',
  `notes` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_pa_property_id` (`property_id`),
  CONSTRAINT `fk_pa_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_pa_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `maintenance_records` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `unit_id` INT NULL,
  `asset_id` INT NULL,
  `booking_id` INT NULL,
  `repair_job_id` INT NULL,
  `record_type` VARCHAR(30) NOT NULL,
  `category` VARCHAR(60) NOT NULL,
  `title` VARCHAR(200) NOT NULL,
  `description` TEXT NULL,
  `performed_by` VARCHAR(160) NULL,
  `performed_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `verification_status` VARCHAR(30) NULL,
  `created_by_user_id` INT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_maint_rec_prop_type` (`property_id`, `record_type`),
  CONSTRAINT `fk_mrec_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_mrec_unit` FOREIGN KEY (`unit_id`) REFERENCES `units` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mrec_asset` FOREIGN KEY (`asset_id`) REFERENCES `property_assets` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mrec_booking` FOREIGN KEY (`booking_id`) REFERENCES `maintenance_requests` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mrec_repair` FOREIGN KEY (`repair_job_id`) REFERENCES `repair_jobs` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_mrec_creator` FOREIGN KEY (`created_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `inspection_records` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `asset_id` INT NULL,
  `title` VARCHAR(200) NOT NULL,
  `inspection_type` VARCHAR(60) NOT NULL DEFAULT 'preventive',
  `inspector_name` VARCHAR(160) NULL,
  `status` VARCHAR(30) NOT NULL DEFAULT 'scheduled',
  `scheduled_date` DATE NULL,
  `completed_date` DATE NULL,
  `next_due_date` DATE NULL,
  `findings` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_ir_property_id` (`property_id`),
  CONSTRAINT `fk_ir_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ir_asset` FOREIGN KEY (`asset_id`) REFERENCES `property_assets` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `property_documents` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `asset_id` INT NULL,
  `approval_id` INT NULL,
  `title` VARCHAR(200) NOT NULL,
  `doc_type` VARCHAR(60) NOT NULL DEFAULT 'Other',
  `filename` VARCHAR(255) NOT NULL,
  `storage_key` VARCHAR(400) NULL,
  `mime_type` VARCHAR(120) NULL,
  `size_bytes` INT NULL,
  `uploaded_by_user_id` INT NULL,
  `expires_at` DATE NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_pdoc_property_id` (`property_id`),
  CONSTRAINT `fk_pdoc_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_pdoc_asset` FOREIGN KEY (`asset_id`) REFERENCES `property_assets` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_pdoc_approval` FOREIGN KEY (`approval_id`) REFERENCES `repair_approvals` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_pdoc_uploader` FOREIGN KEY (`uploaded_by_user_id`) REFERENCES `users` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `notifications` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `user_id` INT NOT NULL,
  `title` VARCHAR(200) NOT NULL,
  `message` TEXT NOT NULL,
  `type` VARCHAR(30) NOT NULL DEFAULT 'info',
  `event_key` VARCHAR(60) NULL,
  `entity_type` VARCHAR(40) NULL,
  `entity_id` VARCHAR(64) NULL,
  `is_read` TINYINT(1) NOT NULL DEFAULT 0,
  `read_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_notifications_user_read` (`user_id`, `is_read`),
  CONSTRAINT `fk_notif_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `notification_preferences` (
  `user_id` INT NOT NULL,
  `critical_sms_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `approval_email_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `weekly_digest` TINYINT(1) NOT NULL DEFAULT 1,
  `ai_predictive_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `repair_completion_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `manager_activity_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `new_complaint_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `ai_assessment_alerts` TINYINT(1) NOT NULL DEFAULT 1,
  `technician_updates` TINYINT(1) NOT NULL DEFAULT 1,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`user_id`),
  CONSTRAINT `fk_np_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `revoked_tokens` (
  `jti` VARCHAR(64) NOT NULL,
  `user_id` INT NOT NULL,
  `revoked_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `expires_at` DATETIME NULL,
  PRIMARY KEY (`jti`),
  KEY `ix_revoked_tokens_user_id` (`user_id`),
  CONSTRAINT `fk_rt_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
