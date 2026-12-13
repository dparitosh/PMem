import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { vi } from 'vitest';
import MemoryInsights, { causeOption, headline } from './MemoryInsights';
import { agenticClient } from '../services/agenticApi';
vi.mock('../services/agenticApi', () => ({ agenticClient: { get: vi.fn() } }));
vi.mock('../config', () => ({ buildSemanticServiceUrl: (service, path) => path }));

const cause = (status, category = 'material') => ({ id: status, statement: `Cause ${status}`, status, category, check: 'Measure it' });
const row = (number, parts, causes) => ({ kind: 'CAPA', number, title: `Title ${number}`, state: 'Plan', parts, lots: [], causes, actions: [], missing_evidence: [], lessons: [], report: 'none', updated_at: '2026-12-12T00:00:00Z' });
const report = { records: [row('1', ['SHAFT'], [cause('supported')]), row('2', ['SHAFT', 'HOUSING'], [cause('possible', 'design')]), row('3', [], [])],
  totals: { records: 3, causes: 2, supported_causes: 1, confirmed_causes: 0, actions: 0, approved_lessons: 0, reports_awaiting_approval: 1 },
  cause_categories: [{ category: 'material', total: 1, supported: 1, possible: 0, ruled_out: 0 }], recurring_parts: [{ part: 'SHAFT', records: ['CAPA 1', 'CAPA 2'] }], lessons: [] };
beforeEach(() => vi.clearAllMocks());

test('shows findings in plain words and filters by a repeated part', async () => {
  agenticClient.get.mockResolvedValue({ data: report }); render(<MemoryInsights />);
  expect(await screen.findByText('1 of 2')).toBeVisible();
  expect(screen.getByRole('cell', { name: 'Cause supported' })).toBeVisible();
  expect(screen.getByText(/No lesson is approved yet.*1 closing report is awaiting approval/)).toBeVisible();
  expect(screen.getAllByRole('row')).toHaveLength(4);
  fireEvent.click(screen.getByRole('button', { name: /CAPA 1/ }));
  expect(screen.getByText('To check: Measure it')).toBeVisible();
  expect(screen.getByRole('button', { name: /CAPA 1/ })).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(screen.getByRole('button', { name: /SHAFT/ }));
  expect(screen.getByText(/2 of 3 records/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /CAPA 3/ })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
  fireEvent.change(screen.getByRole('searchbox', { name: 'Find a record' }), { target: { value: 'housing' } });
  expect(screen.getByText(/1 of 3 records/)).toBeVisible();
});
test('a failed read can be retried', async () => {
  agenticClient.get.mockRejectedValueOnce(new Error('down')).mockResolvedValue({ data: report }); render(<MemoryInsights />);
  fireEvent.click(await screen.findByRole('button', { name: 'Try again' }));
  expect(await screen.findByText('1 of 2')).toBeVisible();
});
test('an empty memory explains what will appear', async () => {
  agenticClient.get.mockResolvedValue({ data: { ...report, records: [], totals: { ...report.totals, records: 0 } } }); render(<MemoryInsights />);
  expect(await screen.findByText(/Nothing learned yet/)).toBeVisible();
});
test('headline never presents an unsupported cause as the answer', () => {
  expect(headline(row('1', [], [cause('possible')]))).toBe('No cause is supported by evidence yet. 1 possible cause to check.');
  expect(headline({ ...row('1', [], [cause('supported')]), cause_confirmed: true })).toMatch(/^Confirmed cause/);
  expect(causeOption([])).toBeNull();
});
