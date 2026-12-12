import React, { useState } from 'react';
import { agenticAPI } from '../services/agenticApi';
import { getCredentialProfile } from '../services/serviceAuth';
import { apiErrorMessage } from '../utils/apiErrorMessage';

/** Confirms that the poller may process one Windchill record. Nothing is sent until the person ticks the box and confirms. */
export default function ProcessRequestCard({ action }) {
  const [reviewed, setReviewed] = useState(false);
  const [phase, setPhase] = useState('open');
  const [message, setMessage] = useState('');
  const name = `${action.kind === 'CR' ? 'Change' : 'CAPA'} ${action.number}`;
  const confirm = async event => {
    event.preventDefault();
    const token = getCredentialProfile('PROJECT_APPROVAL_TOKEN') || getCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN');
    if (!token) { setMessage('Connect approval access in Admin before confirming.'); return; }
    setPhase('sending'); setMessage('');
    try {
      const { data } = await agenticAPI.changeIntelligence.requestProcessing(action.kind, action.number, { agent: action.agent, state: action.state, reviewed }, token);
      setPhase('sent');
      setMessage(`Requested by ${data.requested_by}. The poller starts the ${data.agent_label} within about ${data.poll_seconds} seconds. Ask "status of ${name}" to follow it.`);
    } catch (failure) {
      setPhase('open');
      setMessage(apiErrorMessage(failure, 'The request could not be sent; nothing was started.'));
    }
  };
  if (phase === 'sent') return <p role="status">{message}</p>;
  return <form onSubmit={confirm} aria-label={`Confirm processing of ${name}`} style={{ marginTop: 8 }}>
    <label><input type="checkbox" checked={reviewed} disabled={phase === 'sending'} onChange={e => setReviewed(e.target.checked)} /> I want EIF to process {name} now</label>
    <div style={{ marginTop: 6 }}><button type="submit" className="eif-button" disabled={!reviewed || phase === 'sending'}>{phase === 'sending' ? 'Sending…' : 'Confirm and process'}</button></div>
    {message && <p role="alert">{message}</p>}
  </form>;
}
