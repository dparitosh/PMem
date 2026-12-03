import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi } from 'vitest';

const api = vi.hoisted(() => ({ startWorkflow: vi.fn(), workflow: vi.fn(), resumeWorkflow: vi.fn(), briefing: vi.fn(), scenario: vi.fn(),
  submitScenario: vi.fn(), ccbDecision: vi.fn(), writeBackCheck: vi.fn(), recommend: vi.fn() }));
const key = vi.hoisted(() => ({ value: 'personal-key' }));
vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: api } }));
vi.mock('../services/serviceAuth', () => ({ getCredentialProfile: () => key.value }));
import ChangeWorkflow from './ChangeWorkflow';

const STEPS = ['Intake', 'Snapshot', 'ImpactAnalysis', 'RiskAssessment', 'ScenarioSolve', 'ConflictReview', 'Validation'];
const done = Object.fromEntries(STEPS.map(step => [step, { agent: 'Agent', attempts: 1, completed_at: 'now', output: {} }]));
const flow = (over = {}) => ({ id: 'WF-1', state: 'AnalystReview', scenario: 'SC-1', revisions: 1, limits: { max_retries: 3, max_revisions: 2 },
  steps: { ...done, Validation: { ...done.Validation, output: { submittable: true, blockers: [], open_findings: ['R07 FAIL'] } } }, ...over });
const hash = 'b'.repeat(64);
const scenario = (submissions = []) => ({ id: 'SC-1', version: 1, effectivity_by_site: { 'SITE-AUS': '2027-01-18' }, cost_total: { amount: '138839.00', currency: 'USD' },
  submissions, rules: [{ rule: 'R08', outcome: 'NOT_YET_APPLICABLE', explanation: 'No CCB approval yet.' }] });
const brief = { claims: [{ text: 'Recommended: fixed-date.', evidence: ['E1'] }], evidence: [{ id: 'E1', kind: 'scenario', ref: 'SC-1', detail: 'fixed-date' }],
  narrative: { source: 'deterministic', text: '' } };

beforeEach(() => { vi.clearAllMocks(); key.value = 'personal-key'; api.briefing.mockResolvedValue({ data: brief }); api.recommend.mockResolvedValue({ data: {} }); });

test('resumes a blocked workflow from its checkpoint', async () => {
  api.startWorkflow.mockResolvedValue({ data: flow({ state: 'Blocked', scenario: null, blocked: { step: 'ScenarioSolve', reason: 'Solver host lost' },
    steps: { Intake: done.Intake, ScenarioSolve: { agent: 'Scenario', attempts: 4, error: 'TimeoutError' } } }) });
  api.resumeWorkflow.mockResolvedValue({ data: flow() });
  api.scenario.mockResolvedValue({ data: scenario() });
  render(<ChangeWorkflow ecoId="ECO-1" sites={['SITE-AUS']} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  expect(await screen.findByText('Blocked at Scenario solve')).toBeInTheDocument();
  expect(screen.getByText('4 of 4')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Resume from checkpoint' }));
  expect(await screen.findByText('Recommended: fixed-date.')).toBeInTheDocument();
  expect(api.resumeWorkflow).toHaveBeenCalledWith('WF-1');
  expect(api.startWorkflow).toHaveBeenCalledWith({ change_order: 'ECO-1', sites: ['SITE-AUS'] });
});

test('CCB approval sends the exact plan hash, personal key and accepted findings', async () => {
  api.startWorkflow.mockResolvedValue({ data: flow({ state: 'CCBReview' }) });
  api.scenario.mockResolvedValue({ data: scenario([{ version: 1, status: 'submitted', plan_hash: hash, submitted_by: 'analyst-1', at: 'now' }]) });
  api.ccbDecision.mockResolvedValue({ data: { reviewer: 'CCB Member', plan_hash: hash } });
  api.workflow.mockResolvedValue({ data: flow({ state: 'Approved' }) });
  render(<ChangeWorkflow ecoId="ECO-1" sites={[]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  expect(await screen.findByText(hash)).toBeInTheDocument();
  const approve = screen.getByRole('button', { name: 'Approve this plan' });
  expect(approve).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Decision reason'), { target: { value: 'Cost and effectivity reviewed' } });
  fireEvent.click(screen.getByLabelText(/I accept the open findings: R07 FAIL/));
  fireEvent.click(approve);
  expect(await screen.findByText(/Approved by CCB Member/)).toBeInTheDocument();
  expect(api.ccbDecision).toHaveBeenCalledWith('SC-1', { decision: 'approve', plan_hash: hash, reason: 'Cost and effectivity reviewed', accept_findings: true }, 'personal-key');
});

test('without a personal key the CCB cannot decide', async () => {
  key.value = '';
  api.startWorkflow.mockResolvedValue({ data: flow({ state: 'CCBReview' }) });
  api.scenario.mockResolvedValue({ data: scenario([{ version: 1, status: 'submitted', plan_hash: hash, submitted_by: 'analyst-1', at: 'now' }]) });
  render(<ChangeWorkflow ecoId="ECO-1" sites={[]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  expect(await screen.findByText(/Enter your personal project approval key/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Decision reason'), { target: { value: 'Reviewed' } });
  expect(screen.getByRole('button', { name: 'Approve this plan' })).toBeDisabled();
});

test('a rejected language-model summary is reported and the cited briefing stays', async () => {
  api.startWorkflow.mockResolvedValue({ data: flow() });
  api.scenario.mockResolvedValue({ data: scenario() });
  api.briefing.mockImplementation((id, narrate) => Promise.resolve({ data: narrate ? { ...brief, narrative: { source: 'deterministic', text: '', llm_rejected: ['Unknown citations: E99'] } } : brief }));
  render(<ChangeWorkflow ecoId="ECO-1" sites={[]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Write summary with the language model' }));
  expect(await screen.findByText(/Language-model summary not used: Unknown citations: E99/)).toBeInTheDocument();
  expect(screen.getByText('Recommended: fixed-date.')).toBeInTheDocument();
});

test('writes back an approved plan with a stable request key and shows reconciliation', async () => {
  api.startWorkflow.mockResolvedValue({ data: flow({ state: 'Approved' }) });
  api.scenario.mockResolvedValue({ data: scenario([{ version: 1, status: 'approved', plan_hash: hash }]) });
  api.transfer = vi.fn().mockResolvedValue({ data: {} });
  const released = flow({ state: 'Released', transfer: { idempotency_key: 'xfer-WF-1-SC-1', status: 'completed', attempts: 1 } });
  api.workflow.mockResolvedValue({ data: released });
  api.executions = vi.fn().mockResolvedValue({ data: { transfer: released.transfer, r09: { outcome: 'PASS', explanation: 'Released and reconciled.' },
    reconciliation: [{ action: 'A1', kind: 'set_effectivity_and_disposition', site: 'SITE-AUS', status: 'verified', in_plm: true, reconciled: true },
      { action: 'A2', kind: 'release_change', site: null, status: 'verified', in_plm: true, reconciled: true }] } });
  render(<ChangeWorkflow ecoId="ECO-1" sites={[]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Write back approved plan' }));
  expect(await screen.findByText('Release change')).toBeInTheDocument();
  expect(api.transfer).toHaveBeenCalledWith('WF-1', 'xfer-WF-1-SC-1', 'personal-key');
  expect(screen.getAllByText('Written and confirmed by reread')).toHaveLength(2);
  expect(screen.getByText(/Released and reconciled/)).toBeInTheDocument();
});

test('a partially failed write-back offers a retry with the same key', async () => {
  const blocked = flow({ state: 'Blocked', blocked: { step: 'WriteBack', reason: 'Write-back partially failed at A1' },
    transfer: { idempotency_key: 'xfer-original', status: 'blocked', attempts: 1 } });
  api.startWorkflow.mockResolvedValue({ data: blocked });
  api.transfer = vi.fn().mockResolvedValue({ data: {} });
  api.workflow.mockResolvedValue({ data: blocked });
  api.executions = vi.fn().mockResolvedValue({ data: { transfer: blocked.transfer, r09: { outcome: 'FAIL', explanation: 'Not reconciled.' },
    reconciliation: [{ action: 'A1', kind: 'set_effectivity_and_disposition', site: 'SITE-AUS', status: 'unknown', in_plm: true, reconciled: false }] } });
  render(<ChangeWorkflow ecoId="ECO-1" sites={[]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  expect(await screen.findByText('Write-back blocked')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Resume from checkpoint' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Retry write-back' }));
  await screen.findByText('Outcome unknown (reread on retry)');
  expect(api.transfer).toHaveBeenCalledWith('WF-1', 'xfer-original', 'personal-key');
});

test('the AI agent recommends automatically at analyst review and shows its cited reasons', async () => {
  const recommendation = { accepted: true, agrees_with_engine: false, final: 'SC-2', engine_choice: 'SC-1', model: { provider: 'anthropic', name: 'claude-sonnet-5-5' },
    problems: [], rationale: [{ text: 'Uses old stock before the competing change', evidence: ['E1'] }], ccb_attention: ['R07 data freshness is open'] };
  api.startWorkflow.mockResolvedValue({ data: flow() });
  api.workflow.mockResolvedValue({ data: flow({ scenario: 'SC-2', agent_recommendation: recommendation }) });
  api.scenario.mockResolvedValue({ data: scenario() });
  render(<ChangeWorkflow ecoId="ECO-1" sites={[]} />);
  fireEvent.click(screen.getByRole('button', { name: 'Run agent workflow' }));
  expect(await screen.findByText('Uses old stock before the competing change')).toBeInTheDocument();
  expect(api.recommend).toHaveBeenCalledWith('WF-1');
  expect(screen.getByText(/The agent chose SC-2 instead of the engine's SC-1/)).toBeInTheDocument();
  expect(screen.getByText(/Model claude-sonnet-5-5 \(anthropic\)/)).toBeInTheDocument();
  expect(screen.getByText('R07 data freshness is open')).toBeInTheDocument();
});
