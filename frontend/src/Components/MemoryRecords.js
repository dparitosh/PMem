import React, {useEffect, useState} from 'react';
import {agenticClient} from '../services/agenticApi';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import {formatChatMarkdown} from '../utils/chatMarkdown';
import './MemoryInsights.css';
import './MemoryRecords.css';

const asked=record=>record.finished_at?new Date(record.finished_at).toLocaleString([],{dateStyle:'medium',timeStyle:'short'}):'Time not recorded';
// Repeated questions become one entry. Records arrive newest first, so each group starts with the latest answer.
export function groupQuestions(records){
  const groups=new Map();
  records.forEach(record=>{const key=`${(record.resolved_query||record.user_request||'').trim().toLowerCase().replace(/[?.!\s]+$/,'')}|${record.graph_context?.ontology||''}`;groups.set(key,[...(groups.get(key)||[]),record]);});
  return [...groups.values()];
}
function Answer({record}){
  const identity=record.retrieval?.grounding?.resolved_identity?.label;
  return <div>{record.resolved_query&&record.resolved_query!==record.user_request&&<p><strong>Understood as:</strong> {record.resolved_query}</p>}
    {identity&&<p><strong>About:</strong> {identity}</p>}
    {record.graph_context?.ontology&&<p><strong>Searched only in:</strong> {record.graph_context.ontology}</p>}
    <div className="memory-records__answer" dangerouslySetInnerHTML={{__html:formatChatMarkdown(record.response,record.evidence||[])}}/></div>;
}

export default function MemoryRecords() {
  const readSelection=()=>{const params=new URLSearchParams(window.location.hash.split('?')[1]||'');return {job_id:params.get('job_id')||'',ontology_id:params.get('ontology_id')||''};};
  const [selection,setSelection]=useState(readSelection);
  useEffect(()=>{const changed=()=>setSelection(readSelection());window.addEventListener('hashchange',changed);window.addEventListener('popstate',changed);return()=>{window.removeEventListener('hashchange',changed);window.removeEventListener('popstate',changed);};},[]);
  const [report,setReport]=useState(null),[error,setError]=useState(''),[revision,setRevision]=useState(0),[query,setQuery]=useState('');
  useEffect(()=>{
    const controller=new AbortController(); let active=true;
    setReport(null);setError('');
    const reset=()=>{active=false;controller.abort();setReport(null);setError('Access changed. Reconnect, then refresh.');};
    const events=['eif:credentials-changed','eif:credentials-cleared','eif:session-expired','eif:session-replaced'];
    events.forEach(name=>window.addEventListener(name,reset));
    agenticClient.get(buildSemanticServiceUrl('agentic','/api/v1/memory/records'),{signal:controller.signal,timeout:15000,params:selection})
      .then(({data})=>{if(active)setReport(data);}).catch(e=>{if(active)setError(apiErrorMessage(e));});
    return()=>{active=false;controller.abort();events.forEach(name=>window.removeEventListener(name,reset));};
  },[revision,selection.job_id,selection.ontology_id]);
  const [opened,setOpened]=useState(selection.job_id);
  useEffect(()=>setOpened(selection.job_id),[selection.job_id]);
  const groups=groupQuestions((report?.records||[]).filter(r=>`${r.user_request} ${r.resolved_query||''} ${r.response||''}`.toLowerCase().includes(query.trim().toLowerCase())));
  return <section className="memory-records" aria-label="Past questions">
    <header><p>Questions you asked the assistant and the answers it gave. An answer shows what was true when you asked; ask again for the current facts.</p><button type="button" className="eif-button" onClick={()=>setRevision(v=>v+1)}>Refresh</button></header>
    {error?<p role="alert">{error}</p>:!report?<p role="status">Loading your past questions…</p>:<>
      {selection.job_id?<p>Showing one saved question. <a href="#/reports?view=memory">Show all questions</a></p>:<label>Find a question<input type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Words in the question or answer"/></label>}
      {!selection.job_id&&groups.length>0&&<p className="memory-records__note">{groups.length} different {groups.length===1?'question':'questions'}, newest first{report.records.length>=report.limit?`, from your latest ${report.limit} answers`:''}.</p>}
      {!groups.length&&<p>{selection.job_id?'This saved question is not available to you.':query?'No question matches.':'You have not asked the assistant anything yet. Open Chat to ask a question.'}</p>}
      {groups.length>0&&<div className="memory-insights__table-wrap"><table className="memory-insights__table">
        <colgroup><col/><col style={{width:'16%'}}/><col style={{width:'18%'}}/><col style={{width:'12%'}}/></colgroup>
        <thead><tr><th scope="col">Question</th><th scope="col">Result</th><th scope="col">Last asked</th><th scope="col">Times asked</th></tr></thead>
        <tbody>{groups.map(([record,...earlier])=>{const shown=opened===record.job_id;return <React.Fragment key={record.job_id}><tr className={shown?'is-open':undefined}>
          <th scope="row" title={record.user_request}><button type="button" aria-expanded={shown} onClick={()=>setOpened(shown?'':record.job_id)}><span aria-hidden="true">{shown?'▾':'▸'}</span> {record.user_request}</button></th>
          <td>{record.answerable===false?'No answer found':'Answered'}</td><td><time>{asked(record)}</time></td><td>{earlier.length+1}</td></tr>
          {shown&&<tr><td colSpan={4}><Answer record={record}/>{earlier.length>0&&<details><summary>Earlier answers ({earlier.length})</summary>{earlier.map(item=><section key={item.job_id} className="memory-records__earlier"><h4>{asked(item)}</h4><Answer record={item}/></section>)}</details>}</td></tr>}</React.Fragment>;})}</tbody>
      </table></div>}
    </>}
  </section>;
}
