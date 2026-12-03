import React from 'react';
import { useOntologies } from '../../contexts/OntologyContext';

// Registered ontology namespaces, offered as defaults. The field stays optional and accepts any URI.
function namespaceOptions(ontologies) {
  const values = new Set();
  for (const row of ontologies || []) {
    for (const value of [row.namespace, row.source_namespace, row.target_namespace]) {
      const uri = String(value || '').trim();
      if (uri) values.add(uri);
    }
  }
  return [...values].sort();
}

const STATUS_LABELS = {
  draft: 'Draft',
  in_review: 'In review',
  approved: 'Approved',
  published: 'Published',
  uploaded: 'Review required',
  deprecated: 'Deprecated',
  retired: 'Retired',
};

const LIFECYCLE_ACTIONS = {
  draft: { status: 'in_review', label: 'Submit for review' },
  in_review: { status: 'approved', label: 'Approve' },
  approved: { status: 'deprecated', label: 'Deprecate' },
  deprecated: { status: 'retired', label: 'Retire' },
};

function statusLabel(value) {
  const key = String(value || '').toLowerCase();
  return STATUS_LABELS[key] || (value || 'Unclassified');
}

function statusTone(value) {
  const key = String(value || '').toLowerCase();
  if (['approved', 'published', 'available'].includes(key)) return 'var(--ui-success, #147d72)';
  if (['deprecated', 'rejected'].includes(key)) return 'var(--ui-danger, #b54708)';
  if (key === 'retired') return 'var(--ui-muted, #52606d)';
  return 'var(--ui-warning, #8a5a00)';
}

function GovernedAssetsTable({ assets, onTransition, transitioningAssetIds }) {
  return (
    <div style={{ overflowX: 'auto' }}>
      <table className="eif-table">
        <thead><tr><th>Name / definition</th><th>Type / domain</th><th>Owner / steward</th><th>Version</th><th>Lifecycle</th><th>Action</th></tr></thead>
        <tbody>{assets.map((asset) => {
          const action = LIFECYCLE_ACTIONS[String(asset.lifecycle_status || 'draft').toLowerCase()];
          const transitioning = transitioningAssetIds.has(asset.asset_id);
          return <tr key={asset.asset_id}>
            <td><strong>{asset.name}</strong><small style={{ display: 'block', color: 'var(--ui-muted, #697586)' }}>{asset.definition || asset.asset_id}</small></td>
            <td>{asset.asset_type}<small style={{ display: 'block', color: 'var(--ui-muted, #697586)' }}>{asset.domain || 'No domain'}</small></td><td>{asset.owner || '—'} / {asset.steward || '—'}</td><td>{asset.version}</td>
            <td><span style={{ color: statusTone(asset.lifecycle_status), fontWeight: 700 }}>{statusLabel(asset.lifecycle_status)}</span></td>
            <td>{action ? <button type="button" className="eif-button eif-button--secondary" disabled={transitioning} onClick={() => onTransition(asset, action)}>{transitioning ? 'Updating...' : action.label}</button> : <span className="eif-panel__meta">No action</span>}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
  );
}

export default function RegistryAssetsSection({
  newAsset,
  setNewAsset,
  createAsset,
  createLoading,
  registryMessage,
  query,
  setQuery,
  error,
  registryLoaded,
  loading,
  visibleRegistryAssets,
  registryAssets,
  entries,
  transitionHandler,
  transitioningAssetIds,
  lastUpdated,
}) {
  const { ontologies } = useOntologies();
  return (
    <>
      <form onSubmit={createAsset} style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 8, alignItems: 'end' }}>
        <label className="eif-field"><span>Name</span><input className="eif-input" value={newAsset.name} onChange={(event) => setNewAsset({ ...newAsset, name: event.target.value })} placeholder="e.g. Part number" /></label>
        <label className="eif-field"><span>Definition</span><input className="eif-input" value={newAsset.definition} onChange={(event) => setNewAsset({ ...newAsset, definition: event.target.value })} /></label>
        <label className="eif-field"><span>Type</span><input className="eif-input" value={newAsset.asset_type} onChange={(event) => setNewAsset({ ...newAsset, asset_type: event.target.value })} /></label>
        <label className="eif-field"><span>Owner</span><input className="eif-input" value={newAsset.owner} onChange={(event) => setNewAsset({ ...newAsset, owner: event.target.value })} /></label>
        <label className="eif-field"><span>Steward</span><input className="eif-input" value={newAsset.steward} onChange={(event) => setNewAsset({ ...newAsset, steward: event.target.value })} /></label>
        <label className="eif-field"><span>Domain</span><input className="eif-input" value={newAsset.domain} onChange={(event) => setNewAsset({ ...newAsset, domain: event.target.value })} /></label>
        <label className="eif-field"><span>Ontology namespace (optional)</span><input className="eif-input" list="registry-ontology-namespaces" value={newAsset.ontology_uri || ''} onChange={(event) => setNewAsset({ ...newAsset, ontology_uri: event.target.value })} placeholder="Pick a registered namespace or leave blank" /><datalist id="registry-ontology-namespaces">{namespaceOptions(ontologies).map((uri) => <option key={uri} value={uri} />)}</datalist></label>
        <button type="submit" className="eif-button" disabled={createLoading || !newAsset.name.trim()}>{createLoading ? 'Registering...' : 'Register'}</button>
      </form>
      {registryMessage && <div className={`eif-alert eif-alert--${registryMessage.kind}`}>{registryMessage.text}</div>}
      <div style={{ display: 'flex', alignItems: 'center', gap: 8, maxWidth: 560 }}>
        <input
          className="eif-input"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search source, prefix, namespace, or status"
          aria-label="Search metadata registry"
        />
      </div>
      {error && !registryLoaded && <div className="eif-alert eif-alert--warning">Live registry unavailable: {error}</div>}
      {!loading && registryLoaded && !visibleRegistryAssets.length && <div className="eif-empty">{registryAssets.length ? 'No governed assets match this search.' : 'No governed metadata assets are registered yet.'}</div>}
      {!loading && !registryLoaded && !entries.length && <div className="eif-empty">No registry entries match this search.</div>}
      {registryLoaded ? <GovernedAssetsTable assets={visibleRegistryAssets} transitioningAssetIds={transitioningAssetIds} onTransition={transitionHandler} /> : null}
      {loading && <p role="status">Loading governed registry assets…</p>}
      {!loading && !registryLoaded && entries.length > 0 && <div className="eif-empty">The governed registry is unavailable. Ontology sources remain available from the Data Dictionary tab.</div>}
      <div className="eif-panel__meta">
        Register metadata drafts and review their lifecycle here. Lifecycle changes require the corresponding authorized access and review evidence. Use Ontology &amp; Vocabularies for OWL/RDF structure and Semantic Bridge for mappings.
        {lastUpdated && ` Last refreshed ${lastUpdated.toLocaleTimeString()}.`}
      </div>
    </>
  );
}
