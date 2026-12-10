import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect } from 'vitest';

const post = vi.fn(() => Promise.resolve({ data: { change_request: { state: 'accepted', revision: 2, history: [{ revision: 2, action: 'accept', actor: 'qa', at: '2026-12-10T20:00:00Z' }] }, current_plan_digest: 'd' } }));
vi.mock('../services/apiClient', () => ({ apiClient: {
  get: vi.fn(() => Promise.resolve({ data: { change_request: { state: 'submitted', revision: 1, history: [] }, current_plan_digest: 'd' } })),
  post: (...args) => post(...args),
} }));
vi.mock('../services/serviceAuth', () => ({ getCredentialProfile: () => 'token' }));
vi.mock('../config', () => ({ buildSemanticServiceUrl: (_s, path) => path }));

import ChangeReviewForm, { composeReason } from './ChangeReviewForm';

describe('ChangeReviewForm', () => {
  it('composes the structured fields into the decision reason', () => {
    expect(composeReason({ Decision: 'Approve', Risk: 'High', Effectivity: '', Rationale: ' Fit  loss ' })).toBe('Decision: Approve | Risk: High | Rationale: Fit loss');
  });

  it('approves only with a rationale and confirmation, then moves to the change order', async () => {
    render(<ChangeReviewForm change={{ number: '00009', change_control_record: 'p1' }} />);
    const approve = await screen.findByRole('button', { name: 'Approve change request' });
    expect(approve.disabled).toBe(true);
    fireEvent.click(screen.getByLabelText('High'));
    fireEvent.change(screen.getByLabelText(/Rationale/), { target: { value: 'Seat out of tolerance' } });
    fireEvent.click(screen.getByLabelText(/I reviewed the impact/));
    expect(approve.disabled).toBe(false);
    fireEvent.click(approve);
    await waitFor(() => expect(post).toHaveBeenCalled());
    const [url, body] = post.mock.calls[0];
    expect(url).toBe('/api/v1/change-control/event_changes/p1/request');
    expect(body).toMatchObject({ action: 'accept', expected_revision: 1, reason: 'Decision: Approve | Risk: High | Rationale: Seat out of tolerance' });
    expect(await screen.findByRole('button', { name: 'Authorize change order' })).toBeTruthy();
    expect(screen.getByText('Change request approved')).toBeTruthy();
  });
});

describe('ChangeReviewForm at the change order', () => {
  it('returns the request without an implementation plan', async () => {
    const { apiClient } = await import('../services/apiClient');
    apiClient.get.mockResolvedValueOnce({ data: { change_request: { state: 'accepted', revision: 2, history: [] }, current_plan_digest: 'd' } });
    post.mockClear();
    render(<ChangeReviewForm change={{ number: '00009', change_control_record: 'p1' }} />);
    const back = await screen.findByRole('button', { name: 'Return change request' });
    fireEvent.change(screen.getByLabelText(/Rationale/), { target: { value: 'Needs supplier input' } });
    fireEvent.click(screen.getByLabelText(/I reviewed the impact/));
    expect(screen.getByRole('button', { name: 'Authorize change order' }).disabled).toBe(true);
    fireEvent.click(back);
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][1]).toMatchObject({ action: 'reject', expected_revision: 2 });
  });
});
