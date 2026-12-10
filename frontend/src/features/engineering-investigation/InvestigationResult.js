import React, { useState } from 'react';
import { ImpactPaths, RiskDimensions, RuleChecks, riskTally } from '../../pages/ChangeAnalysisPanels';
import EChartPanel from '../../Components/EChartPanel';
import '../../pages/GoldenConfigPage.css';
import '../../pages/ChangeImpactPage.css';

const KIND_LABEL = { DiscontinuationNotice: 'Discontinuation', ProductChangeNotice: 'Product change', SupplyDisruption: 'Supply disruption' };
const INVESTIGATION_TABS = [['impact', 'Impact'], ['options', 'Options and requirements'], ['evidence', 'Evidence'], ['risk', 'Rules'], ['governance', 'Agents and governance']];
const INVESTIGATION_STAGES = [['impact', 'Impact analysis'], ['evidence', 'Evidence check'], ['options', 'Option validation'], ['ai', 'AI recommendation'], ['ccb', 'Decision for CCB']];
const outcomeClass = outcome => ({ PASS: 'pass', FAIL: 'fail' }[outcome] || 'unknown');
const number = value => (value === null || value === undefined ? 'Unknown' : Number(value).toLocaleString());

/** Impact, options, evidence, rules and agent results of an engineering investigation, in the Change Impact layout. */
export default function InvestigationResult({ result, recommendation, analysis, busy, onAsk, onDecide }) {
  const [tab, setTab] = useState('impact');
  const chosen = recommendation?.accepted ? recommendation.final : result.engine_choice;
  return <section className="eif-panel change-impact__result" aria-live="polite" aria-label="Investigation result">
    <InvestigationSummary result={result} recommendation={recommendation} decision={analysis?.decision} busy={busy} onDecide={onDecide} />
    <ImpactKpis result={result} />
    <EChartPanel title="Corrective options: cost and requirement result" description="Green meets every requirement; red fails at least one. Select a bar to compare options against requirements." height={220}
      option={{ tooltip: { formatter: p => `${p.name}<br/>${p.value} ${result.options[p.dataIndex].cost_unit || ''}<br/>${result.options[p.dataIndex].passes ? 'Meets all requirements' : 'Fails ' + (result.options[p.dataIndex].failed || []).length}` },
        grid: { left: 8, right: 24, top: 16, bottom: 8, containLabel: true }, xAxis: { type: 'category', data: result.options.map(o => o.id) }, yAxis: { type: 'value' },
        series: [{ type: 'bar', barMaxWidth: 48, label: { show: true, position: 'top', formatter: p => (result.options[p.dataIndex].id === chosen ? 'Recommended' : '') },
          data: result.options.map(o => ({ value: o.cost || 0, itemStyle: { color: o.passes ? '#176b45' : '#b42318', opacity: o.id === chosen ? 1 : 0.7 } })) }] }}
      onSelect={() => setTab('options')} />
    <div className="golden-config__tabs ci-tabs" role="tablist" aria-label="Analysis categories">
      {INVESTIGATION_TABS.map(([id, label]) => <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? 'is-active' : ''} onClick={() => setTab(id)}>{label}</button>)}
    </div>
    <div role="tabpanel" aria-label={INVESTIGATION_TABS.find(([id]) => id === tab)[1]}>
      {tab === 'impact' && <ImpactTab result={result} />}
      {tab === 'options' && <OptionsTab result={result} chosen={chosen} />}
      {tab === 'evidence' && <EvidenceTab result={result} />}
      {tab === 'risk' && <RuleChecks rules={result.rules} />}
      {tab === 'governance' && <AgentTab recommendation={recommendation} busy={busy} onAsk={onAsk} />}
    </div>
    <p className="eif-panel__meta">Analysis as of {result.as_of} ({result.evidence_mode} data). Read-only: the decision for CCB and any change object stay with engineering.</p>
  </section>;
}

function Completeness({ complete, missing }) {
  if (complete) return <p className="change-impact__complete">All source data was available for this analysis.</p>;
  return <div className="change-impact__incomplete" role="status">
    <strong>Incomplete: some source data is missing.</strong> Figures that depend on it are shown as Unknown, never as zero.
    <ul>{(missing || []).map(item => <li key={item}>{item}</li>)}</ul>
  </div>;
}

function ImpactTab({ result }) {
  const items = result.affected_items || [];
  return <div className="change-impact__result">
    <Completeness complete={result.complete} missing={result.missing} />
    {result.triggered_by?.length > 0 && <p>Triggered by {result.triggered_by.map(event => `${event.id} (${KIND_LABEL[event.kind] || event.kind})`).join(', ')}</p>}
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Affected items</caption>
      <thead><tr><th scope="col">Item</th><th scope="col">Change</th><th scope="col">From</th><th scope="col">To</th><th scope="col">Used in</th><th scope="col">Golden baselines to reassess</th><th scope="col">Structure paths</th><th scope="col">Warnings</th></tr></thead>
      <tbody>{items.map(item => <tr key={item.id}>
        <th scope="row">{item.id}</th>
        <td>{item.change_type === 'replace' ? 'Replace part' : item.old?.class === 'Process' ? 'Revise process' : 'Revise part'}</td>
        <td><VersionCell version={item.old} /></td>
        <td><VersionCell version={item.new} /></td>
        <td>{item.where_used?.length ? item.where_used.map(use => `${use.platform} (${use.option} ×${use.quantity})`).join(', ') : 'No released platform'}</td>
        <td>{item.affected_baselines?.length ? item.affected_baselines.map(b => `${b.baseline} rev ${b.revision}`).join(', ') : 'None'}</td>
        <td>{item.graph_impact ? item.graph_impact.total : '—'}</td>
        <td>{item.warnings?.length ? item.warnings.map(warning => <p key={warning} className="change-impact__warning">{warning}</p>) : '—'}{item.disposition_hint && <p className="eif-panel__meta">Disposition note: {item.disposition_hint}</p>}</td>
      </tr>)}</tbody>
    </table></div>
    {items.map(item => <ImpactPaths key={item.id} graph={item.graph_impact} title={`${item.id}: where the old revision is used (ontology paths)`} />)}
  </div>;
}

function VersionCell({ version }) {
  if (!version) return '—';
  return <><strong>{version.name || version.definition}</strong><br /><span>Rev {version.revision}{version.class ? ` · ${version.class}` : ''}</span>
    {version.sources?.length > 0 && <><br /><span className="eif-panel__meta">Source: {version.sources.map(source => `${source.supplier} (${source.status})`).join(', ')}</span></>}</>;
}

function OptionsTab({ result, chosen }) {
  const requirements = result.options[0]?.checks || [];
  // Option rows are built from the same requirement list, so each row has one cell per requirement.
  return <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
    <caption>Corrective options validated against the allocated requirements</caption>
    <thead><tr><th scope="col">Option</th><th scope="col">Cost</th><th scope="col">Lead time</th><th scope="col">Proposed part</th>
      {requirements.map(req => <th key={req.requirement} scope="col">{req.title}<br /><span className="eif-panel__meta">{req.operator} {req.limit} {req.unit}</span></th>)}
      <th scope="col">Past case</th><th scope="col">Result</th></tr></thead>
    <tbody>{result.options.map(option => <tr key={option.id} className={option.id === chosen ? 'is-cutover' : ''}>
      <th scope="row">{option.id}<br /><span className="eif-panel__meta">{option.title}</span></th>
      <td>{option.cost ?? 'Unknown'} {option.cost_unit || ''}</td><td>{option.lead_time ?? 'Unknown'} {option.lead_time_unit || ''}</td>
      <td>{option.proposed_part ? option.proposed_part.name : '—'}</td>
      {(option.checks || []).map(check =><td key={check.requirement}><span className={`golden-config__outcome golden-config__outcome--${outcomeClass(check.outcome)}`}>{check.measured ?? 'No evidence'}</span></td>)}
      <td>{option.historical ? `${option.historical.id}: ${option.historical.status}` : '—'}</td>
      <td><span className={`golden-config__outcome golden-config__outcome--${option.passes ? 'pass' : 'fail'}`}>{option.passes ? 'Meets all' : `Fails ${(option.failed || []).length}`}</span>{option.id === chosen && <strong> · recommended</strong>}</td>
    </tr>)}</tbody>
  </table></div>;
}

function EvidenceTab({ result }) {
  return <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
    <caption>Investigation evidence</caption>
    <thead><tr><th scope="col">Evidence</th><th scope="col">Type</th><th scope="col">Lot</th><th scope="col">Value</th><th scope="col">Result</th></tr></thead>
    <tbody>{result.evidence.map(item => <tr key={item.id}><th scope="row">{item.id}<br /><span className="eif-panel__meta">{item.title}</span></th>
      <td>{item.class}</td><td>{item.lot || '—'}</td><td>{item.value ?? '—'}</td><td>{item.result || '—'}</td></tr>)}</tbody>
  </table></div>;
}

function AgentTab({ recommendation, busy, onAsk }) {
  return <div className="change-impact__result">
    <p className="eif-panel__meta">The agent reasons over the ontology impact, requirement checks, past cases and rule findings. Its pick is used only if it is a listed option that meets every requirement and every reason cites evidence.</p>
    <button type="button" className="eif-button eif-button--secondary" disabled={busy} onClick={onAsk}>{busy ? 'Asking the AI agent…' : recommendation ? 'Ask the AI agent again' : 'Ask the AI agent'}</button>
    {recommendation?.assessments?.length > 0 && <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Assessment of each option</caption>
      <thead><tr><th scope="col">Option</th><th scope="col">Assessment</th><th scope="col">Evidence</th></tr></thead>
      <tbody>{recommendation.assessments.map(item => <tr key={item.option}><th scope="row">{item.option}</th><td>{item.assessment}</td>
        <td>{item.evidence.map(id => { const ev = recommendation.evidence.find(e => e.id === id); return <div key={id} className="eif-panel__meta">[{id}] {ev ? ev.text : ''}</div>; })}</td></tr>)}</tbody>
    </table></div>}
    {recommendation && <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>AI agent reasons ({recommendation.accepted ? `accepted: ${recommendation.final}` : 'not used'})</caption>
      <thead><tr><th scope="col">Reason</th><th scope="col">Evidence</th></tr></thead>
      <tbody>{recommendation.rationale.map(reason => <tr key={reason.text}><td>{reason.text}</td>
        <td>{reason.evidence.map(id => { const item = recommendation.evidence.find(e => e.id === id); return <div key={id} className="eif-panel__meta">[{id}] {item ? item.text : ''}</div>; })}</td></tr>)}
        {!recommendation.accepted && <tr><td colSpan={2}>{recommendation.problems.join(' ')}</td></tr>}</tbody>
    </table></div>}
  </div>;
}

function ImpactKpis({ result }) {
  const items = result.affected_items || [];
  const paths = items.reduce((sum, item) => sum + (item.graph_impact?.total || 0), 0);
  const baselines = new Set(items.flatMap(item => (item.affected_baselines || []).map(b => `${b.baseline}@${b.revision}`))).size;
  const sites = new Set(items.flatMap(item => (item.effectivity || []).map(e => e.site))).size;
  const counts = result.rules?.counts || {};
  const highRisk = items.reduce((sum, item) => sum + riskTally(item.risk).high, 0);
  const tiles = [
    ['Affected items', items.length, ''],
    ['Structure paths (ontology)', paths, ''],
    ['Golden baselines to reassess', baselines, baselines ? 'warn' : ''],
    ['Sites in scope', sites, ''],
    ['Open rule findings', (counts.FAIL || 0) + (counts.UNKNOWN || 0), (counts.FAIL || 0) ? 'bad' : ''],
    ['High supplier risks', highRisk, highRisk ? 'bad' : ''],
    ['Source data', result.complete ? 'Complete' : `${(result.missing || []).length} missing`, result.complete ? 'good' : 'warn'],
  ];
  return <div className="ci-kpis" role="list" aria-label="Impact at a glance">
    {tiles.map(([label, value, tone]) => <div key={label} role="listitem" className={`ci-kpi ${tone ? `ci-kpi--${tone}` : ''}`}><strong>{value}</strong><span>{label}</span></div>)}
  </div>;
}

function DecisionForm({ options, defaultOption, busy, onDecide }) {
  const [option, setOption] = useState(defaultOption);
  const [rationale, setRationale] = useState('');
  return <form className="ci-decide" aria-label="Record engineering decision" onSubmit={event => { event.preventDefault(); onDecide(option, rationale.trim()); }}>
    <label className="eif-field"><span>Chosen option</span>
      <select value={option} onChange={event => setOption(event.target.value)}>
        {options.map(item => <option key={item.id} value={item.id}>{item.id}</option>)}
      </select></label>
    <label className="eif-field"><span>Rationale (optional)</span>
      <textarea rows={2} maxLength={1000} value={rationale} onChange={event => setRationale(event.target.value)} /></label>
    <button type="submit" className="eif-button" disabled={busy || !option}>Record engineering decision</button>
  </form>;
}

function InvestigationSummary({ result, recommendation, decision, busy, onDecide }) {
  const eco = result.change_order || result.change || {};
  const chosenId = recommendation?.accepted ? recommendation.final : result.engine_choice;
  const chosen = result.options.find(option => option.id === chosenId);
  const failing = (result.rules?.rules || []).filter(rule => rule.outcome === 'FAIL' || rule.outcome === 'UNKNOWN');
  const done = { impact: true, evidence: true, options: result.options.length > 0, ai: Boolean(recommendation), ccb: false };
  const current = INVESTIGATION_STAGES.find(([id]) => !done[id])?.[0];
  const verdict = !chosen ? { tone: 'bad', text: 'No option meets every requirement' }
    : !recommendation ? { tone: 'warn', text: 'Options validated: waiting for the AI agent' }
      : { tone: 'warn', text: 'Ready for analyst review and decision for CCB' };
  return <section className="ci-decision" aria-label="Decision summary">
    <header className="ci-decision__head">
      <div>
        <span className="eif-panel__meta">Decision summary</span>
        <h3>{eco.id || 'Engineering investigation'}{eco.title ? ` · ${eco.title}` : ''}</h3>
        {(eco.organization || eco.reason) && <p className="eif-panel__meta">{eco.organization} {eco.reason}</p>}
      </div>
      <span className={`ci-verdict ci-verdict--${verdict.tone}`}>{verdict.text}</span>
    </header>
    <ol className="ci-stepper" aria-label="Decision progress">
      {INVESTIGATION_STAGES.map(([id, label]) => { const status = done[id] ? 'done' : id === current ? 'current' : 'pending';
        return <li key={id} className={`ci-stepper__step ci-stepper__step--${status}`} aria-current={status === 'current' ? 'step' : undefined}>
          <span className="ci-stepper__dot" aria-hidden="true" />{label}<span className="eif-visually-hidden"> ({status})</span></li>; })}
    </ol>
    <div className="ci-decision__grid">
      <div className="ci-decision__card">
        <h4>Recommended option</h4>
        {chosen ? <>
          <p className="ci-big">{chosen.id}</p>
          <p>{chosen.title}</p>
          <p className="eif-panel__meta">{chosen.cost ?? 'Unknown'} {chosen.cost_unit || ''} · lead time {chosen.lead_time ?? 'Unknown'} {chosen.lead_time_unit || ''} · meets {(chosen.checks || []).length} of {(chosen.checks || []).length} requirements</p>
          {decision ? <p className="eif-panel__meta">Engineering decision recorded by {decision.decided_by} on {String(decision.decided_at).slice(0, 10)}: {decision.option}{decision.rationale ? ` — ${decision.rationale}` : ''}</p>
            : onDecide && <DecisionForm options={result.options} defaultOption={chosen.id} busy={busy} onDecide={onDecide} />}
          {!decision && result.recorded_decision?.option && <p className="eif-panel__meta">Recorded engineering decision {result.recorded_decision.id}: {result.recorded_decision.option === chosen.id ? 'same option' : result.recorded_decision.option}</p>}
        </> : <p className="eif-panel__meta">No option passes every requirement.</p>}
      </div>
      <div className="ci-decision__card">
        <h4>AI agent</h4>
        {!recommendation ? <p className="eif-panel__meta">Waiting for the recommendation agent…</p> : <>
          <p><span className={`ci-chip ci-chip--${recommendation.accepted ? 'pass' : 'unknown'}`}>{recommendation.accepted ? (recommendation.agrees_with_engine ? 'Agrees with the engine' : 'Changed the pick') : 'Not used'}</span></p>
          <ul className="ci-reasons">{recommendation.rationale.slice(0, 3).map(reason => <li key={reason.text}>{reason.text}</li>)}</ul>
          {!recommendation.accepted && <p className="eif-panel__meta">{recommendation.problems.join(' ')}</p>}
        </>}
      </div>
      <div className="ci-decision__card">
        <h4>Needs attention</h4>
        <ul className="ci-attention">
          {failing.slice(0, 4).map(rule => <li key={rule.rule}><span className={`ci-chip ci-chip--${rule.outcome === 'FAIL' ? 'fail' : 'unknown'}`}>{rule.rule}</span> {rule.explanation}</li>)}
          {(recommendation?.ccb_attention || []).slice(0, 2).map(item => <li key={item}><span className="ci-chip ci-chip--unknown">CCB</span> {item}</li>)}
          {!failing.length && !(recommendation?.ccb_attention || []).length && <li>Nothing open.</li>}
        </ul>
      </div>
    </div>
    <p className="ci-next"><strong>Next step:</strong> {chosen ? `Confirm ${chosen.id} by controlled testing, then raise the change for the decision for CCB.` : 'Revise the options: none meets every requirement.'}</p>
  </section>;
}
