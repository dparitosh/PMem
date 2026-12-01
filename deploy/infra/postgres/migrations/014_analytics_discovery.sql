-- Receipt-backed analytics inventory: versioned schema deduplication and newest run.
CREATE INDEX idx_eif_analytics_discovery
ON eif_registry ((value#>>'{output_manifest,ods_receipt,schema}'), updated_at DESC, key DESC)
WHERE namespace='data_job_runs'
  AND value->>'job_type'='xml-analytics-materialize'
  AND value->>'status'='completed'
  AND value#>>'{output_manifest,ods_receipt,status}'='completed';
