import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi } from 'vitest';
import agenticAPI from '../services/agenticApi';
import AgentCheckPanel from './AgentCheckPanel';

vi.mock('@siemens/ix-react', () => ({ IxButton: props => <button {...props} /> }));
vi.mock('../services/agenticApi', () => ({ default: { changeIntelligence: { agentCheck: vi.fn() } } }));

afterEach(() => vi.clearAllMocks());

test('Check agents shows each step with its result and the totals', async () => {
  agenticAPI.changeIntelligence.agentCheck.mockResolvedValue({ data: {
    rows: [
      { hop: 'settings', outcome: 'PASS', detail: 'Write-back on, attachments on.' },
      { hop: 'windchill', outcome: 'FAIL', detail: 'CR could not be read: WindchillMCPError.' },
      { hop: 'llm', outcome: 'WARN', detail: 'generation_unverified' },
    ],
    counts: { PASS: 1, WARN: 1, FAIL: 1 }, failed: true, checked_at: '2026-12-12T08:00:00+00:00',
  } });
  render(<AgentCheckPanel />);
  fireEvent.click(screen.getByTestId('agent-check-run'));
  expect(await screen.findByTestId('agent-check-summary')).toHaveTextContent('1 passed, 1 warnings, 1 failed');
  expect(screen.getByText('CR could not be read: WindchillMCPError.')).toBeVisible();
  expect(screen.getByText('FAIL')).toBeVisible();
  expect(agenticAPI.changeIntelligence.agentCheck).toHaveBeenCalledOnce();
});

test('a check that cannot run shows why', async () => {
  agenticAPI.changeIntelligence.agentCheck.mockRejectedValue(new Error('Network Error'));
  render(<AgentCheckPanel />);
  fireEvent.click(screen.getByTestId('agent-check-run'));
  expect(await screen.findByRole('alert')).toBeVisible();
});
