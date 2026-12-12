import { setCredentialProfile } from '../services/serviceAuth';
import React from 'react';
import { act } from 'react';
import { vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import DataImportPipeline from "../features/import/ImportWorkspace.js";
import { fileSha256 } from '../utils/fileDigest';
import { apiClient, API_METHODS, dataPipelineAPI } from '../services/apiClient';

const mockOntologyContextValue = {
  ontologies: [],
};

vi.mock('../config', () => ({
  API: {
    import: {
      upload: '/api/v1/import/upload',
      status: '/api/v1/import/{task_id}/status',
      preview: '/api/v1/import/{task_id}/preview',
      preCommit: '/api/v1/import/{task_id}/pre-commit',
      commit: '/api/v1/import/{task_id}/commit',
      cancel: '/api/v1/import/{task_id}/cancel',
      owlExport: '/api/v1/import/{task_id}/export',
    },
    workflow: {
      options: '/api/v1/workflow/options',
      execute: '/api/v1/workflow/execute',
      artifactFile: '/api/v1/workflow/{task_id}/artifact/{artifact_path}',
    },
    ontology: {
      registered: '/api/v1/ontology/registered',
      upload: '/api/v1/ontology/upload',
      merge: '/api/v1/ontology/merge',
    },
  },
  config: { semanticServiceUrls: {}, gatewayUrl: '' },
  buildSemanticServiceUrl: (service, path) => path,
  buildUrl: (value) => value,
  replaceParams: (endpoint, params = {}) => Object.keys(params).reduce((result, key) => result.replace(`{${key}}`, params[key]), endpoint),
}));

vi.mock('../contexts/OntologyContext', () => ({
  useOntologies: () => mockOntologyContextValue,
}));

const mockListRegistered = jest.fn();
const mockWorkflowOptions = jest.fn();
const mockOntologyUpload = jest.fn();
const flushAsyncEffects = () => new Promise((resolve) => setTimeout(resolve, 0));

const renderPipeline = async () => {
  let result;
  await act(async () => {
    result = render(<DataImportPipeline />);
    await flushAsyncEffects();
  });
  return result;
};

vi.mock('../services/apiClient', () => ({
  dataPipelineAPI: { getRun: vi.fn(), definitions: vi.fn() },
  API_METHODS: {
    ontology: {
      listRegistered: (...args) => mockListRegistered(...args),
      upload: (...args) => mockOntologyUpload(...args),
      merge: jest.fn(),
    },
    workflow: {
      getOptions: (...args) => mockWorkflowOptions(...args),
      execute: jest.fn(),
      artifactUrl: jest.fn(),
    },
    import: {
      exportOWL: jest.fn(),
    },
    document: { submitJob: jest.fn(), getJob: jest.fn() },
  },
  apiClient: {
    get: jest.fn(),
    post: jest.fn(),
  },
}));

const mockSchemaChange = () => {
  const taskId = 'schema-change-fixture';
  apiClient.post.mockClear();
  apiClient.post.mockImplementation(async url => {
    if (url === '/api/v1/import/changes') return {data:{task_id:taskId,request_number:'CR-2026-000002'}};
    if (url === '/api/v1/engineering-workflows') return {data:{task_id:taskId,status:'staged'}};
    if (url === `/api/v1/import/${taskId}/change/submit`) return {data:{task_id:taskId,change_request:{state:'submitted'}}};
    throw new Error(`Unexpected POST ${url}`);
  });
};

describe('DataImportPipeline workflow routing', () => {
  it('committing preview state keeps polling until completion and exposes the bridge artifact', async () => {
    localStorage.setItem('eif.import.jobs.v2',JSON.stringify({files:[{fileId:'source',createdAt:new Date().toISOString(),name:'requirements.xml',persisted:true,workflowId:'instance.import'}],
      pipelineStatus:{source:{taskId:'running',status:'ready_for_commit',stage:'load',committing:true,progress:83}},startedFiles:['source']}));
    let reads=0;
    apiClient.get.mockImplementation(url=>Promise.resolve({data:url.endsWith('/preview')?{row_count:22,columns:['name'],sample_rows:[]}:
      (++reads===1 ? {status:'ready_for_commit',committing:true,current_stage:'ingest',progress:83,stats:{row_count:22}} :
      {status:'completed',committing:false,current_stage:'ingest',progress:100,commit_phase:'complete',stats:{row_count:22},result:{nodes_created:22,relationships_created:39},artifact_manifest:{task_id:'running',artifacts:[{kind:'parsed_rows'}]}})}));
    await renderPipeline();
    await waitFor(()=>expect(reads).toBeGreaterThan(1),{timeout:5000});
    await waitFor(()=>expect(screen.getAllByText('39').length).toBeGreaterThan(0));
    expect(screen.queryByLabelText('Review or preparation activity')).not.toBeInTheDocument();
    expect(screen.queryByRole('button',{name:/Related activities/})).not.toBeInTheDocument();
    expect(screen.getByText('requirements.xml')).toBeInTheDocument();
  });

  it('task-scoped load review opens the exact centralized CR without typed approver', async () => {
    setCredentialProfile('INGESTION_WRITE_TOKEN','test-write-token');
    localStorage.setItem('eif.import.jobs.v2',JSON.stringify({files:[
      {fileId:'first',name:'requirements.xml',persisted:true,workflowId:'instance.import'},
      {fileId:'last',name:'bop.xml',persisted:true,workflowId:'instance.import'}],
      pipelineStatus:{first:{taskId:'task-first',status:'ready_for_commit',stage:'validate',progress:75},
                      last:{taskId:'task-last',status:'ready_for_commit',stage:'validate',progress:75}},startedFiles:['first','last']}));
    apiClient.get.mockImplementation(url=>Promise.resolve({data:
      url.endsWith('/pre-commit') ? {ready:true,checks:{task:{ok:true,rows:22},neo4j:{ok:true}}} :
      url.endsWith('/preview') ? {row_count:url.includes('task-first')?22:3136,columns:['name'],sample_rows:[{name:url.includes('task-first')?'SELECTED_REQUIREMENT':'OTHER_BOP'}]} :
      {task_id:url.includes('task-first')?'task-first':'task-last',status:'ready_for_commit',current_stage:'preview',progress:75,stats:{row_count:22}}}));
    await renderPipeline();
    expect(await screen.findByText(/2 parsed imports are waiting for your review/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole('button',{name:'Review graph load'})[0]);
    await screen.findByText('SELECTED_REQUIREMENT');
    expect(screen.queryByText('OTHER_BOP')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Import approver')).not.toBeInTheDocument();
    apiClient.post.mockResolvedValueOnce({data:{preview_id:'task-first',task_id:'task-first'}});
    await waitFor(()=>expect(screen.getByRole('button',{name:'Review load in Change Control'})).toBeEnabled());
    fireEvent.click(screen.getByRole('button',{name:'Review load in Change Control'}));
    await waitFor(()=>expect(apiClient.post).toHaveBeenCalledWith('/api/v1/import/task-first/change/submit',{},expect.objectContaining({headers:{Authorization:'Bearer test-write-token'}})));
    await waitFor(()=>expect(screen.getAllByText('Awaiting CR review').length).toBeGreaterThan(0));
    expect(window.location.hash).not.toContain('record=task-first');
    setCredentialProfile('INGESTION_WRITE_TOKEN','');
  });

  it('restored ontology source can be reattached without losing its saved metadata', async () => {
    localStorage.setItem('eif.import.jobs.v2', JSON.stringify({files:[{fileId:'restored', name:'schema.xsd', size:6, sourceDigest:await fileSha256(new File(['schema'],'schema.xsd')), persisted:true, workflowId:'ontology.create', ontologyName:'Saved ontology', fileType:'xsd', generationType:'owl', pendingMetadata:false}], pipelineStatus:{restored:{status:'pending',stage:'upload',progress:0}}, startedFiles:[]}));
    await renderPipeline();
    fireEvent.click(screen.getByRole('button',{name:'Create ontology',exact:true}));
    const input = await screen.findByLabelText('Re-attach source');
    fireEvent.change(input, {target:{files:[new File(['schema'], 'schema.xsd')]}});
    await waitFor(() => expect(screen.getByText('Source re-attached. Review details before starting.')).toBeInTheDocument());
    expect(screen.getByRole('button', {name:/^Start$/})).toBeEnabled();
    expect(mockOntologyUpload).not.toHaveBeenCalled();
  });

  it('unverified restored submissions cannot be reattached for a blind retry', async () => {
    localStorage.setItem('eif.import.jobs.v2', JSON.stringify({files:[{fileId:'uncertain',name:'schema.xsd',persisted:true,workflowId:'ontology.create'}],pipelineStatus:{uncertain:{status:'outcome_unknown',stage:'error',outcomeUnknown:true}},startedFiles:[]}));
    await renderPipeline();
    expect(screen.queryByLabelText('Re-attach source')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button',{name:/^Create ontology(?: Suggested)?$/}));
    expect(screen.queryByLabelText('Re-attach source')).not.toBeInTheDocument();
    expect(screen.getByText(/earlier submission has an unverified outcome/)).toBeInTheDocument();
  });
  let consoleErrorSpy;

  beforeAll(() => {
    consoleErrorSpy = jest.spyOn(console, 'error').mockImplementation((...args) => {
      const message = String(args[0] || '');
      if (message.includes('ReactDOMTestUtils.act` is deprecated')) {
        return;
      }
      // eslint-disable-next-line no-console
      console.warn(...args);
    });
  });

  afterAll(() => {
    consoleErrorSpy?.mockRestore();
  });

  beforeEach(() => {
    apiClient.get.mockReset().mockResolvedValue({ data: {} });
    apiClient.post.mockReset();
    mockListRegistered.mockResolvedValue({ data: { ontologies: [] } });
    mockWorkflowOptions.mockResolvedValue({ data: { workflows: [] } });
    mockOntologyUpload.mockReset();
    window.localStorage.clear();
  });

  it('clears only finished history belonging to the selected workflow', async()=>{
    localStorage.setItem('eif.import.jobs.v2',JSON.stringify({files:[{fileId:'failed-instance',name:'failed.csv',persisted:true,workflowId:'instance.import'},{fileId:'vocabulary',name:'vocabulary.xsd',persisted:true,workflowId:'ontology.create'}],pipelineStatus:{'failed-instance':{status:'failed',stage:'error'},vocabulary:{status:'completed',stage:'verify',registered:true,taskId:'registered-vocabulary'}},startedFiles:[]}));
    await renderPipeline();
    expect(screen.getByText('failed.csv')).toBeInTheDocument();
    expect(screen.queryByText('vocabulary.xsd')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button',{name:'Clear finished/failed history'}));
    await waitFor(()=>expect(screen.queryByText('failed.csv')).not.toBeInTheDocument());
    fireEvent.click(screen.getByRole('button',{name:'Create ontology',exact:true}));
    expect(screen.getByText('vocabulary.xsd')).toBeInTheDocument();
  });

  it('shows three import families and keeps ArchiMate as a source adapter', async () => {
    await renderPipeline();
    expect(screen.getByRole('button', {name:/Import instance graph/})).toHaveAttribute('aria-pressed','true');
    expect(screen.getByRole('button', {name:/Create ontology/})).toBeInTheDocument();
    expect(screen.getByRole('button', {name:/Document processing workflow/})).toBeInTheDocument();
    expect(screen.queryByRole('button', {name:/Import ArchiMate/})).not.toBeInTheDocument();
    expect(screen.queryByRole('button', {name:/Instance-to-Ontology Bridge|Link instances to ontology/})).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Source format'),{target:{value:'architecture.archimate'}});
    expect(screen.getByRole('button', {name:/Import instance graph/})).toHaveAttribute('aria-pressed','true');
    const input=document.querySelector('input[type="file"]');
    fireEvent.change(input,{target:{files:[new File(['<model/>'],'process.xml',{type:'application/xml'})]}});
    await screen.findByText('process.xml');
    expect(screen.getByLabelText('Source format')).toHaveValue('architecture.archimate');
    expect(apiClient.post).not.toHaveBeenCalled();
  });

  it('automatically selects the ArchiMate adapter without adding another family', async () => {
    await renderPipeline();
    fireEvent.change(document.querySelector('input[type="file"]'),{target:{files:[new File(['<model/>'],'process.archimate')]}});
    await screen.findByText('process.archimate');
    expect(screen.getByLabelText('Source format')).toHaveValue('architecture.archimate');
    expect(screen.getByRole('button', {name:/Import instance graph/})).toHaveAttribute('aria-pressed','true');
  });

  it('auto-routes XSD files from instance import into ontology registration and shows the filename', async () => {
    await renderPipeline();

    const input = document.querySelector('input[type="file"]');
    const file = new File(['schema'], 'bom.xsd', { type: 'application/xml' });

    await act(async () => {
      fireEvent.change(input, { target: { files: [file] } });
      await flushAsyncEffects();
    });

    await waitFor(() => {
      expect(screen.getByText(/Ontology Metadata/i)).toBeInTheDocument();
    });

    expect(screen.queryByText(/Import instance graph only accepts source data files/i)).not.toBeInTheDocument();
    expect(screen.getAllByText('bom.xsd').length).toBeGreaterThan(0);
  });

  it('auto-routes CSV files from ontology workflow back into instance import and shows the filename', async () => {
    await renderPipeline();

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /Create ontology/i }));
    });

    const input = document.querySelector('input[type="file"]');
    const file = new File(['a,b\n1,2'], 'parts.csv', { type: 'text/csv' });

    await act(async () => {
      fireEvent.change(input, { target: { files: [file] } });
      await flushAsyncEffects();
    });

    await waitFor(() => {
      expect(screen.getAllByText('parts.csv').length).toBeGreaterThan(0);
    });

    expect(screen.queryByText(/Create ontology only accepts ontology or schema sources/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Ontology Metadata/i)).not.toBeInTheDocument();
  });

  it('saves ontology details, closes the popup, and waits for Start before uploading', async () => {
    mockSchemaChange();

    await renderPipeline();
    // This case intentionally tests source-only SHACL registration.
    fireEvent.click(screen.getByRole('button', {name:/Create ontology/}));

    const input = document.querySelector('input[type="file"]');
    const file = new File(['<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="https://example.org/bom"/>'], 'bom.xsd', { type: 'application/xml' });

    await act(async () => {
      fireEvent.change(input, { target: { files: [file] } });
      await flushAsyncEffects();
    });

    await waitFor(() => {
      expect(screen.getByText(/Ontology Metadata/i)).toBeInTheDocument();
    });

    await act(async () => {
      fireEvent.change(screen.getByPlaceholderText(/e.g., Product Model/i), { target: { value: 'BOM Ontology' } });
      expect(screen.getByLabelText(/Namespace Prefix/)).not.toBeRequired();
      fireEvent.change(screen.getByRole('combobox'), { target: { value: 'shacl' } });
      fireEvent.click(screen.getByRole('button', { name: /Upload and Parse/i }));
      await flushAsyncEffects();
    });

    await waitFor(() => {
      expect(screen.queryByText(/Ontology Metadata/i)).not.toBeInTheDocument();
    });

    expect(mockOntologyUpload).not.toHaveBeenCalled();
    expect(screen.getByText(/Metadata saved for 'BOM Ontology'. Click Start to register ontology./i)).toBeInTheDocument();

    setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: /^Start$/i }));
      await flushAsyncEffects();
    });

    await screen.findAllByText('Awaiting CR review');
    const form = apiClient.post.mock.calls[1][1];
    expect(form.get('ontology_name')).toBe('BOM Ontology');
    expect(form.get('prefix')).toBe('bom');
    expect(form.get('generation_type')).toBe('shacl');
    expect(mockOntologyUpload).not.toHaveBeenCalled();
  });

  it('sends multiple companion schemas through the engineering workflow in selected order', async () => {
    await renderPipeline();
    fireEvent.click(screen.getByRole('button', {name:/Create ontology/}));
    apiClient.post.mockClear();
    mockSchemaChange();
    await act(async () => {
      fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [new File(['root'], 'bom.xsd')] } });
      await flushAsyncEffects();
    });
    fireEvent.change(await screen.findByPlaceholderText(/e.g., Product Model/i), { target: { value: 'BOM bundle' } });
    expect(screen.getByLabelText(/Namespace Prefix/)).not.toBeRequired();
    fireEvent.change(document.getElementById('ontology-generation-select'), { target: { value: 'owl' } });
    fireEvent.click(screen.getByRole('button', { name: /Upload and Parse/i }));
    fireEvent.click(screen.getByRole('button', {name:'Resolve XSD dependencies'}));
    fireEvent.change(screen.getByLabelText('Companion XSD files'), { target: { files: [
      new File(['common'], 'common.xsd'), new File(['part'], 'part.xsd'),
    ] } });
    fireEvent.change(screen.getByLabelText(/Companion relative paths/), { target: { value: 'common.xsd\ntypes/part.xsd' } });
    setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
    const start = screen.getByRole('button', { name: /^Start$/i });
    fireEvent.click(start);
    fireEvent.click(start);
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(3));
    const [url, form] = apiClient.post.mock.calls[1];
    expect(url).toBe('/api/v1/engineering-workflows');
    expect(form.getAll('dependencies').map(file => file.name)).toEqual(['common.xsd', 'part.xsd']);
    expect(JSON.parse(form.get('dependency_paths'))).toEqual(['common.xsd', 'types/part.xsd']);
    expect(form.has('publish')).toBe(false);
  });

  it('combines multiple XSD selections into one metadata prompt and registration', async () => {
    await renderPipeline();
    fireEvent.click(screen.getByRole('button', {name:/Create ontology/}));
    const xml = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:test"/>';
    const selected = ['bom.xsd', 'assembly.xsd'].map(name => {
      const file = new File([xml], name);
      file.text = async () => xml;
      return file;
    });
    await act(async () => {
      fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: selected } });
      await flushAsyncEffects();
    });
    expect(await screen.findByText('uploaded-schema-set.xsd')).toBeInTheDocument();
    expect(await screen.findByText('2 XSD sources · one ontology')).toBeInTheDocument();
    const runAll = screen.queryByRole('button', {name:'Run all'});
    if (runAll) expect(runAll).toBeDisabled();
    fireEvent.change(await screen.findByPlaceholderText(/e.g., Product Model/i), { target: { value: 'Combined Ontology' } });
    expect(screen.getByLabelText(/Namespace Prefix/)).not.toBeRequired();
    fireEvent.change(document.getElementById('ontology-generation-select'), { target: { value: 'owl' } });
    fireEvent.click(screen.getByRole('button', { name: /Upload and Parse/i }));
    apiClient.post.mockClear();
    mockSchemaChange();
    setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
    fireEvent.click(screen.getByRole('button', { name: /^Start$/i }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(3));
    const form = apiClient.post.mock.calls[1][1];
    expect(form.get('ontology_name')).toBe('Combined Ontology');
    expect(form.getAll('dependencies').map(file => file.name)).toEqual(['assembly.xsd', 'bom.xsd']);
    expect(screen.getByRole('region', { name: 'Import job history' })).toHaveStyle({ overflowX: 'auto' });
    expect(screen.getByText('Processing details')).toBeInTheDocument();
    await screen.findAllByText('Awaiting CR review');
    expect(screen.queryByText('Graph publication')).not.toBeInTheDocument();
    expect(screen.getByRole('button', {name:'Run all'})).toBeDisabled();

  });

  it('register-only RDF uses the retained draft workflow without requesting graph publication', async () => {
    await renderPipeline();
    fireEvent.click(screen.getByRole('button', {name:/Create ontology/}));
    apiClient.post.mockClear();
    mockSchemaChange();
    await act(async () => {
      fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [new File(['<urn:a> <urn:b> <urn:c> .'], 'evidence.ttl')] } });
      await flushAsyncEffects();
    });
    fireEvent.change(await screen.findByPlaceholderText(/e.g., Product Model/i), { target: { value: 'RDF evidence' } });
    fireEvent.change(screen.getByLabelText(/Namespace Prefix/), { target: { value: 'evidence' } });
    fireEvent.click(screen.getByRole('button', { name: /Upload and Parse/i }));
    setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
    fireEvent.click(screen.getByRole('button', { name: /^Start$/i }));
    await waitFor(() => expect(apiClient.post).toHaveBeenCalledTimes(3));
    const [url, form] = apiClient.post.mock.calls[1];
    expect(url).toBe('/api/v1/engineering-workflows');
    expect(form.has('publish')).toBe(false);
    await screen.findAllByText('Awaiting CR review');
  });
  it('stages and submits documents for inline review without starting a processing job', async () => {
    await renderPipeline();
    const taskId = 'document-change';
    apiClient.post.mockClear();
    apiClient.post.mockImplementation(async url => {
      if (url === '/api/v1/import/changes') return {data:{task_id:taskId}};
      if (url === '/api/v1/documents/jobs') return {data:{task_id:taskId,status:'staged'}};
      if (url === `/api/v1/import/${taskId}/change/submit`) return {data:{task_id:taskId,change_request:{state:'submitted'}}};
      throw new Error(`Unexpected POST ${url}`);
    });
    fireEvent.change(document.querySelector('input[type="file"]'), {target:{files:[new File(['text'],'evidence.txt')]}});
    setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
    fireEvent.click(await screen.findByRole('button', {name:/^Start$/i}));
    await screen.findByRole('heading', {name:'Review document processing'});
    expect(apiClient.post.mock.calls[1][1].get('change_id')).toBe(taskId);
    expect(API_METHODS.document.submitJob).not.toHaveBeenCalled();
  });

  it.each(['same tab', 'another tab'])('cleanup from %s invalidates bulk schema reads that finish later', async location => {
    await renderPipeline();
    const xml = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>';
    let finish;
    const first = new File([xml], 'first.xsd');
    first.text = () => new Promise(resolve => {finish = resolve;});
    const second = new File([xml], 'second.xsd');
    second.text = async () => xml;
    fireEvent.change(document.querySelector('input[type="file"]'), {target:{files:[first,second]}});
    await waitFor(() => expect(finish).toBeDefined());
    await act(async () => {
      window.dispatchEvent(location === 'same tab' ? new Event('dt-schema-cleaned') : new StorageEvent('storage', { key: 'eif.import.jobs.v2', newValue: null }));
      finish(xml);
      await flushAsyncEffects();
    });
    expect(screen.queryByText('uploaded-schema-set.xsd')).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/e.g., Product Model/i)).not.toBeInTheDocument();
  });

});

 test('ontology upload limits reject oversized sources before reading them', async () => {
   apiClient.get.mockResolvedValue({data:{max_file_bytes:10,max_schema_set_bytes:10}});
   mockListRegistered.mockResolvedValue({data:{ontologies:[]}});
   mockWorkflowOptions.mockResolvedValue({data:{workflows:[]}});
   await renderPipeline();
   const source = new File(['more than ten bytes'], 'source.ttl');
   fireEvent.change(document.querySelector('input[type="file"]'), {target:{files:[source]}});
   expect(await screen.findByText(/Ontology file exceeds 10 bytes/)).toBeInTheDocument();
   expect(mockOntologyUpload).not.toHaveBeenCalled();
 });

 test('EXPRESS Add Files reaches governed ontology publication', async () => {
   window.localStorage.clear();
   mockListRegistered.mockResolvedValue({data:{ontologies:[]}});
   mockWorkflowOptions.mockResolvedValue({data:{workflows:[]}});
   apiClient.get.mockResolvedValue({data:{max_file_bytes:26214400,max_schema_set_bytes:26214400}});
   mockSchemaChange();
   await renderPipeline();
   fireEvent.change(document.querySelector('input[type="file"]'), {target:{files:[new File(['SCHEMA demo; END_SCHEMA;'], 'demo.exp')]}});
   await screen.findByText('Ontology Metadata');
   fireEvent.change(screen.getByPlaceholderText(/e.g., Product Model/), {target:{value:'EXPRESS Demo'}});
   fireEvent.click(screen.getByRole('button',{name:/Upload and Parse/i}));
   setCredentialProfile('INGESTION_WRITE_TOKEN','fixture-write');
   fireEvent.click(await screen.findByRole('button',{name:/^Start$/i}));
   await waitFor(()=>expect(apiClient.post).toHaveBeenCalledWith('/api/v1/engineering-workflows',expect.any(FormData),expect.any(Object)));
   expect(apiClient.post.mock.calls[1][1].get('change_id')).toBe('schema-change-fixture');
   setCredentialProfile('INGESTION_WRITE_TOKEN','');
 });


test('restored errors count as attention and instance jobs stay off ontology stages', async () => {
  localStorage.setItem('eif.import.jobs.v2', JSON.stringify({
    files: [
      {fileId:'failed-schema',name:'failed.xsd',workflowId:'ontology.create',persisted:true},
      {fileId:'instance',name:'instance.xml',workflowId:'instance.import',persisted:true},
    ],
    pipelineStatus: {
      'failed-schema':{status:'failed',stage:'error',error:'Conversion limit exceeded',progress:0},
      instance:{status:'ready_for_commit',stage:'validate',progress:75},
    }, startedFiles:[],
  }));
  mockListRegistered.mockResolvedValue({data:{ontologies:[]}});
  mockWorkflowOptions.mockResolvedValue({data:{workflows:[]}});
  apiClient.get.mockResolvedValue({data:{}});
  await renderPipeline();
  expect(screen.getByText('Needs attention').parentElement).toHaveTextContent('1');
  fireEvent.click(screen.getByRole('button',{name:/^Create ontology/}));
  expect(screen.getByRole('group',{name:'Generate ontology preview: 0 files'})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:'Import instance graph',exact:true}));
  expect(screen.getByRole('group',{name:'Review load: 1 files'})).toBeInTheDocument();
});

test('retained STEP validation does not claim graph loading completed', async () => {
  localStorage.setItem('eif.import.jobs.v2', JSON.stringify({
    files:[{fileId:'step-review',name:'Assembly.stp',workflowId:'instance.import',persisted:true}],
    pipelineStatus:{'step-review':{governedImport:true,status:'completed',backendStage:'completed',stage:'complete',progress:100,committed:false}},
    startedFiles:[],
  }));
  mockListRegistered.mockResolvedValue({data:{ontologies:[]}});
  mockWorkflowOptions.mockResolvedValue({data:{workflows:[]}});
  apiClient.get.mockResolvedValue({data:{}});
  await renderPipeline();
  expect(screen.getByText('Validated — awaiting publication')).toBeInTheDocument();
  expect(screen.getByText('Publication pending')).toBeInTheDocument();
});

test('STEP Start stages and submits the same CR without dispatch', async () => {
  window.localStorage.clear();
  window.location.hash = '#/import';
  mockListRegistered.mockResolvedValue({ data: { ontologies: [] } });
  mockWorkflowOptions.mockResolvedValue({ data: { workflows: [] } });
  apiClient.get.mockResolvedValue({ data: {} });
  apiClient.post.mockReset();
  dataPipelineAPI.definitions.mockResolvedValue({ data: { definitions: [{
    job_id: 'semantic-source-validation', version: '1.0.0', job_type: 'validate-semantic-batch',
    lifecycle_state: 'approved', enabled: true, allowed_standards: ['ap242'],
  }] } });
  const taskId = 'fb7a2fff-1ca4-4079-86f9-4318e6e352e2';
  const endpoints = [
    '/api/v1/import/changes',
    `/api/v1/import/changes/${taskId}/governed-source`,
    `/api/v1/import/${taskId}/change/submit`,
  ];
  apiClient.post.mockImplementation(async endpoint => {
    if (endpoint === endpoints[0]) return { data: { task_id: taskId, request_number: 'CR-2026-000001' } };
    if (endpoint === endpoints[1]) return { data: { task_id: taskId, request_number: 'CR-2026-000001', status: 'staged' } };
    if (endpoint === endpoints[2]) return { data: { task_id: taskId, change_request: { state: 'submitted' } } };
    throw new Error(`Unexpected POST ${endpoint}`);
  });
  setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
  try {
    await renderPipeline();
    const file = new File(['ISO-10303-21;'], 'assembly.step');
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [file] } });
    fireEvent.click(await screen.findByRole('button', { name: /^Start$/i }));
    await waitFor(() => expect(screen.getAllByText('Awaiting CR review').length).toBeGreaterThan(0));
    expect(window.location.hash).toBe('#/import');
    expect(apiClient.post.mock.calls.map(([url]) => url)).toEqual(endpoints);
    expect(apiClient.post.mock.calls[1][1].get('profile')).toBe('ap242-step-mbd');
  } finally {
    setCredentialProfile('INGESTION_WRITE_TOKEN', '');
    window.location.hash = '#/import';
  }
});

test.each([['records', 'detect'], ['auto', null]])('source format %s sends source mapping %s', async (format, expected) => {
  window.localStorage.clear();
  window.location.hash = '#/import';
  mockListRegistered.mockResolvedValue({ data: { ontologies: [] } });
  mockWorkflowOptions.mockResolvedValue({ data: { workflows: [] } });
  apiClient.get.mockResolvedValue({ data: {} });
  apiClient.post.mockReset();
  apiClient.post.mockImplementation(async url => ({ data: { task_id: 'mapped-change', request_number: 'CR-2026-000003', url } }));
  setCredentialProfile('INGESTION_WRITE_TOKEN', 'fixture-write');
  try {
    await renderPipeline();
    fireEvent.change(screen.getByLabelText('Source format'), { target: { value: format } });
    fireEvent.change(document.querySelector('input[type="file"]'), { target: { files: [new File(['[{"id":"1"}]'], 'cases.json')] } });
    fireEvent.click(await screen.findByRole('button', { name: /^Start$/i }));
    await waitFor(() => expect(apiClient.post.mock.calls.some(([url]) => url === '/api/v1/import/upload')).toBe(true));
    const upload = apiClient.post.mock.calls.find(([url]) => url === '/api/v1/import/upload');
    expect(upload[1].get('source_mapping')).toBe(expected);
  } finally {
    setCredentialProfile('INGESTION_WRITE_TOKEN', '');
  }
});
