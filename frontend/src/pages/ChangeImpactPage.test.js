import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import { vi } from 'vitest';

const api = vi.hoisted(() => ({ changeOrders: vi.fn(), riskEvents: vi.fn(), riskEvent: vi.fn(), recordRiskEvent: vi.fn(), startRun: vi.fn(), runImpact: vi.fn(), runs: vi.fn() }));
vi.mock('../services/agenticApi', () => ({ agenticAPI: { changeIntelligence: api } }));
import ChangeImpactPage from './ChangeImpactPage';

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
  render(<ChangeImpactPage />);
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze impact' }));
  expect(await screen.findByText(/Incomplete: some source data is missing/)).toBeInTheDocument();
  expect(api.startRun).toHaveBeenCalledWith({ change_order: 'ECO-1', sites: [] });
  expect(screen.getByText('300 EA')).toBeInTheDocument();
  expect(screen.getAllByText('Unknown').length).toBeGreaterThan(0);
  expect(screen.getByText(/PO-1 \(500, due 2027-02-08, cancellable until 2027-01-04\)/)).toBeInTheDocument();
  expect(screen.getByText('The new revision has no approved source yet.')).toBeInTheDocument();
});

test('records a supplier notice and reports duplicates', async () => {
  api.changeOrders.mockResolvedValue({ data: catalog });
  api.riskEvents.mockResolvedValue({ data: { items: [] } });
  api.riskEvent.mockResolvedValue({ data: { event: { id: 'RE-1', kind: 'ProductChangeNotice' }, complete: true, missing: [], where_used: [], affected_baselines: [], change_orders: [], site_exposure: [] } });
  api.recordRiskEvent.mockResolvedValue({ data: { duplicate: true, event: { id: 'RE-1' } } });
  render(<ChangeImpactPage />);
  fireEvent.click(screen.getByRole('tab', { name: 'Supplier risk events' }));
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
  render(<ChangeImpactPage />);
  fireEvent.click(await screen.findByRole('button', { name: 'Analyze impact' }));
  expect(await screen.findByText('Blocked')).toBeInTheDocument();
  expect(screen.getByText('ECO-R2-0007 also changes ssd-1t')).toBeInTheDocument();
  expect(screen.getByText('SSD 1 TB rev A → plt-nb14 · nb-ssd-1t → GC-NB14-US rev 1')).toBeInTheDocument();
  expect(screen.getByText('medium (stale)')).toBeInTheDocument();
  expect(screen.getByText('No evidence', { selector: 'span' })).toBeInTheDocument();
  expect(screen.getByText('4 weeks uncovered')).toBeInTheDocument();
});
