import React, {useEffect, useState} from 'react';
import { businessId } from '../utils/displayId';
import {apiClient, dataPipelineAPI} from '../services/apiClient';
import {selectSourceWorkflow} from '../workflows/importPresentation';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import {businessText} from '../utils/businessText';
import {getCredentialProfile} from '../services/serviceAuth';
import {createSubmissionId} from '../utils/submissionId';
import './ChangeControlPage.css';

// Source records the retained issue carries, so event processing has CEIM entities to validate.
export function issueRecords(standard, {issue_id, object_id, revision, decision_question}) {
 const description = decision_question;
 const part = {source_type: 'Part', source_id: object_id, attributes: {name: object_id + ' revision ' + revision}};
 if (standard === 'qif') return {description,
  entities: [part, {source_type: 'MeasurementResults', source_id: issue_id,
   attributes: {name: decision_question.slice(0, 160), status: 'nonconforming'}}],
  relationships: [{source_type: 'MeasurementResults', source_id: object_id, target_id: issue_id}]};
 if (standard === 'plmxml') return {description, entities: [part], relationships: []};
 return {description};
}

// Records a source system supplies in its own registered mapping-pack vocabulary (any format).
// Returns null when empty; throws when the JSON is not {entities: [...], relationships: [...]}.
export function suppliedRecords(value) {
 if (!value) return null;
 let parsed;
 try {parsed = JSON.parse(value);} catch {parsed = null;}
 if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed) || !Array.isArray(parsed.entities) ||
  !Array.isArray(parsed.relationships || []) || !parsed.entities.length ||
  !parsed.entities.every(row => row && typeof row.source_type === 'string' && typeof row.source_id === 'string')) {
  throw new Error('Source records must be JSON with an entities list of {source_type, source_id, attributes}.');
 }
 return {entities: parsed.entities, relationships: parsed.relationships || []};
}

// Optional 8D case evidence a QMS supplies with the issue; it needs a linked source Change Request.
export function decisionProjection(text) {
 const turtle = text('projection_turtle');
 if (!turtle) return null;
 return {case_iri: text('projection_case_iri'), option_iri: text('projection_option_iri'), turtle};
}

function IssueIntake({onCreated, onCancel}) {
 const [sources, setSources] = useState(null);
 const [sourceId, setSourceId] = useState('');
 const [error, setError] = useState('');
 const [busy, setBusy] = useState(false);
 const [eventId] = useState(() => createSubmissionId());
 const [occurredAt] = useState(() => new Date().toISOString());
 const base = '/api/v1/pipeline/speed';
 const source = sources?.find(row => row.source_id === sourceId);
 useEffect(() => {
  const controller = new AbortController();
  apiClient.get(buildSemanticServiceUrl('dataPipeline', base + '/sources'), {signal: controller.signal})
   .then(({data}) => {
    if (!Array.isArray(data?.sources)) throw new Error('Invalid event source response');
    if (!controller.signal.aborted) setSources(data.sources.filter(row =>
     row.enabled && row.lifecycle_state === 'approved' && row.allowed_standards?.length));
   }).catch(error => {
    if (!controller.signal.aborted) setError(apiErrorMessage(error, 'Event sources could not be loaded.'));
   });
  return () => controller.abort();
 }, []);
 const submit = async event => {
  event.preventDefault();
  const token = getCredentialProfile('SPEED_EVENT_TOKEN');
  if (!token) {setError('Connect event intake access in Admin before creating an issue.');return;}
  if (!source || busy) return;
  const values = new FormData(event.currentTarget);
  const text = key => String(values.get(key) || '').trim();
  if (['issue_id', 'object_id', 'revision', 'decision_question'].some(key => !text(key))) {
   setError('Enter the issue, affected item, revision and problem.');return;
  }
  if (text('projection_turtle') && !(text('change_id') && text('projection_case_iri') && text('projection_option_iri'))) {
   setError('Decision evidence needs the source CR ID, case IRI and proposed option IRI.');return;
  }
  let comparison = null;
  if (text('measurement_comparison')) {
   try {comparison = JSON.parse(text('measurement_comparison'));} catch {comparison = null;}
   if (!comparison || typeof comparison !== 'object' || Array.isArray(comparison)) {
    setError('Measurement comparison must be a JSON object.');return;
   }
  }
  let supplied = null;
  try {supplied = suppliedRecords(text('source_records'));} catch (failure) {setError(failure.message);return;}
  setBusy(true);
  setError('');
  try {
   const {data} = await apiClient.post(buildSemanticServiceUrl('dataPipeline', base + '/plm/sources/' +
    encodeURIComponent(sourceId) + '/events'), {
     event_id: eventId, occurred_at: occurredAt, standard: text('standard'),
     issue_id: text('issue_id'), object_id: text('object_id'), revision: text('revision'),
     revision_uri: text('revision_uri') || null, configuration_context: text('configuration_context') || null,
     change_id: text('change_id') || null, decision_question: text('decision_question'),
     decision_type: 'permanent_correction', decision_projection: decisionProjection(text), records: {...issueRecords(text('standard'), {issue_id: text('issue_id'),
      object_id: text('object_id'), revision: text('revision'), decision_question: text('decision_question')}),
      ...(supplied || {}),
      ...(comparison ? {measurement_comparison: comparison} : {})},
    }, {headers: {Authorization: 'Bearer ' + token}});
   if (!data?.tracking_id || data.source_id !== sourceId) throw new Error('The retained issue could not be verified.');
   onCreated();
  } catch (error) {setError(apiErrorMessage(error, 'The issue could not be retained.'));}
  finally {setBusy(false);}
 };
 return <form onSubmit={submit} aria-label="Create Quality Issue">
  {error && <p role="alert">{error}</p>}
  {sources?.length === 0 && <p>No approved event sources are enabled.</p>}
  <fieldset disabled={busy || !sources?.length}>
   <legend>Issue details</legend>
   <label>Event source <select required value={sourceId} onChange={event => setSourceId(event.target.value)}>
    <option value="">Select a source</option>
    {sources?.map(row => <option key={row.source_id} value={row.source_id}>{row.name || row.source_id}</option>)}
   </select></label>
   {source && <label>Source format <select key={sourceId} name="standard" required>
    {source.allowed_standards.map(value => <option key={value} value={value}>{value}</option>)}
   </select></label>}
   <label>Issue ID <input name="issue_id" required maxLength={256}/></label>
   <label>Affected item <input name="object_id" required maxLength={512}/></label>
   <label>Revision <input name="revision" required maxLength={128}/></label>
   <label>Problem <textarea name="decision_question" required maxLength={2000}/></label>
   <details><summary>Source links</summary>
    <label>Source CR ID <input name="change_id" maxLength={256}/></label>
    <label>Affected revision URI <input name="revision_uri" maxLength={1024}/></label>
    <label>Configuration URI <input name="configuration_context" maxLength={1024}/></label>
    <label>Source records (JSON) <textarea name="source_records" maxLength={250000} rows={6}/></label>
   </details>
   <details><summary>QMS 8D decision evidence</summary>
    <label>Case IRI <input name="projection_case_iri" maxLength={1024}/></label>
    <label>Proposed option IRI <input name="projection_option_iri" maxLength={1024}/></label>
    <label>Decision projection (Turtle) <textarea name="projection_turtle" maxLength={250000} rows={8}/></label>
    <label>Measurement comparison (JSON) <textarea name="measurement_comparison" maxLength={250000} rows={6}/></label>
   </details>
   <button type="submit" disabled={!source}>Retain issue</button>
  </fieldset>
  <button type="button" disabled={busy} onClick={onCancel}>Cancel</button>
 </form>;
}

const issueDecisionLink = id => '#/change-control?view=requests&record_source=event_changes&record=' + encodeURIComponent(id);

function QualityIssues() {
 const [page, setPage] = useState(0);
 const [creating, setCreating] = useState(false);
 const [refresh, setRefresh] = useState(0);
 const [preparing, setPreparing] = useState(false);
 const [prepareError, setPrepareError] = useState('');
 const prepare = async issue => {
  const token = getCredentialProfile('SPEED_EVENT_TOKEN');
  if (!token) {setPrepareError('Connect event intake access in Admin.');return;}
  setPreparing(true);
  setPrepareError('');
  try {
   const {data: workflows} = await dataPipelineAPI.definitions();
   const workflow = selectSourceWorkflow(workflows?.definitions, issue.standard);
   const path = '/api/v1/pipeline/speed/plm/sources/' + encodeURIComponent(issue.provider_id) +
    '/events/' + encodeURIComponent(issue.tracking_id) + '/prepare';
   const {data} = await apiClient.post(buildSemanticServiceUrl('dataPipeline', path), workflow,
    {headers: {Authorization: 'Bearer ' + token}});
   if (data?.tracking_id !== issue.tracking_id || !data.processing_change_id) throw new Error('The processing change could not be verified.');
   window.location.hash = issueDecisionLink(data.processing_change_id);
  } catch(error) {
   setPrepareError(apiErrorMessage(error, 'Event processing could not be prepared.'));
  } finally {setPreparing(false);}
 };
 const [state, setState] = useState({loading: true});
 useEffect(() => {
  const controller = new AbortController();
  setState({loading: true});
  apiClient.get(buildSemanticServiceUrl('dataPipeline', '/api/v1/pipeline/speed/plm/quality-issues'), {
   signal: controller.signal, params: {offset: page * 25},
  }).then(({data}) => {
   if (!Array.isArray(data?.issues)) throw new Error('Invalid issue register response');
   if (!controller.signal.aborted) setState(data);
  }).catch(error => {
   if (!controller.signal.aborted) setState({error: apiErrorMessage(error, 'Quality Issues could not be loaded.')});
  });
  return () => controller.abort();
 }, [page, refresh]);
 if (state.loading) return <p role="status">Loading Quality Issues…</p>;
 if (state.error) return <p role="alert">{state.error}</p>;
 if (creating) return <IssueIntake onCancel={() => setCreating(false)} onCreated={() => {
  setCreating(false); setPage(0); setRefresh(value => value + 1);
 }}/>;
 return <>
  <button type="button" disabled={preparing} onClick={() => setCreating(true)}>Create issue</button>
  {prepareError && <p role="alert">{prepareError}</p>}
  {state.unreadable > 0 && <p role="status">Some retained events could not be verified.</p>}
  <div className="change-control__table"><table>
   <thead><tr><th scope="col">Issue</th><th scope="col">Provider</th><th scope="col">Affected item</th>
    <th scope="col">Configuration</th><th scope="col">Change request</th><th scope="col">Action</th></tr></thead>
   <tbody>{state.issues.map(issue => <tr key={issue.tracking_id}>
    <td>{issue.issue_id}</td><td>{issue.provider_id}</td>
    <td>{[issue.affected_item, issue.revision].filter(Boolean).join(' · ')}</td>
    <td title={issue.configuration || undefined}>{issue.configuration ? (businessId(issue.configuration) || 'Linked configuration') : 'Not recorded'}</td>
    <td>{issue.change?.change_request_number || issue.source_change_id || 'Not linked'}</td>
    <td>{issue.change?.governed_request_id
     ? <a href={issueDecisionLink(issue.change.governed_request_id)}>Open engineering decision</a>
     : issue.standard && issue.provider_id
      ? <button type="button" disabled={preparing} onClick={() => prepare(issue)}>Prepare change request</button>
      : 'Awaiting verified event processing'}</td>
   </tr>)}{!state.issues.length && <tr><td colSpan={6}>No retained Quality Issues on this page.</td></tr>}</tbody>
  </table></div>
  {(page > 0 || state.has_more) && <nav className="change-control__toolbar" aria-label="Issue event pages">
   <button type="button" disabled={!page} onClick={() => setPage(page - 1)}>Previous</button>
   <button type="button" disabled={!state.has_more} onClick={() => setPage(page + 1)}>Next</button>
  </nav>}
 </>;
}

export default function QualityManagementPage() {
 const [kind, setKind] = useState('issues');
 const [page, setPage] = useState(1);
 const [selected, setSelected] = useState('');
 const [list, setList] = useState({});
 const [detail, setDetail] = useState({});
 const qmType = 'http://open-services.net/ns/qm#' + (kind === 'test-cases' ? 'TestCase' : 'TestResult');
 useEffect(() => {
  const controller = new AbortController();
  if (kind === 'issues') return;
  setList({loading: true});
  apiClient.get(buildSemanticServiceUrl('oslc', `/oslc/query/${kind}`), {
   signal: controller.signal, headers: {Accept: 'application/json'},
   params: {'oslc.paging': true, 'oslc.pageSize': 25, 'oslc.pageNum': page},
  }).then(({data}) => {
   if (data?.resourceType !== kind || !Array.isArray(data.members)) throw new Error('Invalid quality register response');
   if (!controller.signal.aborted) setList({rows: data.members.filter(row =>
    row.elementId && row['rdf:type']?.includes(qmType)), more: Boolean(data.nextPage)});
  }).catch(error => {
   if (!controller.signal.aborted) setList({error: apiErrorMessage(error, 'Quality records could not be loaded.')});
  });
  return () => controller.abort();
 }, [kind, page, qmType]);
 useEffect(() => {
  if (!selected) return;
  const controller = new AbortController();
  apiClient.get(buildSemanticServiceUrl('oslc', `/oslc/resources/${encodeURIComponent(selected)}`), {
   signal: controller.signal, headers: {Accept: 'application/json'},
  }).then(({data}) => {
   if (data?.elementId !== selected || !data['rdf:type']?.includes(qmType)) throw new Error('Quality record identity could not be verified');
   if (!controller.signal.aborted) setDetail({record: data});
  }).catch(error => {
   if (!controller.signal.aborted) setDetail({error: apiErrorMessage(error, 'Quality record could not be loaded.')});
  });
  return () => controller.abort();
 }, [selected, qmType]);
 const record = detail.record;
 const status = row => row.domainProperties?.['oslc_qm:status'] || 'Not recorded';
 return <section className="change-control" aria-label="OSLC Quality Management register">

  <nav className="change-control__views" aria-label="Quality object types">
   {Object.entries({'issues': 'Issues', 'test-cases': 'Test cases', 'test-results': 'Test results'}).map(([id, label]) =>
    <button key={id} type="button" aria-pressed={id===kind} onClick={() => {setKind(id);setPage(1);setSelected('');}}>{label}</button>)}
  </nav>
  {kind === 'issues' ? <QualityIssues/> : selected ? <section className="change-control__detail" aria-label="Selected quality record">
   <header><h4>{record?.title || 'Quality record'}</h4><button type="button" onClick={() => setSelected('')}>Back to quality register</button></header>
   {detail.loading && <p role="status">Loading quality record…</p>}
   {detail.error && <p role="alert">{detail.error}</p>}
   {record && <>
    <dl><dt>Identifier</dt><dd>{record.domainProperties?.['dcterms:identifier'] || record.uri}</dd>
     <dt>Status</dt><dd>{status(record)}</dd>
     {record.domainProperties?.['dcterms:description'] && <><dt>Description</dt><dd>{record.domainProperties['dcterms:description']}</dd></>}</dl>
    <h5>Linked records</h5>
    {record.outgoingLinks?.length ? <ul>{record.outgoingLinks.map((link, index) =>
     <li key={link.relationshipElementId || index}>{businessText(link.predicate?.split(/[/#]/).pop() || link.relationshipType)}
      {' · '}{link.targetName || link.targetUriIdentity || link.targetUri}</li>)}</ul> : <p>No outgoing links recorded.</p>}
   </>}
  </section> : <>
   {list.loading && <p role="status">Loading quality records…</p>}
   {list.error && <p role="alert">{list.error}</p>}
   {list.rows && <><div className="change-control__table"><table>
    <thead><tr><th scope="col">Quality record</th><th scope="col">Identifier</th><th scope="col">Status</th><th scope="col">Action</th></tr></thead>
    <tbody>{list.rows.map(row => <tr key={row.elementId}><td>{row.title}</td><td title={row.uri}>{businessId(row.domainProperties?.['dcterms:identifier']) || businessId(row.uri) || 'Not recorded'}</td><td>{status(row)}</td>
     <td><button type="button" onClick={() => {setDetail({loading: true});setSelected(row.elementId);}} aria-label={'View quality record ' + row.title}>View record</button></td></tr>)}
     {!list.rows.length && <tr><td colSpan={4}>No published quality records on this page.</td></tr>}</tbody>
   </table></div><nav className="change-control__toolbar" aria-label="Quality register pages">
    <button type="button" disabled={page===1} onClick={() => setPage(page-1)}>Previous</button>
    <button type="button" disabled={!list.more} onClick={() => setPage(page+1)}>Next</button>
   </nav></>}
  </>}
 </section>;
}

