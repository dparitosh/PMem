import { ResultTabBar } from "./RecommendationPrimitives.js";
import React, { useMemo, useState } from "react";
import EChartPanel from "../../Components/EChartPanel";
import '../../pages/GoldenConfigPage.css';
import '../../pages/ChangeImpactPage.css';

const blocked = part => (Array.isArray(part.conflicts) && part.conflicts.length > 0) || part.compatibility === 'conflicting_evidence';
const unproven = part => !blocked(part) && part.compatibility === 'insufficient_evidence';
const score = value => (typeof value === 'number' ? Math.round(value) : '—');

const SimilarPartsResult = ({ data }) => {
  const [tab, setTab] = useState('overview');
  if (data.message && !data.source_part) return <p className="eif-panel__meta">{data.message}</p>;
  const sp = data.source_part || {};
  const parts = data.similar_parts || [];
  const open = parts.filter(part => !blocked(part) && !unproven(part));
  const best = [...open].sort((a, b) => (b.similarity_score || 0) - (a.similarity_score || 0))[0];
  const typeMatches = parts.filter(p => p.type_match ?? p.score_evidence?.graph_type_match).length;
  const shared = parts.some(p => typeof p.shared_assembly === 'boolean') ? parts.filter(p => p.shared_assembly).length : '—';
  const verdict = !parts.length ? ['No candidates found', 'muted'] : best ? ['Reuse candidate to review', 'good'] : ['No reusable part yet', 'warn'];
  const tabs = [{ id: 'overview', label: 'Overview' }, { id: 'results', label: 'Similar Parts', count: parts.length }, { id: 'properties', label: 'Property comparison' }];
  const chart = useMemo(() => parts.length ? {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    grid: { left: 8, right: 40, top: 8, bottom: 8, containLabel: true },
    xAxis: { type: 'value', max: 100 },
    yAxis: { type: 'category', inverse: true, data: parts.map(p => p.name), axisLabel: { width: 260, overflow: 'truncate' } },
    series: [{ type: 'bar', barMaxWidth: 22, label: { show: true, position: 'right', formatter: ({ value }) => Math.round(value) },
      data: parts.map(p => ({ value: p.similarity_score || 0, nodeId: p.node_id, itemStyle: { color: blocked(p) ? '#b42318' : p === best ? '#176b45' : unproven(p) ? '#6b7785' : '#005a9c' } })) }],
  } : null, [parts, best]);
  const openInGraph = params => { const part = parts[params.dataIndex]; if (part?.node_id) window.location.hash = '#/graph?' + new URLSearchParams({ node_id: part.node_id, ...(part.ontology_id ? { ontology_id: part.ontology_id } : {}) }).toString(); };
  const comparisons = parts.flatMap(p => (p.engineering_comparisons || []).map(item => ({ part: p, item })));
  const value = list => (Array.isArray(list) && list.length ? list.join('; ') : 'Not recorded');
  const tone = status => ({ match: 'pass', conflict: 'fail' }[status] || 'unknown');
  return <div className="change-impact__result">
    <section className="ci-decision" aria-label="Reuse summary">
      <header className="ci-decision__head">
        <div><span className="eif-panel__meta">Reuse summary</span><h3>Similar parts to: {sp.name}</h3></div>
        <span className={`ci-verdict ci-verdict--${verdict[1]}`}>{verdict[0]}</span>
      </header>
      <div className="ci-decision__grid">
        <div className="ci-decision__card"><h4>Best candidate</h4>
          {best ? <><p className="ci-big">{best.name}</p><p className="eif-panel__meta">Match score {score(best.similarity_score)} · {best.score_evidence?.engineering_assessed ?? 0} of {best.engineering_comparisons?.length ?? 0} properties compared</p></> : <p className="eif-panel__meta">{parts.length ? 'No part matches on a recorded engineering characteristic without a conflict.' : 'No comparable part was found.'}</p>}</div>
        <div className="ci-decision__card"><h4>Held by conflicts</h4>
          <ul className="ci-attention">{parts.filter(blocked).slice(0, 4).map(part => <li key={part.node_id || part.name}><span className="ci-chip ci-chip--fail">{(part.conflicts || []).join(', ') || 'Conflict'}</span> {part.name}</li>)}
            {!parts.some(blocked) && <li>None</li>}</ul></div>
      </div>
      <p className="ci-next"><strong>Next step:</strong> {best ? `Compare ${best.name} property by property, then raise a substitution request for engineering approval.` : 'Resolve the recorded conflicts, record the missing properties or widen the search before proposing reuse.'}</p>
    </section>
    <div className="ci-kpis" role="list" aria-label="Reuse at a glance">
      {[['Parts compared', parts.length], ['Candidates to review', open.length], ['Type match', typeMatches], ['Shared assembly', shared]].map(([label, v]) =>
        <div key={label} role="listitem" className="ci-kpi"><strong>{v}</strong><span>{label}</span></div>)}
    </div>
    <EChartPanel title="Match score by candidate" description="Green: best reusable candidate. Red: held by conflicting evidence. Grey: not enough evidence. Select a bar to open the part in the knowledge graph." option={chart} onSelect={openInGraph} height={Math.max(180, parts.length * 44)} />
    {data.coverage?.limit_reached && <p role="status">The candidate limit was reached. Ranking covers only the inspected candidate slice; narrow the ontology scope before deciding on reuse.</p>}
    <ResultTabBar tabs={tabs} active={tab} onChange={setTab}>
      {tab === 'overview' && <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
        <caption>How candidates are ranked</caption>
        <tbody>
          <tr><th scope="row" style={{ width: 180 }}>Scope</th><td>{data.ranking_scope || 'Typed engineering candidates in the selected ontology.'}</td></tr>
          <tr><th scope="row">Decision rule</th><td>Missing evidence and a matching revision letter earn no points. Any property conflict holds reuse until engineering resolves it. A match score is not interchangeability approval.</td></tr>
          {sp.source_tag && <tr><th scope="row">Source</th><td>{sp.source_tag}</td></tr>}
        </tbody></table></div>}
      {tab === 'results' && (parts.length ? <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
        <caption>Candidates ranked by match score</caption>
        <thead><tr><th scope="col">Part</th><th scope="col">Match score</th><th scope="col">Properties compared</th><th scope="col">Result</th><th scope="col">Recommended action</th></tr></thead>
        <tbody>{parts.map((p, i) => <tr key={p.node_id || i} className={p === best ? 'is-cutover' : ''}>
          <th scope="row">{p.name}{p.revision && <><br /><span className="eif-panel__meta">Revision {p.revision}</span></>}
            <details><summary>Record identity and source</summary><dl><dt>Identity</dt><dd>{p.node_id || 'Not supplied'}</dd><dt>Source</dt><dd>{p.ontology_id || p.source_ontology || p.source_tag || 'Not supplied'}</dd></dl></details></th>
          <td>{score(p.similarity_score)}</td>
          <td>{p.score_evidence?.engineering_assessed ?? 0} of {p.engineering_comparisons?.length ?? 0}</td>
          <td><span className={`golden-config__outcome golden-config__outcome--${blocked(p) ? 'fail' : unproven(p) ? 'unknown' : 'pass'}`}>{blocked(p) ? `Conflicts: ${(p.conflicts || []).join(', ') || 'recorded'}` : unproven(p) ? 'Not enough evidence' : 'No conflicts'}</span></td>
          <td>{blocked(p) ? 'Do not substitute; resolve the conflicts.' : unproven(p) ? 'Not a candidate until a matching characteristic is recorded.' : 'Review properties before considering reuse.'}</td>
        </tr>)}</tbody></table></div> : <p className="eif-panel__meta">No matches found.</p>)}
      {tab === 'properties' && (comparisons.length ? <div className="golden-config__table-wrap"><table className="golden-config__table ci-table">
        <caption>Engineering properties: reference part {sp.name} against each candidate</caption>
        <thead><tr><th scope="col">Candidate</th><th scope="col">Property</th><th scope="col">Reference part</th><th scope="col">Candidate value</th><th scope="col">Finding</th></tr></thead>
        <tbody>{comparisons.map(({ part, item }, i) => <tr key={i}>
          <th scope="row">{part.name}</th><td>{item.property}</td><td>{value(item.source)}</td><td>{value(item.candidate)}</td>
          <td><span className={`golden-config__outcome golden-config__outcome--${tone(item.status)}`}>{item.status}</span> <span className="eif-panel__meta">{item.reason}</span></td>
        </tr>)}</tbody></table>
        <p className="eif-panel__meta">{parts.map(p => `${p.name}: assembly compatibility ${p.shared_assembly == null ? 'Not assessed' : String(p.shared_assembly)}`).join(' · ')}</p></div>
        : <p className="eif-panel__meta">Not assessed</p>)}
    </ResultTabBar>
  </div>;
};

export { SimilarPartsResult };
