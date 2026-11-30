-- Run as the application's database role, or grant that role SELECT/INSERT on
-- equipment.audit_log and USAGE/SELECT on equipment.audit_log_id_seq afterward.
-- Example for a separate application role (replace application_role):
-- GRANT SELECT, INSERT ON equipment.audit_log TO application_role;
-- GRANT USAGE, SELECT ON SEQUENCE equipment.audit_log_id_seq TO application_role;
CREATE SCHEMA IF NOT EXISTS equipment;

CREATE TABLE IF NOT EXISTS equipment.audit_log (
    id BIGSERIAL PRIMARY KEY,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    user_id BIGINT REFERENCES equipment.users(id) ON DELETE SET NULL,
    username VARCHAR(100) NOT NULL,
    display_name VARCHAR(150) NOT NULL,
    event_type VARCHAR(50) NOT NULL,
    object_type VARCHAR(50),
    object_id TEXT,
    inventory_number TEXT,
    object_name TEXT,
    workshop_id BIGINT,
    workshop_name VARCHAR(150),
    description TEXT NOT NULL,
    old_values JSONB,
    new_values JSONB,
    result VARCHAR(20) NOT NULL DEFAULT 'success'
        CHECK (result IN ('success', 'failure', 'warning')),
    computer_name VARCHAR(255)
);

CREATE INDEX IF NOT EXISTS idx_audit_log_occurred_at
    ON equipment.audit_log (occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_log_user_time
    ON equipment.audit_log (username, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_log_event_time
    ON equipment.audit_log (event_type, occurred_at DESC);

CREATE INDEX IF NOT EXISTS idx_audit_log_machine
    ON equipment.audit_log (workshop_id, inventory_number, occurred_at DESC);
