import React, { useEffect, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import './GoldenConfigPage.css';
import './ChangeImpactPage.css';

const api = agenticAPI.changeIntelligence;
const KIND_LABEL = { NC: 'Nonconformance', PR: 'Problem report', CAPA: 'CAPA' };
const CATEGORY_LABEL = { material: 'Material', method: 'Method / process', machine: 'Machine', measurement: 'Measurement', design: 'Design', people: 'People', environment: 'Environment' };
const STATUS_CLASS = { supported: 'fail', possible: 'unknown', 'ruled out': 'pass' };

function Cite({ ids, evidence }) {
  return <>{(ids || []).map(id => { const fact = evidence.find(e => e.id === id); return <div key={id} className="eif-panel__meta" title={fact?.text}>[{id}] {fact ? `${fact.source}: ${fact.text}` : ''}</div>; })}</>;
}

export function ConfirmRca({ result, onConfirmed }) {
  const analysis = result.analysis;
  const cause = id => analysis.causes.find(c => c.id === id)?.statement || '';
  const [occurrence, setOccurrence] = useState(cause(analysis.occurrence_cause));
  const [escape, setEscape] = useState(cause(analysis.escape_point));
  const [note, setNote] = useState('');
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const submit = async event => {
    event.preventDefault();
    const token = getCredentialProfile('PROJECT_APPROVAL_TOKEN') || getCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN');
    if (!token) { setProblem('Connect approval access in Admin before confirming.'); return; }
    setSaving(true); setProblem('');
    try {
      const { data } = await api.confirmRca(result.record.kind, result.record.number,
        { occurrence_cause: occurrence.trim(), escape_point: escape.trim(), review_note: note.trim(), analysis_digest: result.analysis_digest, reviewed }, token);
      onConfirmed(data);
    } catch (failure) { setProblem(apiErrorMessage(failure, 'The root cause could not be confirmed.')); }
    setSaving(false);
  };
  return <form onSubmit={submit} aria-label="Confirm root cause">
    <label className="eif-field"><span>Occurrence cause (why it happened)</span><textarea rows={2} maxLength={1000} value={occurrence} onChange={e => setOccurrence(e.target.value)} /></label>
    <label className="eif-field"><span>Escape point (why it was not caught)</span><textarea rows={2} maxLength={1000} value={escape} onChange={e => setEscape(e.target.value)} /></label>
    <label className="eif-field"><span>Review note (optional)</span><input maxLength={500} value={note} onChange={e => setNote(e.target.value)} /></label>
    <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)} /> I reviewed these causes and their evidence</label>
    <div className="golden-config__actions"><button type="submit" className="eif-button" disabled={saving || !reviewed || (occurrence.trim().length < 10 && escape.trim().length < 10)}>{saving ? 'Confirming…' : 'Confirm root cause'}</button></div>
    {problem && <p role="alert">{problem}</p>}
  </form>;
}

export function RcaResult({ result, onConfirmed }) {
  const { analysis, evidence } = result;
  return <section className="eif-panel change-impact__result" aria-live="polite">
    <h3>{KIND_LABEL[result.record.kind]} {result.record.number}: {result.record.title}</h3>
    <p className="eif-panel__meta">State {result.record.state || 'unknown'} · parts {result.record.parts.join(', ') || 'none'}{result.record.lots.length ? ` · lot ${result.record.lots.join(', ')}` : ''} · {evidence.length} evidence items · analysed {localTime(result.created_at)}</p>
    {!result.accepted && <p role="status">{result.error || `The agent's draft was not used: ${result.problems.join(' ')}`} The evidence below is complete; review it directly.</p>}
    {analysis && <>
      <h4>Problem statement</h4><p>{analysis.problem_statement.text}</p><Cite ids={analysis.problem_statement.evidence} evidence={evidence} />
      <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
        <caption>Candidate causes</caption>
        <thead><tr><th scope="col">Cause</th><th scope="col">Category</th><th scope="col">Status</th><th scope="col">Why</th><th scope="col">Evidence for</th><th scope="col">Evidence against</th><th scope="col">Check to confirm</th></tr></thead>
        <tbody>{analysis.causes.map(c => <tr key={c.id}>
          <th scope="row">{c.id}{c.id === analysis.occurrence_cause && <><br /><strong>Occurrence cause</strong></>}{c.id === analysis.escape_point && <><br /><strong>Escape point</strong></>}<br /><span className="eif-panel__meta">{c.statement}</span></th>
          <td>{CATEGORY_LABEL[c.category] || c.category}</td>
          <td><span className={`golden-config__outcome golden-config__outcome--${STATUS_CLASS[c.status] || 'unknown'}`}>{c.status}</span></td>
          <td>{c.why_chain.length ? <ol>{c.why_chain.map(w => <li key={w}>{w}</li>)}</ol> : '—'}</td>
          <td><Cite ids={c.evidence_for} evidence={evidence} /></td><td><Cite ids={c.evidence_against} evidence={evidence} /></td>
          <td>{c.check || '—'}</td></tr>)}</tbody>
      </table></div>
      {analysis.gaps.length > 0 && <><h4>Evidence still needed</h4><ul>{analysis.gaps.map(g => <li key={g}>{g}</li>)}</ul></>}
      <h4>Confirmation</h4>
      {result.confirmation ? <div>
        {result.confirmation.occurrence_cause && <p><strong>Occurrence cause:</strong> {result.confirmation.occurrence_cause}</p>}
        {result.confirmation.escape_point && <p><strong>Escape point:</strong> {result.confirmation.escape_point}</p>}
        <p className="eif-panel__meta">Confirmed by {result.confirmation.confirmed_by} at {result.confirmation.confirmed_at}.</p>
      </div> : <><p className="eif-panel__meta">The agent's draft is not a finding. A quality reviewer confirms the occurrence cause and escape point.</p><ConfirmRca result={result} onConfirmed={onConfirmed} /></>}
    </>}
    {result.gaps.length > 0 && <><h4>Sources that could not be linked</h4><ul>{result.gaps.map(g => <li key={g}>{g}</li>)}</ul></>}
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Evidence from Windchill and EIF</caption>
      <thead><tr><th scope="col">Id</th><th scope="col">Source</th><th scope="col">Type</th><th scope="col">Fact</th></tr></thead>
      <tbody>{evidence.map(e => <tr key={e.id}><th scope="row">{e.id}</th><td>{e.source}</td><td>{e.kind}</td><td>{e.text}</td></tr>)}</tbody>
    </table></div>
    <p className="eif-panel__meta">Read only: nothing is written to Windchill.</p>
  </section>;
}

const STATUS_TONE = { done: 'pass', waiting: 'unknown', failed: 'fail' };
// Local date and time; a value that is not a date stays as recorded.
const localTime = value => { const date = new Date(value); return value && !Number.isNaN(date.getTime()) ? date.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }) : value; };
const STATUS_TEXT = { done: 'Done', waiting: 'Waiting', failed: 'Failed', not_available: 'Agent not built yet', no_agent_for_state: 'No agent for this state' };

export function ProcessStatus({ onRecords }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api.processStatus({ signal: controller.signal }).then(r => { setData(r.data); onRecords?.(r.data.records); }).catch(f => { if (!controller.signal.aborted) setError(apiErrorMessage(f)); });
    return () => controller.abort();
  }, []);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p role="status">Loading quality process status…</p>;
  const active = data.records.filter(r => r.agent);
  return <section className="eif-panel" aria-label="Quality process">
    <h3>Quality process</h3>
    <p className="eif-panel__meta">{data.enabled ? 'Agents start automatically from the Windchill state of each CAPA and change.' : 'Automatic start is off (WINDCHILL_ORCHESTRATOR_ENABLED). Agents run only when started here.'}</p>
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Records with an agent for their current state</caption>
      <thead><tr><th scope="col">Record</th><th scope="col">State</th><th scope="col">Agent</th><th scope="col">Status</th><th scope="col">Detail</th><th scope="col">Checked</th></tr></thead>
      <tbody>{active.length ? active.map(r => <tr key={`${r.kind}:${r.number}`}><th scope="row">{r.kind === 'CR' ? 'Change' : r.kind} {r.number}<br /><span className="eif-panel__meta">{r.title}</span></th>
        <td>{r.state}</td><td>{r.agent_label}</td><td><span className={`golden-config__outcome golden-config__outcome--${STATUS_TONE[r.status] || 'not_applicable'}`}>{STATUS_TEXT[r.status] || r.status}</span></td><td>{r.detail}</td><td className="is-date">{localTime(r.checked_at) || '—'}</td></tr>)
        : <tr><td colSpan={6}>No CAPA or change is in a state with an agent yet.</td></tr>}</tbody>
    </table></div>
    <details><summary>Which agent runs in which Windchill state</summary>
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption className="eif-visually-hidden">Process stages</caption>
      <thead><tr><th scope="col">Object</th><th scope="col">Windchill state</th><th scope="col">Agent</th><th scope="col">Output</th><th scope="col">Available</th></tr></thead>
      <tbody>{data.rules.map(r => <tr key={r.agent}><th scope="row">{r.kind === 'CR' ? 'Change' : r.kind}</th><td>{r.states.join(', ')}</td><td>{r.label}</td><td>{r.output}</td><td>{r.available ? 'Yes' : 'Not yet'}</td></tr>)}</tbody>
    </table></div>
    </details>
  </section>;
}

const TYPE_LABEL = { containment: 'Containment', correction: 'Correction', corrective: 'Corrective', preventive: 'Preventive' };

export function SolutionResult({ result, onSelected }) {
  const sol = result.solution;
  const causeText = id => result.rca.causes.find(c => c.id === id)?.statement || id;
  const [chosen, setChosen] = useState(sol ? sol.recommendation.options : []);
  const [note, setNote] = useState('');
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const chains = Object.entries(result.bom?.where_used || {}).flatMap(([part, list]) => list.filter(c => c.length > 1).map(c => `${part} → ${c.slice(1).join(' → ')}`));
  const submit = async event => {
    event.preventDefault();
    const token = getCredentialProfile('PROJECT_APPROVAL_TOKEN') || getCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN');
    if (!token) { setProblem('Connect approval access in Admin before selecting.'); return; }
    setSaving(true); setProblem('');
    try { onSelected((await api.selectCapaSolution(result.record.number, { options: chosen, review_note: note.trim(), solution_digest: result.solution_digest, reviewed }, token)).data); }
    catch (failure) { setProblem(apiErrorMessage(failure, 'The options could not be selected.')); }
    setSaving(false);
  };
  return <section className="eif-panel" aria-label="Solution options">
    <h3>Solution options for CAPA {result.record.number}</h3>
    <p className="eif-panel__meta">Built on the {result.rca.confirmed ? 'confirmed' : 'draft (not yet confirmed)'} root cause analysis. Read only: nothing is written to Windchill.</p>
    <h4>Where the affected parts are used (BOM)</h4>
    {chains.length ? <ul>{chains.map(c => <li key={c}>{c}</li>)}</ul> : <p>No product structure found for the affected parts.</p>}
    {!sol && <p role="alert">The agent's draft was not used: {result.error || result.problems.join(' ')}</p>}
    {sol && <>
      <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
        <caption>Options</caption>
        <thead><tr><th scope="col">Option</th><th scope="col">Type</th><th scope="col">Addresses</th><th scope="col">Parts and assemblies</th><th scope="col">Effort / risk</th><th scope="col">Verification</th><th scope="col">Evidence</th></tr></thead>
        <tbody>{sol.options.map(o => <tr key={o.id}><th scope="row">{o.id} {o.title}<br /><span className="eif-panel__meta">{o.description}</span></th>
          <td>{TYPE_LABEL[o.action_type]}</td><td>{o.addresses.map(c => <div key={c}>{c}: {causeText(c)}</div>)}</td><td>{o.parts.join(', ') || '—'}</td>
          <td>{o.effort} / {o.risk}</td><td>{o.verification || '—'}</td><td>{o.evidence.join(', ')}</td></tr>)}</tbody>
      </table></div>
      <p><strong>Recommended:</strong> {sol.recommendation.options.join(', ')}. {sol.recommendation.rationale} ({sol.recommendation.evidence.join(', ')})</p>
      {sol.gaps?.length > 0 && <><h4>Still needed</h4><ul>{sol.gaps.map(g => <li key={g}>{g}</li>)}</ul></>}
      {result.selection ? <p>Selected by {result.selection.selected_by} on {result.selection.selected_at}: {result.selection.options.join(', ')}.</p> :
        <form onSubmit={submit} aria-label="Select options">
          <fieldset><legend>Options to carry out</legend>{sol.options.map(o => <label key={o.id} style={{ display: 'block' }}>
            <input type="checkbox" aria-label={`Select ${o.id}`} checked={chosen.includes(o.id)} onChange={e => setChosen(e.target.checked ? [...chosen, o.id] : chosen.filter(x => x !== o.id))} /> {o.id} {o.title}</label>)}</fieldset>
          <label className="eif-field"><span>Review note (optional)</span><input maxLength={500} value={note} onChange={e => setNote(e.target.value)} /></label>
          <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)} /> I reviewed these options and their evidence</label>
          <div className="golden-config__actions"><button type="submit" className="eif-button" disabled={saving || !reviewed || !chosen.length}>{saving ? 'Selecting…' : 'Select options'}</button></div>
          {problem && <p role="alert">{problem}</p>}
        </form>}
    </>}
  </section>;
}

export function SummaryReport({ result, onApproved }) {
  const r = result.report;
  const [kept, setKept] = useState(r ? r.lessons.map((_, i) => i + 1) : []);
  const [reviewed, setReviewed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState('');
  const cite = ids => ids?.length ? ` (${ids.join(', ')})` : '';
  const submit = async event => {
    event.preventDefault();
    const token = getCredentialProfile('PROJECT_APPROVAL_TOKEN') || getCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN');
    if (!token) { setProblem('Connect approval access in Admin before approving.'); return; }
    setSaving(true); setProblem('');
    try { onApproved((await api.approveSummaryReport(result.record.kind, result.record.number, { lessons: kept, review_note: '', report_digest: result.report_digest, reviewed }, token)).data); }
    catch (failure) { setProblem(apiErrorMessage(failure, 'The report could not be approved.')); }
    setSaving(false);
  };
  return <section className="eif-panel" aria-label="Summary report">
    <h3>{result.title}: {result.record.kind === 'CR' ? 'Change' : 'CAPA'} {result.record.number}</h3>
    <p className="eif-panel__meta">{result.record.title} · {result.record.state}. Read only: nothing is written to Windchill.</p>
    {!r && <p role="alert">The agent's draft was not used: {result.error || result.problems.join(' ')}</p>}
    {r && <>
      <p>{r.summary.text}{cite(r.summary.evidence)}</p>
      {r.sections.map(x => <div key={x.heading}><h4>{x.heading}</h4><p>{x.text}{cite(x.evidence)}</p></div>)}
      <p><strong>Outcome: {r.outcome.value}.</strong> {r.outcome.text}{cite(r.outcome.evidence)}</p>
      {r.gaps?.length > 0 && <><h4>Not shown by the evidence</h4><ul>{r.gaps.map(g => <li key={g}>{g}</li>)}</ul></>}
      {result.approval ? <p>Approved by {result.approval.approved_by} on {result.approval.approved_at}; lessons kept: {result.approval.lessons_kept.join(', ') || 'none'}.</p> :
        <form onSubmit={submit} aria-label="Approve report">
          <fieldset><legend>Lessons learned to keep for later work on the same parts</legend>
            {r.lessons.length ? r.lessons.map((l, i) => <label key={l.lesson} style={{ display: 'block' }}>
              <input type="checkbox" aria-label={`Keep lesson ${i + 1}`} checked={kept.includes(i + 1)} onChange={e => setKept(e.target.checked ? [...kept, i + 1] : kept.filter(x => x !== i + 1))} /> {l.lesson} ({l.parts.join(', ')}){cite(l.evidence)}</label>) : <p>No lessons proposed.</p>}
          </fieldset>
          <label><input type="checkbox" checked={reviewed} onChange={e => setReviewed(e.target.checked)} /> I reviewed this report and its evidence</label>
          <div className="golden-config__actions"><button type="submit" className="eif-button" disabled={saving || !reviewed}>{saving ? 'Approving…' : 'Approve report'}</button></div>
          {problem && <p role="alert">{problem}</p>}
        </form>}
    </>}
    <details><summary>Evidence ({result.evidence.length})</summary><ul>{result.evidence.map(e => <li key={e.id}>{e.id} · {e.source}: {e.text}</li>)}</ul></details>
  </section>;
}

export function SummaryReports({ records }) {
  const [selected, setSelected] = useState('');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const go = async view => {
    const [kind, ...rest] = selected.split(':'); const number = rest.join(':');
    setBusy(true); setError(''); setResult(null);
    try { setResult((await (view ? api.summaryReport(kind, number) : api.runSummaryReport(kind, number))).data); }
    catch (failure) { setError(failure?.response?.status === 404 ? 'No summary report yet for this record.' : apiErrorMessage(failure)); }
    setBusy(false);
  };
  return <>
    <section className="eif-panel ci-command" aria-label="Summary reports">
      <label className="eif-field ci-field"><span>Change or CAPA for a summary report</span>
        <select value={selected} onChange={e => { setSelected(e.target.value); setResult(null); setError(''); }}>
          <option value="">Select a change or CAPA</option>
          {records.map(r => <option key={`${r.kind}:${r.number}`} value={`${r.kind}:${r.number}`}>{r.kind === 'CR' ? 'Change' : 'CAPA'} {r.number} · {r.title} ({r.state})</option>)}
        </select></label>
      <div className="golden-config__actions">
        <button type="button" className="eif-button" disabled={busy || !selected} onClick={() => go(false)}>{busy ? 'Writing…' : 'Write summary report'}</button>
        <button type="button" className="eif-button eif-button--secondary" disabled={busy || !selected} onClick={() => go(true)}>View last report</button>
        <span className="eif-panel__meta">Change summary when a change is Resolved; CAPA summary at Closure. Approved lessons are used by later analyses on the same parts.</span>
      </div>
    </section>
    {error && <p role="alert">{error}</p>}
    {result && <SummaryReport result={result} onApproved={setResult} />}
  </>;
}

export default function RootCauseAnalysis() {
  const [records, setRecords] = useState(null);
  const [selected, setSelected] = useState('');
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [solution, setSolution] = useState(null);
  const [processRecords, setProcessRecords] = useState([]);
  useEffect(() => {
    const controller = new AbortController();
    api.rcaRecords({ signal: controller.signal }).then(response => setRecords(response.data.records))
      .catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);
  const parse = () => { const [kind, ...rest] = selected.split(':'); return [kind, rest.join(':')]; };
  const open = async () => {
    setBusy(true); setError(''); setResult(null);
    try { setResult((await api.rcaAnalysis(...parse())).data); }
    catch (failure) { if (failure?.response?.status === 404) setError('No analysis yet for this record. Run the analysis.'); else setError(apiErrorMessage(failure)); }
    setBusy(false);
  };
  const run = async () => {
    setBusy(true); setError(''); setResult(null);
    try { setResult((await api.runRca(...parse())).data); } catch (failure) { setError(apiErrorMessage(failure)); }
    setBusy(false);
  };
  const solve = async view => {
    setBusy(true); setError(''); setSolution(null);
    const number = parse()[1];
    try { setSolution((await (view ? api.capaSolution(number) : api.runCapaSolution(number))).data); }
    catch (failure) { setError(failure?.response?.status === 404 ? 'No solution options yet for this CAPA.' : apiErrorMessage(failure)); }
    setBusy(false);
  };
  const isCapa = selected.startsWith('CAPA:');
  if (!records) return error ? <p role="alert">{error}</p> : <p role="status">Loading quality records from Windchill…</p>;
  return <>
    <section className="eif-panel ci-command">
      <label className="eif-field ci-field"><span>Quality record</span>
        <select value={selected} onChange={e => { setSelected(e.target.value); setResult(null); setSolution(null); setError(''); }}>
          <option value="">Select a nonconformance, problem report or CAPA</option>
          {records.map(r => <option key={`${r.kind}:${r.number}`} value={`${r.kind}:${r.number}`}>{KIND_LABEL[r.kind]} {r.number} · {r.title} ({r.state})</option>)}
        </select></label>
      <div className="golden-config__actions">
        <button type="button" className="eif-button" disabled={busy || !selected} onClick={run}>{busy ? 'Analysing…' : 'Run root cause analysis'}</button>
        <button type="button" className="eif-button eif-button--secondary" disabled={busy || !selected} onClick={open}>View last analysis</button>
        {isCapa && <button type="button" className="eif-button" disabled={busy} onClick={() => solve(false)}>Recommend solutions</button>}
        {isCapa && <button type="button" className="eif-button eif-button--secondary" disabled={busy} onClick={() => solve(true)}>View last options</button>}
        <span className="eif-panel__meta">Reads the record, related quality records and changes, parts, structure, process and measurements, then drafts cited causes for review.</span>
      </div>
    </section>
    {error && <p role="alert">{error}</p>}
    {result && <RcaResult result={result} onConfirmed={setResult} />}
    {solution && <SolutionResult result={solution} onSelected={setSolution} />}
    <SummaryReports records={processRecords} />
    <ProcessStatus onRecords={setProcessRecords} />
  </>;
}
