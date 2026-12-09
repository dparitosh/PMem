import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { NpiChangeOrders, RiskEventsView } from './NpiChangeViews';
import './GoldenConfigPage.css';

const OUTCOME_LABEL = { PASS: 'Pass', FAIL: 'Fail', UNKNOWN: 'Not enough evidence', NOT_APPLICABLE: 'Not applicable', ADVISORY: 'Advisory' };
const GATE_LABEL = { GO: 'Go', NO_GO: 'No go', CONDITIONAL_GO: 'Conditional go', INSUFFICIENT_EVIDENCE: 'Insufficient evidence' };
const today = () => new Date().toISOString().slice(0, 10);

function outcomeClass(outcome) {
  return `golden-config__outcome golden-config__outcome--${String(outcome || 'unknown').toLowerCase()}`;
}

/** Choose options for one domain: a dropdown for single choice, checkboxes when several are allowed. */
function DomainChoice({ domain, selected, onChange, disabled }) {
  const chosen = domain.options.filter(option => selected.includes(option.id)).map(option => option.id);
  const replace = next => onChange(domain, next);
  if (domain.max === 1) {
    return <label className="eif-field golden-config__domain">
      <span>{domain.label}{domain.min > 0 ? '' : ' (optional)'}</span>
      <select value={chosen[0] || ''} disabled={disabled} onChange={event => replace(event.target.value ? [event.target.value] : [])}>
        <option value="">{domain.min > 0 ? `Choose ${domain.label.toLowerCase()}` : 'None'}</option>
        {domain.options.map(option => <option key={option.id} value={option.id} title={option.id}>{option.definition_name} · rev {option.definition_revision}</option>)}
      </select>
    </label>;
  }
  return <fieldset className="golden-config__domain golden-config__domain--multi" disabled={disabled}>
    <legend>{domain.label} <small>({domain.min}–{domain.max})</small></legend>
    {domain.options.map(option => <label key={option.id} title={option.id}>
      <input type="checkbox" checked={chosen.includes(option.id)}
        onChange={event => replace(event.target.checked ? [...chosen, option.id] : chosen.filter(id => id !== option.id))} />
      {option.definition_name} · rev {option.definition_revision}
    </label>)}
  </fieldset>;
}

function optionName(platform, id) {
  for (const domain of platform?.domains || []) {
    const option = domain.options.find(item => item.id === id);
    if (option) return option.definition_name;
  }
  return id;
}

function AssessmentResult({ result, platform, onApply }) {
  const { assessment, explanation, repairs, combined_repairs: combined, feasible_space: space } = result;
  const recommendation = assessment.recommendation || {};
  const findings = [...(assessment.findings || [])].sort((a, b) => (a.order || 0) - (b.order || 0));
  const failing = findings.filter(item => item.outcome === 'FAIL' || item.outcome === 'UNKNOWN');
  return <section className="eif-panel golden-config__result" aria-live="polite" aria-label="Assessment result">
    <div className="golden-config__gate">
      <span className={`golden-config__gate-badge golden-config__gate-badge--${String(recommendation.recommendation || '').toLowerCase()}`}>
        {GATE_LABEL[recommendation.recommendation] || recommendation.recommendation || 'No recommendation'}
      </span>
      <div>
        <strong>{recommendation.stage || 'Release gate'}</strong>
        <p className="eif-panel__meta">{recommendation.authorization}</p>
      </div>
      <div className="golden-config__gate-facts">
        <span>{explanation.feasible ? 'Configuration is buildable' : 'Configuration is not buildable'}</span>
        <span>{space} valid configurations for this platform and market</span>
      </div>
    </div>
    <ol className="golden-config__stages" aria-label="Rule stages">
      {Object.entries(assessment.stages || {}).map(([stage, state]) => <li key={stage} className={outcomeClass(state === 'passed' ? 'pass' : state === 'failed' ? 'fail' : 'unknown')}>{stage}: {state}</li>)}
    </ol>
    {failing.length > 0 && <p><strong>Needs attention:</strong> {failing.map(item => item.rule).join(', ')}</p>}
    {combined?.length > 0 && <div className="golden-config__repairs">
      <h3>Suggested fixes</h3>
      {combined.map((fix, index) => <div key={index} className="golden-config__repair">
        <ul>{fix.changes.map(change => <li key={change.domain}>{change.domain}: {change.from.map(id => optionName(platform, id)).join(', ') || 'none'} → {change.to.map(id => optionName(platform, id)).join(', ') || 'none'}</li>)}</ul>
        <button type="button" className="eif-button eif-button--secondary" onClick={() => onApply(fix.selection)}>Apply this fix</button>
      </div>)}
    </div>}
    {!combined?.length && repairs?.length > 0 && <p className="eif-panel__meta">Conflicting choices: {repairs.map(repair => repair.domain).join(', ')}. No single combined fix was found.</p>}
    <div className="golden-config__table-wrap">
      <table className="golden-config__table">
        <caption>Rule findings ({findings.length})</caption>
        <thead><tr><th scope="col">Rule</th><th scope="col">Stage</th><th scope="col">Severity</th><th scope="col">Outcome</th><th scope="col">Why</th></tr></thead>
        <tbody>{findings.map(item => <tr key={item.rule}>
          <td>{item.rule}</td><td title={item.stage_name}>{item.stage}</td><td>{item.severity}</td>
          <td><span className={outcomeClass(item.outcome)}>{OUTCOME_LABEL[item.outcome] || item.outcome}</span></td>
          <td>{item.explanation}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}

function RulesView() {
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const load = useCallback(() => agenticAPI.goldenConfig.rules().then(response => setCatalog(response.data)).catch(failure => setError(apiErrorMessage(failure))), []);
  useEffect(() => { load(); }, [load]);
  const key = getCredentialProfile('PROJECT_APPROVAL_TOKEN');
  const run = async action => {
    setBusy(true); setMessage(''); setError('');
    try { await action(); await load(); } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const propose = event => {
    event.preventDefault();
    run(async () => { await agenticAPI.goldenConfig.propose(text.trim(), key); setText(''); setMessage('Proposal drafted. A decision reviewer must approve it before it runs.'); });
  };
  const decide = (proposal, decision) => {
    const reason = window.prompt(decision === 'approve' ? 'Reason for approving this rule' : 'Reason for rejecting this rule');
    if (!reason || reason.trim().length < 3) return;
    run(async () => { await agenticAPI.goldenConfig.decide(proposal.id, decision, reason.trim(), key); setMessage(`Proposal ${decision === 'approve' ? 'approved' : 'rejected'}.`); });
  };
  if (error && !catalog) return <p role="alert">{error}</p>;
  if (!catalog) return <p role="status">Loading rules…</p>;
  return <div className="golden-config__rules">
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    <div className="golden-config__table-wrap">
      <table className="golden-config__table">
        <caption>Rules in force ({catalog.rules.length})</caption>
        <thead><tr><th scope="col">Rule</th><th scope="col">Statement</th><th scope="col">Category</th><th scope="col">Severity</th><th scope="col">Status</th></tr></thead>
        <tbody>{catalog.rules.map(rule => <tr key={rule.id}>
          <td>{rule.id}</td><td>{rule.statement}{rule.expressions?.length > 0 && <details><summary>Expressions</summary><ul>{rule.expressions.map(expression => <li key={expression}><code>{expression}</code></li>)}</ul></details>}</td>
          <td>{rule.category}{rule.subcategory ? ` · ${rule.subcategory}` : ''}</td><td>{rule.severity}</td><td>{rule.status}</td>
        </tr>)}</tbody>
      </table>
    </div>
    <section className="eif-panel">
      <h3>Propose a rule</h3>
      {!key && <p className="eif-panel__meta">Enter your personal approval key under Change Control › Approval matrix settings to propose or decide rules.</p>}
      <form onSubmit={propose} className="golden-config__propose">
        <label className="eif-field"><span>Rule in plain language</span>
          <textarea value={text} maxLength={600} rows={3} disabled={busy || !key} onChange={event => setText(event.target.value)} placeholder="e.g. A 65 W charger is not enough for the high-performance SoC" /></label>
        <button type="submit" className="eif-button" disabled={busy || !key || text.trim().length < 5}>{busy ? 'Working…' : 'Draft proposal'}</button>
      </form>
    </section>
    <section className="eif-panel">
      <h3>Proposals ({catalog.proposals.length})</h3>
      {catalog.proposals.length === 0 ? <p className="eif-panel__meta">No rule proposals yet.</p> : <ul className="golden-config__proposals">
        {catalog.proposals.map(proposal => <li key={proposal.id}>
          <div><strong>{proposal.id}</strong> · {String(proposal.status).replace(/_/g, ' ')} · by {proposal.author}</div>
          <p>{proposal.nl_text}</p>{proposal.swrl && <code>{proposal.swrl}</code>}
          {proposal.status === 'awaiting_approval' && <div className="golden-config__actions">
            <button type="button" className="eif-button" disabled={busy || !key} onClick={() => decide(proposal, 'approve')}>Approve</button>
            <button type="button" className="eif-button eif-button--secondary" disabled={busy || !key} onClick={() => decide(proposal, 'reject')}>Reject</button>
          </div>}
        </li>)}
      </ul>}
    </section>
  </div>;
}

export default function GoldenConfigPage() {
  const [view, setView] = useState('assess');
  const [changeFocus, setChangeFocus] = useState('');
  const [model, setModel] = useState(null);
  const [error, setError] = useState('');
  const [platformId, setPlatformId] = useState('');
  const [marketId, setMarketId] = useState('');
  const [selection, setSelection] = useState([]);
  const [date, setDate] = useState(today());
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    agenticAPI.goldenConfig.model({ signal: controller.signal }).then(response => {
      const data = response.data; setModel(data);
      const first = data.platforms[0]; const golden = first?.golden?.[0];
      setPlatformId(first?.id || ''); setMarketId(golden?.market || data.markets[0]?.id || ''); setSelection(golden?.selection || []);
    }).catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);

  const platform = useMemo(() => model?.platforms.find(item => item.id === platformId), [model, platformId]);
  const goldens = platform?.golden || [];
  const missing = (platform?.domains || []).filter(domain => domain.options.filter(option => selection.includes(option.id)).length < domain.min);

  const choosePlatform = id => {
    const next = model.platforms.find(item => item.id === id); const golden = next?.golden?.[0];
    setPlatformId(id); setSelection(golden?.selection || []); if (golden) setMarketId(golden.market); setResult(null);
  };
  const chooseGolden = id => {
    const golden = goldens.find(item => item.id === id); if (!golden) return;
    setSelection(golden.selection); setMarketId(golden.market); setResult(null);
  };
  const changeDomain = (domain, ids) => {
    const own = new Set(domain.options.map(option => option.id));
    setSelection(current => [...current.filter(id => !own.has(id)), ...ids]); setResult(null);
  };
  const assess = async (chosen = selection) => {
    setBusy(true); setError('');
    try { setResult((await agenticAPI.goldenConfig.assess({ platform: platformId, market: marketId, selection: chosen, evaluation_date: date })).data); }
    catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const applyFix = next => { setSelection(next); assess(next); };

  return <div className="golden-config">
    <p className="eif-panel__meta">Check a product configuration against the golden baselines and governed NPI rules. Results are recommendations; release still needs an authorized human approval.</p>
    <div className="golden-config__tabs" role="tablist" aria-label="Golden configuration views">
      {[['assess', 'Configuration check'], ['rules', 'Rules and proposals'], ['changes', 'NPI change orders'], ['events', 'Supplier risk events']].map(([id, label]) =>
        <button key={id} type="button" role="tab" aria-selected={view === id} className={view === id ? 'is-active' : ''} onClick={() => setView(id)}>{label}</button>)}
    </div>
    {error && <p role="alert">{error}</p>}
    {view === 'changes' ? <NpiChangeOrders key={changeFocus} focus={changeFocus} />
      : view === 'events' ? <RiskEventsView onOpenChange={id => { setChangeFocus(id); setView('changes'); }} />
      : view === 'rules' ? <RulesView /> : !model ? (!error && <p role="status">Loading configuration model…</p>) : <>
      <section className="eif-panel">
        <div className="golden-config__row">
          <label className="eif-field"><span>Platform</span>
            <select value={platformId} onChange={event => choosePlatform(event.target.value)}>
              {model.platforms.map(item => <option key={item.id} value={item.id} title={item.id}>{item.name} · rev {item.revision}</option>)}
            </select></label>
          <label className="eif-field"><span>Market</span>
            <select value={marketId} onChange={event => { setMarketId(event.target.value); setResult(null); }}>
              {model.markets.map(item => <option key={item.id} value={item.id} title={`${item.language}, ${item.mains}`}>{item.name}</option>)}
            </select></label>
          <label className="eif-field"><span>Start from golden baseline</span>
            <select value="" onChange={event => chooseGolden(event.target.value)} disabled={!goldens.length}>
              <option value="">{goldens.length ? 'Choose a baseline' : 'No baseline for this platform'}</option>
              {goldens.map(item => <option key={item.id} value={item.id}>{item.id} · rev {item.revision}</option>)}
            </select></label>
          <label className="eif-field"><span>Evaluation date</span>
            <input type="date" value={date} onChange={event => { setDate(event.target.value); setResult(null); }} /></label>
        </div>
      </section>
      <section className="eif-panel">
        <h3>Options</h3>
        <div className="golden-config__domains">
          {platform?.domains.map(domain => <DomainChoice key={domain.id} domain={domain} selected={selection} onChange={changeDomain} disabled={busy} />)}
        </div>
        <div className="golden-config__actions">
          <button type="button" className="eif-button" disabled={busy || !selection.length || missing.length > 0} onClick={() => assess()}>{busy ? 'Assessing…' : 'Assess configuration'}</button>
          {missing.length > 0 && <span className="eif-panel__meta">Choose: {missing.map(domain => domain.label).join(', ')}</span>}
        </div>
      </section>
      {result && <AssessmentResult result={result} platform={platform} onApply={applyFix} />}
    </>}
  </div>;
}
