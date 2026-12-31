-- Migration 013: Unified Marketplace, Broker & User (Buyer/Tenant) Tables
-- Additive & idempotent for MySQL 8.

ALTER TABLE users
  MODIFY COLUMN role ENUM('super_admin','admin','manager','owner','tenant','agent','broker','service_provider')
  NOT NULL DEFAULT 'tenant';

CREATE TABLE IF NOT EXISTS brokers (
  user_id INT PRIMARY KEY,
  name VARCHAR(100) NOT NULL,
  email VARCHAR(150) NOT NULL UNIQUE,
  phone VARCHAR(30) NULL,
  agency_name VARCHAR(160) NULL,
  license_number VARCHAR(80) NULL,
  specialization VARCHAR(200) NULL,
  city VARCHAR(100) NULL,
  is_active TINYINT(1) NOT NULL DEFAULT 1,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  CONSTRAINT fk_brokers_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS property_listings (
  id INT AUTO_INCREMENT PRIMARY KEY,
  property_id INT NOT NULL,
  unit_id INT NULL,
  owner_id INT NOT NULL,
  purpose VARCHAR(20) NOT NULL DEFAULT 'rent',
  status VARCHAR(24) NOT NULL DEFAULT 'draft',
  title VARCHAR(200) NOT NULL,
  description TEXT NULL,
  asking_price DECIMAL(14,2) NOT NULL DEFAULT 0,
  security_terms TEXT NULL,
  currency VARCHAR(10) NOT NULL DEFAULT 'AED',
  published_at DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  INDEX ix_listing_status_purpose (status, purpose),
  INDEX ix_listing_owner_status (owner_id, status),
  CONSTRAINT fk_listings_property FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  CONSTRAINT fk_listings_unit FOREIGN KEY (unit_id) REFERENCES units(id) ON DELETE SET NULL,
  CONSTRAINT fk_listings_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS broker_assignments (
  id INT AUTO_INCREMENT PRIMARY KEY,
  property_id INT NOT NULL,
  listing_id INT NULL,
  owner_id INT NOT NULL,
  broker_id INT NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'invited',
  mandate_notes TEXT NULL,
  assigned_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  responded_at DATETIME NULL,
  ended_at DATETIME NULL,
  end_reason VARCHAR(500) NULL,
  INDEX ix_broker_asg_broker_status (broker_id, status),
  INDEX ix_broker_asg_property_status (property_id, status),
  CONSTRAINT fk_ba_property FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  CONSTRAINT fk_ba_listing FOREIGN KEY (listing_id) REFERENCES property_listings(id) ON DELETE SET NULL,
  CONSTRAINT fk_ba_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_ba_broker FOREIGN KEY (broker_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS saved_properties (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  listing_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE KEY uq_saved_user_listing (user_id, listing_id),
  CONSTRAINT fk_saved_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_saved_listing FOREIGN KEY (listing_id) REFERENCES property_listings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS property_enquiries (
  id INT AUTO_INCREMENT PRIMARY KEY,
  listing_id INT NOT NULL,
  property_id INT NOT NULL,
  owner_id INT NOT NULL,
  broker_id INT NULL,
  user_id INT NOT NULL,
  enquiry_type VARCHAR(24) NOT NULL DEFAULT 'info',
  message TEXT NOT NULL,
  preferred_date DATE NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'new',
  response_note TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  INDEX ix_enquiry_owner_status (owner_id, status),
  INDEX ix_enquiry_broker_status (broker_id, status),
  CONSTRAINT fk_enq_listing FOREIGN KEY (listing_id) REFERENCES property_listings(id) ON DELETE CASCADE,
  CONSTRAINT fk_enq_property FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  CONSTRAINT fk_enq_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_enq_broker FOREIGN KEY (broker_id) REFERENCES users(id) ON DELETE SET NULL,
  CONSTRAINT fk_enq_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS property_offers (
  id INT AUTO_INCREMENT PRIMARY KEY,
  listing_id INT NOT NULL,
  property_id INT NOT NULL,
  owner_id INT NOT NULL,
  broker_id INT NULL,
  buyer_user_id INT NOT NULL,
  offer_amount DECIMAL(14,2) NOT NULL,
  counter_amount DECIMAL(14,2) NULL,
  message TEXT NULL,
  owner_comment TEXT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'pending',
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  decided_at DATETIME NULL,
  INDEX ix_offer_owner_status (owner_id, status),
  INDEX ix_offer_buyer_status (buyer_user_id, status),
  CONSTRAINT fk_off_listing FOREIGN KEY (listing_id) REFERENCES property_listings(id) ON DELETE CASCADE,
  CONSTRAINT fk_off_property FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  CONSTRAINT fk_off_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_off_broker FOREIGN KEY (broker_id) REFERENCES users(id) ON DELETE SET NULL,
  CONSTRAINT fk_off_buyer FOREIGN KEY (buyer_user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS deals (
  id INT AUTO_INCREMENT PRIMARY KEY,
  offer_id INT NOT NULL UNIQUE,
  listing_id INT NOT NULL,
  property_id INT NOT NULL,
  owner_id INT NOT NULL,
  buyer_user_id INT NOT NULL,
  broker_id INT NULL,
  deal_type VARCHAR(20) NOT NULL DEFAULT 'rent',
  agreed_amount DECIMAL(14,2) NOT NULL,
  status VARCHAR(24) NOT NULL DEFAULT 'initiated',
  notes TEXT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  closed_at DATETIME NULL,
  INDEX ix_deal_owner_status (owner_id, status),
  INDEX ix_deal_buyer_status (buyer_user_id, status),
  CONSTRAINT fk_deal_offer FOREIGN KEY (offer_id) REFERENCES property_offers(id) ON DELETE CASCADE,
  CONSTRAINT fk_deal_listing FOREIGN KEY (listing_id) REFERENCES property_listings(id) ON DELETE CASCADE,
  CONSTRAINT fk_deal_property FOREIGN KEY (property_id) REFERENCES properties(id) ON DELETE CASCADE,
  CONSTRAINT fk_deal_owner FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_deal_buyer FOREIGN KEY (buyer_user_id) REFERENCES users(id) ON DELETE CASCADE,
  CONSTRAINT fk_deal_broker FOREIGN KEY (broker_id) REFERENCES users(id) ON DELETE SET NULL
);
