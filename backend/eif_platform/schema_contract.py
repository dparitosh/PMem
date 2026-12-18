"""Read-only catalog verification of EIF-owned SQL structures."""
import re
from backend.postgres_migrations import MIGRATIONS_DIR

CONSTRAINTS = {
 'eif_api_credentials_actor_nonempty': ('eif_api_credentials', 'CHECK(length(actor)>0)'),
 'eif_api_credentials_digest_lengths': ('eif_api_credentials', 'CHECK(length(salt)=64 AND length(digest)=64)'),
 'eif_api_credential_events_action_valid': ('eif_api_credential_events', "CHECK(action=ANY(ARRAY['bootstrap','rotate','revoke']))"),
 'eif_api_credentials_pkey': ('eif_api_credentials','PRIMARY KEY(profile)'),
 'eif_api_credential_events_pkey': ('eif_api_credential_events','PRIMARY KEY(event_id)'),
 'eif_schema_migrations_pkey': ('eif_schema_migrations','PRIMARY KEY(version)'),
 'eif_registry_pkey': ('eif_registry','PRIMARY KEY(namespace,key)'),
 'eif_registry_value_object': ('eif_registry',"CHECK(jsonb_typeof(value)='object')"),
 'eif_runtime_state_pkey': ('eif_runtime_state','PRIMARY KEY(kind,key)'),
 'eif_runtime_state_value_object': ('eif_runtime_state',"CHECK(jsonb_typeof(value)='object')"),
 'eif_chat_messages_pkey': ('eif_chat_messages','PRIMARY KEY(message_id)'),
 'eif_metadata_assets_pkey': ('eif_metadata_assets','PRIMARY KEY(asset_id)'),
 'eif_metadata_assets_revision_check': ('eif_metadata_assets','CHECK(revision>0)'),
 'eif_metadata_assets_value_check': ('eif_metadata_assets',"CHECK(jsonb_typeof(value)='object')"),
 'eif_metadata_events_pkey': ('eif_metadata_events','PRIMARY KEY(event_id)'),
 'eif_metadata_events_value_check': ('eif_metadata_events',"CHECK(jsonb_typeof(value)='object')"),
 'eif_metadata_events_revision_positive': ('eif_metadata_events','CHECK(revision>0)'),
 'eif_metadata_events_asset_id_revision_key': ('eif_metadata_events','UNIQUE(asset_id,revision)'),
 'eif_metadata_events_asset_id_fkey': ('eif_metadata_events','FOREIGN KEY(asset_id) REFERENCES eif_metadata_assets(asset_id)'),
 'eif_metadata_outbox_pkey': ('eif_metadata_outbox','PRIMARY KEY(event_id)'),
 'eif_metadata_outbox_event_id_fkey': ('eif_metadata_outbox','FOREIGN KEY(event_id) REFERENCES eif_metadata_events(event_id)'),
 'eif_metadata_outbox_status_check': ('eif_metadata_outbox',"CHECK(status=ANY(ARRAY['pending','published']))"),
}
CONSTRAINTS.update({
 'eif_reporting_feeds_pkey':('eif_reporting_feeds','PRIMARY KEY(feed_id)'),
 'eif_reporting_resources_pkey':('eif_reporting_resources','PRIMARY KEY(feed_id,generation,resource_key)'),
 'eif_reporting_values_pkey':('eif_reporting_values','PRIMARY KEY(feed_id,generation,resource_key,property_key,ordinal)'),
 'eif_reporting_links_pkey':('eif_reporting_links','PRIMARY KEY(feed_id,generation,resource_key,predicate_key,target_key)'),
})

INDEXES = {
 'idx_eif_registry_status_recent': "ON eif_registry(namespace,(value->>'status'),updated_at DESC,key)",
 'idx_eif_job_identity': "ON eif_registry(namespace,(value->>'job_id'),(value->>'job_version')) WHERE namespace='data_job_runs'",
 'idx_eif_chat_messages': 'ON eif_chat_messages(session_id,message_id)',
 'idx_eif_rate_limits': 'ON eif_rate_limits(client_key,created_at)',
 'idx_metadata_pending': "ON eif_metadata_outbox(created_at) WHERE status='pending'",
 'idx_eif_pipeline_runnable': "ON eif_registry(updated_at,key) WHERE namespace='data_job_runs' AND (value->>'status')=ANY(ARRAY['queued','running'])",
 'idx_eif_registry_recent': 'ON eif_registry(namespace,updated_at DESC,key)',
 'idx_eif_product_published': "ON eif_registry(COALESCE(value->>'published_at','') DESC,key DESC) WHERE namespace='data_products'",
 'idx_eif_job_started': "ON eif_registry(COALESCE(value->>'started_at','') DESC,key DESC) WHERE namespace='data_job_runs'",
 'idx_eif_catalog_updated': "ON eif_registry(COALESCE(value->>'updated_at','') DESC,key DESC) WHERE namespace='catalog_products' AND right(key,7)<>':latest'",
}

def normalize(sql, schema):
    sql = sql.lower().replace('"', '').replace(schema.lower()+'.', '').replace('eif_registry.', '')
    sql = re.sub(r'else\s+null::numeric', '', sql)
    sql = sql.replace('::text[]','').replace('::text','').replace('using btree','')
    return re.sub(r'[\s();]+', '', sql)

# Columns that are optional by design (NULL allowed); every other contracted column is NOT NULL.
OPTIONAL_COLUMNS = frozenset({('eif_history_version','valid_to'),('eif_history_value_change','from_value'),('eif_reporting_feeds','approved_by'),('eif_reporting_values','numeric_value'),('eif_api_credentials','expires_at'),('eif_analytics_models','approved_by'),('eif_analytics_models','approved_at'),('eif_analytics_ods_value','numeric_value'),('eif_analytics_fact_kpi','value')})


def verify_structure(cursor, schema, columns):
    cursor.execute("SELECT table_name,column_name,is_nullable,column_default FROM information_schema.columns WHERE table_schema=%s", (schema,))
    attributes = {(table,column):(nullable,default) for table,column,nullable,default in cursor.fetchall()}
    defaults = {('eif_api_credentials','revoked'):'false', ('eif_api_credentials','updated_at'):'now()',
                ('eif_api_credential_events','created_at'):'now()',
                ('eif_schema_migrations','applied_at'):'now()', ('eif_registry','updated_at'):'now()',
                ('eif_metadata_assets','updated_at'):'now()', ('eif_metadata_events','created_at'):'now()',
                ('eif_metadata_outbox','created_at'):'now()', ('eif_metadata_outbox','status'):"'pending'::text"}
    for table, names in columns.items():
        if table == 'eif_ontology_analytics': continue
        for column in names:
            nullable, default = attributes.get((table,column), (None,None))
            if (table,column) in OPTIONAL_COLUMNS:
                if nullable != 'YES':
                    raise RuntimeError(f'Optional column must permit NULL: {table}.{column}')
                continue
            if column != 'checksum' and nullable != 'NO':
                raise RuntimeError(f'Required column must be NOT NULL: {table}.{column}')
            if (table,column) in defaults and normalize(str(default),schema) != normalize(defaults[(table,column)],schema):
                raise RuntimeError(f'Invalid column default: {table}.{column}')
    # Literal PostgreSQL format specifiers must be escaped for psycopg binding.
    cursor.execute("SELECT a.attidentity,pg_get_serial_sequence(format('%%I.%%I',n.nspname,c.relname),'event_id') FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname='eif_api_credential_events' AND a.attname='event_id'", (schema,))
    identity = cursor.fetchone()
    if not identity or identity[0] != 'a' or not identity[1]:
        raise RuntimeError('Credential events must use an owned GENERATED ALWAYS identity sequence')
    cursor.execute("SELECT pg_get_serial_sequence(%s, 'message_id')", (f'"{schema}".eif_chat_messages',))
    row = cursor.fetchone()
    default = attributes.get(('eif_chat_messages','message_id'), (None,None))[1]
    if not row or not row[0] or normalize(str(default),schema) != normalize(f"nextval('{row[0]}'::regclass)",schema):
        raise RuntimeError('eif_chat_messages.message_id must use its owned sequence')
    cursor.execute("SELECT t.relname,c.conname,pg_get_constraintdef(c.oid),c.convalidated,fn.nspname FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid JOIN pg_namespace n ON n.oid=t.relnamespace LEFT JOIN pg_class ft ON ft.oid=c.confrelid LEFT JOIN pg_namespace fn ON fn.oid=ft.relnamespace WHERE n.nspname=%s", (schema,))
    actual = {name:(table,definition,valid,foreign_schema) for table,name,definition,valid,foreign_schema in cursor.fetchall()}
    for name, (table,definition) in CONSTRAINTS.items():
        found = actual.get(name)
        if not found or found[0] != table or not found[2] or (found[3] and found[3] != schema) or normalize(found[1],schema) != normalize(definition,schema):
            raise RuntimeError(f'Invalid PostgreSQL constraint definition or validation: {name}')
    cursor.execute("SELECT ic.relname,pg_get_indexdef(i.indexrelid),i.indisvalid,i.indisready FROM pg_index i JOIN pg_class ic ON ic.oid=i.indexrelid JOIN pg_namespace n ON n.oid=ic.relnamespace WHERE n.nspname=%s", (schema,))
    indexes = {name:(definition,valid,ready) for name,definition,valid,ready in cursor.fetchall()}
    for name, suffix in INDEXES.items():
        found = indexes.get(name)
        expected = f'CREATE INDEX {name} {suffix}'
        if not found or not found[1] or not found[2] or normalize(found[0],schema) != normalize(expected,schema):
            raise RuntimeError(f'Invalid PostgreSQL index definition or validity: {name}')
    cursor.execute("SELECT c.relname,c.relkind FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s", (schema,))
    kinds = dict(cursor.fetchall())
    for table in columns:
        if kinds.get(table) != ('v' if table == 'eif_ontology_analytics' else 'r'):
            raise RuntimeError(f'Invalid PostgreSQL relation kind: {table}')
    cursor.execute("SELECT pg_get_viewdef(c.oid) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname='eif_ontology_analytics'", (schema,))
    row = cursor.fetchone()
    expected = (MIGRATIONS_DIR/'004_ontology_analytics_view.sql').read_text(encoding='utf-8').split('AS\n',1)[1]
    if not row or normalize(row[0],schema) != normalize(expected,schema):
        raise RuntimeError('Invalid eif_ontology_analytics view definition')
