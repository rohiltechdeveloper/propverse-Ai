-- PROPVERSE AI — Migration 018: Phase 8 Complete Transaction Coordination (MySQL 8.0)
-- Additive migration ONLY. DO NOT execute against live MySQL without explicit approval.
-- Direct UPI Assistance Only (NO payment gateways, NO card processing, NO UPI PIN/OTP).
--
-- Rollback reference (reverse dependency order):
--   DROP TABLE IF EXISTS `transaction_handover_records`;
--   DROP TABLE IF EXISTS `transaction_notifications`;
--   DROP TABLE IF EXISTS `transaction_activity_logs`;
--   DROP TABLE IF EXISTS `transaction_registration_milestones`;
--   DROP TABLE IF EXISTS `transaction_payment_audit_logs`;
--   DROP TABLE IF EXISTS `transaction_payment_reminders`;
--   DROP TABLE IF EXISTS `transaction_payments`;
--   DROP TABLE IF EXISTS `transaction_payment_schedules`;
--   DROP TABLE IF EXISTS `owner_upi_configurations`;
--   DROP TABLE IF EXISTS `transaction_approvals`;
--   DROP TABLE IF EXISTS `transaction_agreements`;
--   DROP TABLE IF EXISTS `transaction_document_acknowledgements`;
--   DROP TABLE IF EXISTS `transaction_document_permissions`;
--   DROP TABLE IF EXISTS `transaction_documents`;
--   DROP TABLE IF EXISTS `transaction_workflow_states`;
--   DROP TABLE IF EXISTS `transaction_participants`;
--   DROP TABLE IF EXISTS `property_transactions`;

CREATE TABLE IF NOT EXISTS `property_transactions` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_ref` VARCHAR(64) NOT NULL,
  `property_id` INT NOT NULL,
  `listing_id` INT NULL,
  `offer_id` INT NOT NULL,
  `deal_id` INT NULL,
  `buyer_user_id` INT NOT NULL,
  `owner_id` INT NOT NULL,
  `broker_id` INT NULL,
  `handler_role` VARCHAR(20) NOT NULL DEFAULT 'owner',
  `transaction_type` VARCHAR(16) NOT NULL,
  `transaction_status` VARCHAR(40) NOT NULL DEFAULT 'awaiting_confirmation',
  `current_stage` VARCHAR(60) NOT NULL DEFAULT 'buyer_owner_confirmation',
  `agreement_status` VARCHAR(40) NOT NULL DEFAULT 'DRAFT',
  `payment_status` VARCHAR(40) NOT NULL DEFAULT 'NOT_DUE',
  `registration_status` VARCHAR(40) NOT NULL DEFAULT 'NOT_STARTED',
  `agreed_amount` DECIMAL(14, 2) NOT NULL,
  `currency` VARCHAR(10) NOT NULL DEFAULT 'INR',
  `buyer_confirmed_at` DATETIME NULL,
  `owner_confirmed_at` DATETIME NULL,
  `langgraph_thread_id` VARCHAR(160) NOT NULL,
  `outstanding_approvals_json` JSON NULL,
  `closed_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_ptx_ref` (`transaction_ref`),
  UNIQUE KEY `uq_ptx_offer_id` (`offer_id`),
  UNIQUE KEY `uq_ptx_thread_id` (`langgraph_thread_id`),
  KEY `ix_ptx_owner_status` (`owner_id`, `transaction_status`),
  KEY `ix_ptx_broker_status` (`broker_id`, `transaction_status`),
  KEY `ix_ptx_buyer_status` (`buyer_user_id`, `transaction_status`),
  KEY `ix_ptx_prop_type` (`property_id`, `transaction_type`),
  CONSTRAINT `fk_ptx_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ptx_listing` FOREIGN KEY (`listing_id`) REFERENCES `property_listings` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_ptx_offer` FOREIGN KEY (`offer_id`) REFERENCES `property_offers` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ptx_deal` FOREIGN KEY (`deal_id`) REFERENCES `deals` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_ptx_buyer` FOREIGN KEY (`buyer_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ptx_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ptx_broker` FOREIGN KEY (`broker_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_participants` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `user_id` INT NOT NULL,
  `participant_role` VARCHAR(32) NOT NULL,
  `responsibilities_json` JSON NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `assigned_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `ended_at` DATETIME NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_txp_tx_user_role` (`transaction_id`, `user_id`, `participant_role`),
  KEY `ix_txp_user` (`user_id`, `is_active`),
  CONSTRAINT `fk_txp_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_txp_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_workflow_states` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `stage_key` VARCHAR(60) NOT NULL,
  `stage_status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `responsible_role` VARCHAR(32) NOT NULL,
  `responsible_user_id` INT NULL,
  `requires_human_approval` TINYINT(1) NOT NULL DEFAULT 0,
  `approved_by_user_id` INT NULL,
  `retry_count` INT NOT NULL DEFAULT 0,
  `state_payload_json` JSON NULL,
  `started_at` DATETIME NULL,
  `completed_at` DATETIME NULL,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_tws_tx_stage` (`transaction_id`, `stage_key`),
  CONSTRAINT `fk_tws_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tws_resp_user` FOREIGN KEY (`responsible_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_tws_app_user` FOREIGN KEY (`approved_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_documents` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `uploaded_by_user_id` INT NOT NULL,
  `uploaded_by_role` VARCHAR(32) NOT NULL,
  `category` VARCHAR(60) NOT NULL DEFAULT 'general',
  `title` VARCHAR(200) NOT NULL,
  `original_filename` VARCHAR(240) NOT NULL,
  `mime_type` VARCHAR(80) NOT NULL,
  `file_size_bytes` INT NOT NULL,
  `sha256_hex` VARCHAR(64) NOT NULL,
  `storage_key` VARCHAR(300) NOT NULL,
  `version_number` INT NOT NULL DEFAULT 1,
  `review_status` VARCHAR(32) NOT NULL DEFAULT 'UPLOADED',
  `review_notes` VARCHAR(500) NULL,
  `reviewed_by_user_id` INT NULL,
  `expires_at` DATE NULL,
  `ai_category_suggestion` VARCHAR(80) NULL,
  `ai_summary` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tdoc_tx_cat` (`transaction_id`, `category`, `review_status`),
  CONSTRAINT `fk_tdoc_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tdoc_prop` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tdoc_up` FOREIGN KEY (`uploaded_by_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tdoc_rev` FOREIGN KEY (`reviewed_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_document_permissions` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `document_id` INT NOT NULL,
  `transaction_id` INT NOT NULL,
  `grantee_user_id` INT NULL,
  `grantee_role` VARCHAR(32) NOT NULL,
  `can_view` TINYINT(1) NOT NULL DEFAULT 1,
  `can_download` TINYINT(1) NOT NULL DEFAULT 1,
  `granted_by_user_id` INT NOT NULL,
  `revoked_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tdp_doc_role` (`document_id`, `grantee_role`, `grantee_user_id`),
  CONSTRAINT `fk_tdp_doc` FOREIGN KEY (`document_id`) REFERENCES `transaction_documents` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tdp_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tdp_grantee` FOREIGN KEY (`grantee_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tdp_grantor` FOREIGN KEY (`granted_by_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_document_acknowledgements` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `document_id` INT NOT NULL,
  `transaction_id` INT NOT NULL,
  `user_id` INT NOT NULL,
  `acknowledged_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `notes` VARCHAR(500) NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_tda_doc_user` (`document_id`, `user_id`),
  CONSTRAINT `fk_tda_doc` FOREIGN KEY (`document_id`) REFERENCES `transaction_documents` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tda_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tda_user` FOREIGN KEY (`user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_agreements` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `agreement_type` VARCHAR(40) NOT NULL,
  `version_number` INT NOT NULL DEFAULT 1,
  `status` VARCHAR(40) NOT NULL DEFAULT 'DRAFT',
  `title` VARCHAR(200) NOT NULL,
  `terms_summary` TEXT NULL,
  `document_id` INT NULL,
  `effective_date` DATE NULL,
  `expiration_date` DATE NULL,
  `owner_approved_at` DATETIME NULL,
  `buyer_acknowledged_at` DATETIME NULL,
  `signed_at` DATETIME NULL,
  `signature_provider_ref` VARCHAR(160) NULL,
  `created_by_user_id` INT NOT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tagr_tx_status` (`transaction_id`, `status`),
  CONSTRAINT `fk_tagr_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tagr_doc` FOREIGN KEY (`document_id`) REFERENCES `transaction_documents` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_tagr_creator` FOREIGN KEY (`created_by_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_approvals` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `approval_type` VARCHAR(60) NOT NULL,
  `entity_type` VARCHAR(40) NULL,
  `entity_id` INT NULL,
  `required_role` VARCHAR(32) NOT NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'pending',
  `decided_by_user_id` INT NULL,
  `decision_notes` VARCHAR(500) NULL,
  `decided_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tapp_tx_status` (`transaction_id`, `status`),
  CONSTRAINT `fk_tapp_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tapp_decider` FOREIGN KEY (`decided_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `owner_upi_configurations` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `owner_id` INT NOT NULL,
  `property_id` INT NULL,
  `upi_vpa` VARCHAR(120) NOT NULL,
  `payee_display_name` VARCHAR(120) NOT NULL,
  `static_qr_storage_key` VARCHAR(300) NULL,
  `payment_instructions` TEXT NULL,
  `is_active` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_upi_owner_prop` (`owner_id`, `property_id`, `is_active`),
  CONSTRAINT `fk_upi_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_upi_prop` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_payment_schedules` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `transaction_type` VARCHAR(16) NOT NULL,
  `schedule_type` VARCHAR(40) NOT NULL,
  `title` VARCHAR(200) NOT NULL,
  `expected_amount` DECIMAL(14, 2) NOT NULL,
  `currency` VARCHAR(10) NOT NULL DEFAULT 'INR',
  `due_date` DATE NOT NULL,
  `sequence_order` INT NOT NULL DEFAULT 1,
  `status` VARCHAR(32) NOT NULL DEFAULT 'NOT_DUE',
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tps_tx_due` (`transaction_id`, `due_date`, `status`),
  CONSTRAINT `fk_tps_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tps_prop` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_payments` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `schedule_id` INT NULL,
  `property_id` INT NOT NULL,
  `payer_user_id` INT NOT NULL,
  `payee_user_id` INT NOT NULL,
  `expected_amount` DECIMAL(14, 2) NOT NULL,
  `amount_received` DECIMAL(14, 2) NOT NULL DEFAULT 0.00,
  `outstanding_amount` DECIMAL(14, 2) NOT NULL,
  `currency` VARCHAR(10) NOT NULL DEFAULT 'INR',
  `payment_purpose` VARCHAR(80) NOT NULL,
  `due_date` DATE NOT NULL,
  `upi_vpa` VARCHAR(120) NULL,
  `upi_reference` VARCHAR(80) NULL,
  `upi_uri` TEXT NULL,
  `utr_number` VARCHAR(80) NULL,
  `payment_date` DATETIME NULL,
  `confirmed_by_user_id` INT NULL,
  `confirmed_at` DATETIME NULL,
  `status` VARCHAR(32) NOT NULL DEFAULT 'NOT_DUE',
  `idempotency_key` VARCHAR(160) NOT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_tpay_idem` (`idempotency_key`),
  UNIQUE KEY `uq_tpay_ref` (`upi_reference`),
  KEY `ix_tpay_tx_status_due` (`transaction_id`, `status`, `due_date`),
  CONSTRAINT `fk_tpay_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpay_sched` FOREIGN KEY (`schedule_id`) REFERENCES `transaction_payment_schedules` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_tpay_prop` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpay_payer` FOREIGN KEY (`payer_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpay_payee` FOREIGN KEY (`payee_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpay_confirmer` FOREIGN KEY (`confirmed_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_payment_reminders` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `payment_id` INT NOT NULL,
  `transaction_id` INT NOT NULL,
  `recipient_user_id` INT NOT NULL,
  `channel` VARCHAR(24) NOT NULL DEFAULT 'in_app',
  `reminder_kind` VARCHAR(32) NOT NULL DEFAULT 'BEFORE_DUE',
  `scheduled_at` DATETIME NOT NULL,
  `delivery_status` VARCHAR(24) NOT NULL DEFAULT 'pending',
  `attempt_count` INT NOT NULL DEFAULT 0,
  `max_attempts` INT NOT NULL DEFAULT 3,
  `last_attempted_at` DATETIME NULL,
  `next_retry_at` DATETIME NULL,
  `delivered_at` DATETIME NULL,
  `failure_reason` VARCHAR(500) NULL,
  `idempotency_key` VARCHAR(180) NOT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_tpr_idem` (`idempotency_key`),
  KEY `ix_tpr_due_status` (`delivery_status`, `scheduled_at`),
  CONSTRAINT `fk_tpr_pay` FOREIGN KEY (`payment_id`) REFERENCES `transaction_payments` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpr_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpr_rec` FOREIGN KEY (`recipient_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_payment_audit_logs` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `payment_id` INT NOT NULL,
  `transaction_id` INT NOT NULL,
  `action` VARCHAR(60) NOT NULL,
  `actor_user_id` INT NOT NULL,
  `actor_role` VARCHAR(32) NOT NULL,
  `amount_delta` DECIMAL(14, 2) NULL,
  `utr_number` VARCHAR(80) NULL,
  `previous_status` VARCHAR(32) NULL,
  `new_status` VARCHAR(32) NOT NULL,
  `notes` VARCHAR(500) NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tpal_pay` (`payment_id`, `created_at`),
  CONSTRAINT `fk_tpal_pay` FOREIGN KEY (`payment_id`) REFERENCES `transaction_payments` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpal_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tpal_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_registration_milestones` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `milestone_status` VARCHAR(60) NOT NULL DEFAULT 'NOT_STARTED',
  `appointment_at` DATETIME NULL,
  `evidence_document_id` INT NULL,
  `notes` TEXT NULL,
  `confirmed_by_user_id` INT NULL,
  `confirmed_at` DATETIME NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_trm_tx` (`transaction_id`),
  CONSTRAINT `fk_trm_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trm_prop` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_trm_doc` FOREIGN KEY (`evidence_document_id`) REFERENCES `transaction_documents` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_trm_conf` FOREIGN KEY (`confirmed_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_activity_logs` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `actor_user_id` INT NULL,
  `actor_role` VARCHAR(32) NOT NULL DEFAULT 'system',
  `action` VARCHAR(80) NOT NULL,
  `stage` VARCHAR(60) NULL,
  `summary` VARCHAR(500) NOT NULL,
  `metadata_json` JSON NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tal_tx_created` (`transaction_id`, `created_at`),
  CONSTRAINT `fk_tal_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tal_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_notifications` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `recipient_user_id` INT NOT NULL,
  `event_key` VARCHAR(80) NOT NULL,
  `channel` VARCHAR(24) NOT NULL DEFAULT 'in_app',
  `title` VARCHAR(200) NOT NULL,
  `delivery_status` VARCHAR(24) NOT NULL DEFAULT 'delivered',
  `notification_id` INT NULL,
  `error_message` VARCHAR(500) NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_tnotif_tx` (`transaction_id`, `event_key`),
  CONSTRAINT `fk_tnotif_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tnotif_user` FOREIGN KEY (`recipient_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_tnotif_n` FOREIGN KEY (`notification_id`) REFERENCES `notifications` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `transaction_handover_records` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `transaction_id` INT NOT NULL,
  `property_id` INT NOT NULL,
  `owner_id` INT NOT NULL,
  `buyer_tenant_user_id` INT NOT NULL,
  `property_manager_id` INT NULL,
  `occupancy_id` INT NULL,
  `onboarding_status` VARCHAR(40) NOT NULL DEFAULT 'PENDING',
  `occupancy_confirmed_at` DATETIME NULL,
  `handover_status` VARCHAR(40) NOT NULL DEFAULT 'PENDING',
  `handover_accepted_at` DATETIME NULL,
  `maintenance_activated` TINYINT(1) NOT NULL DEFAULT 0,
  `notes` TEXT NULL,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_thr_tx` (`transaction_id`),
  KEY `ix_thr_mgr` (`property_manager_id`, `handover_status`),
  CONSTRAINT `fk_thr_tx` FOREIGN KEY (`transaction_id`) REFERENCES `property_transactions` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_thr_prop` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_thr_owner` FOREIGN KEY (`owner_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_thr_tenant` FOREIGN KEY (`buyer_tenant_user_id`) REFERENCES `users` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_thr_mgr` FOREIGN KEY (`property_manager_id`) REFERENCES `users` (`id`) ON DELETE SET NULL,
  CONSTRAINT `fk_thr_occ` FOREIGN KEY (`occupancy_id`) REFERENCES `tenant_occupancies` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
