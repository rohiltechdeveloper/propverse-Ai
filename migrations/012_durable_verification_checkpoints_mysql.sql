-- ============================================================================
-- PROPVERSE AI — Migration 012: Durable LangGraph Checkpoint & Run Persistence
-- ============================================================================
-- Additive MySQL 8.0 InnoDB migration storing LangGraph workflow checkpoints,
-- channel blobs, pending writes, and property verification run locks/statuses.
-- ZERO raw uploaded document bytes are ever stored inside checkpoint blobs.
-- Apply only after explicit DBA/operator approval.
-- ============================================================================

CREATE TABLE IF NOT EXISTS `lg_checkpoints` (
  `thread_id` VARCHAR(160) NOT NULL,
  `checkpoint_ns` VARCHAR(160) NOT NULL DEFAULT '',
  `checkpoint_id` VARCHAR(128) NOT NULL,
  `parent_checkpoint_id` VARCHAR(128) NULL,
  `checkpoint_type` VARCHAR(64) NOT NULL,
  `checkpoint_blob` MEDIUMBLOB NOT NULL,
  `metadata_type` VARCHAR(64) NOT NULL,
  `metadata_blob` MEDIUMBLOB NOT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`thread_id`, `checkpoint_ns`, `checkpoint_id`),
  KEY `ix_lg_cp_thread_ns_parent` (`thread_id`, `checkpoint_ns`, `parent_checkpoint_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `lg_checkpoint_blobs` (
  `thread_id` VARCHAR(160) NOT NULL,
  `checkpoint_ns` VARCHAR(160) NOT NULL DEFAULT '',
  `channel` VARCHAR(128) NOT NULL,
  `version` VARCHAR(128) NOT NULL,
  `value_type` VARCHAR(64) NOT NULL,
  `value_blob` MEDIUMBLOB NOT NULL,
  PRIMARY KEY (`thread_id`, `checkpoint_ns`, `channel`, `version`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `lg_checkpoint_writes` (
  `thread_id` VARCHAR(160) NOT NULL,
  `checkpoint_ns` VARCHAR(160) NOT NULL DEFAULT '',
  `checkpoint_id` VARCHAR(128) NOT NULL,
  `task_id` VARCHAR(128) NOT NULL,
  `write_idx` INT NOT NULL,
  `channel` VARCHAR(128) NOT NULL,
  `task_path` VARCHAR(255) NOT NULL DEFAULT '',
  `value_type` VARCHAR(64) NOT NULL,
  `value_blob` MEDIUMBLOB NOT NULL,
  PRIMARY KEY (`thread_id`, `checkpoint_ns`, `checkpoint_id`, `task_id`, `write_idx`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `property_verification_runs` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `owner_user_id` INT NULL,
  `initiated_by_user_id` INT NULL,
  `verification_id` VARCHAR(128) NOT NULL,
  `job_id` VARCHAR(128) NOT NULL,
  `thread_id` VARCHAR(160) NOT NULL,
  `verification_scenario` VARCHAR(80) NOT NULL DEFAULT 'property_ownership_verification',
  `workflow_status` VARCHAR(40) NOT NULL DEFAULT 'running',
  `selected_action` VARCHAR(64) NULL,
  `publication_decision` VARCHAR(40) NOT NULL DEFAULT 'not_evaluated',
  `publication_status` VARCHAR(40) NOT NULL DEFAULT 'unpublished',
  `risk_level` VARCHAR(32) NULL,
  `risk_score` DECIMAL(6, 2) NULL,
  `risk_summary_json` JSON NULL,
  `publication_evidence_json` JSON NULL,
  `final_report_json` JSON NULL,
  `is_resuming` TINYINT(1) NOT NULL DEFAULT 0,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_pvr_verification_id` (`verification_id`),
  UNIQUE KEY `uq_pvr_job_id` (`job_id`),
  UNIQUE KEY `uq_pvr_thread_id` (`thread_id`),
  KEY `ix_pvr_property_status` (`property_id`, `workflow_status`),
  KEY `ix_pvr_owner_user` (`owner_user_id`),
  CONSTRAINT `fk_pvr_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_pvr_owner_user` FOREIGN KEY (`owner_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_pvr_initiated_user` FOREIGN KEY (`initiated_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
