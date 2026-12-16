import React,{useEffect,useState} from 'react';
import {apiClient} from '../services/apiClient';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import {businessText} from '../utils/businessText';
import './MemoryInsights.css';
import './MemoryRecords.css';

const readable=value=>businessText(String(value||'')).replace(/_/g,' ').trim();
const label=value=>{const text=readable(value);return text?text.charAt(0).toUpperCase()+text.slice(1).toLowerCase():'Not recorded';};
const recordLink=row=>`#/change-control?source=${encodeURIComponent(row.source_kind||String(row.record_key||'').split(':')[0])}&record=${encodeURIComponent(row.identifier||String(row.record_key||'').slice(String(row.record_key||'').indexOf(':')+1))}`;

// Decision memory: the change decisions EIF keeps, with who-approved and delivery status, read from Change Control.
export default function DecisionMemory(){
 const [report,setReport]=useState(null),[error,setError]=useState(''),[revision,setRevision]=useState(0),[filter,setFilter]=useState('all');
 useEffect(()=>{
  const controller=new AbortController();let active=true;setReport(null);setError('');
  apiClient.get(buildSemanticServiceUrl('oslc','/api/v1/change-control/records'),{signal:controller.signal,timeout:15000,params:{source:'all',limit:50,offset:0}})
   .then(({data})=>{if(!active)return;if(!Array.isArray(data?.records))throw new Error('Change Control returned an unexpected answer.');setReport(data);})
   .catch(e=>{if(active)setError(apiErrorMessage(e));});
  return()=>{active=false;controller.abort();};
 },[revision]);
 const rows=report?.records||[];
 const states=[...new Set(rows.map(row=>row.review_state).filter(Boolean))];
 const shown=rows.filter(row=>filter==='all'||row.review_state===filter);
 const partial=(report?.coverage||[]).some(item=>item.status!=='ok'&&item.status!=='available');
 return <section className="memory-records" aria-label="Decision memory">
  <header><p>Change decisions EIF keeps: what was decided, its review state and whether it was carried out. Open one to see its evidence in Change Control.</p><button type="button" className="eif-button" onClick={()=>setRevision(v=>v+1)}>Refresh</button></header>
  {error?<p role="alert">{error}</p>:!report?<p role="status">Loading decisions…</p>:<>
   {states.length>0&&<nav aria-label="Decision review states" className="memory-records__filters"><button type="button" aria-pressed={filter==='all'} onClick={()=>setFilter('all')}>All ({rows.length})</button>{states.map(state=><button key={state} type="button" aria-pressed={filter===state} onClick={()=>setFilter(state)}>{label(state)} ({rows.filter(row=>row.review_state===state).length})</button>)}</nav>}
   {partial&&<p className="memory-records__note">Some sources did not answer, so this list may be incomplete. Change Control shows which.</p>}
   {!shown.length?<p>No decisions are recorded yet. Decisions appear here once changes are reviewed in <a href="#/change-control">Change Control</a>.</p>:
   <div className="memory-insights__table-wrap"><table className="memory-insights__table">
    <thead><tr><th scope="col">Decision</th><th scope="col">Kind</th><th scope="col">Review</th><th scope="col">Carried out</th></tr></thead>
    <tbody>{shown.map(row=><tr key={row.record_key}><th scope="row"><a href={recordLink(row)}>{readable(row.title||row.identifier)}</a></th><td>{label(row.category)}</td><td>{label(row.review_state)}</td><td>{label(row.execution_state)}</td></tr>)}</tbody>
   </table></div>}
  </>}
 </section>;
}
