import { pageTaskContext } from './pageTasks';
import {prepareSessionRequest,trackSessionRequest,releaseRequest,staleRequest} from './requestSession';
import axios from 'axios';
import { openApiPreview } from './openApiPreview';
import { reportRunRecovery } from './runRecovery';
import { apiRequestId, apiErrorMessage } from '../utils/apiErrorMessage';
import { config, API, buildSemanticServiceUrl } from '../config';
import { serviceAuthHeaders, handleSessionRejection, requireServiceReadAccess } from './serviceAuth';

const agenticClient = axios.create({
  baseURL: undefined,
  timeout: config.requestTimeout || 300000,
  headers: { 'Content-Type': 'application/json' },
});

export function applyAgenticAuth(requestConfig) {
  try {
  prepareSessionRequest(requestConfig);
  requestConfig.headers = requestConfig.headers || {};
  if (String(requestConfig.method).toLowerCase() === 'post' && /\/api\/v1\/(runs|workflow-runs)$/.test(String(requestConfig.url).split('?')[0]) && requestConfig.data && typeof requestConfig.data === 'object') {
    requestConfig.data = { ...requestConfig.data, page_context: pageTaskContext(requestConfig.data.page_context || {}) };
  }
  // A call may provide a scoped credential (for example, the ontology review
  // read token). Keep it ahead of the app-wide bootstrap token.
  const explicit = requestConfig.headers.get?.('Authorization') || requestConfig.headers.Authorization || requestConfig.headers.authorization;
  const credentials = serviceAuthHeaders(requestConfig.url, requestConfig.method);
  if (explicit || requestConfig.headers.get?.('X-API-Key') || requestConfig.headers['X-API-Key'] || requestConfig.headers['x-api-key']) { delete credentials.Authorization; delete credentials['X-API-Key']; }
  Object.assign(requestConfig.headers, credentials);
  requireServiceReadAccess(requestConfig);
  trackSessionRequest(requestConfig);
  return requestConfig;
  } catch (failure) {
    releaseRequest(requestConfig);
    throw failure;
  }
}

agenticClient.interceptors.request.use(applyAgenticAuth);
agenticClient.interceptors.response.use(response => {
  releaseRequest(response.config);
  if(staleRequest(response.config))return Promise.reject(new axios.CanceledError('Discarded agent response from previous credentials'));
  if (String(response.config?.method).toLowerCase() === 'post' && response.data?.run_id) {
    window.dispatchEvent(new CustomEvent('eif:page-task-updated'));
  }
  return response;
}, error => {
  releaseRequest(error.config);
  if(staleRequest(error.config))return Promise.reject(new axios.CanceledError('Credentials changed; previous agent request discarded'));
  error.apiError = { status: error.response?.status, requestId: apiRequestId(error),
    message: apiErrorMessage(error) };
  const authorization = error.config?.headers?.get?.('Authorization') || error.config?.headers?.Authorization || error.config?.headers?.authorization || '';
  const apiKey=error.config?.headers?.get?.('X-API-Key')||error.config?.headers?.['X-API-Key']||error.config?.headers?.['x-api-key']||'';
  handleSessionRejection(error.response?.status, String(apiKey).startsWith('eif_session_')?apiKey:authorization, error.response?.data?.detail);
  reportRunRecovery(error); return Promise.reject(error);
});

function agenticUrl(endpoint) {
  return buildSemanticServiceUrl('agentic', endpoint);
}

export const agenticAPI = {
  engineeringInvestigation: {
    list: (options = {}) => agenticClient.get(agenticUrl('/api/v1/engineering-investigations/analyses'), options),
    get: (id, options = {}) => agenticClient.get(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}`), options),
    create: text => agenticClient.post(agenticUrl('/api/v1/engineering-investigations/analyses'), { text }),
    saveDraft: (id, draft) => agenticClient.put(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}`), { draft }),
    confirm: id => agenticClient.post(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}/confirm`), {}),
    result: (id, options = {}) => agenticClient.get(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}/result`), options),
    recommend: id => agenticClient.post(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}/recommendation`), {}),
    decide: (id, option, rationale) => agenticClient.post(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}/decision`), { option, rationale }),
    remove: id => agenticClient.delete(agenticUrl(`/api/v1/engineering-investigations/analyses/${encodeURIComponent(id)}`)),
  },
  pageTasks: (page, offset = 0, options = {}) => agenticClient.get(agenticUrl('/api/v1/page-tasks'), { ...options, params: {page,offset,limit:20} }),
  pageTask: (kind, id, options = {}) => agenticClient.get(agenticUrl(`/api/v1/page-tasks/${encodeURIComponent(kind)}/${encodeURIComponent(id)}`), options),
  importOpenApi: async (document, filename) => ({ data: openApiPreview(document, filename) }),
  controlWorkflow: (id, action, options = {}) => agenticClient.post(agenticUrl(`/api/v1/workflow-runs/${encodeURIComponent(id)}/control`), { action }, options),
  recoverWorkflow: (id, identity, options = {}) => agenticClient.post(agenticUrl(`/api/v1/workflow-runs/${encodeURIComponent(id)}/recover`), identity, options),
  reconcileWorkflowReceipt: (id, identity, options = {}) => agenticClient.post(agenticUrl(`/api/v1/workflow-runs/${encodeURIComponent(id)}/reconcile-receipt`), identity, options),
  getRun: (id, kind = 'workflow', options = {}) => agenticClient.get(agenticUrl(`/api/v1/${kind === 'dt' ? 'integrations/dt-requirements-design/runs' : kind === 'workflow' ? 'workflow-runs' : 'runs'}/${encodeURIComponent(id)}`), options),
  changeIntelligence: {
    investigations: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/investigations'), options),
    investigation: (id, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/investigations/${encodeURIComponent(id)}`), options),
    windchillChanges: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/changes'), options),
    windchillChange: (number, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/changes/${encodeURIComponent(number)}`), options),
    windchillChangeAssessment: (number, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/changes/${encodeURIComponent(number)}/assessment`), { timeout: 120000, ...options }),
    processStatus: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/process/status'), options),
    requestProcessing: (kind, number, body, token) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/process/requests/${encodeURIComponent(kind)}/${encodeURIComponent(number)}`), body, { headers: { Authorization: 'Bearer ' + token }, timeout: 45000 }),
    agentCheck: (options = {}) => agenticClient.post(agenticUrl('/api/v1/change-intelligence/agent-check'), {}, { timeout: 200000, ...options }),
    rcaRecords: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/rca/records'), { timeout: 120000, ...options }),
    rcaAnalysis: (kind, number, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/rca/${encodeURIComponent(kind)}/${encodeURIComponent(number)}`), options),
    runRca: (kind, number) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/rca/${encodeURIComponent(kind)}/${encodeURIComponent(number)}`), {}, { timeout: 300000 }),
    capaSolution: (number, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/solution/CAPA/${encodeURIComponent(number)}`), options),
    runCapaSolution: number => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/solution/CAPA/${encodeURIComponent(number)}`), {}, { timeout: 300000 }),
    selectCapaSolution: (number, body, token) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/solution/CAPA/${encodeURIComponent(number)}/selection`), body, { headers: { Authorization: 'Bearer ' + token }, timeout: 45000 }),
    summaryReport: (kind, number, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/summary/${encodeURIComponent(kind)}/${encodeURIComponent(number)}`), options),
    runSummaryReport: (kind, number) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/summary/${encodeURIComponent(kind)}/${encodeURIComponent(number)}`), {}, { timeout: 300000 }),
    approveSummaryReport: (kind, number, body, token) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/summary/${encodeURIComponent(kind)}/${encodeURIComponent(number)}/approval`), body, { headers: { Authorization: 'Bearer ' + token }, timeout: 45000 }),
    confirmRca: (kind, number, body, token) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/rca/${encodeURIComponent(kind)}/${encodeURIComponent(number)}/confirmation`), body, { headers: { Authorization: 'Bearer ' + token }, timeout: 45000 }),
    confirmEscapePoint: (id, body, token) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/investigations/${encodeURIComponent(id)}/escape-point/confirmation`), body, { headers: { Authorization: 'Bearer ' + token }, timeout: 45000 }),
    recommendInvestigation: id => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/investigations/${encodeURIComponent(id)}/recommendation`), {}),
    changeOrders: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/change-orders'), options),
    riskEvents: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/risk-events'), options),
    riskEvent: (id, sites = [], options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/risk-events/${encodeURIComponent(id)}`), { ...options, params: { sites }, paramsSerializer: { indexes: null } }),
    recordRiskEvent: (body) => agenticClient.post(agenticUrl('/api/v1/change-intelligence/risk-events'), body),
    startRun: (body) => agenticClient.post(agenticUrl('/api/v1/change-intelligence/analysis-runs'), body),
    runs: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/analysis-runs'), options),
    runImpact: (id, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/analysis-runs/${encodeURIComponent(id)}/impact`), options),
    solveScenarios: (runId, body = {}) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/analysis-runs/${encodeURIComponent(runId)}/scenarios`), body),
    scenario: (id, options = {}) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/scenarios/${encodeURIComponent(id)}`), options),
    overrideScenario: (id, version, body) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/scenarios/${encodeURIComponent(id)}/overrides`), body, { headers: { 'If-Match': `"${version}"` } }),
    submitScenario: (id, version, body = {}) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/scenarios/${encodeURIComponent(id)}/submissions`), body, { headers: { 'If-Match': `"${version}"` } }),
    startWorkflow: body => agenticClient.post(agenticUrl('/api/v1/change-intelligence/workflows'), body),
    workflow: id => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/workflows/${encodeURIComponent(id)}`)),
    resumeWorkflow: id => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/workflows/${encodeURIComponent(id)}/resume`), {}),
    briefing: (id, narrate = false) => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/workflows/${encodeURIComponent(id)}/briefing`), { params: { narrate } }),
    writeBackCheck: id => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/workflows/${encodeURIComponent(id)}/write-back-check`), {}),
    transfer: (id, idempotencyKey, approvalKey) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/transition-plans/${encodeURIComponent(id)}/transfers`), {}, { headers: { 'Idempotency-Key': idempotencyKey, 'X-Approval-Key': approvalKey } }),
    executions: id => agenticClient.get(agenticUrl(`/api/v1/change-intelligence/transition-plans/${encodeURIComponent(id)}/executions`)),
    recommend: id => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/workflows/${encodeURIComponent(id)}/recommendation`), {}),
    mappingProfiles: (options = {}) => agenticClient.get(agenticUrl('/api/v1/change-intelligence/mapping-profiles'), options),
    suggestMapping: ai => agenticClient.post(agenticUrl('/api/v1/change-intelligence/mapping-profiles/suggestions'), {}, { params: { ai } }),
    proposeMapping: body => agenticClient.post(agenticUrl('/api/v1/change-intelligence/mapping-profiles'), body),
    decideMapping: (id, body, approvalKey) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/mapping-profiles/${encodeURIComponent(id)}/decision`), body, { headers: { 'X-Approval-Key': approvalKey } }),
    ccbDecision: (id, body, approvalKey) => agenticClient.post(agenticUrl(`/api/v1/change-intelligence/scenarios/${encodeURIComponent(id)}/approvals`), body, { headers: { 'X-Approval-Key': approvalKey } }),
  },
  goldenConfig: {
    status: (options = {}) => agenticClient.get(agenticUrl('/api/v1/golden-config/status'), options),
    model: (options = {}) => agenticClient.get(agenticUrl('/api/v1/golden-config/model'), options),
    assess: (body, options = {}) => agenticClient.post(agenticUrl('/api/v1/golden-config/assessments'), body, options),
    rules: (options = {}) => agenticClient.get(agenticUrl('/api/v1/golden-config/rules'), options),
    propose: (text, approvalKey) => agenticClient.post(agenticUrl('/api/v1/golden-config/rule-proposals'), { text }, { headers: { 'X-Approval-Key': approvalKey } }),
    decide: (id, decision, reason, approvalKey) => agenticClient.post(agenticUrl(`/api/v1/golden-config/rule-proposals/${encodeURIComponent(id)}/decisions`), { decision, reason }, { headers: { 'X-Approval-Key': approvalKey } }),
  },
  isEnabled: () => true,
  isConfigured: () => Boolean(config.semanticServiceUrls?.agentic),
  health: (options = {}) => agenticClient.get(agenticUrl(API.agentic.health), options),
  listAgents: (options = {}) => agenticClient.get(agenticUrl(API.agentic.agents), options),
  registry: (options = {}) => agenticClient.get(agenticUrl('/api/v1/agent-registry'), options),
  listTools: (options = {}) => agenticClient.get(agenticUrl(API.agentic.tools), options),
  runAgent: (agentId, toolId, inputs = {}, approval = {}, options = {}) => agenticClient.post(
    agenticUrl(API.agentic.runAgent),
    { agent_id: agentId, tool_id: toolId, inputs,
      approved_by: approval.approved_by, approval_token: approval.approval_token },
    { timeout: 3660000, ...options },
  ),
  runWorkflow: (workflowId, inputs = {}, execution = {}, options = {}) => agenticClient.post(
    agenticUrl(API.agentic.runWorkflow),
    { workflow_id: workflowId, inputs, step_inputs: execution.step_inputs,
      approved_by: execution.approved_by, approval_token: execution.approval_token },
    { timeout: 3660000, ...options },
  ),
  orchestrateOntology: (payload = {}, options = {}) => agenticClient.post(
    agenticUrl(API.agentic.orchestrateOntology),
    payload,
    { timeout: Math.max(config.chatStreamTimeout || 1200000, 1200000), ...options },
  ),
  observabilitySummary: (options = {}) => agenticClient.get(agenticUrl(API.agentic.observabilitySummary), options),
  observabilityRuns: (limit = 20, options = {}) => agenticClient.get(
    agenticUrl(API.agentic.observabilityRuns),
    { ...options, params: { ...(options.params || {}), limit } },
  ),
};

export { agenticClient };
export default agenticAPI;
