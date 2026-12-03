import React, { useCallback, useEffect, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';

const api = agenticAPI.changeIntelligence;
const STEPS = ['Intake', 'Snapshot', 'ImpactAnalysis', 'RiskAssessment', 'ScenarioSolve', 'ConflictReview', 'Validation'];
const STEP_LABEL = { Intake: 'Intake', Snapshot: 'Snapshot', ImpactAnalysis: 'Impact analysis', RiskAssessment: 'Risk assessment', ScenarioSolve: 'Scenario solve', ConflictReview: 'Conflict review', Validation: 'Validation' };
const STATE_LABEL = { AnalystReview: 'Analyst review', CCBReview: 'CCB review', Approved: 'Approved', Blocked: 'Blocked', ...STEP_LABEL };
const STATE_CLASS = { Approved: 'pass', Blocked: 'fail', CCBReview: 'unknown', AnalystReview: 'unknown' };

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
    {brief.narrative.source === 'llm' && <blockquote className="change-impact__narrative">{brief.narrative.text}</blockquote>}
    {brief.narrative.llm_rejected && <div className="change-impact__warning">Language-model summary not used: {brief.narrative.llm_rejected.join(' ')}</div>}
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
    <p>Scenario {scenario.id} version {scenario.version}: {Object.entries(scenario.effectivity_by_site).map(([site, day]) => `${site} ${day}`).join(', ')}, total {scenario.cost_total.amount ?? 'unknown'} {scenario.cost_total.currency}.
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
    {workflow.state === 'Approved' && <div className="golden-config__actions">
      <button type="button" className="eif-button eif-button--secondary" disabled={busy} onClick={() => act(async () => {
        const check = (await api.writeBackCheck(workflow.id)).data;
        setMessage(check.reason);
      })}>Check baseline before write-back</button>
    </div>}
    {message && <p className="change-impact__complete" role="status">{message}</p>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export default function ChangeWorkflow({ ecoId, sites }) {
  const [workflow, setWorkflow] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async action => {
    setBusy(true); setError('');
    try { setWorkflow((await action()).data); } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const start = () => run(() => api.startWorkflow({ change_order: ecoId, sites }));
  return <section className="eif-panel change-impact__workflow" aria-label="Agent workflow and CCB">
    <h3>Agent workflow and change control board</h3>
    <p className="eif-panel__meta">Agents run the analysis steps with checkpoints, bounded retries and a bounded conflict revision loop. They only read and calculate; approval is a CCB member's decision with a personal key, bound to the exact plan hash.</p>
    <div className="golden-config__actions">
      <button type="button" className="eif-button" disabled={busy} onClick={start}>{busy && !workflow ? 'Running…' : workflow ? 'Start a new workflow' : 'Run agent workflow'}</button>
      {workflow && <span className={`golden-config__outcome golden-config__outcome--${STATE_CLASS[workflow.state] || 'not_applicable'}`}>{STATE_LABEL[workflow.state] || workflow.state}</span>}
      {workflow && <span className="eif-panel__meta">{workflow.id}</span>}
    </div>
    {error && <p role="alert">{error}</p>}
    {workflow?.state === 'Blocked' && <div className="change-impact__incomplete"><strong>Blocked at {STEP_LABEL[workflow.blocked.step]}</strong><p>{workflow.blocked.reason}</p>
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
    {workflow?.scenario && ['AnalystReview', 'CCBReview', 'Approved'].includes(workflow.state) && <Review workflow={workflow} onChanged={setWorkflow} />}
  </section>;
}
