import TaskProgress from './TaskProgress';
import { pageTaskContext, taskBookmarkKey } from '../services/pageTasks';
import ReadGoalPanel from './ReadGoalPanel';
import AgentResultTable, { resultRows } from './AgentResultTable';
import React, { Suspense, lazy, useEffect, useRef, useState } from 'react';
import { agenticClient } from '../services/agenticApi';
import { buildSemanticServiceUrl } from '../config';
import { getCredentialProfile } from '../services/serviceAuth';
import { operationForUrl } from '../services/serviceContractRegistry';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { Bot } from 'lucide-react';

// This agent answers directly from reporting data, so it needs no tool review step.
const KpiAssistant = lazy(() => import('./KpiAssistant'));
const contextIdentity = value => JSON.stringify(value, (key, item) => item && typeof item === 'object' && !Array.isArray(item)
  ? Object.fromEntries(Object.keys(item).sort().map(name => [name, item[name]])) : item);
// Agents an end user typically asks directly. The rest are ontology or pipeline steps.
const EVERYDAY_AGENTS = new Set(['windchill-parts', 'knowledge-companion', 'graph-analyst', 'kpi-decision-assistant', 'data-quality-monitor']);
// What the agent returned, in one line; the records follow in a table.
const resultSummary = result => {
  const rows = resultRows(result);
  if (!rows) return 'The agent returned a result.';
  if (result?.view?.type === 'windchill-bom') {
    const part = `${result.part?.partNumber || 'this part'} (${result.view.name} view)`;
    if (!rows.length) return `${part} has no components in Windchill.`;
    return `${result.view.truncated ? `First ${rows.length} BOM lines` : `${rows.length} BOM line${rows.length === 1 ? '' : 's'}`} for ${part}, read live from Windchill.${result.view.truncated ? ' The structure continues beyond this list.' : ''}`;
  }
  if (rows.length && result?.view?.truncated) return `Showing the first ${rows.length} matching records. There may be more; use more specific search words to narrow them.`;
  const total = Number.isInteger(result?._page?.total) ? result._page.total : rows.length;
  return total ? `${total} matching record${total === 1 ? '' : 's'} found.` : 'No matching records were found. Try shorter or more specific search words.';
};
const validFailure = value => value?.status === 'failed' && typeof value.agent_id === 'string' && value.execution === 'not_executable' && value.prompt_details && typeof value.prompt_details === 'object' && ['model', 'prompt_version', 'user_request', 'system_prompt', 'user_prompt'].every(key => value.prompt_details[key] === undefined || typeof value.prompt_details[key] === 'string');
const validProposal = value => value && value.command && typeof value.command.agent_id === 'string' && typeof value.command.tool_id === 'string' &&
  value.command.inputs && typeof value.command.inputs === 'object' && !Array.isArray(value.command.inputs) && typeof value.requires_approval === 'boolean' &&
  (!value.prompt_details || (typeof value.prompt_details === 'object' && ['model', 'prompt_version', 'user_request', 'system_prompt', 'user_prompt'].every(key => value.prompt_details[key] === undefined || typeof value.prompt_details[key] === 'string')));

export default function AgentProposalPanel({ agentIds, context = null, title = 'Agent recommendations' }) {
  const [agents, setAgents] = useState([]), [agent, setAgent] = useState('');
  const [task, setTask] = useState(''), [proposal, setProposal] = useState(null);
  const [actor, setActor] = useState(''), [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false), [message, setMessage] = useState('');
  const [savedId, setSavedId] = useState(() => { try { return sessionStorage.getItem('eif:agent-recommendation') || ''; } catch { return ''; } });
  const [execution, setExecution] = useState(null);
  const [attachment, setAttachment] = useState(null);
  const runOperation = operationForUrl(buildSemanticServiceUrl('agentic', '/api/v1/runs'), 'post');
  const needsApprover = proposal?.requires_approval || runOperation?.requiredApprovalFields?.includes('approved_by');
  const request = useRef(null);
  const reset = () => { request.current?.abort(); setProposal(null); setReviewed(false); setMessage(''); setBusy(false); setExecution(null); };
  const contextKey = JSON.stringify([agentIds || null, context]);
  const allowedAgentKey = JSON.stringify(agentIds ? [...agentIds].sort() : null);
  useEffect(() => {
    if (agentIds) { setAgents(current => current.filter(item => agentIds.includes(item.id))); setAgent(current => agentIds.includes(current) ? current : ''); }
  }, [allowedAgentKey]);
  useEffect(() => { reset(); setAttachment(null); if (context || agentIds) setSavedId(''); }, [contextKey]);
  useEffect(() => {
    const events = ['eif:credentials-changed', 'eif:credentials-cleared', 'eif:session-replaced', 'eif:session-expired'];
    const invalidate = () => { reset(); setActor(''); setAgents([]); setAgent(''); setSavedId(''); setTask(''); setAttachment(null); };
    events.forEach(event => window.addEventListener(event, invalidate));
    return () => { request.current?.abort(); events.forEach(event => window.removeEventListener(event, invalidate)); };
  }, []);
  const operate = async action => {
    request.current?.abort(); const controller = new AbortController(); request.current = controller;
    setBusy(true); setMessage(''); setExecution(null);
    try {
      const url = path => buildSemanticServiceUrl('agentic', `/api/v1/${path}`);
      const options = { signal: controller.signal };
      let response;
      if (action === 'load') {
        response = await agenticClient.get(url('agents'), options);
        if (!Array.isArray(response.data.agents) || response.data.agents.some(item => !item || typeof item.id !== 'string' || ['name', 'description', 'registration_status', 'system_prompt'].some(key => item[key] !== undefined && typeof item[key] !== 'string'))) throw new Error('Invalid agent catalog.');
        const available = agentIds ? response.data.agents.filter(item => agentIds.includes(item.id)) : response.data.agents;
        if (!controller.signal.aborted) { setAgents(available); setAgent(available[0]?.id || ''); }
      } else if (action === 'suggest') {
        if (!agent || (agentIds && !agentIds.includes(agent))) throw new Error('Select an available agent for this workspace.');
        setProposal(null); setReviewed(false);
        let file = null;
        if (attachment) {
          if (!attachment.size || attachment.size > 25 * 1024 * 1024) throw new Error('Select a nonempty attachment of at most 25 MB.');
          const encoded = await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(String(reader.result).split(',')[1]); reader.onerror = () => reject(new Error('Could not read attachment.')); reader.readAsDataURL(attachment); });
          if (controller.signal.aborted) return;
          file = { filename: attachment.name, content_type: attachment.type || 'application/octet-stream', content_base64: encoded };
        }
        response = await agenticClient.post(url(`agents/${encodeURIComponent(agent)}/suggest`), { task: task.trim(), context: context || null, ...(file ? { attachment: file } : {}) }, options);
        if (!validProposal(response.data) || response.data.command.agent_id !== agent) throw new Error('Invalid agent proposal.');
        if (!controller.signal.aborted) {
          setProposal(response.data); setSavedId(response.data.recommendation_id || '');
          try { if (response.data.recommendation_id) sessionStorage.setItem('eif:agent-recommendation', response.data.recommendation_id); } catch { /* optional bookmark */ }
        }
      } else if (action === 'reload') {
        response = await agenticClient.get(url(`agent-recommendations/${encodeURIComponent(savedId.trim())}`), options);
        const value = response.data;
        if (contextIdentity(value.context || null) !== contextIdentity(context || null)) throw new Error('Saved recommendation belongs to a different page or selection. Request a new recommendation.');
        const selectedAgent = value.status === 'failed' ? value.agent_id : value.command?.agent_id;
        if (!(validProposal(value) || validFailure(value)) || (agentIds && !agentIds.includes(selectedAgent))) throw new Error('Invalid saved recommendation for this page.');
        if (!controller.signal.aborted) {
          setProposal(value); setReviewed(false); setAgent(selectedAgent);
          setAgents(current => current.some(item => item.id === selectedAgent) ? current : [...current, {id: selectedAgent}]);
        }
      } else {
        if (!proposal || proposal.status === 'failed' || !reviewed) throw new Error('Review the proposal first.');
        const token = getCredentialProfile('AGENTIC_APPROVAL_TOKEN');
        let verifiedActor;
        if (needsApprover) {
          if (!token) throw new Error('Connect governed access in Admin before execution.');
          const identity = await agenticClient.get(buildSemanticServiceUrl('agentic', '/auth/credential-check'), {...options, params:{profile:'AGENTIC_APPROVAL_TOKEN'}, headers:{Authorization:`Bearer ${token}`}});
          verifiedActor = identity.data?.actor;
          if (typeof verifiedActor !== 'string' || !verifiedActor.trim() || verifiedActor.length > 256) throw new Error('Approval identity could not be verified. No action was submitted.');
          if (controller.signal.aborted) return;
          setActor(verifiedActor);
        }
        const command = proposal.command;
        if (agentIds && !agentIds.includes(command.agent_id)) throw new Error('This agent is not available in the current workspace. Request a new recommendation.');
        setProposal(null); setReviewed(false);
        response = await agenticClient.post(url('runs'), { ...command, page_context: pageTaskContext(context || {}), approved_by: verifiedActor, approval_token: token, wait_for_completion: true }, options);
        if (!controller.signal.aborted) {
          const status = response.data.status;
          if (!['queued', 'running', 'dispatching', 'paused', 'completed', 'failed', 'timed_out', 'cancelled', 'interrupted', 'reconciliation_required'].includes(status) || typeof response.data.run_id !== 'string') throw new Error('Invalid execution response. Inspect telemetry before retrying.');
          setMessage(`Execution ${status}. ${response.data.execution_kind === 'workflow' ? 'Workflow' : 'Agent'} run: ${response.data.run_id}${status === 'completed' ? '' : '. Inspect its status before retrying.'}`);
          setExecution(response.data); setProposal(null); setReviewed(false);
        }
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        const runId = error.response?.headers?.get?.('X-EIF-Run-ID') || error.response?.headers?.['x-eif-run-id'];
        const detail = error.response?.data?.detail;
        if (typeof detail?.recommendation_id === 'string') {
          setSavedId(detail.recommendation_id);
          try { sessionStorage.setItem('eif:agent-recommendation', detail.recommendation_id); } catch { /* optional bookmark */ }
        }
        setMessage(apiErrorMessage(error) +
          (runId ? ` Agent run: ${runId}. Inspect telemetry before retrying a write.` : ''));
      }
    }
    finally { if (!controller.signal.aborted) setBusy(false); }
  };
  return <section aria-label="Agent recommendations" className="eif-panel eif-agent-recommendations">
    <div className="eif-panel__header"><h3><Bot size={20} aria-hidden="true" /> {title}</h3><span className="eif-badge">Review before execution</span></div>
    <div className="eif-panel__body">
    <p className="eif-agent-intro">Pick an agent, describe what you need, and review its proposal. Nothing runs until you approve it.</p>
    <div className="eif-agent-compose">
    <div className="eif-agent-selection">
    <button disabled={busy} onClick={() => { reset(); operate('load'); }}>Load agents</button>
    <label>Agent <select aria-label="Recommendation agent" disabled={busy || !agents.length} value={agent} onChange={event => { reset(); setAgent(event.target.value); }}>{!agents.length && <option value="">Load agents to select an agent</option>}{agents.some(item => EVERYDAY_AGENTS.has(item.id)) && <optgroup label="Everyday">{agents.filter(item => EVERYDAY_AGENTS.has(item.id)).map(item => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}</optgroup>}{agents.some(item => !EVERYDAY_AGENTS.has(item.id)) && <optgroup label="Advanced (ontology and pipeline)">{agents.filter(item => !EVERYDAY_AGENTS.has(item.id)).map(item => <option key={item.id} value={item.id}>{item.name || item.id}</option>)}</optgroup>}</select></label>
    {agent && <p>{agents.find(item => item.id === agent)?.description} {agents.find(item => item.id === agent)?.registration_status}</p>}
    {agents.find(item => item.id === agent)?.system_prompt && <details><summary>Agent instructions from the catalog</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{agents.find(item => item.id === agent).system_prompt}</pre></details>}
    </div>
    {agent !== 'kpi-decision-assistant' && <div className="eif-agent-task">
    <label>Task <textarea aria-label="Recommendation task" placeholder="Describe what you need in plain words…" rows={4} maxLength={8000} disabled={busy} value={task} onChange={event => { reset(); setTask(event.target.value); }} /></label>
    <label>Source attachment (for import tasks)<input type="file" disabled={busy} onChange={event => { reset(); setAttachment(event.target.files?.[0] || null); }} /></label>
    <button disabled={busy || !agent || !task.trim()} onClick={() => operate('suggest')}>Get recommendation</button>
    </div>}
    </div>
    {agent === 'kpi-decision-assistant' && <Suspense fallback={<p role="status">Loading the KPI assistant…</p>}><KpiAssistant /></Suspense>}
    <details className="eif-saved-recommendation" open={!!savedId}><summary>Open a saved recommendation</summary>
    <label>Saved recommendation ID <input aria-label="Saved recommendation ID" value={savedId} disabled={busy} onChange={event => { reset(); setSavedId(event.target.value); }} /></label>
    <button disabled={busy || !savedId.trim()} onClick={() => { setProposal(null); setReviewed(false); operate('reload'); }}>Load saved recommendation</button>
    </details>
    {agent !== 'kpi-decision-assistant' && agents.find(item => item.id === agent)?.approval_required !== true && <ReadGoalPanel key={taskBookmarkKey(agent, pageTaskContext(context || {}), task)} agent={agent} task={task} context={context} />}
    {proposal && <div>{proposal.status !== 'failed' && <section aria-label="Proposed business action"><h4>{typeof proposal.action_summary?.title === 'string' ? proposal.action_summary.title : 'Review proposed action'}</h4>{typeof proposal.action_summary?.description === 'string' && <p>{proposal.action_summary.description}</p>}<p>{task || proposal.prompt_details?.user_request || 'Review this proposal for the selected source and version.'}</p><p>{proposal.action_summary?.mutates === true ? 'This action can change records and requires the applicable authorization.' : proposal.action_summary?.mutates === false ? 'This action reads evidence; it does not authorize publication.' : 'Review the exact scope before authorizing execution.'}</p></section>}<details><summary>Technical review details</summary>{proposal.status === 'failed' ? <p role="alert">Recommendation failed ({proposal.failure_status}). Review the retained prompt below; no action can be executed.</p> : <><strong>Proposed tool: {proposal.command.tool_id}</strong><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{JSON.stringify({ ...proposal.command.inputs, ...(proposal.command.inputs?.file ? { file: { filename: proposal.command.inputs.file.filename, content_type: proposal.command.inputs.file.content_type, content: 'User-supplied attachment; binary content hidden' } } : {}) }, null, 2)}</pre></>}
      <details><summary>Prompt details</summary>{proposal.prompt_details ? <><p>Model: {proposal.prompt_details.model} · Prompt version: {proposal.prompt_details.prompt_version}</p><h4>User request</h4><pre style={{ whiteSpace: 'pre-wrap' }}>{proposal.prompt_details.user_request}</pre><h4>System instructions</h4><pre style={{ whiteSpace: 'pre-wrap' }}>{proposal.prompt_details.system_prompt}</pre><details><summary>Full model user prompt and tool context</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{proposal.prompt_details.user_prompt}</pre></details></> : <p>This older recommendation has no retained prompt snapshot.</p>}</details>
      </details>{proposal.status !== 'failed' && <>{needsApprover && <p>An approver is required for this execution. Connect the required service access in Admin.</p>}<p>Approval identity: <output aria-label="Recommendation approval identity">{actor || 'Verified from your connection when execution is requested'}</output></p>
      <label><input type="checkbox" checked={reviewed} disabled={busy} onChange={event => setReviewed(event.target.checked)} />I reviewed the proposed action and inputs</label>
      <button disabled={busy || !reviewed} onClick={() => operate('execute')}>Execute reviewed recommendation</button></>}
    </div>}
    {busy && <><button onClick={reset}>Stop waiting</button><p>Stopping the wait does not undo an execution. Inspect agent telemetry before retrying a write.</p></>}
    {message && <p role="status">{message}</p>}
    {execution?.status === 'completed' && execution.result != null && <section aria-label="Agent result"><h4>Result</h4><p>{resultSummary(execution.result)}</p><AgentResultTable key={execution.run_id} result={execution.result} /><details><summary>Technical data</summary><pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere', maxHeight: 320, overflow: 'auto' }}>{JSON.stringify(execution.result, null, 2)}</pre></details></section>}
    {execution && <><button onClick={() => {
      try { sessionStorage.setItem('eif:admin-tab', 'agents'); sessionStorage.setItem('eif:inspect-agent-run', JSON.stringify({ run_id: execution.run_id, execution_kind: execution.execution_kind, status: execution.status })); } catch { /* navigation remains available */ }
      window.dispatchEvent(new CustomEvent('eif:inspect-agent-run', {detail:execution}));
      window.location.hash = '#/admin';
    }}>{execution.execution_kind === 'workflow' ? 'Inspect workflow execution' : 'Inspect standalone execution'}</button><TaskProgress run={execution} kind={execution.execution_kind === 'workflow' ? 'workflow' : 'tool'} /></>}
    </div>
  </section>;
}
