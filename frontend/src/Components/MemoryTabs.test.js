import React from 'react';
import {vi} from 'vitest';
import {render,screen,fireEvent} from '@testing-library/react';
const mocks=vi.hoisted(()=>({api:vi.fn(),agentic:vi.fn()}));
vi.mock('../services/apiClient',()=>({apiClient:{get:mocks.api}}));
vi.mock('../services/agenticApi',()=>({agenticClient:{get:mocks.agentic}}));
vi.mock('./MemoryInsights',()=>({default:()=> <p>Learned from quality records</p>}));
import DecisionMemory from './DecisionMemory';
import ShortTermMemory from './ShortTermMemory';
import LongTermMemory from './LongTermMemory';
beforeEach(()=>vi.clearAllMocks());

test('decision memory lists decisions with review and delivery state and filters by state',async()=>{
 mocks.api.mockResolvedValue({data:{coverage:[{status:'ok'}],records:[
  {record_key:'windchill:CR-1',identifier:'CR-1',source_kind:'windchill',title:'Bearing fit change',category:'change_request',review_state:'approved',execution_state:'executed'},
  {record_key:'windchill:CR-2',identifier:'CR-2',source_kind:'windchill',title:'Seal change',category:'change_request',review_state:'evidence_only',execution_state:'not_started'}]}});
 render(<DecisionMemory/>);
 expect(await screen.findByRole('link',{name:'Bearing fit change'})).toHaveAttribute('href','#/change-control?source=windchill&record=CR-1');
 expect(mocks.api.mock.calls[0][1].params).toMatchObject({source:'all',limit:50});
 fireEvent.click(screen.getByRole('button',{name:'Evidence only (1)'}));
 expect(screen.queryByText('Bearing fit change')).toBeNull();expect(screen.getByText('Seal change')).toBeVisible();
});

test('decision memory says so when Change Control cannot be read',async()=>{
 mocks.api.mockRejectedValue(new Error('Change Control is down'));
 render(<DecisionMemory/>);
 expect(await screen.findByRole('alert')).toHaveTextContent('Change Control is down');
});

test('short-term memory shows recent questions and opens an answer',async()=>{
 mocks.agentic.mockResolvedValue({data:{notice:'Short-term memory: what you asked in the last 24 hours.',records:[{job_id:'j1',user_request:'Which bearing slips?',response:'BRG-6206',answerable:true,finished_at:'2026-12-16T10:00:00+00:00'}]}});
 render(<ShortTermMemory/>);
 expect(mocks.agentic.mock.calls[0][0]).toContain('/api/v1/memory/short-term');
 fireEvent.click(await screen.findByRole('button',{name:/Which bearing slips\?/}));
 expect(screen.getByText('BRG-6206')).toBeVisible();
 expect(screen.getByText(/last 24 hours/)).toBeVisible();
});

test('long-term memory shows learned results and approved mappings, and explains when memory is off',async()=>{
 mocks.agentic.mockResolvedValueOnce({data:{status:'available',total:1,facts:[{source:'PartNo',target:'Part number',ontology_id:'ap242',updated_at:'2026-12-01T00:00:00Z'}]}});
 const page=render(<LongTermMemory/>);
 expect(screen.getByText('Learned from quality records')).toBeVisible();
 expect(await screen.findByText('PartNo')).toBeVisible();expect(screen.getByText('1 approved mapping.')).toBeVisible();
 page.unmount();
 mocks.agentic.mockResolvedValueOnce({data:{enabled:false,status:'disabled',total:0,facts:[]}});
 render(<LongTermMemory/>);
 expect(await screen.findByText(/AGENT_MEMORY_ENABLED=false/)).toBeVisible();
});
