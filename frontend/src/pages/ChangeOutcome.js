import React from 'react';
import './ChangesPage.css';

// The result EIF recorded for a Windchill change: decision, approvals, files sent, checks and linked records.
// Shared by the change workspace and the engineering investigation list.

export function Field({ label, children }) {
  return <div className="changes__field"><dt>{label}</dt><dd>{children || <span className="changes__muted">Not recorded</span>}</dd></div>;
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

export function Outcome({ change }) {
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
