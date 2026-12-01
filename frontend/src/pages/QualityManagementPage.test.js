import React from 'react';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {describe, expect, it, test, vi} from 'vitest';
import {apiClient, dataPipelineAPI} from '../services/apiClient';
import QualityManagementPage, {decisionProjection, issueRecords, suppliedRecords} from './QualityManagementPage';

vi.mock('../services/apiClient', () => ({apiClient: {get: vi.fn(), post: vi.fn()}, dataPipelineAPI: {definitions: vi.fn()}}));
vi.mock('../services/serviceAuth', () => ({getCredentialProfile: vi.fn(() => 'test-intake-token')}));
vi.mock('../utils/submissionId', () => ({createSubmissionId: () => 'test-event-id'}));

it('retains an issue through the authorized event source and refreshes the register', async () => {
 const issue = {issue_id: 'QMS-42', tracking_id: 'plm-42', provider_id: 'quality-source',
  affected_item: 'PART-42', revision: 'B', configuration: 'urn:cfg:42'};
 let retained = false;
 apiClient.get.mockImplementation(async url => url.endsWith('/sources')
  ? {data: {sources: [
   {source_id: 'quality-source', name: 'Quality provider', enabled: true, lifecycle_state: 'approved', allowed_standards: ['oslc-qm']},
   {source_id: 'draft-source', name: 'Draft provider', enabled: true, lifecycle_state: 'draft', allowed_standards: ['oslc-qm']},
  ]}}
  : {data: {issues: retained ? [issue] : [], has_more: false}});
 apiClient.post.mockImplementation(async () => {
  retained = true;
  return {data: {tracking_id: 'plm-42', source_id: 'quality-source'}};
 });
 render(<QualityManagementPage/>);
 fireEvent.click(await screen.findByRole('button', {name: 'Create issue'}));
 expect(await screen.findByRole('option', {name:'Quality provider'})).toBeVisible();
 expect(screen.queryByRole('option', {name:'Draft provider'})).toBeNull();
 fireEvent.change(screen.getByLabelText('Event source'), {target: {value: 'quality-source'}});
 for (const [label, value] of Object.entries({
  'Issue ID': 'QMS-42', 'Affected item': 'PART-42', Revision: 'B', Problem: 'Inspect the bearing fit',
  'Configuration URI': 'urn:cfg:42',
 })) fireEvent.change(screen.getByLabelText(label), {target: {value}});
 fireEvent.click(screen.getByRole('button', {name: 'Retain issue'}));
 expect(await screen.findByText('QMS-42')).toBeVisible();
 expect(screen.getByText('Awaiting verified event processing')).toBeVisible();
 expect(apiClient.post).toHaveBeenCalledTimes(1);
 expect(apiClient.post).toHaveBeenCalledWith(expect.stringContaining('/plm/sources/quality-source/events'),
  expect.objectContaining({event_id:'test-event-id', issue_id:'QMS-42', object_id:'PART-42', revision:'B',
   configuration_context:'urn:cfg:42', decision_type:'permanent_correction', standard:'oslc-qm'}),
  {headers: {Authorization: 'Bearer test-intake-token'}});
});

it('prepares the exact retained issue with its approved workflow and opens the returned CR', async () => {
 apiClient.get.mockResolvedValue({data:{issues:[{issue_id:'QI-7', tracking_id:'plm-7', provider_id:'quality-source',
  standard:'oslc-qm', affected_item:'PART-7', revision:'B'}]}});
 dataPipelineAPI.definitions.mockResolvedValue({data:{definitions:[{job_id:'semantic-source-validation',
  version:'1.0.0', job_type:'validate-semantic-batch', enabled:true, lifecycle_state:'approved', allowed_standards:['oslc-qm']}]}});
 apiClient.post.mockResolvedValue({data:{tracking_id:'plm-7', processing_change_id:'cr-7'}});
 window.history.replaceState(null, '', '#/quality-management');
 render(<QualityManagementPage/>);
 fireEvent.click(await screen.findByRole('button', {name:'Prepare change request'}));
 await waitFor(() => expect(window.location.hash).toBe('#/change-control?view=requests&record_source=event_changes&record=cr-7'));
 expect(apiClient.post).toHaveBeenLastCalledWith(expect.stringContaining('/plm/sources/quality-source/events/plm-7/prepare'),
  {job_id:'semantic-source-validation',version:'1.0.0'}, {headers:{Authorization:'Bearer test-intake-token'}});
});

describe('issueRecords', () => {
 const values = {issue_id: 'QI-1', object_id: 'IM-1500', revision: 'B', decision_question: 'Bearing runs hot'};
 test('QIF issue carries the affected part, the nonconforming result and their link', () => {
  const records = issueRecords('qif', values);
  expect(records.entities.map(row => row.source_type)).toEqual(['Part', 'MeasurementResults']);
  expect(records.entities[1]).toMatchObject({source_id: 'QI-1', attributes: {status: 'nonconforming'}});
  expect(records.relationships).toEqual([{source_type: 'MeasurementResults', source_id: 'IM-1500', target_id: 'QI-1'}]);
 });
 test('unsupported standards keep only the description', () => {
  expect(issueRecords('reqif', values)).toEqual({description: 'Bearing runs hot'});
 });
});

describe('decisionProjection', () => {
 const read = values => key => values[key] || '';
 test('is omitted without Turtle', () => {
  expect(decisionProjection(read({projection_case_iri: 'urn:c'}))).toBeNull();
 });
 test('carries the case, proposed option and Turtle', () => {
  expect(decisionProjection(read({projection_case_iri: 'urn:c', projection_option_iri: 'urn:o', projection_turtle: 'x'})))
   .toEqual({case_iri: 'urn:c', option_iri: 'urn:o', turtle: 'x'});
 });
});

describe('suppliedRecords', () => {
 it('accepts records in a registered mapping-pack vocabulary for any source format', () => {
  const value = JSON.stringify({entities: [{source_type: 'ResolvedConfiguration', source_id: 'GC-1-r1', attributes: {}}],
   relationships: [{source_type: 'NoticeImpacts', source_id: 'N-1', target_id: 'GC-1-r1'}]});
  expect(suppliedRecords(value).entities[0].source_type).toBe('ResolvedConfiguration');
  expect(suppliedRecords('')).toBeNull();
 });
 it('rejects JSON without typed entities', () => {
  expect(() => suppliedRecords('{"entities": []}')).toThrow(/entities list/);
  expect(() => suppliedRecords('[1]')).toThrow();
  expect(() => suppliedRecords('not json')).toThrow();
 });
});
