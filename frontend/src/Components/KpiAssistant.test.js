import React from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import KpiAssistant, { amount, breakdownOption, historyOption, snapshotOption } from './KpiAssistant';
import { agenticClient } from '../services/agenticApi';
import { dataPipelineAPI } from '../services/apiClient';
vi.mock('../services/agenticApi', () => ({ agenticClient: { post: vi.fn() } }));
vi.mock('../services/apiClient', () => ({ dataPipelineAPI: { marts: vi.fn(), martReport: vi.fn() } }));
vi.mock('../config', () => ({ buildSemanticServiceUrl: (_, path) => path }));
vi.mock('./EChartPanel', () => ({ default: ({ title }) => <div>chart: {title}</div> }));
const kpi = { name: 'Changes awaiting review', value: 6, unit: 'count', population: 52, record: 'Change request', snapshots: [],
  history: { by: 'Opened', limited: false, points: [{ day: '2026-12-09', value: 2 }, { day: '2026-12-10', value: 4 }] } };
const split = { record: 'Change request', name: 'Status', limited: false, groups: [{ name: 'executed', count: 41 }, { name: 'submitted', count: 6 }] };
const source = { mart_id: 'm1', model_name: 'EIF approvals', model_version: '1.0.0', created_at: '2026-12-13T01:00:00+05:30' };
beforeEach(() => {
  dataPipelineAPI.marts.mockResolvedValue({ data: { marts: [{ ...source, model_status: 'approved' }, { ...source, mart_id: 'old', model_status: 'approved' }, { ...source, mart_id: 'd', model_name: 'Draft', model_status: 'draft' }] } });
  dataPipelineAPI.martReport.mockResolvedValue({ data: { ...source, scope: 'Control.', note: 'A snapshot.', kpis: [kpi], not_assessed: [], breakdowns: [split] } });
});
afterEach(() => { cleanup(); vi.clearAllMocks(); });

it('shows the newest approved report with its KPIs and charts', async () => {
  render(<KpiAssistant />);
  expect(await screen.findByText('chart: Changes awaiting review per day')).toBeVisible();
  expect(screen.getByText('chart: Change request by status')).toBeVisible();
  expect(dataPipelineAPI.martReport.mock.calls.every(call => call[0] === 'm1')).toBe(true);
  expect(screen.queryByText('Draft')).toBeNull();
});
it('answers a question with the recorded figure, its chart and source', async () => {
  agenticClient.post.mockResolvedValue({ data: { lines: ['Changes awaiting review: 6 of 52.'], notes: [], metrics: [{ kind: 'kpi', ...kpi, source }] } });
  render(<KpiAssistant />);
  fireEvent.change(screen.getByLabelText('Your question'), { target: { value: 'How many are waiting?' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ask' }));
  expect(await screen.findByText('Changes awaiting review: 6 of 52.')).toBeVisible();
  expect(agenticClient.post.mock.calls[0].slice(0, 2)).toEqual(['/api/v1/kpi-answers', { question: 'How many are waiting?' }]);
  expect(screen.getByText(/Source: EIF approvals 1.0.0/)).toBeVisible();
});
it('builds charts only from recorded points', () => {
  expect(historyOption(kpi).series[0]).toMatchObject({ type: 'bar', data: [2, 4] });
  expect(historyOption({ ...kpi, unit: 'h' }).series[0].type).toBe('line');
  expect(historyOption({ ...kpi, history: null })).toBeNull();
  expect(snapshotOption({ ...kpi, snapshots: [{ at: source.created_at, value: 6 }] })).toBeNull();
  expect(breakdownOption(split).series[0].data).toEqual([6, 41]);
  expect(amount(0.0004, 'h')).toBe('under 0.01 h');
});
