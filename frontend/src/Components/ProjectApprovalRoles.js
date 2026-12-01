import React, {useEffect, useState} from 'react';
import {apiClient} from '../services/apiClient';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';

const roles = {
  evidence_reviewer: 'CR reviewer',
  release_authorizer: 'CO approver',
  rca_reviewer: 'RCA reviewer',
  decision_reviewer: 'Decision reviewer',
};
const blank = {subject: '', display_name: '', active: true, roles: []};

export default function ProjectApprovalRoles({token, directory, onDirectory}) {
  const [member, setMember] = useState(blank);
  const [issuedKey, setIssuedKey] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const url = buildSemanticServiceUrl('ontology', '/api/v1/admin/project-approval-members');

  useEffect(() => {
    const controller = new AbortController();
    onDirectory(null);
    setMember(blank);
    setIssuedKey('');
    setError('');
    setBusy(false);
    if (!token) return () => controller.abort();
    apiClient.get(url, {signal: controller.signal, headers: {'X-API-Key': token}})
      .then(({data}) => { if (!controller.signal.aborted && Array.isArray(data?.members)) onDirectory(data); })
      .catch(err => { if (!controller.signal.aborted) setError(apiErrorMessage(err)); });
    return () => controller.abort();
  }, [token, url, onDirectory]);

  async function save(event) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const {data} = await apiClient.put(url, member, {headers: {'X-API-Key': token}});
      onDirectory(data);
      setMember(blank);
    } catch (err) {
      setError(apiErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function issue() {
    setBusy(true);
    setError('');
    setIssuedKey('');
    try {
      const {data} = await apiClient.post(url + '/' + encodeURIComponent(member.subject) + '/key',
        undefined, {headers: {'X-API-Key': token}});
      setIssuedKey(data.approval_key);
    } catch (err) {
      setError(apiErrorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return <section aria-label="Project approval roles">
    <h4>Project approval roles</h4>
    {error && <p role="alert">{error}</p>}
    {directory && !directory.configured && <p>Configure the deployment organization and project.</p>}
    {directory?.configured && <form onSubmit={save}>
      <fieldset disabled={busy}>
        <legend>{directory.organization_id} / {directory.project_id}</legend>
        <label>Project member<select value={directory.members.some(row => row.subject === member.subject) ? member.subject : ''}
          onChange={event => {
            const row = directory.members.find(item => item.subject === event.target.value);
            setIssuedKey('');
            setMember(row || blank);
          }}>
          <option value="">Add member</option>
          {directory.members.map(row => <option key={row.subject} value={row.subject}>{row.display_name} ({row.subject})</option>)}
        </select></label>
        <label>Verified credential actor<input required maxLength={200} value={member.subject}
          readOnly={directory.members.some(row => row === member)}
          onChange={event => setMember({...member, subject: event.target.value})}/></label>
        <label>Display name<input required maxLength={200} value={member.display_name}
          onChange={event => setMember({...member, display_name: event.target.value})}/></label>
        {Object.entries(roles).map(([role, label]) => <label key={role}><input type="checkbox"
          checked={member.roles.includes(role)} onChange={event => setMember({...member,
            roles: event.target.checked ? [...member.roles, role] : member.roles.filter(value => value !== role),
          })}/>{label}</label>)}
        <label><input type="checkbox" checked={member.active}
          onChange={event => setMember({...member, active: event.target.checked})}/>Active</label>
        <button type="submit">Save project roles</button>
        {directory.members.some(row => row.subject === member.subject && row.active) &&
          <button type="button" onClick={issue}>Issue or rotate personal approval key</button>}
        {issuedKey && <label>Approval key (shown once, expires in 30 days)
          <input readOnly value={issuedKey} autoComplete="off"/>
        </label>}
      </fieldset>
    </form>}
  </section>;
}
