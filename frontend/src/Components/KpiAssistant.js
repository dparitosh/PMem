import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import EChartPanel from './EChartPanel';
import { agenticClient } from '../services/agenticApi';
import { dataPipelineAPI } from '../services/apiClient';
import { buildSemanticServiceUrl } from '../config';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import './KpiAssistant.css';

const EXAMPLES = ['How many change requests are awaiting review?', 'How long does authorization take on average, and what is the trend?',
  'Which checks are not met?', 'Which agent is used the most?'];
const SESSION_EVENTS = ['eif:credentials-changed', 'eif:credentials-cleared', 'eif:session-replaced', 'eif:session-expired'];
export const amount = (value, unit) => {
  if (value === null || value === undefined) return 'Not recorded';
  const text = value !== 0 && Math.abs(value) < 0.01 ? 'under 0.01' : Number(value).toLocaleString('en', { maximumFractionDigits: 2 });
  return unit === 'count' ? text : `${text} ${unit}`;
};
const when = value => new Date(value).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
const grid = { left: 12, right: 24, top: 24, bottom: 8, containLabel: true };

// Lines for a duration over time, bars for counts per day.
export function historyOption(kpi) {
  const points = kpi.history?.points || [];
  if (!points.length) return null;
  const counted = kpi.unit === 'count';
  return { grid, tooltip: { trigger: 'axis', valueFormatter: value => amount(value, kpi.unit) },
    xAxis: { type: 'category', data: points.map(point => point.day) },
    yAxis: { type: 'value', ...(counted ? { minInterval: 1 } : { name: kpi.unit }) },
    series: [{ type: counted ? 'bar' : 'line', name: kpi.name, data: points.map(point => point.value), barMaxWidth: 36, symbolSize: 8 }] };
}
export function snapshotOption(kpi) {
  const points = kpi.snapshots || [];
  if (points.length < 2) return null;
  return { grid, tooltip: { trigger: 'axis', valueFormatter: value => amount(value, kpi.unit) },
    xAxis: { type: 'category', data: points.map(point => when(point.at)) }, yAxis: { type: 'value' },
    series: [{ type: 'line', name: kpi.name, data: points.map(point => point.value), symbolSize: 8 }] };
}
export function breakdownOption(item) {
  if (!item.groups?.length) return null;
  const rows = [...item.groups].reverse();
  return { grid, tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } }, xAxis: { type: 'value', minInterval: 1 },
    yAxis: { type: 'category', data: rows.map(row => row.name), axisLabel: { width: 150, overflow: 'truncate' } },
    series: [{ type: 'bar', name: item.record, data: rows.map(row => row.count), barMaxWidth: 22, label: { show: true, position: 'right' } }] };
}
export const breakdownTitle = item => / (by|per) /.test(item.name) ? item.name : `${item.record} by ${item.name.toLowerCase()}`;

function ChartData({ columns, rows }) {
  return <details className="kpi-chart-data"><summary>Show the figures</summary><table>
    <thead><tr>{columns.map(name => <th key={name}>{name}</th>)}</tr></thead>
    <tbody>{rows.map(row => <tr key={row[0]}>{row.map((cell, index) => <td key={index}>{cell}</td>)}</tr>)}</tbody></table></details>;
}

function KpiCharts({ kpi }) {
  const history = useMemo(() => historyOption(kpi), [kpi]), snapshots = useMemo(() => snapshotOption(kpi), [kpi]);
  if (!history && !snapshots) return <p className="kpi-assistant__note">{kpi.name}: no daily history is recorded, and this is the only snapshot so far.</p>;
  return <>
    {history && <div><EChartPanel title={`${kpi.name} per day`} description={`By day ${kpi.history.by.toLowerCase()} (UTC)${kpi.history.limited ? ', latest 366 days' : ''}.`} option={history} />
      <ChartData columns={['Day', kpi.name]} rows={kpi.history.points.map(point => [point.day, amount(point.value, kpi.unit)])} /></div>}
    {snapshots && <div><EChartPanel title={`${kpi.name} between snapshots`} description="Recorded value each time the reporting data was prepared." option={snapshots} />
      <ChartData columns={['Snapshot', kpi.name]} rows={kpi.snapshots.map(point => [when(point.at), amount(point.value, kpi.unit)])} /></div>}
  </>;
}

function BreakdownChart({ item }) {
  const option = useMemo(() => breakdownOption(item), [item]);
  const named = item.groups.some(group => group.records?.length);
  return <div><EChartPanel title={breakdownTitle(item)} description={item.limited ? 'Largest groups only.' : 'All records in this report.'} option={option} />
    <ChartData columns={['Group', 'Records', ...(named ? ['Names'] : [])]} rows={item.groups.map(group => [group.name, group.count, ...(named ? [(group.records || []).join('; ')] : [])])} /></div>;
}

export default function KpiAssistant() {
  const [marts, setMarts] = useState({ loading: true, rows: [] }), [selected, setSelected] = useState('');
  const [report, setReport] = useState(null), [error, setError] = useState(''), [metric, setMetric] = useState('');
  const [question, setQuestion] = useState(''), [answer, setAnswer] = useState(null), [asking, setAsking] = useState(false), [askError, setAskError] = useState('');
  const [revision, setRevision] = useState(0);
  const request = useRef(null);
  useEffect(() => {
    const reset = () => { request.current?.abort(); setAnswer(null); setAsking(false); setAskError(''); setReport(null); setRevision(value => value + 1); };
    SESSION_EVENTS.forEach(name => window.addEventListener(name, reset));
    return () => { request.current?.abort(); SESSION_EVENTS.forEach(name => window.removeEventListener(name, reset)); };
  }, []);
  useEffect(() => {
    const controller = new AbortController(); setMarts({ loading: true, rows: [] }); setError('');
    dataPipelineAPI.marts({ signal: controller.signal }).then(({ data }) => {
      if (controller.signal.aborted) return;
      const latest = new Map();
      data.marts.filter(mart => mart.model_status === 'approved').forEach(mart => { if (!latest.has(mart.model_name)) latest.set(mart.model_name, mart); });
      const rows = [...latest.values()];
      setMarts({ loading: false, rows }); setSelected(current => rows.some(row => row.mart_id === current) ? current : rows[0]?.mart_id || '');
    }).catch(failure => { if (!controller.signal.aborted) { setMarts({ loading: false, rows: [] }); setError(apiErrorMessage(failure, 'Reporting data is unavailable.')); } });
    return () => controller.abort();
  }, [revision]);
  useEffect(() => {
    if (!selected) return undefined;
    const controller = new AbortController(); setReport(null); setError('');
    dataPipelineAPI.martReport(selected, { signal: controller.signal }).then(({ data }) => {
      if (controller.signal.aborted) return;
      if (data.mart_id !== selected) throw new Error('The service returned a different report.');
      setReport(data); setMetric((data.kpis.find(kpi => kpi.history) || data.kpis[0])?.name || '');
    }).catch(failure => { if (!controller.signal.aborted) setError(apiErrorMessage(failure, 'This KPI report is unavailable.')); });
    return () => controller.abort();
  }, [selected, revision]);
  const ask = useCallback(async text => {
    request.current?.abort(); const controller = new AbortController(); request.current = controller;
    setQuestion(text); setAsking(true); setAnswer(null); setAskError('');
    try {
      const { data } = await agenticClient.post(buildSemanticServiceUrl('agentic', '/api/v1/kpi-answers'), { question: text.trim() }, { signal: controller.signal });
      if (!Array.isArray(data?.lines) || !Array.isArray(data.metrics) || !Array.isArray(data.notes)) throw new Error('Invalid KPI answer.');
      if (!controller.signal.aborted) setAnswer(data);
    } catch (failure) { if (!controller.signal.aborted) setAskError(apiErrorMessage(failure, 'The KPI question could not be answered.')); }
    finally { if (!controller.signal.aborted) setAsking(false); }
  }, []);
  const kpi = report?.kpis.find(item => item.name === metric);
  const sources = [...new Map((answer?.metrics || []).map(item => [item.source.mart_id, item.source])).values()];
  return <section className="kpi-assistant" aria-label="KPI Decision Assistant">
    <div className="kpi-assistant__ask">
      <h3>KPI Decision Assistant</h3>
      <p className="kpi-assistant__note">Ask about recorded KPIs and their history. Figures come from approved reporting data; the assistant chooses the metric and never calculates its own.</p>
      <form onSubmit={event => { event.preventDefault(); if (question.trim().length >= 3) ask(question); }}>
        <label>Your question<input value={question} maxLength={1000} onChange={event => setQuestion(event.target.value)} placeholder="For example: how many changes are awaiting review?" /></label>
        <button type="submit" className="eif-button" disabled={asking || question.trim().length < 3}>{asking ? 'Reading the reports…' : 'Ask'}</button>
      </form>
      <div className="kpi-assistant__examples" aria-label="Example questions">{EXAMPLES.map(text => <button key={text} type="button" disabled={asking} onClick={() => ask(text)}>{text}</button>)}</div>
      {asking && <p role="status" className="kpi-assistant__note">Reading the reports. The first question after a pause can take about a minute while the language model starts.</p>}
      {askError && <p role="alert">{askError}</p>}
      {answer && <div className="kpi-assistant__answer" role="status" aria-label="KPI answer">
        {answer.lines.map(line => <strong key={line}>{line}</strong>)}
        {answer.notes.map(note => <p key={note}>{note}</p>)}
        {answer.metrics.length > 0 && <div className="reports-chart-grid">{answer.metrics.map(item => item.kind === 'kpi'
          ? <KpiCharts key={item.source.mart_id + item.name} kpi={item} /> : <BreakdownChart key={item.source.mart_id + item.record + item.name} item={item} />)}</div>}
        {sources.map(source => <p key={source.mart_id} className="kpi-assistant__note">Source: {source.model_name} {source.model_version}, prepared {when(source.created_at)}. Advisory only.</p>)}
      </div>}
    </div>
    <div className="kpi-assistant__head"><h3>Reports</h3>
      {marts.rows.length > 0 && <label>Report <select aria-label="KPI report" value={selected} onChange={event => setSelected(event.target.value)}>{marts.rows.map(mart => <option key={mart.mart_id} value={mart.mart_id}>{mart.model_name}</option>)}</select></label>}</div>
    {(marts.loading || (selected && !report && !error)) && <p role="status">Loading KPI reports…</p>}
    {error && <p role="alert">{error}</p>}
    {!marts.loading && !error && !marts.rows.length && <p>No approved reporting data yet. Open <a href="#/data-products?view=prepare">Prepare data</a> to create it.</p>}
    {report && <>
      <p className="kpi-assistant__note">{report.scope} Prepared {when(report.created_at)}. {report.note}</p>
      {report.not_assessed.length > 0 && <p className="kpi-assistant__note">Not assessed, no recorded values: {report.not_assessed.join(', ')}.</p>}
      <div className="kpi-tiles" role="group" aria-label="Recorded KPIs">{report.kpis.map(item => <button key={item.name} type="button" aria-pressed={item.name === metric} onClick={() => setMetric(item.name)}>
        <span>{item.name}</span><strong>{amount(item.value, item.unit)}</strong><span>{item.history ? 'Daily history' : 'Total only'}</span></button>)}</div>
      <div className="reports-chart-grid">{kpi && <KpiCharts kpi={kpi} />}{report.breakdowns.map(item => <BreakdownChart key={item.record + item.name} item={item} />)}</div>
    </>}
  </section>;
}
