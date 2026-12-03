import { ProcessFlowTimeline } from "./RecommendationVisuals.js";
import { ResultTabBar } from "./RecommendationPrimitives.js";
import React, { useState } from "react";
import EChartPanel from "../../Components/EChartPanel";
import '../../pages/GoldenConfigPage.css';
import '../../pages/ChangeImpactPage.css';

function Table({ caption, head, rows, empty }) {
  if (!rows.length) return <p className="eif-panel__meta">{empty}</p>;
  return <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
    <caption>{caption}</caption>
    <thead><tr>{head.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => j === 0 ? <th key={j} scope="row">{cell}</th> : <td key={j}>{cell}</td>)}</tr>)}</tbody>
  </table></div>;
}

const ManufacturingResult = ({ data }) => {
  const [tab, setTab] = useState('overview');
  if (data.message && !data.part) return <p className="eif-panel__meta">{data.message}</p>;
  const pt = data.part || {};
  const summary = data.process_summary || {};
  const direct = data.direct_processes || [];
  const instancesAssessed = data.assessment?.process_instances === 'assessed' || data.process_instances?.length > 0;
  const relatedAssessed = data.assessment?.related_processes === 'assessed' || data.related_part_processes?.length > 0;
  const types = Object.entries(summary.by_type || {});
  const tabs = [
    { id: 'overview', label: 'Overview' },
    { id: 'direct', label: 'Direct Processes', count: direct.length },
    { id: 'instances', label: 'Process Instances', count: instancesAssessed ? data.process_instances?.length || 0 : undefined },
    { id: 'related', label: 'Related Processes', count: relatedAssessed ? data.related_part_processes?.length || 0 : undefined },
    { id: 'summary', label: 'Type Summary' },
  ];
  const verdict = direct.length ? ['Process context recorded', 'good'] : ['No process recorded', 'warn'];
  return <div className="change-impact__result">
    {data.coverage?.limit_reached && <p role="status">The neighbor limit was reached. These process results cover only the inspected graph slice; narrow the scope to investigate further.</p>}
    {data.message && <p role="status">{data.message}</p>}
    <section className="ci-decision" aria-label="Process summary">
      <header className="ci-decision__head">
        <div><span className="eif-panel__meta">Process summary</span><h3>Processes for: {pt.name}</h3>
          {pt.source_tag && <details><summary>Source provenance</summary><span className="eif-panel__meta">{pt.source_tag}</span></details>}</div>
        <span className={`ci-verdict ci-verdict--${verdict[1]}`}>{verdict[0]}</span>
      </header>
      <div className="ci-decision__grid">
        <div className="ci-decision__card"><h4>Operations on this part</h4>
          <ul className="ci-reasons">{direct.slice(0, 4).map((p, i) => <li key={i}>{p.process_name || p.name}</li>)}{!direct.length && <li>None recorded</li>}</ul></div>
        <div className="ci-decision__card"><h4>Process types</h4>
          <ul className="ci-reasons">{types.slice(0, 4).map(([type, procs]) => <li key={type}>{type}: {procs.length}</li>)}{!types.length && <li>Not assessed</li>}</ul></div>
      </div>
      <p className="ci-next"><strong>Next step:</strong> {direct.length ? 'Confirm each operation, its sequence and the part revision it applies to before changing the part.' : 'Link the part to its routing in the manufacturing system before assessing readiness.'}</p>
    </section>
    <div className="ci-kpis" role="list" aria-label="Process context at a glance">
      {[['Direct', summary.total_direct || direct.length], ['Instances', instancesAssessed ? summary.total_instances ?? data.process_instances?.length ?? 0 : 'Not assessed'],
        ['Related', relatedAssessed ? summary.total_related ?? data.related_part_processes?.length ?? 0 : 'Not assessed'], ['Process types', types.length || 'Not assessed']].map(([label, value]) =>
        <div key={label} role="listitem" className="ci-kpi"><strong>{value}</strong><span>{label}</span></div>)}
    </div>
    <EChartPanel title="Recorded process links" description="Select a bar to open its process list." height={200}
      option={{ tooltip: {}, grid: { left: 8, right: 24, top: 16, bottom: 8, containLabel: true }, xAxis: { type: 'category', data: ['Direct', 'Instances', 'Related', ...types.map(([t]) => t)] },
        yAxis: { type: 'value', minInterval: 1 }, series: [{ type: 'bar', barMaxWidth: 36, label: { show: true, position: 'top' },
          data: [direct.length, data.process_instances?.length || 0, data.related_part_processes?.length || 0, ...types.map(([, procs]) => procs.length)].map((value, i) => ({ value, itemStyle: { color: i < 3 ? '#005a9c' : '#4e87cf' } })) }] }}
      onSelect={params => setTab(['direct', 'instances', 'related'][params.dataIndex] || 'summary')} />
    <ResultTabBar tabs={tabs} active={tab} onChange={setTab}>
      {tab === 'overview' && <ProcessFlowTimeline data={data} />}
      {tab === 'direct' && <Table caption="Processes recorded for this part" head={['Process', 'Source', 'File']} empty="No direct processes."
        rows={direct.map(p => [p.process_name, p.source_tag || '—', p.file_name || '—'])} />}
      {tab === 'instances' && <Table caption="Process instances" head={['Instance', 'Source', 'References']}
        empty={instancesAssessed ? 'No process instances found in the assessed scope.' : 'Process instances are not assessed by this analysis. Direct processes cover recorded neighbors only.'}
        rows={(data.process_instances || []).map(p => [p.name, p.source_tag || '—', p.references_instance || '—'])} />}
      {tab === 'related' && <Table caption="Processes of related parts" head={['Process', 'For part', 'Relation']}
        empty={relatedAssessed ? 'No related processes found in the assessed scope.' : 'Related processes are not assessed by this analysis. Direct processes cover recorded neighbors only.'}
        rows={(data.related_part_processes || []).map(p => [p.process_name, p.part_name || '—', p.relation || '—'])} />}
      {tab === 'summary' && <Table caption="Processes by type" head={['Type', 'Processes', 'Names']} empty="Process type summary is not assessed by this analysis."
        rows={types.map(([type, procs]) => [type, procs.length, procs.map(p => p.process_name || p.name).filter(Boolean).join(', ')])} />}
    </ResultTabBar>
  </div>;
};

export { ManufacturingResult };
