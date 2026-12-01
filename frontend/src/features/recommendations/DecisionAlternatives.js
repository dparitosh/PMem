import React, {useEffect, useRef, useState} from 'react';
import ReadGoalPanel from '../../Components/ReadGoalPanel';
import {apiClient, API_METHODS} from '../../services/apiClient';
import {agenticClient} from '../../services/agenticApi';
import {buildSemanticServiceUrl} from '../../config';
import {apiErrorMessage} from '../../utils/apiErrorMessage';

function linkedCase() {
  const params = new URLSearchParams(window.location.hash.split('?')[1] || '');
  if (params.get('service') !== 'decision-alternatives') return null;
  const nodeId = params.get('node_id')?.trim();
  if (!nodeId || nodeId.length > 256) return null;
  const scope = Object.fromEntries(['ontology_id', 'ontology_prefix']
    .map(key => [key, params.get(key)?.trim()])
    .filter(([, value]) => value && value.length <= 128));
  if (!Object.keys(scope).length) return null;
  return {node_id: nodeId, scope, name: 'Linked decision case'};
}

const criterionNames = {
  vibration: 'Vibration',
  speed: 'Operating speed',
  temperature: 'Temperature',
  outerDiameter: 'Outer diameter',
  leadTime: 'Lead time',
};

const limitLabels = {'<=': 'at most', '>=': 'at least', '<': 'below', '>': 'above', '=': 'exactly'};

function criterionName(check) {
  return criterionNames[check.property] || check.property.replace(/([a-z])([A-Z])/g, '$1 $2');
}

function measuredAgainstLimit(check) {
  const reading = check.values.length ? check.values.map(value => value + ' ' + check.unit).join(' / ') : 'no usable measurement';
  return reading + ' (required ' + (limitLabels[check.operator] || check.operator) + ' ' + check.limit + ' ' + check.unit + ')';
}

function AlternativeResults({comparison}) {
  return <section className="recommendation-object-matches" aria-label="Option comparison">
    <h3>Option comparison</h3>
    <ul className="decision-option-list">{comparison.alternatives.map(option => {
        const failed = option.checks.filter(check => check.status === 'not_met');
        const unknown = option.checks.filter(check => check.status === 'unknown');
        const preferred = comparison.preferred_record_ids.includes(option.record_id);
        const result = preferred ? 'Recommended for review' : failed.length ? 'Falls short of requirements'
          : unknown.length || !option.feasible ? 'More measurements needed' : 'Meets all checked requirements';
        const cost = option.cost != null ? [option.cost, option.cost_unit].filter(Boolean).join(' ') : 'Unknown';
        return <li className="decision-option" key={option.record_id}>
          <header className="decision-option-heading">
            <h4>{option.name}</h4>
            <span>Additional cost: {cost}</span>
          </header>
          <div>
            <strong>{result}</strong>
            {failed.map(check => <div key={check.requirement_id || check.property}>
              {criterionName(check)}: {measuredAgainstLimit(check)}
            </div>)}
            {unknown.length > 0 && <div>Unverified: {unknown.map(criterionName).join(', ')}</div>}
            {option.feasible && option.checks.length > 0 && <div>
              {option.checks.length} of {option.checks.length} checked requirements met.
            </div>}
            <details>
              <summary>View measurements and source records</summary>
              {option.external_id && <div>Option record: {option.external_id}</div>}
              <ul>{option.checks.map(check => <li key={check.requirement_id || check.property}>
                <strong>{criterionName(check)}</strong>: {measuredAgainstLimit(check)}. {' '}
                {check.status === 'met' ? 'Meets requirement.' : check.status === 'not_met' ? 'Falls short.' : 'Unverified.'}
                {check.requirement_id && <> Requirement: {check.requirement_id}.</>}
                {check.sources.length > 0 && <> Measurement record: {check.sources.join(', ')}.</>}
              </li>)}</ul>
              {option.evaluation_ids.length > 0 && <div>Test records: {option.evaluation_ids.join(', ')}</div>}
            </details>
          </div>
        </li>;
    })}</ul>
  </section>;
}

export default function DecisionAlternatives({ready, allowLinkedCase = false}) {
  const [name,setName]=useState('');
  const [selection,setSelection]=useState(() => allowLinkedCase ? linkedCase() : null);
  const [matches,setMatches]=useState(null);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [decision,setDecision]=useState(null);
  useEffect(()=>{
    setDecision(null);
    if (!ready || !selection || !(selection.scope.ontology_id || selection.scope.ontology_prefix)) return;
    const controller=new AbortController();
    const url=buildSemanticServiceUrl('agentic','/api/v1/decision-alternatives/evaluate');
    agenticClient.post(url,{node_id:selection.node_id,...selection.scope},{signal:controller.signal,timeout:30000})
      .then(({data})=>{if (!controller.signal.aborted) setDecision(data);})
      .catch(failure=>{if (!controller.signal.aborted) setDecision({error:apiErrorMessage(failure,'Decision evidence unavailable.')});});
    return ()=>controller.abort();
  },[ready, selection]);
  const request=useRef(null);
  const generation=useRef(0);
  useEffect(()=>()=>{request.current?.abort();generation.current+=1;},[]);
  const reset=()=>{request.current?.abort();generation.current+=1;setBusy(false);setSelection(null);setMatches(null);setError('');};
  useEffect(()=>{
    const events=['depo:credentials-changed','depo:credentials-cleared','depo:session-expired','depo:session-replaced','depo:access-rejected','depo:ontologies-changed'];
    events.forEach(event=>window.addEventListener(event,reset));
    return()=>events.forEach(event=>window.removeEventListener(event,reset));
  },[]);
  const find=async event=>{
    event.preventDefault(); if(!ready||!name.trim()||busy)return;
    request.current?.abort();const controller=new AbortController();request.current=controller;
    const current=++generation.current;setBusy(true);setError('');setMatches(null);setSelection(null);
    try{
      const params=new URLSearchParams(window.location.hash.split('?')[1]||'');
      const scope=params.get('ontology_id')?{ontology_id:params.get('ontology_id')}:{};
      const {data}=await API_METHODS.recommendations.resolve(name.trim(),scope,{signal:controller.signal,timeout:30000,analysis:'decision-alternatives'});
      if(!Array.isArray(data?.matches)||data.matches.length>20||typeof data.truncated!=='boolean'||data.matches.some(row=>!row||typeof row.node_id!=='string'||!row.node_id||typeof row.name!=='string'||!row.scope||typeof row.scope!=='object'||Array.isArray(row.scope)||Object.entries(row.scope).some(([key,value])=>!['ontology_id','ontology_prefix'].includes(key)||typeof value!=='string'||value.length>256)))throw new Error('Object search returned invalid evidence.');
      if(controller.signal.aborted||current!==generation.current)return;
      if(data.matches.length===1&&!data.truncated)setSelection(data.matches[0]);else setMatches(data);
    }catch(failure){if(!controller.signal.aborted&&current===generation.current)setError(apiErrorMessage(failure));}
    finally{if(!controller.signal.aborted&&current===generation.current)setBusy(false);}
  };
  const context={page:'recommendations',decision_analysis:'alternatives',...(selection?{node_id:selection.node_id,...selection.scope}:{})};
  const task=selection?`For the selected business object ${JSON.stringify(selection.name)}, retrieve its recorded alternatives, linked requirements and evaluation evidence using graph.business_context at depth 2. Compare recorded values against the linked requirements and use the recorded decision objective. Report the preferred feasible option, costs, and why other options fail. Cite the retained observation and source record identifiers. If evidence is missing, identify it instead of assuming values. This is an advisory recommendation; do not approve or implement a change.`:'';
  const comparison=decision?.comparison;
  const ontologyId = selection?.scope.ontology_id;
  const [publication, setPublication] = useState(null);
  useEffect(() => {
    setPublication(null);
    if (!ready || !ontologyId) return;
    const controller = new AbortController();
    const endpoint = '/api/v1/change-control/records/publications/' + encodeURIComponent(ontologyId);
    apiClient.get(buildSemanticServiceUrl('oslc', endpoint), {signal: controller.signal, timeout: 15000})
      .then(({data}) => {
        if (!controller.signal.aborted && data?.record_key === 'publications:' + ontologyId
            && data.identifier === ontologyId && data.receipt_retained && data.request_number) {
          setPublication(data);
        }
      }).catch(() => {});
    return () => controller.abort();
  }, [ready, ontologyId]);
  const publicationLink = publication?.identifier === ontologyId && publication
    ? '#/change-control?' + new URLSearchParams({source: 'all', view: 'requests',
      record_source: 'publications', record: ontologyId})
    : null;
  return <section aria-label="8D evidence review">
    <form className="recommendation-query" onSubmit={find}>
      <label>Decision case<input value={name} maxLength={500} placeholder="Search by case ID or investigation name" onChange={event=>{reset();setName(event.target.value);}}/></label>
      <button type="submit" disabled={!ready||busy||!name.trim()}>{busy?'Finding...':'Find records'}</button>
    </form>
    {error&&<p role="alert">{error}</p>}
    {matches&&<div className="recommendation-object-matches"><p>{matches.matches.length?'Choose the investigation you want to review.':'No decision cases with linked options found.'}{matches.truncated?' Refine the name for more results.':''}</p>{matches.matches.map(row=><p key={row.node_id}><button type="button" onClick={()=>{setSelection(row);setMatches(null);setError('');}}>{row.name}</button>  <span>{[row.document_type || row.business_type, row.external_id, row.decision_method, row.revision && 'Rev ' + row.revision, row.scope.ontology_prefix || row.scope.ontology_id].filter(Boolean).join(' · ')}</span>{row.finding && <div>{row.finding}</div>}</p>)}</div>}
    {selection&&<p role="status">Reviewing <strong>{selection.name}</strong>{selection.external_id && <> · {selection.external_id}</>}{selection.finding && <> · {selection.finding}</>} <button type="button" onClick={reset}>Change selection</button></p>}
    {(selection?.scope.ontology_id || selection?.scope.ontology_prefix)&&<section className="decision-outcome" aria-label="Decision outcome" aria-live="polite">
      <h3>{decision?.disposition === 'd4_evidence_required' ? 'Permanent correction on hold' : 'Decision outcome'}</h3>
      <p>{decision?.error || decision?.business_summary || 'Comparing retained evidence…'}</p>
    </section>}
    {publicationLink && <p>Evidence publication <a href={publicationLink}>{publication.request_number}</a>
      {publication.order_number && <> · {publication.order_number}</>}
    </p>}
    {comparison && <AlternativeResults comparison={comparison}/>}
    {selection&&<a href={'#/graph?'+new URLSearchParams({...selection.scope,node_id:selection.node_id}).toString()}>View supporting graph</a>}
    <ReadGoalPanel agent="graph-analyst" task={task} context={context} compact startLabel="Review with agent" disabled={!ready||!selection?.scope.ontology_id}/>
  </section>;
}
