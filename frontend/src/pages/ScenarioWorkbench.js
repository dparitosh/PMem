import React, { useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';

const api = agenticAPI.changeIntelligence;
const KIND_LABEL = { 'fixed-date': 'Fixed date (from the change)', immediate: 'Immediate', 'use-up': 'Use up old stock', optimized: 'Lowest cost', 'analyst-defined': 'Analyst-defined' };
const STATUS_LABEL = { OPTIMAL: 'Optimal', FEASIBLE: 'Feasible (gap)', INFEASIBLE: 'Infeasible', TIMEOUT_NO_SOLUTION: 'No solution in time' };
const STATUS_CLASS = { OPTIMAL: 'pass', FEASIBLE: 'unknown', INFEASIBLE: 'fail', TIMEOUT_NO_SOLUTION: 'fail' };
const ACTION_LABEL = { cancel: 'Cancel order', transfer: 'Transfer', return: 'Return to supplier', use_as_is: 'Use as is', rework: 'Rework', scrap: 'Scrap' };
const OVERRIDE_ACTIONS = ['return', 'scrap', 'transfer'];

const usd = (amount, currency = 'USD') => (amount === null || amount === undefined ? 'Unknown' : `${Number(amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`);
const percent = gap => (gap === null || gap === undefined ? '—' : `${(Number(gap) * 100).toFixed(2)}%`);

function ScenarioDetail({ scenario, onChanged }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [acknowledge, setAcknowledge] = useState(false);
  const [reason, setReason] = useState('');
  const [cutovers, setCutovers] = useState({});
  const [splits, setSplits] = useState({});
  const currency = scenario.cost_total.currency;
  const act = async action => {
    setBusy(true); setError(''); setMessage('');
    try { await action(); } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const submit = () => act(async () => {
    const response = (await api.submitScenario(scenario.id, scenario.version, { acknowledge_gap: acknowledge })).data;
    setMessage(`Submitted for review. Plan hash ${response.plan_hash.slice(0, 16)}…`);
    onChanged((await api.scenario(scenario.id)).data);
  });
  const override = event => {
    event.preventDefault();
    const changes = scenario.entries.filter(entry => entry.plan).map(entry => {
      const change = { site: entry.site, item: entry.item };
      if (cutovers[entry.site]) change.cutover = cutovers[entry.site];
      const own = splits[entry.site];
      if (own) change.allocations = Object.entries(own).flatMap(([bucket, actions]) => Object.entries(actions).filter(([, quantity]) => quantity !== '' && Number(quantity) > 0).map(([action, quantity]) => ({ bucket, action, quantity: Number(quantity) })));
      return change;
    }).filter(change => change.cutover || change.allocations);
    if (!changes.length) { setError('Change a cutover date or a disposition first.'); return; }
    act(async () => {
      const updated = (await api.overrideScenario(scenario.id, scenario.version, { reason: reason.trim(), changes })).data;
      setMessage(`Saved as version ${updated.version}. Costs were recalculated${scenario.submissions?.some(s => s.status === 'submitted') ? ' and the earlier submission is no longer valid' : ''}.`);
      setReason(''); setCutovers({}); setSplits({}); onChanged(updated);
    });
  };
  const setSplit = (site, bucket, action, value) => setSplits(current => ({ ...current, [site]: { ...(current[site] || {}), [bucket]: { ...((current[site] || {})[bucket] || {}), [action]: value } } }));
  const latest = (scenario.submissions || []).slice(-1)[0];
  return <section className="eif-panel change-impact__scenario" aria-label={`Scenario ${scenario.id}`}>
    <h3>{KIND_LABEL[scenario.kind] || scenario.kind} · version {scenario.version}</h3>
    <div className="change-impact__scenario-facts">
      <span className={`golden-config__outcome golden-config__outcome--${STATUS_CLASS[scenario.solver_status]}`}>{STATUS_LABEL[scenario.solver_status]}</span>
      <span>Optimality gap {percent(scenario.optimality_gap)}</span>
      <strong>Total {usd(scenario.cost_total.amount, currency)}</strong>
      <span className="eif-panel__meta">Rates {scenario.cost_total.rate_version}</span>
    </div>
    {scenario.violated_constraints.length > 0 && <div className="change-impact__incomplete"><strong>Violated constraints</strong><ul>{scenario.violated_constraints.map(v => <li key={v}>{v}</li>)}</ul></div>}
    {scenario.unknowns.length > 0 && <div className="change-impact__incomplete"><strong>Unknown costs or data (block submission)</strong><ul>{scenario.unknowns.map(v => <li key={v}>{v}</li>)}</ul></div>}
    {scenario.entries.map(entry => <article key={`${entry.item}-${entry.site}`} className="change-impact__site">
      <header><strong>{entry.site} · {entry.item}</strong>
        <span className="eif-panel__meta">{entry.plan ? `Cutover ${entry.plan.cutover} (change says ${entry.fixed_effectivity})` : STATUS_LABEL[entry.solver_status]} · {entry.evaluated} of {entry.candidates} weeks searched</span></header>
      {!entry.plan ? <ul>{(entry.violated_constraints || []).map(v => <li key={v}>{v}</li>)}</ul> : <>
        <dl className="change-impact__facts">
          <div><dt>Old stock left at cutover</dt><dd>{entry.plan.quantities.left_at_cutover} EA</dd></div>
          <div><dt>Old revision short before cutover</dt><dd>{entry.plan.quantities.old_revision_short_before_cutover} EA</dd></div>
          <div><dt>Shortage (unit-weeks)</dt><dd>{entry.plan.shortage_unit_weeks}</dd></div>
          <div><dt>Quantities balance</dt><dd>{entry.plan.conservation.balanced ? `Yes: ${entry.plan.conservation.available} available = ${entry.plan.conservation.consumed} used + ${entry.plan.conservation.dispositioned} dispositioned` : 'No'}</dd></div>
        </dl>
        <div className="golden-config__table-wrap"><table className="golden-config__table">
          <caption>Disposition</caption>
          <thead><tr><th scope="col">Source</th><th scope="col">Action</th><th scope="col">Quantity</th><th scope="col">Unit rate</th><th scope="col">Evidence</th></tr></thead>
          <tbody>{entry.plan.allocations.length ? entry.plan.allocations.map(a => <tr key={`${a.bucket}-${a.action}-${a.to_site || ''}`}>
            <td>{a.bucket}</td><td>{ACTION_LABEL[a.action] || a.action}{a.to_site ? ` to ${a.to_site}` : ''}</td><td>{a.quantity} {a.uom}</td><td>{usd(a.unit_rate, currency)}</td><td>{a.evidence}</td>
          </tr>) : <tr><td colSpan={5}>Nothing left to disposition.</td></tr>}</tbody>
        </table></div>
        <div className="golden-config__table-wrap"><table className="golden-config__table">
          <caption>Cost ledger</caption>
          <thead><tr><th scope="col">Category</th><th scope="col">Quantity</th><th scope="col">Unit rate</th><th scope="col">Amount</th><th scope="col">Basis</th></tr></thead>
          <tbody>{entry.plan.ledger.map((line, index) => <tr key={index}><td>{line.category}</td><td>{line.quantity}</td><td>{usd(line.unit_rate, currency)}</td><td>{usd(line.amount, currency)}</td><td>{line.basis}</td></tr>)}
            <tr className="change-impact__total"><td colSpan={3}>Site total</td><td>{usd(entry.plan.cost_total, currency)}</td><td /></tr></tbody>
        </table></div>
        {entry.plan.notes.map(note => <p key={note} className="eif-panel__meta">{note}</p>)}
        {entry.pareto?.length > 0 && <details><summary>Trade-offs: cost, cutover date and shortage ({entry.pareto.length} options none of which is worse on all three)</summary>
          <div className="golden-config__table-wrap"><table className="golden-config__table">
            <caption>Non-dominated cutover options</caption>
            <thead><tr><th scope="col">Cutover</th><th scope="col">Cost</th><th scope="col">Shortage (unit-weeks)</th></tr></thead>
            <tbody>{entry.pareto.map(p => <tr key={p.cutover} className={p.cutover === entry.plan.cutover ? 'is-cutover' : ''}><td>{p.cutover}{p.cutover === entry.plan.cutover ? ' (chosen)' : ''}</td><td>{usd(p.cost_total, currency)}</td><td>{p.shortage_unit_weeks}</td></tr>)}</tbody>
          </table></div></details>}
      </>}
    </article>)}
    <div className="golden-config__table-wrap"><table className="golden-config__table">
      <caption>Scenario rules</caption>
      <thead><tr><th scope="col">Rule</th><th scope="col">Outcome</th><th scope="col">Finding</th></tr></thead>
      <tbody>{scenario.rules.map(rule => <tr key={rule.rule}><td>{rule.rule}</td>
        <td><span className={`golden-config__outcome golden-config__outcome--${rule.outcome === 'PASS' ? 'pass' : 'fail'}`}>{rule.outcome === 'PASS' ? 'Pass' : 'Fail'}</span></td>
        <td>{rule.explanation}{rule.evidence.length > 0 && <ul className="change-impact__evidence">{rule.evidence.map(e => <li key={e}>{e}</li>)}</ul>}</td></tr>)}</tbody>
    </table></div>
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    {scenario.entries.some(entry => entry.plan) && <details className="change-impact__override">
      <summary>Override this scenario</summary>
      <form onSubmit={override}>
        <p className="eif-panel__meta">Your change is checked, the costs are recalculated, and it is saved as a new version. Any earlier submission is invalidated.</p>
        {scenario.entries.filter(entry => entry.plan).map(entry => <fieldset key={entry.site} className="golden-config__domain--multi">
          <legend>{entry.site}</legend>
          <label className="eif-field"><span>Cutover date</span><input type="date" value={cutovers[entry.site] || ''} onChange={event => setCutovers({ ...cutovers, [entry.site]: event.target.value })} /></label>
          {(entry.plan.pool || []).map(bucket => <div key={bucket.bucket} className="change-impact__split">
            <span>{bucket.bucket}: {bucket.quantity} EA must be fully allocated</span>
            {OVERRIDE_ACTIONS.map(action => <label key={action} className="eif-field"><span>{ACTION_LABEL[action]}</span>
              <input type="number" min="0" max={bucket.quantity} value={splits[entry.site]?.[bucket.bucket]?.[action] ?? ''} onChange={event => setSplit(entry.site, bucket.bucket, action, event.target.value)} /></label>)}
          </div>)}
        </fieldset>)}
        <label className="eif-field"><span>Reason (recorded with your name)</span>
          <textarea value={reason} minLength={5} maxLength={600} rows={2} required onChange={event => setReason(event.target.value)} /></label>
        <div className="golden-config__actions"><button type="submit" className="eif-button eif-button--secondary" disabled={busy || reason.trim().length < 5}>Save override</button></div>
      </form>
    </details>}
    <div className="golden-config__actions">
      {scenario.solver_status === 'FEASIBLE' && <label className="change-impact__ack"><input type="checkbox" checked={acknowledge} onChange={event => setAcknowledge(event.target.checked)} /> I accept the {percent(scenario.optimality_gap)} optimality gap</label>}
      <button type="button" className="eif-button" disabled={busy} onClick={submit}>Submit for review</button>
      {latest && <span className="eif-panel__meta">Last submission: version {latest.version}, {latest.status}, plan hash {latest.plan_hash.slice(0, 16)}…</span>}
    </div>
  </section>;
}

export default function ScenarioWorkbench({ runId }) {
  const [scenarios, setScenarios] = useState(null);
  const [selected, setSelected] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const solve = async () => {
    setBusy(true); setError('');
    try {
      const items = (await api.solveScenarios(runId)).data.items;
      setScenarios(items);
      setSelected((items.find(s => s.kind === 'optimized') || items[0])?.id || '');
    } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const replace = updated => setScenarios(current => current.map(s => (s.id === updated.id ? updated : s)));
  const chosen = scenarios?.find(s => s.id === selected);
  return <section className="eif-panel change-impact__workbench" aria-label="Scenarios">
    <h3>Scenarios</h3>
    <p className="eif-panel__meta">Compare cutover strategies and how left-over old stock is handled. Costs are deterministic; unknown costs stay unknown and block submission.</p>
    <div className="golden-config__actions"><button type="button" className="eif-button" disabled={busy || !runId} onClick={solve}>{busy ? 'Solving…' : scenarios ? 'Solve again' : 'Solve scenarios'}</button></div>
    {error && <p role="alert">{error}</p>}
    {scenarios && <div className="golden-config__table-wrap"><table className="golden-config__table">
      <caption>Scenario comparison</caption>
      <thead><tr><th scope="col">Scenario</th><th scope="col">Solver</th><th scope="col">Cutover by site</th><th scope="col">Total cost</th><th scope="col">Shortage (unit-weeks)</th><th scope="col"><span className="eif-visually-hidden">Open</span></th></tr></thead>
      <tbody>{scenarios.map(s => <tr key={s.id} className={s.id === selected ? 'is-selected' : ''}>
        <td>{KIND_LABEL[s.kind] || s.kind}</td>
        <td><span className={`golden-config__outcome golden-config__outcome--${STATUS_CLASS[s.solver_status]}`}>{STATUS_LABEL[s.solver_status]}</span></td>
        <td>{Object.entries(s.effectivity_by_site).map(([site, day]) => `${site} ${day}`).join(', ') || '—'}</td>
        <td>{usd(s.cost_total.amount, s.cost_total.currency)}</td>
        <td>{s.entries.every(e => e.plan) ? s.entries.reduce((sum, e) => sum + e.plan.shortage_unit_weeks, 0) : 'Unknown'}</td>
        <td><button type="button" className="change-impact__link" aria-pressed={s.id === selected} onClick={() => setSelected(s.id)}>Open</button></td>
      </tr>)}</tbody>
    </table></div>}
    {chosen && <ScenarioDetail key={`${chosen.id}-${chosen.version}`} scenario={chosen} onChanged={replace} />}
  </section>;
}
