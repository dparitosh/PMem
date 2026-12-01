import React from 'react';
import {render,screen,fireEvent,cleanup} from '@testing-library/react';
import DecisionAlternatives from './DecisionAlternatives';
import {API_METHODS} from '../../services/apiClient';
vi.mock('../../services/apiClient',()=>({apiClient:{get:vi.fn(async()=>({data:null}))},API_METHODS:{recommendations:{resolve:vi.fn()}}}));
vi.mock('../../services/agenticApi',()=>({agenticClient:{post:vi.fn(async()=>({data:{business_summary:'Verify the occurrence cause.'}}))}}));
vi.mock('../../Components/ReadGoalPanel',()=>({default:props=><button disabled={props.disabled} data-context={JSON.stringify(props.context)} data-task={props.task}>{props.startLabel}</button>}));
afterEach(()=>{cleanup();vi.clearAllMocks();window.location.hash='';});
test('selected identity and criteria are bound; editing the name invalidates selection',async()=>{
 window.location.hash='#/recommendations?ontology_id=retained';
 API_METHODS.recommendations.resolve.mockResolvedValue({data:{matches:[{node_id:'node-one',name:'Investigation',scope:{ontology_id:'retained'}}],truncated:false}});
 render(<DecisionAlternatives ready/>);
 fireEvent.change(screen.getByLabelText('Decision case'),{target:{value:'Investigation'}});
 fireEvent.click(screen.getByRole('button',{name:'Find records'}));
 await screen.findByText('Investigation',{selector:'strong'});
 expect(await screen.findByText('Verify the occurrence cause.')).toBeVisible();
 const action=screen.getByRole('button',{name:'Review with agent'});
 expect(action).toBeEnabled();
 expect(JSON.parse(action.dataset.context)).toEqual({page:'recommendations',decision_analysis:'alternatives',node_id:'node-one',ontology_id:'retained'});
 expect(action.dataset.task).toContain('linked requirements');
 expect(API_METHODS.recommendations.resolve.mock.calls[0][1]).toEqual({ontology_id:'retained'});
 fireEvent.change(screen.getByLabelText('Decision case'),{target:{value:'Other'}});
 expect(action).toBeDisabled();
});
test('malformed source scope cannot enable a recommendation',async()=>{
 API_METHODS.recommendations.resolve.mockResolvedValue({data:{matches:[{node_id:'node-one',name:'Investigation',scope:{secret:'bad'}}],truncated:false}});
 render(<DecisionAlternatives ready/>);
 fireEvent.change(screen.getByLabelText('Decision case'),{target:{value:'Investigation'}});
 fireEvent.click(screen.getByRole('button',{name:'Find records'}));
 await screen.findByRole('alert');
 expect(screen.getByRole('button',{name:'Review with agent'})).toBeDisabled();
});
test('a scoped decision link opens without searching for the case again',async()=>{
 window.location.hash='#/recommendations?service=decision-alternatives&node_id=case-one&ontology_id=retained';
 render(<DecisionAlternatives ready allowLinkedCase/>);
 expect(await screen.findByText('Verify the occurrence cause.')).toBeVisible();
 expect(API_METHODS.recommendations.resolve).not.toHaveBeenCalled();
 expect(JSON.parse(screen.getByRole('button',{name:'Review with agent'}).dataset.context))
   .toMatchObject({node_id:'case-one',ontology_id:'retained'});
});
test('shows the failed requirement in the result and groups supporting records by option', async () => {
 const {agenticClient} = await import('../../services/agenticApi');
 agenticClient.post.mockResolvedValueOnce({data: {comparison: {
   preferred_record_ids: [],
   alternatives: [{
     record_id: 'option-c', name: 'Reduce speed for containment', external_id: 'OPT-C',
     feasible: false, cost: '2.0', cost_unit: 'USD/unit', evaluation_ids: ['VALIDATE-C'],
     checks: [{property: 'speed', operator: '>=', limit: '1500', unit: 'rpm',
       requirement_id: 'REQ-SPEED-001', status: 'not_met', values: ['1300'], sources: ['VALIDATE-C']}],
   }],
 }}});
 window.location.hash = '#/recommendations?service=decision-alternatives&node_id=case-one&ontology_id=retained';
 render(<DecisionAlternatives ready allowLinkedCase/>);
 expect(await screen.findByText('Falls short of requirements')).toBeVisible();
 expect(screen.getByText('Operating speed: 1300 rpm (required at least 1500 rpm)')).toBeVisible();
 expect(screen.getByText('View measurements and source records')).toBeVisible();
 expect(screen.getByText('Option record: OPT-C').closest('details')).not.toHaveAttribute('open');
});
test('links the publication CR only after a matching receipt is returned', async () => {
 const {apiClient} = await import('../../services/apiClient');
 apiClient.get.mockResolvedValueOnce({data: {
   record_key: 'publications:retained', identifier: 'retained', receipt_retained: true,
   request_number: 'CR-2026-000009', order_number: 'CO-2026-000007',
 }});
 window.location.hash = '#/recommendations?service=decision-alternatives&node_id=case-one&ontology_id=retained';
 render(<DecisionAlternatives ready allowLinkedCase/>);
 const link = await screen.findByRole('link', {name: 'CR-2026-000009'});
 expect(link).toHaveAttribute('href', expect.stringContaining('record_source=publications&record=retained'));
});
