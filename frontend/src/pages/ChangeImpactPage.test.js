import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi, beforeEach } from 'vitest';

const api = vi.hoisted(() => ({ changeOrders: vi.fn(), rcaAnalysis: vi.fn(), capaSolution: vi.fn(), windchillChange: vi.fn(), riskEvents: vi.fn(), riskEvent: vi.fn(), recordRiskEvent: vi.fn(), startRun: vi.fn(), runImpact: vi.fn(), runs: vi.fn(), startWorkflow: vi.fn(), recommend: vi.fn(), workflow: vi.fn(), scenario: vi.fn(), investigations: vi.fn(), investigation: vi.fn(), recommendInvestigation: vi.fn(), confirmEscapePoint: vi.fn() }));
beforeEach(() => { api.startWorkflow.mockResolvedValue({ data: null }); });
vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: api } }));
vi.mock('../features/recommendations/RecommendationsWorkspace.js', () => ({ default: ({ lockedService }) => <div data-testid="search-workspace">{lockedService}</div> }));
vi.mock('../services/serviceAuth', () => ({ getCredentialProfile: () => 'eif_approval_x' }));
import ChangeImpactPage, { InvestigationsView, EscapePointPanel } from './ChangeImpactPage';
import { NpiChangeOrders, RiskEventsView } from './NpiChangeViews';

// The page opens on search; the NPI workbench is a second tab when the module answers.
// NPI views belong to the Computer OEM NPI module page, not the core Change Impact page.
const renderNpi = async () => { render(<NpiChangeOrders />); };

test('core Change Impact page is search only, with no NPI module views', () => {
  render(<ChangeImpactPage />);
  expect(screen.getByTestId('search-workspace')).toHaveTextContent('change-impact');
  expect(screen.queryByRole('tab')).not.toBeInTheDocument();
  expect(screen.queryByText(/NPI/)).not.toBeInTheDocument();
  expect(api.changeOrders).not.toHaveBeenCalled();
});

const catalog = { change_orders: [{ id: 'ECO-1', title: 'Replace SSD', state: 'In review' }], sites: [{ id: 'SITE-AUS', name: 'Austin' }] };
const balance = { site_name: 'Austin', time_zone: 'America/Chicago', uom: 'EA', complete: true, old_revision_excess_at_cutover: 300, old_revision_shortage_before_cutover: 0,
  new_revision_first_shortage_week: '2027-01-25', old_revision_orders_due_after_cutover: [{ id: 'PO-1', quantity: 500, due: '2027-02-08', cancellable_until: '2027-01-04' }], notes: [], missing: [],
  buckets: [{ bucket_start: '2027-01-18', old_demand: 0, old_receipts: 0, old_balance: 300, new_demand: 460, new_receipts: 900, new_balance: 440, cutover_in_bucket: true }] };
const impact = { change_order: { id: 'ECO-1', title: 'Replace SSD', state: 'In review', organization: 'ORG-NA', created: '2026-11-26', reason: 'Discontinued' }, triggered_by: [],
  complete: false, missing: ['AI-1 SITE-PEN: old revision: no work-in-progress data from MES'], as_of: '2026-12-03', evidence_mode: 'synthetic',
  affected_items: [{ id: 'AI-1', change_type: 'replace', old: { definition: 'ssd-1t', revision: 'A', name: 'SSD 1 TB', sources: [] }, new: { definition: 'ssd-1t-c', revision: 'A', name: 'SSD 1 TB alt', sources: [] },
    warnings: ['The new revision has no approved source yet.'], where_used: [{ platform: 'plt-nb14', option: 'nb-ssd-1t', quantity: 1 }], affected_baselines: [{ baseline: 'GC-NB14-US', revision: 1 }],
    effectivity: [{ site: 'SITE-AUS', from: '2027-01-18', balance }, { site: 'SITE-PEN', from: '2027-02-01', balance: { ...balance, site_name: 'Penang', complete: false, old_revision_excess_at_cutover: null, old_revision_orders_due_after_cutover: [] } }] }] };

test('analyzes a change order and shows unknown values for missing data', async () => {
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.startRun.mockResolvedValue({ data: { id: 'AR-1', created_at: 'now' } });
  api.runImpact.mockResolvedValue({ data: impact });
  await renderNpi();
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze impact' }));
  expect(await screen.findByText(/Incomplete: some source data is missing/)).toBeInTheDocument();
  expect(api.startRun).toHaveBeenCalledWith({ change_order: 'ECO-1', sites: [] });
  expect(screen.getByText('The new revision has no approved source yet.')).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'Decision summary' })).toBeInTheDocument();
  expect(screen.getByText('Golden baselines to reassess', { selector: '.ci-kpi span' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Supply and effectivity' }));
  expect(screen.getByText('300 EA')).toBeInTheDocument();
  expect(screen.getAllByText('Unknown').length).toBeGreaterThan(0);
  expect(screen.getByText(/PO-1 \(500, due 2027-02-08, cancellable until 2027-01-04\)/)).toBeInTheDocument();
});

test('records a supplier notice and reports duplicates', async () => {
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.riskEvents.mockResolvedValue({ data: { items: [] } });
  api.riskEvent.mockResolvedValue({ data: { event: { id: 'RE-1', kind: 'ProductChangeNotice' }, complete: true, missing: [], where_used: [], affected_baselines: [], change_orders: [], site_exposure: [] } });
  api.recordRiskEvent.mockResolvedValue({ data: { duplicate: true, event: { id: 'RE-1' } } });
  render(<RiskEventsView onOpenChange={() => {}} />);
  expect(await screen.findByText('No supplier risk events yet.')).toBeInTheDocument();
  for (const [label, value] of [['Supplier ID', 'sup-delta'], ['Part ID', 'bat-56'], ['Revision', 'A'], ['Effective from', '2027-03-01']]) fireEvent.change(screen.getByLabelText(label), { target: { value } });
  fireEvent.click(screen.getByRole('button', { name: 'Record notice' }));
  expect(await screen.findByText('Already recorded as RE-1; no duplicate was created.')).toBeInTheDocument();
  expect(api.recordRiskEvent).toHaveBeenCalledWith({ kind: 'ProductChangeNotice', supplier: 'sup-delta', definition: 'bat-56', revision: 'A', effective_from: '2027-03-01' });
});

test('shows rule checks, impact paths and risk without a combined score', async () => {
  const rules = { release_recommendation: 'BLOCKED', counts: { PASS: 1, FAIL: 1, UNKNOWN: 0, NOT_YET_APPLICABLE: 0 }, note: 'Later rules apply in Phase 3.',
    rules: [{ rule: 'R01', outcome: 'PASS', statement: 'Resolved', explanation: 'ok', evidence: [] }, { rule: 'R05', outcome: 'FAIL', statement: 'Overlap', explanation: 'Overlapping change orders found', evidence: ['ECO-R2-0007 also changes ssd-1t'] }] };
  const risk = { part: { id: 'ssd-1t-c', revision: 'A', name: 'SSD alt' }, score_note: 'No combined score is published.', combined_score: null,
    assessments: [{ supplier: 'sup-gamma', dimensions: [{ dimension: 'delivery', level: 'medium', status: 'stale', confidence: 0.6, evidence_at: '2026-10-15', freshness_days: 30, basis: 'History' }, { dimension: 'compliance', level: null, status: 'no_evidence', basis: 'No evidence' }] }],
    time_to_survive: [{ part: 'ssd-1t', site: 'SITE-AUS', weeks: 6, time_to_recover_weeks: 10, gap_weeks: 4, missing: [] }] };
  const graph = { total: 1, truncated: false, as_of: '2026-12-03', missing: [], paths: [[{ kind: 'part', id: 'ssd-1t', revision: 'A', name: 'SSD 1 TB' }, { kind: 'platform_option', id: 'nb-ssd-1t', platform: 'plt-nb14' }, { kind: 'baseline', id: 'GC-NB14-US', revision: 1 }]] };
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.startRun.mockResolvedValue({ data: { id: 'AR-2', created_at: 'now' } });
  api.runImpact.mockResolvedValue({ data: { ...impact, rules, affected_items: [{ ...impact.affected_items[0], graph_impact: graph, risk }] } });
  await renderNpi();
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze impact' }));
  expect(await screen.findByText('SSD 1 TB rev A → plt-nb14 · nb-ssd-1t → GC-NB14-US rev 1')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Risk and rules' }));
  expect(screen.getByText('Blocked')).toBeInTheDocument();
  expect(screen.getByText('ECO-R2-0007 also changes ssd-1t')).toBeInTheDocument();
  expect(screen.getByRole('rowheader', { name: 'Configuration and conflicts' })).toBeInTheDocument();
  expect(screen.getAllByText('medium (stale)').length).toBeGreaterThan(0);
  expect(screen.getByText('No evidence', { selector: 'span' })).toBeInTheDocument();
  expect(screen.getByText('4 weeks uncovered')).toBeInTheDocument();
});

test('summarizes the decision with the agent recommendation, attention items and next step', async () => {
  const steps = Object.fromEntries(['Intake', 'Snapshot', 'ImpactAnalysis', 'RiskAssessment', 'ScenarioSolve', 'ConflictReview', 'Validation'].map(step => [step, { agent: 'Agent', attempts: 1, completed_at: 'now', output: {} }]));
  steps.ConflictReview.output = { conflicts: [{ change_order: 'ECO-R2-0007', site: 'SITE-AUS', their_cutover: '2027-02-01', our_cutover: '2027-01-18' }] };
  steps.Validation.output = { submittable: true, blockers: [], open_findings: [] };
  const workflow = { id: 'WF-9', state: 'AnalystReview', scenario: 'SC-1', revisions: 1, limits: { max_retries: 3, max_revisions: 2 }, steps };
  const recommended = { ...workflow, agent_recommendation: { accepted: true, agrees_with_engine: true, model: { name: 'claude-sonnet-5-5', provider: 'anthropic' }, problems: [],
    rationale: [{ text: 'Avoids the competing ECO cutover', evidence: ['E1'] }], ccb_attention: [] } };
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.startRun.mockResolvedValue({ data: { id: 'AR-3', created_at: 'now' } });
  api.runImpact.mockResolvedValue({ data: impact });
  api.startWorkflow.mockResolvedValue({ data: workflow });
  api.recommend.mockResolvedValue({ data: {} });
  api.workflow.mockResolvedValue({ data: recommended });
  api.scenario.mockResolvedValue({ data: { id: 'SC-1', version: 1, kind: 'fixed-date', solver_status: 'OPTIMAL', effectivity_by_site: { 'SITE-AUS': '2027-01-18' }, cost_total: { amount: '138839.00', currency: 'USD', rate_version: 'FX-1' } } });
  await renderNpi();
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze impact' }));
  expect(await screen.findByText('Avoids the competing ECO cutover')).toBeInTheDocument();
  expect(api.recommend).toHaveBeenCalledWith('WF-9');
  expect(screen.getByText('138,839.00 USD')).toBeInTheDocument();
  expect(screen.getByText('Agrees with the engine')).toBeInTheDocument();
  expect(screen.getByText(/ECO-R2-0007 at SITE-AUS: 2027-02-01 vs 2027-01-18/)).toBeInTheDocument();
  expect(screen.getByText('Review the recommendation and submit the plan to the CCB.')).toBeInTheDocument();
  expect(screen.getByText('Ready for analyst review and CCB submission')).toBeInTheDocument();
});

test('supplier event shows an exposure summary and grouped tabs', async () => {
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.riskEvents.mockResolvedValue({ data: { items: [{ id: 'SN-1', kind: 'DiscontinuationNotice', supplier: 'sup-beta', definition: 'ssd-1t', revision: 'A', effective_from: '2026-12-15', last_time_buy: '2027-02-28', status: 'resolved' }] } });
  api.riskEvent.mockResolvedValue({ data: { event: { id: 'SN-1', kind: 'DiscontinuationNotice', supplier: 'sup-beta', definition: 'ssd-1t', revision: 'A', effective_from: '2026-12-15', last_time_buy: '2027-02-28' },
    complete: true, missing: [], where_used: [{ platform: 'plt-nb14', option: 'nb-ssd-1t' }], affected_baselines: [{ baseline: 'GC-NB14-US' }], change_orders: [{ id: 'ECO-1', title: 'Replace SSD' }],
    site_exposure: [{ site: 'SITE-PEN', change_order: 'ECO-1', planned_cutover: '2027-03-08', last_time_buy: '2027-02-28', cutover_after_last_time_buy: true, old_revision_shortage_before_cutover: 0, old_revision_excess_at_cutover: 10 }] } });
  render(<RiskEventsView onOpenChange={() => {}} />);
  fireEvent.click(await screen.findByRole('button', { name: 'SN-1' }));
  expect(await screen.findByText('Cutover after last-time buy at SITE-PEN')).toBeInTheDocument();
  expect(screen.getByText('Golden baselines affected', { selector: '.ci-kpi span' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Site exposure' }));
  expect(screen.getByText(/cutover is after last time buy/)).toBeInTheDocument();
});

test('engineering investigation reuses the decision summary, grouped rules and gated AI recommendation', async () => {
  const check = (requirement, title, measured, outcome) => ({ requirement, title, operator: '<=', limit: 80, unit: 'degC', measured, evidence: 'VALIDATE-X', outcome });
  const investigation = { scenario: 'investigation', change_order: { id: 'CHG-1', title: 'Bearing corrective action', state: 'Open', organization: 'IM-1500 rev B', reason: 'Oversize seat' },
    triggered_by: [{ id: 'INV-1', kind: 'Investigation' }], complete: true, missing: [], as_of: '2026-11-17', evidence_mode: 'synthetic', engine_choice: 'OPT-B',
    affected_items: [{ id: 'SHAFT-1', change_type: 'revise', old: { definition: 'SHAFT-1', name: 'Shaft', revision: 'B', sources: [] }, new: { definition: 'SHAFT-1', name: 'Shaft (revised)', revision: 'B', sources: [] },
      where_used: [{ platform: 'MTR-1', option: 'ASM-1', quantity: 1 }], affected_baselines: [{ baseline: 'CFG-1', revision: 'B' }], graph_impact: { total: 1, paths: [], as_of: '2026-11-17' }, warnings: [], effectivity: [] }],
    options: [{ id: 'OPT-A', title: 'Upsize bearing', cost: 18, cost_unit: 'USD/unit', lead_time: 28, lead_time_unit: 'days', checks: [check('REQ-T', 'Temperature', 88, 'FAIL')], passes: false, failed: ['REQ-T'], unknown: [], historical: null },
      { id: 'OPT-B', title: 'Correct seat', cost: 8, cost_unit: 'USD/unit', lead_time: 5, lead_time_unit: 'days', checks: [check('REQ-T', 'Temperature', 76, 'PASS')], passes: true, failed: [], unknown: [], historical: { id: 'PAST-B', status: 'Selected' } }],
    recorded_decision: { id: 'DEC-1', option: 'OPT-B' }, evidence: [{ id: 'QIF-1', title: 'Seat inspection', class: 'QualityMeasurement', lot: 'LOT-1', value: '30.032', result: 'Out of tolerance' }],
    rules: { rules: [{ rule: 'B02', category: 'Investigation evidence', outcome: 'FAIL', statement: 'Inspections conform', explanation: 'QIF-1 outside limits', evidence: [] },
      { rule: 'B04', category: 'Corrective options', outcome: 'PASS', statement: 'Meets requirements', explanation: 'OPT-B passes', evidence: [] }], counts: { PASS: 1, FAIL: 1, UNKNOWN: 0, NOT_YET_APPLICABLE: 0 }, release_recommendation: 'READY_FOR_SCENARIOS', note: '' } };
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.investigations.mockResolvedValue({ data: { change_orders: [{ id: 'CHG-1', title: 'Bearing corrective action', state: 'Open' }], sites: [] } });
  api.investigation.mockResolvedValue({ data: investigation });
  api.recommendInvestigation.mockResolvedValue({ data: { accepted: true, final: 'OPT-B', engine_choice: 'OPT-B', agrees_with_engine: true, problems: [], ccb_attention: [],
    rationale: [{ text: 'OPT-B alone meets every requirement', evidence: ['E1'] }], evidence: [{ id: 'E1', text: 'OPT-B temperature 76 <= 80 PASS' }] } });
  render(<InvestigationsView />);
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze investigation' }));
  expect(await screen.findByText('OPT-B alone meets every requirement')).toBeInTheDocument();
  expect(screen.getByText('Agrees with the engine')).toBeInTheDocument();
  expect(screen.getByText(/Recorded engineering decision DEC-1: same option/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Options and requirements' }));
  expect(screen.getByText('Fails 1')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Rules' }));
  expect(screen.getByRole('rowheader', { name: 'Investigation evidence' })).toBeInTheDocument();
});

test('investigation stepper marks AI recommendation done only when the agent is accepted', async () => {
  const check = (requirement, title, measured, outcome) => ({ requirement, title, operator: '<=', limit: 80, unit: 'degC', measured, evidence: 'VALIDATE-X', outcome });
  const investigation = { scenario: 'investigation', change_order: { id: 'CHG-2', title: 'Bearing', state: 'Open', organization: 'IM-2', reason: 'Seat' },
    triggered_by: [], complete: true, missing: [], as_of: '2026-11-17', evidence_mode: 'synthetic', engine_choice: 'OPT-B', affected_items: [], recorded_decision: null, evidence: [],
    options: [{ id: 'OPT-B', title: 'Correct seat', cost: 8, cost_unit: 'USD/unit', lead_time: 5, lead_time_unit: 'days', checks: [check('REQ-T', 'Temperature', 76, 'PASS')], passes: true, failed: [], unknown: [], historical: null }],
    rules: { rules: [], counts: { PASS: 0, FAIL: 0, UNKNOWN: 0, NOT_YET_APPLICABLE: 0 }, release_recommendation: 'READY_FOR_SCENARIOS', note: '' } };
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.investigations.mockResolvedValue({ data: { change_orders: [{ id: 'CHG-2', title: 'Bearing', state: 'Open' }], sites: [] } });
  api.investigation.mockResolvedValue({ data: investigation });
  api.recommendInvestigation.mockResolvedValue({ data: { accepted: false, final: 'OPT-B', engine_choice: 'OPT-B', agrees_with_engine: false, problems: ['No evidence ids cited.'], ccb_attention: [], rationale: [], evidence: [] } });
  render(<InvestigationsView />);
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze investigation' }));
  expect(await screen.findByText('AI agent not used: analyst review of the engine choice')).toBeInTheDocument();
  expect(screen.getByText('Impact analysis', { exact: false, selector: 'li' })).toHaveTextContent('(current)');
  expect(screen.getByText('AI recommendation', { exact: false, selector: 'li' })).toHaveTextContent('(pending)');
});


test('escape point is confirmed only after the reviewer ticks the review box', async () => {
  const result = { change_order: { id: 'CHG-INV-031' }, escape_point: { proposal: { text: 'QIF-117-001 was not stopped before release', basis: ['QIF-117-001'], digest: 'd1' }, confirmation: null } };
  const confirmed = { ...result, escape_point: { ...result.escape_point, confirmation: { text: 'Final inspection skipped the diameter', confirmed_by: 'q.lead', confirmed_at: '2026-12-09T20:00:00Z' } } };
  api.confirmEscapePoint.mockResolvedValue({ data: confirmed });
  const onConfirmed = vi.fn();
  render(<EscapePointPanel result={result} onConfirmed={onConfirmed} />);
  const button = screen.getByRole('button', { name: 'Confirm escape point' });
  expect(button).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(button);
  await screen.findByRole('button', { name: 'Confirm escape point' });
  await vi.waitFor(() => expect(onConfirmed).toHaveBeenCalledWith(confirmed));
  expect(api.confirmEscapePoint).toHaveBeenCalledWith('CHG-INV-031', { text: 'QIF-117-001 was not stopped before release', proposal_digest: 'd1', review_note: '', reviewed: true }, 'eif_approval_x');
});

test('a Windchill record opens its stored causes and options without calling the AI agent', async () => {
  const evidence = [{ id: 'E1', kind: 'problem', source: '17', text: 'Fit loss' }];
  const cause = { id: 'C1', statement: 'Oversize seat', category: 'material', status: 'supported', why_chain: [], evidence_for: ['E1'], evidence_against: [], check: '' };
  const record = { kind: 'CAPA', number: '17', title: 'Fit loss', state: 'Plan', parts: ['SHAFT'], lots: [] };
  api.recommendInvestigation.mockClear();
  api.investigations.mockResolvedValue({ data: { change_orders: [{ id: 'CHG-3', title: 'Demo case', state: 'Open' }], sites: [], quality_records: [{ ...record, causes: 1, options: 1 }, { ...record, kind: 'NC', number: '18', causes: 1, options: 0 }] } });
  api.rcaAnalysis.mockResolvedValue({ data: { record, accepted: true, problems: [], gaps: [], evidence, model: { provider: 'test', name: 'test' }, analysis: { problem_statement: { text: 'Fit loss', evidence: ['E1'] }, causes: [cause], occurrence_cause: 'C1', escape_point: null, gaps: [] } } });
  api.capaSolution.mockResolvedValue({ data: { record, accepted: true, problems: [], rca: { confirmed: false, causes: [cause] }, bom: {}, evidence, solution: { gaps: [], options: [{ id: 'O1', title: 'Rework shafts', description: '', action_type: 'containment', addresses: ['C1'], parts: ['SHAFT'], effort: 'low', risk: 'low', verification: '', evidence: ['E1'] }], recommendation: { options: ['O1'], rationale: 'Stops the defect.', evidence: ['E1'] } } } });
  render(<InvestigationsView />);
  fireEvent.click(await screen.findByRole('button', { name: 'Open investigation' }));
  expect(await screen.findByText('Candidate causes')).toBeInTheDocument();
  expect(screen.getByText(/EIF does not rank them/)).toBeInTheDocument();
  expect(api.recommendInvestigation).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Engineering investigation'), { target: { value: 'NC:18' } });
  expect(screen.queryByText('Candidate causes')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Open investigation' }));
  expect(await screen.findByText(/No corrective options are recorded/)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Engineering investigation'), { target: { value: 'CHG-3' } });
  expect(screen.getByRole('button', { name: 'Analyze investigation' })).toBeInTheDocument();
});

test('a Windchill change opens the decision and files EIF sent, and an unreadable source is named', async () => {
  api.investigations.mockResolvedValue({ data: { change_orders: [], sites: [], quality_records: [], problems: ['The investigations in the knowledge graph could not be read; try again later.'],
    windchill_changes: [{ number: '10019', title: 'Recalibrate', state: 'Open', parts: ['SHAFT'], disposition: 'needs evidence', decided_at: '2026-12-12', files: [] }] } });
  api.windchillChange.mockResolvedValue({ data: { number: '10019', title: 'Recalibrate', windchill_state: 'Open', affected_parts: ['SHAFT'], eif_change_request: 'CR-1', eif_change_order: 'CO-1', eif_status: '', approvals: [],
    attachments: ['10019-v1.json', '10019-v1.pdf'], decision: { disposition: 'needs_evidence', summary: 'Hold permanent correction.' }, disposition_analysis: null, linked_quality: null } });
  render(<InvestigationsView />);
  expect(await screen.findByText(/knowledge graph could not be read/)).toBeInTheDocument();
  expect(screen.getByRole('option', { name: 'Change 10019 · Recalibrate (needs evidence)' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Open investigation' }));
  expect(await screen.findByText('Hold permanent correction.')).toBeInTheDocument();
  expect(screen.getByText('10019-v1.pdf')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Open in Changes' })).toHaveAttribute('href', '#/changes?change=10019');
});
