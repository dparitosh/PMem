-- Existing invalid JSON is reported by VALIDATE; no customer rows are deleted.
ALTER TABLE eif_registry ADD CONSTRAINT eif_registry_value_object CHECK (jsonb_typeof(value) = 'object') NOT VALID;
ALTER TABLE eif_registry VALIDATE CONSTRAINT eif_registry_value_object;
ALTER TABLE eif_runtime_state ADD CONSTRAINT eif_runtime_state_value_object CHECK (jsonb_typeof(value) = 'object') NOT VALID;
ALTER TABLE eif_runtime_state VALIDATE CONSTRAINT eif_runtime_state_value_object;
CREATE INDEX idx_eif_registry_recent ON eif_registry(namespace, updated_at DESC, key);
