import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi } from 'vitest';

const api = vi.hoisted(() => ({ solveScenarios: vi.fn(), scenario: vi.fn(), overrideScenario: vi.fn(), submitScenario: vi.fn() }));
vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: api } }));
import ScenarioWorkbench from './ScenarioWorkbench';

const plan = { cutover: '2027-01-18', quantities: { left_at_cutover: 300, old_revision_short_before_cutover: 0 }, shortage_unit_weeks: 10, cost_total: '1550.00',
  conservation: { balanced: true, available: 2740, consumed: 2440, dispositioned: 300 }, notes: [], pool: [{ bucket: 'on-hand at cutover (SITE-AUS)', quantity: 300 }],
  allocations: [{ bucket: 'on-hand at cutover (SITE-AUS)', action: 'return', quantity: 300, uom: 'EA', unit_rate: '9.30', evidence: 'ERP standard cost' }],
  ledger: [{ category: 'return/transfer', quantity: 300, unit_rate: '9.30', amount: '2790.00', basis: 'return' }] };
const scenario = (over = {}) => ({ id: 'SC-1', version: 1, kind: 'optimized', solver_status: 'FEASIBLE', optimality_gap: '0.0150', violated_constraints: [], unknowns: [],
  cost_total: { amount: '2790.00', currency: 'USD', rate_version: 'FX-1' }, effectivity_by_site: { 'SITE-AUS': '2027-01-18' }, submissions: [],
  rules: [{ rule: 'R02', outcome: 'PASS', explanation: 'complete', evidence: [] }],
  entries: [{ item: 'AI-1', site: 'SITE-AUS', fixed_effectivity: '2027-01-18', evaluated: 3, candidates: 12, solver_status: 'FEASIBLE', plan, pareto: [] }], ...over });

test('compares scenarios, requires gap acknowledgement and saves an override as a new version', async () => {
  api.solveScenarios.mockResolvedValue({ data: { items: [scenario()] } });
  api.submitScenario.mockResolvedValue({ data: { plan_hash: 'a'.repeat(64) } });
  api.scenario.mockResolvedValue({ data: scenario({ submissions: [{ version: 1, status: 'submitted', plan_hash: 'a'.repeat(64) }] }) });
  api.overrideScenario.mockResolvedValue({ data: scenario({ version: 2, kind: 'analyst-defined' }) });
  render(<ScenarioWorkbench runId="AR-1" />);
  fireEvent.click(screen.getByRole('button', { name: 'Solve scenarios' }));
  expect(await screen.findByText('Scenario comparison')).toBeInTheDocument();
  expect(screen.getAllByText('2,790.00 USD').length).toBeGreaterThan(0);
  expect(screen.getByText(/2740 available = 2440 used \+ 300 dispositioned/)).toBeInTheDocument();
  fireEvent.click(screen.getByLabelText(/I accept the 1.50% optimality gap/));
  fireEvent.click(screen.getByRole('button', { name: 'Submit for review' }));
  expect(await screen.findByText(/Submitted for review/)).toBeInTheDocument();
  expect(api.submitScenario).toHaveBeenCalledWith('SC-1', 1, { acknowledge_gap: true });
  fireEvent.change(screen.getByLabelText('Scrap'), { target: { value: '300' } });
  fireEvent.change(screen.getByLabelText(/Reason/), { target: { value: 'Supplier refuses restock' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save override' }));
  expect(await screen.findByText('Analyst-defined · version 2')).toBeInTheDocument();
  expect(api.overrideScenario).toHaveBeenCalledWith('SC-1', 1, { reason: 'Supplier refuses restock', changes: [{ site: 'SITE-AUS', item: 'AI-1', allocations: [{ bucket: 'on-hand at cutover (SITE-AUS)', action: 'scrap', quantity: 300 }] }] });
});
