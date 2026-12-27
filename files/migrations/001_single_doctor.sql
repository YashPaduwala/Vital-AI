-- PostgreSQL migration: add the single-doctor account constraint.
-- Back up first. This fails if more than one doctor account already exists;
-- review those accounts and patient access before retrying.

ALTER TABLE users
  ADD COLUMN IF NOT EXISTS doctor_slot SMALLINT
    GENERATED ALWAYS AS (CASE WHEN role = 'doctor' THEN 1 ELSE NULL END) STORED;

CREATE UNIQUE INDEX IF NOT EXISTS uq_users_single_doctor ON users (doctor_slot);
