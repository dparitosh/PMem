import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import ChangeReviewForm from './ChangeReviewForm';
import { InvestigationsView } from './ChangeImpactPage';
import RootCauseAnalysis from './RootCauseAnalysis';
import RecommendationsWorkspace from '../features/recommendations/RecommendationsWorkspace.js';
import { Field, Outcome } from './ChangeOutcome';
import './ChangesPage.css';

// One place per Windchill change: an inbox of every change EIF tracks, and a workspace per change with the stage
// tracker and the steps in process order. The Windchill change number is the only identifier users see.

const TABS = [['summary', 'Summary'], ['impact', 'Impact'], ['root-cause', 'Root cause'], ['investigation', 'Engineering investigation'], ['review', 'Review & approval'], ['outcome', 'Outcome']];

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

// Graph impact of one affected part: assemblies, requirements, processes and the realization chain. It reads EIF's
// graph, so it works while Windchill is offline.
function GraphImpact({ parts }) {
  const [part, setPart] = useState(parts[0] || '');
  if (!parts.length) return null;
  return (
    <section className="changes__card" aria-label="Graph impact">
      <h3>Graph impact: requirements, processes and realization</h3>
      {parts.length > 1 && <div className="changes__tabs" role="tablist" aria-label="Affected part">
        {parts.map(p => <button key={p} type="button" role="tab" aria-selected={part === p} onClick={() => setPart(p)}>{p}</button>)}
      </div>}
      <RecommendationsWorkspace key={part} lockedService="change-impact" initialInput={part} />
    </section>
  );
}

function Impact({ state, change }) {
  const data = state.data;
  if (!data) return <div className="changes__stack"><Pending state={state} what="the product structure" /><GraphImpact parts={change.affected_parts || []} /></div>;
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
      <GraphImpact parts={change.affected_parts || []} />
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
        {tab === 'impact' && <Impact state={assessment} change={change} />}
        {tab === 'root-cause' && <RootCause state={assessment} />}
        {tab === 'investigation' && <InvestigationsView fixedRecord={`CR:${number}`} />}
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

// The engineering work behind changes and quality records lives here, not under Engineering Insights:
// the investigation (options checked against requirements) and the root cause analysis of CAPAs and problem reports.
const VIEWS = [['', 'Changes'], ['investigations', 'Engineering investigations'], ['root-cause', 'Root cause analysis']];

export default function ChangesPage() {
  const [number, setNumber] = useState(query().get('change') || '');
  const [view, setView] = useState(query().get('view') || '');
  useEffect(() => {
    const sync = () => { setNumber(query().get('change') || ''); setView(query().get('view') || ''); };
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
      {!number && (
        <div className="changes__tabs" role="tablist" aria-label="Changes and engineering work">
          {VIEWS.map(([id, label]) => <button key={id || 'changes'} type="button" role="tab" aria-selected={view === id} onClick={() => go({ view: id })}>{label}</button>)}
        </div>
      )}
      {number ? <Workspace number={number} onBack={() => go({})} />
        : view === 'investigations' ? <InvestigationsView />
        : view === 'root-cause' ? <RootCauseAnalysis />
        : <Inbox onOpen={value => go({ change: value })} />}
    </div>
  );
}
