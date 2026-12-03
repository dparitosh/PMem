import React, { useCallback, useEffect, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';

const api = agenticAPI.changeIntelligence;
const STEPS = ['Intake', 'Snapshot', 'ImpactAnalysis', 'RiskAssessment', 'ScenarioSolve', 'ConflictReview', 'Validation'];
const ACTION_STATUS = { verified: 'Written and confirmed by reread', written: 'Written, not yet confirmed', unknown: 'Outcome unknown (reread on retry)', failed: 'Failed', not_started: 'Not started (depends on an earlier action)', pending: 'Pending' };
const STEP_LABEL = { Intake: 'Intake', Snapshot: 'Snapshot', ImpactAnalysis: 'Impact analysis', RiskAssessment: 'Risk assessment', ScenarioSolve: 'Scenario solve', ConflictReview: 'Conflict review', Validation: 'Validation' };
const STATE_LABEL = { AnalystReview: 'Analyst review', CCBReview: 'CCB review', Approved: 'Approved', WriteBack: 'Writing back', Released: 'Released', Blocked: 'Blocked', ...STEP_LABEL };
const STATE_CLASS = { Released: 'pass', Approved: 'pass', Blocked: 'fail', CCBReview: 'unknown', AnalystReview: 'unknown' };

function AgentRecommendation({ record, onAsk, busy }) {
  if (!record) return <section className="change-impact__agent" aria-label="AI agent recommendation"><h4>AI agent recommendation</h4><p className="eif-panel__meta">{busy ? 'The recommendation agent is reviewing the evidence…' : 'Not requested yet.'}</p></section>;
  const model = record.model?.name ? `${record.model.name} (${record.model.provider})` : record.model?.provider;
  return <section className="change-impact__agent" aria-label="AI agent recommendation">
    <h4>AI agent recommendation</h4>
    <p className="eif-panel__meta">Model {model}. The agent reasons over the ontology impact, risk findings, conflicts and scenarios. Its choice is used only if it is a valid, submittable option and every reason cites evidence; costs and quantities always come from the calculation engine.</p>
    {record.accepted ? <p><span className="golden-config__outcome golden-config__outcome--pass">Accepted</span> {record.agrees_with_engine ? 'The agent agrees with the calculation engine.' : `The agent chose ${record.final} instead of the engine's ${record.engine_choice}.`}</p>
      : <div className="change-impact__warning">Agent proposal not used: {record.problems.join(' ')} The calculation engine's choice stands.</div>}
    {record.rationale.length > 0 && <ul className="change-impact__claims">{record.rationale.map(reason => <li key={reason.text}>{reason.text} {reason.evidence.map(id => <span key={id} className="change-impact__cite">[{id}]</span>)}</li>)}</ul>}
    {record.ccb_attention.length > 0 && <div><strong>For the CCB's attention</strong><ul className="change-impact__claims">{record.ccb_attention.map(item => <li key={item}>{item}</li>)}</ul></div>}
    <div className="golden-config__actions"><button type="button" className="eif-button eif-button--secondary" disabled={busy} onClick={onAsk}>{busy ? 'Asking…' : 'Ask the agent again'}</button></div>
  </section>;
}

function Briefing({ workflowId, state }) {
  const [brief, setBrief] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(narrate => {
    setBusy(true); setError('');
    return api.briefing(workflowId, narrate).then(response => setBrief(response.data)).catch(failure => setError(apiErrorMessage(failure))).finally(() => setBusy(false));
  }, [workflowId]);
  useEffect(() => { load(false); }, [load, state]);
  if (error) return <p role="alert">{error}</p>;
  if (!brief) return null;
  const evidence = Object.fromEntries(brief.evidence.map(e => [e.id, e]));
  return <section className="change-impact__briefing" aria-label="Briefing">
    <h4>Briefing</h4>
    <p className="eif-panel__meta">Every statement cites the evidence it rests on. An optional language-model summary is shown only when all its citations check out.</p>
    <ul className="change-impact__claims">{brief.claims.map(claim => <li key={claim.text}>{claim.text} {claim.evidence.map(id => <abbr key={id} title={`${evidence[id]?.kind} ${evidence[id]?.ref}: ${evidence[id]?.detail}`} className="change-impact__cite">[{id}]</abbr>)}</li>)}</ul>
    <details><summary>Evidence ({brief.evidence.length})</summary>
      <ol className="change-impact__evidence">{brief.evidence.map(e => <li key={e.id}><strong>{e.id}</strong> {e.kind} {e.ref}: {e.detail}</li>)}</ol>
    </details>
    <div className="golden-config__actions">
      <button type="button" className="eif-button eif-button--secondary" disabled={busy} onClick={() => load(true)}>{busy ? 'Writing…' : 'Write summary with the language model'}</button>
    </div>
    {brief.narrative.source === 'llm' && <p className="eif-panel__meta">Written by {brief.narrative.model?.name} ({brief.narrative.model?.provider}); every citation checked.</p>}
    {brief.narrative.source === 'llm' && <blockquote className="change-impact__narrative">{brief.narrative.text}</blockquote>}
    {brief.narrative.llm_rejected && <div className="change-impact__warning">Language-model summary not used: {brief.narrative.llm_rejected.join(' ')}</div>}
  </section>;
}

export function Transfer({ workflow, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [executions, setExecutions] = useState(null);
  const key = getCredentialProfile('PROJECT_APPROVAL_TOKEN');
  const idempotencyKey = workflow.transfer?.idempotency_key || `xfer-${workflow.id}-${workflow.scenario}`;
  const load = useCallback(() => api.executions(workflow.id).then(response => setExecutions(response.data)).catch(failure => setError(apiErrorMessage(failure))), [workflow.id]);
  useEffect(() => { if (workflow.transfer) load(); }, [load, workflow.transfer, workflow.state]);
  const transfer = async () => {
    setBusy(true); setError('');
    try { await api.transfer(workflow.id, idempotencyKey, key); } catch (failure) { setError(apiErrorMessage(failure)); }
    try { onChanged((await api.workflow(workflow.id)).data); } finally { setBusy(false); }
  };
  const retry = workflow.state === 'Blocked' && workflow.blocked?.step === 'WriteBack';
  return <section className="change-impact__transfer" aria-label="Write-back">
    <h4>Write-back to PLM (sandbox)</h4>
    <p className="eif-panel__meta">Each action reads a fresh copy, checks it against the analysis, writes with If-Match and rereads to confirm. A changed resource stops the transfer and voids the approval. Retrying with the same request key never repeats an action that already took effect.</p>
    {retry && <div className="change-impact__incomplete"><strong>Write-back blocked</strong><p>{workflow.blocked.reason}</p></div>}
    {!key && <div className="change-impact__warning">Enter your personal project approval key under Change Control › Approval matrix settings to write back.</div>}
    {(workflow.state === 'Approved' || retry) && <div className="golden-config__actions">
      <button type="button" className="eif-button" disabled={busy || !key} onClick={transfer}>{busy ? 'Writing…' : retry ? 'Retry write-back' : 'Write back approved plan'}</button>
      <span className="eif-panel__meta">Request key {idempotencyKey}</span>
    </div>}
    {error && <p role="alert">{error}</p>}
    {executions?.transfer && <div className="golden-config__table-wrap"><table className="golden-config__table">
      <caption>Actions and reconciliation ({executions.transfer.status}, attempt {executions.transfer.attempts})</caption>
      <thead><tr><th scope="col">Action</th><th scope="col">Site</th><th scope="col">Status</th><th scope="col">In PLM now</th><th scope="col">Reconciled</th></tr></thead>
      <tbody>{executions.reconciliation.map(row => <tr key={row.action}>
        <td>{row.kind === 'release_change' ? 'Release change' : 'Set effectivity and disposition'}</td><td>{row.site || '—'}</td>
        <td>{ACTION_STATUS[row.status] || row.status}</td><td>{row.in_plm ? 'Yes' : 'No'}</td><td>{row.reconciled ? 'Yes' : 'No'}</td>
      </tr>)}</tbody>
    </table></div>}
    {executions?.r09 && <p>R09: <span className={`golden-config__outcome golden-config__outcome--${executions.r09.outcome === 'PASS' ? 'pass' : executions.r09.outcome === 'FAIL' ? 'fail' : 'not_applicable'}`}>{executions.r09.outcome.replaceAll('_', ' ').toLowerCase()}</span> {executions.r09.explanation}</p>}
  </section>;
}

function Review({ workflow, onChanged }) {
  const [scenario, setScenario] = useState(null);
  const [reason, setReason] = useState('');
  const [accept, setAccept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  useEffect(() => { api.scenario(workflow.scenario).then(response => setScenario(response.data)).catch(failure => setError(apiErrorMessage(failure))); }, [workflow.scenario, workflow.state]);
  const act = async action => {
    setBusy(true); setError(''); setMessage('');
    try { await action(); onChanged((await api.workflow(workflow.id)).data); } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  if (!scenario) return error ? <p role="alert">{error}</p> : null;
  const validation = workflow.steps.Validation?.output || {};
  const pending = (scenario.submissions || []).filter(s => s.status === 'submitted').slice(-1)[0];
  const r08 = scenario.rules.find(r => r.rule === 'R08');
  const key = getCredentialProfile('PROJECT_APPROVAL_TOKEN');
  const decide = decision => act(async () => {
    const response = (await api.ccbDecision(scenario.id, { decision, plan_hash: pending.plan_hash, reason: reason.trim(), accept_findings: accept }, key)).data;
    setMessage(`${decision === 'approve' ? 'Approved' : 'Rejected'} by ${response.reviewer}; plan hash ${response.plan_hash.slice(0, 16)}…`);
  });
  return <section className="change-impact__review" aria-label="Review and approval">
    <h4>Recommended plan</h4>
    <p>Scenario {scenario.id} version {scenario.version}: {Object.entries(scenario.effectivity_by_site).map(([site, day]) => `${site} ${day}`).join(', ')}, total {scenario.cost_total.amount == null ? 'unknown' : Number(scenario.cost_total.amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {scenario.cost_total.currency}.
      {r08 && <> R08: <span className={`golden-config__outcome golden-config__outcome--${r08.outcome === 'PASS' ? 'pass' : r08.outcome === 'FAIL' ? 'fail' : 'not_applicable'}`}>{r08.outcome.replaceAll('_', ' ').toLowerCase()}</span> {r08.explanation}</>}
    </p>
    {workflow.state === 'AnalystReview' && <div className="golden-config__actions">
      {!validation.submittable && <div className="change-impact__incomplete"><strong>Not submittable</strong><ul>{(validation.blockers || []).map(b => <li key={b}>{b}</li>)}</ul></div>}
      <button type="button" className="eif-button" disabled={busy || !validation.submittable} onClick={() => act(async () => {
        const submitted = (await api.submitScenario(scenario.id, scenario.version, {})).data;
        setMessage(`Submitted to the CCB. Plan hash ${submitted.plan_hash.slice(0, 16)}…`);
      })}>Submit to CCB</button>
      <span className="eif-panel__meta">To change the plan, open the scenario in the workbench above; any change voids earlier submissions and approvals.</span>
    </div>}
    {workflow.state === 'CCBReview' && pending && <div className="change-impact__ccb">
      <p className="eif-panel__meta">Submitted by {pending.submitted_by} at {pending.at}. You are deciding on plan hash <code>{pending.plan_hash}</code>. Agents cannot approve.</p>
      {!key && <div className="change-impact__warning">Enter your personal project approval key under Change Control › Approval matrix settings to decide.</div>}
      {validation.open_findings?.length > 0 && <label className="change-impact__ack"><input type="checkbox" checked={accept} onChange={event => setAccept(event.target.checked)} /> I accept the open findings: {validation.open_findings.join(', ')}</label>}
      <label className="eif-field"><span>Decision reason</span><textarea value={reason} onChange={event => setReason(event.target.value)} rows={2} maxLength={600} /></label>
      <div className="golden-config__actions">
        <button type="button" className="eif-button" disabled={busy || !key || reason.trim().length < 3} onClick={() => decide('approve')}>Approve this plan</button>
        <button type="button" className="eif-button eif-button--secondary" disabled={busy || !key || reason.trim().length < 3} onClick={() => decide('reject')}>Reject</button>
      </div>
    </div>}
    {message && <p className="change-impact__complete" role="status">{message}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export default function ChangeWorkflow({ ecoId, sites, workflow: controlled, onWorkflow }) {
  const [internal, setInternal] = useState(null);
  const workflow = controlled !== undefined ? controlled : internal;
  const setWorkflow = onWorkflow || setInternal;
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async action => {
    setBusy(true); setError('');
    try { setWorkflow((await action()).data); } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const start = () => run(() => api.startWorkflow({ change_order: ecoId, sites }));
  const [asking, setAsking] = useState(false);
  const ask = useCallback(async id => {
    setAsking(true);
    try { await api.recommend(id); setWorkflow((await api.workflow(id)).data); } catch (failure) { setError(apiErrorMessage(failure)); } finally { setAsking(false); }
  }, []);
  const needsAgent = controlled === undefined && workflow?.state === 'AnalystReview' && !workflow.agent_recommendation;  // the page asks when it owns the workflow
  useEffect(() => { if (needsAgent) ask(workflow.id); }, [needsAgent, workflow?.id, ask]);
  return <section className="eif-panel change-impact__workflow" aria-label="Agent workflow and CCB">
    <h3>Agent workflow and change control board</h3>
    <p className="eif-panel__meta">Agents run the analysis steps with checkpoints, bounded retries and a bounded conflict revision loop. They only read and calculate; approval is a CCB member's decision with a personal key, bound to the exact plan hash.</p>
    <div className="golden-config__actions">
      <button type="button" className="eif-button" disabled={busy} onClick={start}>{busy && !workflow ? 'Running…' : workflow ? 'Start a new workflow' : 'Run agent workflow'}</button>
      {workflow && <span className={`golden-config__outcome golden-config__outcome--${STATE_CLASS[workflow.state] || 'not_applicable'}`}>{STATE_LABEL[workflow.state] || workflow.state}</span>}
      {workflow && <span className="eif-panel__meta">{workflow.id}</span>}
    </div>
    {error && <p role="alert">{error}</p>}
    {workflow?.state === 'Blocked' && workflow.blocked?.step !== 'WriteBack' && <div className="change-impact__incomplete"><strong>Blocked at {STEP_LABEL[workflow.blocked.step]}</strong><p>{workflow.blocked.reason}</p>
      <button type="button" className="eif-button" disabled={busy} onClick={() => run(() => api.resumeWorkflow(workflow.id))}>Resume from checkpoint</button></div>}
    {workflow && <div className="golden-config__table-wrap"><table className="golden-config__table">
      <caption>Steps</caption>
      <thead><tr><th scope="col">Step</th><th scope="col">Agent</th><th scope="col">Attempts</th><th scope="col">Status</th></tr></thead>
      <tbody>{STEPS.map(step => {
        const record = workflow.steps[step];
        const status = !record ? 'Not started' : record.completed_at ? 'Checkpointed' : record.error ? `Failed: ${record.error}` : 'Running';
        return <tr key={step}><td>{STEP_LABEL[step]}</td><td>{record?.agent || '—'}</td><td>{record?.attempts ?? 0} of {workflow.limits.max_retries + 1}</td><td>{status}</td></tr>;
      })}</tbody>
    </table></div>}
    {workflow?.revisions > 0 && <p className="eif-panel__meta">Conflict review revised the recommendation {workflow.revisions} of at most {workflow.limits.max_revisions} time(s).</p>}
    {workflow && workflow.state !== 'Blocked' && STEPS.every(step => workflow.steps[step]?.completed_at) && <Briefing workflowId={workflow.id} state={workflow.state} />}
    {workflow?.scenario && ['AnalystReview', 'CCBReview', 'Approved'].includes(workflow.state) && <AgentRecommendation record={workflow.agent_recommendation} busy={asking} onAsk={() => ask(workflow.id)} />}
    {workflow?.scenario && ['AnalystReview', 'CCBReview', 'Approved'].includes(workflow.state) && <Review workflow={workflow} onChanged={setWorkflow} />}
    {workflow?.scenario && (['Approved', 'WriteBack', 'Released'].includes(workflow.state) || workflow.blocked?.step === 'WriteBack') && <Transfer workflow={workflow} onChanged={setWorkflow} />}
  </section>;
}
