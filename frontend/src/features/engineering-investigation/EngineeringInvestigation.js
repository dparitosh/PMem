import React, { useEffect, useState } from 'react';
import { agenticAPI } from '../../services/agenticApi';
import { apiErrorMessage } from '../../utils/apiErrorMessage';
import InvestigationResult from './InvestigationResult';

const api = agenticAPI.engineeringInvestigation;
const MIN_TEXT = 20;

/** Engineering investigation: paste the analysis, review the extracted fields, confirm, then calculate. Separate from the NPI module. */
export default function EngineeringInvestigation() {
  const [text, setText] = useState('');
  const [saved, setSaved] = useState([]);
  const [analysis, setAnalysis] = useState(null);
  const [draftText, setDraftText] = useState('');
  const [result, setResult] = useState(null);
  const [recommendation, setRecommendation] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const refresh = () => api.list().then(response => setSaved(response.data.items)).catch(failure => setError(apiErrorMessage(failure)));
  useEffect(() => { refresh(); }, []);

  const show = record => {
    setAnalysis(record); setDraftText(JSON.stringify(record.draft, null, 2)); setResult(null); setRecommendation(null);
    if (record.status === 'confirmed') api.result(record.id).then(response => setResult(response.data)).catch(failure => setError(apiErrorMessage(failure)));
  };
  const run = async action => {
    setBusy(true); setError('');
    try { await action(); } catch (failure) { setError(failure instanceof SyntaxError ? 'The draft is not valid JSON. Correct it and save again.' : apiErrorMessage(failure)); }
    setBusy(false);
  };
  const extract = () => run(async () => { show((await api.create(text)).data); refresh(); });
  const save = () => run(async () => { show((await api.saveDraft(analysis.id, JSON.parse(draftText))).data); });
  const confirm = () => run(async () => {
    const response = (await api.confirm(analysis.id)).data;
    setAnalysis(response.analysis); setDraftText(JSON.stringify(response.analysis.draft, null, 2)); setResult(response.result); refresh();
  });
  const ask = () => run(async () => setRecommendation((await api.recommend(analysis.id)).data));
  const decide = (option, rationale) => run(async () => setAnalysis((await api.decide(analysis.id, option, rationale)).data));
  const remove = item => {
    if (!window.confirm(`Delete "${item.title}" permanently? This cannot be undone.`)) return;
    run(async () => {
      await api.remove(item.id);
      if (analysis?.id === item.id) { setAnalysis(null); setDraftText(''); setResult(null); setRecommendation(null); }
      refresh();
    });
  };

  const editable = analysis?.status === 'draft';
  return <section className="eif-panel ci-command" aria-label="Engineering investigation">
    <div className="golden-config__row ci-command__fields">
      <label className="eif-field ci-field"><span>Engineering analysis</span>
        <textarea aria-label="Your analysis" rows={6} maxLength={20000} value={text} onChange={event => setText(event.target.value)} /></label>
    </div>
    <div className="golden-config__actions">
      <button type="button" className="eif-button" disabled={busy || text.trim().length < MIN_TEXT} onClick={extract}>{busy ? 'Working…' : 'Extract fields'}</button>
      <span className="eif-panel__meta">Paste your analysis in your own words. The extracted fields are shown for review; nothing is calculated until you confirm them.</span>
    </div>
    {error && <p role="alert">{error}</p>}
    {saved.length > 0 && <div aria-label="Saved analyses">
      <p className="eif-panel__meta">Your analyses</p>
      <ul>{saved.map(item => <li key={item.id}><button type="button" onClick={() => run(async () => show((await api.get(item.id)).data))}>{item.title}</button> <span className="eif-panel__meta">{item.status}</span> <button type="button" aria-label={`Delete ${item.title}`} disabled={busy} onClick={() => remove(item)}>Delete</button></li>)}</ul>
    </div>}
    {analysis && <section aria-label="Review extracted fields">
      <h4>Review the extracted fields</h4>
      {analysis.problems?.length > 0 && <ul role="status">{analysis.problems.map(problem => <li key={problem}>{problem}</li>)}</ul>}
      <textarea aria-label="Draft fields" rows={22} value={draftText} readOnly={!editable} onChange={event => setDraftText(event.target.value)} />
      <div className="golden-config__actions">
        <button type="button" disabled={busy || !editable} onClick={save}>Save corrections</button>
        <button type="button" className="eif-button" disabled={busy || !editable} onClick={confirm}>Confirm and calculate</button>
      </div>
    </section>}
    {result && <InvestigationResult result={result} recommendation={recommendation} analysis={analysis} busy={busy} onAsk={ask} onDecide={decide} />}
  </section>;
}
