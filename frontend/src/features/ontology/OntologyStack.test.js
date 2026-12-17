import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi, test, expect } from 'vitest';

const stack = { registered_total: 13, families: 6, not_placed: [], layers: [
  { id: 'foundation', number: 1, title: 'Industry foundation', purpose: 'Common meaning.', source: 'embedded', ontologies: [{ name: 'DIN EN 61360 property model', version: '2.0.4', status: 'embedded' }] },
  { id: 'application', number: 2, title: 'Application ontology', purpose: 'EIF vocabulary.', source: 'embedded', ontologies: [{ name: 'EIF business core', status: 'embedded', builds_on: 'Industry foundation' }] },
  { id: 'standards', number: 3, title: 'Standards, domain and source-system models', purpose: 'Standards.', source: 'registered',
    ontologies: [{ ontology_id: 'wc-1', family: 'Windchill to AP242 product alignment', standard: 'ISO 10303-242 (AP242)', status: 'draft', history: [{}, {}] }],
    not_registered: [{ name: 'QIF', standard: 'ISO 23952', describes: 'Quality' }] },
  { id: 'business', number: 4, title: 'Business and decision ontologies', purpose: 'Decisions.', source: 'registered',
    ontologies: [{ ontology_id: 'dec-11', family: 'Decision ontology', status: 'approved', classes: 16, history: [{}] }] }] };
vi.mock('../../services/apiClient', () => ({ apiClient: { get: vi.fn(() => Promise.resolve({ data: stack })) } }));

import OntologyStack from './OntologyStack';

test('shows the four layers top first, one current version each, and honest gaps', async () => {
  const onOpen = vi.fn();
  render(<OntologyStack onOpen={onOpen} />);
  const layers = await screen.findAllByRole('region', { name: /^Layer / });
  expect(layers.map(l => l.getAttribute('aria-label'))).toEqual(['Layer 4: Business and decision ontologies',
    'Layer 3: Standards, domain and source-system models', 'Layer 2: Application ontology', 'Layer 1: Industry foundation']);
  expect(screen.getByText('Windchill to AP242 product alignment')).toBeTruthy();
  expect(screen.getByText(/2 earlier versions/)).toBeTruthy();
  expect(screen.getByText('Not registered yet')).toBeTruthy();
  fireEvent.click(screen.getAllByRole('button', { name: 'Open' })[0]);
  expect(onOpen).toHaveBeenCalledWith('dec-11');
});
