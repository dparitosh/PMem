import React from 'react';
import {vi} from 'vitest';
import {render,screen,fireEvent,waitFor} from '@testing-library/react';
import ProfileAnalyticsModel,{oslcLabel} from './ProfileAnalyticsModel';
import {dataPipelineAPI as api} from '../services/apiClient';
vi.mock('../services/apiClient',()=>({dataPipelineAPI:{analyticsModels:vi.fn(),saveAnalyticsModel:vi.fn(),approveAnalyticsModel:vi.fn()}}));
vi.mock('../services/serviceAuth',()=>({getCredentialProfile:()=>'test-token'}));

const profile={vertical:'Engineering decision intelligence',industry:'Industrial machinery',
 dimensions:[{role:'option',label:'Decision alternative',class_iri:'https://x/ceim/Document',oslc_resource_type:'http://open-services.net/ns/am#Resource'},
  {role:'evaluation',class_iri:'https://x/ceim/Test',oslc_resource_type:'http://open-services.net/ns/qm#TestResult'}],
 relations:[{name:'Alternative verified by test',property_iri:'https://x/verifiedBy',from_role:'option',to_role:'evaluation'}],
 measures:[{name:'Vibration',role:'evaluation',property:'https://x/vibration',unit:'mm/s RMS',dictionary_term:'Vibration velocity (RMS)'}],
 kpis:[{name:'Highest vibration',op:'maximum',measure:'Vibration'},{name:'Alternatives evaluated',op:'count',role:'option'}]};
const legacy={model_id:'plm',name:'Portfolio',version:'1.0.0',status:'approved',definition:{scope:'PLM scope here',business_model:{product_class:'urn:P'}}};
const draft={model_id:'bearing',name:'Bearing decision',version:'1.0.0',status:'draft',definition:{scope:'Bearing redesign decision case',profile}};
beforeEach(()=>{vi.clearAllMocks();api.analyticsModels.mockResolvedValue({data:{models:[legacy,draft]}});});

test('lists only profile models and shows OSLC-mapped dimensions, measures and KPIs',async()=>{
 render(<ProfileAnalyticsModel datasetId="d" selected="bearing" onSelect={()=>{}}/>);
 expect(await screen.findByRole('option',{name:'Bearing decision · 1.0.0 · draft'})).toBeInTheDocument();
 expect(screen.queryByRole('option',{name:/Portfolio/})).not.toBeInTheDocument();
 expect(screen.getByText('AM · Resource')).toBeInTheDocument();
 expect(screen.getByText('QM · TestResult')).toBeInTheDocument();
 expect(screen.getByText(/Vibration \(mm\/s RMS\) on evaluation · dictionary: Vibration velocity/)).toBeInTheDocument();
 expect(screen.getByText('Highest vibration: maximum of Vibration')).toBeInTheDocument();
 expect(screen.getByText('Alternatives evaluated: count of option records')).toBeInTheDocument();
});

test('approving a draft profile calls approval only, never save or run',async()=>{
 api.approveAnalyticsModel.mockResolvedValue({data:{model_id:'bearing'}});
 render(<ProfileAnalyticsModel datasetId="d" selected="bearing" onSelect={()=>{}}/>);
 fireEvent.click(await screen.findByRole('button',{name:'Approve this profile model'}));
 await waitFor(()=>expect(api.approveAnalyticsModel).toHaveBeenCalledTimes(1));
 expect(api.saveAnalyticsModel).not.toHaveBeenCalled();
});

test('saving a pasted profile sends a profile definition, not PLM roles',async()=>{
 api.saveAnalyticsModel.mockResolvedValue({data:{model_id:'new'}});
 const onSelect=vi.fn();
 render(<ProfileAnalyticsModel datasetId="d" selected="" onSelect={onSelect}/>);
 fireEvent.click(screen.getByText('Create a profile model version'));
 fireEvent.change(screen.getByLabelText('Analytics profile JSON'),{target:{value:JSON.stringify({name:'Bearing decision',version:'2.0.0',scope:'Bearing redesign decision case',profile})}});
 fireEvent.click(screen.getByRole('button',{name:'Save profile draft for review'}));
 await waitFor(()=>expect(api.saveAnalyticsModel).toHaveBeenCalledTimes(1));
 const [payload]=api.saveAnalyticsModel.mock.calls[0];
 expect(payload).toMatchObject({dataset_id:'d',name:'Bearing decision',version:'2.0.0',definition:{scope:'Bearing redesign decision case',profile}});
 expect(payload.definition.business_model).toBeUndefined();
 await waitFor(()=>expect(onSelect).toHaveBeenCalledWith('new'));
});

test('OSLC labels name the domain and resource type',()=>{
 expect(oslcLabel('http://open-services.net/ns/rm#Requirement')).toBe('RM · Requirement');
 expect(oslcLabel('http://open-services.net/ns/cm#ChangeRequest')).toBe('CM · ChangeRequest');
});

test('shows how a dimension is selected when the class alone is too broad',async()=>{
 const narrowed={...draft,definition:{...draft.definition,profile:{...profile,dimensions:[{...profile.dimensions[0],select_by:{property_iri:'https://x/ceim/verifiedBy',target_class_iri:'https://x/ceim/Test'}},profile.dimensions[1]]}}};
 api.analyticsModels.mockResolvedValue({data:{models:[narrowed]}});
 render(<ProfileAnalyticsModel datasetId="d" selected="bearing" onSelect={()=>{}}/>);
 expect(await screen.findByText('has verifiedBy → Test')).toBeInTheDocument();
 expect(screen.getByText('all records of the class')).toBeInTheDocument();
});
