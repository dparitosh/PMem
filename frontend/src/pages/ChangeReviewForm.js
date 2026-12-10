import React, { useCallback, useEffect, useRef, useState } from 'react';
import { apiClient } from '../services/apiClient';
import { buildSemanticServiceUrl } from '../config';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';

// Structured review of a Windchill change, in two stages: the change request review (accept or return) and the
// change order authorization (authorize, then release). Uses the same Change Control service and approval access as
// before; the structured fields are recorded as the decision reason.

const MAX_REASON = 1000;
const RISKS = ['Low', 'Medium', 'High'];
const STAGE = {
  submitted: 'request', accepted: 'order', authorized: 'release',
  executing: 'running', executed: 'done', needs_recovery: 'attention', rejected: 'returned', cancelled: 'returned',
};
const ACTION_LABEL = { accept: 'Change request approved', reject: 'Change request returned', authorize: 'Change order authorized',
  execute: 'Change released', cancel: 'Authorization cancelled', submit: 'Submitted', reconcile: 'Result verified' };

export function composeReason(fields) {
  const parts = Object.entries(fields).filter(([, value]) => String(value || '').trim())
    .map(([label, value]) => `${label}: ${String(value).trim().replace(/\s+/g, ' ')}`);
  return parts.join(' | ').slice(0, MAX_REASON);
}

function Radio({ name, options, value, onChange }) {
  return (
    <div className="changes__radios" role="radiogroup" aria-label={name}>
      {options.map(([id, label]) => (
        <label key={id} className={value === id ? 'is-selected' : ''}>
          <input type="radio" name={name} value={id} checked={value === id} onChange={() => onChange(id)} /> {label}
        </label>
      ))}
    </div>
  );
}

export default function ChangeReviewForm({ change, onDone }) {
  const record = change.change_control_record;
  const endpoint = buildSemanticServiceUrl('oslc', `/api/v1/change-control/event_changes/${encodeURIComponent(record)}/request`);
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({ decision: 'approve', risk: 'Medium', effectivity: '', conditions: '', rationale: '', plan: '', verification: '', confirmed: false });
  const lock = useRef(false);
  const set = key => value => setForm(current => ({ ...current, [key]: value }));

  const load = useCallback(signal => {
    setError('');
    return apiClient.get(endpoint, { signal, timeout: 20000 }).then(({ data }) => setState(data))
      .catch(failure => { if (!signal?.aborted) setError(apiErrorMessage(failure, 'The change request could not be read.')); });
  }, [endpoint]);
  useEffect(() => { const controller = new AbortController(); load(controller.signal); return () => controller.abort(); }, [load]);

  const step = STAGE[state?.change_request?.state] || (state ? 'request' : null);
  const reason = step === 'request'
    ? composeReason({ Decision: form.decision === 'approve' ? 'Approve' : 'Return', Risk: form.risk, Effectivity: form.effectivity, Conditions: form.conditions, Rationale: form.rationale })
    : composeReason({ 'Implementation plan': form.plan, Verification: form.verification, Rationale: form.rationale });
  const missingFor = action => !form.rationale.trim() ? 'Enter the rationale.'
    : action === 'authorize' && !form.plan.trim() ? 'Enter the implementation plan.'
      : !form.confirmed ? 'Confirm that you reviewed the impact and root cause.' : '';
  const primary = step === 'request' ? (form.decision === 'approve' ? 'accept' : 'reject') : step === 'order' ? 'authorize' : 'execute';
  const missing = missingFor(primary);

  const run = async action => {
    if (lock.current || missingFor(action) || !state) return;
    const token = (['accept', 'reject', 'authorize'].includes(action) && getCredentialProfile('PROJECT_APPROVAL_TOKEN')) || getCredentialProfile('DATA_JOB_EXECUTION_TOKEN');
    if (!token) { setError('Your approval access is not connected. Connect it in Admin, then try again.'); return; }
    lock.current = true; setBusy(true); setError('');
    try {
      const { data } = await apiClient.post(endpoint, { action, expected_revision: state.change_request?.revision || 0, expected_plan_digest: state.current_plan_digest, reason },
        { timeout: action === 'execute' ? 190000 : 25000, headers: { Authorization: `Bearer ${token}` } });
      setState(data);
      setForm(current => ({ ...current, rationale: '', conditions: '', confirmed: false }));
      onDone?.(data);
    } catch (failure) {
      setError(apiErrorMessage(failure, 'The decision was not recorded. Reload and try again.'));
    } finally { lock.current = false; setBusy(false); }
  };

  if (!record) return <section className="changes__card"><p className="changes__muted">The change request for {change.number} is still being prepared. Review opens when it is ready.</p></section>;
  if (!state) return error ? <p role="alert" className="changes__attention">{error}</p> : <p role="status" className="changes__muted">Loading the review…</p>;
  const history = state.change_request?.history || [];
  return (
    <div className="changes__stack">
      <ol className="changes__review-steps" aria-label="Approval steps">
        {[['request', 'Change request review'], ['order', 'Change order authorization'], ['release', 'Release']].map(([id, label], i) => {
          const order = ['request', 'order', 'release'];
          const at = order.indexOf(step);
          const done = step === 'done' || step === 'running' || (at > -1 && i < at);
          return <li key={id} className={done ? 'is-done' : id === step ? 'is-current' : ''}>{done ? '✓ ' : ''}{label}</li>;
        })}
      </ol>

      {step === 'request' && (
        <section className="changes__card changes__form">
          <h3>Change request review · {change.number}</h3>
          <p className="changes__muted">Decide on the change after reviewing the Impact and Root cause tabs.</p>
          <fieldset><legend>Decision</legend><Radio name="Decision" value={form.decision} onChange={set('decision')} options={[['approve', 'Approve'], ['return', 'Return for rework']]} /></fieldset>
          {form.decision === 'approve' && (
            <>
              <fieldset><legend>Risk</legend><Radio name="Risk" value={form.risk} onChange={set('risk')} options={RISKS.map(r => [r, r])} /></fieldset>
              <label>Effectivity <span className="changes__muted">(date, serial or lot from which the change applies)</span>
                <input value={form.effectivity} maxLength={120} onChange={e => set('effectivity')(e.target.value)} placeholder="For example: lot 24-119 onwards" /></label>
              <label>Conditions <span className="changes__muted">(optional)</span>
                <textarea value={form.conditions} maxLength={300} onChange={e => set('conditions')(e.target.value)} /></label>
            </>
          )}
          <label>Rationale <span className="changes__required">required</span>
            <textarea value={form.rationale} maxLength={400} onChange={e => set('rationale')(e.target.value)} /></label>
          <label className="changes__check"><input type="checkbox" checked={form.confirmed} onChange={e => set('confirmed')(e.target.checked)} /> I reviewed the impact and the root cause of this change.</label>
          {error && <p role="alert" className="changes__attention">{error}</p>}
          <div className="changes__actions">
            <button type="button" className="changes__button" disabled={busy || Boolean(missing)} onClick={() => run(form.decision === 'approve' ? 'accept' : 'reject')}>
              {form.decision === 'approve' ? 'Approve change request' : 'Return change request'}
            </button>
            {missing && <span className="changes__muted">{missing}</span>}
          </div>
        </section>
      )}

      {(step === 'order' || step === 'release') && (
        <section className="changes__card changes__form">
          <h3>Change order authorization · {change.number}</h3>
          <p className="changes__muted">{step === 'order' ? 'The change request is approved. Authorize the change order to implement it.' : 'The change order is authorized. Release it to complete the engineering decision and write the outcome back to Windchill.'}</p>
          {step === 'order' && (
            <>
              <label>Implementation plan <span className="changes__required">required</span>
                <textarea value={form.plan} maxLength={300} onChange={e => set('plan')(e.target.value)} /></label>
              <label>Verification <span className="changes__muted">(how the change will be checked)</span>
                <input value={form.verification} maxLength={160} onChange={e => set('verification')(e.target.value)} /></label>
            </>
          )}
          <label>Rationale <span className="changes__required">required</span>
            <textarea value={form.rationale} maxLength={400} onChange={e => set('rationale')(e.target.value)} /></label>
          <label className="changes__check"><input type="checkbox" checked={form.confirmed} onChange={e => set('confirmed')(e.target.checked)} /> I reviewed the impact and the root cause of this change.</label>
          {error && <p role="alert" className="changes__attention">{error}</p>}
          <div className="changes__actions">
            {step === 'order'
              ? <button type="button" className="changes__button" disabled={busy || Boolean(missing)} onClick={() => run('authorize')}>Authorize change order</button>
              : <button type="button" className="changes__button" disabled={busy || Boolean(missing)} onClick={() => run('execute')}>Release change</button>}
            <button type="button" disabled={busy || Boolean(missingFor(step === 'order' ? 'reject' : 'cancel'))} onClick={() => run(step === 'order' ? 'reject' : 'cancel')}>
              {step === 'order' ? 'Return change request' : 'Cancel authorization'}
            </button>
            {missing && <span className="changes__muted">{missing}</span>}
          </div>
        </section>
      )}

      {step === 'running' && <section className="changes__card"><p>The change is released. EIF is completing the engineering decision.</p></section>}
      {step === 'done' && <section className="changes__card"><p>Approved and released. See the Outcome tab for the decision and what was written back to Windchill.</p></section>}
      {step === 'returned' && <section className="changes__card"><p className="changes__attention">The change request was returned. Update the change in Windchill to resubmit it.</p></section>}
      {step === 'attention' && <section className="changes__card"><p className="changes__attention">The release needs verification by an administrator in Change Control.</p></section>}

      <section className="changes__card">
        <h3>Decisions</h3>
        {history.length ? (
          <ol className="changes__list">
            {history.map(entry => (
              <li key={entry.revision}><strong>{ACTION_LABEL[entry.action] || entry.action}</strong> by {entry.actor} <span className="changes__muted">{String(entry.at || '').slice(0, 16).replace('T', ' ')}</span>
                {entry.reason && <small className="changes__reason">{entry.reason}</small>}</li>
            ))}
          </ol>
        ) : <p className="changes__muted">No decision yet.</p>}
      </section>
    </div>
  );
}
