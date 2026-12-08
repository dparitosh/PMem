import React from 'react';
import { vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import RestSourcesPanel from './RestSourcesPanel';
import { dataPipelineAPI as api } from '../services/apiClient';
vi.mock('../services/apiClient',()=>({dataPipelineAPI:{restSources:vi.fn(),definitions:vi.fn(),registerRestSource:vi.fn(),previewRestSource:vi.fn(),createDefinition:vi.fn(),runDefinition:vi.fn(),restSubmission:vi.fn(),getRun:vi.fn()}}));
vi.mock('../services/serviceAuth',()=>({getCredentialProfile:()=> 'session-token'}));

const HINT_NO_API = 'Select a registered API to fetch its records.';
const HINT_NO_JOB = 'Select an approved acquisition job.';

beforeEach(()=>{
  localStorage.clear();
  vi.clearAllMocks();
  api.restSources.mockResolvedValue({data:{sources:[{source_id:'parts-api',name:'PLM parts',endpoint:'https://plm.example.com/parts'}]}});
  api.definitions.mockResolvedValue({data:{definitions:[{job_id:'fetch',version:'1.0.0',name:'Fetch parts',job_type:'rest-source-ingest',lifecycle_state:'approved',enabled:true}]}});
});

async function loaded() {
  render(<RestSourcesPanel/>);
  await screen.findByRole('button',{name:'Select PLM parts'});
  await waitFor(()=>expect(screen.getByText('Refresh sources and jobs')).not.toBeDisabled());
}

test('fetch is explained when no API is selected', async()=>{
  await loaded();
  expect(screen.getByText(HINT_NO_API)).toBeVisible();
  expect(screen.getByRole('button',{name:'Fetch records with worker'})).toBeDisabled();
});

test('fetch is explained when no approved job is chosen', async()=>{
  await loaded();
  fireEvent.click(screen.getByRole('button',{name:'Select PLM parts'}));
  expect(screen.getByText(HINT_NO_JOB)).toBeVisible();
  expect(screen.queryByText(HINT_NO_API)).toBeNull();
});

test('a source that is not reachable from this host says why fetch is unavailable', async()=>{
  api.restSources.mockResolvedValue({data:{sources:[{source_id:'pending-api',name:'Pending API',endpoint:'https://api.example.com/parts',connection_ready:false}]}});
  render(<RestSourcesPanel/>);
  fireEvent.click(await screen.findByRole('button',{name:'Select Pending API'}));
  expect(screen.getByText('Ask the administrator to allow this endpoint host before fetching.')).toBeVisible();
});

test('a failed load that needs credentials links to Admin API access', async()=>{
  api.restSources.mockRejectedValue(Object.assign(new Error('Required API key is missing'),{response:{status:401,data:{detail:'Required API key is missing'}}}));
  render(<RestSourcesPanel/>);
  const link = await screen.findByRole('link',{name:'Connect access in Admin → API access'});
  expect(link).toHaveAttribute('href','#/admin');
});

test('a failed load unrelated to credentials has no access link', async()=>{
  api.restSources.mockRejectedValue(Object.assign(new Error('boom'),{response:{status:500,data:{detail:'Source catalog unavailable'}}}));
  render(<RestSourcesPanel/>);
  await screen.findByRole('alert');
  expect(screen.queryByRole('link',{name:'Connect access in Admin → API access'})).toBeNull();
});
