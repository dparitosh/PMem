import React, { useEffect, useMemo, useRef, useState } from 'react';
import EChartPanel from './EChartPanel';
import { agenticClient } from '../services/agenticApi';
import { buildSemanticServiceUrl } from '../config';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import './MemoryInsights.css';

const SESSION_EVENTS = ['eif:credentials-changed', 'eif:credentials-cleared', 'eif:session-replaced', 'eif:session-expired'];
const KINDS = { CAPA: 'CAPA', NC: 'Nonconformance', PR: 'Problem report', CR: 'Change' };
const STATUS = { supported: 'Supported by evidence', possible: 'Possible, needs a check', 'ruled out': 'Ruled out' };
const SERIES = [['supported', STATUS.supported, '#007993'], ['possible', STATUS.possible, '#e0a100'], ['ruled_out', STATUS['ruled out'], '#8a99a8']];
const REPORT = { approved: 'Closing report approved', 'awaiting approval': 'Closing report awaiting approval', 'not accepted': 'Closing report failed its checks' };
const capital = text => text ? text.charAt(0).toUpperCase() + text.slice(1) : text;
// Agents often repeat the action type at the start of the title.
const withoutPrefix = title => title.replace(/^(containment|correction|corrective( action)?|prevention|preventive( action)?)\s*:\s*/i, '');
const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
const label = row => row.number.startsWith(`${row.kind}-`) && row.kind === 'CAPA' ? row.number : `${KINDS[row.kind] || row.kind} ${row.number}`;

export function causeOption(categories) {
  if (!categories?.length) return null;
  const rows = [...categories].reverse();
  return { grid: { left: 12, right: 24, top: 36, bottom: 8, containLabel: true }, legend: { top: 0, left: 0 },
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } }, xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', data: rows.map(row => capital(row.category)) },
    series: SERIES.map(([key, name, color]) => ({ type: 'bar', stack: 'causes', name, itemStyle: { color }, barMaxWidth: 22, data: rows.map(row => row[key]) })) };
}

// The one-line answer a reader needs before opening a record.
export function headline(row) {
  const supported = row.causes.filter(cause => cause.status === 'supported');
  const chosen = supported.find(cause => cause.id === row.occurrence_cause) || supported[0];
  if (chosen) return `${row.cause_confirmed ? 'Confirmed cause' : 'Most likely cause'}: ${chosen.statement}`;
  if (row.causes.length) return `No cause is supported by evidence yet. ${plural(row.causes.length, 'possible cause')} to check.`;
  return 'No accepted cause analysis.';
}

function RecordCard({ row }) {
  return <article className="memory-insights__record">
    <header><div><h4>{label(row)}{row.title && <span> · {row.title}</span>}</h4>
      <p>{headline(row)}</p></div>
      <span className="memory-insights__date">{row.updated_at && new Date(row.updated_at).toLocaleDateString([], { dateStyle: 'medium' })}</span></header>
    <p className="memory-insights__facts">{[row.state && `State when analysed: ${row.state}`, row.parts.length ? `Parts: ${row.parts.join(', ')}` : 'No parts linked', row.actions.length ? plural(row.actions.length, 'proposed action') : 'No accepted actions', REPORT[row.report]].filter(Boolean).join(' · ')}</p>
    <details><summary>See causes, actions and missing evidence</summary>
      {row.causes.length > 0 && <><h5>Causes considered</h5><ul>{row.causes.map((cause, index) => <li key={cause.id || index}><strong>{STATUS[cause.status] || capital(cause.status)}</strong> ({cause.category}): {cause.statement}{cause.status !== 'ruled out' && cause.check && <div className="memory-insights__muted">To check: {cause.check}</div>}</li>)}</ul></>}
      {row.actions.length > 0 ? <><h5>Proposed actions</h5><ul>{row.actions.map((action, index) => <li key={index}><strong>{capital(action.type)}</strong>: {withoutPrefix(action.title)}{action.recommended && ' (recommended)'}{action.parts.length > 0 && <div className="memory-insights__muted">Parts: {action.parts.join(', ')}</div>}</li>)}</ul></>
        : row.solution_rejected && <p>The proposed solution failed its checks, so it is not shown.</p>}
      {row.missing_evidence.length > 0 && <><h5>Evidence still missing</h5><ul>{row.missing_evidence.map(text => <li key={text}>{text}</li>)}</ul></>}
    </details>
  </article>;
}

export default function MemoryInsights() {
  const [data, setData] = useState(null), [error, setError] = useState(''), [revision, setRevision] = useState(0);
  const [search, setSearch] = useState(''), [category, setCategory] = useState(''), [part, setPart] = useState('');
  useEffect(() => {
    const controller = new AbortController(); setData(null); setError('');
    const reset = () => { controller.abort(); setRevision(value => value + 1); };
    SESSION_EVENTS.forEach(name => window.addEventListener(name, reset));
    agenticClient.get(buildSemanticServiceUrl('agentic', '/api/v1/memory/insights'), { signal: controller.signal, timeout: 20000 }).then(({ data: value }) => {
      if (controller.signal.aborted) return;
      if (!Array.isArray(value?.records) || !value.totals) throw new Error('The service returned an invalid insight report.');
      setData(value);
    }).catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure, 'Insights are unavailable.')); });
    return () => { controller.abort(); SESSION_EVENTS.forEach(name => window.removeEventListener(name, reset)); };
  }, [revision]);
  const list = useRef(null);
  // The records sit below the patterns, so bring them into view when a pattern is selected.
  useEffect(() => { if (category || part) list.current?.scrollIntoView?.({ behavior: 'smooth', block: 'start' }); }, [category, part]);
  const option = useMemo(() => causeOption(data?.cause_categories), [data]);
  const rows = useMemo(() => (data?.records || []).filter(row => (!category || row.causes.some(cause => cause.category === category)) && (!part || row.parts.includes(part))
    && `${label(row)} ${row.title} ${row.parts.join(' ')} ${row.causes.map(cause => cause.statement).join(' ')}`.toLowerCase().includes(search.trim().toLowerCase())), [data, category, part, search]);
  if (error) return <div role="alert"><p>{error}</p><button type="button" className="eif-button" onClick={() => setRevision(value => value + 1)}>Try again</button></div>;
  if (!data) return <p role="status">Reading what EIF has learned…</p>;
  const { totals } = data;
  if (!totals.records) return <p>Nothing learned yet. When an agent analyses a CAPA, nonconformance or problem report, its causes and actions appear here.</p>;
  const filtered = category || part || search;
  return <section className="memory-insights" aria-label="Learned from quality records">
    <p className="memory-insights__intro">Results EIF agents kept from past CAPAs, nonconformances and problem reports. They are proposals until a person confirms them.</p>
    <dl className="memory-insights__totals">
      <div><dd>{totals.records}</dd><dt>quality records analysed</dt></div>
      <div><dd>{totals.supported_causes} of {totals.causes}</dd><dt>causes supported by evidence</dt></div>
      <div><dd>{totals.confirmed_causes}</dd><dt>causes confirmed by a person</dt></div>
      <div><dd>{totals.actions}</dd><dt>actions proposed</dt></div>
      <div><dd>{totals.approved_lessons}</dd><dt>lessons approved for reuse</dt></div>
    </dl>
    <div className="memory-insights__patterns">
      <div><EChartPanel title="What usually causes problems?" description="Causes considered across all records. Select a bar to see its records." option={option} onSelect={params => setCategory(String(params.name).toLowerCase())} emptyMessage="No causes are recorded yet." /></div>
      <section aria-label="Parts with repeated problems"><h3>Which parts keep having problems?</h3>
        {data.recurring_parts.length ? <><p className="memory-insights__muted">Parts named in more than one record. Select one to see its records.</p><ul>{data.recurring_parts.map(item => <li key={item.part}><button type="button" aria-pressed={part === item.part} onClick={() => setPart(part === item.part ? '' : item.part)}><strong>{item.part}</strong><span>{item.records.length} records</span></button></li>)}</ul></> : <p>No part appears in more than one record.</p>}
      </section>
      <section aria-label="Approved lessons"><h3>What can be reused?</h3>
        {data.lessons.length ? <ul>{data.lessons.map(item => <li key={`${item.source}${item.lesson}`}>{item.lesson}<div className="memory-insights__muted">From {item.source}, for {item.parts.join(', ')}. Approved by {item.approved_by}.</div></li>)}</ul>
          : <p>No lesson is approved yet. Lessons come from CAPA and change closing reports; once a reviewer approves one, EIF uses it in later analyses of the same parts.{totals.reports_awaiting_approval > 0 && ` ${plural(totals.reports_awaiting_approval, 'closing report is', 'closing reports are')} awaiting approval.`}</p>}
      </section>
    </div>
    <div className="memory-insights__list" ref={list}><h3>What was found in each record?</h3>
      <label>Find a record<input type="search" value={search} onChange={event => setSearch(event.target.value)} placeholder="Number, part or cause" /></label></div>
    <p role="status" className="memory-insights__muted">{filtered ? `${rows.length} of ${totals.records} records` : `${totals.records} records, newest first`}{category && ` · cause type: ${category}`}{part && ` · part: ${part}`} {filtered && <button type="button" className="memory-insights__clear" onClick={() => { setSearch(''); setCategory(''); setPart(''); }}>Show all</button>}</p>
    {rows.map(row => <RecordCard key={`${row.kind}:${row.number}`} row={row} />)}
    {!rows.length && <p>No record matches.</p>}
  </section>;
}
