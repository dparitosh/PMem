import React from 'react';
import {vi} from 'vitest';
import {render,screen} from '@testing-library/react';
import SemanticAnalysisResult from './SemanticAnalysisResult';
import {dataPipelineAPI as api} from '../services/apiClient';
vi.mock('../services/apiClient',()=>({dataPipelineAPI:{semanticResult:vi.fn()}}));
test('renders business measures and explicit unknowns without raw JSON',async()=>{
 api.semanticResult.mockResolvedValue({data:{run_id:'one',algorithm:'business-overview',population_entities:1,scope:'Snapshot',hierarchy:['Product portfolio','Parts','Engineering','Manufacturing'],rows:[{area:'requirement',measure:'Recorded requirement coverage',value:50},{area:'part',measure:'BOM completeness',value:null,reason:'Expected assembly scope required'}],classifications:[],dimensions:[],unit_policy:'Counts only'}});
 render(<SemanticAnalysisResult run={{run_id:'one',status:'completed',job_type:'semantic-dataset-analysis'}}/>);
 expect(await screen.findByText('Recorded requirement coverage')).toBeInTheDocument();expect(screen.getByText('50')).toBeInTheDocument();expect(screen.getByText('Not assessed')).toBeInTheDocument();expect(screen.getByText('Expected assembly scope required')).toBeInTheDocument();
});
test('profile mart results render OSLC-mapped dimensions instead of the fixed PLM hierarchy',async()=>{
 api.semanticResult.mockResolvedValue({data:{run_id:'p',algorithm:'business-mart',population_entities:15,scope:'Bearing decision',limited:false,
  rows:[{area:'kpi',measure:'Alternatives evaluated',value:'4',unit:'count',status:'observed',formula:'count of option records'}],
  mart:{mart_id:'m',model_id:'x',model_name:'Bearing',model_version:'1.1.0',publication:'Prepared',consumption:'Filter by mart_id',tables:[],profile:{vertical:'Engineering decision intelligence',industry:'Industrial machinery',dimensions:[
   {role:'option',class_iri:'https://x/ceim/Document',oslc_resource_type:'http://open-services.net/ns/am#Resource'},
   {role:'evaluation',class_iri:'https://x/ceim/Test',oslc_resource_type:'http://open-services.net/ns/qm#TestResult'}]}}}});
 render(<SemanticAnalysisResult run={{run_id:'p',status:'completed',job_type:'semantic-business-mart'}}/>);
 expect(await screen.findByText('Alternatives evaluated')).toBeInTheDocument();
 expect(screen.getByText('QM · TestResult')).toBeInTheDocument();
 expect(screen.getByText('AM · Resource')).toBeInTheDocument();
});
