"""Change impact for engineering-investigation scenarios (for example the IM-1500 rotor bearing case).

Reuses the Change Impact contract of the OEM NPI module, so the same screen, decision summary, grouped
rule checks and AI recommendation gate serve every scenario. Nothing here is specific to bearings: the
scenario is read as records and typed links (the Engineering ODS ontology, the same data published to the
knowledge graph and loadable into PLM through OSLC), and every role is found through ontology relations:

  change --impacts--> affected objects        change --traceTo--> decision --basedOn--> investigation
  investigation --considersAlternative--> option --verifiedBy--> validation, --proposedPart--> part
  owner --hasRequirement--> requirement (limit, operator, unit)   option --derivedFrom--> past option
  measurement --measuresCharacteristic--> characteristic (lowerLimit, upperLimit)
  parent --hasPart / produces--> child (structure paths)   configuration --contains--> product revision

A requirement is checked against the validation property that carries the same unit (``<property>_unit``),
or an explicit mapping in CI_INVESTIGATION_CHECKS (JSON: {"REQ-ID": "property"}). Predicates can be renamed
for another vocabulary with CI_INVESTIGATION_PREDICATES (JSON: {"impacts": "affects", ...}).
It computes and never writes. Investigations are read from the published knowledge graph (investigation_graph.py), one data
set per published ontology. CI_INVESTIGATION_SCENARIO replaces the graph with one offline JSON file (tests, or a site
without a graph); nothing is read from files otherwise.
"""
from __future__ import annotations

import json
import re
import os
from functools import lru_cache
from pathlib import Path
from typing import Any

CATEGORY = {'scope': 'Scope and data quality', 'evidence': 'Investigation evidence', 'options': 'Corrective options',
            'history': 'Organizational memory', 'approval': 'Approval and execution'}
PREDICATES = ('impacts', 'traceTo', 'basedOn', 'recommendsAlternative', 'considersAlternative', 'verifiedBy', 'proposedPart',
              'derivedFrom', 'hasRequirement', 'measuresCharacteristic', 'hasPart', 'produces', 'contains', 'belongsToLot',
              'hasEvidence', 'hasEscapePointEvidence', 'comparedWith', 'appliesRule', 'recallsInvestigation', 'hasPMI')


class SourceUnavailable(RuntimeError):
    """The investigations could not be read. This is not the same as 'there is no such investigation'."""


def _source() -> Path | None:
    """The offline file, only when one is configured."""
    configured = os.getenv('CI_INVESTIGATION_SCENARIO', '').strip()
    return Path(configured) if configured else None


def _env_json(name: str) -> dict[str, str]:
    try:
        value = json.loads(os.getenv(name) or '{}')
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def _short(uri: str) -> str:
    return uri.rsplit('/', 1)[-1].rsplit('#', 1)[-1]


@lru_cache(maxsize=4)
def _load(path: str, mtime: float) -> dict[str, Any]:
    raw = json.loads(Path(path).read_text(encoding='utf-8'))
    records = {}
    for record in raw['records']:
        props = {_short(k): v.get('value') if isinstance(v, dict) else v for k, v in record.get('properties', {}).items()}
        records[record['id']] = {'id': record['id'], 'label': record['label'].replace('�', '-').replace('—', '-'),
                                 'class': _short(record['classes'][0]), **props}
    links = [(link['from'], _short(link['predicate']), link['to']) for link in raw['links']]
    return {'records': records, 'links': links, 'as_of': raw.get('assessment_date')}


def _extra_sources() -> list[Path]:
    """Further offline files (one case each) loaded with CI_INVESTIGATION_SCENARIO, from CI_INVESTIGATION_SCENARIO_DIR."""
    configured = os.getenv('CI_INVESTIGATION_SCENARIO_DIR', '').strip()
    folder = Path(configured) if configured else None
    return sorted(folder.glob('*.json')) if folder and folder.is_dir() else []


def _file_scenario(source: Path) -> dict[str, Any]:
    """The configured file plus every further file; record ids are unique across files."""
    if not source.is_file():
        raise LookupError('The investigation scenario data is not installed in this environment.')
    data = _load(str(source), source.stat().st_mtime)
    extras = [_load(str(p), p.stat().st_mtime) for p in _extra_sources() if p.resolve() != source.resolve()]
    if not extras:
        return data
    records, links = dict(data['records']), list(data['links'])
    for extra in extras:
        clash = set(records) & set(extra['records'])
        if clash:
            raise ValueError(f'Scenario record ids are defined twice: {", ".join(sorted(clash)[:5])}')
        records.update(extra['records'])
        links += extra['links']
    return {'records': records, 'links': links, 'as_of': data['as_of']}


class Graph:
    def __init__(self, data):
        self.records, self.links, self.as_of = data['records'], data['links'], data['as_of']
        from . import change_profile  # noqa: PLC0415
        self.profile = change_profile.active()  # the data steward's approved mapping, when one exists
        rename = {**_env_json('CI_INVESTIGATION_PREDICATES'), **((self.profile or {}).get('predicates') or {})}
        self.checks = {**_env_json('CI_INVESTIGATION_CHECKS'), **((self.profile or {}).get('checks') or {})}
        self.p = {name: rename.get(name, name) for name in PREDICATES}

    def out(self, source, role):
        return [to for frm, pred, to in self.links if frm == source and pred == self.p[role]]

    def into(self, target, role):
        return [frm for frm, pred, to in self.links if to == target and pred == self.p[role]]

    def one(self, ids):
        return next(iter(ids), None)

    def rec(self, rid):
        return self.records.get(rid or '', {})


def build_data(records: dict[str, dict[str, Any]], links: list[tuple[str, str, str]], as_of: str) -> dict[str, Any]:
    """Data in the loaded shape, for changes that come from a user's analysis rather than the scenario file.
    records: id -> {'label', 'class', ...properties}; links: (from, predicate, to) with short predicate names."""
    return {'records': {rid: {'id': rid, **rec} for rid, rec in records.items()}, 'links': list(links), 'as_of': as_of}


def _num(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _is_false(value):
    return value is False or str(value).lower() == 'false'


def _roles() -> dict[str, str]:
    """Role name -> predicate name of the customer's vocabulary: the approved mapping profile, then the settings."""
    from . import change_profile  # noqa: PLC0415
    rename = {**_env_json('CI_INVESTIGATION_PREDICATES'), **((change_profile.active() or {}).get('predicates') or {})}
    return {name: rename.get(name, name) for name in PREDICATES}


def datasets() -> list[dict[str, Any]]:
    """Each investigation source on its own, latest publication first: records never mix between published ontologies."""
    source = _source()
    if source:
        return [_file_scenario(source)]
    from . import investigation_graph  # noqa: PLC0415
    try:
        return investigation_graph.datasets(_roles())
    except Exception as exc:
        raise SourceUnavailable('The engineering investigations could not be read from the knowledge graph; try again later.') from exc


def _impacting(data: dict[str, Any], impacts: str) -> set[str]:
    return {frm for frm, pred, _ in data['links'] if pred == impacts}


def dataset_for(change_id: str) -> dict[str, Any]:
    """The data set that holds this change; the latest publication when a change was published more than once."""
    impacts = _roles()['impacts']
    found = next((data for data in datasets() if change_id in _impacting(data, impacts)), None)
    if not found:
        raise LookupError(f'Unknown change: {change_id}')
    return found


def scenario() -> dict[str, Any]:
    """All sources together, for vocabulary coverage (mapping profiles) only. Analyses use one data set: dataset_for()."""
    records, links, sources = {}, [], datasets()
    if not sources:
        raise LookupError('No published ontology holds an engineering investigation yet.')
    for data in reversed(sources):  # the latest publication wins
        records.update(data['records'])
        links += data['links']
    return {'records': records, 'links': links, 'as_of': sources[0]['as_of']}


def _evidence_mode(change: dict[str, Any]) -> str:
    """'synthetic' when the record itself says its data comes from a scenario or demo, else 'recorded'."""
    return 'synthetic' if re.search(r'(?i)scenario|synthetic|demo', str(change.get('dataOrigin') or '')) else 'recorded'


def catalog(data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every change with an impact link, once, from the latest publication that holds it."""
    impacts, found = _roles()['impacts'], {}
    for source in [data] if data else datasets():
        for change_id in _impacting(source, impacts):
            found.setdefault(change_id, source['records'].get(change_id) or {'id': change_id, 'label': change_id})
    return {'change_orders': [{'id': key, 'title': row['label'], 'state': row.get('status', 'Open'), 'evidence_mode': _evidence_mode(row)}
                              for key, row in sorted(found.items())], 'sites': []}


def _paths(g, item_id):
    """Upward structure paths through hasPart / produces; manufacturing resources (BOM lines) are skipped."""
    paths, frontier = [], [[item_id]]
    while frontier:
        path = frontier.pop()
        parents = [p for p in g.into(path[-1], 'hasPart') + g.out(path[-1], 'produces') if p not in path and g.rec(p).get('class') != 'Resource']
        if parents:
            frontier.extend(path + [p] for p in parents)
        elif len(path) > 1:
            paths.append(path)
    steps = [[{'kind': 'part', 'id': n, 'name': g.rec(n).get('label', n), 'revision': g.rec(n).get('revision', '')} for n in path] for path in paths]
    return {'total': len(steps), 'paths': steps, 'truncated': False, 'as_of': g.as_of, 'missing': []}


def _version(record):
    return {'definition': record['id'], 'name': record['label'], 'revision': record.get('revision') or '—', 'class': record['class'], 'sources': []}


def _check_property(validation, requirement, checks=None):
    mapped = (checks or {}).get(requirement['id']) or _env_json('CI_INVESTIGATION_CHECKS').get(requirement['id'])
    if mapped:
        return mapped
    unit = (requirement.get('unit') or '').strip().lower()
    return next((k[:-5] for k, v in validation.items() if k.endswith('_unit') and str(v).strip().lower() == unit and k[:-5] in validation), None)


def _investigation(g, change_id):
    decision = g.one(d for d in g.out(change_id, 'traceTo') if g.out(d, 'basedOn') or g.out(d, 'recommendsAlternative'))
    investigation = g.one(g.out(decision, 'basedOn')) if decision else None
    if not investigation:  # fall back to the record that considers the alternatives
        investigation = g.one({frm for frm, pred, _ in g.links if pred == g.p['considersAlternative']})
    return g.rec(decision), g.rec(investigation)


def _requirements(g, items):
    owners, seen = set(items), set()
    for item in items:
        owners.update(step['id'] for path in _paths(g, item)['paths'] for step in path)
    for owner in owners:
        seen.update(g.out(owner, 'hasRequirement'))
    return sorted(seen)


def options(g, investigation, impacted) -> list[dict[str, Any]]:
    requirements = _requirements(g, impacted)
    result = []
    for option_id in g.out(investigation['id'], 'considersAlternative'):
        option = g.rec(option_id)
        validation = g.rec(g.one(g.out(option_id, 'verifiedBy')))
        checks = []
        for req_id in requirements:
            req = g.rec(req_id)
            prop = _check_property(validation, req, g.checks) if validation else None
            measured, limit = _num(validation.get(prop)) if prop else None, _num(req.get('limit'))
            ok = None if measured is None or limit is None else (measured <= limit if req.get('operator', '<=') in ('<=', '<') else measured >= limit)
            checks.append({'requirement': req_id, 'title': req['label'], 'operator': req.get('operator'), 'limit': limit, 'unit': req.get('unit'),
                           'measured': measured, 'evidence': validation.get('id'), 'outcome': 'UNKNOWN' if ok is None else 'PASS' if ok else 'FAIL'})
        past, proposed = g.one(g.out(option_id, 'derivedFrom')), g.one(g.out(option_id, 'proposedPart'))
        result.append({'id': option_id, 'title': option['label'], 'description': option.get('description', ''),
                       'cost': _num(option.get('estimatedIncrementalCost')), 'cost_unit': option.get('cost_unit'),
                       'lead_time': _num(option.get('leadTime')), 'lead_time_unit': option.get('leadTime_unit'),
                       'proposed_part': proposed and {'id': proposed, 'name': g.rec(proposed).get('label', proposed)},
                       'validation': validation.get('id'), 'checks': checks,
                       'passes': bool(checks) and all(c['outcome'] == 'PASS' for c in checks),
                       'failed': [c['requirement'] for c in checks if c['outcome'] == 'FAIL'],
                       'unknown': [c['requirement'] for c in checks if c['outcome'] == 'UNKNOWN'],
                       'historical': past and {'id': past, 'status': g.rec(past).get('status'), 'title': g.rec(past).get('label')}})
    return result


def engine_choice(opts) -> str | None:
    """Deterministic choice: the lowest-cost option that meets every requirement, then the shortest lead time."""
    passing = [o for o in opts if o['passes']]
    return min(passing, key=lambda o: (o['cost'] if o['cost'] is not None else 1e9, o['lead_time'] or 1e9))['id'] if passing else None


def _rule(rule_id, category, outcome, statement, explanation, evidence=()):
    return {'rule': rule_id, 'category': CATEGORY[category], 'outcome': outcome, 'statement': statement, 'explanation': explanation, 'evidence': list(evidence)}


def _rules(g, change, investigation, decision, impacted, opts, engine, configuration):
    # This change's inspections: those cited by the investigation and those measuring a characteristic of an impacted item.
    characteristics = {c for item in impacted for c in g.out(item, 'hasPMI')}
    cited = set(g.out(investigation.get('id'), 'hasEvidence'))
    measurements = [r for r in g.records.values() if r.get('measuredValue') is not None and g.out(r['id'], 'measuresCharacteristic')
                    and (r['id'] in cited or characteristics & set(g.out(r['id'], 'measuresCharacteristic')))]
    nonconforming = []
    for m in measurements:
        char = g.rec(g.one(g.out(m['id'], 'measuresCharacteristic')))
        low, high, value = _num(char.get('lowerLimit')), _num(char.get('upperLimit')), _num(m['measuredValue'])
        if None not in (low, high, value) and not low <= value <= high:
            nonconforming.append((m, char))
    compared = g.out(investigation.get('id'), 'comparedWith')
    chosen = next((o for o in opts if o['id'] == engine), None)
    recorded = g.one(g.out(decision.get('id'), 'recommendsAlternative'))
    applied = [g.rec(r) for r in g.out(investigation.get('id'), 'appliesRule')]
    history = [o['historical'] for o in opts if o['historical']]
    rules = [
        _rule('B01', 'scope', 'PASS' if impacted and configuration else 'UNKNOWN' if impacted else 'FAIL',
              'The change resolves to impacted objects within a configuration baseline',
              f"{len(impacted)} impacted object(s) resolved{' in configuration ' + configuration['id'] if configuration else '; no configuration baseline linked'}.", impacted),
        _rule('B02', 'evidence', 'FAIL' if nonconforming else 'PASS' if measurements else 'UNKNOWN', 'Inspections must conform to the characteristic they measure',
              ('; '.join(f"{m['id']} {m['measuredValue']} outside {c.get('lowerLimit')}–{c.get('upperLimit')} ({c['label']})" for m, c in nonconforming) + '. This is the defect the change corrects.')
              if nonconforming else 'All linked inspections conform.' if measurements else 'No inspection evidence linked.',
              [f"{m['id']}: {m['measuredValue']} (lot {g.one(g.out(m['id'], 'belongsToLot')) or '?'})" for m in measurements]),
        _rule('B03', 'evidence', 'PASS' if compared else 'UNKNOWN', 'A comparison baseline separates cause from noise',
              f"Compared with {', '.join(compared)}." if compared else 'No comparison baseline is linked.', compared),
        _rule('B04', 'options', 'PASS' if chosen else 'FAIL', 'The recommended option meets every allocated requirement',
              f"{chosen['id']} passes all {len(chosen['checks'])} requirement checks." if chosen else 'No option meets every requirement.',
              [f"{o['id']}: fails {', '.join(o['failed'])}" for o in opts if o['failed']] + [f"{o['id']}: no evidence for {', '.join(o['unknown'])}" for o in opts if o['unknown']]),
        _rule('B05', 'options', 'PASS' if chosen and recorded == chosen['id'] else 'UNKNOWN' if not recorded else 'FAIL',
              '; '.join(r.get('rule') or r['label'] for r in applied) or 'The engineering decision record agrees with the evaluated option',
              (f"The recorded decision {decision.get('id')} applies {', '.join(r['id'] for r in applied) or 'the review rules'} and selects {recorded}, "
               f"{'the same option' if chosen and recorded == chosen['id'] else 'which differs from the evaluated option ' + (chosen['id'] if chosen else 'none')}.") if recorded else 'No engineering decision record is linked.',
              [r['id'] for r in applied]),
        _rule('B06', 'history', 'PASS' if history else 'UNKNOWN', 'Recalled cases are weighed but rechecked against current evidence',
              f"{', '.join(g.out(investigation.get('id'), 'recallsInvestigation')) or 'Past cases'} recalled; {len(history)} past disposition(s) linked; every option is revalidated now."
              if history else 'No past case is linked.', [f"{h['id']}: {h['status']}" for h in history]),
        _rule('B07', 'approval', 'NOT_YET_APPLICABLE', 'Engineering approval is recorded before the change is implemented',
              f"{change['id']} is {change.get('status', 'open')}{', ' + change['implementationStatus'].lower() if change.get('implementationStatus') else ''}; "
              f"{'no engineering approval recorded' if _is_false(change.get('engineeringApproved')) else 'approval recorded'}.", []),
    ]
    counts = {k: sum(r['outcome'] == k for r in rules) for k in ('PASS', 'FAIL', 'UNKNOWN', 'NOT_YET_APPLICABLE')}
    return {'rules': rules, 'counts': counts, 'release_recommendation': 'READY_FOR_SCENARIOS' if chosen else 'BLOCKED',
            'note': 'B02 records the defect the change corrects and does not block the corrective decision. B07 applies once the decision is approved.'}


def resolve(change_id: str, data: dict[str, Any] | None = None, evidence_mode: str | None = None) -> dict[str, Any]:
    """Resolve one change. data: records and links in the loaded shape (see build_data); default: the published graph."""
    g = Graph(data or dataset_for(change_id))
    change = g.rec(change_id)
    impacted = g.out(change_id, 'impacts')
    if not change or not impacted:
        raise LookupError(f'Unknown change: {change_id}')
    decision, investigation = _investigation(g, change_id)
    opts = options(g, investigation, impacted) if investigation else []
    engine = engine_choice(opts)
    recorded = g.rec(g.one(g.out(decision.get('id'), 'recommendsAlternative')))
    slots = {o['proposed_part']['id'] for o in opts if o['proposed_part']}
    items, tops = [], set()
    for item_id in impacted:
        record = g.rec(item_id)
        graph = _paths(g, item_id)
        tops.update(path[-1]['id'] for path in graph['paths'])
        replacement = g.rec(g.one(g.out(engine, 'proposedPart'))) if engine else {}
        if item_id in slots and replacement and replacement['id'] != item_id:
            change_type, new = 'replace', _version(replacement)
        else:
            change_type, new = 'revise', {**_version(record), 'name': f"{record['label']} (revised by the change)"}
        items.append({'id': item_id, 'change_type': change_type, 'old': _version(record), 'new': new,
                      'where_used': [{'platform': path[-1]['id'], 'option': path[1]['id'] if len(path) > 2 else path[-1]['id'], 'quantity': 1} for path in graph['paths']],
                      'affected_baselines': [], 'graph_impact': graph,
                      'warnings': ['Engineering approval is not recorded.'] if _is_false(record.get('engineeringApproved')) else [],
                      'effectivity': [], 'risk': None, 'disposition_hint': None})
    configuration = g.rec(g.one(c for top in tops for c in g.into(top, 'contains')))
    g.as_of = configuration.get('assessmentDate') or g.as_of  # each scenario's baseline carries its own assessment date
    for item in items:
        item['graph_impact']['as_of'] = g.as_of
        item['affected_baselines'] = [{'baseline': configuration['id'], 'revision': configuration.get('revision') or g.rec(next(iter(tops), '')).get('revision', '—')}] if configuration else []
    occurrence_ids = sorted(g.out(investigation.get('id'), 'hasEvidence'))
    # Why the defect was not caught (8D escape point). Recorded by quality; never inferred from a comparison.
    escape_ids = sorted(g.out(investigation.get('id'), 'hasEscapePointEvidence'))
    evidence_ids = set(occurrence_ids + escape_ids + g.out(investigation.get('id'), 'comparedWith'))
    evidence_ids |= {m for e in list(evidence_ids) for m in g.into(g.one(g.out(e, 'belongsToLot')) or '', 'belongsToLot')}
    profile = g.profile and {'id': g.profile['id'], 'version': g.profile['version'], 'decided_by': g.profile.get('decided_by'), 'hash': g.profile['hash']}
    return {'scenario': 'investigation', 'mapping_profile': profile,
            'change_order': {'id': change_id, 'title': change['label'], 'state': change.get('status', 'Open'),
                             'organization': g.rec(next(iter(tops), '')).get('label', ''), 'created': g.as_of, 'reason': investigation.get('finding', '')},
            'triggered_by': [{'id': investigation['id'], 'kind': investigation.get('documentType', 'Investigation')}] if investigation else [],
            'complete': bool(investigation), 'missing': [] if investigation else ['No investigation is linked to the change.'], 'as_of': g.as_of,
            'evidence_mode': evidence_mode or _evidence_mode(change), 'affected_items': items, 'options': opts, 'engine_choice': engine,
            'recorded_decision': decision and {'id': decision['id'], 'option': recorded.get('id'), 'recommendation': decision.get('recommendation'),
                                               'rationale': decision.get('rationale'), 'containment': decision.get('containment'), 'status': decision.get('status')},
            'evidence': [{'id': r['id'], 'title': r['label'], 'class': r['class'], 'lot': g.one(g.out(r['id'], 'belongsToLot')),
                          'value': r.get('measuredValue') or r.get('temperature'), 'result': r.get('result') or r.get('observation')}
                         for r in (g.rec(e) for e in sorted(evidence_ids)) if r],
            'findings': {'occurrence_cause': occurrence_ids, 'escape_point': escape_ids},
            'configuration': configuration.get('id') if configuration else None,
            'rules': _rules(g, change, investigation, decision, impacted, opts, engine, configuration)}


def recommendation_context(result: dict[str, Any]) -> dict[str, Any]:
    """Numbered facts the AI agent must cite."""
    evidence = []

    def add(source, text):
        evidence.append({'id': f'E{len(evidence) + 1}', 'source': source, 'text': text})
    for option in result['options']:
        add(option['id'], f"{option['title']}: {option['cost']} {option['cost_unit']}, lead time {option['lead_time']} {option['lead_time_unit']}.")
        for check in option['checks']:
            add(check['evidence'] or option['id'], f"{option['id']} {check['title']}: measured {check['measured']} {check['unit']} vs {check['operator']} {check['limit']} -> {check['outcome']}.")
        if option['historical']:
            add(option['historical']['id'], f"Past {option['historical']['title']}: {option['historical']['status']}.")
    for rule in result['rules']['rules']:
        add(rule['rule'], f"{rule['rule']} {rule['outcome']}: {rule['explanation']}")
    escape = set((result.get('findings') or {}).get('escape_point') or [])
    for item in result.get('evidence') or []:
        if item.get('id') in escape and item.get('value'):
            add(item['id'], f"Escape point ({item.get('result') or 'recorded'}): {item['value']}")
    return {'change': result['change_order'], 'options': [o['id'] for o in result['options']],
            'options_failing_requirements': [o['id'] for o in result['options'] if not o['passes']], 'engine_choice': result['engine_choice'], 'evidence': evidence}


def _evidence_ids(value, known) -> list[str]:
    """Accept ["E1"], "E1", "E1, E3" or [1, 3]; keep only the id form the gate checks."""
    items = value if isinstance(value, list) else re.split(r'[,;\s]+', str(value or ''))
    ids = []
    for item in items:
        text = str(item).strip().strip('[]()"\'').upper()
        if text.isdigit():
            text = f'E{text}'
        if text and text not in ids:
            ids.append(text)
    return ids


def normalize_proposal(proposal, options, known):
    """Small local models format citations loosely; normalize them before the gate, never invent them."""
    if not isinstance(proposal, dict):
        return proposal
    def option_id(value):
        text = str(value or '').strip()
        return next((o for o in options if o.lower() == text.lower()), None) or next((o for o in options if o.lower() in text.lower()), text)
    proposal = dict(proposal)
    proposal['option'] = option_id(proposal.get('option'))
    proposal['rationale'] = [{**r, 'evidence': _evidence_ids(r.get('evidence'), known)} for r in proposal.get('rationale') or [] if isinstance(r, dict)]
    assessments = proposal.get('assessments') or []
    if isinstance(assessments, dict):  # {"OPT-A": {...}} or {"OPT-A": "text"}
        assessments = [{'option': k, **(v if isinstance(v, dict) else {'assessment': v})} for k, v in assessments.items()]
    proposal['assessments'] = [{**a, 'option': option_id(a.get('option')), 'assessment': a.get('assessment') or a.get('text'),
                                'evidence': _evidence_ids(a.get('evidence'), known)} for a in assessments if isinstance(a, dict)]
    return proposal


def assessment_form(options) -> str:
    """The assessments list with one entry per option to fill in; a small model otherwise assesses only its own pick."""
    return json.dumps([{'option': o, 'assessment': '...', 'evidence': ['E1']} for o in options])


def apply_recommendation(context, proposal, model, error) -> dict[str, Any]:
    """Gate the agent's proposal: a listed option, one meeting every requirement when any does, every reason cited."""
    problems, known = [], {e['id'] for e in context['evidence']}
    proposal = normalize_proposal(proposal, context['options'], known)
    pick = (proposal or {}).get('option')
    rationale = [r for r in (proposal or {}).get('rationale', []) if isinstance(r, dict) and r.get('text')]
    if error:
        problems.append(error)
    elif pick not in context['options']:
        problems.append(f'The proposed option {pick!r} is not one of the considered options.')
    elif pick in context['options_failing_requirements'] and context['engine_choice']:
        problems.append(f'{pick} fails a requirement while {context["engine_choice"]} meets all of them.')
    if not error and (not rationale or any(not r.get('evidence') or not set(r['evidence']) <= known for r in rationale)):
        problems.append('Every reason must cite existing evidence ids.')
    assessments = [a for a in (proposal or {}).get('assessments', []) if isinstance(a, dict) and a.get('assessment')]
    covered = {a.get('option') for a in assessments}
    if not error and (covered != set(context['options']) or any(not a.get('evidence') or not set(a['evidence']) <= known for a in assessments)):
        missing = [o for o in context['options'] if o not in covered]
        problems.append('Every option needs an assessment that cites existing evidence ids.' + (f" Missing: {', '.join(missing)}." if missing else ''))
    accepted = not problems
    return {'accepted': accepted, 'problems': problems, 'proposed': pick, 'engine_choice': context['engine_choice'],
            'final': pick if accepted else context['engine_choice'], 'agrees_with_engine': accepted and pick == context['engine_choice'],
            'rationale': rationale if accepted else [], 'assessments': assessments if accepted else [], 'ccb_attention': [str(x) for x in (proposal or {}).get('ccb_attention', [])][:6] if accepted else [],
            'model': model, 'evidence': context['evidence']}
