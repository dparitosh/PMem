import React, { useCallback, useEffect, useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';

const api = agenticAPI.changeIntelligence;
const STATUS = { mapped: 'pass', missing: 'fail', 'optional-missing': 'not_applicable' };
const STATUS_LABEL = { mapped: 'Mapped', missing: 'Required: missing', 'optional-missing': 'Optional: not in data' };

/**
 * Governed change-impact mapping: the mapping agent suggests, a graph analyst proposes,
 * a data steward approves with a personal key. The approved profile drives change impact.
 */
export default function MappingProfilePanel({ onApproved }) {
  const [state, setState] = useState(null);
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [approvalKey, setApprovalKey] = useState('');
  const [reason, setReason] = useState('Mapping checked against the scenario vocabulary.');
  const load = useCallback(() => api.mappingProfiles().then(response => setState(response.data)).catch(failure => setError(apiErrorMessage(failure))), []);
  useEffect(() => { load(); }, [load]);
  const suggest = async ai => {
    setBusy(ai ? 'ai' : 'rules'); setError(''); setNotice('');
    try { setDraft((await api.suggestMapping(ai)).data); } catch (failure) { setError(apiErrorMessage(failure)); }
    setBusy('');
  };
  const propose = async () => {
    setBusy('propose'); setError('');
    try {
      const { data } = await api.proposeMapping({ predicates: draft.predicates, checks: draft.checks, basis: draft.basis, suggested_by: draft.suggested_by });
      setNotice(`Proposed ${data.id} v${data.version}. A data steward approves it with a personal key.`); setDraft(null); await load();
    } catch (failure) { setError(apiErrorMessage(failure)); }
    setBusy('');
  };
  const decide = async (id, decision) => {
    setBusy(id); setError('');
    try {
      const { data } = await api.decideMapping(id, { decision, reason }, approvalKey);
      setNotice(`${data.id} ${data.status} by ${data.decided_by}.`); await load(); if (data.status === 'approved' && onApproved) onApproved();
    } catch (failure) { setError(apiErrorMessage(failure)); }
    setBusy('');
  };
  if (!state) return error ? <p role="alert">{error}</p> : <p role="status">Loading mapping profiles…</p>;
  const rows = draft ? draft.coverage : state.coverage;
  const pending = state.profiles.filter(profile => profile.status === 'proposed');
  return <div className="change-impact__result">
    <p className="eif-panel__meta">The mapping profile tells change impact which ontology relations play which role. The mapping agent suggests it from the data, a graph analyst proposes it and a data steward approves it with a personal key. Change impact uses the newest approved profile.</p>
    <p><strong>Active profile:</strong> {state.active ? `${state.active.id} v${state.active.version}, approved by ${state.active.decided_by} (${state.active.suggested_by})` : 'None approved: the built-in role names are used.'}</p>
    <div className="golden-config__actions">
      <button type="button" className="eif-button eif-button--secondary" disabled={Boolean(busy)} onClick={() => suggest(false)}>{busy === 'rules' ? 'Suggesting…' : 'Suggest mapping'}</button>
      <button type="button" className="eif-button eif-button--secondary" disabled={Boolean(busy)} onClick={() => suggest(true)}>{busy === 'ai' ? 'Asking the AI agent…' : 'Suggest with AI agent'}</button>
      {draft && <button type="button" className="eif-button" disabled={Boolean(busy)} onClick={propose}>{busy === 'propose' ? 'Proposing…' : 'Propose this profile'}</button>}
    </div>
    {error && <p role="alert">{error}</p>}
    {notice && <p role="status">{notice}</p>}
    {draft?.ai_problems?.length > 0 && <p className="eif-panel__meta">{draft.ai_problems.join(' ')}</p>}
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>{draft ? `Suggested mapping (${draft.suggested_by}) — edit before proposing` : 'Role coverage with the active profile'}</caption>
      <thead><tr><th scope="col">Role</th><th scope="col">Meaning</th><th scope="col">Ontology relation</th><th scope="col">Links in data</th><th scope="col">Example</th><th scope="col">Basis</th><th scope="col">Status</th></tr></thead>
      <tbody>{rows.map(row => <tr key={row.role}>
        <th scope="row">{row.role}{row.required ? ' *' : ''}</th>
        <td>{row.meaning}</td>
        <td>{draft ? <select aria-label={`${row.role} relation`} value={draft.predicates[row.role] || ''} onChange={event => setDraft({ ...draft, predicates: { ...draft.predicates, [row.role]: event.target.value }, coverage: draft.coverage.map(r => r.role === row.role ? { ...r, predicate: event.target.value || r.role } : r) })}>
          <option value="">(not mapped)</option>{draft.available_predicates.map(name => <option key={name} value={name}>{name}</option>)}</select> : row.predicate}</td>
        <td>{row.links}</td><td>{row.example || '—'}</td>
        <td>{draft?.basis?.[row.role]?.how || '—'}</td>
        <td><span className={`golden-config__outcome golden-config__outcome--${STATUS[row.status]}`}>{STATUS_LABEL[row.status]}</span></td>
      </tr>)}</tbody>
    </table></div>
    {draft && Object.keys(draft.checks).length > 0 && <p className="eif-panel__meta">Requirement checks (matched by unit): {Object.entries(draft.checks).map(([req, prop]) => `${req} → ${prop}`).join(', ')}</p>}
    <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
      <caption>Profiles</caption>
      <thead><tr><th scope="col">Profile</th><th scope="col">Status</th><th scope="col">Suggested by</th><th scope="col">Proposed by</th><th scope="col">Decided by</th><th scope="col">Relations mapped</th></tr></thead>
      <tbody>{state.profiles.length ? state.profiles.map(profile => <tr key={profile.id}><th scope="row">{profile.id} v{profile.version}</th><td>{profile.status}</td>
        <td>{profile.suggested_by}</td><td>{profile.proposed_by}<br /><span className="eif-panel__meta">{profile.proposed_at}</span></td>
        <td>{profile.decided_by ? <>{profile.decided_by}<br /><span className="eif-panel__meta">{profile.reason}</span></> : '—'}</td><td>{Object.keys(profile.predicates).length}</td></tr>)
        : <tr><td colSpan={6}>No profiles yet.</td></tr>}</tbody>
    </table></div>
    {pending.length > 0 && <fieldset className="ci-steward">
      <legend>Data steward decision</legend>
      <label className="eif-field">Personal approval key (kept in this page only)<input type="password" autoComplete="off" value={approvalKey} onChange={event => setApprovalKey(event.target.value)} /></label>
      <label className="eif-field">Reason<input value={reason} maxLength={400} onChange={event => setReason(event.target.value)} /></label>
      {pending.map(profile => <div key={profile.id} className="golden-config__actions">
        <span>{profile.id} v{profile.version}</span>
        <button type="button" className="eif-button" disabled={Boolean(busy) || !approvalKey} onClick={() => decide(profile.id, 'approve')}>Approve</button>
        <button type="button" className="eif-button eif-button--secondary" disabled={Boolean(busy) || !approvalKey} onClick={() => decide(profile.id, 'reject')}>Reject</button>
      </div>)}
    </fieldset>}
  </div>;
}
