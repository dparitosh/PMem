import React from 'react';
import {render,screen,waitFor} from '@testing-library/react';
import {vi} from 'vitest';
import MemoryRecords from './MemoryRecords';
import {agenticClient} from '../services/agenticApi';
vi.mock('../services/agenticApi',()=>({agenticClient:{get:vi.fn()}}));
vi.mock('../config',()=>({buildSemanticServiceUrl:(service,path)=>path}));
beforeEach(()=>{vi.clearAllMocks();window.history.replaceState(null,'','#/reports?view=memory&job_id=old-turn&ontology_id=parts');});
test('opens the exact retained answer using authorized server-side identity and scope',async()=>{
 agenticClient.get.mockResolvedValue({data:{limit:25,records:[{job_id:'old-turn',user_request:'Bearing tolerance?',response:'Recorded tolerance: 0.01 mm',graph_context:{ontology:'parts'}}]}});
 render(<MemoryRecords/>);
 await screen.findByRole('heading',{name:'Bearing tolerance?',exact:true});
 expect(agenticClient.get).toHaveBeenCalledWith(expect.any(String),expect.objectContaining({params:{job_id:'old-turn',ontology_id:'parts'}}));
 expect(screen.getByText('See the answer').closest('details')).toHaveAttribute('open');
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
 expect(await screen.findByText(/asked 2 times/)).toBeVisible();
 expect(screen.getAllByRole('heading',{level:3}).map(item=>item.textContent)).toEqual(['Status of change 1?','What is X?']);
 expect(screen.getByText('Earlier answers (1)')).toBeVisible();
 expect(screen.getByText(/No answer found/)).toBeVisible();
 expect(screen.getByText('Change 1')).toBeInTheDocument();
});
