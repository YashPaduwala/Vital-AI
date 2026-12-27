-- VITAL AI: add the one-doctor constraint to an older users table.
-- BACK UP FIRST. Run the preflight query in README.md before this migration.
-- This migration does not delete or merge accounts. It will fail if duplicate
-- doctor accounts exist; resolve them manually before retrying.
-- Run only if doctor_slot and uq_users_single_doctor do not already exist.

ALTER TABLE users
  ADD COLUMN doctor_slot TINYINT
    GENERATED ALWAYS AS (CASE WHEN role = 'doctor' THEN 1 ELSE NULL END) STORED,
  ADD UNIQUE KEY uq_users_single_doctor (doctor_slot);
