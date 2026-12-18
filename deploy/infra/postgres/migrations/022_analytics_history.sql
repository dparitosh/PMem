-- Ontology-driven history for analytics (additive only). An analytics profile's "history" section names the
-- dimension properties (ontology property IRIs on the dimension's class) whose changes are kept.
-- Observations: one value per entity, property and source event (deduplicated by observation key).
-- Versions (type 2 slowly changing dimension) and value changes (transaction fact) are rebuilt per entity
-- from all its observations in time order, so repeated and late events land in the right place.
CREATE TABLE eif_history_observation (
 observation_key TEXT NOT NULL,
 class_iri TEXT NOT NULL, entity_iri TEXT NOT NULL, property_iri TEXT NOT NULL,
 value TEXT NOT NULL, observed_at TIMESTAMPTZ NOT NULL,
 source TEXT NOT NULL, loaded_at TIMESTAMPTZ NOT NULL DEFAULT now(),
 PRIMARY KEY(observation_key, property_iri)
);
CREATE INDEX idx_history_observation_entity ON eif_history_observation(class_iri, entity_iri, observed_at);
CREATE TABLE eif_history_version (
 class_iri TEXT NOT NULL, entity_iri TEXT NOT NULL, version_no INTEGER NOT NULL CHECK(version_no >= 1),
 valid_from TIMESTAMPTZ NOT NULL, valid_to TIMESTAMPTZ,
 property_values JSONB NOT NULL CHECK(jsonb_typeof(property_values) = 'object'),
 PRIMARY KEY(class_iri, entity_iri, version_no),
 CHECK(valid_to IS NULL OR valid_to >= valid_from)
);
CREATE INDEX idx_history_version_asof ON eif_history_version(class_iri, valid_from, valid_to);
CREATE TABLE eif_history_value_change (
 class_iri TEXT NOT NULL, entity_iri TEXT NOT NULL, property_iri TEXT NOT NULL,
 changed_at TIMESTAMPTZ NOT NULL, from_value TEXT, to_value TEXT NOT NULL, observation_key TEXT NOT NULL,
 PRIMARY KEY(class_iri, entity_iri, property_iri, changed_at)
);
CREATE INDEX idx_history_value_change_time ON eif_history_value_change(class_iri, property_iri, changed_at);
CREATE TABLE eif_history_checkpoint (
 source TEXT PRIMARY KEY, position TEXT NOT NULL, loaded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
