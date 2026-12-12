import React, { useState } from 'react';

const PREVIEW_ROWS = 10;
const text = (...values) => {
  const value = values.find(item => ['string', 'number'].includes(typeof item) && String(item).trim());
  return value === undefined ? '' : String(value).trim();
};
// "https://.../ChangeRequest" reads as "Change Request"; OWL's own types say nothing to a reader.
const typeName = record => {
  const types = [record.rdf_types].flat().filter(item => typeof item === 'string' && !item.startsWith('http://www.w3.org/'));
  return (types[0] || '').split(/[/#]/).pop().replaceAll('_', ' ').replace(/([a-z\d])([A-Z])|([A-Z])(?=[A-Z][a-z])/g, '$1$3 $2');
};
const approval = value => String(value) === 'false' ? 'Not approved for engineering' : String(value) === 'true' ? 'Approved for engineering' : '';
const COLUMNS = [
  ['Level', record => text(record.level)],
  ['Name', record => text(record.label, record.name, record.title)],
  ['Type', record => typeName(record) || text(record.type)],
  ['Number', record => text(record.partNumber, record.number, record.externalId)],
  ['Quantity', record => text([record.quantity, record.unit].filter(item => item || item === 0).join(' '))],
  ['Used in', record => text(record.parent)],
  ['Revision', record => text(record.revision)],
  ['View', record => text(record.view)],
  ['Status', record => text(record.status, approval(record.engineeringApproved))],
  ['Source', record => text(record.dataOrigin)],
];

const NAME = COLUMNS.findIndex(([name]) => name === 'Name');

export const resultRows = result => [result, result?.results, result?.nodes].find(Array.isArray);

// The records an agent found. Columns no record fills are left out; without names there is nothing readable to show.
export default function AgentResultTable({ result }) {
  const [all, setAll] = useState(false);
  const rows = (resultRows(result) || []).filter(row => row && typeof row === 'object')
    .map(row => { const record = { ...row, ...row.properties }; return COLUMNS.map(([, read]) => read(record)); });
  if (!rows.some(row => row[NAME])) return null;
  const columns = COLUMNS.map(([name], index) => ({ name, index })).filter(({ index }) => rows.some(row => row[index]));
  return <>
    <div style={{ overflowX: 'auto' }}><table className="eif-table" aria-label="Records found">
      <thead><tr>{columns.map(({ name }) => <th key={name} scope="col">{name}</th>)}</tr></thead>
      <tbody>{(all ? rows : rows.slice(0, PREVIEW_ROWS)).map((row, position) => <tr key={position}>{columns.map(({ name, index }) => <td key={name} style={{ overflowWrap: 'break-word' }}>{row[index] || '—'}</td>)}</tr>)}</tbody>
    </table></div>
    {rows.length > PREVIEW_ROWS && <button type="button" aria-expanded={all} onClick={() => setAll(!all)}>{all ? `Show first ${PREVIEW_ROWS}` : `Show all ${rows.length} records`}</button>}
  </>;
}
