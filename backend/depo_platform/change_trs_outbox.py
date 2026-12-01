"""Atomic writer contract for native change receipts and OSLC TRS notices."""
from urllib.parse import quote
import hashlib

from backend.mesh_store import PostgresRegistry

NAMESPACE = "oslc_trs_outbox"


def retain_native_change(store,key,record,source,identifier):
    """Atomically retain any managed native state and its coalesced TRS notice."""
    change=record['change_request']
    if isinstance(store, PostgresRegistry):
        from backend.depo_platform.resource_identity import ensure
        ensure(change, source, identifier)
    notice='native-change:'+source+':'+hashlib.sha256(identifier.encode()).hexdigest()
    event={'outbox_key':notice,'delivery_id':notice+':'+str(change['revision'])+':'+change['plan_digest'],
        'status':'pending','resource_uri':'/oslc/change-control/records/'+source+'/'+quote(identifier,safe=''),
        'event_type':'Modification','title':'Release operation state updated',
        'metadata':{'source_kind':source,'storage_namespace':store.namespace,'storage_key':key,
            'identifier':identifier,'revision':change['revision'],'plan_digest':change['plan_digest'],'state':change['state']}}
    return store.put_with_related(key,record,related_namespace=NAMESPACE,related_key=notice,related_value=event)
