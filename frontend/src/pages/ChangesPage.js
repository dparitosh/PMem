import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import ChangeReviewForm from './ChangeReviewForm';
import './ChangesPage.css';

// One place per Windchill change: an inbox of every change EIF tracks, and a workspace per change with the stage
// tracker and the steps in process order. The Windchill change number is the only identifier users see.

const TABS = [['summary', 'Summary'], ['impact', 'Impact'], ['root-cause', 'Root cause'], ['review', 'Review & approval'], ['outcome', 'Outcome']];

function query() {
  return new URLSearchParams(window.location.hash.split('?')[1] || '');
}

function go(params) {
  const next = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => { if (value) next.set(key, value); });
  const hash = `#/changes${next.toString() ? `?${next}` : ''}`;
  if (window.location.hash !== hash) {
    window.history.pushState(null, '', hash);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  }
}

function StagePill({ stage }) {
  return <span className={`changes__stage changes__stage--${stage.toLowerCase().replace(/\s+/g, '-')}`}>{stage}</span>;
}

export function StageTracker({ stages, current }) {
  const index = stages.indexOf(current);
  return (
    <ol className="changes__tracker" aria-label="Change stage">
      {stages.map((stage, i) => (
        <li key={stage} className={i < index ? 'is-done' : i === index ? 'is-current' : ''} aria-current={i === index ? 'step' : undefined}>
          <span className="changes__tracker-dot">{i < index ? '✓' : i + 1}</span>
          <span>{stage}</span>
        </li>
      ))}
    </ol>
  );
}

function Field({ label, children }) {
  return <div className="changes__field"><dt>{label}</dt><dd>{children || <span className="changes__muted">Not recorded</span>}</dd></div>;
}

function Summary({ change }) {
  return (
    <div className="changes__grid">
      <section className="changes__card">
        <h3>Windchill change</h3>
        <dl>
          <Field label="Change number">{change.number}</Field>
          <Field label="Title">{change.title}</Field>
          <Field label="Windchill state">{change.windchill_state}</Field>
          <Field label="Owner">{change.owner}</Field>
        </dl>
      </section>
      <section className="changes__card">
        <h3>Affected parts</h3>
        {change.affected_parts.length
          ? <ul className="changes__chips">{change.affected_parts.map(part => <li key={part}>{part}</li>)}</ul>
          : <p className="changes__muted">No affected parts recorded.</p>}
      </section>
      <section className="changes__card">
        <h3>Status</h3>
        <dl>
          <Field label="Stage"><StagePill stage={change.stage} /></Field>
          <Field label="Next action">{change.next_action}</Field>
          <Field label="Status in Windchill">{change.eif_status}</Field>
        </dl>
        {change.detail && <p className="changes__attention">{change.detail}</p>}
      </section>
    </div>
  );
}

const CAUSE_STATUS = { confirmed: 'Confirmed', supported: 'Supported by evidence, to be confirmed by testing', possible: 'Possible, not confirmed' };

function LinkedCapa({ capa }) {
  return (
    <section className="changes__card changes__investigation">
      <h3>Linked CAPA {capa.number}{capa.title ? ` · ${capa.title}` : ''}</h3>
      <dl>
        <Field label="Occurrence cause">{capa.cause}</Field>
        <Field label="Cause status">{capa.cause ? CAUSE_STATUS[capa.cause_status] : ''}</Field>
        <Field label="Escape point">{capa.escape_point || 'Not shown by the evidence'}</Field>
        <Field label="Root cause review">{capa.reviewed_by ? `Confirmed by ${capa.reviewed_by}` : 'Not yet confirmed by a reviewer'}</Field>
        <Field label="Option selection">{capa.selected_by ? `Selected by ${capa.selected_by}` : 'Recommended by the agent, not yet selected by a reviewer'}</Field>
        <Field label="Why these options">{capa.rationale}</Field>
      </dl>
      {capa.options.length ? (
        <table className="changes__table" aria-label={`Options from CAPA ${capa.number}`}>
          <thead><tr><th>Option</th><th>Type</th><th>Action</th><th>Parts</th><th>How its effect is verified</th></tr></thead>
          <tbody>{capa.options.map(o => (
            <tr key={o.id}><td><strong>{o.id}</strong></td><td className="changes__type">{o.type}</td><td>{o.title}</td><td>{o.parts.join(', ') || '—'}</td><td>{o.verification || 'Not recorded'}</td></tr>
          ))}</tbody>
        </table>
      ) : <p className="changes__muted">This CAPA has no recommended option yet.</p>}
    </section>
  );
}

function PastRecords({ found }) {
  const total = found.history_total ?? found.history.length;
  const repeats = found.history.filter(h => h.same_title).map(h => h.number);
  return (
    <section className="changes__card">
      <h3>Past changes and CAPAs on the same parts</h3>
      {repeats.length > 0 && <p className="changes__attention">Same title as this change: {repeats.join(', ')}. Check whether this change repeats them.</p>}
      {found.history.length ? (
        <>
          {total > found.history.length && <p className="changes__muted">The {found.history.length} most relevant of {total} are listed.</p>}
          <table className="changes__table" aria-label="Past changes and CAPAs">
            <thead><tr><th>Record</th><th>State</th><th>Same parts</th><th>Decision recorded by EIF</th></tr></thead>
            <tbody>{found.history.map(h => (
              <tr key={`${h.kind}:${h.number}`}><td><strong>{h.kind === 'CR' ? 'Change' : 'CAPA'} {h.number}</strong>{h.title && <small>{h.title}</small>}</td><td>{h.state}</td><td>{h.parts.join(', ')}</td><td>{h.decision}</td></tr>
            ))}</tbody>
          </table>
          <p className="changes__muted">As recorded in Windchill when this result was written.</p>
        </>
      ) : <p className="changes__muted">No other change or CAPA in Windchill shares a part with this change.</p>}
    </section>
  );
}

const CHECK_CLASS = { met: 'changes__pass', 'not met': 'changes__fail', 'partly met': 'changes__partly' };

function DispositionAnalysis({ analysis }) {
  if (!analysis) return null;
  return (
    <section className="changes__card changes__investigation">
      <h3>Disposition analysis · {analysis.disposition}</h3>
      <p><strong>{analysis.met} of {analysis.total} checks met.</strong> {analysis.rule}</p>
      <table className="changes__table" aria-label="Disposition checks">
        <thead><tr><th>Check</th><th>Result</th><th>Basis</th></tr></thead>
        <tbody>{analysis.checks.map(c => (
          <tr key={c.check}><td><strong>{c.check}</strong>{c.decides && ' (deciding)'}</td><td className={`changes__result ${CHECK_CLASS[c.result] || ''}`}>{c.result}</td><td>{c.basis}</td></tr>
        ))}</tbody>
      </table>
      {analysis.options.length > 0 && (
        <table className="changes__table" aria-label="Disposition by option">
          <thead><tr><th>Option</th><th>Disposition</th><th>Why</th></tr></thead>
          <tbody>{analysis.options.map(o => <tr key={o.option}><td>{o.option}</td><td><strong>{o.result}</strong></td><td>{o.why}</td></tr>)}</tbody>
        </table>
      )}
      <table className="changes__table" aria-label="Dispositions considered">
        <thead><tr><th>Disposition considered</th><th>Given</th><th>Why</th></tr></thead>
        <tbody>{analysis.alternatives.map(a => <tr key={a.disposition}><td className="changes__result">{a.disposition}</td><td>{a.given ? 'Yes' : 'No'}</td><td>{a.why}</td></tr>)}</tbody>
      </table>
    </section>
  );
}

function LinkedQuality({ change }) {
  const found = change.linked_quality;
  if (!change.decision) return null;
  if (!found) return <p className="changes__muted">This result was written before EIF included linked CAPAs and past records. See the Root cause tab for related records.</p>;
  if (found.unread) return <p className="changes__attention">The records linked to this change could not be read from Windchill when this result was written.</p>;
  return (
    <>
      {found.capas.length ? found.capas.map(capa => <LinkedCapa key={capa.number} capa={capa} />)
        : <p className="changes__muted">No CAPA is linked to this change in Windchill.</p>}
      <PastRecords found={found} />
    </>
  );
}

function Outcome({ change }) {
  const decision = change.decision;
  return (
    <div className="changes__stack">
    <div className="changes__grid">
      <section className="changes__card">
        <h3>Decision</h3>
        {decision ? (
          <dl>
            <Field label="Disposition">{String(decision.disposition || '').replace(/_/g, ' ')}</Field>
            <Field label="Summary">{decision.summary}</Field>
            <Field label="Rationale">{decision.rationale}</Field>
            <Field label="Next action">{decision.next_action}</Field>
          </dl>
        ) : <p className="changes__muted">No decision yet. It is made after the change request is approved.</p>}
      </section>
      <section className="changes__card">
        <h3>Approvals</h3>
        {change.approvals.length ? (
          <ol className="changes__list">{change.approvals.map((a, i) => <li key={i}><strong>{a.action}</strong> by {a.by} <span className="changes__muted">{String(a.at || '').slice(0, 16).replace('T', ' ')}</span></li>)}</ol>
        ) : <p className="changes__muted">No approvals recorded yet.</p>}
      </section>
      <section className="changes__card">
        <h3>Written back to Windchill</h3>
        <dl><Field label="Status in Windchill">{change.eif_status}</Field></dl>
        {change.attachments.length
          ? <ul className="changes__list">{change.attachments.map(name => <li key={name}>{name}</li>)}</ul>
          : <p className="changes__muted">No attachments yet.</p>}
      </section>
    </div>
    <DispositionAnalysis analysis={change.disposition_analysis} />
    <LinkedQuality change={change} />
    </div>
  );
}

function useAssessment(number) {
  const [state, setState] = useState({ data: null, error: '' });
  useEffect(() => {
    const controller = new AbortController();
    setState({ data: null, error: '' });
    agenticAPI.changeIntelligence.windchillChangeAssessment(number, { signal: controller.signal })
      .then(response => setState({ data: response.data, error: '' }))
      .catch(failure => { if (!controller.signal.aborted) setState({ data: null, error: apiErrorMessage(failure) }); });
    return () => controller.abort();
  }, [number]);
  return state;
}

function Pending({ state, what }) {
  if (state.error) return <p role="alert" className="changes__attention">{state.error}</p>;
  return <p role="status" className="changes__muted">Reading {what} from Windchill…</p>;
}

function Investigation({ inv }) {
  const recommended = inv.options.find(o => o.id === inv.engine_choice);
  const recorded = inv.recorded_decision;
  const fails = inv.rules.rules.filter(r => r.outcome === 'FAIL').map(r => r.rule);
  return (
    <section className="changes__card changes__investigation">
      <header className="changes__card-head">
        <h3>Engineering investigation · {inv.title}</h3>
        <span className="changes__stage">{inv.evidence_mode === 'synthetic' ? 'Demo evidence' : inv.evidence_mode}</span>
      </header>
      {inv.reason && <p><strong>Finding:</strong> {inv.reason}</p>}
      <table className="changes__table">
        <thead><tr><th>Option</th><th>Cost</th><th>Lead time</th><th>Requirement checks</th></tr></thead>
        <tbody>
          {inv.options.map(o => (
            <tr key={o.id} className={o.id === inv.engine_choice ? 'is-recommended' : ''}>
              <td><strong>{o.title}</strong>{o.id === inv.engine_choice && <small>Recommended</small>}</td>
              <td>{o.cost ?? '—'} {o.cost_unit || ''}</td>
              <td>{o.lead_time ?? '—'} {o.lead_time_unit || ''}</td>
              <td>{o.passes ? <span className="changes__pass">Meets all {o.checks.length}</span>
                : <span className="changes__fail">Fails {o.checks.filter(c => c.outcome === 'FAIL').map(c => c.title).join('; ')}</span>}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <dl>
        <Field label="Recommendation">{recommended ? `${recommended.title}: the lowest-cost option that meets every requirement.` : 'No option meets every requirement.'}</Field>
        <Field label="Recorded decision">{recorded ? `${recorded.option} · ${recorded.status || ''}${recorded.rationale ? ` · ${recorded.rationale}` : ''}` : ''}</Field>
        <Field label="Containment">{recorded?.containment}</Field>
        <Field label="Rule checks">{`${inv.rules.counts.PASS} passed${fails.length ? `, ${fails.join(', ')} failed (the defect being corrected)` : ''}`}</Field>
        <Field label="Evidence">{inv.evidence.map(e => `${e.id}${e.value ? ` (${e.value})` : ''}`).join(', ')}</Field>
      </dl>
    </section>
  );
}

function Impact({ state }) {
  const data = state.data;
  if (!data) return <Pending state={state} what="the product structure" />;
  return (
    <div className="changes__stack">
      <div className="changes__metrics">
        <div><strong>{data.affected_parts.length}</strong><span>Affected parts</span></div>
        <div><strong>{data.top_assemblies.length}</strong><span>Top assemblies affected</span></div>
        <div><strong>{data.parts_in_scope.length}</strong><span>Parts in scope</span></div>
        <div><strong>{data.related.length}</strong><span>Quality records on these parts</span></div>
      </div>
      {data.investigation && <Investigation inv={data.investigation} />}
      {data.impact.length ? data.impact.map(item => (
        <section key={item.part} className="changes__card">
          <h3>{item.part}</h3>
          <dl>
            <Field label="Used in">{item.used_in.length
              ? <ul className="changes__list">{item.used_in.map(chain => <li key={chain.join('>')}>{chain.join(' → ')}</li>)}</ul>
              : 'Not used in any assembly (top-level part).'}</Field>
            <Field label="Contains">{item.children.length ? <ul className="changes__chips">{item.children.map(c => <li key={c}>{c}</li>)}</ul> : 'No child parts.'}</Field>
          </dl>
        </section>
      )) : <p className="changes__muted">No affected parts are recorded on this change in Windchill.</p>}
      {data.top_assemblies.length > 0 && (
        <section className="changes__card">
          <h3>Top assemblies to re-verify</h3>
          <ul className="changes__chips">{data.top_assemblies.map(t => <li key={t}>{t}</li>)}</ul>
        </section>
      )}
    </div>
  );
}

function RootCause({ state }) {
  const data = state.data;
  if (!data) return <Pending state={state} what="CAPAs, nonconformances and problem reports" />;
  return (
    <div className="changes__stack">
      {data.gaps.map(gap => <p key={gap} className="changes__muted">{gap}</p>)}
      {data.related.length ? data.related.map(rec => (
        <section key={`${rec.kind}:${rec.number}`} className="changes__card">
          <header className="changes__card-head">
            <h3>{rec.kind_label} {rec.number}{rec.title ? ` · ${rec.title}` : ''}</h3>
            <span className="changes__stage">{rec.state}</span>
          </header>
          <dl>
            <Field label="Shared parts">{rec.shared_parts.join(', ')}</Field>
            {rec.analysis ? (
              <>
                <Field label="Problem">{rec.analysis.problem}</Field>
                <Field label="Occurrence cause">{rec.analysis.occurrence_cause}</Field>
                <Field label="Escape point">{rec.analysis.escape_point}</Field>
                <Field label="Root cause review">{rec.analysis.confirmed ? 'Confirmed by quality' : rec.analysis.accepted ? 'Agent analysis, awaiting quality confirmation' : 'Analysis not accepted'}</Field>
              </>
            ) : <Field label="Root cause">{rec.eif_status || 'No analysis yet.'}</Field>}
            <Field label="Reports in Windchill">{rec.reports.length ? rec.reports.join(', ') : ''}</Field>
          </dl>
        </section>
      )) : <p className="changes__muted">No CAPA, nonconformance or problem report in Windchill shares a part with this change.</p>}
    </div>
  );
}

function Workspace({ number, onBack }) {
  const [change, setChange] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState(query().get('tab') || 'summary');
  const assessment = useAssessment(number);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setChange(null); setError('');
    agenticAPI.changeIntelligence.windchillChange(number, { signal: controller.signal })
      .then(response => setChange(response.data))
      .catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure)); });
    return () => controller.abort();
  }, [number, reload]);

  const choose = id => { setTab(id); go({ change: number, tab: id }); };
  if (error) return <div className="changes__workspace"><button type="button" onClick={onBack}>← All changes</button><p role="alert">{error}</p></div>;
  if (!change) return <p role="status">Loading change {number}…</p>;
  return (
    <div className="changes__workspace">
      <header className="changes__header">
        <div>
          <button type="button" className="changes__back" onClick={onBack}>← All changes</button>
          <h2>{change.number}{change.title ? ` · ${change.title}` : ''}</h2>
          <p className="changes__muted">Windchill state: {change.windchill_state || 'not recorded'} · {change.next_action}</p>
        </div>
        <StagePill stage={change.stage} />
      </header>
      {change.stage === 'Needs attention'
        ? <p className="changes__attention" role="alert">This change needs attention: {change.detail || 'EIF could not prepare it.'}</p>
        : <StageTracker stages={change.stages} current={change.stage} />}
      <div className="changes__tabs" role="tablist" aria-label="Change workspace">
        {TABS.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => choose(id)}>{label}</button>
        ))}
      </div>
      <div role="tabpanel" aria-label={TABS.find(([id]) => id === tab)?.[1]}>
        {tab === 'summary' && <Summary change={change} />}
        {tab === 'impact' && <Impact state={assessment} />}
        {tab === 'root-cause' && <RootCause state={assessment} />}
        {tab === 'review' && <ChangeReviewForm change={change} onDone={() => setReload(value => value + 1)} />}
        {tab === 'outcome' && <Outcome change={change} />}
      </div>
    </div>
  );
}

function Inbox({ onOpen }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [stage, setStage] = useState('All');
  const [text, setText] = useState('');

  const load = useCallback(signal => {
    setError('');
    return agenticAPI.changeIntelligence.windchillChanges({ signal }).then(response => setData(response.data))
      .catch(failure => { if (!signal?.aborted) setError(apiErrorMessage(failure)); });
  }, []);
  useEffect(() => { const controller = new AbortController(); load(controller.signal); return () => controller.abort(); }, [load]);

  const rows = useMemo(() => (data?.changes || []).filter(row =>
    (stage === 'All' || row.stage === stage) &&
    (!text || `${row.number} ${row.title} ${row.affected_parts.join(' ')}`.toLowerCase().includes(text.toLowerCase()))), [data, stage, text]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p role="status">Loading changes…</p>;
  const stages = ['All', 'Needs attention', ...data.stages];
  const count = name => name === 'All' ? data.changes.length : data.changes.filter(row => row.stage === name).length;
  return (
    <div className="changes__inbox">
      <div className="changes__filters" role="group" aria-label="Filter by stage">
        {stages.filter(name => name === 'All' || count(name)).map(name => (
          <button key={name} type="button" aria-pressed={stage === name} onClick={() => setStage(name)}>{name} <span>{count(name)}</span></button>
        ))}
        <label className="changes__search">
          <span className="sr-only">Find a change</span>
          <input type="search" placeholder="Find by number, title or part" value={text} onChange={event => setText(event.target.value)} />
        </label>
      </div>
      {rows.length ? (
        <table className="changes__table">
          <thead><tr><th>Change</th><th>Windchill state</th><th>Stage</th><th>Affected parts</th><th>Next action</th><th><span className="sr-only">Open</span></th></tr></thead>
          <tbody>
            {rows.map(row => (
              <tr key={row.number}>
                <td><strong>{row.number}</strong>{row.title && <small>{row.title}</small>}</td>
                <td>{row.windchill_state || <span className="changes__muted">—</span>}</td>
                <td><StagePill stage={row.stage} /></td>
                <td>{row.affected_parts.slice(0, 3).join(', ') || <span className="changes__muted">—</span>}{row.affected_parts.length > 3 && ` +${row.affected_parts.length - 3}`}</td>
                <td>{row.next_action}</td>
                <td><button type="button" onClick={() => onOpen(row.number)} aria-label={`Open change ${row.number}`}>Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="changes__muted">No changes match.</p>}
    </div>
  );
}

export default function ChangesPage() {
  const [number, setNumber] = useState(query().get('change') || '');
  useEffect(() => {
    const sync = () => setNumber(query().get('change') || '');
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);
  return (
    <div className="changes">
      {!number && (
        <header className="changes__intro">
          <p className="changes__muted">Every Windchill change EIF handles, from impact assessment to the outcome written back to Windchill.</p>
        </header>
      )}
      {number ? <Workspace number={number} onBack={() => go({})} /> : <Inbox onOpen={value => go({ change: value })} />}
    </div>
  );
}
