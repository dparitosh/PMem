import React from 'react';
import {fireEvent,render,screen} from '@testing-library/react';
import {vi} from 'vitest';
import MemoryRecords from './MemoryRecords';
import {agenticClient} from '../services/agenticApi';
vi.mock('../services/agenticApi',()=>({agenticClient:{get:vi.fn()}}));
vi.mock('../config',()=>({buildSemanticServiceUrl:(service,path)=>path}));
beforeEach(()=>{vi.clearAllMocks();window.history.replaceState(null,'','#/reports?view=memory&job_id=old-turn&ontology_id=parts');});
test('opens the exact retained answer using authorized server-side identity and scope',async()=>{
 agenticClient.get.mockResolvedValue({data:{limit:25,records:[{job_id:'old-turn',user_request:'Bearing tolerance?',response:'Recorded tolerance: 0.01 mm',graph_context:{ontology:'parts'}}]}});
 render(<MemoryRecords/>);
 expect(await screen.findByRole('button',{name:/Bearing tolerance\?/})).toHaveAttribute('aria-expanded','true');
 expect(agenticClient.get).toHaveBeenCalledWith(expect.any(String),expect.objectContaining({params:{job_id:'old-turn',ontology_id:'parts'}}));
 expect(screen.getByRole('region',{name:'Past questions'})).toHaveTextContent(/Recorded tolerance.*0\.01 mm/);
 expect(screen.getByText('parts')).toBeVisible();
});
test('missing selected identity is explained without substituting another conversation',async()=>{
 agenticClient.get.mockResolvedValue({data:{limit:25,records:[]}});render(<MemoryRecords/>);
 expect(await screen.findByText(/saved question is not available to you/)).toBeVisible();
});


test('repeated questions are one entry with the latest answer first',async()=>{
 window.history.replaceState(null,'','#/reports?view=memory');
 agenticClient.get.mockResolvedValue({data:{limit:25,records:[{job_id:'b',user_request:'Status of change 1?',response:'Closed',graph_context:{}},{job_id:'a',user_request:'status of change 1',response:'Open',graph_context:{},retrieval:{grounding:{resolved_identity:{label:'Change 1'}}}},{job_id:'c',user_request:'What is X?',response:'Nothing',answerable:false,graph_context:{}}]}});
 render(<MemoryRecords/>);
 fireEvent.click(await screen.findByRole('button',{name:/Status of change 1/}));
 expect(screen.getAllByRole('button',{expanded:false}).map(item=>item.textContent)).toEqual(['▸ What is X?']);
 expect(screen.getByRole('cell',{name:'2'})).toBeVisible();
 expect(screen.getByText('Closed')).toBeVisible();
 expect(screen.getByText('Earlier answers (1)')).toBeVisible();
 expect(screen.getByText('No answer found')).toBeVisible();
 expect(screen.getByText('Change 1')).toBeInTheDocument();
});
