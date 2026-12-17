import React from 'react';
import {vi} from 'vitest';
import {fireEvent,render,screen,waitFor} from '@testing-library/react';
import RecommendationsWorkspace from "../features/recommendations/RecommendationsWorkspace.js";
// Tests exercise the graph analyses; the investigation tab is covered by its own tests.
const RecommendationsTab=props=><RecommendationsWorkspace initialService="manufacturing" {...props}/>;
import {agenticClient} from '../services/agenticApi';
import {API_METHODS} from '../services/apiClient';
vi.mock('../services/agenticApi',()=>({agenticClient:{get:vi.fn(),post:vi.fn()},agenticAPI:{changeIntelligence:{investigations:vi.fn(()=>new Promise(()=>{})),investigation:vi.fn(),recommendInvestigation:vi.fn(),rcaRecords:vi.fn(()=>new Promise(()=>{})),processStatus:vi.fn(()=>new Promise(()=>{}))},engineeringInvestigation:{list:vi.fn(()=>new Promise(()=>{})),get:vi.fn(),create:vi.fn(),saveDraft:vi.fn(),confirm:vi.fn(),result:vi.fn(),recommend:vi.fn()}}}));
vi.mock('../services/apiClient',()=>({API_METHODS:{recommendations:{health:vi.fn(),resolve:vi.fn(),manufacturing:vi.fn(),similarParts:vi.fn(),manufacturing:vi.fn()}}}));
// Ready graph access is no longer announced; tests wait until the readiness check has finished.
const readinessChecked=()=>waitFor(()=>{expect(API_METHODS.recommendations.health).toHaveBeenCalled();expect(screen.queryByText('Checking graph access…')).not.toBeInTheDocument();});
test('readiness can be retried after dependencies recover',async()=>{
 API_METHODS.recommendations.health.mockResolvedValueOnce({data:{status:'degraded',readiness:{scenario_ready:false,message:'Service offline'}}})
 .mockResolvedValueOnce({data:{status:'degraded',readiness:{scenario_ready:false,message:'Service recovering'}}});
 render(<RecommendationsTab/>);
 await screen.findByText('Service offline');
 fireEvent.click(screen.getByText('Retry recommendation readiness'));
 await screen.findByText('Service recovering');
 expect(API_METHODS.recommendations.health).toHaveBeenCalledTimes(2);
 expect(API_METHODS.recommendations.health.mock.calls[0][0].signal).toBeInstanceOf(AbortSignal);
});


test('credential changes abort readiness and fetch a current session result', async () => {
 API_METHODS.recommendations.health.mockReset();
 API_METHODS.recommendations.health.mockImplementationOnce(() => new Promise(() => {}))
 .mockResolvedValue({data:{status:'degraded',readiness:{scenario_ready:false,message:'Current session readiness'}}});
 render(<RecommendationsTab/>);
 const oldSignal = API_METHODS.recommendations.health.mock.calls[0][0].signal;
 fireEvent(window, new Event('eif:credentials-cleared'));
 await screen.findByText('Current session readiness');
 expect(oldSignal.aborted).toBe(true);
 expect(API_METHODS.recommendations.health).toHaveBeenCalledTimes(2);
});

const ready=()=>API_METHODS.recommendations.health.mockResolvedValue({data:{status:'ok',readiness:{scenario_ready:true,message:'Graph available',service_readiness:{'similar-parts':true,manufacturing:true}}}});
beforeEach(()=>{vi.clearAllMocks();sessionStorage.clear();agenticClient.get.mockResolvedValue({data:{read_goal_capabilities:{recommendation_evidence:1},tools:[{id:'recommendation.manufacturing'},{id:'recommendation.similar_parts'},{id:'recommendation.manufacturing'}]}});});
const agent=()=>fireEvent.change(screen.getByLabelText('Analysis method'),{target:{value:'agent'}});
const direct=()=>fireEvent.change(screen.getByLabelText('Analysis method'),{target:{value:'graph'}});
const selectObject=(name,service='manufacturing')=>fireEvent(window,new CustomEvent('dt-rec-prefill',{detail:{service,name,node_id:'selected-object'}}));

test('Similar Parts requests eligible objects and displays business type, revision and source',async()=>{
 ready();
 API_METHODS.recommendations.resolve.mockResolvedValue({data:{matches:[{node_id:'part-b',name:'Motor',business_type:'part',revision:'B',source:'parts.xml',scope:{ontology_id:'plant'}}],truncated:true,filtered_out:2,selection_scope:'Declared parts and assemblies within bounded name matches'}});
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:'Similar Parts'}));
 fireEvent.change(screen.getByLabelText('Reference part'),{target:{value:'Motor'}});
 fireEvent.click(screen.getByRole('button',{name:'Find business objects'}));
 expect(await screen.findByText(/Rev B/)).toBeVisible();
 expect(screen.getByText('parts.xml')).toBeVisible();
 expect(API_METHODS.recommendations.resolve).toHaveBeenCalledWith('Motor',{},expect.objectContaining({analysis:'similar-parts'}));
});

test.each(['Similar Parts','Process Context'])('agent requires selected business identity in %s',async tab=>{
 ready();render(<RecommendationsTab/>);agent();await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:tab}));
 const label=tab==='Similar Parts'?'Reference part':'Part or assembly';
 fireEvent.change(screen.getByLabelText(label),{target:{value:'Motor'}});
 expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeDisabled();
 expect(screen.queryByText('Ready to analyse')).toBeNull();
 expect(agenticClient.post).not.toHaveBeenCalled();
 selectObject('Motor',tab==='Similar Parts'?'similar-parts':'manufacturing');
 await waitFor(()=>expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeEnabled());
 fireEvent.change(screen.getByLabelText(label),{target:{value:'Another motor'}});
 expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeDisabled();
});

test('ambiguous direct search shows business objects and retries using the selected identity',async()=>{
 ready();
 API_METHODS.recommendations.similarParts.mockRejectedValueOnce({response:{status:409,data:{detail:'Graph search is bounded; select its node_id and ontology scope'}}})
  .mockResolvedValueOnce({data:{message:'No similar candidates',similar_parts:[]}});
 API_METHODS.recommendations.resolve.mockResolvedValue({data:{matches:[{node_id:'motor-2',name:'INDUCTION MOTOR',scope:{ontology_id:'plant-b'}}],truncated:true}});
 render(<RecommendationsTab/>);await readinessChecked();direct();
 fireEvent.click(screen.getByRole('tab',{name:'Similar Parts'}));
 fireEvent.change(screen.getByLabelText('Reference part'),{target:{value:'induction motor'}});
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 await screen.findByRole('region',{name:'Matching business objects'});
 fireEvent.click(screen.getByRole('button',{name:'Select'}));
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 await waitFor(()=>expect(API_METHODS.recommendations.similarParts).toHaveBeenLastCalledWith('INDUCTION MOTOR',10,{node_id:'motor-2',ontology_id:'plant-b'},expect.anything()));
});

test('inline selected identity is included in the agent context',async()=>{
 ready();
 API_METHODS.recommendations.resolve.mockResolvedValue({data:{matches:[{node_id:'motor-2',name:'Motor',scope:{ontology_id:'plant-b'}}],truncated:false}});
 agenticClient.post.mockResolvedValue({data:{run_id:'goal-selection',status:'running'}});
 render(<RecommendationsTab/>);agent();await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:'Process Context'}));
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Motor'}});
 fireEvent.click(screen.getByRole('button',{name:'Find business objects'}));
 // A single unambiguous match is selected automatically; the identity is shown as selected.
 expect(await screen.findByRole('button',{name:'Change selected object'})).toBeVisible();expect(screen.getByText('Motor',{selector:'strong'})).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'Analyse with agent'}));
 await waitFor(()=>expect(agenticClient.post).toHaveBeenCalledWith(expect.stringContaining('/agents/graph-analyst/goals'),expect.objectContaining({context:expect.objectContaining({node_id:'motor-2',ontology_id:'plant-b'})}),expect.anything()));
});

test('editing a query discards a slow object lookup response',async()=>{
 ready();let resolve;
 API_METHODS.recommendations.resolve.mockImplementation(()=>new Promise(done=>{resolve=done;}));
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Motor'}});
 fireEvent.click(screen.getByRole('button',{name:'Find business objects'}));
 const signal=API_METHODS.recommendations.resolve.mock.calls[0][2].signal;
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Bearing'}});
 resolve({data:{matches:[{node_id:'old',name:'Motor',scope:{}}],truncated:false}});
 await waitFor(()=>expect(signal.aborted).toBe(true));
 expect(screen.queryByRole('region',{name:'Matching business objects'})).toBeNull();
});

test('graph prefill retains identity and scope until the user edits the object',async()=>{
 ready(); API_METHODS.recommendations.manufacturing.mockResolvedValue({data:{message:'No linked evidence'}});
 render(<RecommendationsTab/>); await readinessChecked(); direct();
 fireEvent(window,new CustomEvent('dt-rec-prefill',{detail:{service:'manufacturing',name:'Motor',node_id:'revision-2',scope:{ontology_id:'plant'}}}));
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 await waitFor(()=>expect(API_METHODS.recommendations.manufacturing).toHaveBeenCalledWith('Motor',{node_id:'revision-2',ontology_id:'plant'},expect.anything()));
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Bearing'}});
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 await waitFor(()=>expect(API_METHODS.recommendations.manufacturing).toHaveBeenLastCalledWith('Bearing',{},expect.anything()));
});
test('one service selector and input replace duplicate scenarios and misrouted sample prompts',async()=>{
 ready();render(<RecommendationsTab/>);
 await readinessChecked();
 expect(screen.queryAllByRole('heading',{name:'Recommendations'}).length).toBeLessThanOrEqual(1); // page title comes from the app header
 expect(screen.getAllByRole('tab')).toHaveLength(3);
 expect(screen.getByRole('tab',{name:'What-if impact'})).toBeVisible();   // before a change exists; a change has its own impact
 // investigations and root cause analysis belong to changes, not to Engineering Insights
 expect(screen.queryByRole('tab',{name:'Root cause analysis'})).toBeNull();
 expect(screen.queryByRole('tab',{name:'Engineering investigation'})).toBeNull();
 expect(screen.queryByRole('tab',{name:'Change Impact'})).toBeNull();
 expect(screen.queryByText('Use sample')).toBeNull();
 fireEvent.keyDown(screen.getByRole('tab',{name:'Similar Parts'}),{key:'ArrowRight'});
 expect(screen.getByRole('tab',{name:'Process Context'})).toHaveFocus();
 fireEvent.keyDown(screen.getByRole('tab',{name:'Process Context'}),{key:'ArrowRight'});
 expect(screen.getByRole('tab',{name:'What-if impact'})).toHaveFocus();
 expect(screen.getByLabelText('Changed item')).toBeVisible();
 expect(API_METHODS.recommendations.manufacturing).not.toHaveBeenCalled();
});
test.each([false,{ready:false,message:'Missing process links'}])('service-specific readiness blocks analysis (%j)',async serviceReadiness=>{
 API_METHODS.recommendations.health.mockResolvedValue({data:{status:'ok',readiness:{scenario_ready:true,message:'Graph available',service_readiness:{manufacturing:serviceReadiness}}}});
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:'Process Context'}));
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Motor'}});
 direct();
 expect(screen.getByRole('button',{name:'Analyse'})).toBeDisabled();
 expect(API_METHODS.recommendations.manufacturing).not.toHaveBeenCalled();
});
test('routes similar-part requests correctly and clears results when the limit changes',async()=>{
 ready();API_METHODS.recommendations.similarParts.mockResolvedValue({data:{source_part:{name:'Motor'},similar_parts:[],ranking_scope:'Bounded lexical candidates',decision_policy:{status:'not_configured'}}});
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:'Similar Parts'}));
 fireEvent.change(screen.getByLabelText('Reference part'),{target:{value:'Motor'}});
 direct();
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 expect(await screen.findByRole('heading',{name:'Similar Parts results'})).toBeVisible();
 expect(API_METHODS.recommendations.similarParts).toHaveBeenCalledWith('Motor',10,{},expect.objectContaining({signal:expect.any(AbortSignal),timeout:60000}));
 expect(API_METHODS.recommendations.manufacturing).not.toHaveBeenCalled();
 fireEvent.change(screen.getByLabelText('Results'),{target:{value:'5'}});
 expect(screen.queryByRole('heading',{name:'Similar Parts results'})).toBeNull();
});
test('switching service cancels a pending result and ignores its late response',async()=>{
 ready();let finish;API_METHODS.recommendations.manufacturing.mockImplementation(()=>new Promise(resolve=>{finish=resolve;}));
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Motor'}});
 direct();
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 const signal=API_METHODS.recommendations.manufacturing.mock.calls[0][2].signal;
 fireEvent.click(screen.getByRole('tab',{name:'Similar Parts'}));
 expect(signal.aborted).toBe(true);
 finish({data:{message:'Stale analysis'}});
 await waitFor(()=>expect(screen.queryByText('Stale analysis')).toBeNull());
});
test('empty graph results do not claim a successful structured recommendation',async()=>{
 ready();API_METHODS.recommendations.manufacturing.mockResolvedValue({data:{message:'No matching graph term was found.',decision_policy:{status:'not_configured'}}});
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Missing object'}});
 direct();
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 expect(await screen.findByText('No matching graph term was found.',{exact:true,selector:'p.eif-panel__meta'})).toBeVisible();
 expect(screen.getByText('No structured recommendation evidence')).not.toBeVisible();
 fireEvent.click(screen.getByText('Supporting report',{exact:true}));
 expect(screen.getByText('No structured recommendation evidence')).toBeVisible();
 expect(screen.queryByText('Analysis completed')).toBeNull();
});

test('agent mode submits the selected analysis through the existing read-goal endpoint and renders cited policy evidence',async()=>{
 ready();const context={page:'recommendations',node_id:'selected-object',recommendation_service:'manufacturing',recommendation_object:'Motor',recommendation_top_n:10};
 agenticClient.post.mockResolvedValue({data:{run_id:'goal-recommendation',goal:'Inspect Motor',status:'completed',context,
  observations:[{id:'observation-2',tool_id:'recommendation.manufacturing',status:'completed',result:{message:'No matching graph term was found.',decision_policy:{status:'not_configured'}}}],
  result:{summary:'No matching object was returned.',evidence_steps:['observation-2'],recommendation_observation_id:'observation-2'}}});
 render(<RecommendationsTab/>);agent();await readinessChecked();
 expect(screen.getByLabelText('Analysis method')).toHaveValue('agent');
 selectObject('Motor');
 fireEvent.click(await screen.findByRole('button',{name:'Analyse with agent'}));
 expect(await screen.findByRole('heading',{name:'Process Context results'})).toBeVisible();
 expect(agenticClient.post).toHaveBeenCalledWith(expect.stringContaining('/agents/graph-analyst/goals'),expect.objectContaining({context,submission_id:expect.any(String)}),expect.anything());
 expect(API_METHODS.recommendations.manufacturing).not.toHaveBeenCalled();
 expect(screen.getByText(/No policy configured for this analysis/)).not.toBeVisible();
 fireEvent.click(screen.getByText('Supporting report',{exact:true}));
 expect(screen.getByText(/No policy configured for this analysis/)).toBeVisible();
 expect(screen.queryByRole('heading',{name:'Investigate a goal with the agent'})).toBeNull();
});

test('legacy backend cannot present agent completion without the new evidence contract',async()=>{
 ready();agenticClient.get.mockResolvedValue({data:{tools:[{id:'recommendation.manufacturing'}]}});
 render(<RecommendationsTab/>);agent();await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:'Process Context'}));
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Motor'}});
 expect(await screen.findByText(/Agent investigation needs the updated backend/)).toBeVisible();
 expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeDisabled();
 expect(agenticClient.post).not.toHaveBeenCalled();
});

test('session expiry clears direct graph evidence and rechecks service readiness',async()=>{
 ready();API_METHODS.recommendations.manufacturing.mockResolvedValue({data:{message:'Previous session evidence'}});
 render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Motor'}});
 direct();fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 await screen.findAllByText('Previous session evidence');
 const previous=API_METHODS.recommendations.health.mock.calls.length;
 fireEvent(window,new Event('eif:session-expired'));
 await waitFor(()=>expect(screen.queryAllByText('Previous session evidence')).toHaveLength(0));
 await waitFor(()=>expect(API_METHODS.recommendations.health).toHaveBeenCalledTimes(previous+1));
});

test('an access rejection blocks analysis until access has been verified',async()=>{
 ready();render(<RecommendationsTab/>);await readinessChecked();
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Bearing'}});
 direct();
 fireEvent(window,new Event('eif:access-rejected'));
 expect(screen.getByRole('button',{name:'Analyse'})).toBeDisabled();
 expect(screen.getByText(/API access was rejected. Use Revalidate access/)).toBeVisible();
 expect(screen.queryByText('Graph data available')).toBeNull();
 fireEvent(window,new Event('eif:access-verified'));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Analyse'})).toBeEnabled());
});

test('agent errors do not leave a contradictory ready-to-analyse message',async()=>{
 ready();agenticClient.post.mockRejectedValue(new Error('Service access was rejected'));
 render(<RecommendationsTab/>);agent();await readinessChecked();
 selectObject('Bearing');
 fireEvent.click(await screen.findByRole('button',{name:'Analyse with agent'}));
 await screen.findByText('Service access was rejected');
 expect(screen.queryByText('Ready to analyse')).toBeNull();
});

test('invalid similarity limits do not disable other agent analyses',async()=>{
 ready();render(<RecommendationsTab/>);agent();await readinessChecked();
 fireEvent.click(screen.getByRole('tab',{name:'Similar Parts'}));
 fireEvent.change(screen.getByLabelText('Reference part'),{target:{value:'Bearing'}});
 selectObject('Bearing','similar-parts');
 fireEvent.change(screen.getByLabelText('Results'),{target:{value:''}});
 expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeDisabled();
 expect(screen.getByText('Choose a whole number of results from 1 to 50.')).toBeVisible();
 fireEvent.click(screen.getByRole('tab',{name:'Process Context'}));
 await waitFor(()=>expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeEnabled());
 expect(screen.queryByText('Choose a whole number of results from 1 to 50.')).toBeNull();
});

test.each(['', '0','51','1.5'])('invalid direct similarity limit %s cannot submit',async value=>{
 ready();render(<RecommendationsTab/>);await readinessChecked();direct();
 fireEvent.click(screen.getByRole('tab',{name:'Similar Parts'}));
 fireEvent.change(screen.getByLabelText('Reference part'),{target:{value:'Bearing'}});
 fireEvent.change(screen.getByLabelText('Results'),{target:{value}});
 expect(screen.getByRole('button',{name:'Analyse'})).toBeDisabled();
 expect(API_METHODS.recommendations.similarParts).not.toHaveBeenCalled();
});

test('a malformed agent tool catalog gives a recoverable error without enabling submission',async()=>{
 ready();agenticClient.get.mockResolvedValue({data:{tools:{wrong:'shape'}}});
 render(<RecommendationsTab/>);agent();await screen.findByText(/Agent tool catalog is invalid/);
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Bearing'}});
 expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeDisabled();
 expect(screen.queryByText('Ready to analyse')).toBeNull();
});

test.each([null,[],{impacted_parts:[null]},{change_entity:{name:{raw:'wrong'}}},{realization_chain:[{path_names:'not an array'}]}])('invalid graph evidence is reported without rendering results (%j)',async data=>{
 ready();API_METHODS.recommendations.manufacturing.mockResolvedValue({data});
 render(<RecommendationsTab/>);await readinessChecked();direct();
 fireEvent.click(screen.getByRole('tab',{name:'Process Context'}));
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Bearing'}});
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 expect(await screen.findByRole('alert')).toHaveTextContent(/Recommendation response/);
 expect(screen.queryByRole('heading',{name:'Process Context results'})).toBeNull();
});

test('unusable completed agent evidence is explicitly reported',async()=>{
 ready();agenticClient.post.mockResolvedValue({data:{run_id:'goal-missing',status:'completed',result:{summary:'No cited observation'}}});
 render(<RecommendationsTab/>);agent();await readinessChecked();
 selectObject('Bearing');
 fireEvent.click(screen.getByRole('button',{name:'Analyse with agent'}));
 expect(await screen.findByText(/completed without usable evidence/)).toBeVisible();
 expect(screen.queryByRole('heading',{name:'Process Context results'})).toBeNull();
});

test('object edits cancel in-flight analysis and late failures cannot replace current state',async()=>{
 ready();let reject;API_METHODS.recommendations.manufacturing.mockImplementation(()=>new Promise((_,failure)=>{reject=failure;}));
 render(<RecommendationsTab/>);await readinessChecked();direct();
 fireEvent.click(screen.getByRole('tab',{name:'Process Context'}));
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Bearing'}});
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 const signal=API_METHODS.recommendations.manufacturing.mock.calls[0][2].signal;
 fireEvent.change(screen.getByLabelText('Part or assembly'),{target:{value:'Shaft'}});
 expect(signal.aborted).toBe(true);reject(new Error('Old object failed'));
 await waitFor(()=>expect(screen.queryByText('Old object failed')).toBeNull());
 expect(screen.getByRole('button',{name:'Analyse'})).toBeEnabled();
});

test('process context submits the selected scoped identity',async()=>{
 ready();API_METHODS.recommendations.manufacturing.mockResolvedValue({data:{message:'No linked processes'}});
 render(<RecommendationsTab/>);await readinessChecked();direct();
 fireEvent(window,new CustomEvent('dt-rec-prefill',{detail:{service:'manufacturing',name:'Bearing',node_id:'selected',scope:{ontology_id:'plant'}}}));
 fireEvent.click(screen.getByRole('button',{name:'Analyse'}));
 await screen.findByRole('heading',{name:'Process Context results'});
 expect(API_METHODS.recommendations.manufacturing).toHaveBeenCalledWith('Bearing',{node_id:'selected',ontology_id:'plant'},expect.objectContaining({timeout:60000}));
});

test('non-string prefill data cannot crash the object input',async()=>{
 ready();render(<RecommendationsTab/>);agent();await readinessChecked();
 fireEvent(window,new CustomEvent('dt-rec-prefill',{detail:{service:'manufacturing',name:{raw:'not a name'}}}));
 expect(screen.getByLabelText('Part or assembly')).toHaveValue('');
 expect(screen.getByRole('button',{name:'Analyse with agent'})).toBeDisabled();
});
