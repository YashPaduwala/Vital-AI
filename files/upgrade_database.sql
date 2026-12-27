-- Run once as MySQL root, after schema.sql. Safe to run again.
USE vital_ai;

-- Allow more than one doctor.
SET @q = IF((SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'users' AND index_name = 'uq_users_single_doctor') > 0,
  'ALTER TABLE users DROP INDEX uq_users_single_doctor', 'SELECT 1');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;
SET @q = IF((SELECT COUNT(*) FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'users' AND column_name = 'doctor_slot') > 0,
  'ALTER TABLE users DROP COLUMN doctor_slot', 'SELECT 1');
PREPARE s FROM @q; EXECUTE s; DEALLOCATE PREPARE s;

-- One professional profile per doctor account.
CREATE TABLE IF NOT EXISTS doctor_profiles (
  user_id BIGINT UNSIGNED NOT NULL PRIMARY KEY,
  specialty VARCHAR(120) NOT NULL DEFAULT '',
  qualification VARCHAR(150) NOT NULL DEFAULT '',
  experience_years TINYINT UNSIGNED NULL,
  clinic VARCHAR(150) NOT NULL DEFAULT '',
  contact VARCHAR(120) NOT NULL DEFAULT '',
  about VARCHAR(600) NOT NULL DEFAULT '',
  CONSTRAINT fk_profile_user FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
);
INSERT IGNORE INTO doctor_profiles (user_id) SELECT user_id FROM users WHERE role = 'doctor';

-- Saved lab reports: many per patient.
CREATE TABLE IF NOT EXISTS lab_reports (
  report_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  patient_id VARCHAR(64) NOT NULL,
  created_by BIGINT UNSIGNED NULL,
  markers JSON NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_reports_patient (patient_id, created_at),
  CONSTRAINT fk_report_patient FOREIGN KEY (patient_id) REFERENCES patients(patient_id) ON UPDATE CASCADE ON DELETE CASCADE,
  CONSTRAINT fk_report_author FOREIGN KEY (created_by) REFERENCES users(user_id) ON DELETE SET NULL
);
