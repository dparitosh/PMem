import React,{useEffect,useState} from 'react';
import {agenticClient} from '../services/agenticApi';
import {buildSemanticServiceUrl} from '../config';
import {apiErrorMessage} from '../utils/apiErrorMessage';
import MemoryInsights from './MemoryInsights';
import './MemoryInsights.css';
import './MemoryRecords.css';

// Long-term memory: what EIF keeps for reuse. Lessons and causes from quality records, and approved mappings.
export function ApprovedMappings(){
 const [report,setReport]=useState(null),[error,setError]=useState('');
 useEffect(()=>{
  const controller=new AbortController();let active=true;
  agenticClient.get(buildSemanticServiceUrl('agentic','/api/v1/memory/long-term'),{signal:controller.signal,timeout:15000,params:{limit:200}})
   .then(({data})=>{if(active)setReport(data);}).catch(e=>{if(active)setError(apiErrorMessage(e));});
  return()=>{active=false;controller.abort();};
 },[]);
 const facts=report?.facts||[];
 return <section className="memory-records" aria-label="Approved mappings">
  <h2>Approved mappings</h2>
  <p>Links between source fields and ontology terms that a person approved in the Semantic Bridge. EIF reuses them in later imports and answers.</p>
  {error?<p role="alert">{error}</p>:!report?<p role="status">Loading approved mappings…</p>:report.status==='disabled'?<p>Long-term memory is switched off (AGENT_MEMORY_ENABLED=false in .env.local).</p>:report.status==='unavailable'?<p role="alert">Long-term memory could not be read. Check the database connection, then refresh.</p>:!facts.length?<p>No mapping is approved yet. Approve mappings in Ontology &amp; Vocabularies → Semantic Bridge.</p>:<>
   <p className="memory-records__note">{report.total} approved {report.total===1?'mapping':'mappings'}{facts.length<report.total?`, showing the newest ${facts.length}`:''}.</p>
   <div className="memory-insights__table-wrap"><table className="memory-insights__table">
    <thead><tr><th scope="col">Source field</th><th scope="col">Ontology term</th><th scope="col">Ontology</th><th scope="col">Approved</th></tr></thead>
    <tbody>{facts.map(fact=><tr key={`${fact.ontology_id}|${fact.source}|${fact.target}`}><th scope="row">{fact.source}</th><td>{fact.target}</td><td>{fact.ontology_id}</td><td>{fact.updated_at?new Date(fact.updated_at).toLocaleDateString():'—'}</td></tr>)}</tbody>
   </table></div></>}
 </section>;
}

export default function LongTermMemory(){
 return <div className="long-term-memory"><MemoryInsights/><ApprovedMappings/></div>;
}
