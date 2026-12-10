import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

const change = { number: '00009', title: 'Seat tolerance', windchill_state: 'Open', owner: 'Site, Administrator', stage: 'In review', stage_index: 1,
  next_action: 'Review the impact and approve the change request.', eif_change_request: 'CR-2026-000021', eif_change_order: '',
  change_control_record: 'p1', affected_parts: ['SHAFT-1500'], eif_status: 'PENDING', attachments: [], decision: null, approvals: [], detail: '' };

vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: {
  windchillChanges: vi.fn(() => Promise.resolve({ data: { stages: ['New', 'In review', 'Approved', 'Decided', 'Closed'], changes: [change] } })),
  windchillChangeAssessment: vi.fn(() => Promise.resolve({ data: { number: '00009', affected_parts: ['SHAFT-1500'], top_assemblies: ['MOTOR-9'], parts_in_scope: ['SHAFT-1500', 'ROTOR-1', 'MOTOR-9'],
    impact: [{ part: 'SHAFT-1500', used_in: [['ROTOR-1', 'MOTOR-9']], children: ['KEY-1'] }], gaps: [],
    investigation: { change: 'CHG-1', title: 'Seat package', reason: 'Seat oversize', evidence_mode: 'synthetic', engine_choice: 'O-B',
      recorded_decision: { option: 'O-B', status: 'Recommended', rationale: 'Only B passes' },
      options: [{ id: 'O-A', title: 'Option A', cost: 9, checks: [{ outcome: 'FAIL', title: 'Temperature' }], passes: false },
        { id: 'O-B', title: 'Option B', cost: 3, checks: [{ outcome: 'PASS', title: 'Temperature' }], passes: true }],
      rules: { counts: { PASS: 6 }, rules: [] }, evidence: [{ id: 'QIF-1', value: '30.032' }] },
    related: [{ kind: 'CAPA', kind_label: 'CAPA', number: 'C1', title: 'Shaft slip', state: 'Investigation', shared_parts: ['SHAFT-1500'], eif_status: '', reports: ['EIF-RCA-C1.pdf'],
      analysis: { accepted: true, confirmed: false, problem: 'Slip', occurrence_cause: 'Fit loss', escape_point: null, causes: 2 } }] } })),
  windchillChange: vi.fn(() => Promise.resolve({ data: { ...change, stages: ['New', 'In review', 'Approved', 'Decided', 'Closed'] } })),
} } }));

vi.mock('./ChangeReviewForm', () => ({ default: ({ change }) => <p>Review form for {change.number}</p> }));

import ChangesPage from './ChangesPage';

describe('ChangesPage', () => {
  beforeEach(() => { window.location.hash = '#/changes'; });

  it('lists Windchill changes by their Windchill number and opens the workspace', async () => {
    render(<ChangesPage />);
    expect(await screen.findByText('00009')).toBeTruthy();
    expect(screen.queryByText('CR-2026-000021')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Open change 00009' }));
    await waitFor(() => expect(screen.getByRole('heading', { name: /00009 · Seat tolerance/ })).toBeTruthy());
    expect(screen.getByRole('tab', { name: 'Summary' }).getAttribute('aria-selected')).toBe('true');
    expect(screen.getByLabelText('Change stage').querySelector('[aria-current=step]').textContent).toContain('In review');
    expect(screen.queryByText('CR-2026-000021')).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Impact' }));
    expect(await screen.findByText('ROTOR-1 → MOTOR-9')).toBeTruthy();
    expect(screen.getByText('Engineering investigation · Seat package')).toBeTruthy();
    expect(screen.getByText('Recommended')).toBeTruthy();
    expect(screen.getByText(/Fails Temperature/)).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'Root cause' }));
    expect(screen.getByText('CAPA C1 · Shaft slip')).toBeTruthy();
    expect(screen.getByText('Fit loss')).toBeTruthy();
    fireEvent.click(screen.getByRole('tab', { name: 'Review & approval' }));
    expect(screen.getByText('Review form for 00009')).toBeTruthy();
  });
});
