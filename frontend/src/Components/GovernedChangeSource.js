import React, {lazy, Suspense, useRef, useState} from 'react';
import {apiClient} from '../services/apiClient';
import {buildSemanticServiceUrl} from '../config';
import {getCredentialProfile} from '../services/serviceAuth';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import {governedSourceProfile} from '../workflows/importPresentation';
import {stageGovernedChangeSource} from '../workflows/governedChangeSource';

const ImportWorkspace = lazy(()=>import('../features/import/ImportWorkspace'));

export default function GovernedChangeSource({taskId, onSubmitted}) {
  const [advanced,setAdvanced] = useState(false);
  const [file, setFile] = useState(null);
  const [staged, setStaged] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const lock = useRef(false);
  const profile = file && governedSourceProfile(file.name, 'auto');

  async function submit(event) {
    event.preventDefault();
    if (lock.current || !profile) return;
    const token = getCredentialProfile('INGESTION_WRITE_TOKEN');
    if (!token) {
      setError('Connect ingestion write access in Admin.');
      return;
    }
    lock.current = true;
    setBusy(true);
    setError('');
    const options = {headers: {Authorization: `Bearer ${token}`}, timeout: 900000};
    try {
      if (!staged) {
        const form = new FormData();
        form.set('file', file);
        await stageGovernedChangeSource(taskId, form, profile, options);
        setStaged(true);
      }
      const {data} = await apiClient.post(
        buildSemanticServiceUrl('ingestion', `/api/v1/import/${encodeURIComponent(taskId)}/change/submit`),
        {}, options,
      );
      if (data?.task_id !== taskId || data.change_request?.state !== 'submitted') {
        throw new Error('Refresh the change to check its retained state.');
      }
      onSubmitted();
    } catch (failure) {
      setError(apiErrorMessage(failure, 'The attachment or submission could not be confirmed.'));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  if (advanced) return <section aria-label="Import settings"><button onClick={()=>setAdvanced(false)}>Use quick attachment</button><Suspense fallback={<p role="status">Loading import settings…</p>}><ImportWorkspace changeId={taskId} onChangeSubmitted={onSubmitted}/></Suspense></section>;
  return <form onSubmit={submit}>
    <label>Add source file <input type="file" disabled={busy || staged} onChange={event=>setFile(event.target.files[0] || null)}/></label>
    <button type="submit" disabled={!profile || busy}>{busy ? 'Preparing source…' : 'Submit for review'}</button>
    {file && !profile && <p>Use the import settings to select the format for this file.</p>}
    {error && <p role="alert">{error}</p>}
    {!busy && !staged && <button type="button" onClick={()=>setAdvanced(true)}>Import settings and other formats</button>}
  </form>;
}
