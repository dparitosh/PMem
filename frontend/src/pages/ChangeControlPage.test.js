import React from 'react';
import {render,screen,fireEvent,act,waitFor,within} from '@testing-library/react';
import {vi,it,expect,beforeEach} from 'vitest';
import {apiClient} from '../services/apiClient';
import {setCredentialProfile} from '../services/serviceAuth';
import ChangeControlPage from './ChangeControlPage';
vi.mock('../services/apiClient',()=>({apiClient:{get:vi.fn(),post:vi.fn()}}));
const record={record_key:'pipeline:r',identifier:'r',title:'Validation run',category:'Data Flow run',owner_service:'dataPipeline',review_state:'Evidence only; not approval',execution_state:'Completed',delivery_state:'Not verified',workspace:'#/data-flow/r',evidence:{run_id:'r'},read_only:true};
const response=rows=>({data:{records:rows,coverage:[{source:'pipeline',status:'available'}],partial:false}});
beforeEach(()=>{vi.clearAllMocks();window.history.replaceState(null,'','#/change-control?view=workflows');});
it('separates completed execution from authorization and links to the owning workflow',async()=>{
 apiClient.get.mockImplementation(url=>Promise.resolve(url.endsWith('/pipeline/r')?{data:record}:response([record])));render(<ChangeControlPage/>);
 await screen.findByText('Validation run');
 expect(screen.getByText('Evidence only; not approval')).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'View change Validation run'}));
 expect(await screen.findByRole('link',{name:'Open owning workflow'})).toHaveAttribute('href','#/data-flow/r');
 expect(screen.queryByRole('button',{name:'Approve',exact:true})).toBeNull();
});
it('reports partial evidence and malformed responses without inventing an empty history',async()=>{
 apiClient.get.mockResolvedValueOnce({data:{records:[record],coverage:[{source:'products',status:'unavailable'}],partial:true}})
  .mockResolvedValueOnce({data:{records:[42],coverage:[]}});
 render(<ChangeControlPage/>);expect(await screen.findByRole('alert')).toHaveTextContent('Partial evidence');
 fireEvent.click(screen.getByRole('button',{name:'Refresh changes'}));
 expect(await screen.findByRole('alert')).toHaveTextContent('Invalid change evidence response');
 expect(screen.queryByText(/No retained change evidence was returned/)).toBeNull();
});
it('cancels stale session reads and does not show old records after reconnect',async()=>{
 let finish;apiClient.get.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;})).mockResolvedValueOnce(response([{...record,title:'Current run'}]));
 const view=render(<ChangeControlPage/>);const old=apiClient.get.mock.calls[0][1].signal;
 fireEvent(window,new Event('eif:session-replaced'));
 await screen.findByText('Current run');expect(old.aborted).toBe(true);
 await act(async()=>finish(response([{...record,title:'Old run'}])));
 expect(screen.queryByText('Old run')).toBeNull();
 view.unmount();fireEvent(window,new Event('eif:access-verified'));
 expect(apiClient.get).toHaveBeenCalledTimes(2);
});
it('changing workspace scopes the request and cancels the previous source',async()=>{
 apiClient.get.mockResolvedValue(response([]));render(<ChangeControlPage/>);
 await screen.findByText(/No workflow records/);
 fireEvent.change(screen.getByLabelText('Workspace'),{target:{value:'products'}});
 await waitFor(()=>expect(apiClient.get.mock.calls.at(-1)[1].params).toEqual({source:'products',limit:25,offset:0}));
});

it('opens an exact retained review outside the current history window',async()=>{
 window.history.replaceState(null,'','#/change-control?source=pipeline&record=r');
 apiClient.get.mockImplementation(url=>Promise.resolve(url.endsWith('/pipeline/r')?{data:record}:response([])));
 const view=render(<ChangeControlPage/>);
 expect(await screen.findByLabelText('Selected change evidence')).toHaveTextContent('Validation run');
 expect(await screen.findByRole('link',{name:'Open owning workflow'})).toHaveAttribute('href','#/data-flow/r');
 view.unmount();window.history.replaceState(null,'','#/change-control?view=workflows');
});


it('shows request baseline and native release evidence without adding an approval command',async()=>{
 const dossier={request:{resource_type:'oslc_cm:ChangeRequest',state:'Retained proposal; review in owning workflow'},baseline:{status:'Exact retained source snapshot',currentness:'Not revalidated',members:[{identifier:'a',title:'Product vocabulary',artifact_sha256:'a'.repeat(64),workspace:'#/ontology?target=a'}]},release:{state:'No authorization recorded',execution_state:'Preview ready',delivery_state:'Not verified',authority:'Only the owning service can authorize and execute'}};
 const proposal={...record,source_kind:'merges',record_key:'merges:p',identifier:'p',title:'Merge proposal',dossier};
 apiClient.get.mockImplementation(url=>Promise.resolve(url.endsWith('/merges/p')?{data:proposal}:response([proposal])));
 render(<ChangeControlPage/>);await screen.findByText('Merge proposal');
 fireEvent.click(screen.getByRole('button',{name:'View change Merge proposal'}));
 fireEvent.click(await screen.findByText('Change dossier', {selector:'summary'}));
 expect(screen.getByRole('heading',{name:'Change request (CR)'})).toBeVisible();
 expect(screen.getByRole('link',{name:'Product vocabulary'})).toHaveAttribute('href','#/ontology?target=a');
 expect(screen.getByText('Exact retained source snapshot')).toBeVisible();
 expect(screen.queryByRole('button',{name:/Approve|Execute release/})).toBeNull();
});

it('late dossier reads cannot replace a newer selection or reconnect context',async()=>{
 const next={...record,identifier:'next',record_key:'pipeline:next',title:'Next run'};
 let finish;apiClient.get.mockImplementation(url=>url.endsWith('/pipeline/r')?new Promise(resolve=>{finish=resolve;}):url.endsWith('/pipeline/next')?Promise.resolve({data:next}):Promise.resolve(response([record,next])));
 render(<ChangeControlPage/>);await screen.findByText('Validation run');
 fireEvent.click(screen.getByRole('button',{name:'View change Validation run'}));
 const old=apiClient.get.mock.calls.find(([url])=>url.endsWith('/pipeline/r'))[1].signal;
 fireEvent.click(screen.getByRole('button',{name:'Back to register'}));
 fireEvent.click(await screen.findByRole('button',{name:'View change Next run'}));
 await waitFor(()=>expect(screen.getByLabelText('Selected change evidence')).toHaveTextContent('Next run'));
 expect(old.aborted).toBe(true);
 await act(async()=>finish({data:record}));
 expect(screen.getByLabelText('Selected change evidence')).toHaveTextContent('Next run');
 fireEvent(window,new Event('eif:session-replaced'));
 expect(screen.queryByLabelText('Selected change evidence')).toBeNull();
});


it('retains exact selection and list offset through refresh, Close and history',async()=>{
 window.history.replaceState(null,'','#/change-control?view=workflows&source=all&offset=25&context=keep');
 apiClient.get.mockImplementation(url=>Promise.resolve(url.endsWith('/pipeline/r')?{data:record}:response([record])));
 const view=render(<ChangeControlPage/>);await screen.findByText('Validation run');
 fireEvent.click(screen.getByRole('button',{name:'View change Validation run'}));
 await screen.findByLabelText('Selected change evidence');
 const selectedRoute=window.location.hash;
 const params=new URLSearchParams(selectedRoute.split('?')[1]);
 expect(params.get('record')).toBe('r');expect(params.get('record_source')).toBe('pipeline');
 expect(params.get('source')).toBe('all');expect(params.get('offset')).toBe('25');expect(params.get('context')).toBe('keep');
 expect(apiClient.get.mock.calls.filter(([url])=>url.endsWith('/pipeline/r'))).toHaveLength(1);
 expect(apiClient.get.mock.calls.filter(([,options])=>options.params)).toHaveLength(1);
 view.unmount();render(<ChangeControlPage/>);await screen.findByLabelText('Selected change evidence');
 fireEvent.click(screen.getByRole('button',{name:'Back to register'}));
 expect(screen.queryByLabelText('Selected change evidence')).toBeNull();
 expect(new URLSearchParams(window.location.hash.split('?')[1]).has('record')).toBe(false);
 expect(window.location.hash).toContain('offset=25');
 act(()=>{window.history.replaceState(null,'',selectedRoute);window.dispatchEvent(new PopStateEvent('popstate'));});
 expect(await screen.findByLabelText('Selected change evidence')).toHaveTextContent('Validation run');
});


it('separates numbered CR and CO registers from processing history',async()=>{
 window.history.replaceState(null,'','#/change-control');
 const request={...record,type:'oslc_cm:ChangeRequest',title:'Publish induction motor assembly',request_number:'CR-2026-000001',order_number:'CO-2026-000001'};
 apiClient.get.mockResolvedValue(response([record,request]));render(<ChangeControlPage/>);
 expect(await screen.findByText('CR-2026-000001')).toBeVisible();
 expect(screen.queryByText('Validation run')).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'Change orders',exact:true}));
 expect(screen.getByText('CO-2026-000001')).toBeVisible();
 fireEvent.click(screen.getByRole('button',{name:'Workflow records',exact:true}));
 expect(screen.getByText('Validation run')).toBeVisible();
 expect(screen.queryByText('CR-2026-000001')).toBeNull();
});

it('returns to the exact mapping workspace and rejects external return destinations',async()=>{
 apiClient.get.mockResolvedValue(response([]));
 const target='#/ontology?view=alignment&mode=merge&merge_source=plm&target=mbse&merge_preview=plan';
 window.history.replaceState(null,'','#/change-control?return_to='+encodeURIComponent(target));
 const view=render(<ChangeControlPage/>);
 expect(screen.getByRole('link',{name:'← Return to mapping review'})).toHaveAttribute('href',target);
 view.unmount();window.history.replaceState(null,'','#/change-control?return_to='+encodeURIComponent('https://external.invalid/'));
 render(<ChangeControlPage/>);expect(screen.queryByRole('link',{name:'← Return to mapping review'})).toBeNull();
});


it('displays retained authority from the owning-service contract in the dossier',async()=>{
  const authorized = {...record,title:'Executed local load',review_state:'executed',
    authorization_kind:'Service authorization',authorization_actor:'verified-owner'};
  const unverified = {...record,record_key:'pipeline:other',identifier:'other',title:'Display text alone',
    review_state:'Authorization retained',authorization_kind:'Not recorded',authorization_actor:null};
  apiClient.get.mockImplementation(url=>Promise.resolve(url.endsWith('/pipeline/other')
    ? {data:unverified} : response([authorized,unverified])));
  render(<ChangeControlPage/>);
  fireEvent.click(await screen.findByRole('button',{name:'View change Display text alone'}));
  fireEvent.click(await screen.findByText('Governance evidence',{selector:'summary'}));
  expect(screen.getByText('Not recorded · No actor recorded')).toBeVisible();
});

it('shows a retained PLM decision only on its governing Change Request', async () => {
 const {agenticClient} = await import('../services/agenticApi');
 const scope = {governed_request_id: 'governed-one', source_change_id: 'ECR-000011'};
 const read = vi.spyOn(agenticClient, 'get').mockResolvedValueOnce({data: {
  decision_case: scope, decision: {run_id: 'goal-one', status: 'queued'},
 }}).mockResolvedValue({data: {
  decision_case: scope,
  decision: {run_id: 'goal-one', status: 'completed', result: {summary: 'Hold permanent correction.',
   advisory_only: true, decision_case: {governed_request_id: 'governed-one', source_change_id: 'ECR-000011'},
   source_references: {decision_run_id: 'goal-one'}}},
 }});
 const event = {...record, record_key: 'event_changes:governed-one', identifier: 'governed-one',
  source_kind: 'event_changes', request_number: 'CR-001', change_state: 'executed', evidence: {reconciliation_id: 'review-one'}};
 window.history.replaceState(null, '', '#/change-control?source=event_changes&view=requests&record_source=event_changes&record=governed-one');
 apiClient.get.mockImplementation(url => Promise.resolve(url.endsWith('/event_changes/governed-one')
  ? {data: event} : response([event])));
 try {
  render(<ChangeControlPage/>);
  fireEvent.click(await screen.findByRole('button', {name: 'View retained decision'}));
  expect(await screen.findByText('Decision status: queued')).toBeVisible();
  expect(await screen.findByText('Hold permanent correction.', {}, {timeout: 4000})).toBeVisible();
  expect(read).toHaveBeenCalledTimes(2);
  expect(read.mock.calls[0][0]).toContain('/plm-decisions/review-one');
  expect(screen.getByRole('button', {name: 'Download PLM decision JSON'})).toBeEnabled();
  fireEvent.click(screen.getByText('Preview PLM export'));
  const payload = JSON.parse(screen.getByRole('textbox', {name: 'PLM decision JSON'}).value);
  expect(payload).toMatchObject({schema_version: '1.0', summary: 'Hold permanent correction.',
   decision_case: {governed_request_id: 'governed-one', source_change_id: 'ECR-000011'},
   source_references: {decision_run_id: 'goal-one'}});
 } finally {
  read.mockRestore();
 }
});


it('opens a QMS issue’s governing CR, holds at D4, and displays signed D5 option evidence', async () => {
 const {default: QualityManagementPage} = await import('./QualityManagementPage');
 const {agenticClient} = await import('../services/agenticApi');
 const caseScope = {
  governed_request_id: 'quality-case', source_issue_id: 'QI-1', source_change_id: 'ECR-1',
  change_request_number: 'CR-101', change_order_number: 'CO-101', change_order_scope: 'event_processing',
  affected_item: {revision_uri: 'urn:part:rev-b', configuration: 'urn:configuration:1'},
 };
 const hold = {summary: 'Hold permanent correction.', next_action: 'Verify the inspection escape point.',
  investigation: {stage: 'D4'}, advisory_only: true, decision_case: caseScope,
  source_references: {decision_run_id: 'goal-8d'}};
 const result = { ...hold, summary: 'RCA verified. Review corrective option evidence.',
  investigation: {stage: 'D5'}, options: [{option_iri: 'urn:option:A', finding_coverage: 'verified',
   evidence: [{finding_type:'urn:qm:EscapePointFinding', finding_iri:'urn:finding:escape',
    evidence_iri:'urn:evidence:1', source_record_iri:'urn:qm:test-result:1'}]},
   {option_iri: 'OPT-FIT', finding_coverage: 'requirements_met', evidence: ['TEST-FIT-1']}]};
 const decided = {...result,
  correction_handoff: {stage:'D6', status:'awaiting_correction_authorization', change_request_number:'CR-101'},
  measurement_source: {type:'retained_provider_event', tracking_id:'plm-1'},
  recommendation: {preferred_option_iris:['urn:option:A'], basis:'lowest_recorded_incremental_cost'},
  measurement_comparison: {alternatives:[{record_id:'urn:option:A', name:'Correct bearing-seat fit',
   cost:'8', cost_unit:'USD/unit', feasible:true, checks:[{requirement_id:'REQ-8D-VIB',
    property:'vibration', operator:'<=', limit:'2.8', unit:'mm/s RMS', status:'met',
    values:['2.1'], sources:['QM-8D-OPT-A']}]}]},
  selected_correction: {option_iri:'urn:option:A', rationale:'Meets the vibration limit and addresses the inspection escape point.',
   selected_by:'Quality reviewer'},
 };
 const retained = value => ({data: {decision_case: caseScope,
  decision: {run_id: 'goal-8d', status: 'completed', result: value}}});
 const read = vi.spyOn(agenticClient, 'get').mockResolvedValueOnce(retained(hold)).mockResolvedValueOnce(retained(result)).mockResolvedValueOnce(retained(decided));
 const change = {...record, record_key:'event_changes:quality-case', identifier:'quality-case', title:'Process quality issue',
  source_kind:'event_changes', request_number:'CR-101', change_state:'executed', evidence:{reconciliation_id:'review-8d'}};
 apiClient.get.mockImplementation(url => {
  if (url.endsWith('/corrective-orders/goal-8d')) return Promise.resolve({data:{order:null}});
  if (url.endsWith('/plm/quality-issues')) return Promise.resolve({data:{issues:[
   {issue_id:'QI-1', tracking_id:'plm-1', provider_id:'QMS', affected_item:'Part 1', revision:'B', configuration:'urn:configuration:1',
    change:caseScope},
   {issue_id:'QI-2', tracking_id:'plm-2', provider_id:'QMS'},
  ]}});
  return Promise.resolve(url.endsWith('/event_changes/quality-case') ? {data:change} : response([change]));
 });
 const order = (state, revision, number, extra = {}) => ({data:{order:{
  state, revision, issued_order_number:number, correction_id:'correction-1', plan_digest:'digest', ...extra,
 }}});
 const implementation = {status:'effective', evidence_mode:'demonstration', actual_work_iri:'urn:activity:actual-work-1',
  effectiveness_result_iri:'urn:qm:effectiveness-result-1', verified_by:'D6 verifier'};
 const preventionPlan = {prevention_plan_iri:'urn:plan:prevention-1', control_iri:'urn:control:updated-1'};
 const prevention = {...preventionPlan, state:'authorized', issued_order_number:'CO-103', order_iri:'urn:co:103'};
 const preventionRecord = 'urn:record:control-update-1';
 const closure = {status:'closed', evidence_mode:'demonstration', lesson_iri:'urn:lesson:1', closed_by:'Closure reviewer'};
 const effectiveOrder = {implementation, order_iri:'urn:co:102'};
 apiClient.post.mockResolvedValueOnce(order('submitted', 1, null))
  .mockResolvedValueOnce(order('accepted', 2, null)).mockResolvedValueOnce(order('authorized', 3, 'CO-102'))
  .mockResolvedValueOnce(order('authorized', 4, 'CO-102', effectiveOrder))
  .mockResolvedValueOnce(order('authorized', 5, 'CO-102', {...effectiveOrder,
   prevention:{...preventionPlan, state:'submitted'}}))
  .mockResolvedValueOnce(order('authorized', 6, 'CO-102', {...effectiveOrder,
   prevention:{...preventionPlan, state:'accepted'}}))
  .mockResolvedValueOnce(order('authorized', 7, 'CO-102', {...effectiveOrder, prevention}))
  .mockResolvedValueOnce(order('authorized', 8, 'CO-102', {...effectiveOrder,
   prevention:{...prevention, record_iri:preventionRecord}}))
  .mockResolvedValueOnce(order('authorized', 9, 'CO-102', {...effectiveOrder, closure,
   prevention:{...prevention, record_iri:preventionRecord}}));
 setCredentialProfile('PROJECT_APPROVAL_TOKEN', 'personal-test-token');
 try {
  const qm = render(<QualityManagementPage/>);
  expect(await screen.findByText('QI-1')).toBeVisible();
  expect(screen.getByText('Awaiting verified event processing')).toBeVisible();
  const link = screen.getByRole('link', {name:'Open engineering decision'});
  expect(link).toHaveAttribute('href', '#/change-control?view=requests&record_source=event_changes&record=quality-case');
  window.history.replaceState(null, '', link.getAttribute('href'));
  qm.unmount();
  render(<ChangeControlPage/>);
  fireEvent.click(await screen.findByRole('button', {name:'View retained decision'}));
  expect(await screen.findByText('Hold permanent correction.')).toBeVisible();
  expect(screen.getByText('Verify the inspection escape point.')).toBeVisible();
  expect(screen.getByRole('button', {name:'Rerun RCA checks'})).toBeEnabled();
  expect(screen.queryByRole('region', {name:'Corrective options'})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name:'View retained decision'}));
  expect(await screen.findByRole('region', {name:'Corrective options'})).toBeVisible();
  const fit = screen.getByText('OPT-FIT', {selector:'strong'}).closest('li');
  expect(fit).toHaveTextContent('Meets every requirement; RCA findings not checked');
  expect(fit).toHaveTextContent('TEST-FIT-1');
  expect(fit).not.toHaveTextContent(/findings verified|Occurrence cause/);
  expect(screen.getByRole('button', {name:'Rerun RCA checks'})).toBeEnabled();
  fireEvent.click(screen.getAllByText('View option evidence')[0]);
  expect(within(screen.getByRole('region', {name:'Corrective options'})).getByText('urn:qm:test-result:1', {exact:false})).toBeVisible();
  expect(screen.getByText('Event-processing CO: CO-101')).toBeVisible();
  expect(screen.queryByRole('button', {name:'Record correction selection'})).toBeNull();
  fireEvent.click(screen.getByRole('button', {name:'View retained decision'}));
  expect(await screen.findByText('Selected correction')).toBeVisible();
  expect(screen.getByText(decided.selected_correction.rationale)).toBeVisible();
  expect(screen.getAllByText('Correct bearing-seat fit')).toHaveLength(2);
  expect(screen.getByText('Quality reviewer')).toBeVisible();
  expect(await screen.findByText('Awaiting a separate corrective Change Order.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', {name:'Prepare corrective order'}));
  fireEvent.click(await screen.findByRole('button', {name:'Accept corrective scope'}));
  fireEvent.click(await screen.findByRole('button', {name:'Authorize corrective order'}));
  expect(await screen.findByText('Corrective Change Order authorized · CO-102')).toBeVisible();
  expect(screen.getByText('Event-processing CO: CO-101')).toBeVisible();
  expect(screen.queryByRole('region', {name:'D7 recurrence prevention'})).toBeNull();
  const d6 = within(screen.getByRole('region', {name:'D6 implementation and effectiveness'}));
  const verifyImplementation = d6.getByRole('button', {name:'Verify implementation evidence'});
  expect(verifyImplementation).toBeDisabled();
  fireEvent.change(d6.getByRole('textbox', {name:'Actual work record IRI'}),
   {target:{value:implementation.actual_work_iri}});
  expect(verifyImplementation).toBeDisabled();
  fireEvent.change(d6.getByRole('textbox', {name:'Effectiveness test result IRI'}),
   {target:{value:implementation.effectiveness_result_iri}});
  fireEvent.click(verifyImplementation);
  expect(await d6.findByText('Demonstration evidence · Effective outcome')).toBeVisible();
  expect(d6.getByText('D6 verifier')).toBeVisible();
  fireEvent.click(d6.getByText('Evidence records'));
  expect(d6.getByText(implementation.actual_work_iri)).toBeVisible();
  expect(d6.getByText(implementation.effectiveness_result_iri)).toBeVisible();
  expect(d6.getByText('urn:co:102')).toBeVisible();
  const d7 = within(screen.getByRole('region', {name:'D7 recurrence prevention'}));
  expect(screen.queryByRole('region', {name:'D8 closure'})).toBeNull();
  const preparePrevention = d7.getByRole('button', {name:'Prepare prevention order'});
  expect(preparePrevention).toBeDisabled();
  fireEvent.change(d7.getByRole('textbox', {name:'Published prevention plan IRI'}),
   {target:{value:preventionPlan.prevention_plan_iri}});
  fireEvent.change(d7.getByRole('textbox', {name:'Updated control IRI'}), {target:{value:preventionPlan.control_iri}});
  fireEvent.click(preparePrevention);
  fireEvent.click(await d7.findByRole('button', {name:'Accept prevention scope'}));
  fireEvent.click(await d7.findByRole('button', {name:'Authorize prevention order'}));
  expect(await d7.findByText('Prevention Change Order authorized · CO-103')).toBeVisible();
  expect(screen.queryByRole('region', {name:'D8 closure'})).toBeNull();
  fireEvent.change(d7.getByRole('textbox', {name:'Control update record IRI'}), {target:{value:preventionRecord}});
  fireEvent.click(d7.getByRole('button', {name:'Verify prevention evidence'}));
  expect(await d7.findByText('Control update verified.')).toBeVisible();
  const d8 = within(screen.getByRole('region', {name:'D8 closure'}));
  const close = d8.getByRole('button', {name:'Close 8D case'});
  expect(close).toBeDisabled();
  fireEvent.change(d8.getByRole('textbox', {name:'Published closure lesson IRI'}), {target:{value:closure.lesson_iri}});
  fireEvent.click(close);
  expect(await d8.findByText('Demonstration case closed')).toBeVisible();
  expect(d8.getByText('Closure reviewer')).toBeVisible();
  expect(apiClient.post.mock.calls.map(call => call[1])).toEqual([
   {action:'prepare', expected_revision:0},
   {action:'accept', expected_revision:1},
   {action:'authorize', expected_revision:2},
   {expected_revision:3, actual_work_iri:implementation.actual_work_iri,
    effectiveness_result_iri:implementation.effectiveness_result_iri},
   {action:'prepare', expected_revision:4, ...preventionPlan},
   {action:'accept', expected_revision:5},
   {action:'authorize', expected_revision:6},
   {expected_revision:7, prevention_record_iri:preventionRecord},
   {expected_revision:8, lesson_iri:closure.lesson_iri},
  ]);
  expect(apiClient.post.mock.calls[0][0]).toMatch(/\/corrective-orders\/goal-8d$/);
  expect(apiClient.post.mock.calls[3][0]).toMatch(/\/corrective-orders\/goal-8d\/implementation-evidence$/);
  expect(apiClient.post.mock.calls[4][0]).toContain('/corrective-orders/goal-8d/prevention');
  expect(apiClient.post.mock.calls[7][0]).toContain('/corrective-orders/goal-8d/prevention-evidence');
  expect(apiClient.post.mock.calls[8][0]).toContain('/corrective-orders/goal-8d/closure');
  expect(apiClient.post.mock.calls.every(call => call[2].headers.Authorization === 'Bearer personal-test-token')).toBe(true);
  expect(screen.getByText('Measurement source: retained provider event.')).toBeVisible();
  expect(screen.queryByRole('button', {name:'Rerun RCA checks'})).toBeNull();
  expect(screen.getByText(/Preferred for engineering review/)).toBeVisible();
  fireEvent.click(screen.getByText('Measured criteria'));
  expect(screen.getByText(/2.1 mm\/s RMS/)).toBeVisible();
  expect(within(screen.getByRole('region', {name:'Corrective options'})).getByText(/QM-8D-OPT-A/)).toBeVisible();
 } finally {
  setCredentialProfile('PROJECT_APPROVAL_TOKEN', '');
  read.mockRestore();
 }
});

it('shows Windchill changes by their Windchill number and separates platform changes', async () => {
 window.location.hash='#/change-control';
 const {agenticClient} = await import('../services/agenticApi');
 vi.spyOn(agenticClient, 'get').mockResolvedValue({data:{stages:[],changes:[{number:'00009',title:'Housing crack',change_control_record:'wc-1'}]}});
 const base={review_state:'submitted',execution_state:'Awaiting processing',delivery_state:'Awaiting publication',type:'oslc_cm:ChangeRequest',source_kind:'event_changes'};
 vi.spyOn(apiClient,'get').mockResolvedValue({data:{records:[{...base,record_key:'event_changes:wc-1',identifier:'wc-1',title:'Process retained events',request_number:'CR-2026-000021'},
  {...base,record_key:'workflow_changes:w-1',identifier:'w-1',source_kind:'workflow_changes',title:'Distributed RDF quality statistics',request_number:'CR-2026-000002'}],coverage:[]}});
 render(<ChangeControlPage/>);
 expect((await screen.findByRole('link',{name:/00009 · Housing crack/})).getAttribute('href')).toBe('#/changes?change=00009');
 expect(screen.queryByText('CR-2026-000021')).toBeNull();
 fireEvent.click(screen.getByRole('button',{name:'Engineering changes (Windchill)'}));
 await waitFor(()=>expect(apiClient.get.mock.calls.some(([url,options])=>url.includes('/change-control/records')&&options?.params?.source==='event_changes')).toBe(true));
 fireEvent.click(screen.getByRole('button',{name:'Platform changes'}));
 await waitFor(()=>expect(screen.queryByText(/00009/)).toBeNull());
 expect(screen.getByText('Distributed RDF quality statistics')).toBeTruthy();
});
