"""Governed change-impact mapping profiles.

A profile maps the generic change-impact roles (impacts, considersAlternative, verifiedBy, ...) to the
predicates of a scenario's ontology vocabulary, and optionally maps requirements to the validation property
they are checked against. It replaces hard-coded mappings:

* the mapping agent (deterministic, optionally refined by the configured language model) SUGGESTS a mapping,
  each role with the evidence it rests on (link counts and an example triple from the data);
* a graph analyst PROPOSES a profile (accepting or editing the suggestion);
* a data steward APPROVES or rejects it with a personal approval key (role ``evidence_reviewer``); the
  proposer cannot approve their own profile;
* the change-impact adapter uses the newest APPROVED profile; until one exists it uses the built-in role names.

Nothing here writes to a source system. Profiles are stored as JSON (CI_PROFILE_STORE).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
ROLES: dict[str, str] = {
    'impacts': 'A change points to the parts, documents and operations it affects',
    'traceTo': 'A change points to its decision record',
    'basedOn': 'A decision rests on an investigation',
    'recommendsAlternative': 'A decision selects one option',
    'considersAlternative': 'An investigation lists the options it weighs',
    'verifiedBy': 'An option points to the test that validates it',
    'proposedPart': 'An option proposes a part',
    'derivedFrom': 'An option derives from a past case option',
    'hasRequirement': 'A product or assembly carries a requirement (limit, operator, unit)',
    'measuresCharacteristic': 'A measurement measures a characteristic with limits',
    'hasPart': 'Structure: a parent contains a child',
    'produces': 'Structure: an operation produces a part',
    'contains': 'A configuration baseline contains a product revision',
    'belongsToLot': 'Evidence belongs to a production lot',
    'hasEvidence': 'An investigation cites evidence',
    'hasEscapePointEvidence': 'An investigation records why the defect was not detected (escape point)',
    'comparedWith': 'An investigation is compared with a baseline',
    'appliesRule': 'An investigation applies a review rule',
    'recallsInvestigation': 'An investigation recalls a past case',
}
REQUIRED = ('impacts', 'considersAlternative', 'verifiedBy', 'hasRequirement', 'hasPart')
SYNONYMS = {  # common vocabulary variants the deterministic agent recognizes
    'impacts': ('affects', 'affectedItem', 'changes', 'hasAffectedObject'), 'considersAlternative': ('hasOption', 'hasAlternative', 'evaluatesOption'),
    'verifiedBy': ('validatedBy', 'testedBy', 'hasValidation'), 'hasRequirement': ('satisfies', 'requirement', 'hasSpec'),
    'hasPart': ('contains', 'hasComponent', 'usesPart', 'bomChild'), 'traceTo': ('tracksDecision', 'hasDecision'),
    'basedOn': ('derivedFromInvestigation', 'references'), 'recommendsAlternative': ('selects', 'recommends'),
    'proposedPart': ('usesPart', 'proposes'), 'derivedFrom': ('basedOnPast', 'reuses'),
}
_LOCK = threading.Lock()


def _store() -> Path:
    return Path(os.getenv('CI_PROFILE_STORE', REPO / 'data' / 'change-impact' / 'profiles.json'))


def _read() -> dict[str, Any]:
    path = _store()
    return json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'profiles': []}


def _write(state: dict[str, Any]) -> None:
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(state, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _hash(predicates: dict, checks: dict) -> str:
    return hashlib.sha256(json.dumps({'predicates': predicates, 'checks': checks}, sort_keys=True).encode()).hexdigest()


def profiles() -> list[dict[str, Any]]:
    return list(reversed(_read()['profiles']))


def active() -> dict[str, Any] | None:
    approved = [p for p in _read()['profiles'] if p['status'] == 'approved']
    return approved[-1] if approved else None


def coverage(predicates: dict[str, str], links: list[tuple[str, str, str]]) -> list[dict[str, Any]]:
    present: dict[str, list[tuple[str, str, str]]] = {}
    for link in links:
        present.setdefault(link[1], []).append(link)
    rows = []
    for role, meaning in ROLES.items():
        predicate = predicates.get(role, role)
        found = present.get(predicate, [])
        rows.append({'role': role, 'meaning': meaning, 'predicate': predicate, 'required': role in REQUIRED, 'links': len(found),
                     'example': ' → '.join(found[0]) if found else None,
                     'status': 'mapped' if found else 'missing' if role in REQUIRED else 'optional-missing'})
    return rows


def suggest(links: list[tuple[str, str, str]], records: dict[str, dict]) -> dict[str, Any]:
    """Deterministic mapping agent: exact role names first, then known synonyms, then the closest name; each with evidence."""
    names = sorted({pred for _, pred, _ in links})
    used, predicates, basis = set(), {}, {}
    for role in ROLES:
        choice, how = None, None
        if role in names:
            choice, how = role, 'same name in the data'
        else:
            synonym = next((s for s in SYNONYMS.get(role, ()) if s in names and s not in used), None)
            if synonym:
                choice, how = synonym, 'known vocabulary variant'
            else:
                close = difflib.get_close_matches(role, [n for n in names if n not in used], n=1, cutoff=0.75)
                if close:
                    choice, how = close[0], 'closest name; confirm'
        if choice:
            used.add(choice)
            predicates[role] = choice
            example = next(link for link in links if link[1] == choice)
            basis[role] = {'how': how, 'links': sum(1 for link in links if link[1] == choice), 'example': ' → '.join(example)}
    checks = {}
    for rid, req in records.items():
        if req.get('limit') is None or not req.get('unit'):
            continue
        unit = str(req['unit']).strip().lower()
        prop = next((k[:-5] for r in records.values() for k, v in r.items() if k.endswith('_unit') and str(v).strip().lower() == unit and k[:-5] in r), None)
        if prop:
            checks[rid] = prop
    return {'predicates': predicates, 'checks': checks, 'basis': basis, 'unmapped': [r for r in ROLES if r not in predicates], 'available_predicates': names}


def propose(predicates: dict[str, str], checks: dict[str, str], actor: str, basis: dict | None, suggested_by: str, source: str, note: str = '') -> dict[str, Any]:
    unknown = sorted(set(predicates) - set(ROLES))
    if unknown:
        raise ValueError(f'Unknown roles: {", ".join(unknown)}')
    with _LOCK:
        state = _read()
        version = 1 + max((p['version'] for p in state['profiles']), default=0)
        profile = {'id': 'CIP-' + uuid.uuid4().hex[:8], 'version': version, 'status': 'proposed', 'source': source,
                   'predicates': {k: v for k, v in predicates.items() if v}, 'checks': {k: v for k, v in checks.items() if v},
                   'basis': basis or {}, 'suggested_by': suggested_by, 'proposed_by': actor, 'proposed_at': _now(), 'note': note[:400]}
        profile['hash'] = _hash(profile['predicates'], profile['checks'])
        state['profiles'].append(profile)
        _write(state)
    return profile


def decide(profile_id: str, approve: bool, steward: str, reason: str) -> dict[str, Any]:
    with _LOCK:
        state = _read()
        profile = next((p for p in state['profiles'] if p['id'] == profile_id), None)
        if profile is None:
            raise LookupError(f'Unknown profile: {profile_id}')
        if profile['status'] != 'proposed':
            raise ValueError(f'Profile {profile_id} is already {profile["status"]}.')
        if steward.strip().lower() == str(profile['proposed_by']).strip().lower():
            raise ValueError('The proposer cannot approve their own mapping profile.')
        if approve:
            for other in state['profiles']:
                if other['status'] == 'approved':
                    other['status'] = 'superseded'
                    other['superseded_by'] = profile_id
        profile.update(status='approved' if approve else 'rejected', decided_by=steward, decided_at=_now(), reason=reason[:400])
        _write(state)
    return profile
