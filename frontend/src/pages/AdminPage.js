import useRouteView from '../app/useRouteView';
import CredentialSettings from '../Components/CredentialSettings';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import AgentControlPanel from '../Components/AgentControlPanel';
import AgentCheckPanel from '../Components/AgentCheckPanel';
import DataFlowAgentContext from '../Components/DataFlowAgentContext';
import AgentProposalPanel from '../Components/AgentProposalPanel';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Bot } from 'lucide-react';
import AdminPanel from '../Components/AdminPanel';
import { API_METHODS } from '../services/apiClient';
import agenticAPI from '../services/agenticApi';
import KpiStrip from '../widgets/KpiStrip';
import RegistryWidget from '../widgets/RegistryWidget';
import { widgetCardStyle, widgetColors } from '../widgets/widgetStyles';
import ServiceIntegrationPanel from '../Components/ServiceIntegrationPanel';
import { IxTabsBar } from '../ui/ix';
import RestSourcesPanel from '../Components/RestSourcesPanel';
import IngestorCapabilities from '../Components/IngestorCapabilities';
import '../Components/DataSources.css';
import ConnectorSourcesPanel from '../Components/ConnectorSourcesPanel';
import OslcSourcesPanel from '../Components/OslcSourcesPanel';
import NumberingSchemes from '../Components/NumberingSchemes';

const adminTabs = [{id:'overview',label:'Overview'}, {id:'access',label:'API access'}, {id:'sources',label:'Data sources'}, {id:'agents',label:'Agents & workflows'}, {id:'services',label:'Services & catalogs'}, {id:'numbering',label:'Numbering'}, {id:'maintenance',label:'Maintenance'}];

// One-line description shown under the tab strip for each admin section.
const ADMIN_VIEWS=adminTabs.map(tab=>tab.id);
// Agents & workflows is split so one short view shows at a time instead of one long scrolling page.
const agentViews=[{id:'check',label:'Health check'},{id:'ask',label:'Ask an agent'},{id:'runs',label:'Workflow runs'},{id:'registry',label:'Agent registry'}];
const TAB_DESCRIPTIONS = {
  overview: 'Service health and operational summary.',
  access: 'Connect registered credentials, verify stored access, or reconnect an expired session.',
  sources: 'Register REST sources, preview records and submit approved acquisition jobs.',
  agents: 'Review agent recommendations and monitor workflow execution.',
  services: 'Browse service, data-source, configuration and API catalogs.',
  numbering: 'Business numbering for workflows, sources, files and changes.',
  maintenance: 'Controlled cleanup and current knowledge graph schema status.',
};

const routeColumns = [
  { field: 'method', width: 100 },
  { field: 'path', flex: 2 },
  { field: 'tag', flex: 1 },
  { field: 'service_group', flex: 1 },
  { field: 'frontend_mapped', headerName: 'Frontend Mapped', width: 150 },
];

const serviceColumns = [
  { field: 'id', width: 170 },
  { field: 'name', flex: 1.5, minWidth: 210 },
  { field: 'type', width: 150 },
  { field: 'status', width: 120 },
  { field: 'owner', width: 170 },
  { field: 'endpoint', flex: 1.4, minWidth: 190 },
  { field: 'health_endpoint', headerName: 'Health Endpoint', flex: 1, minWidth: 160 },
  { field: 'config_source', headerName: 'Config Source', flex: 1, minWidth: 160 },
  { field: 'route_count', headerName: 'Routes', width: 105 },
  { field: 'frontend_mapped_count', headerName: 'Mapped', width: 110 },
  { field: 'model', width: 150 },
];

const dataSourceColumns = [
  { field: 'id', width: 120 },
  { field: 'name', flex: 1.2, minWidth: 210 },
  { field: 'type', width: 150 },
  { field: 'status', width: 120 },
  { field: 'uri_masked', headerName: 'URI', flex: 1.2, minWidth: 180 },
  { field: 'active_database', headerName: 'Active DB', width: 130 },
  { field: 'configured_database', headerName: 'Configured DB', width: 140 },
  { field: 'configured_database_source', headerName: 'Config Source', flex: 1, minWidth: 170 },
  { field: 'database_status', headerName: 'DB Status', width: 125 },
  { field: 'deployment_type', headerName: 'Deployment', width: 130 },
  { field: 'encrypted', width: 110 },
  { field: 'query_timeout', headerName: 'Timeout', width: 110 },
  { field: 'message', flex: 1.6, minWidth: 220 },
  { field: 'mutable', width: 100 },
];

const configColumns = [
  { field: 'component', width: 120 },
  { field: 'key', width: 170 },
  { field: 'configured_value', headerName: 'Configured Value', flex: 1.3, minWidth: 180 },
  { field: 'active_value', headerName: 'Active Value', flex: 1.2, minWidth: 170 },
  { field: 'source', flex: 1.1, minWidth: 170 },
  { field: 'status', width: 120 },
  { field: 'mutable', width: 100 },
];

const packageColumns = [
  { field: 'name', flex: 1.4 },
  { field: 'category', flex: 1 },
  { field: 'used', width: 110 },
  { field: 'recommendation', flex: 1 },
];

export default function AdminPage({ onSchemaCleaned }) {
  const [agentSource,setAgentSource]=useState(()=>new URLSearchParams(window.location.hash.split('?')[1]||'').get('source'));
  useEffect(()=>{const update=()=>setAgentSource(new URLSearchParams(window.location.hash.split('?')[1]||'').get('source'));window.addEventListener('hashchange',update);window.addEventListener('popstate',update);return()=>{window.removeEventListener('hashchange',update);window.removeEventListener('popstate',update);};},[]);
  const sourceIsDataFlow=agentSource==='data-flow';
  const [section, setSection] = useRouteView(ADMIN_VIEWS,'overview',undefined,'#/admin');
  const [agentView, setAgentView] = useState(()=>{try{return sessionStorage.getItem('eif:admin-agent-view')||'check';}catch{return 'check';}});
  useEffect(()=>{try{sessionStorage.setItem('eif:admin-agent-view',agentView);}catch{}},[agentView]);
  const legacySection = useRef((()=>{try{return sessionStorage.getItem('eif:admin-tab');}catch{return null;}})());
  useEffect(() => {
    // Honor the old header's one-shot access-tab handoff, then make URL history authoritative.
    if (!new URLSearchParams(window.location.hash.split('?')[1]||'').has('view') && ADMIN_VIEWS.includes(legacySection.current)) setSection(legacySection.current);
  }, []);
  useEffect(() => {
    const select = event => { if (adminTabs.some(tab => tab.id === event.detail)) setSection(event.detail); };
    window.addEventListener('eif:admin-section', select);
    return () => window.removeEventListener('eif:admin-section', select);
  }, [setSection]);
  useEffect(() => { try { sessionStorage.setItem('eif:admin-tab', section); } catch {} }, [section]);
  const agenticEnabled = agenticAPI.isEnabled();
  const agenticConfigured = agenticAPI.isConfigured();
  const [registry, setRegistry] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [agenticCatalog, setAgenticCatalog] = useState(null);
  const [agenticLoading, setAgenticLoading] = useState(false);
  const [agenticError, setAgenticError] = useState('');
  const [openApiCatalog, setOpenApiCatalog] = useState(null);
  const [openApiLoading, setOpenApiLoading] = useState(false);
  const registryControllerRef = useRef(null);
  const agenticControllerRef = useRef(null);

  const loadRegistry = useCallback(async () => {
    registryControllerRef.current?.abort();
    const controller = new AbortController();
    registryControllerRef.current = controller;
    setLoading(true);
    setError('');
    try {
      const response = await API_METHODS.admin.registry({ signal: controller.signal });
      if (controller.signal.aborted) return;
      setRegistry(response.data);
    } catch (err) {
      if (controller.signal.aborted) return;
      setRegistry(null);
      setError(apiErrorMessage(err, 'Admin registry is unavailable.'));
    } finally {
      if (!controller.signal.aborted) setLoading(false);
      if (registryControllerRef.current === controller) registryControllerRef.current = null;
    }
  }, []);

  useEffect(() => {
    loadRegistry();
    return () => registryControllerRef.current?.abort();
  }, [loadRegistry]);

  const loadAgenticCatalog = useCallback(async () => {
    agenticControllerRef.current?.abort();
    if (!agenticEnabled) {
      setAgenticCatalog(null);
      setAgenticError('');
      return;
    }
    if (!agenticConfigured) {
      setAgenticCatalog(null);
      setAgenticError('Agentic components are enabled, but REACT_APP_AGENTIC_SERVICE_URL is not configured.');
      return;
    }
    const controller = new AbortController();
    agenticControllerRef.current = controller;
    setAgenticLoading(true);
    setAgenticCatalog(null);
    setAgenticError('');
    try {
      const response = await agenticAPI.registry({ signal: controller.signal });
      if (controller.signal.aborted) return;
      const data = response.data;
      const validEntries = rows => Array.isArray(rows) &&
        rows.every(row => row && typeof row === 'object' && typeof row.id === 'string' && row.id.trim()) &&
        new Set(rows.map(row => row.id)).size === rows.length;
      if (!data || !validEntries(data.agents) || !validEntries(data.tools) || !validEntries(data.workflows) ||
          data.registry?.schema_version !== 1 || !/^[a-f0-9]{64}$/.test(data.registry?.revision || '') ||
          data.registry.agent_count !== data.agents.length || data.registry.tool_count !== data.tools.length ||
          data.registry.workflow_count !== data.workflows.length) {
        throw new Error('Agent registry response is incomplete. Refresh after updating the agentic service.');
      }
      setAgenticCatalog({
        agents: data.agents,
        tools: data.tools,
        registry: data.registry,
      });
    } catch (err) {
      if (controller.signal.aborted) return;
      setAgenticCatalog(null);
      setAgenticError(apiErrorMessage(err, 'Agentic component catalog is unavailable.'));
    } finally {
      if (!controller.signal.aborted) setAgenticLoading(false);
      if (agenticControllerRef.current === controller) agenticControllerRef.current = null;
    }
  }, [agenticConfigured, agenticEnabled]);

  useEffect(() => {
    loadAgenticCatalog();
    window.addEventListener('eif:credentials-changed', loadAgenticCatalog);
    window.addEventListener('eif:credentials-cleared', loadAgenticCatalog);
    return () => {
      agenticControllerRef.current?.abort();
      window.removeEventListener('eif:credentials-changed', loadAgenticCatalog);
      window.removeEventListener('eif:credentials-cleared', loadAgenticCatalog);
    };
  }, [loadAgenticCatalog]);

  const importGeneration = useRef(0);
  useEffect(() => () => { importGeneration.current += 1; }, []);
  const importOpenApi = useCallback(async (event) => {
    const generation = ++importGeneration.current;
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    setOpenApiLoading(true);
    setAgenticError('');
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('OpenAPI JSON must be at most 5 MiB.');
      const document = JSON.parse(await file.text());
      const response = await agenticAPI.importOpenApi(document, file.name);
      if (generation === importGeneration.current) setOpenApiCatalog(response.data);
    } catch (err) {
      if (generation === importGeneration.current) setAgenticError(apiErrorMessage(err, 'OpenAPI import failed.'));
    } finally {
      if (generation === importGeneration.current) setOpenApiLoading(false);
    }
  }, []);

  const counts = useMemo(() => ({
    services: !loading && !error ? registry?.services?.length ?? null : null,
    routes: !loading && !error ? registry?.api_routes?.length ?? null : null,
    sources: !loading && !error ? registry?.data_sources?.length ?? null : null,
    agents: agenticEnabled ? (!agenticLoading && !agenticError ? agenticCatalog?.agents?.length ?? null : null) : registry?.agents?.length ?? null,
    packages: !loading && !error ? registry?.packages?.length ?? null : null,
    workflows: !loading && !error ? registry?.workflows?.length ?? null : null,
    config: !loading && !error ? registry?.configuration?.length ?? null : null,
  }), [registry, loading, error, agenticEnabled, agenticLoading, agenticError, agenticCatalog]);
  const secondaryCatalogs = [
    {
      title: 'Agents',
      count: counts.agents,
      height: 220,
      rows: registry?.agents || [],
      columns: [
        { field: 'id', flex: 1 },
        { field: 'name', flex: 1.4 },
        { field: 'family', flex: 1 },
        { field: 'description', flex: 2 },
        { field: 'status' },
        { field: 'execution_boundary', flex: 1.4 },
        { field: 'config_source', flex: 1 },
      ],
    },
    {
      title: 'Runtime Configuration',
      count: counts.config,
      height: 300,
      rows: registry?.configuration || [],
      columns: configColumns,
    },
    {
      title: 'Workflow Registry',
      count: counts.workflows,
      height: 280,
      rows: registry?.workflows || [],
    },
    {
      title: 'API Route Registry',
      count: counts.routes,
      height: 360,
      rows: registry?.api_routes || [],
      columns: routeColumns,
    },
    {
      title: 'Package Rationalization',
      count: counts.packages,
      height: 360,
      rows: registry?.packages || [],
      columns: packageColumns,
    },
  ];

  return (
    <div className="eif-page">
      <IxTabsBar tabs={adminTabs} active={section} onChange={setSection} ariaLabel="Admin sections" idPrefix="eif-admin" />
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div style={{ fontSize: 12, color: widgetColors.muted, lineHeight: 1.4, maxWidth: 720 }}>
          {TAB_DESCRIPTIONS[section]}
        </div>
        <button
          type="button"
          hidden={!['overview', 'services'].includes(section)}
          onClick={loadRegistry}
          disabled={loading}
          style={{
            border: `1px solid ${widgetColors.blue}`,
            background: 'var(--ui-surface)',
            color: widgetColors.blue,
            borderRadius: 5,
            fontSize: 12,
            fontWeight: 800,
            padding: '7px 10px',
            cursor: loading ? 'not-allowed' : 'pointer',
          }}
        >
          Refresh Registry
        </button>
      </div>

      {error && ['overview', 'services'].includes(section) && (
        <div style={{ ...widgetCardStyle, padding: 10, color: widgetColors.danger, fontSize: 12, fontWeight: 700 }}>
          {error}
        </div>
      )}

      <div hidden={section !== 'access'} role="tabpanel" id="eif-admin-panel-access" aria-labelledby="eif-admin-tab-access"><CredentialSettings /></div>
      {section === 'sources' && <div className="admin-data-sources"><IngestorCapabilities /><div id="rest-source-configuration"><RestSourcesPanel /></div><ConnectorSourcesPanel /><OslcSourcesPanel /></div>}
      <div hidden={section !== 'overview'} role="tabpanel" id="eif-admin-panel-overview" aria-labelledby="eif-admin-tab-overview">{section === 'overview' && <ServiceIntegrationPanel />}

      <KpiStrip
        items={[
          { label: 'Services', value: counts.services },
          { label: 'API routes', value: counts.routes },
          { label: 'Datasources', value: counts.sources },
          { label: 'Agents', value: counts.agents },
          { label: 'Configuration', value: counts.config },
          { label: 'Workflows', value: counts.workflows },
        ]}
      />
      </div>

      <div hidden={section !== 'agents'} role="tabpanel" id="eif-admin-panel-agents" aria-labelledby="eif-admin-tab-agents">
      {section === 'agents' && <div style={{ marginBottom: 12 }}><IxTabsBar tabs={agentViews} active={agentView} onChange={setAgentView} ariaLabel="Agents and workflows views" idPrefix="eif-admin-agents" /></div>}
      {section === 'agents' && agenticConfigured && agentView === 'check' && <AgentCheckPanel />}
      {section === 'agents' && agenticConfigured && agentView === 'ask' && (sourceIsDataFlow ? <DataFlowAgentContext/> : <AgentProposalPanel />)}
      {section === 'agents' && agenticConfigured && agentView === 'runs' && !sourceIsDataFlow && <AgentControlPanel />}

      <section hidden={agentView !== 'registry'} className="eif-panel eif-agentic-catalog" aria-busy={agenticLoading} style={{ marginBottom: 12 }}>
        <div className="eif-panel__header">
          <div>
            <div className="eif-panel__title">Agent Registry</div>
            <div className="eif-panel__meta">
              {agenticEnabled
                ? 'Registered agents, their responsibilities and permitted actions. Registration does not verify model or service readiness.'
                : 'Disabled. Set VITE_AGENTIC_ENABLED=true and rebuild the frontend to enable this optional service.'}
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            <label className="eif-button eif-button--secondary" style={{ cursor: openApiLoading ? 'wait' : 'pointer' }}>
              {openApiLoading ? 'Importing OpenAPI...' : 'Import OpenAPI JSON'}
              <input type="file" accept="application/json,.json" onChange={importOpenApi} disabled={openApiLoading} style={{ display: 'none' }} />
            </label>
            <button type="button" className="eif-button eif-button--secondary" onClick={loadAgenticCatalog} disabled={agenticLoading || !agenticConfigured}>
              {agenticLoading ? 'Loading...' : 'Refresh'}
            </button>
          </div>
        </div>
        {agenticError && <div className="eif-alert eif-alert--warning">{agenticError}</div>}
        {agenticLoading && <p role="status">Loading registered agents…</p>}
        {agenticCatalog && <p>Registry revision: <code title={agenticCatalog.registry.revision}>{agenticCatalog.registry.revision.slice(0, 12)}</code> · Source: {agenticCatalog.registry.source} · Readiness: not verified</p>}
        {agenticCatalog && (
          <div className="eif-agentic-catalog__grids" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
            <RegistryWidget
              title={`Agents (${agenticCatalog.agents.length})`}
              rows={agenticCatalog.agents}
              columns={[
                { field: 'name', headerName: 'Agent', minWidth: 160, flex: 1 },
                { field: 'description', headerName: 'Responsibility', minWidth: 260, flex: 2 },
                { field: 'tag', headerName: 'Group', minWidth: 140, flex: 0.8, valueFormatter: p => p.value || 'Not grouped' },
                { field: 'can_handoff_to', headerName: 'Hands work to', minWidth: 220, flex: 1.4, valueFormatter: p => Array.isArray(p.value) && p.value.length
                  ? p.value.map(id => agenticCatalog.agents.find(agent => agent.id === id)?.name || id).join(', ') : 'No handoffs' },
                { field: 'registration_status', headerName: 'Registration / readiness', minWidth: 200, flex: 1.2 },
                { field: 'workflow_ids', headerName: 'Workflow use', minWidth: 170, flex: 1, valueFormatter: p => p.value?.length ? p.value.join(', ') : 'Standalone / caller-selected' },
                { field: 'mutating_tools', headerName: 'Write boundary', minWidth: 180, flex: 1, valueFormatter: p => p.value?.length ? 'Authorized workflow required' : 'Read-only tools' },
                { field: 'tools', headerName: 'Permitted tools', minWidth: 180, flex: 1, valueFormatter: p => Array.isArray(p.value) ? p.value.join(', ') : 'Unavailable' },
              ]}
              height={360}
            />
            <RegistryWidget
              title={`Tools (${agenticCatalog.tools.length})`}
              rows={agenticCatalog.tools}
              columns={[{ field: 'id', headerName: 'Tool ID', flex: 1.5 }, { field: 'service', headerName: 'Service', width: 120 }, { field: 'method', width: 100 }, { field: 'path', headerName: 'Endpoint', flex: 2 }, { field: 'mutates', headerName: 'Writes data', width: 120, valueFormatter: params => params.value === true ? 'Yes' : params.value === false ? 'No' : 'Not specified' }]}
              height={250}
            />
          </div>
        )}
        {openApiCatalog && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: 12 }}>
            <span className="eif-badge">
              {openApiCatalog.title} · {openApiCatalog.summary?.operations || 0} operations · {openApiCatalog.summary?.schemas || 0} schemas · metadata preview; routes and keys unchanged
            </span>
          </div>
        )}
        {openApiCatalog?.operations?.length > 0 && (
          <div style={{ marginTop: 10 }}>
            <RegistryWidget
              title="Imported OpenAPI operations"
              rows={openApiCatalog.operations}
              columns={[{ field: 'method', width: 90 }, { field: 'path', flex: 1.4 }, { field: 'operation_id', flex: 1 }, { field: 'summary', flex: 2 }]}
              height={240}
            />
          </div>
        )}
      </section>
      </div>

      <div>
        <section hidden={section !== 'numbering'} role="tabpanel" id="eif-admin-panel-numbering" aria-labelledby="eif-admin-tab-numbering">{section === 'numbering' && <NumberingSchemes/>}</section>
        <section className="eif-panel" hidden={section !== 'maintenance'} role="tabpanel" id="eif-admin-panel-maintenance" aria-labelledby="eif-admin-tab-maintenance">
          <div className="eif-panel__header">
            <div>
              <div className="eif-panel__title">Operations</div>
              <div className="eif-panel__meta">Controlled cleanup and current knowledge graph schema status.</div>
            </div>
          </div>
          {section === 'maintenance' && <AdminPanel onSchemaCleaned={onSchemaCleaned} />}
        </section>
        <div hidden={section !== 'services'} style={section === 'services' ? { display: 'flex', flexDirection: 'column', gap: 12 } : undefined} role="tabpanel" id="eif-admin-panel-services" aria-labelledby="eif-admin-tab-services">
          <RegistryWidget title="Service Catalog" rows={registry?.services || []} columns={serviceColumns} height={320} />
          <RegistryWidget title="Data Sources" rows={registry?.data_sources || []} columns={dataSourceColumns} height={250} />
        </div>
      </div>

      <details hidden={section !== 'services'} style={{ ...widgetCardStyle, padding: 12 }}>
        <summary style={{ cursor: 'pointer', color: widgetColors.text, fontSize: 14, fontWeight: 800 }}>
          Additional catalogs
        </summary>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 8, marginTop: 12 }}>
          {secondaryCatalogs.map((catalog) => (
            <div
              key={`summary-${catalog.title}`}
              style={{
                border: `1px solid ${widgetColors.border}`,
                borderRadius: 10,
                padding: '10px 12px',
                background: 'var(--ui-surface-alt)',
              }}
            >
              <div style={{ fontSize: 12, color: widgetColors.muted, marginBottom: 4 }}>{catalog.title}</div>
              <div style={{ fontSize: 20, fontWeight: 800, color: widgetColors.text }}>{catalog.count}</div>
            </div>
          ))}
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 12 }}>
          {secondaryCatalogs.map((catalog) => (
            <details key={catalog.title} style={{ border: `1px solid ${widgetColors.border}`, borderRadius: 10, padding: 10, background: 'var(--ui-surface)' }}>
              <summary style={{ cursor: 'pointer', color: widgetColors.text, fontSize: 13, fontWeight: 800 }}>
                {catalog.title} ({catalog.count})
              </summary>
              <div style={{ marginTop: 10 }}>
                <RegistryWidget
                  title={catalog.title}
                  rows={catalog.rows}
                  columns={catalog.columns}
                  height={catalog.height}
                />
              </div>
            </details>
          ))}
        </div>
      </details>

      <div hidden={section !== 'services'} style={{ ...widgetCardStyle, padding: 10, ...(section === 'services' ? {display:'flex'} : {}), gap: 8, alignItems: 'center', color: widgetColors.muted, fontSize: 12 }}>
        <Bot size={14} color={widgetColors.blue} />
        Configuration editing APIs are intentionally deferred; this version is a read-only operational catalog.
      </div>
    </div>
  );
}
