-- Profile-driven analytics (additive only). A vertical/industry profile declares its dimensions
-- as ontology classes mapped to OSLC resource types, its relationships as ontology object
-- properties and its measures as datatype properties with data-dictionary units. These tables
-- hold profile marts; the fixed product/part/requirement/process tables remain for legacy models.
-- KPIs and atomic ODS values reuse eif_analytics_fact_kpi and eif_analytics_ods_value.
CREATE TABLE eif_analytics_profile_dim (
 mart_id TEXT NOT NULL REFERENCES eif_analytics_marts(mart_id) ON DELETE CASCADE,
 role TEXT NOT NULL CHECK(role ~ '^[a-z][a-z0-9_]{0,62}$'),
 entity_iri TEXT NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL, namespace_uri TEXT NOT NULL,
 class_iri TEXT NOT NULL, oslc_resource_type TEXT NOT NULL CHECK(oslc_resource_type LIKE 'http://open-services.net/ns/%'),
 PRIMARY KEY(mart_id,role,entity_iri)
);
CREATE INDEX idx_analytics_profile_dim_oslc ON eif_analytics_profile_dim(mart_id,oslc_resource_type);
CREATE TABLE eif_analytics_profile_link (
 mart_id TEXT NOT NULL, source_role TEXT NOT NULL, source_iri TEXT NOT NULL, relation TEXT NOT NULL,
 relation_name TEXT NOT NULL, target_role TEXT NOT NULL, target_iri TEXT NOT NULL,
 PRIMARY KEY(mart_id,source_role,source_iri,relation,target_role,target_iri),
 FOREIGN KEY(mart_id,source_role,source_iri) REFERENCES eif_analytics_profile_dim(mart_id,role,entity_iri) ON DELETE CASCADE,
 FOREIGN KEY(mart_id,target_role,target_iri) REFERENCES eif_analytics_profile_dim(mart_id,role,entity_iri) ON DELETE CASCADE
);
CREATE INDEX idx_analytics_profile_link_target ON eif_analytics_profile_link(mart_id,target_role,target_iri);
CREATE TABLE eif_analytics_profile_measure (
 mart_id TEXT NOT NULL, role TEXT NOT NULL, entity_iri TEXT NOT NULL,
 measure TEXT NOT NULL, value NUMERIC NOT NULL, unit TEXT NOT NULL, dictionary_term TEXT NOT NULL,
 PRIMARY KEY(mart_id,role,entity_iri,measure),
 FOREIGN KEY(mart_id,role,entity_iri) REFERENCES eif_analytics_profile_dim(mart_id,role,entity_iri) ON DELETE CASCADE
);
