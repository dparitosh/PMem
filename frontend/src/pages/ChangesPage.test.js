import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';

const change = { number: '00009', title: 'Seat tolerance', windchill_state: 'Open', owner: 'Site, Administrator', stage: 'In review', stage_index: 1,
  next_action: 'Review the impact and approve the change request.', eif_change_request: 'CR-2026-000021', eif_change_order: '',
  change_control_record: 'p1', affected_parts: ['SHAFT-1500'], eif_status: 'PENDING', attachments: [], decision: null, approvals: [], detail: '' };

vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: {
  windchillChanges: vi.fn(() => Promise.resolve({ data: { stages: ['New', 'In review', 'Approved', 'Decided', 'Closed'], changes: [change] } })),
  windchillChange: vi.fn(() => Promise.resolve({ data: { ...change, stages: ['New', 'In review', 'Approved', 'Decided', 'Closed'] } })),
} } }));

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
    fireEvent.click(screen.getByRole('tab', { name: 'Review & approval' }));
    expect(screen.getByRole('link', { name: 'Open review and approval' }).getAttribute('href')).toContain('record=p1');
  });
});
