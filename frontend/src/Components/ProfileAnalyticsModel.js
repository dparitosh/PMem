import React,{useEffect,useRef,useState} from 'react';
import {dataPipelineAPI as api} from '../services/apiClient';
import {getCredentialProfile} from '../services/serviceAuth';
import {apiErrorMessage} from '../utils/apiErrorMessage';

const short=x=>String(x||'').split(/[#/:]/).pop();
// OSLC domain label for a resource type IRI, e.g. ".../ns/qm#TestResult" -> "QM · TestResult".
export const oslcLabel=iri=>{const m=/\/ns\/([a-z]+)#(\w+)$/.exec(String(iri||''));return m?`${m[1].toUpperCase()} · ${m[2]}`:short(iri);};
const kpiText=k=>k.op==='count'?`count of ${k.role} records${k.where?` where ${short(k.where.property_iri)} is ${k.where.equals}`:''}`:k.op==='within_limit'?`share of ${k.measure} ${k.comparator} ${k.limit}`:`${k.op} of ${k.measure}`;

/** Vertical/industry analytics profiles: ontology classes mapped to OSLC resource types. */
export default function ProfileAnalyticsModel({datasetId,selected,onSelect}){
 const [models,setModels]=useState([]),[revision,setRevision]=useState(0),[message,setMessage]=useState(''),[busy,setBusy]=useState(false);
 const [name,setName]=useState(''),[version,setVersion]=useState('1.0.0'),[scope,setScope]=useState(''),[profileText,setProfileText]=useState('');
 const alive=useRef(true),generation=useRef(0),lock=useRef(false);
 useEffect(()=>{alive.current=true;const reset=()=>{generation.current++;setModels([]);onSelect('');setMessage('Access changed. Refresh the profile list before retrying.');setRevision(x=>x+1);};
  const events=['eif:session-replaced','eif:session-expired','eif:credentials-cleared','eif:credentials-changed'];events.forEach(e=>window.addEventListener(e,reset));
  return()=>{alive.current=false;generation.current++;events.forEach(e=>window.removeEventListener(e,reset));};},[]);
 useEffect(()=>{const c=new AbortController();setModels([]);api.analyticsModels(datasetId,{signal:c.signal}).then(({data})=>{if(!c.signal.aborted)setModels((data.models||[]).filter(m=>m.definition&&m.definition.profile));}).catch(e=>{if(!c.signal.aborted)setMessage(apiErrorMessage(e,'Profiles unavailable'));});return()=>c.abort();},[datasetId,revision]);
 const model=models.find(m=>m.model_id===selected),profile=model?.definition.profile;
 function loadProfile(text){setProfileText(text);try{const parsed=JSON.parse(text);if(parsed.profile){if(parsed.name)setName(parsed.name);if(parsed.version)setVersion(parsed.version);if(parsed.scope)setScope(parsed.scope);}setMessage('');}catch{setMessage('Profile JSON is not valid yet.');}}
 async function mutate(action){if(lock.current)return;const token=getCredentialProfile(action==='approve'?'DATA_JOB_APPROVAL_TOKEN':'ONTOLOGY_APPROVAL_TOKEN');if(!token){setMessage('Connect profile '+(action==='approve'?'approval':'authoring')+' access in Admin.');return;}
  let definition=null;
  if(action==='save'){try{const parsed=JSON.parse(profileText);definition={scope,profile:parsed.profile||parsed};}catch{setMessage('Paste a valid analytics profile JSON first.');return;}}
  lock.current=true;setBusy(true);setMessage('');const g=generation.current;
  try{const approval={approved_by:'connected-requester',approval_token:token};
   const response=action==='approve'?await api.approveAnalyticsModel(selected,approval):await api.saveAnalyticsModel({dataset_id:datasetId,name,version,definition},approval);
   if(alive.current&&g===generation.current){onSelect(response.data.model_id);setRevision(x=>x+1);setMessage(action==='approve'?'Profile model approved. Run the worker to build the profile mart; product publication remains separate.':'Profile draft saved. The server checked every class and property against this dataset. Review it before approval.');}}
  catch(e){if(alive.current&&g===generation.current)setMessage(apiErrorMessage(e,'Outcome unconfirmed. Refresh profiles before retrying.'));}
  finally{lock.current=false;if(alive.current)setBusy(false);}}
 return <section aria-label="Industry analytics profile"><h4>Industry analytics profile</h4>
  <p>Dimensions, relationships, measures and KPIs come from the ontology, data dictionary and metadata registry. Every dimension maps to an OSLC resource type, the common information model across verticals.</p>
  <label>Approved or draft profile model<select value={selected} disabled={busy} onChange={e=>onSelect(e.target.value)}><option value="">Choose a profile model</option>{models.map(m=><option key={m.model_id} value={m.model_id}>{m.name} · {m.version} · {m.status}</option>)}</select></label>
  <button disabled={busy} onClick={()=>setRevision(x=>x+1)}>Refresh profiles</button>
  {profile&&<div aria-label="Profile summary"><p><strong>{profile.vertical}</strong> · {profile.industry}{profile.ontology_id?` · ontology ${profile.ontology_id}`:''}</p><p>{model.definition.scope}</p>
   <table><caption>Dimensions</caption><thead><tr><th>Role</th><th>Ontology class</th><th>Selected by</th><th>OSLC resource type</th></tr></thead><tbody>{profile.dimensions.map(d=><tr key={d.role}><td>{d.label||d.role}</td><td title={d.class_iri}>{short(d.class_iri)}</td><td>{d.select_by?`has ${short(d.select_by.property_iri)}${d.select_by.target_class_iri?' → '+short(d.select_by.target_class_iri):''}`:'all records of the class'}</td><td title={d.oslc_resource_type}>{oslcLabel(d.oslc_resource_type)}</td></tr>)}</tbody></table>
   <ul aria-label="Relationships">{(profile.relations||[]).map(r=><li key={r.name}>{r.name}: {r.from_role} → {r.to_role} via {short(r.property_iri)}</li>)}</ul>
   <ul aria-label="Measures">{(profile.measures||[]).map(m=><li key={m.name}>{m.name} ({m.unit}) on {m.role}{m.dictionary_term?` · dictionary: ${m.dictionary_term}`:''}</li>)}</ul>
   <ul aria-label="KPIs">{(profile.kpis||[]).map(k=><li key={k.name}>{k.name}: {kpiText(k)}</li>)}</ul>
   {model.status==='draft'&&<button disabled={busy} onClick={()=>mutate('approve')}>Approve this profile model</button>}</div>}
  <details><summary>Create a profile model version</summary><div className="analytics-form-row"><label>Model name<input value={name} maxLength={200} onChange={e=>setName(e.target.value)}/></label><label>Version<input value={version} onChange={e=>setVersion(e.target.value)}/></label></div>
   <label>Business scope<textarea value={scope} maxLength={2000} onChange={e=>setScope(e.target.value)} placeholder="Describe the decision or reporting scope this profile covers."/></label>
   <label>Analytics profile (JSON)<textarea aria-label="Analytics profile JSON" value={profileText} rows={10} onChange={e=>loadProfile(e.target.value)} placeholder="Paste a profile, e.g. from config/analytics-profiles"/></label>
   <button disabled={busy||!name.trim()||scope.length<10||!profileText.trim()} onClick={()=>mutate('save')}>Save profile draft for review</button></details>
  {message&&<p role="status">{message}</p>}</section>;
}
