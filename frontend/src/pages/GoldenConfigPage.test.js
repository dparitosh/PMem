import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi } from 'vitest';

const model = { markets: [{ id: 'mkt-us', name: 'United States', language: 'en-US', mains: '120V' }], platforms: [{ id: 'plt-1', name: 'Aster 14', revision: 'A',
  domains: [{ id: 'battery', label: 'Battery', min: 1, max: 1, options: [{ id: 'b1', definition_name: 'Battery 56 Wh', definition_revision: 'B' }, { id: 'b2', definition_name: 'Battery 42 Wh', definition_revision: 'A' }] }],
  golden: [{ id: 'GC-1', revision: 1, market: 'mkt-us', selection: ['b1'] }] }] };
const assessment = { explanation: { feasible: false }, feasible_space: 4, repairs: [{ domain: 'battery' }],
  combined_repairs: [{ selection: ['b2'], changes: [{ domain: 'battery', from: ['b1'], to: ['b2'] }] }],
  assessment: { stages: { S1: 'failed' }, recommendation: { recommendation: 'NO_GO', stage: 'Release/launch', authorization: 'Recommendation only.' },
    findings: [{ rule: 'PW01', stage: 'S1', severity: 'blocker', outcome: 'FAIL', explanation: 'Charger too small.' }] } };
const api = vi.hoisted(() => ({ model: vi.fn(), assess: vi.fn(), rules: vi.fn() }));
vi.mock('../services/agenticApi', () => { const agenticAPI = { goldenConfig: api, changeIntelligence: {} }; return { agenticAPI, default: agenticAPI }; });
vi.mock('../features/recommendations/RecommendationsWorkspace.js', () => ({ default: () => null }));
vi.mock('../services/serviceAuth', () => ({ getCredentialProfile: () => '' }));
import GoldenConfigPage from './GoldenConfigPage';

test('starts from the golden baseline, shows the gate and applies a suggested fix', async () => {
  api.model.mockResolvedValue({ data: model }); api.assess.mockResolvedValue({ data: assessment });
  render(<GoldenConfigPage />);
  expect(await screen.findByRole('combobox', { name: 'Battery' })).toHaveValue('b1');
  fireEvent.click(screen.getByRole('button', { name: 'Assess configuration' }));
  expect(await screen.findByText('No go')).toBeInTheDocument();
  expect(screen.getByText('Charger too small.')).toBeInTheDocument();
  expect(screen.getByText(/Battery 56 Wh → Battery 42 Wh/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Apply this fix' }));
  await waitFor(() => expect(api.assess).toHaveBeenLastCalledWith(expect.objectContaining({ platform: 'plt-1', market: 'mkt-us', selection: ['b2'] })));
});

test('rule proposals need a personal approval key', async () => {
  api.model.mockResolvedValue({ data: model });
  api.rules.mockResolvedValue({ data: { rules: [{ id: 'PW01', statement: 'Charger covers peak power.', category: 'power', severity: 'blocker', status: 'approved' }], proposals: [] } });
  render(<GoldenConfigPage />);
  fireEvent.click(screen.getByRole('tab', { name: 'Rules and proposals' }));
  expect(await screen.findByText('Charger covers peak power.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Draft proposal' })).toBeDisabled();
  expect(screen.getByText(/personal approval key/)).toBeInTheDocument();
});
