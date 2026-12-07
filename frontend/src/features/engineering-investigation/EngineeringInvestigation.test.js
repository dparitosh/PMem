import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi } from 'vitest';

const api = vi.hoisted(() => ({ list: vi.fn(), get: vi.fn(), create: vi.fn(), saveDraft: vi.fn(), confirm: vi.fn(), result: vi.fn(), recommend: vi.fn() }));
vi.mock('../../services/agenticApi', () => ({ agenticAPI: { engineeringInvestigation: api } }));

import EngineeringInvestigation from './EngineeringInvestigation';

const draft = { change: { id: 'CHG-1', title: 'Bearing package' }, investigation: { id: 'INV-1', finding: 'Seat too large' },
  impacted_items: [{ id: 'BRG-1', label: 'Bearing' }], requirements: [{ id: 'REQ-T', label: 'Temperature', limit: 80, operator: '<=', unit: 'degC' }],
  options: [{ id: 'OPT-B', label: 'Correct seat', cost: 8, cost_unit: 'USD', lead_time: 5, lead_time_unit: 'day', validation: { temperature: 76, temperature_unit: 'degC' } }],
  recommendation: null };
const result = { engine_choice: 'OPT-B', evidence_mode: 'user-entered', options: [{ id: 'OPT-B', title: 'Correct seat', cost: 8, cost_unit: 'USD', lead_time: 5, lead_time_unit: 'day', passes: true, failed: [], unknown: [] }],
  rules: { rules: [{ rule: 'B04', outcome: 'PASS', statement: 'Meets requirements', explanation: 'OPT-B passes' }] } };

test('extracts a draft, shows problems, then confirms and calculates the user analysis', async () => {
  api.list.mockResolvedValue({ data: { items: [] } });
  api.create.mockResolvedValue({ data: { id: 'ia-1', title: 'Bearing', status: 'draft', draft, problems: ['Option 1 cost unit is missing.'] } });
  api.confirm.mockResolvedValue({ data: { analysis: { id: 'ia-1', status: 'confirmed', draft }, result } });
  api.recommend.mockResolvedValue({ data: { accepted: true, final: 'OPT-B', agrees_with_engine: true, rationale: [{ text: 'OPT-B meets every requirement', evidence: [] }], evidence: [], problems: [] } });
  render(<EngineeringInvestigation />);
  fireEvent.change(screen.getByLabelText('Your analysis'), { target: { value: 'The bearing overheated; option B corrects the seat at 8 USD.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Extract fields' }));
  expect(await screen.findByText('Option 1 cost unit is missing.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm and calculate' }));
  expect(await screen.findByRole('region', { name: 'Decision summary' })).toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'Options and requirements' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Options and requirements' }));
  expect(await screen.findByText('Meets all')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Agents and governance' }));
  fireEvent.click(screen.getByRole('button', { name: 'Ask the AI agent' }));
  // The reason appears in the summary card and in the agent table.
  expect((await screen.findAllByText('OPT-B meets every requirement')).length).toBeGreaterThan(0);
});
