-- Migration 019: Property Images (4-5 photos) & House Room Breakdown (Sale/Rent)
-- Additive & idempotent for MySQL 8.

ALTER TABLE property_details
  ADD COLUMN bedrooms INT NULL AFTER cooling_system,
  ADD COLUMN bathrooms INT NULL AFTER bedrooms,
  ADD COLUMN kitchens INT NULL AFTER bathrooms,
  ADD COLUMN living_rooms INT NULL AFTER kitchens;

CREATE TABLE IF NOT EXISTS property_images (
  id INT AUTO_INCREMENT PRIMARY KEY,
  property_id INT NOT NULL,
  uploaded_by_user_id INT NULL,
  filename VARCHAR(255) NOT NULL,
  storage_key VARCHAR(500) NOT NULL,
  mime_type VARCHAR(64) NOT NULL DEFAULT 'image/jpeg',
  size_bytes INT NOT NULL DEFAULT 0,
  sort_order INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX ix_property_images_property (property_id),
  CONSTRAINT fk_prop_img_property FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  CONSTRAINT fk_prop_img_user FOREIGN KEY (uploaded_by_user_id) REFERENCES users(id) ON DELETE SET NULL
);
