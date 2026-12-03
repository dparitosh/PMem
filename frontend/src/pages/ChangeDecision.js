import React from 'react';
import { riskTally } from './ChangeAnalysisPanels';

const money = (amount, currency = 'USD') => (amount === null || amount === undefined ? 'Unknown' : `${Number(amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${currency}`);
const STAGES = [
  ['analysis', 'Impact analysis'],
  ['agents', 'Agent analysis'],
  ['recommendation', 'AI recommendation'],
  ['ccb', 'CCB decision'],
  ['writeback', 'PLM write-back'],
];

function stageStatus(result, workflow) {
  const state = workflow?.state;
  const done = { analysis: Boolean(result), agents: Boolean(workflow && !['Intake', 'Snapshot', 'ImpactAnalysis', 'RiskAssessment', 'ScenarioSolve', 'ConflictReview', 'Validation'].includes(state)) };
  done.recommendation = Boolean(workflow?.agent_recommendation);
  done.ccb = ['Approved', 'WriteBack', 'Released'].includes(state);
  done.writeback = state === 'Released';
  const blocked = state === 'Blocked';
  const current = STAGES.find(([id]) => !done[id])?.[0];
  return Object.fromEntries(STAGES.map(([id]) => [id, done[id] ? 'done' : blocked && id === current ? 'blocked' : id === current ? 'current' : 'pending']));
}

export function DecisionStepper({ result, workflow }) {
  const status = stageStatus(result, workflow);
  return <ol className="ci-stepper" aria-label="Decision progress">
    {STAGES.map(([id, label]) => <li key={id} className={`ci-stepper__step ci-stepper__step--${status[id]}`} aria-current={status[id] === 'current' ? 'step' : undefined}>
      <span className="ci-stepper__dot" aria-hidden="true" />{label}<span className="eif-visually-hidden"> ({status[id]})</span>
    </li>)}
  </ol>;
}

export function ImpactKpis({ result }) {
  const items = result.affected_items || [];
  const paths = items.reduce((sum, item) => sum + (item.graph_impact?.total || 0), 0);
  const baselines = new Set(items.flatMap(item => (item.affected_baselines || []).map(b => `${b.baseline}@${b.revision}`))).size;
  const sites = new Set(items.flatMap(item => item.effectivity.map(e => e.site))).size;
  const counts = result.rules?.counts || {};
  const highRisk = items.reduce((sum, item) => sum + riskTally(item.risk).high, 0);
  const tiles = [
    ['Affected items', items.length, ''],
    ['Structure paths (ontology)', paths, ''],
    ['Golden baselines to reassess', baselines, baselines ? 'warn' : ''],
    ['Sites in scope', sites, ''],
    ['Open rule findings', (counts.FAIL || 0) + (counts.UNKNOWN || 0), (counts.FAIL || 0) ? 'bad' : ''],
    ['High supplier risks', highRisk, highRisk ? 'bad' : ''],
    ['Source data', result.complete ? 'Complete' : `${result.missing.length} missing`, result.complete ? 'good' : 'warn'],
  ];
  return <div className="ci-kpis" role="list" aria-label="Impact at a glance">
    {tiles.map(([label, value, tone]) => <div key={label} role="listitem" className={`ci-kpi ${tone ? `ci-kpi--${tone}` : ''}`}><strong>{value}</strong><span>{label}</span></div>)}
  </div>;
}

export function DecisionSummary({ result, workflow, scenario }) {
  const eco = result.change_order;
  const rec = workflow?.agent_recommendation;
  const failing = (result.rules?.rules || []).filter(rule => rule.outcome === 'FAIL' || rule.outcome === 'UNKNOWN');
  const conflicts = workflow?.steps?.ConflictReview?.output?.conflicts || [];
  const validation = workflow?.steps?.Validation?.output;
  const state = workflow?.state;
  const verdict = !workflow ? { tone: 'muted', text: 'Analysis only: run the agents for a recommendation' }
    : state === 'Blocked' ? { tone: 'bad', text: 'Blocked: needs analyst action' }
      : state === 'Released' ? { tone: 'good', text: 'Released to PLM' }
        : state === 'Approved' ? { tone: 'good', text: 'Approved by the CCB' }
          : state === 'CCBReview' ? { tone: 'warn', text: 'Awaiting CCB decision' }
            : validation && !validation.submittable ? { tone: 'bad', text: 'Recommended plan is not submittable' }
              : { tone: 'warn', text: 'Ready for analyst review and CCB submission' };
  const next = !workflow ? 'Run the agents to get a recommended plan.'
    : state === 'Blocked' ? workflow.blocked?.reason
      : state === 'AnalystReview' ? (validation?.submittable ? 'Review the recommendation and submit the plan to the CCB.' : 'Resolve the blockers or adjust the plan in Scenarios.')
        : state === 'CCBReview' ? 'A CCB member approves or rejects the exact plan with a personal key.'
          : state === 'Approved' ? 'Write the approved plan back to PLM.'
            : state === 'Released' ? 'Track execution and reconciliation.' : 'The agents are working.';
  return <section className="ci-decision" aria-label="Decision summary">
    <header className="ci-decision__head">
      <div>
        <span className="eif-panel__meta">Decision summary</span>
        <h3>{eco.id} · {eco.title}</h3>
        <p className="eif-panel__meta">{eco.state} · {eco.organization} · {eco.reason}</p>
      </div>
      <span className={`ci-verdict ci-verdict--${verdict.tone}`}>{verdict.text}</span>
    </header>
    <DecisionStepper result={result} workflow={workflow} />
    <div className="ci-decision__grid">
      <div className="ci-decision__card">
        <h4>Recommended plan</h4>
        {scenario ? <>
          <p className="ci-big">{money(scenario.cost_total.amount, scenario.cost_total.currency)}</p>
          <p>{scenario.kind === 'fixed-date' ? 'Fixed date from the change' : scenario.kind === 'use-up' ? 'Use up old stock' : scenario.kind === 'optimized' ? 'Lowest cost' : scenario.kind} · cutover {Object.entries(scenario.effectivity_by_site).map(([site, day]) => `${site} ${day}`).join(', ')}</p>
          <p className="eif-panel__meta">Solver {scenario.solver_status.toLowerCase()} · rates {scenario.cost_total.rate_version} · scenario {scenario.id} v{scenario.version}</p>
        </> : <p className="eif-panel__meta">{workflow ? 'The agents are preparing scenarios…' : 'No plan yet.'}</p>}
      </div>
      <div className="ci-decision__card">
        <h4>AI agent</h4>
        {!rec ? <p className="eif-panel__meta">{workflow ? 'Waiting for the recommendation agent…' : 'Not run.'}</p> : <>
          <p><span className={`ci-chip ci-chip--${rec.accepted ? 'pass' : 'unknown'}`}>{rec.accepted ? (rec.agrees_with_engine ? 'Agrees with the engine' : 'Changed the pick') : 'Not used'}</span> <span className="eif-panel__meta">{rec.model?.name || rec.model?.provider}</span></p>
          <ul className="ci-reasons">{(rec.accepted ? rec.rationale : []).slice(0, 3).map(reason => <li key={reason.text}>{reason.text}</li>)}</ul>
          {!rec.accepted && <p className="eif-panel__meta">{rec.problems.join(' ')}</p>}
        </>}
      </div>
      <div className="ci-decision__card">
        <h4>Needs attention</h4>
        <ul className="ci-attention">
          {failing.slice(0, 4).map(rule => <li key={rule.rule}><span className={`ci-chip ci-chip--${rule.outcome === 'FAIL' ? 'fail' : 'unknown'}`}>{rule.rule}</span> {rule.explanation}</li>)}
          {conflicts.slice(0, 2).map(c => <li key={c.change_order + c.site}><span className="ci-chip ci-chip--unknown">Conflict</span> {c.change_order} at {c.site}: {c.their_cutover} vs {c.our_cutover}</li>)}
          {!result.complete && <li><span className="ci-chip ci-chip--unknown">Data</span> {result.missing.length} missing input(s)</li>}
          {!failing.length && !conflicts.length && result.complete && <li>Nothing open.</li>}
        </ul>
      </div>
    </div>
    <p className="ci-next"><strong>Next step:</strong> {next}</p>
  </section>;
}
