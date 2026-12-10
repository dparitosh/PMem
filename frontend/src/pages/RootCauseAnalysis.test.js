import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, beforeEach } from 'vitest';

const api = vi.hoisted(() => ({ rcaRecords: vi.fn(), rcaAnalysis: vi.fn(), runRca: vi.fn(), confirmRca: vi.fn(), processStatus: vi.fn() }));
beforeEach(() => { api.processStatus.mockResolvedValue({ data: { enabled: true, rules: [{ kind: 'CAPA', states: ['INVESTIGATION'], agent: 'rca', label: 'RCA agent', output: 'Investigation outcome', available: true }], records: [{ kind: 'CAPA', number: 'CAPA-IM-0001', title: 'Micro slip', state: 'Investigation', agent: 'rca', agent_label: 'RCA agent', status: 'done', detail: 'Draft ready', checked_at: 'now' }] } }); });
vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: api } }));
vi.mock('../services/serviceAuth', () => ({ getCredentialProfile: () => 'eif_approval_x' }));
import RootCauseAnalysis from './RootCauseAnalysis';

const RESULT = {
  record: { kind: 'NC', number: 'NC-IM-0001', title: 'Motor bearing overheating', state: 'Evaluation', parts: ['SHAFT-1500'], lots: ['24-117'] },
  evidence: [{ id: 'E1', source: 'NC-IM-0001', kind: 'problem', text: 'Field overheating' }, { id: 'E2', source: 'QIF-117-001', kind: 'measurement', text: '30.032 out of tolerance' }],
  gaps: [], accepted: true, problems: [], error: null, analysis_digest: 'd1', created_at: '2026-12-10T08:00:00Z', confirmation: null,
  analysis: { problem_statement: { text: 'Overheating on lot 24-117', evidence: ['E1'] }, gaps: ['Measure retained shafts'],
    causes: [{ id: 'C1', category: 'method', statement: 'Seat ground oversize at OP-020', status: 'supported', why_chain: ['Fit lost'], evidence_for: ['E2'], evidence_against: [], check: 'Measure' },
             { id: 'C2', category: 'measurement', statement: 'Final inspection skipped the seat diameter', status: 'possible', why_chain: [], evidence_for: ['E2'], evidence_against: [], check: 'Review plan' }],
    occurrence_cause: 'C1', escape_point: 'C2' },
};

test('runs the analysis for a selected record and confirms after review', async () => {
  api.rcaRecords.mockResolvedValue({ data: { records: [{ kind: 'NC', number: 'NC-IM-0001', title: 'Motor bearing overheating', state: 'Evaluation', parts: [] }] } });
  api.runRca.mockResolvedValue({ data: RESULT });
  api.confirmRca.mockResolvedValue({ data: { ...RESULT, confirmation: { occurrence_cause: 'Seat ground oversize at OP-020', escape_point: 'Final inspection skipped the seat diameter', confirmed_by: 'q.lead', confirmed_at: '2026-12-10T09:00:00Z' } } });
  render(<RootCauseAnalysis />);
  fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'NC:NC-IM-0001' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run root cause analysis' }));
  expect(await screen.findByText('Candidate causes')).toBeInTheDocument();
  expect(api.runRca).toHaveBeenCalledWith('NC', 'NC-IM-0001');
  expect(screen.getAllByText(/QIF-117-001: 30.032 out of tolerance/).length).toBeGreaterThan(0);
  const confirm = screen.getByRole('button', { name: 'Confirm root cause' });
  expect(confirm).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(confirm);
  await waitFor(() => expect(api.confirmRca).toHaveBeenCalledWith('NC', 'NC-IM-0001',
    { occurrence_cause: 'Seat ground oversize at OP-020', escape_point: 'Final inspection skipped the seat diameter', review_note: '', analysis_digest: 'd1', reviewed: true }, 'eif_approval_x'));
  expect(await screen.findByText(/Confirmed by q.lead/)).toBeInTheDocument();
});

test('a rejected draft still shows the evidence', async () => {
  api.rcaRecords.mockResolvedValue({ data: { records: [{ kind: 'CAPA', number: 'CAPA-IM-0001', title: 'Micro slip', state: 'Investigation', parts: [] }] } });
  api.runRca.mockResolvedValue({ data: { ...RESULT, accepted: false, analysis: null, problems: ['Cause C1: cite the evidence that supports it.'] } });
  render(<RootCauseAnalysis />);
  fireEvent.change(await screen.findByRole('combobox'), { target: { value: 'CAPA:CAPA-IM-0001' } });
  fireEvent.click(screen.getByRole('button', { name: 'Run root cause analysis' }));
  expect(await screen.findByText(/draft was not used/)).toBeInTheDocument();
  expect(screen.getByText('Evidence from Windchill and EIF')).toBeInTheDocument();
});

test('shows where each record is in the quality process', async () => {
  api.rcaRecords.mockResolvedValue({ data: { records: [] } });
  render(<RootCauseAnalysis />);
  expect(await screen.findByText('Records with an agent for their current state')).toBeInTheDocument();
  expect(screen.getByText('Draft ready')).toBeInTheDocument();
});
