import React,{useEffect,useState} from 'react';
import {agenticClient} from '../services/agenticApi';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import {formatChatMarkdown} from '../utils/chatMarkdown';
import './MemoryInsights.css';
import './MemoryRecords.css';

const when=value=>value?new Date(value).toLocaleString([],{dateStyle:'medium',timeStyle:'short'}):'Time not recorded';

// Short-term memory: this user's recent conversation, which the assistant uses as context until the session window ends.
export default function ShortTermMemory(){
 const [report,setReport]=useState(null),[error,setError]=useState(''),[revision,setRevision]=useState(0),[opened,setOpened]=useState('');
 useEffect(()=>{
  const controller=new AbortController();let active=true;setReport(null);setError('');
  const reset=()=>{active=false;controller.abort();setReport(null);setError('Access changed. Reconnect, then refresh.');};
  const events=['eif:credentials-changed','eif:credentials-cleared','eif:session-expired','eif:session-replaced'];
  events.forEach(name=>window.addEventListener(name,reset));
  agenticClient.get(buildSemanticServiceUrl('agentic','/api/v1/memory/short-term'),{signal:controller.signal,timeout:15000})
   .then(({data})=>{if(active)setReport(data);}).catch(e=>{if(active)setError(apiErrorMessage(e));});
  return()=>{active=false;controller.abort();events.forEach(name=>window.removeEventListener(name,reset));};
 },[revision]);
 const rows=report?.records||[];
 return <section className="memory-records" aria-label="Short-term memory">
  <header><p>{report?.notice||'Short-term memory: what you asked recently. The assistant uses it as conversation context until it expires.'}</p><button type="button" className="eif-button" onClick={()=>setRevision(v=>v+1)}>Refresh</button></header>
  {error?<p role="alert">{error}</p>:!report?<p role="status">Loading short-term memory…</p>:!rows.length?<p>Nothing in short-term memory. Ask something in Chat; it stays here until the session window ends.</p>:
  <div className="memory-insights__table-wrap"><table className="memory-insights__table">
   <thead><tr><th scope="col">You asked</th><th scope="col">Result</th><th scope="col">When</th></tr></thead>
   <tbody>{rows.map(row=>{const shown=opened===row.job_id;return <React.Fragment key={row.job_id}><tr className={shown?'is-open':undefined}>
    <th scope="row"><button type="button" aria-expanded={shown} onClick={()=>setOpened(shown?'':row.job_id)}><span aria-hidden="true">{shown?'▾':'▸'}</span> {row.user_request}</button></th>
    <td>{row.answerable===false?'No answer found':'Answered'}</td><td><time>{when(row.finished_at)}</time></td></tr>
    {shown&&<tr><td colSpan={3}><div className="memory-records__answer" dangerouslySetInnerHTML={{__html:formatChatMarkdown(row.response,row.evidence||[])}}/></td></tr>}</React.Fragment>;})}</tbody>
  </table></div>}
 </section>;
}
