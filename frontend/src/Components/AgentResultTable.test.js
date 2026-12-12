import React from 'react';
import { render, screen, fireEvent, within } from '@testing-library/react';
import AgentResultTable from './AgentResultTable';

const node = properties => ({ elementId: '4:x:1', labels: ['individual'], properties });

test('shows graph records as readable columns', () => {
  render(<AgentResultTable result={{ nodes: [
    node({ label: 'Bearing 6206', rdf_types: ['http://www.w3.org/2002/07/owl#NamedIndividual', 'https://eif-dt.example/ChangeRequest'], partNumber: 'BRG-1', externalId: 'X:BRG-1', status: 'RELEASED' }),
    node({ label: 'Fit check', rdf_types: ['https://eif-dt.example/PMIAnnotation'], engineeringApproved: 'false', externalId: 'REQ-1' }),
  ] }} />);
  const rows = within(screen.getByRole('table', { name: 'Records found' })).getAllByRole('row').map(row => [...row.children].map(cell => cell.textContent));
  expect(rows).toEqual([
    ['Name', 'Type', 'Number', 'Status'],
    ['Bearing 6206', 'Change Request', 'BRG-1', 'RELEASED'],
    ['Fit check', 'PMI Annotation', 'REQ-1', 'Not approved for engineering'],
  ]);
});

test('BOM lines show level, quantity and parent', () => {
  render(<AgentResultTable result={{ results: [{ level: 1, parent: 'ASM-1', quantity: 4, unit: 'each', partNumber: 'NUT-1', name: 'Nut', type: 'Part', view: 'Design' }] }} />);
  expect(screen.getAllByRole('columnheader').map(cell => cell.textContent)).toEqual(['Level', 'Name', 'Type', 'Number', 'Quantity', 'Used in', 'View']);
  expect(screen.getAllByRole('cell').map(cell => cell.textContent)).toEqual(['1', 'Nut', 'Part', 'NUT-1', '4 each', 'ASM-1', 'Design']);
});

test('long results start with ten rows and expand', () => {
  render(<AgentResultTable result={{ nodes: Array.from({ length: 12 }, (_, i) => node({ label: `Part ${i}` })) }} />);
  expect(screen.getAllByRole('row')).toHaveLength(11);
  fireEvent.click(screen.getByText('Show all 12 records'));
  expect(screen.getAllByRole('row')).toHaveLength(13);
  fireEvent.click(screen.getByText('Show first 10'));
  expect(screen.getAllByRole('row')).toHaveLength(11);
});

test.each([[{ answer: 'text' }], [{ nodes: [] }], [{ results: [{ id: 'a' }, null] }], [null]])('no table without named records', result => {
  render(<AgentResultTable result={result} />);
  expect(screen.queryByRole('table')).toBeNull();
});
