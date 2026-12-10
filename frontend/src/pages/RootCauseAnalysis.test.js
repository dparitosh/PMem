import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, beforeEach } from 'vitest';

const api = vi.hoisted(() => ({ rcaRecords: vi.fn(), rcaAnalysis: vi.fn(), runRca: vi.fn(), confirmRca: vi.fn(), processStatus: vi.fn(), capaSolution: vi.fn(), runCapaSolution: vi.fn(), selectCapaSolution: vi.fn(), summaryReport: vi.fn(), runSummaryReport: vi.fn(), approveSummaryReport: vi.fn() }));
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
  fireEvent.change(await screen.findByLabelText('Quality record'), { target: { value: 'NC:NC-IM-0001' } });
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
  fireEvent.change(await screen.findByLabelText('Quality record'), { target: { value: 'CAPA:CAPA-IM-0001' } });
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

test('recommends solutions for a CAPA with the BOM and lets the reviewer select', async () => {
  api.rcaRecords.mockResolvedValue({ data: { records: [{ kind: 'CAPA', number: 'CAPA-IM-0001', title: 'Micro slip', state: 'Implementation', parts: [] }] } });
  const SOL = { record: { kind: 'CAPA', number: 'CAPA-IM-0001' }, bom: { where_used: { 'SHAFT-1500': [['SHAFT-1500', 'ASM-ROT-1500', 'IM-1500']] } },
    rca: { confirmed: true, causes: [{ id: 'C1', statement: 'Seat ground oversize' }] }, accepted: true, problems: [], error: null, solution_digest: 's1', selection: null,
    solution: { options: [{ id: 'O1', title: 'Sort lot 24-117', action_type: 'containment', addresses: ['C1'], description: 'Measure every seat', parts: ['SHAFT-1500', 'IM-1500'], evidence: ['E2'], effort: 'low', risk: 'low', verification: '100% seat check' }],
      recommendation: { options: ['O1'], rationale: 'Stops escapes', evidence: ['E2'] }, gaps: [] } };
  api.runCapaSolution.mockResolvedValue({ data: SOL });
  api.selectCapaSolution.mockResolvedValue({ data: { ...SOL, selection: { selected_by: 'q.lead', selected_at: 'now', options: ['O1'] } } });
  render(<RootCauseAnalysis />);
  fireEvent.change(await screen.findByLabelText('Quality record'), { target: { value: 'CAPA:CAPA-IM-0001' } });
  fireEvent.click(screen.getByRole('button', { name: 'Recommend solutions' }));
  expect(await screen.findByText('SHAFT-1500 → ASM-ROT-1500 → IM-1500')).toBeInTheDocument();
  expect(screen.getByText('C1: Seat ground oversize')).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText('I reviewed these options and their evidence'));
  fireEvent.click(screen.getByRole('button', { name: 'Select options' }));
  await waitFor(() => expect(api.selectCapaSolution).toHaveBeenCalledWith('CAPA-IM-0001', { options: ['O1'], review_note: '', solution_digest: 's1', reviewed: true }, 'eif_approval_x'));
  expect(await screen.findByText(/Selected by q.lead/)).toBeInTheDocument();
});

test('writes a change summary report and keeps the approved lessons', async () => {
  api.rcaRecords.mockResolvedValue({ data: { records: [] } });
  api.processStatus.mockResolvedValue({ data: { enabled: true, rules: [], records: [{ kind: 'CR', number: 'CR-IM-0001', title: 'Grind change', state: 'Resolved' }] } });
  const REP = { record: { kind: 'CR', number: 'CR-IM-0001', title: 'Grind change', state: 'Resolved', parts: ['SHAFT-1500'] }, title: 'Change summary report',
    evidence: [{ id: 'E1', source: 'CR-IM-0001', text: 'Change' }], gaps: [], accepted: true, problems: [], error: null, report_digest: 'r1', approval: null,
    report: { summary: { text: 'Grind recalibrated', evidence: ['E1'] }, sections: [{ heading: 'What changed and why', text: 'OP-020', evidence: ['E1'] }],
      outcome: { value: 'implemented as assessed', text: 'As planned', evidence: ['E1'] }, lessons: [{ lesson: 'Check the seat before assembly', parts: ['SHAFT-1500'], evidence: ['E1'] }], gaps: [] } };
  api.runSummaryReport.mockResolvedValue({ data: REP });
  api.approveSummaryReport.mockResolvedValue({ data: { ...REP, approval: { approved_by: 'q.lead', approved_at: 'now', lessons_kept: [1] } } });
  render(<RootCauseAnalysis />);
  const pick = await screen.findByLabelText('Change or CAPA for a summary report');
  await screen.findByRole('option', { name: /CR-IM-0001/ });
  fireEvent.change(pick, { target: { value: 'CR:CR-IM-0001' } });
  fireEvent.click(screen.getByRole('button', { name: 'Write summary report' }));
  expect(await screen.findByText(/Outcome: implemented as assessed/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText('I reviewed this report and its evidence'));
  fireEvent.click(screen.getByRole('button', { name: 'Approve report' }));
  await waitFor(() => expect(api.approveSummaryReport).toHaveBeenCalledWith('CR', 'CR-IM-0001', { lessons: [1], review_note: '', report_digest: 'r1', reviewed: true }, 'eif_approval_x'));
  expect(await screen.findByText(/lessons kept: 1/)).toBeInTheDocument();
});
