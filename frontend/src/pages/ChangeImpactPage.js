import React, { useCallback, useEffect, useState } from 'react';
import RecommendationsWorkspace from "../features/recommendations/RecommendationsWorkspace.js";
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { ImpactPaths, RiskDimensions, RuleChecks, riskTally } from './ChangeAnalysisPanels';
import ScenarioWorkbench from './ScenarioWorkbench';
import ChangeWorkflow from './ChangeWorkflow';
import { DecisionSummary, ImpactKpis, InvestigationSummary } from './ChangeDecision';
import MappingProfilePanel from './MappingProfilePanel';
import EChartPanel from '../Components/EChartPanel';
import './GoldenConfigPage.css';
import './ChangeImpactPage.css';

const api = agenticAPI.changeIntelligence;
const KIND_LABEL = { DiscontinuationNotice: 'Discontinuation', ProductChangeNotice: 'Product change', SupplyDisruption: 'Supply disruption' };
const number = value => (value === null || value === undefined ? 'Unknown' : Number(value).toLocaleString());
const quantity = (value, uom) => (value === null || value === undefined ? 'Unknown' : `${Number(value).toLocaleString()} ${uom || ''}`.trim());

function Completeness({ complete, missing }) {
  if (complete) return <p className="change-impact__complete">All source data was available for this analysis.</p>;
  return <div className="change-impact__incomplete" role="status">
    <strong>Incomplete: some source data is missing.</strong> Figures that depend on it are shown as Unknown, never as zero.
    <ul>{(missing || []).map(item => <li key={item}>{item}</li>)}</ul>
  </div>;
}

function ImpactTab({ result }) {
  const items = result.affected_items;
  return <div className="change-impact__result">
    <Completeness complete={result.complete} missing={result.missing} />
    {result.triggered_by?.length > 0 && <p>Triggered by {result.triggered_by.map(event => `${event.id} (${KIND_LABEL[event.kind] || event.kind})`).join(', ')}</p>}
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Affected items</caption>
      <thead><tr><th scope="col">Item</th><th scope="col">Change</th><th scope="col">From</th><th scope="col">To</th><th scope="col">Used in</th><th scope="col">Golden baselines to reassess</th><th scope="col">Structure paths</th><th scope="col">Warnings</th></tr></thead>
      <tbody>{items.map(item => <tr key={item.id}>
        <th scope="row">{item.id}</th>
        <td>{item.change_type === 'replace' ? 'Replace part' : 'Revise part'}</td>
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

function VersionCell({ version }) {
  return <><strong>{version.name || version.definition}</strong><br /><span>Rev {version.revision}{version.class ? ` · ${version.class}` : ''}</span>
    {version.sources?.length > 0 && <><br /><span className="eif-panel__meta">Source: {version.sources.map(source => `${source.supplier} (${source.status})`).join(', ')}</span></>}</>;
}

function SupplyTab({ result }) {
  const rows = result.affected_items.flatMap(item => item.effectivity.map(entry => ({ item, entry })));
  return <div className="change-impact__result">
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Effectivity and supply by site</caption>
      <thead><tr><th scope="col">Item</th><th scope="col">Site</th><th scope="col">Cutover (site time)</th><th scope="col">Old revision left at cutover</th><th scope="col">Old revision shortage before cutover</th><th scope="col">New revision first short</th><th scope="col">Old revision orders due after cutover</th><th scope="col">Notes</th></tr></thead>
      <tbody>{rows.map(({ item, entry }) => { const balance = entry.balance; return <tr key={item.id + entry.site}>
        <th scope="row">{item.id}<br /><span className="eif-panel__meta">{item.old.name || item.old.definition} rev {item.old.revision} → {item.new.definition} rev {item.new.revision}</span></th>
        <td>{balance?.site_name || entry.site}</td>
        <td>{entry.from}<br /><span className="eif-panel__meta">{balance?.time_zone || 'time zone unknown'}</span></td>
        <td>{balance ? quantity(balance.old_revision_excess_at_cutover, balance.uom) : 'Unknown'}</td>
        <td>{balance ? quantity(balance.old_revision_shortage_before_cutover === null ? null : Math.abs(balance.old_revision_shortage_before_cutover), balance.uom) : 'Unknown'}</td>
        <td>{balance ? (balance.complete ? (balance.new_revision_first_shortage_week ? `Week of ${balance.new_revision_first_shortage_week}` : 'Not within horizon') : 'Unknown') : 'Unknown'}</td>
        <td>{balance?.old_revision_orders_due_after_cutover.length ? balance.old_revision_orders_due_after_cutover.map(po => `${po.id} (${number(po.quantity)}, due ${po.due}${po.cancellable_until ? `, cancellable until ${po.cancellable_until}` : ''})`).join('; ') : 'None'}</td>
        <td>{[entry.note, ...(entry.missing || []), ...(balance?.notes || [])].filter(Boolean).join(' ') || '—'}</td>
      </tr>; })}</tbody>
    </table></div>
    {rows.filter(({ entry }) => entry.balance).map(({ item, entry }) => <WeeklyBalance key={item.id + entry.site} label={`${item.id} · ${entry.balance.site_name || entry.site}`} balance={entry.balance} />)}
  </div>;
}

function WeeklyBalance({ label, balance }) {
  return <details className="ci-weekly">
    <summary>Weekly balance: {label}</summary>
    <div className="golden-config__table-wrap">
      <table className="golden-config__table change-impact__balance">
        <caption>Projected balance by week ({balance.uom})</caption>
        <thead><tr><th scope="col">Week of</th><th scope="col">Old demand</th><th scope="col">Old receipts</th><th scope="col">Old balance</th><th scope="col">New demand</th><th scope="col">New receipts</th><th scope="col">New balance</th></tr></thead>
        <tbody>{balance.buckets.map(row => <tr key={row.bucket_start} className={row.cutover_in_bucket ? 'is-cutover' : ''}>
          <td>{row.bucket_start}{row.cutover_in_bucket ? ' (cutover)' : ''}</td>
          <td>{number(row.old_demand)}</td><td>{number(row.old_receipts)}</td><td className={row.old_balance < 0 ? 'is-short' : ''}>{number(row.old_balance)}</td>
          <td>{number(row.new_demand)}</td><td>{number(row.new_receipts)}</td><td className={row.new_balance < 0 ? 'is-short' : ''}>{number(row.new_balance)}</td>
        </tr>)}</tbody>
      </table>
    </div>
    {!balance.complete && <p className="eif-panel__meta">Balances above exclude the missing data and are not complete.</p>}
  </details>;
}

function RiskTab({ result }) {
  return <div className="change-impact__result">
    <RuleChecks rules={result.rules} />
    {result.affected_items.filter(item => item.risk).map(item => <RiskDimensions key={item.id} risk={item.risk} />)}
  </div>;
}

const TABS = [['impact', 'Impact'], ['supply', 'Supply and effectivity'], ['risk', 'Risk and rules'], ['scenarios', 'Scenarios'], ['governance', 'Agents and governance']];

function ChangeOrderResult({ result, run, workflow, onWorkflow, ecoId, sites, scenario }) {
  const [tab, setTab] = useState('impact');
  return <section className="eif-panel change-impact__result" aria-live="polite">
    <DecisionSummary result={result} workflow={workflow} scenario={scenario} />
    <ImpactKpis result={result} />
    <div className="golden-config__tabs ci-tabs" role="tablist" aria-label="Analysis categories">
      {TABS.map(([id, label]) => <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? 'is-active' : ''} onClick={() => setTab(id)}>{label}</button>)}
    </div>
    <div role="tabpanel" aria-label={TABS.find(([id]) => id === tab)[1]}>
      {tab === 'impact' && <ImpactTab result={result} />}
      {tab === 'supply' && <SupplyTab result={result} />}
      {tab === 'risk' && <RiskTab result={result} />}
      {tab === 'scenarios' && run && <ScenarioWorkbench key={run.id} runId={run.id} />}
      {tab === 'governance' && <ChangeWorkflow ecoId={ecoId} sites={sites} workflow={workflow} onWorkflow={onWorkflow} />}
    </div>
    <p className="eif-panel__meta">Analysis as of {result.as_of} ({result.evidence_mode} data). Agents only read and calculate; nothing is written to PLM or ERP without a CCB approval and a personal write-back.</p>
  </section>;
}

function ChangeOrdersView({ catalog, focus }) {
  const [ecoId, setEcoId] = useState(focus || catalog.change_orders[0]?.id || '');
  const [sites, setSites] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [run, setRun] = useState(null);
  const [workflow, setWorkflow] = useState(null);
  const [scenario, setScenario] = useState(null);
  const reset = () => { setResult(null); setWorkflow(null); setScenario(null); };
  useEffect(() => { if (focus) { setEcoId(focus); reset(); } }, [focus]);
  const scenarioKey = workflow?.scenario ? `${workflow.scenario}:${workflow.state}` : '';
  useEffect(() => {
    if (!workflow?.scenario || !api.scenario) { setScenario(null); return; }
    api.scenario(workflow.scenario).then(response => setScenario(response.data)).catch(() => setScenario(null));
  }, [scenarioKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const asked = React.useRef('');
  useEffect(() => {
    if (workflow?.state !== 'AnalystReview' || workflow.agent_recommendation || !api.recommend || asked.current === workflow.id) return;
    asked.current = workflow.id;
    api.recommend(workflow.id).then(() => api.workflow(workflow.id)).then(response => setWorkflow(response.data)).catch(failure => setError(`AI agent: ${apiErrorMessage(failure)}`));
  }, [workflow]);
  const analyze = async () => {
    setBusy(true); setError(''); reset();
    try {
      const created = (await api.startRun({ change_order: ecoId, sites })).data;
      setRun(created);
      setResult((await api.runImpact(created.id)).data);
    } catch (failure) { setError(apiErrorMessage(failure)); }
    // Start the agents only after the run is stored: both write the same change state file.
    if (api.startWorkflow) {
      try { setWorkflow((await api.startWorkflow({ change_order: ecoId, sites })).data); } catch (failure) { setError(`Agent workflow: ${apiErrorMessage(failure)}`); }
    }
    setBusy(false);
  };
  const toggleSite = id => { setSites(current => current.includes(id) ? current.filter(site => site !== id) : [...current, id]); reset(); };
  return <>
    <section className="eif-panel ci-command">
      <div className="golden-config__row ci-command__fields">
        <label className="eif-field ci-field"><span>NPI change order</span>
          <select value={ecoId} onChange={event => { setEcoId(event.target.value); reset(); }}>
            {!catalog.change_orders.length && <option value="">No NPI change orders available</option>}
            {catalog.change_orders.map(eco => <option key={eco.id} value={eco.id}>{eco.id} · {eco.title} ({eco.state})</option>)}
          </select></label>
        <div className="ci-field">
          <span id="ci-sites-label">Sites</span>
          <details className="ci-multiselect">
            <summary aria-labelledby="ci-sites-label">{sites.length ? catalog.sites.filter(site => sites.includes(site.id)).map(site => site.name).join(', ') : 'All sites'}</summary>
            <div className="ci-multiselect__menu" role="group" aria-label="Sites (none selected = all)">
              {catalog.sites.map(site => <label key={site.id}><input type="checkbox" checked={sites.includes(site.id)} onChange={() => toggleSite(site.id)} />{site.name}</label>)}
            </div>
          </details>
        </div>
      </div>
      <div className="golden-config__actions">
        <button type="button" className="eif-button" disabled={busy || !ecoId} onClick={analyze}>{busy ? 'Analyzing…' : 'Analyze impact'}</button>
        <span className="eif-panel__meta">Runs the ontology impact analysis and the agent workflow together.{run ? ` Last run ${run.id}.` : ''}</span>
      </div>
    </section>
    {error && <p role="alert">{error}</p>}
    {result && <ChangeOrderResult result={result} run={run} workflow={workflow} onWorkflow={setWorkflow} ecoId={ecoId} sites={sites} scenario={scenario} />}
  </>;
}

const EVENT_TABS = [['impact', 'Impact'], ['exposure', 'Site exposure'], ['risk', 'Supplier risk']];

function EventDetail({ detail, onOpenChange }) {
  const [tab, setTab] = useState('impact');
  const event = detail.event;
  const exposure = detail.site_exposure || [];
  const afterLtb = exposure.filter(row => row.cutover_after_last_time_buy);
  const short = exposure.filter(row => row.old_revision_shortage_before_cutover);
  const tally = riskTally(detail.risk);
  const verdict = !detail.complete ? { tone: 'warn', text: 'Incomplete data: exposure partly unknown' }
    : afterLtb.length ? { tone: 'bad', text: `Cutover after last-time buy at ${afterLtb.map(r => r.site).join(', ')}` }
      : !detail.change_orders.length && detail.where_used.length ? { tone: 'warn', text: 'Used in products; no NPI change order yet' }
        : short.length ? { tone: 'bad', text: 'Old revision runs short before cutover' }
          : { tone: 'good', text: detail.where_used.length ? 'Exposure covered by NPI change orders' : 'No released product uses this part' };
  return <>
    <section className="ci-decision" aria-label="Exposure summary">
      <header className="ci-decision__head">
        <div>
          <span className="eif-panel__meta">Exposure summary</span>
          <h3>{event.id} · {KIND_LABEL[event.kind] || event.kind}</h3>
          <p className="eif-panel__meta">{[event.supplier, event.definition && `${event.definition} rev ${event.revision}`, event.effective_from && `effective ${event.effective_from}`, event.last_time_buy && `last-time buy ${event.last_time_buy}`].filter(Boolean).join(' · ')}</p>
        </div>
        <span className={`ci-verdict ci-verdict--${verdict.tone}`}>{verdict.text}</span>
      </header>
      {event.summary && <p>{event.summary}</p>}
      <div className="ci-kpis" role="list" aria-label="Exposure at a glance">
        {[['Platforms using the part', new Set(detail.where_used.map(u => u.platform)).size, ''],
          ['Golden baselines affected', detail.affected_baselines.length, detail.affected_baselines.length ? 'warn' : ''],
          ['NPI change orders raised', detail.change_orders.length, detail.change_orders.length ? 'good' : detail.where_used.length ? 'warn' : ''],
          ['Sites exposed', new Set(exposure.map(r => r.site)).size, ''],
          ['Cutover after last-time buy', afterLtb.length, afterLtb.length ? 'bad' : ''],
          ['High supplier risks', tally.high, tally.high ? 'bad' : '']].map(([label, value, tone]) =>
          <div key={label} role="listitem" className={`ci-kpi ${tone ? `ci-kpi--${tone}` : ''}`}><strong>{value}</strong><span>{label}</span></div>)}
      </div>
      <p className="ci-next"><strong>NPI change orders:</strong> {detail.change_orders.length ? detail.change_orders.map(change => <button key={change.id} type="button" className="change-impact__link" onClick={() => onOpenChange(change.id)}>{change.id} · {change.title}</button>) : 'None yet'}</p>
    </section>
    <div className="golden-config__tabs ci-tabs" role="tablist" aria-label="Event categories">
      {EVENT_TABS.map(([id, label]) => <button key={id} type="button" role="tab" aria-selected={tab === id} className={tab === id ? 'is-active' : ''} onClick={() => setTab(id)}>{label}</button>)}
    </div>
    {tab === 'impact' && <div className="change-impact__result">
      <Completeness complete={detail.complete} missing={detail.missing} />
      <dl className="change-impact__facts">
        <div><dt>Used in</dt><dd>{detail.where_used.length ? detail.where_used.map(use => `${use.platform} (${use.option})`).join(', ') : 'No released platform'}</dd></div>
        <div><dt>Golden baselines affected</dt><dd>{detail.affected_baselines.length ? detail.affected_baselines.map(b => b.baseline).join(', ') : 'None'}</dd></div>
      </dl>
      {detail.affected_parts?.length > 0 && <p><strong>Components built from this part:</strong> {detail.affected_parts.map(part => `${part.definition} rev ${part.revision}`).join(', ')} (one shared exposure)</p>}
      <ImpactPaths graph={detail.graph_impact} title="Where the part is used (ontology paths)" />
    </div>}
    {tab === 'exposure' && (exposure.length ? <div className="golden-config__table-wrap"><table className="golden-config__table">
      <caption>Site exposure</caption>
      <thead><tr><th scope="col">Site</th><th scope="col">Planned cutover</th><th scope="col">Last time buy</th><th scope="col">Old revision short before cutover</th><th scope="col">Old revision left at cutover</th></tr></thead>
      <tbody>{exposure.map(row => <tr key={`${row.site}-${row.change_order}`}>
        <td>{row.site}</td><td>{row.planned_cutover}</td>
        <td className={row.cutover_after_last_time_buy ? 'is-short' : ''}>{row.last_time_buy || '—'}{row.cutover_after_last_time_buy ? ' (cutover is after last time buy)' : ''}</td>
        <td>{number(row.old_revision_shortage_before_cutover === null ? null : Math.abs(row.old_revision_shortage_before_cutover))}</td>
        <td>{number(row.old_revision_excess_at_cutover)}</td>
      </tr>)}</tbody>
    </table></div> : <p className="eif-panel__meta">No site exposure: no NPI change order schedules a cutover for this part yet.</p>)}
    {tab === 'risk' && (detail.risk ? <RiskDimensions risk={detail.risk} /> : <p className="eif-panel__meta">No supplier risk assessment for this part.</p>)}
  </>;
}

const EMPTY_EVENT = { kind: 'ProductChangeNotice', supplier: '', definition: '', revision: '', effective_from: '', last_time_buy: '', summary: '' };

function RiskEventsView({ onOpenChange }) {
  const [events, setEvents] = useState(null);
  const [selected, setSelected] = useState('');
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState('');
  const [form, setForm] = useState(EMPTY_EVENT);
  const [message, setMessage] = useState('');
  const load = useCallback(() => api.riskEvents().then(response => setEvents(response.data.items)).catch(failure => setError(apiErrorMessage(failure))), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!selected) { setDetail(null); return undefined; }
    const controller = new AbortController();
    setDetail(null);
    api.riskEvent(selected, [], { signal: controller.signal }).then(response => setDetail(response.data)).catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, [selected]);
  const record = async event => {
    event.preventDefault(); setError(''); setMessage('');
    const body = Object.fromEntries(Object.entries(form).filter(([, value]) => value !== ''));
    try {
      const response = (await api.recordRiskEvent(body)).data;
      setMessage(response.duplicate ? `Already recorded as ${response.event.id}; no duplicate was created.` : `Recorded as ${response.event.id}.`);
      setForm(EMPTY_EVENT); await load(); setSelected(response.event.id);
    } catch (failure) { setError(apiErrorMessage(failure)); }
  };
  const field = (name, label, props = {}) => <label className="eif-field"><span>{label}</span>
    <input value={form[name]} onChange={event => setForm({ ...form, [name]: event.target.value })} {...props} /></label>;
  return <>
    {error && <p role="alert">{error}</p>}
    <section className="eif-panel">
      <h3>Supplier risk events</h3>
      {events?.length > 0 && <div className="ci-kpis" role="list" aria-label="Inbox at a glance">
        {Object.entries(KIND_LABEL).map(([kind, label]) => <div key={kind} role="listitem" className={`ci-kpi ${kind === 'DiscontinuationNotice' && events.some(e => e.kind === kind) ? 'ci-kpi--bad' : ''}`}><strong>{events.filter(e => e.kind === kind).length}</strong><span>{label}</span></div>)}
        <div role="listitem" className={`ci-kpi ${events.some(e => e.status && e.status !== 'resolved') ? 'ci-kpi--warn' : ''}`}><strong>{events.filter(e => e.status && e.status !== 'resolved').length}</strong><span>Not resolved to product data</span></div>
        <div role="listitem" className="ci-kpi"><strong>{events.filter(e => e.last_time_buy).length}</strong><span>With a last-time buy</span></div>
      </div>}
      {!events ? <p role="status">Loading events…</p> : events.length === 0 ? <p className="eif-panel__meta">No supplier risk events yet.</p> :
        <div className="golden-config__table-wrap"><table className="golden-config__table">
          <caption>Inbox ({events.length})</caption>
          <thead><tr><th scope="col">Event</th><th scope="col">Type</th><th scope="col">Supplier</th><th scope="col">Part and revision</th><th scope="col">Effective</th><th scope="col">Last time buy</th><th scope="col">Status</th></tr></thead>
          <tbody>{events.map(item => <tr key={item.id} className={selected === item.id ? 'is-selected' : ''}>
            <td><button type="button" className="change-impact__link" aria-pressed={selected === item.id} onClick={() => setSelected(item.id)}>{item.id}</button></td>
            <td>{KIND_LABEL[item.kind] || item.kind}</td><td>{item.supplier}</td><td>{item.definition} rev {item.revision}</td>
            <td>{item.effective_from}</td><td>{item.last_time_buy || '—'}</td><td>{item.status}</td>
          </tr>)}</tbody>
        </table></div>}
    </section>
    {selected && <section className="eif-panel change-impact__result" aria-live="polite">
      {!detail ? <p role="status">Resolving {selected}…</p> : <EventDetail detail={detail} onOpenChange={onOpenChange} />}
    </section>}
    <section className="eif-panel">
      <h3>Record a supplier notice</h3>
      <p className="eif-panel__meta">The same notice recorded twice is kept once. A part revision that is not in the product data is kept as unresolved.</p>
      {message && <p role="status">{message}</p>}
      <form onSubmit={record}>
        <div className="golden-config__row">
          <label className="eif-field"><span>Type</span>
            <select value={form.kind} onChange={event => setForm({ ...form, kind: event.target.value })}>
              {Object.entries(KIND_LABEL).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
            </select></label>
          {field('supplier', 'Supplier ID', { required: true, placeholder: 'e.g. sup-delta' })}
          {field('definition', 'Part ID', { required: true, placeholder: 'e.g. bat-56' })}
          {field('revision', 'Revision', { required: true })}
          {field('effective_from', 'Effective from', { type: 'date', required: true })}
          {field('last_time_buy', 'Last time buy (optional)', { type: 'date' })}
        </div>
        <label className="eif-field change-impact__summary"><span>Summary (optional)</span>
          <textarea value={form.summary} maxLength={600} rows={2} onChange={event => setForm({ ...form, summary: event.target.value })} /></label>
        <div className="golden-config__actions"><button type="submit" className="eif-button">Record notice</button></div>
      </form>
    </section>
  </>;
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
    {recommendation && <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>AI agent reasons ({recommendation.accepted ? `accepted: ${recommendation.final}` : 'not used'})</caption>
      <thead><tr><th scope="col">Reason</th><th scope="col">Evidence</th></tr></thead>
      <tbody>{recommendation.rationale.map(reason => <tr key={reason.text}><td>{reason.text}</td>
        <td>{reason.evidence.map(id => { const item = recommendation.evidence.find(e => e.id === id); return <div key={id} className="eif-panel__meta">[{id}] {item ? item.text : ''}</div>; })}</td></tr>)}
        {!recommendation.accepted && <tr><td colSpan={2}>{recommendation.problems.join(' ')}</td></tr>}</tbody>
    </table></div>}
  </div>;
}

const INVESTIGATION_TABS = [['impact', 'Impact'], ['options', 'Options and requirements'], ['evidence', 'Evidence'], ['risk', 'Rules'], ['governance', 'Agents and governance'], ['mapping', 'Mapping profile']];

export function InvestigationsView() {
  const [catalog, setCatalog] = useState(null);
  const [changeId, setChangeId] = useState('');
  const [result, setResult] = useState(null);
  const [recommendation, setRecommendation] = useState(null);
  const [tab, setTab] = useState('impact');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api.investigations({ signal: controller.signal }).then(response => { setCatalog(response.data); setChangeId(response.data.change_orders[0]?.id || ''); })
      .catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);
  const ask = async id => {
    setBusy(true);
    try { setRecommendation((await api.recommendInvestigation(id)).data); } catch (failure) { setError(`AI agent: ${apiErrorMessage(failure)}`); }
    setBusy(false);
  };
  const analyze = async () => {
    setBusy(true); setError(''); setResult(null); setRecommendation(null);
    try { setResult((await api.investigation(changeId)).data); } catch (failure) { setError(apiErrorMessage(failure)); setBusy(false); return; }
    await ask(changeId);
  };
  if (!catalog) return error ? <p role="alert">{error}</p> : <p role="status">Loading engineering investigations…</p>;
  const chosen = recommendation?.accepted ? recommendation.final : result?.engine_choice;
  return <>
    <section className="eif-panel ci-command">
      <div className="golden-config__row ci-command__fields">
        <label className="eif-field ci-field"><span>Engineering investigation</span>
          <select value={changeId} onChange={event => { setChangeId(event.target.value); setResult(null); setRecommendation(null); }}>
            {!catalog.change_orders.length && <option value="">No investigations available</option>}
            {catalog.change_orders.map(change => <option key={change.id} value={change.id}>{change.id} · {change.title}</option>)}
          </select></label>
      </div>
      <div className="golden-config__actions">
        <button type="button" className="eif-button" disabled={busy || !changeId} onClick={analyze}>{busy ? 'Analyzing…' : 'Analyze investigation'}</button>
        <span className="eif-panel__meta">Traverses the ontology from the change to impacted parts, the investigation, its options and requirements, then asks the AI agent.</span>
      </div>
    </section>
    {error && <p role="alert">{error}</p>}
    {!catalog.change_orders.length && <section className="eif-panel" aria-label="Mapping profile"><h3>Map this vocabulary</h3><MappingProfilePanel onApproved={() => window.location.reload()} /></section>}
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
        {tab === 'evidence' && <EvidenceTab result={result} />}
        {tab === 'risk' && <RuleChecks rules={result.rules} />}
        {tab === 'governance' && <AgentTab recommendation={recommendation} busy={busy} onAsk={() => ask(changeId)} />}
        {tab === 'mapping' && <MappingProfilePanel onApproved={() => changeId && analyze()} />}
      </div>
      <p className="eif-panel__meta">Analysis as of {result.as_of} ({result.evidence_mode} data) · mapping {result.mapping_profile ? `${result.mapping_profile.id} v${result.mapping_profile.version}, approved by ${result.mapping_profile.decided_by}` : 'built-in role names (no approved profile)'}. Read-only: nothing is written to PLM; the decision for CCB and any change object stay with engineering.</p>
    </section>}
  </>;
}

export default function ChangeImpactPage() {
  // Search-first: change impact starts from any business object found in the graph.
  // The Computer OEM NPI change-order workbench appears only when that module answers.
  const [view, setView] = useState('search');
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState('');
  const [focus, setFocus] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api.changeOrders({ signal: controller.signal }).then(response => setCatalog(response.data)).catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);
  const npiAvailable = !!catalog;
  const openChange = id => { setFocus(id); setView('changes'); };
  const views = [['search', 'Search change impact'], ...(npiAvailable ? [['changes', 'NPI change orders'], ['events', 'Supplier risk events']] : [])];
  return <div className="golden-config change-impact">
    <p className="eif-panel__meta">Search for the part, assembly or document that changes and review what it affects: assemblies, requirements, processes and the realization chain. Read-only: nothing is written back to PLM or ERP.</p>
    {views.length > 1 && <div className="golden-config__tabs" role="tablist" aria-label="Change impact views">
      {views.map(([id, label]) =>
        <button key={id} type="button" role="tab" aria-selected={view === id} className={view === id ? 'is-active' : ''} onClick={() => setView(id)}>{label}</button>)}
    </div>}
    {view === 'search' ? <RecommendationsWorkspace lockedService="change-impact" />
      : view === 'events' ? <RiskEventsView onOpenChange={openChange} />
      : <>{error && <p role="alert">{error}</p>}{catalog && <ChangeOrdersView catalog={catalog} focus={focus} />}</>}
  </div>;
}
