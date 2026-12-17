import React, { useEffect, useState } from 'react';
import RecommendationsWorkspace from "../features/recommendations/RecommendationsWorkspace.js";
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { getCredentialProfile } from '../services/serviceAuth';
import { ImpactPaths, RuleChecks } from './ChangeAnalysisPanels';
import MappingProfilePanel from './MappingProfilePanel';
import { RcaResult, SolutionResult } from './RootCauseAnalysis';
import { Outcome } from './ChangeOutcome';
import EChartPanel from '../Components/EChartPanel';
import { ImpactKpis, InvestigationSummary } from './ChangeDecision';
import './GoldenConfigPage.css';
import './ChangeImpactPage.css';

const api = agenticAPI.changeIntelligence;
export
const KIND_LABEL = { DiscontinuationNotice: 'Discontinuation', ProductChangeNotice: 'Product change', SupplyDisruption: 'Supply disruption' };
export function Completeness({ complete, missing }) {
  if (complete) return <p className="change-impact__complete">All source data was available for this analysis.</p>;
  return <div className="change-impact__incomplete" role="status">
    <strong>Incomplete: some source data is missing.</strong> Figures that depend on it are shown as Unknown, never as zero.
    <ul>{(missing || []).map(item => <li key={item}>{item}</li>)}</ul>
  </div>;
}

export function VersionCell({ version }) {
  return <><strong>{version.name || version.definition}</strong><br /><span>Rev {version.revision}{version.class ? ` · ${version.class}` : ''}</span>
    {version.sources?.length > 0 && <><br /><span className="eif-panel__meta">Source: {version.sources.map(source => `${source.supplier} (${source.status})`).join(', ')}</span></>}</>;
}

export function ImpactTab({ result }) {
  const items = result.affected_items;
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
        <td>{item.where_used.length ? item.where_used.map(use => `${use.platform} (${use.option} ×${use.quantity})`).join(', ') : 'No released platform'}</td>
        <td>{item.affected_baselines.length ? item.affected_baselines.map(b => `${b.baseline} rev ${b.revision}`).join(', ') : 'None'}</td>
        <td>{item.graph_impact ? item.graph_impact.total : '—'}</td>
        <td>{item.warnings.length ? item.warnings.map(warning => <p key={warning} className="change-impact__warning">{warning}</p>) : '—'}{item.disposition_hint && <p className="eif-panel__meta">Disposition note: {item.disposition_hint}</p>}</td>
      </tr>)}</tbody>
    </table></div>
    {items.map(item => <ImpactPaths key={item.id} graph={item.graph_impact} title={`${item.id}: where the old revision is used (ontology paths)`} />)}
  </div>;
}

const outcomeClass = outcome => ({ PASS: 'pass', FAIL: 'fail' }[outcome] || 'unknown');

function OptionsTab({ result, chosen }) {
  const requirements = result.options[0]?.checks || [];
  return <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
    <caption>Corrective options validated against the allocated requirements</caption>
    <thead><tr><th scope="col">Option</th><th scope="col">Cost</th><th scope="col">Lead time</th><th scope="col">Proposed part</th>
      {requirements.map(req => <th key={req.requirement} scope="col">{req.title}<br /><span className="eif-panel__meta">{req.operator} {req.limit} {req.unit}</span></th>)}
      <th scope="col">Past case</th><th scope="col">Result</th></tr></thead>
    <tbody>{result.options.map(option => <tr key={option.id} className={option.id === chosen ? 'is-cutover' : ''}>
      <th scope="row">{option.id}<br /><span className="eif-panel__meta">{option.title}</span></th>
      <td>{option.cost} {option.cost_unit}</td><td>{option.lead_time} {option.lead_time_unit}</td>
      <td>{option.proposed_part ? option.proposed_part.name : '—'}</td>
      {option.checks.map(check => <td key={check.requirement}><span className={`golden-config__outcome golden-config__outcome--${outcomeClass(check.outcome)}`}>{check.measured ?? 'No evidence'}</span></td>)}
      <td>{option.historical ? `${option.historical.id}: ${option.historical.status}` : '—'}</td>
      <td><span className={`golden-config__outcome golden-config__outcome--${option.passes ? 'pass' : 'fail'}`}>{option.passes ? 'Meets all' : `Fails ${option.failed.length}`}</span>{option.id === chosen && <strong> · recommended</strong>}</td>
    </tr>)}</tbody>
  </table></div>;
}

export function EscapePointPanel({ result, onConfirmed }) {
  const escape = result.escape_point || {};
  const proposal = escape.proposal || {};
  const confirmation = escape.confirmation;
  const [text, setText] = useState(proposal.text || '');
  const [note, setNote] = useState('');
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  if (confirmation) return <section className="eif-panel" aria-label="Escape point">
    <h4>Escape point (why the defect was not caught)</h4>
    <p>{confirmation.text}</p>
    <p className="eif-panel__meta">Confirmed by {confirmation.confirmed_by} at {confirmation.confirmed_at}{confirmation.edited ? ' (reworded from the proposal)' : ''}. It is now evidence for the decision.</p>
  </section>;
  const submit = async event => {
    event.preventDefault();
    const token = getCredentialProfile('PROJECT_APPROVAL_TOKEN') || getCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN');
    if (!token) { setProblem('Connect approval access in Admin before confirming.'); return; }
    setSaving(true); setProblem('');
    try {
      const { data } = await api.confirmEscapePoint(result.change_order.id, { text: text.trim(), proposal_digest: proposal.digest || null, review_note: note.trim(), reviewed }, token);
      onConfirmed(data);
    } catch (failure) { setProblem(apiErrorMessage(failure, 'The escape point could not be confirmed.')); }
    setSaving(false);
  };
  return <section className="eif-panel" aria-label="Escape point">
    <h4>Escape point (why the defect was not caught)</h4>
    <p className="eif-panel__meta">A permanent correction is recommended only when quality confirms where the defect escaped. {proposal.text ? `Proposed from ${proposal.basis.join(', ')}. ${proposal.question || 'Which inspection, test or review should have caught it, and why did it not?'} Add that before confirming.` : proposal.reason}</p>
    <form onSubmit={submit}>
      <label className="eif-field"><span>Escape point</span>
        <textarea rows={3} maxLength={1000} value={text} onChange={event => setText(event.target.value)} /></label>
      <label className="eif-field"><span>Review note (optional)</span>
        <input maxLength={500} value={note} onChange={event => setNote(event.target.value)} /></label>
      <label><input type="checkbox" checked={reviewed} onChange={event => setReviewed(event.target.checked)} /> I reviewed this escape point and its evidence</label>
      <div className="golden-config__actions">
        <button type="submit" className="eif-button" disabled={saving || !reviewed || text.trim().length < 10}>{saving ? 'Confirming…' : 'Confirm escape point'}</button>
      </div>
    </form>
    {problem && <p role="alert">{problem}</p>}
  </section>;
}

function EvidenceTab({ result, onConfirmed }) {
  return <><EscapePointPanel key={result.escape_point?.proposal?.digest || 'none'} result={result} onConfirmed={onConfirmed} /><div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
    <caption>Investigation evidence</caption>
    <thead><tr><th scope="col">Evidence</th><th scope="col">Type</th><th scope="col">Lot</th><th scope="col">Value</th><th scope="col">Result</th></tr></thead>
    <tbody>{result.evidence.map(item => <tr key={item.id}><th scope="row">{item.id}<br /><span className="eif-panel__meta">{item.title}</span></th>
      <td>{item.class}</td><td>{item.lot || '—'}</td><td>{item.value ?? '—'}</td><td>{item.result || '—'}</td></tr>)}</tbody>
  </table></div></>;
}

function AgentTab({ recommendation, busy, onAsk }) {
  return <div className="change-impact__result">
    <p className="eif-panel__meta">The agent reasons over the ontology impact, requirement checks, past cases and rule findings. Its pick is used only if it is a listed option that meets every requirement and every reason cites evidence.</p>
    <button type="button" className="eif-button eif-button--secondary" disabled={busy} onClick={onAsk}>{busy ? 'Asking the AI agent…' : recommendation ? 'Ask the AI agent again' : 'Ask the AI agent'}</button>
    {recommendation && <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>AI agent reasons ({recommendation.accepted ? `accepted: ${recommendation.final}` : 'not used'})</caption>
      <thead><tr><th scope="col">Reason</th><th scope="col">Evidence</th></tr></thead>
      <tbody>{recommendation.rationale.map(reason => <tr key={reason.text}><td>{reason.text}</td>
        <td>{reason.evidence.map(id => { const item = recommendation.evidence.find(e => e.id === id); return <div key={id} className="eif-panel__meta">[{id}] {item ? item.text : ''}</div>; })}</td></tr>)}
        {!recommendation.accepted && <tr><td colSpan={2}>{recommendation.problems.join(' ')}</td></tr>}</tbody>
    </table></div>}
  </div>;
}

const RECORD_LABEL = { NC: 'Nonconformance', PR: 'Problem report', CAPA: 'CAPA' };
const recordKey = record => `${record.kind}:${record.number}`;
// One list of everything investigated, whatever its source. Keys are prefixed, so numbers cannot collide between sources.
const listed = catalog => [...(catalog?.windchill_changes || []).map(item => ({ ...item, kind: 'CR' })), ...(catalog?.quality_records || [])];

const INVESTIGATION_TABS = [['impact', 'Impact'], ['options', 'Options and requirements'], ['evidence', 'Evidence'], ['risk', 'Rules'], ['governance', 'Agents and governance'], ['mapping', 'Mapping profile']];

export function InvestigationsView({ fixedRecord = '' }) {
  const opened = React.useRef(false);
  const [catalog, setCatalog] = useState(null);
  const [changeId, setChangeId] = useState('');
  const [result, setResult] = useState(null);
  const [recommendation, setRecommendation] = useState(null);
  const [quality, setQuality] = useState(null);
  const [decided, setDecided] = useState(null);
  const [tab, setTab] = useState('impact');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api.investigations({ signal: controller.signal }).then(response => { setCatalog(response.data); const first = listed(response.data)[0]; setChangeId(fixedRecord || (first ? recordKey(first) : response.data.change_orders[0]?.id || '')); })
      .catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);
  const ask = async id => {
    setBusy(true);
    try { setRecommendation((await api.recommendInvestigation(id)).data); } catch (failure) { setError(`AI agent: ${apiErrorMessage(failure)}`); }
    setBusy(false);
  };
  const records = listed(catalog);
  const changes = records.filter(item => item.kind === 'CR');
  const qualityRecords = records.filter(item => item.kind !== 'CR');
  const record = records.find(item => recordKey(item) === changeId);
  const clear = () => { setError(''); setResult(null); setRecommendation(null); setQuality(null); setDecided(null); };
  // A Windchill record already has its results: read what EIF stored, with no model call and no Windchill access.
  const openRecord = async () => {
    setBusy(true); clear();
    try {
      if (record.kind === 'CR') { setDecided((await api.windchillChange(record.number)).data); setBusy(false); return; }
      const [rca, solution] = await Promise.all([api.rcaAnalysis(record.kind, record.number),
        record.options ? api.capaSolution(record.number) : Promise.resolve({ data: null })]);
      setQuality({ rca: rca.data, solution: solution.data });
    } catch (failure) { setError(apiErrorMessage(failure)); }
    setBusy(false);
  };
  const analyze = async () => {
    setBusy(true); clear();
    try { setResult((await api.investigation(changeId)).data); } catch (failure) { setError(apiErrorMessage(failure)); setBusy(false); return; }
    await ask(changeId);
  };
  if (catalog && fixedRecord && record && !opened.current) { opened.current = true; setTimeout(openRecord, 0); }   // inside a change: open it at once
  if (!catalog) return error ? <p role="alert">{error}</p> : <p role="status">Loading engineering investigations…</p>;
  if (fixedRecord && !record) return <p role="status">EIF has no engineering investigation recorded for this change yet.</p>;
  const chosen = recommendation?.accepted ? recommendation.final : result?.engine_choice;
  return <>
    {!fixedRecord && <section className="eif-panel ci-command">
      {!fixedRecord && <div className="golden-config__row ci-command__fields">
        <label className="eif-field ci-field"><span>Engineering investigation</span>
          <select value={changeId} onChange={event => { setChangeId(event.target.value); clear(); }}>
            {!catalog.change_orders.length && !records.length && <option value="">No investigations available</option>}
            {changes.length > 0 && <optgroup label={`Windchill changes (${changes.length})`}>
              {changes.map(item => <option key={recordKey(item)} value={recordKey(item)}>Change {item.number} · {item.title} ({item.disposition})</option>)}
            </optgroup>}
            {qualityRecords.length > 0 && <optgroup label={`Windchill quality records (${qualityRecords.length})`}>
              {qualityRecords.map(item => <option key={recordKey(item)} value={recordKey(item)}>{RECORD_LABEL[item.kind] || item.kind} {item.number} · {item.title} ({item.options ? `${item.options} corrective option${item.options === 1 ? '' : 's'}` : 'causes only'})</option>)}
            </optgroup>}
            {catalog.change_orders.length > 0 && <optgroup label={`Investigations with tested options (${catalog.change_orders.length})`}>
              {catalog.change_orders.map(change => <option key={change.id} value={change.id}>{change.id} · {change.title}{change.evidence_mode === 'synthetic' ? ' (demo data)' : ''}</option>)}
            </optgroup>}
          </select></label>
      </div>}
      <div className="golden-config__actions">
        {record ? <button type="button" className="eif-button" disabled={busy} onClick={openRecord}>{busy ? 'Opening…' : 'Open investigation'}</button>
          : <button type="button" className="eif-button" disabled={busy || !changeId} onClick={analyze}>{busy ? 'Analyzing…' : 'Analyze investigation'}</button>}
        <span className="eif-panel__meta">{record ? 'Shows the result EIF last recorded for this Windchill record. Works while Windchill is offline.'
          : 'Traverses the ontology from the change to impacted parts, the investigation, its options and requirements, then asks the AI agent.'}</span>
      </div>
    </section>}
    {error && <p role="alert">{error}</p>}
    {catalog.problems?.map(problem => <p key={problem} role="status">{problem}</p>)}
    {decided && <section className="eif-panel change-impact__result" aria-label="Change result">
      <h3>Change {decided.number}: {decided.title}</h3>
      <p className="eif-panel__meta">State {decided.windchill_state || 'not recorded'} · parts {decided.affected_parts.join(', ') || 'none'} · EIF change request {decided.eif_change_request || 'not recorded'} · change order {decided.eif_change_order || 'not recorded'} · <a href={`#/changes?change=${encodeURIComponent(decided.number)}`}>Open in Changes</a></p>
      <Outcome change={decided} />
    </section>}
    {quality && <>
      <RcaResult result={quality.rca} onConfirmed={rca => setQuality({ ...quality, rca })} />
      {quality.solution ? <>
        <p className="eif-panel__meta">Cost, lead time and requirement test results are not recorded for these options, so EIF does not rank them against requirements.</p>
        <SolutionResult result={quality.solution} onSelected={solution => setQuality({ ...quality, solution })} />
      </> : <p role="status">No corrective options are recorded for this record yet.{record?.kind === 'CAPA' ? ' Use Root cause analysis, Recommend solutions, when Windchill is available.' : ''}</p>}
    </>}
    {!catalog.change_orders.length && !records.length && <section className="eif-panel" aria-label="Mapping profile"><h3>Map this vocabulary</h3><MappingProfilePanel onApproved={() => window.location.reload()} /></section>}
    {result && <section className="eif-panel change-impact__result" aria-live="polite">
      <InvestigationSummary result={result} recommendation={recommendation} />
      <ImpactKpis result={result} />
      <EChartPanel title="Corrective options: cost and requirement result" description="Green meets every requirement; red fails at least one. Select a bar to compare options against requirements." height={220}
        option={{ tooltip: { formatter: p => `${p.name}<br/>${p.value} ${result.options[p.dataIndex].cost_unit || ''}<br/>${result.options[p.dataIndex].passes ? 'Meets all requirements' : 'Fails ' + result.options[p.dataIndex].failed.length}` },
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
        {tab === 'evidence' && <EvidenceTab result={result} onConfirmed={setResult} />}
        {tab === 'risk' && <RuleChecks rules={result.rules} />}
        {tab === 'governance' && <AgentTab recommendation={recommendation} busy={busy} onAsk={() => ask(changeId)} />}
        {tab === 'mapping' && <MappingProfilePanel onApproved={() => changeId && analyze()} />}
      </div>
      <p className="eif-panel__meta">Analysis as of {result.as_of} ({result.evidence_mode} data) · mapping {result.mapping_profile ? `${result.mapping_profile.id} v${result.mapping_profile.version}, approved by ${result.mapping_profile.decided_by}` : 'built-in role names (no approved profile)'}. Read-only: nothing is written to PLM; the decision for CCB and any change object stay with engineering.</p>
    </section>}
  </>;
}

export default function ChangeImpactPage() {
  // Core change impact starts from a search for any business object in the graph.
  // Vertical modules (for example Computer OEM NPI) add their own change views in their own pages.
  return <div className="golden-config change-impact">
    <p className="eif-panel__meta">Search for the part, assembly or document that changes and review what it affects: assemblies, requirements, processes and the realization chain. Read-only: nothing is written back to PLM or ERP.</p>
    <RecommendationsWorkspace lockedService="change-impact" />
  </div>;
}
