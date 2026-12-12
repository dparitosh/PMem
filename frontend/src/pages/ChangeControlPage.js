import GovernedChangeSource from '../Components/GovernedChangeSource';
import ApprovalMatrixSettings from '../Components/ApprovalMatrixSettings';
import WorkflowDefinitionActions from '../Components/WorkflowDefinitionActions';
import PipelinePublicationRequest from '../Components/PipelinePublicationRequest';
import { businessText } from '../utils/businessText';
import React, {useCallback,useEffect,useRef,useState} from 'react';
import {apiClient,dataPipelineAPI} from '../services/apiClient';
import {agenticClient,agenticAPI} from '../services/agenticApi';
import {getCredentialProfile,serviceAuthHeaders} from '../services/serviceAuth';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import './ChangeControlPage.css';
import ChangeDossier from '../Components/ChangeDossier';
import ReleaseChangePanel from '../Components/ReleaseChangePanel';
import NativeChangeActions from '../Components/NativeChangeActions';

function ImportPublication({runId}) {
  const [run,setRun] = useState(null);
  const [error,setError] = useState('');
  useEffect(()=>{
    const controller = new AbortController();
    dataPipelineAPI.getRun(runId,{signal:controller.signal}).then(({data})=>{
      if (controller.signal.aborted) return;
      if (data?.run_id !== runId) throw new Error('The retained run could not be verified.');
      setRun(data);
    }).catch(failure=>{
      if (!controller.signal.aborted) setError(apiErrorMessage(failure,'Publication evidence could not be loaded.'));
    });
    return ()=>controller.abort();
  },[runId]);
  if (error) return <p role="alert">{error}</p>;
  if (!run) return <p role="status">Loading publication…</p>;
  if (run.change_request) return <NativeChangeActions kind="pipeline" previewId={runId}/>;
  return <PipelinePublicationRequest runId={runId} sourceSystem={run.input_manifest?.source_system || run.source_system}
    onCreated={()=>setRun(current=>({...current,change_request:true}))}/>;
}
function ImportTasks({change, onChanged}) {
  const state = change.change_state;
  const authorized = Boolean(change.order_number);
  const tasks = [
    ['Attach source', state === 'draft' ? 'Ready' : 'Retained'],
    ['Review request', ['accepted','authorized','executing','executed'].includes(state) || authorized ? 'Accepted' : state === 'rejected' ? 'Returned' : state === 'submitted' ? 'In review' : 'Pending'],
    ['Authorize order', authorized ? 'Issued' : state === 'accepted' ? 'Ready for authorization' : 'Pending'],
    [change.evidence?.operation === 'run_governed_import' ? 'Process source with Data Flow' : 'Execute approved work', change.execution_state],
    ['Verify execution', state === 'executed' ? 'Verified' : state === 'needs_recovery' ? 'Needs reconciliation' : state === 'executing' ? 'Awaiting result' : 'Pending'],
    ['Publication', change.delivery_state],
  ];
  const active = {draft:0,submitted:1,accepted:2,authorized:3,executing:4,needs_recovery:4,executed:4}[state];
  const publicationPending = state === 'executed' && change.delivery_state === 'Awaiting publication';
  const next = publicationPending ? 5 : state === 'executed' ? undefined : active;
  const guidance = [
    'Attach the source and submit it for review.',
    'Check the retained source and record the review decision.',
    'Authorize the reviewed scope to issue the change order.',
    'Run the authorized job.',
    state === 'needs_recovery' ? 'Check the retained result before retrying.' : 'Verify the retained execution result.',
    'Review the retained result against the approved semantic release before publishing.',
  ];
  const [selection,setSelection] = useState(null);
  const selected = selection?.state === state ? selection.index : next ?? active ?? 0;
  const [name] = tasks[selected];
  return <section className="change-flow" aria-label="Import workflow">
    <ol className="change-flow__track" aria-label="Workflow tasks">
      {tasks.map(([task,taskStatus],index)=><li key={task}>
        <button type="button" aria-pressed={selected===index}
          aria-current={next===index ? 'step' : undefined}
          onClick={()=>setSelection({state,index})}>
          <strong>{task}</strong><span>{taskStatus}</span>
        </button>
      </li>)}
    </ol>
    <section className="change-flow__detail" aria-label={name}>
      <h4>{selected===next ? 'Next: ' : ''}{name}</h4>
      {selected===next && <p>{guidance[selected]}</p>}
      {publicationPending && selected===5 && change.evidence?.run_id && <ImportPublication key={change.evidence.run_id} runId={change.evidence.run_id}/>}
      <dl className="change-flow__task-facts">
        <dt>Status</dt><dd>{tasks[selected][1]}</dd>
        <dt>Owner</dt><dd>{['Requester','Evidence reviewer','Release authorizer',
          change.evidence?.job_id ? 'Data Flow' : 'Ingestion','Change Control','Release authorizer'][selected]}</dd>
        {[3,4].includes(selected) && change.evidence?.job_id && <>
          <dt>Data job</dt><dd>{businessText(change.evidence.job_id)}{change.evidence.job_version && ` · ${change.evidence.job_version}`}</dd>
        </>}
        <dt>Agent</dt><dd>No agent run linked</dd>
      </dl>
      {selected===active && (selected===0
        ? <GovernedChangeSource taskId={change.identifier} onSubmitted={onChanged}/>
        : <NativeChangeActions kind="import_changes" documentImport={change.evidence?.operation==='process_documents'}
            schemaImport={change.evidence?.operation==='register_schema_ontology'} governedImport={change.evidence?.operation==='run_governed_import'}
            previewId={change.identifier} onChanged={onChanged}/>)}
    </section>
  </section>;
}

const CORRECTIVE_ORDER_STATES = {
 submitted: 'Awaiting corrective scope review',
 accepted: 'Awaiting corrective authorization',
 authorized: 'Corrective Change Order authorized',
};

const CORRECTIVE_IMPLEMENTATION_STATUS = {
 effective: 'Implementation verified and effective',
 ineffective: 'Implementation verified. Effectiveness criteria were not met.',
};

const lifecycleResourceIri = /^(?:https?:\/\/|urn:)[^\s]+$/;

function PreventionAndClosure({order, pending, requestOrder}) {
 const [planIri, setPlanIri] = useState('');
 const [controlIri, setControlIri] = useState('');
 const [recordIri, setRecordIri] = useState('');
 const [lessonIri, setLessonIri] = useState('');
 const {prevention, closure, revision} = order;
 const plan = planIri.trim();
 const control = controlIri.trim();
 const record = recordIri.trim();
 const lesson = lessonIri.trim();
 const ready = lifecycleResourceIri.test(plan) && lifecycleResourceIri.test(control) && plan !== control;
 const submitPrevention = (action, fields) =>
  requestOrder({action, expected_revision: revision, ...fields}, 'prevention');
 return <>
  <section aria-label="D7 recurrence prevention">
   <h6>D7 recurrence prevention</h6>
   {prevention ? <>
    <p role="status">{{
     submitted: 'Awaiting prevention scope review',
     accepted: 'Awaiting prevention authorization',
     authorized: 'Prevention Change Order authorized',
    }[prevention.state]}{prevention.issued_order_number && ' · ' + prevention.issued_order_number}</p>
    <details>
     <summary>Prevention records</summary>
     <dl>
      <dt>Prevention plan</dt><dd>{prevention.prevention_plan_iri}</dd>
      <dt>Updated control</dt><dd>{prevention.control_iri}</dd>
      {prevention.order_iri && <><dt>Prevention order IRI</dt><dd>{prevention.order_iri}</dd></>}
      {prevention.record_iri && <><dt>Verified control update</dt><dd>{prevention.record_iri}</dd></>}
     </dl>
    </details>
    {prevention.state === 'submitted' && <button type="button" disabled={pending}
     onClick={() => submitPrevention('accept')}>Accept prevention scope</button>}
    {prevention.state === 'accepted' && <button type="button" disabled={pending}
     onClick={() => submitPrevention('authorize')}>Authorize prevention order</button>}
    {prevention.state === 'authorized' && !prevention.record_iri && <form onSubmit={event => {
     event.preventDefault();
     if (lifecycleResourceIri.test(record)) requestOrder({expected_revision: revision, prevention_record_iri: record}, 'prevention-evidence');
    }}>
     <label>Control update record IRI <input required maxLength={1024} value={recordIri}
      onChange={event => setRecordIri(event.target.value)}/></label>
     <button type="submit" disabled={pending || !lifecycleResourceIri.test(record)}>Verify prevention evidence</button>
    </form>}
    {prevention.record_iri && <p role="status">Control update verified.</p>}
   </> : <form onSubmit={event => {
    event.preventDefault();
    if (ready) submitPrevention('prepare', {prevention_plan_iri: plan, control_iri: control});
   }}>
    <label>Published prevention plan IRI <input required maxLength={1024} value={planIri}
     onChange={event => setPlanIri(event.target.value)}/></label>
    <label>Updated control IRI <input required maxLength={1024} value={controlIri}
     onChange={event => setControlIri(event.target.value)}/></label>
    <button type="submit" disabled={pending || !ready}>Prepare prevention order</button>
   </form>}
  </section>
  {prevention?.record_iri && <section aria-label="D8 closure">
   <h6>D8 closure</h6>
   {closure ? <>
    <p role="status">{closure.evidence_mode === 'demonstration' ? 'Demonstration case closed' : 'Case closed'}</p>
    <dl><dt>Closed by</dt><dd>{closure.closed_by}</dd><dt>Closure lesson</dt><dd>{closure.lesson_iri}</dd></dl>
   </> : <form onSubmit={event => {
    event.preventDefault();
    if (lifecycleResourceIri.test(lesson)) requestOrder({expected_revision: revision, lesson_iri: lesson}, 'closure');
   }}>
    <label>Published closure lesson IRI <input required maxLength={1024} value={lessonIri}
     onChange={event => setLessonIri(event.target.value)}/></label>
    <button type="submit" disabled={pending || !lifecycleResourceIri.test(lesson)}>Close 8D case</button>
   </form>}
  </section>}
 </>;
}

function CorrectiveOrder({runId}) {
 const [order, setOrder] = useState(undefined);
 const [workIri, setWorkIri] = useState('');
 const [resultIri, setResultIri] = useState('');
 const [error, setError] = useState('');
 const [pending, setPending] = useState(true);
 const inFlight = useRef(null);
 const endpoint = buildSemanticServiceUrl('oslc', '/api/v1/change-control/corrective-orders/' + encodeURIComponent(runId));
 const requestOrder = useCallback(async (body, operation = '') => {
  if (inFlight.current) return;
  const token = body && getCredentialProfile('PROJECT_APPROVAL_TOKEN');
  if (body && !token) {
   setError('Connect personal approval access to continue.');
   return;
  }
  const controller = new AbortController();
  inFlight.current = controller;
  setPending(true);
  setError('');
  try {
   const commandUrl = operation ? endpoint + '/' + operation : endpoint;
   const {data} = body
    ? await apiClient.post(commandUrl, body,
      {signal: controller.signal, headers: {Authorization: 'Bearer ' + token}, timeout: 45000})
    : await apiClient.get(endpoint, {signal: controller.signal});
   const current = data?.order;
   if (current !== null && (!current || !Object.hasOwn(CORRECTIVE_ORDER_STATES, current.state)
       || !Number.isInteger(current.revision) || current.revision < 1
       || (current.state === 'authorized' && !current.issued_order_number))) {
    throw new Error('The corrective order response could not be verified.');
   }
   const implementation = current?.implementation;
   if (implementation && (!Object.hasOwn(CORRECTIVE_IMPLEMENTATION_STATUS, implementation.status)
       || !implementation.actual_work_iri || !implementation.effectiveness_result_iri || !implementation.verified_by)) {
    throw new Error('The implementation evidence response could not be verified.');
   }
   if (operation === 'implementation-evidence' && (!implementation || implementation.actual_work_iri !== body.actual_work_iri
       || implementation.effectiveness_result_iri !== body.effectiveness_result_iri)) {
    throw new Error('The implementation evidence receipt does not match the submitted records.');
   }
   const prevention = current?.prevention;
   const closure = current?.closure;
   if (prevention && (implementation?.status !== 'effective'
       || !Object.hasOwn(CORRECTIVE_ORDER_STATES, prevention.state)
       || !prevention.prevention_plan_iri || !prevention.control_iri
       || (prevention.state === 'authorized' && !prevention.issued_order_number)
       || (prevention.record_iri && prevention.state !== 'authorized'))) {
    throw new Error('The prevention order response could not be verified.');
   }
   if (closure && (!prevention?.record_iri || closure.status !== 'closed' || !closure.lesson_iri || !closure.closed_by)) {
    throw new Error('The closure response could not be verified.');
   }
   if ((operation === 'prevention' && (!prevention || (body.action === 'prepare' &&
          (prevention.prevention_plan_iri !== body.prevention_plan_iri || prevention.control_iri !== body.control_iri))))
       || (operation === 'prevention-evidence' && prevention?.record_iri !== body.prevention_record_iri)
       || (operation === 'closure' && closure?.lesson_iri !== body.lesson_iri)) {
    throw new Error('The receipt does not match the submitted prevention or closure records.');
   }
   if (!controller.signal.aborted) setOrder(current);
  } catch (failure) {
   if (!controller.signal.aborted) setError(apiErrorMessage(failure, 'The corrective order could not be loaded.'));
  } finally {
   if (inFlight.current === controller) inFlight.current = null;
   if (!controller.signal.aborted) setPending(false);
  }
 }, [endpoint]);

 useEffect(() => {
  requestOrder();
  return () => {
   inFlight.current?.abort();
   inFlight.current = null;
  };
 }, [requestOrder]);

 const work = workIri.trim();
 const result = resultIri.trim();
 const ready = lifecycleResourceIri.test(work) && lifecycleResourceIri.test(result) && work !== result;
 return <section aria-label="Corrective Change Order">
  <h5>Corrective Change Order</h5>
  {error && <p role="alert">{error}</p>}
  {pending && <p role="status">Checking corrective order…</p>}
  {order === null && <p>Awaiting a separate corrective Change Order.</p>}
  {order && <p role="status">{CORRECTIVE_ORDER_STATES[order.state]}
   {order.issued_order_number && ' · ' + order.issued_order_number}</p>}
  {order === null && <button type="button" disabled={pending} onClick={() => requestOrder({action:'prepare', expected_revision:0})}>Prepare corrective order</button>}
  {order?.state === 'submitted' && <button type="button" disabled={pending}
   onClick={() => requestOrder({action:'accept', expected_revision:order.revision})}>Accept corrective scope</button>}
  {order?.state === 'accepted' && <button type="button" disabled={pending}
   onClick={() => requestOrder({action:'authorize', expected_revision:order.revision})}>Authorize corrective order</button>}
  {order?.state === 'authorized' && <section aria-label="D6 implementation and effectiveness">
   <h6>D6 implementation and effectiveness</h6>
   {order.implementation ? <>
    <p role="status">{order.implementation.evidence_mode === 'demonstration'
     ? 'Demonstration evidence · ' + (order.implementation.status === 'effective' ? 'Effective outcome' : 'Ineffective outcome')
     : CORRECTIVE_IMPLEMENTATION_STATUS[order.implementation.status]}</p>
    <dl><dt>Verified by</dt><dd>{order.implementation.verified_by}</dd></dl>
    <details>
     <summary>Evidence records</summary>
     <dl>
      <dt>Actual work</dt><dd>{order.implementation.actual_work_iri}</dd>
      <dt>Effectiveness test result</dt><dd>{order.implementation.effectiveness_result_iri}</dd>
      {order.order_iri && <><dt>Corrective order IRI</dt><dd>{order.order_iri}</dd></>}
     </dl>
    </details>
   </> : <form onSubmit={event => {
    event.preventDefault();
    if (ready) requestOrder({expected_revision: order.revision,
     actual_work_iri: work, effectiveness_result_iri: result}, 'implementation-evidence');
   }}>
    <p>Awaiting verified implementation and test evidence.</p>
    {order.order_iri && <dl><dt>Corrective order IRI</dt><dd>{order.order_iri}</dd></dl>}
    <label>Actual work record IRI <input required value={workIri} maxLength={1024}
     onChange={event => setWorkIri(event.target.value)}/></label>
    <label>Effectiveness test result IRI <input required value={resultIri} maxLength={1024}
     onChange={event => setResultIri(event.target.value)}/></label>
    <button type="submit" disabled={pending || !ready}>Verify implementation evidence</button>
   </form>}
  </section>}
  {order?.implementation?.status === 'effective' &&
   <PreventionAndClosure order={order} pending={pending} requestOrder={requestOrder}/>}
  {error && <button type="button" disabled={pending} onClick={() => requestOrder()}>Refresh corrective order</button>}
 </section>;
}

function RetainedDecision({change}) {
 const [state, setState] = useState(null);
 const request = useRef(null);
 useEffect(() => () => request.current?.abort(), []);
 const attempt = useRef(null);
 const load = useCallback(async (start = false, reassess = false, background = false) => {
  request.current?.abort();
  const controller = new AbortController();
  request.current = controller;
  if (!background) setState({loading: true});
  try {
   const id = encodeURIComponent(change.evidence.reconciliation_id);
   const url = buildSemanticServiceUrl('agentic', '/api/v1/plm-decisions/' + id);
   if (reassess) attempt.current = window.crypto.randomUUID();
   const options = {signal: controller.signal, timeout: 15000,
    params: attempt.current ? {attempt_id: attempt.current} : undefined};
   if (start) await agenticClient.post(url, null, options);
   const {data} = reassess
    ? await agenticClient.post(url + '/reassess', null, options)
    : await agenticClient.get(url, options);
   if (data?.decision_case?.governed_request_id !== change.identifier || !data?.decision?.status) {
    throw new Error('The decision could not be verified for this Change Request.');
   }
   if (!controller.signal.aborted) setState({decision: data.decision, decisionCase: data.decision_case});
  } catch (error) {
   if (!controller.signal.aborted) setState({error: error.response?.status === 404
    ? 'No decision review has been retained for this change and session.'
    : apiErrorMessage(error, 'The decision could not be verified.')});
  }
 }, [change.evidence.reconciliation_id, change.identifier]);
 useEffect(() => {
  if (!['queued', 'running', 'interrupted'].includes(state?.decision?.status)) return;
  const timer = window.setTimeout(() => load(false, false, true), 2000);
  return () => window.clearTimeout(timer);
 }, [load, state?.decision]);
 const reviewReady = change.change_state === 'executed';
 const result = state?.decision?.result;
 const measurements = new Map((result?.measurement_comparison?.alternatives || []).map(option => [option.record_id, option]));
 const exportReady = state?.decision?.status === 'completed' && result?.advisory_only === true
  && result.decision_case?.governed_request_id === change.identifier
  && Boolean(state.decisionCase.source_change_id || state.decisionCase.source_issue_id)
  && result.decision_case.source_change_id === state.decisionCase.source_change_id
  && result.decision_case.source_issue_id === state.decisionCase.source_issue_id
  && result.decision_case.source_provider_id === state.decisionCase.source_provider_id
  && Boolean(state.decision.run_id)
  && result.source_references?.decision_run_id === state.decision.run_id;
 const [reviewNote, setReviewNote] = useState('');
 const [correction, setCorrection] = useState('');
 const [signing, setSigning] = useState(false);
 const [signoffError, setSignoffError] = useState('');
 const investigation = result?.investigation;
 const hasCorrectionHandoff = result?.selected_correction &&
  result.correction_handoff?.status === 'awaiting_correction_authorization';
 const submitReview = async (event, optionIri) => {
  event.preventDefault();
  const token = getCredentialProfile('PROJECT_APPROVAL_TOKEN') || getCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN');
  if (!token) {
   setSignoffError('Connect approval access in Admin before signing.');
   return;
  }
  setSigning(true);
  setSignoffError('');
  try {
   const runId = encodeURIComponent(state.decision.run_id);
   const url = buildSemanticServiceUrl('agentic', '/api/v1/plm-decisions/goals/' + runId + (optionIri ? '/correction-selection' : '/rca-signoff'));
   const {data} = await agenticClient.post(url, {
    evidence_digest: investigation.evidence_digest, review_note: reviewNote.trim(),
    ...(optionIri ? {option_iri: optionIri} : {}),
   }, {headers: {Authorization: 'Bearer ' + token}, timeout: 45000});
   if (data?.decision_case?.governed_request_id !== change.identifier ||
       data?.source_references?.decision_run_id !== state.decision.run_id ||
       data?.investigation?.stage !== 'D5' || (optionIri && data.selected_correction?.option_iri !== optionIri)) {
    throw new Error('The signed decision could not be verified for this Change Request.');
   }
   setState(current => ({...current, decision: {...current.decision, result: data}}));
   setReviewNote('');
  } catch (error) {
   setSignoffError(apiErrorMessage(error, optionIri
    ? 'Correction selection could not be recorded.' : 'RCA signoff could not be recorded.'));
  } finally {
   setSigning(false);
  }
 };
 const exportJson = exportReady ? JSON.stringify({...result, schema_version: '1.0',
  delivery: {method: 'json_export', provider_acknowledgment: 'unverified'}}, null, 2) : '';
 const exportDecision = () => {
  if (!exportJson) return;
  const file = new Blob([exportJson], {type: 'application/json'});
  const url = URL.createObjectURL(file);
  const link = document.createElement('a');
  link.href = url;
  link.download = (change.request_number || 'engineering-decision') + '-decision.json';
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
 };
 return <section aria-label="Engineering decision" className="retained-decision">
  <h4>Engineering decision</h4>
  {!reviewReady && <p>Available after approved event processing is verified.</p>}
  {reviewReady && <button type="button" onClick={() => load(true)} disabled={signing || state?.loading || Boolean(state?.decision)}>
   Start decision review
  </button>}
  <button type="button" onClick={() => load()} disabled={signing || state?.loading || !reviewReady}>View retained decision</button>
  {(investigation?.stage === 'D4' || (investigation?.stage === 'D5' && !result.selected_correction)) &&
   <button type="button" disabled={signing || state.loading} onClick={() => {
    setSignoffError('');
    load(false, true);
   }}>Rerun RCA checks</button>}
  {state?.loading && <p role="status">Checking decision status…</p>}
  {state?.error && <p role="status">{state.error}</p>}
  {state?.decision && <div aria-live="polite">
   {result ? <>
    <strong>{result.summary}</strong>
    {!hasCorrectionHandoff && <p>{result.next_action}</p>}
    {state.decisionCase.change_order_scope === 'event_processing' && state.decisionCase.change_order_number &&
     <p>Event-processing CO: {state.decisionCase.change_order_number}</p>}
    {investigation?.findings?.length > 0 && <details>
     <summary>RCA evidence</summary>
     <p>Affected revision: {state.decisionCase.affected_item?.revision_uri}</p>
     <p>Configuration: {state.decisionCase.affected_item?.configuration}</p>
     <ul>{investigation.findings.map(finding => <li key={finding.finding_iri + finding.source_record_iri}>
      <strong>{finding.finding_type.endsWith('EscapePointFinding') ? 'Inspection escape point' : 'Occurrence cause'}</strong>
      {' · '}{finding.source_record_iri}
     </li>)}</ul>
    </details>}
    {investigation?.stage === 'D4' && investigation.evidence_digest && investigation.findings?.length > 0 &&
     <form onSubmit={event => submitReview(event)}>
      <label>RCA review note <textarea value={reviewNote} maxLength={1000} onChange={event => setReviewNote(event.target.value)}/></label>
      <button type="submit" disabled={signing || !reviewNote.trim()}>Sign off RCA</button>
     </form>}
    {investigation?.stage === 'D5' && result.options?.length > 0 && <section aria-label="Corrective options">
     <h5>Corrective options</h5>
     {result.measurement_source?.type === 'retained_provider_event' &&
      <p>Measurement source: retained provider event.</p>}
     {result.recommendation ? <p>Preferred for engineering review · Lowest recorded incremental cost</p>
      : result.measurement_comparison && <p>No preferred option established from the retained evidence.</p>}
     <ul>{result.options.map(option => <li key={option.option_iri}>
      <strong>{measurements.get(option.option_iri)?.name || option.option_iri.split(/[:/#]/).filter(Boolean).pop()}</strong>
      {' · '}{({verified: 'Both RCA findings verified', requires_verification: 'Source evidence needs verification',
       incomplete: 'Evidence for both RCA findings is incomplete',
       requirements_met: 'Meets every requirement; RCA findings not checked',
       requirements_not_met: 'Does not meet every requirement'})[option.finding_coverage]}
      {result.recommendation?.preferred_option_iris?.includes(option.option_iri) && <strong> · Preferred</strong>}
      {measurements.get(option.option_iri)?.cost_unit && measurements.get(option.option_iri)?.cost != null &&
       <span> · Incremental cost: {measurements.get(option.option_iri).cost} {measurements.get(option.option_iri).cost_unit}</span>}
      {measurements.has(option.option_iri) && <details>
       <summary>Measured criteria</summary>
       <ul>{measurements.get(option.option_iri).checks.map((check, index) => <li key={check.requirement_id + ':' + index}>
        {businessText(check.property)}: {check.values.length ? check.values.join(' / ') + ' ' + check.unit : 'Measurement unavailable'}
        {' · Required '}{check.operator} {check.limit} {check.unit}
        {' · '}{({met: 'Meets', not_met: 'Falls short', unknown: 'Unverified'})[check.status]}
        {check.sources.length > 0 && <span> · Evidence: {check.sources.join(', ')}</span>}
       </li>)}</ul>
      </details>}
      <details>
       <summary>View option evidence</summary>
       <dl>
        <dt>Change request</dt><dd>{state.decisionCase.change_request_number || state.decisionCase.source_change_id}</dd>
        {state.decisionCase.source_issue_id && <><dt>Originating issue</dt><dd>{state.decisionCase.source_issue_id}</dd></>}
        <dt>Affected revision</dt><dd>{state.decisionCase.affected_item?.revision_uri || 'Not linked'}</dd>
        <dt>Configuration</dt><dd>{state.decisionCase.affected_item?.configuration || 'Not linked'}</dd>
        <dt>Option identifier</dt><dd>{option.option_iri}</dd>
       </dl>
       {option.evidence?.length > 0 ? <ul>{option.evidence.map(item => typeof item === 'string' ? <li key={item}>{item}</li> : <li key={item.finding_iri + item.evidence_iri}>
        <strong>{item.finding_type?.endsWith('EscapePointFinding') ? 'Inspection escape point' : 'Occurrence cause'}</strong>
        {' · '}{item.source_record_iri}
       </li>)}</ul> : <p>No verified QM evidence for this option.</p>}
      </details>
     </li>)}</ul>
     {result.selected_correction ? <dl>
      <dt>Selected correction</dt><dd>{measurements.get(result.selected_correction.option_iri)?.name || result.selected_correction.option_iri}</dd>
      <dt>Decision rationale</dt><dd>{result.selected_correction.rationale}</dd>
      <dt>Selected by</dt><dd>{result.selected_correction.selected_by}</dd>
      {result.correction_handoff?.status === 'awaiting_correction_authorization' ? <>
       <dt>Governing change request</dt><dd>{result.correction_handoff.change_request_number || result.correction_handoff.source_change_id}</dd>
      </> : <><dt>Next step</dt><dd>Authorize the correction through a Change Order.</dd></>}
     </dl> : result.options.some(option => option.finding_coverage === 'verified' && measurements.get(option.option_iri)?.feasible) &&
      <form onSubmit={event => submitReview(event, correction)}>
       <label>Corrective option <select value={correction} onChange={event => setCorrection(event.target.value)}>
        <option value="">Select an option</option>
        {result.options.filter(option => option.finding_coverage === 'verified' && measurements.get(option.option_iri)?.feasible)
         .map(option => <option key={option.option_iri} value={option.option_iri}>{measurements.get(option.option_iri).name}</option>)}
       </select></label>
       <label>Decision rationale <textarea value={reviewNote} maxLength={1000} onChange={event => setReviewNote(event.target.value)}/></label>
       <button type="submit" disabled={signing || !correction || !reviewNote.trim()}>Record correction selection</button>
      </form>}
     {hasCorrectionHandoff && <CorrectiveOrder key={state.decision.run_id} runId={state.decision.run_id}/>}
     {!result.measurement_comparison && <p>Link engineering criteria and measurements for this revision and configuration.</p>}
    </section>}
    {signoffError && <p role="alert">{signoffError}</p>}
    {exportReady && <>
     <button type="button" onClick={exportDecision}>Download PLM decision JSON</button>
     <details>
      <summary>Preview PLM export</summary>
      <textarea aria-label="PLM decision JSON" readOnly rows={8} value={exportJson}/>
     </details>
    </>}
   </> : <p>Decision status: {state.decision.status}</p>}
  </div>}
 </section>;
}

const SOURCES=[['all','All workspaces'],['releases','Source-to-release changes'],['merges','Ontology merges'],['bridges','Instance mappings'],['publications','Ontology publications'],['definitions','Workflow definitions'],['workflow_changes','Workflow maintenance changes'],['import_changes','Engineering record loads'],['event_changes','Event processing'],['pipeline','Data Flow runs'],['product_changes','Product release requests'],['products','Published product records'],['learning','Learning reviews']];
const VIEWS=[['requests','Change requests'],['orders','Change orders'],['workflows','Workflow records']];
const isRequest=row=>row.type==='oslc_cm:ChangeRequest'||Boolean(row.request_number);
const hasPublicationReceipt=row=>row.receipt_retained&&!['workflow_changes','import_changes'].includes(row.source_kind);
const publicationState=row=>['workflow_changes','import_changes'].includes(row.source_kind)?row.delivery_state:hasPublicationReceipt(row)?'Published':row.change_state==='needs_recovery'?'Verification needed':['submitted','accepted','authorized'].includes(row.change_state)?'Awaiting publication':row.delivery_state;
const readSelection=()=>{
 const params=new URLSearchParams(window.location.hash.split('?')[1]||'');
 const known=value=>SOURCES.some(([id])=>id===value);
 const source=known(params.get('source')) ? params.get('source') : 'all';
 const recordSource=params.get('record_source') || source;
 const value=Number(params.get('offset')||0);
 const returnTo=params.get('return_to')||'';
 return {returnTo:returnTo.startsWith('#/ontology?')?returnTo:'',source,recordSource:known(recordSource)&&recordSource!=='all'?recordSource:null,
  view:VIEWS.some(([id])=>id===params.get('view'))?params.get('view'):'requests',
  scope:['engineering','platform'].includes(params.get('scope'))?params.get('scope'):'all',
  record:params.get('record')||'',offset:Number.isInteger(value)&&value>=0&&value<=100000&&value%25===0?value:0};
};
const navigate=patch=>{
 const params=new URLSearchParams(window.location.hash.split('?')[1]||'');
 Object.entries(patch).forEach(([key,value])=>{if(value==null||value==='')params.delete(key);else params.set(key,String(value));});
 const hash='#/change-control'+(params.size?'?'+params.toString():'');
 if(window.location.hash!==hash){window.history.pushState(null,'',hash);window.dispatchEvent(new HashChangeEvent('hashchange'));}
};
export default function ChangeControlPage(){
 const [routeSelection,setRouteSelection]=useState(readSelection);
 useEffect(()=>{const changed=()=>setRouteSelection(readSelection());window.addEventListener('hashchange',changed);window.addEventListener('popstate',changed);return()=>{window.removeEventListener('hashchange',changed);window.removeEventListener('popstate',changed);};},[]);
 const {source,offset,view,scope,record:recordId,recordSource,returnTo}=routeSelection;
 const [windchill,setWindchill]=useState({});
 useEffect(()=>{if(recordId)return undefined;const controller=new AbortController();const list=agenticAPI.changeIntelligence?.windchillChanges;if(!list)return undefined;list({signal:controller.signal}).then(({data})=>{if(!controller.signal.aborted)setWindchill(Object.fromEntries((data?.changes||[]).filter(c=>c.change_control_record).map(c=>[c.change_control_record,c])));}).catch(()=>{});return()=>controller.abort();},[recordId]);
 const engineering=row=>row.source_kind==='event_changes'; // event processing requests come from the Windchill poller
 const listSource=scope==='engineering'?'event_changes':source;
 const [query,setQuery]=useState(''),[revision,setRevision]=useState(0);
 const [state,setState]=useState({loading:true,records:[],coverage:[],error:''});
 const [selectionError,setSelectionError]=useState('');
 const [creating,setCreating]=useState(false);
 const [creationError,setCreationError]=useState('');
 const startImportChange=async()=>{
  setCreating(true);setCreationError('');
  try {
   const {data}=await apiClient.post(buildSemanticServiceUrl('ingestion','/api/v1/import/changes'),new FormData(),{
    headers:serviceAuthHeaders('/api/v1/import/changes','post'),
   });
   if(!data?.task_id)throw new Error('Missing change reference');
   navigate({source:'import_changes',view:'requests',record_source:'import_changes',record:data.task_id,offset:0});
   setRevision(value=>value+1);
  } catch(error){setCreationError(apiErrorMessage(error,'Could not start the import change.'));}
  finally{setCreating(false);}
 };
 const [detail,setDetail]=useState(null),[detailPending,setDetailPending]=useState(false);
 const request=useRef(null),detailRequest=useRef(null);
 const expectedKey=recordSource&&recordId?`${recordSource}:${recordId}`:null;
 const selected=detail?.record_key===expectedKey?detail:null;
 const detailLoading=Boolean(expectedKey&&detailPending);
 const openChange=row=>navigate({record:row.identifier,record_source:row.source_kind||row.record_key.split(':')[0]});
 const closeDetails=()=>{detailRequest.current?.abort();setDetailPending(false);setDetail(null);navigate({record:null,record_source:null});};
 useEffect(()=>{
  const invalidate=()=>{request.current?.abort();detailRequest.current?.abort();setDetailPending(false);setDetail(null);setSelectionError('');setState({loading:true,records:[],coverage:[],error:''});setRevision(value=>value+1);};
  const refresh=()=>setRevision(value=>value+1);
  const events=['eif:credentials-changed','eif:credentials-cleared','eif:session-replaced','eif:session-expired'];
  events.forEach(name=>window.addEventListener(name,invalidate));window.addEventListener('eif:access-verified',refresh);
  return()=>{events.forEach(name=>window.removeEventListener(name,invalidate));window.removeEventListener('eif:access-verified',refresh);};
 },[]);
 useEffect(()=>{
  const controller=new AbortController();request.current=controller;
  setState({loading:true,records:[],coverage:[],error:''});
  apiClient.get(buildSemanticServiceUrl('oslc','/api/v1/change-control/records'),{signal:controller.signal,timeout:30000,params:{source:listSource,limit:25,offset}}).then(response=>{
   const data=response.data;if(!Array.isArray(data?.records)||!Array.isArray(data?.coverage)||data.records.some(row=>!row||typeof row.record_key!=='string'||typeof row.identifier!=='string'||typeof row.review_state!=='string'||typeof row.execution_state!=='string'||typeof row.delivery_state!=='string')||data.coverage.some(row=>!row||typeof row.source!=='string'||typeof row.status!=='string'))throw new Error('Invalid change evidence response');
   if(!controller.signal.aborted)setState({...data,loading:false,error:''});
  }).catch(error=>{if(!controller.signal.aborted)setState({loading:false,records:[],coverage:[],error:apiErrorMessage(error,'Change evidence could not be loaded. No decision state was verified.')});});
  return()=>{controller.abort();if(request.current===controller)request.current=null;};
 },[listSource,revision,offset]);
 useEffect(()=>{
  setDetail(null);setSelectionError('');setDetailPending(Boolean(expectedKey));
  if(!expectedKey)return;
  const controller=new AbortController();detailRequest.current=controller;
  apiClient.get(buildSemanticServiceUrl('oslc',`/api/v1/change-control/records/${encodeURIComponent(recordSource)}/${encodeURIComponent(recordId)}`),{signal:controller.signal,timeout:15000}).then(({data})=>{
   if(controller.signal.aborted)return;
   if(data?.record_key!==expectedKey||data.identifier!==recordId||['review_state','execution_state','delivery_state'].some(key=>typeof data[key]!=='string'))throw new Error('Selected evidence identity or contract mismatch');
   setDetail(data);
  }).catch(error=>{if(!controller.signal.aborted)setSelectionError(apiErrorMessage(error,'Detailed change dossier could not be loaded. No decision state was verified.'));})
   .finally(()=>{if(!controller.signal.aborted)setDetailPending(false);});
  return()=>{controller.abort();if(detailRequest.current===controller)detailRequest.current=null;};
 },[expectedKey,recordId,recordSource,revision]);
 const rows=state.records.filter(row=>view==='orders'?Boolean(row.order_number):view==='workflows'?!isRequest(row):isRequest(row)).filter(row=>scope==='all'||(scope==='engineering')===engineering(row)).filter(row=>[row.title,row.reference,row.request_number,row.order_number,row.subject,row.identifier,row.category,row.review_state,row.execution_state,row.delivery_state].some(value=>String(value||'').toLowerCase().includes(query.toLowerCase())));
 return <section className="change-control" aria-label="Change Control workspace">
  {returnTo && <nav aria-label="Mapping review navigation"><a href={returnTo}>← Return to mapping review</a></nav>}
  {!expectedKey&&<header className="change-control__header"><div /><button type="button" className="eif-button" disabled={creating} onClick={startImportChange}>Start import change</button><button className="eif-button eif-button--secondary" disabled={state.loading} onClick={()=>setRevision(value=>value+1)}>Refresh changes</button></header>}
  {creationError&&<p role="alert">{creationError}</p>}
  {!expectedKey&&<>
  <ApprovalMatrixSettings/>
  <ReleaseChangePanel records={state.records} loading={state.loading} onCreated={value=>{navigate({record:value.request_id,record_source:'releases'});setRevision(current=>current+1);}}/>
  <nav className="change-control__views" aria-label="Change scope">{[["all","All changes"],["engineering","Engineering changes (Windchill)"],["platform","Platform changes"]].map(([id,label])=><button key={id} aria-pressed={scope===id} onClick={()=>navigate({scope:id==="all"?null:id,record:null,record_source:null})}>{label}</button>)}</nav>
  <nav className="change-control__views" aria-label="Change registers">{VIEWS.map(([id,label])=><button key={id} aria-pressed={view===id} onClick={()=>navigate({view:id,offset:null,record:null,record_source:null})}>{label}</button>)}</nav>
  <div className="change-control__toolbar"><label>Workspace<select value={source} onChange={event=>navigate({source:event.target.value,view:event.target.value==='definitions'?'workflows':view,record:null,record_source:null,offset:null})}>{SOURCES.map(([id,name])=><option key={id} value={id}>{name}</option>)}</select></label><label>Find changes<input value={query} onChange={event=>setQuery(event.target.value)} placeholder="Name, identifier or state"/></label></div>
  {state.loading&&<p role="status">Loading retained change evidence…</p>}
  {state.error&&<p role="alert">{state.error}</p>}
  {state.partial&&<p role="alert">Partial evidence: {state.coverage.filter(row=>row.status!=='available').map(row=>row.source).join(', ')} could not be read. Missing evidence does not mean no approvals exist.</p>}
  {!state.loading&&!state.error&&<><p className="change-control__scope">{rows.length} {view==='orders'?'change orders':view==='workflows'?'workflow records':'change requests'} in loaded history{scope==='platform'?' (this page)':''}</p><div className="change-control__table"><table><thead><tr><th scope="col">Change</th><th scope="col">CR</th><th scope="col" title="Change order issued at authorization. Execution progress is shown separately.">CO</th><th scope="col">Review</th><th scope="col">Execution</th><th scope="col">Publication</th><th scope="col">Action</th></tr></thead><tbody>{rows.map(row=><tr key={row.record_key}><td>{windchill[row.identifier]?<><a className="change-control__row-title" href={`#/changes?change=${encodeURIComponent(windchill[row.identifier].number)}`}><strong>{windchill[row.identifier].number}{windchill[row.identifier].title?` · ${windchill[row.identifier].title}`:''}</strong></a><small>Windchill change</small></>:engineering(row)?<><strong className="change-control__row-title">{businessText(row.title)}</strong><small>Earlier request for a Windchill change (replaced by a newer request)</small></>:<strong className="change-control__row-title" title={businessText(row.title)}>{businessText(row.title)}</strong>}</td><td className="change-control__reference">{windchill[row.identifier]?.number||row.request_number||(row.source_kind==='definitions'?'Not applicable':isRequest(row)?'Number not retained':'Not requested')}</td><td className="change-control__reference">{row.order_number?<span title="Change order issued at authorization. It does not mean execution is complete; see Execution.">{row.order_number}</span>:(row.source_kind==='definitions'?'Not applicable':'Not issued')}</td><td>{row.review_state}</td><td><span className={row.needs_attention?'change-control__attention':''}>{row.execution_state}</span></td><td>{publicationState(row)}</td><td><button onClick={()=>openChange(row)} aria-label={`View ${row.source_kind==='definitions'?'definition':'change'} ${row.request_number||businessText(row.title)}`}>{row.source_kind==='definitions'?'View definition':'View change'}</button></td></tr>)}{!rows.length&&<tr><td colSpan={7}>No {view==='orders'?'change orders':view==='workflows'?'workflow records':'change requests'} match this view.</td></tr>}</tbody></table></div><nav className="change-control__toolbar" aria-label="Change history pages"><button disabled={offset===0} onClick={()=>navigate({offset:Math.max(0,offset-25)})}>Previous history</button><button disabled={!state.has_more} onClick={()=>navigate({offset:offset+25})}>Next history</button></nav></>}
</>}
  {detailLoading && <button type="button" onClick={closeDetails}>Back to register</button>}
  {selectionError&&<p role="alert">{selectionError} <button onClick={closeDetails}>Back to register</button></p>}
  {detailLoading&&<p role="status">Loading change…</p>}
  {selected&&<section className="change-control__detail" aria-label="Selected change evidence"><header><h3>{selected.request_number&&<span className="change-control__reference">{selected.request_number} · </span>}{businessText(selected.title)}</h3><button onClick={closeDetails}>Back to register</button></header><p>{selected.category}{selected.order_number&&` · ${selected.order_number}`}</p>{selected.source_kind==='import_changes'&&!detailLoading&&<ImportTasks key={selected.identifier} change={selected} onChanged={()=>setRevision(value=>value+1)}/>}{selected.reason&&<p>{businessText(selected.reason)}</p>}{!detailLoading&&<>{selected.source_kind==='definitions'?<><WorkflowDefinitionActions key={selected.record_key} jobId={selected.evidence?.job_id} version={selected.evidence?.version} onChanged={data=>{navigate({source:'workflow_changes',view:'requests',record_source:'workflow_changes',record:data.preview_id});setRevision(value=>value+1);}}/><dl><dt>Workflow</dt><dd>{selected.reference||selected.title}</dd><dt>Version</dt><dd>{selected.evidence?.version}</dd><dt>Owner</dt><dd>{selected.evidence?.owner||'Not recorded'}</dd><dt>Approval</dt><dd>{selected.review_state}</dd><dt>Availability</dt><dd>{selected.execution_state}</dd></dl></>:<details><summary>Change dossier</summary><ChangeDossier dossier={selected.dossier}/></details>}{selected.source_kind==='event_changes'&&<>{selected.evidence?.reconciliation_id&&<RetainedDecision key={selected.identifier} change={selected}/>}<NativeChangeActions key={selected.record_key} kind="event_changes" previewId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>{selected.evidence?.run_id&&<a href={`#/data-flow/${encodeURIComponent(selected.evidence.run_id)}`}>View Data Flow run</a>}</>} {selected.source_kind==='workflow_changes'&&<NativeChangeActions key={selected.record_key} kind="workflow_changes" previewId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>} {selected.source_kind==='releases'&&<ReleaseChangePanel requestId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>}{selected.record_key.startsWith('publications:')&&<NativeChangeActions key={selected.record_key} kind="publications" previewId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>} {selected.record_key.startsWith('pipeline:')&&selected.type!=='oslc_cm:ChangeRequest'&&!selected.receipt_retained&&selected.source_status==='completed'&&['normalize-ceim','validate-semantic-batch','normalize-unstructured-ceim','connector-ceim-normalize'].includes(selected.evidence?.job_type)&&<PipelinePublicationRequest key={selected.record_key} runId={selected.identifier} sourceSystem={selected.evidence?.source_system||''} onCreated={()=>{navigate({view:'requests'});setRevision(value=>value+1);}}/>} {selected.record_key.startsWith('pipeline:')&&selected.type==='oslc_cm:ChangeRequest'&&<NativeChangeActions key={selected.record_key} kind="pipeline" previewId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>} {selected.record_key.startsWith('product_changes:')&&<NativeChangeActions key={selected.record_key} kind="product_changes" previewId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>}{selected.record_key.startsWith('merges:')&&<NativeChangeActions key={selected.record_key} previewId={selected.identifier} onChanged={()=>setRevision(value=>value+1)}/>} {selected.record_key.startsWith('bridges:')&&String(selected.evidence?.preview_id||selected.identifier).startsWith('bridge-preview-')&&<NativeChangeActions key={selected.record_key} kind="bridges" previewId={selected.evidence?.preview_id||selected.identifier} onChanged={data=>{if(data.publication_id!==selected.identifier)navigate({record:data.publication_id,record_source:'bridges'});setRevision(value=>value+1);}}/>}</>}{selected.source_kind==='import_changes'&&selected.evidence?.operation==='register_schema_ontology'&&selected.evidence.ontology_id&&<a href={`#/ontology?ontology_id=${encodeURIComponent(selected.evidence.ontology_id)}`}>View registered ontology</a>}<details><summary>Governance evidence</summary><dl><dt>Owning service</dt><dd>{selected.owner_service}</dd><dt>Authorization scope</dt><dd>{selected.authorization_kind} · {selected.authorization_actor||'No actor recorded'}</dd><dt>Policy checks</dt><dd>{businessText(selected.policy_assessment)} (not approval)</dd></dl><p>{businessText(selected.currentness)}</p></details><details><summary>Retained identifiers and digests</summary><dl>{Object.entries(selected.evidence||{}).map(([key,value])=><React.Fragment key={key}><dt>{key}</dt><dd>{value}</dd></React.Fragment>)}</dl></details>{selected.source_kind!=='import_changes'&&<a href={typeof selected.workspace==='string'&&selected.workspace.startsWith('#/')?selected.workspace:'#/change-control'}>{selected.source_kind==='definitions'?'Review workflow definition':'Open owning workflow'}</a>}</section>}
 </section>;
}
