import React, { useCallback, useEffect, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { ImpactPaths, RiskDimensions, RuleChecks } from './ChangeAnalysisPanels';
import ScenarioWorkbench from './ScenarioWorkbench';
import ChangeWorkflow from './ChangeWorkflow';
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

function Version({ label, version }) {
  return <div className="change-impact__version">
    <span className="eif-panel__meta">{label}</span>
    <strong>{version.name || version.definition}</strong>
    <span>Revision {version.revision}{version.class ? ` · ${version.class}` : ''}</span>
    {version.sources?.length > 0 && <span className="eif-panel__meta">Source: {version.sources.map(source => `${source.supplier} (${source.status})`).join(', ')}</span>}
  </div>;
}

function SiteBalance({ entry }) {
  const balance = entry.balance;
  return <section className="change-impact__site" aria-label={`${entry.site} effectivity`}>
    <header>
      <strong>{balance?.site_name || entry.site}</strong>
      <span className="eif-panel__meta">Cutover {entry.from} at 00:00 site time ({balance?.time_zone || 'time zone unknown'})</span>
    </header>
    {entry.note && <p className="eif-panel__meta">{entry.note}</p>}
    {entry.missing && <p role="status">{entry.missing.join('; ')}</p>}
    {balance && <>
      <dl className="change-impact__facts">
        <div><dt>Old revision left at cutover</dt><dd>{quantity(balance.old_revision_excess_at_cutover, balance.uom)}</dd></div>
        <div><dt>Old revision shortage before cutover</dt><dd>{quantity(balance.old_revision_shortage_before_cutover === null ? null : Math.abs(balance.old_revision_shortage_before_cutover), balance.uom)}</dd></div>
        <div><dt>New revision first short</dt><dd>{balance.complete ? (balance.new_revision_first_shortage_week ? `Week of ${balance.new_revision_first_shortage_week}` : 'Not within horizon') : 'Unknown'}</dd></div>
        <div><dt>Old revision orders due after cutover</dt><dd>{balance.old_revision_orders_due_after_cutover.length ? balance.old_revision_orders_due_after_cutover.map(po => `${po.id} (${number(po.quantity)}, due ${po.due}${po.cancellable_until ? `, cancellable until ${po.cancellable_until}` : ''})`).join('; ') : 'None'}</dd></div>
      </dl>
      {balance.notes.map(note => <p key={note} className="eif-panel__meta">{note}</p>)}
      <details>
        <summary>Weekly balance</summary>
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
      </details>
    </>}
  </section>;
}

function ChangeOrderResult({ result }) {
  const eco = result.change_order;
  return <section className="eif-panel change-impact__result" aria-live="polite">
    <h3>{eco.id} · {eco.title}</h3>
    <p className="eif-panel__meta">{eco.state} · {eco.organization} · created {eco.created}. {eco.reason}</p>
    {result.triggered_by?.length > 0 && <p>Triggered by {result.triggered_by.map(event => `${event.id} (${KIND_LABEL[event.kind] || event.kind})`).join(', ')}</p>}
    <Completeness complete={result.complete} missing={result.missing} />
    <RuleChecks rules={result.rules} />
    {result.affected_items.map(item => <article key={item.id} className="change-impact__item">
      <h4>{item.id} · {item.change_type === 'replace' ? 'Replace part' : 'Revise part'}</h4>
      <div className="change-impact__versions"><Version label="From" version={item.old} /><span aria-hidden="true">→</span><Version label="To" version={item.new} /></div>
      {item.warnings.map(warning => <p key={warning} className="change-impact__warning">{warning}</p>)}
      <p><strong>Used in:</strong> {item.where_used.length ? item.where_used.map(use => `${use.platform} (${use.option} ×${use.quantity})`).join(', ') : 'No released platform'}</p>
      <p><strong>Golden baselines to reassess:</strong> {item.affected_baselines.length ? item.affected_baselines.map(b => `${b.baseline} rev ${b.revision}`).join(', ') : 'None'}</p>
      <ImpactPaths graph={item.graph_impact} title="Where the old revision is used" />
      {item.disposition_hint && <p className="eif-panel__meta">Disposition note from the change: {item.disposition_hint}</p>}
      <div className="change-impact__sites">{item.effectivity.map(entry => <SiteBalance key={entry.site} entry={entry} />)}</div>
      <RiskDimensions risk={item.risk} />
    </article>)}
    <p className="eif-panel__meta">Read-only analysis as of {result.as_of} ({result.evidence_mode} data). Nothing is written back to PLM or ERP.</p>
  </section>;
}

function ChangeOrdersView({ catalog, focus }) {
  const [ecoId, setEcoId] = useState(focus || catalog.change_orders[0]?.id || '');
  const [sites, setSites] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);
  const [run, setRun] = useState(null);
  useEffect(() => { if (focus) { setEcoId(focus); setResult(null); } }, [focus]);
  const analyze = async () => {
    setBusy(true); setError('');
    try {
      const created = (await api.startRun({ change_order: ecoId, sites })).data;
      setRun(created);
      setResult((await api.runImpact(created.id)).data);
    } catch (failure) { setError(apiErrorMessage(failure)); } finally { setBusy(false); }
  };
  const toggleSite = id => { setSites(current => current.includes(id) ? current.filter(site => site !== id) : [...current, id]); setResult(null); };
  return <>
    <section className="eif-panel">
      <div className="golden-config__row">
        <label className="eif-field"><span>Change order</span>
          <select value={ecoId} onChange={event => { setEcoId(event.target.value); setResult(null); }}>
            {!catalog.change_orders.length && <option value="">No change orders available</option>}
            {catalog.change_orders.map(eco => <option key={eco.id} value={eco.id}>{eco.id} · {eco.title} ({eco.state})</option>)}
          </select></label>
        <fieldset className="golden-config__domain--multi change-impact__site-filter">
          <legend>Sites (none selected = all)</legend>
          {catalog.sites.map(site => <label key={site.id}><input type="checkbox" checked={sites.includes(site.id)} onChange={() => toggleSite(site.id)} />{site.name}</label>)}
        </fieldset>
      </div>
      <div className="golden-config__actions">
        <button type="button" className="eif-button" disabled={busy || !ecoId} onClick={analyze}>{busy ? 'Analyzing…' : 'Analyze impact'}</button>
        {run && <span className="eif-panel__meta">Analysis run {run.id} recorded at {run.created_at}</span>}
      </div>
    </section>
    {error && <p role="alert">{error}</p>}
    {result && <ChangeOrderResult result={result} />}
    {result && run && <ScenarioWorkbench key={run.id} runId={run.id} />}
    {ecoId && <ChangeWorkflow key={`${ecoId}-${sites.join(',')}`} ecoId={ecoId} sites={sites} />}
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
      {!detail ? <p role="status">Resolving {selected}…</p> : <>
        <h3>{detail.event.id} · {KIND_LABEL[detail.event.kind] || detail.event.kind}</h3>
        {detail.event.summary && <p>{detail.event.summary}</p>}
        <Completeness complete={detail.complete} missing={detail.missing} />
        <p><strong>Used in:</strong> {detail.where_used.length ? detail.where_used.map(use => `${use.platform} (${use.option})`).join(', ') : 'No released platform'}</p>
        {detail.affected_parts?.length > 0 && <p><strong>Components built from this part:</strong> {detail.affected_parts.map(part => `${part.definition} rev ${part.revision}`).join(', ')} (one shared exposure)</p>}
        <ImpactPaths graph={detail.graph_impact} />
        <p><strong>Golden baselines affected:</strong> {detail.affected_baselines.length ? detail.affected_baselines.map(b => b.baseline).join(', ') : 'None'}</p>
        <p><strong>Change orders:</strong> {detail.change_orders.length ? detail.change_orders.map(change => <button key={change.id} type="button" className="change-impact__link" onClick={() => onOpenChange(change.id)}>{change.id} · {change.title}</button>) : 'None yet'}</p>
        {detail.site_exposure.length > 0 && <div className="golden-config__table-wrap"><table className="golden-config__table">
          <caption>Site exposure</caption>
          <thead><tr><th scope="col">Site</th><th scope="col">Planned cutover</th><th scope="col">Last time buy</th><th scope="col">Old revision short before cutover</th><th scope="col">Old revision left at cutover</th></tr></thead>
          <tbody>{detail.site_exposure.map(row => <tr key={`${row.site}-${row.change_order}`}>
            <td>{row.site}</td><td>{row.planned_cutover}</td>
            <td>{row.last_time_buy || '—'}{row.cutover_after_last_time_buy ? ' (cutover is after last time buy)' : ''}</td>
            <td>{number(row.old_revision_shortage_before_cutover === null ? null : Math.abs(row.old_revision_shortage_before_cutover))}</td>
            <td>{number(row.old_revision_excess_at_cutover)}</td>
          </tr>)}</tbody>
        </table></div>}
        <RiskDimensions risk={detail.risk} />
      </>}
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

export default function ChangeImpactPage() {
  const [view, setView] = useState('changes');
  const [catalog, setCatalog] = useState(null);
  const [error, setError] = useState('');
  const [focus, setFocus] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api.changeOrders({ signal: controller.signal }).then(response => setCatalog(response.data)).catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, []);
  const openChange = id => { setFocus(id); setView('changes'); };
  return <div className="golden-config change-impact">
    <p className="eif-panel__meta">Resolve an engineering change or a supplier notice to the affected part revisions, where they are used, the golden baselines to reassess and each site's supply and demand around cutover. Read-only: nothing is written back to PLM or ERP.</p>
    <div className="golden-config__tabs" role="tablist" aria-label="Change impact views">
      {[['changes', 'Change orders'], ['events', 'Supplier risk events']].map(([id, label]) =>
        <button key={id} type="button" role="tab" aria-selected={view === id} className={view === id ? 'is-active' : ''} onClick={() => setView(id)}>{label}</button>)}
    </div>
    {error && <p role="alert">{error}</p>}
    {view === 'events' ? <RiskEventsView onOpenChange={openChange} />
      : !catalog ? (!error && <p role="status">Loading change orders…</p>) : <ChangeOrdersView catalog={catalog} focus={focus} />}
  </div>;
}
