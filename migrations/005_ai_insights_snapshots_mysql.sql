-- ============================================================================
-- PROPVERSE AI — Persisted Predictive Maintenance AI Insights Snapshots
-- ============================================================================
-- Caches real advisory outputs from the teammate's Predictive Maintenance
-- LangGraph Agent (`POST /api/ai/properties/{id}/predictive-maintenance`) so
-- Owner & Manager portals load instantly without burning Groq calls per view.
-- ============================================================================

CREATE TABLE IF NOT EXISTS `ai_insights_snapshots` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `property_id` INT NOT NULL,
  `triggered_by_user_id` INT NULL,
  `history_status` VARCHAR(32) NOT NULL DEFAULT 'analyzed',
  `analyzed_record_count` INT NOT NULL DEFAULT 0,
  `excluded_cancelled_count` INT NOT NULL DEFAULT 0,
  `recommendations_json` JSON NOT NULL,
  `advisory_only` TINYINT(1) NOT NULL DEFAULT 1,
  `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_ais_property_created` (`property_id`, `created_at`),
  CONSTRAINT `fk_ais_property` FOREIGN KEY (`property_id`) REFERENCES `properties` (`id`) ON DELETE CASCADE,
  CONSTRAINT `fk_ais_user` FOREIGN KEY (`triggered_by_user_id`) REFERENCES `users` (`id`) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
