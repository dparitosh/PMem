import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi } from 'vitest';

const api = vi.hoisted(() => ({ mappingProfiles: vi.fn(), suggestMapping: vi.fn(), proposeMapping: vi.fn(), decideMapping: vi.fn() }));
vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: api } }));
import MappingProfilePanel from './MappingProfilePanel';

const row = (role, predicate, status, links = 1) => ({ role, meaning: `${role} meaning`, predicate, required: role === 'impacts', links, example: links ? `A → ${predicate} → B` : null, status });

test('agent suggests, analyst proposes, steward approves with a personal key', async () => {
  const proposed = { id: 'CIP-1', version: 1, status: 'proposed', suggested_by: 'mapping agent (rules)', proposed_by: 'analyst', proposed_at: 'now', predicates: { impacts: 'affects' } };
  api.mappingProfiles.mockResolvedValueOnce({ data: { active: null, profiles: [], coverage: [row('impacts', 'impacts', 'missing', 0)] } })
    .mockResolvedValueOnce({ data: { active: null, profiles: [proposed], coverage: [row('impacts', 'impacts', 'missing', 0)] } })
    .mockResolvedValue({ data: { active: { ...proposed, status: 'approved', decided_by: 'Data Steward' }, profiles: [{ ...proposed, status: 'approved', decided_by: 'Data Steward', reason: 'ok' }], coverage: [row('impacts', 'affects', 'mapped')] } });
  api.suggestMapping.mockResolvedValue({ data: { predicates: { impacts: 'affects' }, checks: { 'REQ-P': 'pressure' }, basis: { impacts: { how: 'known vocabulary variant' } },
    suggested_by: 'mapping agent (rules)', available_predicates: ['affects', 'hasOption'], ai_problems: [], coverage: [row('impacts', 'affects', 'mapped')] } });
  api.proposeMapping.mockResolvedValue({ data: proposed });
  api.decideMapping.mockResolvedValue({ data: { ...proposed, status: 'approved', decided_by: 'Data Steward' } });
  const onApproved = vi.fn();
  render(<MappingProfilePanel onApproved={onApproved} />);
  expect(await screen.findByText(/None approved/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Suggest mapping' }));
  expect(await screen.findByText('known vocabulary variant')).toBeInTheDocument();
  expect(screen.getByText(/REQ-P → pressure/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Propose this profile' }));
  expect(await screen.findByText(/Proposed CIP-1 v1/)).toBeInTheDocument();
  expect(api.proposeMapping).toHaveBeenCalledWith(expect.objectContaining({ predicates: { impacts: 'affects' } }));
  const approve = await screen.findByRole('button', { name: 'Approve' });
  expect(approve).toBeDisabled();
  fireEvent.change(screen.getByLabelText(/Personal approval key/), { target: { value: 'k' } });
  fireEvent.click(approve);
  expect(await screen.findByText('CIP-1 approved by Data Steward.')).toBeInTheDocument();
  expect(api.decideMapping).toHaveBeenCalledWith('CIP-1', expect.objectContaining({ decision: 'approve' }), 'k');
  expect(onApproved).toHaveBeenCalled();
});
