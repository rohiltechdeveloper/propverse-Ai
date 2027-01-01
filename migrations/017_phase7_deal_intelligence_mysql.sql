-- PROPVERSE AI — Migration 017: Phase 7 Deal Intelligence Persistence (MySQL 8.0)
-- Additive migration ONLY. DO NOT execute against live MySQL without explicit approval.
--
-- Rollback reference:
--   DROP TABLE IF EXISTS `deal_negotiation_insights`;
--   DROP TABLE IF EXISTS `deal_offer_comparisons`;
--   DROP TABLE IF EXISTS `deal_offer_analyses`;

CREATE TABLE IF NOT EXISTS `deal_offer_analyses` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `offer_id` INT NOT NULL,
  `analysis_version` INT NOT NULL DEFAULT 1,
  `source_fingerprint` VARCHAR(64) NOT NULL,
  `transaction_type` VARCHAR(16) NOT NULL,
  `handler_role` VARCHAR(20) NOT NULL DEFAULT 'owner',
  `actor_user_id` INT NULL,
  `completeness_score` DECIMAL(5, 2) NOT NULL DEFAULT 0.00,
  `confidence` VARCHAR(16) NOT NULL DEFAULT 'MEDIUM',
  `human_review_required` TINYINT(1) NOT NULL DEFAULT 1,
  `result_json` JSON NOT NULL,
  `model_metadata_json` JSON NULL,
  `is_stale` TINYINT(1) NOT NULL DEFAULT 0,
  `generated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uq_doa_offer_fp_ver` (`offer_id`, `source_fingerprint`, `analysis_version`),
  KEY `ix_doa_prop_offer` (`property_id`, `offer_id`),
  CONSTRAINT `fk_doa_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_doa_offer` FOREIGN KEY (`offer_id`) REFERENCES `property_offers` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_doa_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `deal_offer_comparisons` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `comparison_version` INT NOT NULL DEFAULT 1,
  `source_fingerprint` VARCHAR(64) NOT NULL,
  `offer_ids_json` JSON NOT NULL,
  `offer_count` INT NOT NULL DEFAULT 0,
  `handler_role` VARCHAR(20) NOT NULL DEFAULT 'owner',
  `actor_user_id` INT NULL,
  `result_json` JSON NOT NULL,
  `model_metadata_json` JSON NULL,
  `generated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_doc_prop_fp` (`property_id`, `source_fingerprint`),
  CONSTRAINT `fk_doc_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_doc_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `deal_negotiation_insights` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `offer_id` INT NOT NULL,
  `insight_version` INT NOT NULL DEFAULT 1,
  `source_fingerprint` VARCHAR(64) NOT NULL,
  `handler_role` VARCHAR(20) NOT NULL DEFAULT 'owner',
  `actor_user_id` INT NULL,
  `result_json` JSON NOT NULL,
  `model_metadata_json` JSON NULL,
  `generated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_dni_prop_offer` (`property_id`, `offer_id`),
  CONSTRAINT `fk_dni_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_dni_offer` FOREIGN KEY (`offer_id`) REFERENCES `property_offers` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_dni_actor` FOREIGN KEY (`actor_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
