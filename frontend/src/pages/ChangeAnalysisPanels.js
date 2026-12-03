import React from 'react';

const RULE_OUTCOME = { PASS: 'Pass', FAIL: 'Fail', UNKNOWN: 'Not enough evidence', NOT_YET_APPLICABLE: 'Later phase' };
const RULE_CLASS = { PASS: 'pass', FAIL: 'fail', UNKNOWN: 'unknown', NOT_YET_APPLICABLE: 'not_applicable' };
const DIMENSION_LABEL = {
  financial: 'Financial', delivery: 'Delivery', quality: 'Quality', capacity: 'Capacity', single_source: 'Single-source dependency',
  subtier_concentration: 'Sub-tier concentration', pcn_eol: 'Change or end-of-life notice', engineering_readiness: 'Engineering readiness',
  compliance: 'Compliance', geopolitical: 'Geopolitical', cybersecurity: 'Cybersecurity', sustainability: 'Sustainability', contractual: 'Contractual liability',
};
const RECOMMENDATION = { BLOCKED: 'Blocked', READY_FOR_SCENARIOS: 'Ready for scenarios' };

export const RULE_GROUPS = [
  ['Scope and data quality', ['R01', 'R07']],
  ['Configuration and conflicts', ['R04', 'R05']],
  ['Sourcing risk', ['R10', 'R11']],
  ['Disposition and cost', ['R02', 'R03', 'R06']],
  ['Approval and execution', ['R08', 'R09']],
];

export function RuleChecks({ rules }) {
  if (!rules) return null;
  const byId = Object.fromEntries(rules.rules.map(rule => [rule.rule, rule]));
  const grouped = RULE_GROUPS.map(([label, ids]) => [label, ids.map(id => byId[id]).filter(Boolean)]).filter(([, items]) => items.length);
  const known = new Set(RULE_GROUPS.flatMap(([, ids]) => ids));
  const other = rules.rules.filter(rule => !known.has(rule.rule));
  if (other.length) grouped.push(['Other', other]);
  return <section className="change-impact__rules" aria-label="Rule checks">
    <div className="golden-config__gate">
      <span className={`golden-config__gate-badge golden-config__gate-badge--${rules.release_recommendation === 'BLOCKED' ? 'no_go' : 'go'}`}>
        {RECOMMENDATION[rules.release_recommendation] || rules.release_recommendation}
      </span>
      <div>
        <strong>Rule checks R01–R11</strong>
        <p className="change-impact__chips">
          <span className="ci-chip ci-chip--pass">{rules.counts.PASS} pass</span>
          <span className="ci-chip ci-chip--fail">{rules.counts.FAIL} fail</span>
          <span className="ci-chip ci-chip--unknown">{rules.counts.UNKNOWN} not enough evidence</span>
          <span className="ci-chip ci-chip--muted">{rules.counts.NOT_YET_APPLICABLE} later phase</span>
        </p>
      </div>
    </div>
    <div className="ci-groups">{grouped.map(([label, items]) => {
      const worst = items.some(r => r.outcome === 'FAIL') ? 'fail' : items.some(r => r.outcome === 'UNKNOWN') ? 'unknown' : items.every(r => r.outcome === 'NOT_YET_APPLICABLE') ? 'muted' : 'pass';
      return <section key={label} className={`ci-group ci-group--${worst}`} aria-label={label}>
        <h5>{label}</h5>
        <ul className="ci-rule-list">{items.map(rule => <li key={rule.rule}>
          <div className="ci-rule-head">
            <span className={`golden-config__outcome golden-config__outcome--${RULE_CLASS[rule.outcome] || 'unknown'}`}>{RULE_OUTCOME[rule.outcome] || rule.outcome}</span>
            <strong>{rule.rule}</strong> <span>{rule.statement}</span>
          </div>
          <p className="ci-rule-finding">{rule.explanation}</p>
          {rule.evidence.length > 0 && <details><summary>Evidence ({rule.evidence.length})</summary><ul className="change-impact__evidence">{rule.evidence.map(item => <li key={item}>{item}</li>)}</ul></details>}
        </li>)}</ul>
      </section>;
    })}</div>
    <p className="eif-panel__meta">{rules.note}</p>
  </section>;
}

function stepLabel(step) {
  if (step.kind === 'part') return `${step.name || step.id} rev ${step.revision}${step.quantity_per_parent ? ` (×${step.quantity_per_parent}, ${step.via})` : ''}`;
  if (step.kind === 'platform_option') return `${step.platform} · ${step.id}`;
  return `${step.id} rev ${step.revision}`;
}

export function ImpactPaths({ graph, title = 'Impact paths' }) {
  if (!graph) return null;
  return <details className="change-impact__paths">
    <summary>{title} ({graph.total}{graph.truncated ? ', more not shown' : ''})</summary>
    {graph.missing?.length > 0 && <p role="status">{graph.missing.join(' ')}</p>}
    {graph.total === 0 ? <p className="eif-panel__meta">No effective use in the product structure as of {graph.as_of}.</p> :
      <ol>{graph.paths.map(path => <li key={path.map(step => step.id + (step.via || '')).join('>')}>{path.map(stepLabel).join(' → ')}</li>)}</ol>}
    {graph.truncated && <p className="eif-panel__meta">The result is truncated and is not complete.</p>}
  </details>;
}

const levelClass = dim => dim.status === 'no_evidence' ? 'unknown' : dim.status === 'stale' ? 'unknown' : dim.level === 'high' ? 'fail' : dim.level === 'medium' ? 'unknown' : 'pass';

export const RISK_GROUPS = [
  ['Supply structure', ['single_source', 'subtier_concentration', 'pcn_eol', 'capacity']],
  ['Operational performance', ['delivery', 'quality']],
  ['Engineering and compliance', ['engineering_readiness', 'compliance']],
  ['Commercial', ['financial', 'contractual']],
  ['External', ['geopolitical', 'cybersecurity', 'sustainability']],
];

export function riskTally(risk) {
  const dims = (risk?.assessments || []).flatMap(a => a.dimensions);
  return { high: dims.filter(d => d.status !== 'no_evidence' && d.level === 'high').length, medium: dims.filter(d => d.status !== 'no_evidence' && d.level === 'medium').length,
    low: dims.filter(d => d.status !== 'no_evidence' && d.level === 'low').length, stale: dims.filter(d => d.status === 'stale').length,
    noEvidence: dims.filter(d => d.status === 'no_evidence').length, total: dims.length };
}

export function RiskDimensions({ risk }) {
  if (!risk || !risk.assessments) return null;
  const tally = riskTally(risk);
  return <section className="change-impact__risk" aria-label="Supplier risk">
    <h4>Supplier risk{risk.part ? ` · ${risk.part.name || risk.part.id} rev ${risk.part.revision}` : ''}</h4>
    <p className="change-impact__chips">
      <span className="ci-chip ci-chip--fail">{tally.high} high</span>
      <span className="ci-chip ci-chip--unknown">{tally.medium} medium</span>
      <span className="ci-chip ci-chip--pass">{tally.low} low</span>
      <span className="ci-chip ci-chip--unknown">{tally.stale} stale</span>
      <span className="ci-chip ci-chip--muted">{tally.noEvidence} no evidence</span>
    </p>
    <p className="eif-panel__meta">{risk.score_note}</p>
    {risk.assessments.map(assessment => {
      const byId = Object.fromEntries(assessment.dimensions.map(dim => [dim.dimension, dim]));
      const known = new Set(RISK_GROUPS.flatMap(([, ids]) => ids));
      const groups = RISK_GROUPS.map(([label, ids]) => [label, ids.map(id => byId[id]).filter(Boolean)]);
      const other = assessment.dimensions.filter(dim => !known.has(dim.dimension));
      if (other.length) groups.push(['Other', other]);
      return <section key={assessment.supplier} className="ci-supplier" aria-label={`Supplier ${assessment.supplier}`}>
        <h5>Supplier {assessment.supplier}</h5>
        <div className="ci-risk-grid">{groups.filter(([, dims]) => dims.length).map(([label, dims]) => <div key={label} className="ci-risk-group">
          <h6>{label}</h6>
          {dims.map(dim => <div key={dim.dimension} className={`ci-risk-tile ci-risk-tile--${levelClass(dim)}`} title={`${dim.basis || ''}${dim.owner ? ` · ${dim.owner}` : ''}`}>
            <span className="ci-risk-name">{DIMENSION_LABEL[dim.dimension] || dim.dimension}</span>
            <strong>{dim.status === 'no_evidence' ? 'No evidence' : `${dim.level}${dim.status === 'stale' ? ' (stale)' : ''}`}</strong>
            <span className="eif-panel__meta">{dim.confidence === undefined ? '' : `${Math.round(dim.confidence * 100)}% confidence · `}{dim.evidence_at || 'no date'}</span>
          </div>)}
        </div>)}</div>
        <details><summary>Evidence detail</summary>
          <div className="golden-config__table-wrap"><table className="golden-config__table">
            <caption>{assessment.supplier}</caption>
            <thead><tr><th scope="col">Dimension</th><th scope="col">Level</th><th scope="col">Confidence</th><th scope="col">Evidence date</th><th scope="col">Basis</th></tr></thead>
            <tbody>{assessment.dimensions.map(dim => <tr key={dim.dimension}>
              <td>{DIMENSION_LABEL[dim.dimension] || dim.dimension}</td>
              <td><span className={`golden-config__outcome golden-config__outcome--${levelClass(dim)}`}>{dim.status === 'no_evidence' ? 'No evidence' : `${dim.level}${dim.status === 'stale' ? ' (stale)' : ''}`}</span></td>
              <td>{dim.confidence === undefined ? '—' : `${Math.round(dim.confidence * 100)}%`}</td>
              <td>{dim.evidence_at || '—'}{dim.status === 'stale' ? ` (older than ${dim.freshness_days} days)` : ''}</td>
              <td>{dim.basis}{dim.owner ? ` · ${dim.owner}` : ''}</td>
            </tr>)}</tbody>
          </table></div>
        </details>
      </section>;
    })}
    {risk.time_to_survive?.length > 0 && <div className="golden-config__table-wrap">
      <table className="golden-config__table">
        <caption>Time to survive against time to recover</caption>
        <thead><tr><th scope="col">Part</th><th scope="col">Site</th><th scope="col">Survives (weeks)</th><th scope="col">Recovers (weeks)</th><th scope="col">Gap</th></tr></thead>
        <tbody>{risk.time_to_survive.map(row => <tr key={`${row.part}-${row.site}`}>
          <td>{row.part}</td><td>{row.site}</td>
          <td>{row.weeks === null ? `Unknown (${row.missing.join(', ')})` : row.beyond_horizon ? `${row.weeks}+ (beyond horizon)` : row.weeks}</td>
          <td title={row.recovery_basis}>{row.time_to_recover_weeks ?? 'Unknown'}</td>
          <td className={row.gap_weeks > 0 ? 'is-short' : ''}>{row.gap_weeks === null || row.gap_weeks === undefined ? 'Unknown' : row.gap_weeks > 0 ? `${row.gap_weeks} weeks uncovered` : 'Covered'}</td>
        </tr>)}</tbody>
      </table>
    </div>}
  </section>;
}
