import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { RefreshCw, RotateCcw, Trash2 } from 'lucide-react';
import { IxModal, IxModalContent, IxModalFooter, IxModalHeader } from '@siemens/ix-react';
import { DangerButton, SecondaryButton } from '../ui/ix';
import { API_METHODS } from '../services/apiClient';
import { useOntologies } from '../contexts/OntologyContext';
import { UI_COLORS } from '../styles/uiTokens';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';

// Status colours come from the shared IX token layer (ui/ix/tokens.css).
const colors = {
  blue: UI_COLORS.primaryText,
  border: UI_COLORS.border,
  text: UI_COLORS.textPrimary,
  muted: UI_COLORS.textSec,
  bg: UI_COLORS.bg,
  danger: 'var(--ui-status-danger)',
  dangerBg: 'var(--ui-status-danger-bg)',
  dangerBorder: 'var(--ui-status-danger)',
  ok: 'var(--ui-status-success)',
  okBg: 'var(--ui-status-success-bg)',
  neutralBg: 'var(--ui-surface-alt)',
};

const cardStyle = {
  border: `1px solid ${colors.border}`,
  borderRadius: 5,
  background: UI_COLORS.surface,
  padding: 8,
};

const buttonStyle = {
  border: `1px solid ${UI_COLORS.border}`,
  borderRadius: 5,
  background: UI_COLORS.surface,
  color: colors.text,
  fontSize: 12,
  fontWeight: 700,
  padding: '5px 8px',
  cursor: 'pointer',
  display: 'inline-flex',
  alignItems: 'center',
  gap: 5,
};

function Stat({ label, value }) {
  return (
    <div style={{ minWidth: 82, padding: '5px 7px', borderLeft: `2px solid ${colors.blue}` }}>
      <div style={{ fontSize: 12, color: colors.muted, fontWeight: 800 }}>{label}</div>
      <div style={{ fontSize: 16, color: colors.text, fontWeight: 850, lineHeight: 1.2 }}>{value ?? '-'}</div>
    </div>
  );
}

function Message({ tone, children }) {
  if (!children) return null;
  const isError = tone === 'error';
  return (
    <div
      style={{
        border: `1px solid ${isError ? colors.dangerBorder : colors.ok}`,
        background: isError ? colors.dangerBg : colors.okBg,
        color: isError ? colors.danger : colors.ok,
        borderRadius: 6,
        padding: '8px 10px',
        fontSize: 12,
        fontWeight: 600,
      }}
    >
      {children}
    </div>
  );
}

// Destructive confirmation on the shared IX modal (role="dialog"). Focus moves to
// the phrase field when one is required, otherwise to Cancel, so Enter never
// confirms by accident. Escape and the header close button resolve false.
// Shared ConfirmDialog has no input or disabled-confirm slot, so the phrase gate
// is built here from the same IX primitives.
export function ConfirmationDialog({ confirmation, onResolve }) {
  const [typed, setTyped] = useState('');
  const modalRef = useRef(null);
  const focusRef = useRef(null);
  useEffect(() => {
    setTyped('');
    if (!confirmation) return undefined;
    const modal = modalRef.current;
    const onKeyDown = (event) => {
      if (event.key === 'Escape') onResolve(false);
    };
    window.addEventListener('keydown', onKeyDown);
    Promise.resolve(modal?.showModal?.()).then(() => focusRef.current?.focus?.());
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      modal?.closeModal?.('closed');
    };
  }, [confirmation, onResolve]);
  if (!confirmation) return null;
  const phraseAccepted = !confirmation.phrase || typed === confirmation.phrase;
  return (
    <IxModal
      ref={modalRef}
      role="dialog"
      aria-labelledby="admin-confirm-title"
      aria-describedby="admin-confirm-description"
      size="480"
      closeOnBackdropClick={false}
      onDialogDismiss={() => onResolve(false)}
    >
      <IxModalHeader onCloseClick={() => onResolve(false)}>
        <span id="admin-confirm-title">{confirmation.title}</span>
      </IxModalHeader>
      <IxModalContent>
        <p id="admin-confirm-description">{confirmation.description}</p>
        {confirmation.phrase && <label style={{ display: 'grid', gap: 6, fontWeight: 700 }}>Type <code>{confirmation.phrase}</code> to continue
          <input ref={focusRef} value={typed} onChange={(event) => setTyped(event.target.value)} autoComplete="off" aria-label="Confirmation phrase" style={{ padding: 9, border: `1px solid ${colors.border}`, borderRadius: 5 }} />
        </label>}
      </IxModalContent>
      <IxModalFooter>
        <SecondaryButton ref={confirmation.phrase ? undefined : focusRef} onClick={() => onResolve(false)}>Cancel</SecondaryButton>
        <DangerButton disabled={!phraseAccepted} onClick={() => onResolve(true)}>{confirmation.confirmLabel || 'Confirm'}</DangerButton>
      </IxModalFooter>
    </IxModal>
  );
}

export default function AdminPanel({ onSchemaCleaned }) {
  const { fetchOntologies } = useOntologies();
  const [health, setHealth] = useState(null);
  const [stats, setStats] = useState(null);
  const [agentOps, setAgentOps] = useState(null);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [deleteLabel, setDeleteLabel] = useState('');
  const [deletePrefix, setDeletePrefix] = useState('');
  const [deleteProperty, setDeleteProperty] = useState('');
  const [deleteValue, setDeleteValue] = useState('');
  const [deleteBatchSize, setDeleteBatchSize] = useState(10000);
  const [deletePreview, setDeletePreview] = useState(null);
  const [confirmation, setConfirmation] = useState(null);
  const [vanillaPreview, setVanillaPreview] = useState(null);
  const vanillaBusy = useRef(false);
  const adminLoadControllerRef = useRef(null);
  const confirmationResolverRef = useRef(null);
  const resolveConfirmation = useCallback((accepted) => {
    confirmationResolverRef.current?.(accepted);
    confirmationResolverRef.current = null;
    setConfirmation(null);
  }, []);
  const requestConfirmation = useCallback((options) => new Promise((resolve) => {
    confirmationResolverRef.current?.(false);
    confirmationResolverRef.current = resolve;
    setConfirmation(options);
  }), []);

  const loadAdminState = useCallback(async () => {
    adminLoadControllerRef.current?.abort();
    const controller = new AbortController();
    adminLoadControllerRef.current = controller;
    setLoading(true);
    setError('');
    try {
      const [healthRes, statsRes, agentOpsRes] = await Promise.allSettled([
        API_METHODS.admin.health({ signal: controller.signal }),
        API_METHODS.admin.schemaStats({ signal: controller.signal }),
        API_METHODS.agentic.isConfigured()
          ? API_METHODS.agentic.observabilitySummary({ signal: controller.signal })
          : Promise.resolve({ data: null }),
      ]);
      if (controller.signal.aborted) return;
      if (healthRes.status === 'fulfilled') {
        setHealth(healthRes.value.data || null);
      } else {
        setHealth(null);
        const detail =
          healthRes.reason?.response?.data?.detail ||
          healthRes.reason?.message ||
          'Admin health unavailable.';
        setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
      }
      if (statsRes.status === 'fulfilled') {
        setStats(statsRes.value.data?.stats || null);
      } else {
        setStats(null);
        const detail =
          statsRes.reason?.response?.data?.detail ||
          statsRes.reason?.message ||
          'Unable to load knowledge graph schema stats.';
        setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
      }
      if (agentOpsRes.status === 'fulfilled') {
        setAgentOps(agentOpsRes.value.data || null);
      } else {
        setAgentOps(null);
      }
    } finally {
      if (!controller.signal.aborted) setLoading(false);
      if (adminLoadControllerRef.current === controller) adminLoadControllerRef.current = null;
    }
  }, []);

  useEffect(() => {
    loadAdminState();
    window.addEventListener('eif:credentials-changed', loadAdminState);
    window.addEventListener('eif:credentials-cleared', loadAdminState);
    return () => {
      window.removeEventListener('eif:credentials-changed', loadAdminState);
      window.removeEventListener('eif:credentials-cleared', loadAdminState);
      adminLoadControllerRef.current?.abort();
      confirmationResolverRef.current?.(false);
    };
  }, [loadAdminState]);

  const clearImportWorkflows = useCallback(async () => {
    const accepted = await requestConfirmation({
      title: 'Clear Import workflows?',
      description: 'Delete quiescent instance-import and schema-set workflows, task-owned files and PostgreSQL artifact manifests. Active or uncertain tasks block cleanup. Graph data, published ontologies and separate agent history are retained.',
      phrase: 'CLEAR IMPORT WORKFLOWS', confirmLabel: 'Clear workflows',
    });
    if (!accepted) return;
    setLoading(true); setError(''); setMessage('');
    try {
      const response = await API_METHODS.admin.clearImportWorkflows();
      if (response.data?.status !== 'success') throw new Error('Import cleanup is incomplete. Inspect service logs and retry; deletion fences prevent cleared tasks from being restored.');
      window.localStorage.removeItem('eif.import.jobs.v2');
      window.dispatchEvent(new Event('dt-schema-cleaned'));
      setMessage(`Import workflows cleared: ${response.data.deleted_count || 0}. Task snapshots, owned artifact folders and PostgreSQL manifests were removed. Graph data was retained.`);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Import cleanup failed';
      setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
    } finally { setLoading(false); }
  }, [requestConfirmation]);

  const previewVanillaReset = async () => {
    if (vanillaBusy.current) return;
    vanillaBusy.current = true;
    setLoading(true); setError(''); setVanillaPreview(null);
    try {
      const response = await API_METHODS.admin.previewVanillaReset();
      setVanillaPreview(response.data);
    } catch (err) { setError(apiErrorMessage(err, 'Reset preview unavailable')); }
    finally { vanillaBusy.current = false; setLoading(false); }
  };
  const resetVanilla = async () => {
    if (vanillaBusy.current || !vanillaPreview?.can_execute) return;
    vanillaBusy.current = true;
    try {
      const accepted = await requestConfirmation({ title: 'Reset Engineering Intelligence Fabric to vanilla state?',
        description: 'Permanently delete application graph data, application records, workflow and agent history, and retained uploads shown in the preview. Preserve credentials, configuration, embedded foundation and installation/reset logs. This cannot be undone.',
        phrase: 'RESET Engineering Intelligence Fabric TO VANILLA', confirmLabel: 'Delete application data' });
      if (!accepted) return;
      setLoading(true); setError(''); setMessage('');
      const { data } = await API_METHODS.admin.resetVanilla(vanillaPreview.preview_digest);
      if (data.status !== 'completed') throw new Error(`Reset incomplete. Receipt: ${data.run_id}. Keep maintenance isolated and inspect logs/vanilla-reset before recovery.`);
      try {
        for (const key of ['eif.import.jobs.v2', 'eif.import.ontologies.v1']) window.localStorage.removeItem(key);
        for (const key of Object.keys(window.sessionStorage)) {
          if (key.startsWith('eif:') || key.startsWith('["eif:') || key.startsWith('depo:') || key.startsWith('["depo:') || key.startsWith('bridge-') || ['eif.sessionId.v1', 'eif.sessionScope.v1'].includes(key)) window.sessionStorage.removeItem(key);
        }
      } catch { setError('Server reset completed. Browser storage could not be cleared; close this tab and reconnect after normal startup.'); }
      window.dispatchEvent(new Event('dt-schema-cleaned'));
      window.dispatchEvent(new Event('eif:ontologies-changed'));
      setMessage(`Vanilla reset completed. Receipt: ${data.run_id}. Close the maintenance host and start Engineering Intelligence Fabric normally. Credentials and embedded foundation were preserved.`);
      setVanillaPreview(null);
    } catch (err) {
      setError(apiErrorMessage(err, 'Reset outcome unavailable. Inspect logs/vanilla-reset before retrying.'));
      setVanillaPreview(null); // Never replay using an old confirmation.
    } finally { vanillaBusy.current = false; setLoading(false); }
  };

  const cleanSchema = useCallback(async () => {
    const accepted = await requestConfirmation({
      title: 'Clear the graph and import workflows?',
      description: 'This deletes graph data, indexes, constraints, uploaded ontology registry metadata and quiescent instance-import workflows with their owned files and PostgreSQL artifact manifests. Active or uncertain imports block cleanup. Governed ontology artifacts and PostgreSQL history outside import workflows remain, including saved decisions and agent runs. Run the knowledge graph bootstrap script before publishing again.',
      phrase: 'CLEAN KNOWLEDGE GRAPH',
      confirmLabel: 'Clean schema',
    });
    if (!accepted) {
      setMessage('Graph and import cleanup cancelled.');
      return;
    }

    setLoading(true);
    setMessage('');
    setError('');
    try {
      const res = await API_METHODS.admin.cleanSchema();
      const metadataCleared = res.data?.metadata_cleared ?? 0;
      const graphMessage = res.data?.message || 'knowledge graph reset completed.';
      const receipt = res.data?.cleanup_receipt;
      const progress = receipt ? ` Cleanup ${receipt.run_id}: ${Object.entries(receipt.phases || {}).map(([phase, status]) => `${phase.replaceAll('_', ' ')}: ${status}`).join('; ')}.` : '';
      setMessage(`Graph reset: ${graphMessage} Ontology metadata files cleared: ${metadataCleared}. Import workflows cleared: ${res.data?.import_cleanup?.deleted_count ?? 0}. PostgreSQL decision and agent history was retained. Restore the publication constraints before publishing again.${progress}`);
      const cleanupWarning = res.data?.status === 'partial' ? res.data?.graph_cleanup_message || res.data?.metadata_cleanup_message || res.data?.registry_reconciliation?.message || (res.data?.import_cleanup?.status === 'partial' ? 'Import workflow cleanup is incomplete. Review the cleanup receipt and use Clear Import Workflows to reconcile remaining tasks. Do not repeat the graph reset blindly.' : 'Graph reset completed, but cleanup is incomplete.') : '';
      window.localStorage.removeItem('eif.import.ontologies.v1');
      window.localStorage.removeItem('eif.import.jobs.v2');
      await fetchOntologies(true);
      window.dispatchEvent(new Event('dt-schema-cleaned'));
      window.dispatchEvent(new Event('eif:ontologies-changed'));
      if (typeof onSchemaCleaned === 'function') onSchemaCleaned();
      await loadAdminState();
      if (cleanupWarning) setError(cleanupWarning);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Schema cleanup failed.';
      const cleanupId = err?.response?.headers?.['x-eif-cleanup-id'];
      const recovery = cleanupId ? ` Cleanup receipt: ${cleanupId}. Inspect its status before any further destructive action.` : '';
      setError((typeof detail === 'string' ? detail : JSON.stringify(detail)) + recovery);
    } finally {
      setLoading(false);
    }
  }, [fetchOntologies, loadAdminState, onSchemaCleaned, requestConfirmation]);

  const resetGraphDatabase = useCallback(async () => {
    const accepted = await requestConfirmation({
      title: 'Reset the graph database?',
      description: 'This deletes knowledge graph nodes and relationships and recreates operational indexes. Uploaded ontology files remain available.',
      phrase: 'RESET GRAPH',
      confirmLabel: 'Reset graph',
    });
    if (!accepted) {
      setMessage('Graph reset cancelled.');
      return;
    }

    setLoading(true);
    setMessage('');
    setError('');
    try {
      const res = await API_METHODS.admin.resetDatabase(true);
      const resetStatus = String(res.data?.status || '').toUpperCase();
      if (!['SUCCESS', 'PARTIAL'].includes(resetStatus)) throw new Error(res.data?.message || 'Graph reset did not complete.');
      const warning = resetStatus === 'PARTIAL' ? res.data?.message || 'Graph data was reset, but registry reconciliation is incomplete.' : '';
      setMessage(`Graph reset completed. ${res.data?.message || 'knowledge graph data was cleared and indexes were recreated.'} Uploaded ontology metadata was not deleted.`);
      window.localStorage.removeItem('eif.import.ontologies.v1');
      window.localStorage.removeItem('eif.import.jobs.v2');
      window.dispatchEvent(new Event('dt-schema-cleaned'));
      window.dispatchEvent(new Event('eif:ontologies-changed'));
      if (typeof onSchemaCleaned === 'function') onSchemaCleaned();
      await loadAdminState();
      if (warning) setError(warning);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Graph reset failed.';
      setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
    } finally {
      setLoading(false);
    }
  }, [loadAdminState, onSchemaCleaned, requestConfirmation]);

  const clearCache = useCallback(async () => {
    setLoading(true);
    setMessage('');
    setError('');
    try {
      const res = await API_METHODS.admin.clearCache();
      const cleared = res.data?.cleared || {};
      const parts = [
        cleared.graph_cache ? 'graph cache' : null,
        cleared.ontology_list_cache ? 'ontology list cache' : null,
        cleared.config_cache ? 'config cache' : null,
        cleared.shared_cache_generation ? 'shared cache invalidation' : null,
      ].filter(Boolean);
      const cacheWarning = res.data?.status === 'partial' || parts.length === 0 ? res.data?.message || 'Some caches could not be cleared.' : '';
      setMessage(parts.length > 0
        ? `Cache cleanup completed: ${parts.join(', ')}. No knowledge graph data or ontology files were deleted.`
        : res.data?.message || 'Application caches cleared. No knowledge graph data or ontology files were deleted.');
      await loadAdminState();
      await fetchOntologies(true);
      window.dispatchEvent(new Event('eif:ontologies-changed'));
      if (cacheWarning) setError(cacheWarning);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Cache clear failed.';
      setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
    } finally {
      setLoading(false);
    }
  }, [loadAdminState, fetchOntologies]);

  const deleteOldXsdSchemas = useCallback(async () => {
    setLoading(true);
    setMessage('');
    setError('');
    try {
      const preview = await API_METHODS.ontology.cleanupOldXsd({
        dry_run: true,
        delete_from_neo4j: true,
      });
      const count = preview?.data?.candidate_count || 0;
      if (count === 0) {
        setMessage('No old ingested XSD schemas found to delete.');
        return;
      }

      const ok = await requestConfirmation({ title: 'Delete old XSD schemas?', description: `Delete ${count} old ingested XSD schema entries from storage and knowledge graph?`, confirmLabel: 'Delete schemas' });
      if (!ok) return;

      const result = await API_METHODS.ontology.cleanupOldXsd({
        dry_run: false,
        delete_from_neo4j: true,
        confirm: 'DELETE_OLD_XSD',
      });
      const deleted = result?.data?.deleted_count || 0;
      const deletedNodes = result?.data?.neo4j_deleted_nodes || 0;
      const cleanupWarning = result?.data?.status === 'partial' ? 'Old XSD cleanup was partial. Some catalog registrations could not be removed; inspect service logs.' : '';
      setMessage(`Ontology metadata cleanup completed. File registry entries deleted: ${deleted}. knowledge graph schema nodes deleted: ${deletedNodes}. Business instance data outside those old XSD schemas was not targeted.`);
      window.localStorage.removeItem('eif.import.ontologies.v1');
      window.dispatchEvent(new Event('eif:ontologies-changed'));
      await fetchOntologies(true);
      await loadAdminState();
      if (cleanupWarning) setError(cleanupWarning);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Old XSD cleanup failed.';
      setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
    } finally {
      setLoading(false);
    }
  }, [fetchOntologies, loadAdminState, requestConfirmation]);
  const buildDeleteScope = useCallback(() => {
    const label = deleteLabel.trim();
    const prefix = deletePrefix.trim();
    const property = deleteProperty.trim();
    const value = deleteValue;
    const batchSize = Number(deleteBatchSize) || 10000;

    if (!label && !prefix) {
      return { error: 'Enter a knowledge graph label or ontology prefix.' };
    }
    if (label && prefix) {
      return { error: 'Use either label or prefix, not both.' };
    }
    if ((property && value === '') || (!property && value !== '')) {
      return { error: 'Enter both property and value, or leave both empty.' };
    }

    const target = prefix
      ? property
        ? `prefix ${prefix} where ${property} = "${value}"`
        : `prefix ${prefix}`
      : property
        ? `label ${label} where ${property} = "${value}"`
        : `label ${label}`;

    const request = {
      label,
      prefix,
      property,
      value,
      batchSize,
    };

    return {
      request,
      scopeKey: JSON.stringify(request),
      target,
      batchSize,
    };
  }, [deleteBatchSize, deleteLabel, deletePrefix, deleteProperty, deleteValue]);


  const deleteDataByLabel = useCallback(async () => {
    const scope = buildDeleteScope();
    if (scope.error) {
      setError(scope.error);
      return;
    }

    if (!deletePreview || deletePreview.scopeKey !== scope.scopeKey) {
      setError('Preview this exact cleanup scope before deleting. Change in label, prefix, property, value, or batch size requires a new preview.');
      return;
    }

    const ok = await requestConfirmation({ title: 'Delete matched graph data?', description: `Delete ${deletePreview.matched} matched node(s) for ${scope.target} in batches of ${scope.batchSize}? This cannot be undone.`, confirmLabel: 'Delete nodes' });
    if (!ok) return;

    setLoading(true);
    setMessage('');
    setError('');
    try {
      const result = await API_METHODS.admin.deleteData(scope.request);
      const deleted = result?.data?.deleted_nodes ?? 0;
      const matched = result?.data?.matched_before ?? deleted;
      setMessage(`Scoped graph cleanup completed. Deleted ${deleted} of ${matched} matched ${scope.target} node(s) using batched transactions. Ontology files and registry metadata were not deleted.`);
      setDeletePreview(null);
      window.dispatchEvent(new Event('eif:ontologies-changed'));
      await loadAdminState();
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Batched delete failed.';
      setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
    } finally {
      setLoading(false);
    }
  }, [buildDeleteScope, deletePreview, loadAdminState, requestConfirmation]);

  const previewDeleteData = useCallback(async () => {
    const scope = buildDeleteScope();
    if (scope.error) {
      setError(scope.error);
      return;
    }

    setLoading(true);
    setMessage('');
    setError('');
    try {
      const result = await API_METHODS.admin.deleteData({
        ...scope.request,
        dryRun: true,
      });
      const matched = result?.data?.matched_nodes ?? 0;
      setDeletePreview({ matched, target: scope.target, batchSize: scope.batchSize, scopeKey: scope.scopeKey });
      setMessage(`Preview matched ${matched} node(s) for ${scope.target}. No data was deleted. Review this exact scope before deleting.`);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.message || 'Delete preview failed.';
      setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
    } finally {
      setLoading(false);
    }
  }, [buildDeleteScope]);

  useEffect(() => {
    setDeletePreview(null);
  }, [deleteLabel, deletePrefix, deleteProperty, deleteValue, deleteBatchSize]);

  const statusText = useMemo(() => {
    if (loading) return 'Refreshing';
    if (error) return 'Needs attention';
    if (health?.status) return 'Online';
    return 'Ready';
  }, [error, health, loading]);

  const maintenanceConnected = Boolean(getCredentialProfile('ADMIN_API_KEY'));
  const ingestionConnected = Boolean(getCredentialProfile('INGESTION_WRITE_TOKEN'));

  return (
    <div style={{ height: '100%', overflow: 'auto', background: 'var(--ui-surface)', color: 'var(--ui-text)', padding: 10 }}>
      <ConfirmationDialog confirmation={confirmation} onResolve={resolveConfirmation} />
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 8 }}>
          <span>{maintenanceConnected ? 'Admin maintenance access configured' : 'Cleanup is disabled. In API access, connect registered services with Enable Admin maintenance checked.'}</span>
          <a href="#/admin" onClick={() => { try { sessionStorage.setItem('eif:admin-tab', 'access'); } catch {} window.dispatchEvent(new CustomEvent('eif:admin-section', { detail: 'access' })); }}>Manage maintenance access in Service credentials</a>
          <button type="button" onClick={loadAdminState} disabled={loading} style={buttonStyle}>
            <RefreshCw size={11} />
            Refresh
          </button>
        </div>

        <Message tone="success">{message}</Message>
        <Message tone="error">{error}</Message>

        <div style={{ display: 'grid', gridTemplateColumns: '1fr', gap: 10 }}>
          <section style={cardStyle}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
              <div style={{ fontSize: 12, fontWeight: 850, color: colors.text }}>Service Health</div>
              <div style={{ fontSize: 13, fontWeight: 850, color: error ? colors.danger : colors.ok }}>
                {statusText}
              </div>
            </div>
            {health?.message && (
              <div style={{ fontSize: 12, color: colors.muted, marginTop: 3 }}>{health.message}</div>
            )}
          </section>

          <section style={cardStyle}>
            <div style={{ fontSize: 12, fontWeight: 850, color: colors.text, marginBottom: 6 }}>
              Knowledge graph schema
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(82px, 1fr))', gap: 4 }}>
              <Stat label="Nodes" value={stats?.total_nodes} />
              <Stat label="Rels" value={stats?.total_relationships} />
              <Stat label="Indexes" value={stats?.indexes_count} />
              <Stat label="Constraints" value={stats?.constraints_count} />
            </div>
          </section>

          <section style={cardStyle} aria-label="Agent operations telemetry">
            <div style={{ fontSize: 12, fontWeight: 850, color: colors.text, marginBottom: 6 }}>
              Agent Operations — Retained history
            </div>
            <div style={{ fontSize: 12, color: colors.muted, marginBottom: 8 }}>
              PostgreSQL retains agent run and tool history after cache, schema and graph cleanup.
              These totals cover the latest {agentOps?.window_limit || 500} recorded runs, not the current knowledge graph.
              Historical failures do not by themselves indicate a current service outage.
            </div>
            {agentOps ? (
              <details><summary>View historical execution statistics — includes earlier deployments</summary>
              <p>These statistics are not a health assessment of the current release. Deployment-specific rates are unavailable in this history.</p>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(82px, 1fr))', gap: 4 }}>
                <Stat label="Runs" value={agentOps.runs} />
                <Stat label="Running" value={agentOps.running} />
                <Stat label="Failures" value={agentOps.failed} />
                <Stat label="Historical failed-run rate" value={`${((agentOps.failure_rate || 0) * 100).toFixed(1)}%`} />
                <Stat label="Avg latency" value={`${Math.round(agentOps.average_duration_ms || 0)} ms`} />
                <Stat label="Tool calls" value={agentOps.tool_calls} />
                <Stat label="Tool failures" value={agentOps.tool_failures} />
                <Stat label="Evidence" value={agentOps.evidence_total} />
              </div>
              </details>
            ) : (
              <div style={{ fontSize: 12, color: colors.muted }}>
                Configure the Agentic service to display durable run and tool telemetry.
              </div>
            )}
          </section>
        </div>

        <section style={cardStyle}>
          <div style={{ fontSize: 12, fontWeight: 850, color: colors.text, marginBottom: 3 }}>
            Targeted Graph Cleanup
          </div>
          <div style={{ fontSize: 12, color: colors.muted, lineHeight: 1.4, marginBottom: 8 }}>
            Preview and delete a scoped set of knowledge graph nodes. This does not delete uploaded ontology files or registry metadata.
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))', gap: 6, marginBottom: 8 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 12, fontWeight: 800, color: colors.muted }}>
              Label
              <input
                value={deleteLabel}
                onChange={(event) => setDeleteLabel(event.target.value)}
                placeholder="PRODUCT"
                style={{ border: `1px solid ${colors.border}`, borderRadius: 4, padding: '5px 6px', fontSize: 12 }}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 12, fontWeight: 800, color: colors.muted }}>
              Prefix
              <input
                value={deletePrefix}
                onChange={(event) => setDeletePrefix(event.target.value)}
                placeholder="ap239domain"
                style={{ border: `1px solid ${colors.border}`, borderRadius: 4, padding: '5px 6px', fontSize: 12 }}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 12, fontWeight: 800, color: colors.muted }}>
              Property
              <input
                value={deleteProperty}
                onChange={(event) => setDeleteProperty(event.target.value)}
                placeholder="import_id"
                style={{ border: `1px solid ${colors.border}`, borderRadius: 4, padding: '5px 6px', fontSize: 12 }}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 12, fontWeight: 800, color: colors.muted }}>
              Value
              <input
                value={deleteValue}
                onChange={(event) => setDeleteValue(event.target.value)}
                placeholder="required when property is set"
                style={{ border: `1px solid ${colors.border}`, borderRadius: 4, padding: '5px 6px', fontSize: 12 }}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 3, fontSize: 12, fontWeight: 800, color: colors.muted }}>
              Batch size
              <input
                type="number"
                min="100"
                max="50000"
                step="100"
                value={deleteBatchSize}
                onChange={(event) => setDeleteBatchSize(event.target.value)}
                style={{ border: `1px solid ${colors.border}`, borderRadius: 4, padding: '5px 6px', fontSize: 12 }}
              />
            </label>
          </div>
          {deletePreview && (
            <div style={{ fontSize: 12, color: colors.muted, margin: '0 0 8px 0', fontWeight: 700 }}>
              Preview: {deletePreview.matched} node(s) match {deletePreview.target}. Batch size {deletePreview.batchSize}.
            </div>
          )}
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button
              type="button"
              onClick={previewDeleteData}
              disabled={loading || !maintenanceConnected || (!deleteLabel.trim() && !deletePrefix.trim())}
              style={buttonStyle}
            >
              <RefreshCw size={10} />
              Preview Scope
            </button>
            <button
              type="button"
              onClick={deleteDataByLabel}
              disabled={loading || !maintenanceConnected || (!deleteLabel.trim() && !deletePrefix.trim()) || !deletePreview}
              style={{ ...buttonStyle, borderColor: colors.dangerBorder, color: colors.danger }}
            >
              <Trash2 size={10} />
              Delete Scoped Nodes
            </button>
          </div>
        </section>

        <section style={cardStyle}>
          <div style={{ fontSize: 12, fontWeight: 850, color: colors.text, marginBottom: 3 }}>
            Cache and Ontology Metadata Maintenance
          </div>
          <div style={{ fontSize: 12, color: colors.muted, lineHeight: 1.4, marginBottom: 8 }}>
            These actions are operational maintenance. Cache cleanup is non-destructive. Old XSD cleanup targets stale ontology registry entries and their matching schema nodes only.
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button type="button" onClick={clearCache} disabled={loading || !maintenanceConnected} style={buttonStyle}>
              <RotateCcw size={10} />
              Clear Cache
            </button>
            <button type="button" onClick={deleteOldXsdSchemas} disabled={loading || !ingestionConnected} style={buttonStyle}>
              <Trash2 size={10} />
              Delete Old XSD Schemas
            </button>
          </div>
          {!ingestionConnected && <p>Old XSD cleanup requires ingestion write access. Connect workflow scopes in API access.</p>}
        </section>

        <section style={{ ...cardStyle, borderColor: colors.dangerBorder, background: colors.dangerBg }}>
          <div style={{ fontSize: 12, fontWeight: 850, color: colors.danger, marginBottom: 3 }}>
            Destructive Reset Actions
          </div>
          <div style={{ fontSize: 12, color: colors.danger, lineHeight: 1.4, marginBottom: 8 }}>
            Use these actions for graph or import maintenance. To clear saved decisions, conversations, and agent history, use Reset EIF to vanilla state below.
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button type="button" onClick={resetGraphDatabase} disabled={loading || !maintenanceConnected} style={{ ...buttonStyle, borderColor: colors.dangerBorder, color: colors.danger }}>
              <Trash2 size={10} />
              Reset Graph Only
            </button>
            <button type="button" onClick={clearImportWorkflows} disabled={loading || !maintenanceConnected} style={{ ...buttonStyle, borderColor: colors.dangerBorder, color: colors.danger }}>
              <Trash2 size={10} /> Clear Import Workflows
            </button>
            <button type="button" onClick={cleanSchema} disabled={loading || !maintenanceConnected} style={{ ...buttonStyle, borderColor: colors.dangerBorder, color: colors.danger }}>
              <Trash2 size={10} />
              Clear Graph and Import Workflows
            </button>
          </div>
        </section>

        <section aria-labelledby="admin-danger-zone" style={{ ...cardStyle, borderColor: colors.dangerBorder, background: colors.dangerBg }}>
          <div id="admin-danger-zone" style={{ fontSize: 12, fontWeight: 850, color: colors.danger, marginBottom: 3 }}>
            Danger zone
          </div>
          <div style={{ fontSize: 12, color: colors.danger, lineHeight: 1.4, marginBottom: 8 }}>
            Use Reset EIF to vanilla state for a clean test. It clears the active graph and retained PostgreSQL application history, including saved decisions, conversations, agent runs, ODS, and analytics. Credentials and the embedded foundation are preserved.
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            <button type="button" onClick={previewVanillaReset} disabled={loading || !maintenanceConnected} style={buttonStyle}>
              Preview vanilla reset
            </button>
          </div>
          {vanillaPreview && <section aria-label="Vanilla reset preview" style={{ marginTop: 12 }}>
            <h3>Reset Engineering Intelligence Fabric to vanilla state</h3>
            <p>Deletes application graph data, workflow and agent history, application records and retained uploads. Credentials and the embedded foundation remain.</p>
            <table><thead><tr><th>Storage</th><th>Records or files to delete</th></tr></thead><tbody>
              {Object.entries({ ...vanillaPreview.registry_records, ...vanillaPreview.table_rows, ...vanillaPreview.retained_files }).map(([name, count]) => <tr key={name}><td>{name}</td><td>{count}</td></tr>)}
            </tbody></table>
            {!vanillaPreview.can_execute && <p role="status">{vanillaPreview.maintenance_instruction}</p>}
            <DangerButton onClick={resetVanilla} disabled={loading || !maintenanceConnected || !vanillaPreview.can_execute}>Reset Engineering Intelligence Fabric to vanilla state</DangerButton>
          </section>}
        </section>
      </div>
    </div>
  );
}
