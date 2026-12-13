import { InvestigationsView } from '../../pages/ChangeImpactPage';
import RootCauseAnalysis from '../../pages/RootCauseAnalysis';
import SemanticSupport from '../../Components/SemanticSupport';
import { ManufacturingResult } from "./ManufacturingResult.js";
import { SimilarPartsResult } from "./SimilarPartsResult.js";
import { ChangeImpactResult } from "./ChangeImpactResult.js";
import { AIInsightBanner } from "./AIInsightBanner.js";
import { ResultProvenance } from "./ResultProvenance.js";

import { normalizeRecommendationService, extractRecommendationInput, normalizeRecommendationResult } from "./services/recommendationPresentation.js";
import DecisionPolicyAssessment from "../../Components/DecisionPolicyAssessment";
import React, { useState, useCallback, useEffect, useRef, useId } from 'react';

import { ClipboardList, Factory, GitBranch, Layers, Search } from "lucide-react";
import { API_METHODS } from "../../services/apiClient";
import { apiErrorMessage } from "../../utils/apiErrorMessage";
import "./RecommendationsWorkspace.css";
import ReadGoalPanel from "../../Components/ReadGoalPanel";
import {agenticClient} from "../../services/agenticApi";
import {buildSemanticServiceUrl} from "../../config";
import {recommendationGoalEvidence,recommendationTask,recommendationTools} from "../../utils/recommendationGoal";
import { UI_COLORS as C } from "../../styles/uiTokens";

// Check / blank cell indicator

// ============================================================
// Main Component
// ============================================================
const recordContext = row => [
  row.part_number, row.revision && `Rev ${row.revision}`,
  row.record_role?.replace(/([a-z])([A-Z])/g, '$1 $2') || (row.business_type !== 'unclassified' ? row.business_type : ''),
  row.bom_type,
].filter(Boolean).join(' · ');

const RecommendationsWorkspace = ({ initialService = 'decision-alternatives', lockedService = '' }) => {
  // lockedService shows one analysis without the service tabs (e.g. the Change Impact page).
  const [activeService, setActiveService] = useState(lockedService || initialService);
  const serviceTabs=useRef([]);
  const tabId=useId();
  const [inputValue, setInputValue] = useState('');
  const [objectContext, setObjectContext] = useState({});
  const [objectMatches, setObjectMatches] = useState(null);
  const [selectedRecord, setSelectedRecord] = useState(null);
  const [searchScope, setSearchScope] = useState({});
  const analysisGeneration = useRef(0);
  const analysisController = useRef(null);

  const [topN, setTopN] = useState(10);
  const [loading, setLoading] = useState(false);
  const [health, setHealth] = useState(null);
  const [healthLoading, setHealthLoading] = useState(true);
  const [healthRevision, setHealthRevision] = useState(0);
  const [quickResult, setResult] = useState(null);
  const [executionMode,setExecutionMode]=useState('agent');
  const [agentRun,setAgentRun]=useState(null);
  const [agentStatus,setAgentStatus]=useState({});
  const [accessRejected,setAccessRejected]=useState(false);
  const [agentContract,setAgentContract]=useState(false);
  const [agentTools,setAgentTools]=useState(null);
  const [agentError,setAgentError]=useState('');
  const [error, setError] = useState('');

  const retainedResults=useRef(new Map());
  const [showRetained,setShowRetained]=useState(false);
  const resultKey=JSON.stringify([activeService,inputValue.trim(),activeService==='similar-parts'?topN:10,objectContext]);

  useEffect(() => { analysisController.current?.abort(); analysisGeneration.current += 1; setResult(retainedResults.current.get(resultKey)||null); setShowRetained(retainedResults.current.has(resultKey)); setAgentRun(null); setError(''); setLoading(false); setObjectMatches(null); }, [activeService, inputValue, topN, objectContext, resultKey]);

  useEffect(()=>{
    const controller=new AbortController();setAgentTools(null);setAgentContract(false);setAgentError('');
    agenticClient.get(buildSemanticServiceUrl('agentic','/api/v1/tools'),{signal:controller.signal,timeout:15000}).then(response=>{
      if(!controller.signal.aborted){
        if(!Array.isArray(response.data?.tools))throw new Error('Agent tool catalog is invalid. Retry readiness after checking the agent service.');
        setAgentTools(new Set(response.data.tools.filter(tool=>typeof tool?.id==='string').map(tool=>tool.id)));setAgentContract(response.data?.read_goal_capabilities?.recommendation_evidence===1);
      }
    }).catch(failure=>{if(!controller.signal.aborted)setAgentError(apiErrorMessage(failure,'Agent tools are unavailable.'));});
    return()=>controller.abort();
  },[healthRevision]);
  const selectedLimit=activeService==='similar-parts'?topN:10;
  const goalContext={page:'recommendations',...objectContext,recommendation_service:activeService,recommendation_object:inputValue.trim(),recommendation_top_n:selectedLimit};
  const agentEvidence=executionMode==='agent'?recommendationGoalEvidence(agentRun,goalContext):null;
  const result=executionMode==='agent'?agentEvidence:quickResult;
  const inputValid=inputValue.trim().length>0&&inputValue.trim().length<=500;
  const limitValid=activeService!=='similar-parts'||(Number.isInteger(topN)&&topN>=1&&topN<=50);
  const recommendationReady = !accessRejected && !healthLoading && health?.status === 'ok' && health?.readiness?.scenario_ready === true;
  const readinessMessage = accessRejected ? 'API access was rejected. Use Revalidate access before starting another analysis; retained investigations are preserved.' : health?.readiness?.message || health?.error || (
    healthLoading ? 'Checking recommendation readiness...' : 'Recommendation readiness is unavailable.'
  );
  const activeServiceReadiness = activeService ? health?.readiness?.service_readiness?.[activeService] : null;

  useEffect(() => {
    let cancelled = false;
    setHealthLoading(true);
    const controller = new AbortController();
    API_METHODS.recommendations.health({ signal: controller.signal, timeout: 15000 })
      .then(resp => {
        if (!cancelled) setHealth(resp.data);
      })
      .catch(err => {
        if (!cancelled) {
          setHealth({
            status: 'degraded',
            readiness: {
              scenario_ready: false,
              message: apiErrorMessage(err, 'Recommendation service is not reachable.'),
            },
          });
        }
      })
      .finally(() => {
        if (!cancelled) setHealthLoading(false);
      });
    return () => { cancelled = true; controller.abort(); };
  }, [healthRevision]);

  useEffect(() => {
    const resetSession = () => {
      retainedResults.current.clear(); setShowRetained(false);
      setAccessRejected(false);
      analysisController.current?.abort();
      analysisGeneration.current += 1;
      setResult(null);
      setAgentRun(null);
      setError('');
      setObjectMatches(null);
      setLoading(false);
      setHealth(null);
      setHealthLoading(true);
      setHealthRevision(value => value + 1);
    };
    window.addEventListener('eif:credentials-changed', resetSession);
    window.addEventListener('eif:credentials-cleared', resetSession);
    window.addEventListener('eif:session-expired', resetSession);
    window.addEventListener('eif:session-replaced', resetSession);
    window.addEventListener('eif:ontologies-changed', resetSession);
    const rejected=()=>{retainedResults.current.clear();setAccessRejected(true);analysisController.current?.abort();analysisGeneration.current+=1;setLoading(false);setResult(null);setAgentRun(null);setObjectMatches(null);};
    const verified=()=>{setAccessRejected(false);setHealthRevision(value=>value+1);};
    window.addEventListener('eif:access-rejected',rejected);
    window.addEventListener('eif:access-verified',verified);
    return () => {
      window.removeEventListener('eif:credentials-changed', resetSession);
      window.removeEventListener('eif:credentials-cleared', resetSession);
      window.removeEventListener('eif:session-expired', resetSession);
      window.removeEventListener('eif:session-replaced', resetSession);
      window.removeEventListener('eif:ontologies-changed', resetSession);
      window.removeEventListener('eif:access-rejected',rejected);
      window.removeEventListener('eif:access-verified',verified);
      analysisController.current?.abort();
      analysisGeneration.current += 1;
    };
  }, []);

  // Listen for prefill events from graph tooltip recommendation buttons
  useEffect(() => {
    const applyPrefill = (detail = {}) => {
      const service = normalizeRecommendationService(detail.service);
      const input = extractRecommendationInput(detail);
      if (service === 'change-impact') { window.location.hash = '#/change-impact'; return; }
      if (['similar-parts','manufacturing'].includes(service) && input) {
        setActiveService(service);
        setInputValue(input);
        const context = {...(detail.scope || {}), ...detail};
        setSelectedRecord(null);
        setSearchScope(Object.fromEntries(['ontology_id', 'ontology_prefix'].map(key => [key, context[key] || (key === 'ontology_prefix' ? context.prefix : '')]).filter(([, value]) => typeof value === 'string' && value.length > 0 && value.length <= 128)));
        setObjectContext(Object.fromEntries(['node_id','ontology_id','ontology_prefix'].map(key => [key, context[key] || (key === 'node_id' ? context.elementId : key === 'ontology_prefix' ? context.prefix : '')]).filter(([,value]) => typeof value === 'string' && value.length > 0 && value.length <= 256)));
        setResult(null);
        setError('');
      }
    };

    const params=new URLSearchParams(window.location.hash.split('?')[1]||'');
    if (params.get('service') === 'decision-alternatives') setActiveService('decision-alternatives');
    else if(params.get('node_id'))applyPrefill({service:params.get('service')||'similar-parts',node_name:params.get('name')||'',node:params.get('name')||'',name:params.get('name')||'',node_id:params.get('node_id'),ontology_id:params.get('ontology_id')||'',ontology_prefix:params.get('ontology_prefix')||''});
    const handler = (e) => applyPrefill(e.detail || {});
    window.addEventListener('dt-rec-prefill', handler);
    window.addEventListener('dt-recommendation-prefill', handler);
    if (window.__dt_rec_prefill) {
      applyPrefill(window.__dt_rec_prefill);
      delete window.__dt_rec_prefill;
    }
    return () => {
      window.removeEventListener('dt-rec-prefill', handler);
      window.removeEventListener('dt-recommendation-prefill', handler);
    };
  }, []);

  const selectRecord = row => {
    setInputValue(row.name);
    setObjectContext({node_id: row.node_id, ...row.scope});
    setSelectedRecord(row);
    setObjectMatches(null);
    setError('');
  };

  const loadObjectMatches = async (controller, generation) => {
    const {data} = await API_METHODS.recommendations.resolve(inputValue.trim(), searchScope, {signal:controller.signal,timeout:30000,analysis:activeService});
    if ((data?.selection_scope !== undefined && (typeof data.selection_scope !== 'string' || data.selection_scope.length > 256)) ||
        (data?.filtered_out !== undefined && (!Number.isInteger(data.filtered_out) || data.filtered_out < 0 || data.filtered_out > 20)) ||
        (Array.isArray(data?.matches) && data.matches.some(row => ['business_type','source','revision','part_number','record_role','bom_type'].some(key => row?.[key] !== undefined && (typeof row[key] !== 'string' || row[key].length > 256))))) {
      throw new Error('Business object search returned invalid selection evidence. Retry after checking the graph service.');
    }
    if (!Array.isArray(data?.matches) || data.matches.length > 20 || typeof data.truncated !== 'boolean' || data.matches.some(row => !row || typeof row.node_id !== 'string' || !row.node_id || typeof row.name !== 'string' || !row.scope || typeof row.scope !== 'object' || Array.isArray(row.scope) || Object.keys(row.scope).some(key => !['ontology_id','ontology_prefix'].includes(key)) || Object.values(row.scope).some(value => typeof value !== 'string' || value.length>256))) throw new Error('Business object search returned invalid results. Retry after checking the graph service.');
    if (!controller.signal.aborted && generation === analysisGeneration.current) {
      if (data.matches.length === 1 && !data.truncated) {
        selectRecord(data.matches[0]);
      } else setObjectMatches(data);
    }
  };
  const findObjects = async () => {
    if (!inputValid || !canAnalyse) return;
    analysisController.current?.abort();
    const controller = new AbortController(); analysisController.current = controller;
    const generation = ++analysisGeneration.current;
    setLoading(true); setError(''); setObjectMatches(null);
    try { await loadObjectMatches(controller, generation); }
    catch (failure) { if (!controller.signal.aborted && generation===analysisGeneration.current) setError(apiErrorMessage(failure)); }
    finally { if (!controller.signal.aborted && generation===analysisGeneration.current) setLoading(false); }
  };

  const handleAnalyse = useCallback(async () => {
    const generation = ++analysisGeneration.current;
    if (!inputValue.trim() || !activeService) return;
    if (!inputValid) {setError('Enter an object name of at most 500 characters.');return;}
    if (!recommendationReady || activeServiceReadiness===false || activeServiceReadiness?.ready===false) { setLoading(false); setError('Verify recommendation readiness before analysis.'); return; }
    if(activeService==='similar-parts'&&(!Number.isInteger(topN)||topN<1||topN>50)){setError('Choose a whole number of results from 1 to 50.');return;}
    analysisController.current?.abort();
    const controller = new AbortController();
    analysisController.current = controller;
    setLoading(true); setError(''); setResult(null);
    retainedResults.current.delete(resultKey); setShowRetained(false);
    try {
      let resp;
      if (activeService === 'change-impact') {
        resp = await API_METHODS.recommendations.changeImpact(inputValue.trim(), objectContext, { signal: controller.signal, timeout:60000 });
      } else if (activeService === 'similar-parts') {
        resp = await API_METHODS.recommendations.similarParts(inputValue.trim(), topN, objectContext, { signal: controller.signal, timeout:60000 });
      } else if (activeService === 'manufacturing') {
        resp = await API_METHODS.recommendations.manufacturing(inputValue.trim(), objectContext, { signal: controller.signal, timeout:60000 });
      }
      if (generation === analysisGeneration.current) {
        const evidence=normalizeRecommendationResult(activeService, resp.data);
        retainedResults.current.delete(resultKey);
        retainedResults.current.set(resultKey,evidence);
        if(retainedResults.current.size>6)retainedResults.current.delete(retainedResults.current.keys().next().value);
        setResult(evidence);
      }
    } catch (err) {
      if (generation === analysisGeneration.current && !controller.signal.aborted) {
        setError(apiErrorMessage(err));
        if (err.response?.status===409 && !objectContext.node_id) {
          try { await loadObjectMatches(controller,generation); }
          catch (failure) { if (!controller.signal.aborted && generation===analysisGeneration.current) setError(apiErrorMessage(failure)); }
        }
      }
    } finally {
      if (generation === analysisGeneration.current) setLoading(false);
    }
  }, [activeService, inputValue, topN, objectContext, recommendationReady, activeServiceReadiness, inputValid, resultKey, searchScope]);

  useEffect(() => () => { analysisGeneration.current += 1; }, []);

  const handleSelect = (id, prefill) => {
    setActiveService(id==='decision-alternatives'||id==='root-cause'?id:normalizeRecommendationService(id));
    if (prefill) setInputValue(prefill);
    setResult(null); setError('');
  };

  const services = [
    { id: 'decision-alternatives', Icon: ClipboardList, label: 'Engineering investigation', hint: 'Open a change or quality record and its options', color: C.primaryText },
    { id: 'root-cause', Icon: GitBranch, label: 'Root cause analysis', hint: 'Find and confirm why a problem happened', color: C.primaryText },
    { id: 'similar-parts', Icon: Layers, label: 'Similar Parts', hint: 'Compare parts before you decide on reuse', color: C.primaryText },
    { id: 'manufacturing', Icon: Factory, label: 'Process Context', hint: 'See the processes around a part or assembly', color: C.green },
  ];
  // Change impact is not a tab here (it has its own page) but remains a selectable analysis.
  const knownServices=[...services,{ id: 'change-impact', Icon: Search, label: 'Change Impact', color: C.orange }];
  const canAnalyse=recommendationReady&&activeServiceReadiness!==false&&activeServiceReadiness?.ready!==false;
  const selectedService=knownServices.find(service=>service.id===activeService);
  const navigate=(event,index)=>{
    const next=event.key==='Home'?0:event.key==='End'?services.length-1:event.key==='ArrowRight'?(index+1)%services.length:event.key==='ArrowLeft'?(index+services.length-1)%services.length:null;
    if(next===null)return;
    event.preventDefault();handleSelect(services[next].id);serviceTabs.current[next]?.focus();
  };
  return <section className="recommendation-cockpit" aria-label="Graph recommendations">
    {healthLoading ? <p role="status">Checking graph access…</p> : !recommendationReady && (
      <div className="recommendation-readiness" role="status">
        <span>{readinessMessage}</span>
        <button type="button" onClick={()=>setHealthRevision(value=>value+1)}>Retry recommendation readiness</button>
      </div>
    )}
    {!lockedService&&<div className="recommendation-services" role="tablist" aria-label="Recommendation analyses">{services.map((service,index)=><button key={service.id} type="button" role="tab" id={`${tabId}-${service.id}`} aria-label={service.label} aria-describedby={`${tabId}-${service.id}-hint`} aria-controls={`${tabId}-analysis`} aria-selected={activeService===service.id} tabIndex={activeService===service.id?0:-1} ref={node=>{serviceTabs.current[index]=node;}} onClick={()=>handleSelect(service.id)} onKeyDown={event=>navigate(event,index)}><service.Icon size={20} aria-hidden="true"/><span><strong>{service.label}</strong><small id={`${tabId}-${service.id}-hint`}>{service.hint}</small></span></button>)}</div>}
    <section role={lockedService?'region':'tabpanel'} id={`${tabId}-analysis`} aria-labelledby={lockedService?undefined:`${tabId}-${activeService}`} aria-label={lockedService?selectedService?.label:undefined} tabIndex={0}>
      {activeService==='decision-alternatives'?<InvestigationsView/>:activeService==='root-cause'?<RootCauseAnalysis/>:<>
      {recommendationReady&&(activeServiceReadiness===false||activeServiceReadiness?.ready===false)&&<p role="status" className="recommendation-notice">{activeServiceReadiness?.message||'This analysis is not ready. Review source graph data and retry readiness.'}</p>}
      <div className="recommendation-setup">
      <p className="recommendation-purpose">{activeService==='change-impact'?'Review dependency paths across parts, assemblies, requirements and processes, including configuration and effectivity questions.':activeService==='similar-parts'?'Compare typed parts using engineering properties, units and name similarity. Inspect conflicts and missing evidence before deciding on reuse.':'Inspect process links and operational context around a part or assembly.'}</p>
      <form className="recommendation-query" onSubmit={event=>{event.preventDefault();if(executionMode==='graph')handleAnalyse();else findObjects();}}>
        <label>{activeService==='change-impact'?'Changed item':activeService==='similar-parts'?'Reference part':'Part or assembly'}<input value={inputValue} maxLength={500} onChange={event=>{setObjectContext({});setSelectedRecord(null);setInputValue(event.target.value);}} placeholder="Enter a name or part number" autoComplete="off"/></label>
        {activeService==='similar-parts'&&<label className="recommendation-query__limit">Results<input type="number" min="1" max="50" step="1" value={topN} onChange={event=>setTopN(event.target.value===''?'':Number(event.target.value))}/></label>}
        {executionMode==='graph'&&<button type="submit" disabled={loading||!inputValid||!limitValid||!canAnalyse}>{loading?'Analysing…':'Analyse'}</button>}
        <button type="button" className={executionMode==='agent'&&!objectContext.node_id?'is-primary':undefined} disabled={loading||!inputValid||!canAnalyse} onClick={findObjects}><Search size={15} aria-hidden="true"/>Find business objects</button>
      </form>
      <div className="recommendation-mode"><label>Analysis method<select value={executionMode} onChange={event=>{analysisController.current?.abort();analysisGeneration.current+=1;setLoading(false);setResult(null);setExecutionMode(event.target.value);}}><option value="agent">Agent investigation + policy review</option><option value="graph">Direct graph analysis</option></select></label><p>{executionMode==='agent'?'Graph Analyst plans reads and explains the evidence with the shared policy assessment.':'Run the bounded graph query directly, with the same shared decision-policy assessment.'}</p></div>
      </div>
      {objectContext.node_id&&<p role="status" className="recommendation-selected"><strong>{inputValue}</strong>{selectedRecord && <> · {recordContext(selectedRecord)}{selectedRecord.source && <> · {selectedRecord.source}</>}</>} <button type="button" onClick={()=>{setObjectContext({});setSelectedRecord(null);setObjectMatches(null);}}>Change selected object</button></p>}
      {searchScope.ontology_id || searchScope.ontology_prefix ? <button type="button" onClick={() => {setSearchScope({});setObjectMatches(null);}} disabled={loading}>Search all sources</button> : null}
      {objectMatches&&<section className="recommendation-object-matches" aria-label="Matching business objects">
        <h3>Select the business object to analyse</h3>
        <p>{objectMatches.matches.length?`Found ${objectMatches.matches.length} business objects. Select the intended record before analysing.`:'No matching business objects were found. Try a part number or a more specific name.'}{objectMatches.filtered_out?` ${objectMatches.filtered_out} looser or evidence-only matches are hidden.`:''}{objectMatches.truncated?' More matches exist; refine the name if your object is not listed.':''}</p>
        {objectMatches.matches.length>0&&<table><thead><tr><th>Business object</th><th>Engineering identity</th><th>Source</th><th>Action</th></tr></thead><tbody>{objectMatches.matches.map(row=><tr key={row.node_id}><td>{row.name}<details><summary>Record identity</summary>{row.node_id}</details></td><td>{recordContext(row) || '—'}</td><td>{row.source || '—'}</td><td><button type="button" onClick={() => selectRecord(row)}>Select</button></td></tr>)}</tbody></table>}
      </section>}
      {!limitValid&&<p role="alert">Choose a whole number of results from 1 to 50.</p>}
      {inputValue.trim().length>500&&<p role="alert">Enter an object name of at most 500 characters.</p>}
      {executionMode==='agent'&&<>
        {agentError&&<p role="alert">{agentError}</p>}
        {agentTools&&(!agentContract||!agentTools.has(recommendationTools[activeService]))&&<p role="status">Agent investigation needs the updated backend. Restart services, then retry readiness. Graph analysis is still available.</p>}
        {!objectContext.node_id&&inputValid&&<p role="status">Use Find business objects and select the intended record before starting an agent investigation.</p>}
        <ReadGoalPanel agent="graph-analyst" task={inputValue.trim()?recommendationTask(goalContext):''} context={goalContext} compact startLabel="Analyse with agent" disabled={!objectContext.node_id||!canAnalyse||!inputValid||!limitValid||!agentContract||!agentTools?.has(recommendationTools[activeService])} onRunChange={setAgentRun} onStateChange={setAgentStatus}/>
        {agentRun?.status==='completed'&&!agentEvidence&&<p role="alert">The investigation completed without usable evidence for this selection. Review the retained task; no recommendation result is established.</p>}
      </>}
      {error&&<div role="alert" className="recommendation-notice recommendation-notice--error"><p>{error}</p><a href="#/graph">Select a business object in Graph Explorer</a><p>Choose the object's identity and ontology scope before retrying this analysis.</p></div>}
      {loading&&<p role="status">Reading graph context for {inputValue}. Changing the object or analysis cancels this request.</p>}
      {!result&&!loading&&!error&&canAnalyse&&inputValid&&limitValid&&(executionMode!=='agent'||!!objectContext.node_id)&&!(executionMode==='agent'&&(agentRun||agentStatus.error||agentStatus.busy||agentStatus.pending||!agentContract||!agentTools?.has(recommendationTools[activeService])))&&<div className="recommendation-empty"><strong>Ready to analyse</strong><p>Run the analysis to inspect matching evidence.</p><a href="#/graph">Find an object in Graph Explorer</a></div>}
      {result&&<section className="recommendation-results" aria-label="Recommendation evidence"><div className="recommendation-result-heading"><h3>{selectedService.label} results</h3><span>Object: {inputValue}</span></div>{showRetained&&executionMode==='graph'&&<p role="status">Showing previously read evidence for this selection. Run Analyse to refresh it.</p>}<details className="recommendation-method"><summary>Supporting report</summary><ResultProvenance mode={executionMode} policy={result.decision_policy} observationId={executionMode==='agent'?agentRun?.result?.recommendation_observation_id:''}/><AIInsightBanner service={activeService} data={result}/><DecisionPolicyAssessment report={result.decision_policy}/><SemanticSupport report={result.semantic_support}/><p>{result.traceability || result.ranking_scope}</p></details>
        {activeService==='change-impact'&&<ChangeImpactResult data={result}/>}
        {activeService==='similar-parts'&&<SimilarPartsResult data={result}/>}
        {activeService==='manufacturing'&&<ManufacturingResult data={result}/>}
      </section>}
      </>}
    </section>

  </section>;

};

export default RecommendationsWorkspace;
