import React from 'react';
import { vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import ProcessRequestCard from './ProcessRequestCard';
import { agenticAPI } from '../services/agenticApi';
import { setCredentialProfile } from '../services/serviceAuth';

const action = { type: 'process_windchill_record', kind: 'CAPA', number: '0000010011', agent: 'solution', agent_label: 'Solution recommendation agent', state: 'Plan' };
const button = () => screen.getByRole('button', { name: 'Confirm and process' });

beforeEach(() => { window.sessionStorage.clear(); setCredentialProfile('PROJECT_APPROVAL_TOKEN', ''); setCredentialProfile('CEIM_PUBLISH_APPROVAL_TOKEN', ''); vi.restoreAllMocks(); });

test('nothing is sent before the box is ticked, and then the confirmed state and agent are sent', async () => {
  setCredentialProfile('PROJECT_APPROVAL_TOKEN', 'key');
  const send = vi.spyOn(agenticAPI.changeIntelligence, 'requestProcessing').mockResolvedValue({ data: { requested_by: 'Reviewer', agent_label: 'Solution recommendation agent', poll_seconds: 120 } });
  render(<ProcessRequestCard action={action} />);
  expect(button()).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(button());
  expect(await screen.findByRole('status')).toHaveTextContent('Requested by Reviewer');
  expect(send).toHaveBeenCalledTimes(1);
  expect(send).toHaveBeenCalledWith('CAPA', '0000010011', { agent: 'solution', state: 'Plan', reviewed: true }, 'key');
  expect(screen.queryByRole('button')).not.toBeInTheDocument();
});

test('without approval access nothing is sent', async () => {
  const send = vi.spyOn(agenticAPI.changeIntelligence, 'requestProcessing');
  render(<ProcessRequestCard action={action} />);
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(button());
  expect(await screen.findByRole('alert')).toHaveTextContent('Connect approval access');
  expect(send).not.toHaveBeenCalled();
});
