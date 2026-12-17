"""Structured PDF of the EIF outcome, attached to the change in Windchill.

Written for the engineer or quality reviewer who opens it in Windchill: the conclusion first, then the facts it rests on,
then the audit trail; system identifiers are only in the last section. The wording comes from report_words.py. Every page
has a header (record title, Windchill change, revision) and a footer (generation time, JSON fingerprint, page x of y).
The JSON stays the record of truth; the PDF prints its SHA-256 so the two can be matched.
"""
from __future__ import annotations

import io
import textwrap
from datetime import datetime, timezone
from typing import Any

from . import report_words as words

PAGE_W, PAGE_H = 8.27, 11.69            # A4, inches
LEFT, RIGHT = 0.08, 0.92                # figure fractions
BODY_TOP, BODY_BOTTOM = 0.875, 0.085
TIGHT_BOTTOM = 0.068                    # just above the footer rule (0.062): used only to keep a short tail on the page
SHORT_TAIL = 0.12                       # a last page holding less than this is folded back when it fits
LINE = 0.0145                           # height of one 8.5 pt line
INK, MUTED, RULE, BAND, ACCENT = '#1a1a1a', '#5f6368', '#b0b7c3', '#eef1f5', '#0b3d91'
LABEL_COL = 0.30                        # label column width (fraction of body width)
VALUE_CHARS, FULL_CHARS = 72, 104       # wrap widths at 8.5 pt
LEAD_CHARS = 78                         # wrap width of the conclusion (10 pt bold)
TITLE = 'Change Impact Assessment Record'


# Words for the JSON field options[].coverage.
COVERAGE = {
    'verified': 'Occurrence cause and escape point evidence verified',
    'requires_verification': 'Source evidence needs verification',
    'incomplete': 'Occurrence cause and escape point evidence incomplete',
    'requirements_met': 'Meets every requirement; occurrence cause and escape point evidence not checked',
    'requirements_not_met': 'Does not meet every requirement',
}


def _text(value: Any) -> str:
    if value in (None, '', [], {}):
        return 'Not recorded'
    if isinstance(value, dict):
        if value.get('preferred_option_iris'):
            ids = ', '.join(_short(i) for i in value['preferred_option_iris'])
            basis = str(value.get('basis') or '').replace('_', ' ')
            return f'{ids} ({basis})' if basis else ids
        label = value.get('label') or value.get('name') or value.get('title')
        iri = value.get('option_iri') or value.get('iri')
        if label:
            return f'{label} ({iri.rsplit(":", 1)[-1]})' if iri else str(label)
        if iri:
            return iri.rsplit(':', 1)[-1].replace('-', ' ')
        return ', '.join(f'{k}: {v}' for k, v in value.items())
    return str(value)


def _short(iri: Any) -> str:
    """The readable tail of an IRI or URN (urn:eif:option:OPT-B -> OPT-B)."""
    text = str(iri or '')
    return text.rstrip('/#').rsplit('#', 1)[-1].rsplit('/', 1)[-1].rsplit(':', 1)[-1] or text


def _when(value: Any) -> str:
    text = str(value or '')
    return text[:16].replace('T', ' ') + ' UTC' if len(text) >= 16 else _text(value)


HEADLINE = {
    'needs_evidence': 'Do not release the permanent correction yet. The evidence needed to release it is not complete.',
    'review_required': 'Ready for engineering review. A reviewer decides in Windchill; EIF does not release the change.',
}


def _main_capa(document: dict[str, Any]) -> dict[str, Any]:
    capas = (document.get('linked_quality') or {}).get('capas') or []
    return next((c for c in capas if c.get('cause') and c.get('options')), capas[0] if capas else {})


def _conclusion(document: dict[str, Any]) -> list[tuple]:
    """Section 1: the decision first, then what is known, what is missing and what to do."""
    d, capa = document.get('decision') or {}, _main_capa(document)
    key = str(d.get('disposition') or '')
    assessed = ('Assessed on', _when((document.get('eif') or {}).get('completed_at')))
    out: list[tuple] = [('lead', HEADLINE.get(key) or (f"Decision: {key.replace('_', ' ')}." if key else 'No decision is recorded.'))]
    if capa and d.get('checked_reason'):   # the decision found nothing to check; the facts are in the linked CAPA
        name = f"CAPA {capa['number']}"
        known = f'{name} has no accepted root cause.'
        if capa.get('cause'):
            confirmed = capa.get('cause_status') == 'confirmed'
            known = f"{name} gives a {'confirmed' if confirmed else 'probable'} cause: {words.plain(capa['cause'])}"
            if capa.get('support') and not confirmed:
                known += f" It rests on {capa['support']}, not on a test."
        return out + [('rows', [('What is known', known), ('Why it is on hold', words.answer({'basis': d['checked_reason']})[2]),
                                ('What is missing', words.missing(capa)),
                                ('What to do next', f'Record the missing items in {name}, then have this change assessed again.'), assessed])]
    reason = d.get('rationale')
    return out + [('rows', [('Reason', words.STATUS_CLAUSE.sub('', reason) if isinstance(reason, str) else reason),
                            ('Recommended option', d.get('recommendation')), ('What to do next', d.get('next_action')), assessed])]


def _change(document: dict[str, Any]) -> list[tuple]:
    """Section 2: what is changed, on which parts, and which products contain them."""
    w, found = document.get('windchill') or {}, document.get('linked_quality') or {}
    change = found.get('change') or {}
    affected = {p['number'] for p in change.get('parts') or []}
    chains = {part: paths for c in found.get('capas') or [] for part, paths in (c.get('where_used') or {}).items() if part in affected}
    rows = [('Windchill change', f"{w.get('change_number')}" + (f" - {change['title']}" if change.get('title') else ''))]
    if change:
        rows += [('Status in Windchill', change.get('state')), ('Purpose', change.get('description')),
                 ('Parts changed', '; '.join(f"{p['number']} {p['name']}".strip() for p in change.get('parts') or []) or 'No part is named on the change.'),
                 ('Where these parts are used', ' '.join(words.where_used(chains)) or 'Not read for this report.')]
        tops = words.top_assemblies(chains)
        if tops:
            rows.append(('Products affected', f"{words.joined(tops)} contain{'s' if len(tops) == 1 else ''} the changed parts. Check {'it' if len(tops) == 1 else 'them'} again after the change."))
    return [('rows', rows)]


def _linked_capas(document: dict[str, Any]) -> list[tuple]:
    """Section 3: the quality problem behind the change, its cause, and whether a person reviewed it."""
    found = document.get('linked_quality') or {}
    out: list[tuple] = []
    for c in found.get('capas') or []:
        out.append(('rows', [
            ('Linked CAPA', f"{c['number']} - {c['title']}"),
            *([('Problem', words.sentence(c['problem']))] if c.get('problem') else []),
            *([('Lot', words.joined(c['lots']))] if c.get('lots') else []),
            ('Cause', words.plain(c['cause']) if c['cause'] else 'No accepted root cause.'),
            *([('Standing of the cause', words.standing(c['cause_status']) + '.')] if c['cause'] else []),
            ('Why it was not caught', words.sentence(c['escape_point']) if c['escape_point'] else words.NOT_CAUGHT_UNKNOWN),
            ('Cause confirmed by', c['reviewed_by'] or 'No one yet. The cause is an EIF proposal.'),
            ('Options selected by', c['selected_by'] or 'No one yet. The options are EIF proposals.')]))
    if found.get('unread'):
        out.append(('para', 'The records linked to this change could not be read from Windchill when this was written.'))
    return out


def _disposition(document: dict[str, Any]) -> list[tuple]:
    """Section 4: the questions behind the decision, and what the decision means for each option."""
    a, capa = document.get('disposition_analysis'), _main_capa(document)
    out: list[tuple] = []
    if a:
        out = [('para', 'EIF passes a change to engineering review when one option is shown to meet every requirement, or when an authorized '
                        'reviewer has verified the cause and why the defect was not caught. Questions marked * decide this.'),
               ('table', ('Question', 'Answer', 'What the records show'),
                [(q + (' *' if c['decides'] else ''), r, b) for c in a['checks'] for q, r, b in [words.answer(c)]], (0.34, 0.14, 0.52))]
    if capa.get('options') and not document.get('options'):
        hold = (document.get('decision') or {}).get('disposition') == 'needs_evidence'
        out.append(('table', ('Option', 'Parts', 'Position now', 'Proof needed'), [(
            f"{o['id']} {words.plain(o['title'])}", ', '.join(o['parts']) or 'None named',
            'For engineering review' if not hold else 'Not on hold: the CAPA team decides' if o.get('type') == 'containment' else 'On hold until its effect is shown',
            words.proof(o.get('verification')) or 'The option does not say how its effect is shown.') for o in capa['options']], (0.36, 0.17, 0.21, 0.26)))
    elif a and a['options']:
        out.append(('table', ('Option', 'Position now', 'Reason'), [(o['option'], o['result'], o['why']) for o in a['options']], (0.36, 0.22, 0.42)))
    return out or [('para', 'The questions behind the decision were not kept with this result.')]


def _past_records(document: dict[str, Any]) -> list[tuple]:
    """Section 5: earlier changes and CAPAs on the same parts; records with the same title, status and result share a row."""
    found = document.get('linked_quality') or {}
    history = found.get('history') or []
    if not history:
        return []
    total = found.get('history_total', len(history))
    grouped: dict[tuple, list[str]] = {}
    for h in history:
        grouped.setdefault((h['kind'], h['title'], h['state'], tuple(h['parts']), words.earlier_result(h['decision'])), []).append(h['number'])
    text = 'One other Windchill record names the same parts.' if total == 1 else f'{total} other Windchill changes and CAPAs name the same parts' + \
        (f'; the {len(history)} most relevant are listed.' if total > len(history) else '.')
    repeats = [h['number'] for h in history if h['same_title']]
    if repeats:
        text += f" Change{'s' if len(repeats) > 1 else ''} {words.joined(repeats)} {'have' if len(repeats) > 1 else 'has'} the same title as this one. Check that the work is not done twice."

    def label(kind: str, numbers: list[str]) -> str:
        names = ', '.join(numbers)
        return names if names.startswith('CAPA') else f"{'Change' if kind == 'CR' else 'CAPA'}{'s' if len(numbers) > 1 else ''} {names}"
    return [('para', text), ('table', ('Record', 'Title and status', 'Same parts', 'What EIF recorded'),
            [(label(kind, numbers), f'{title} ({state})', ', '.join(parts), result)
             for (kind, title, state, parts, result), numbers in grouped.items()], (0.18, 0.32, 0.17, 0.33))]


def blocks(document: dict[str, Any], json_sha256: str) -> list[tuple]:
    """Layout-independent content: ('section', title) | ('lead', text) | ('para', text) | ('rows', [(label, value)]) | ('table', head, rows)."""
    w, e = document.get('windchill') or {}, document.get('eif') or {}
    evidence = document.get('evidence') or {}
    if isinstance(evidence, dict):
        evidence = [(k.replace('_', ' ').capitalize(), v) for k, v in evidence.items() if k != 'decision_run_id']
    else:
        evidence = [(f'Evidence reference {i + 1}', v if isinstance(v, str) else ', '.join(f'{k} {x}' for k, x in v.items()))
                    for i, v in enumerate(evidence)]
    findings = [(str(i + 1), _text(f.get('type')).replace('_', ' ').capitalize(), _short(f.get('record')))
                for i, f in enumerate(document.get('findings') or []) if isinstance(f, dict)]
    options = [(_short(o.get('option')), COVERAGE.get(o.get('coverage')) or _text(o.get('coverage')).replace('_', ' ').capitalize())
               for o in document.get('options') or [] if isinstance(o, dict)]
    precedent = document.get('precedents') if isinstance(document.get('precedents'), dict) else {}
    precedents = [(_text(c.get('past_record')), _text(c.get('past_disposition')), f"{_text(c.get('current_option'))}: {_text(c.get('current_check'))}")
                  for c in precedent.get('cases') or [] if isinstance(c, dict)]
    lessons = [(_text(x.get('part')), _text(x.get('lesson')), f"{_text(x.get('source'))} ({_text(x.get('approved_by'))})")
               for x in document.get('lessons') or [] if isinstance(x, dict)]
    approvals = document.get('approvals') or []
    quality = [*_linked_capas(document),
               *([('table', ('#', 'Finding', 'Source record'), findings, (0.06, 0.34, 0.60))] if findings else []),
               *([('table', ('Option', 'What was checked'), options, (0.30, 0.70))] if options else [])]
    history = _past_records(document)
    return [
        ('section', '1  Conclusion'),
        *_conclusion(document),
        ('section', '2  The change and the parts it affects'),
        *_change(document),
        ('section', '3  The quality problem behind the change'),
        *(quality or [('para', 'This result names no linked CAPA or engineering investigation.')]),
        ('section', '4  How the decision was reached'),
        *_disposition(document),
        ('section', '5  Earlier records and lessons learned'),
        *([('para', f"{_text(precedent.get('summary'))} Past decisions are weighed as evidence; each option was "
                    'checked again against current requirements.'),
           ('table', ('Past record', 'Decision then', 'Current option and check'), precedents, (0.24, 0.38, 0.38))]
          if precedents else [] if history else [('para', 'No earlier record was linked to this assessment.')]),
        *history,
        *([('table', ('Part', 'Approved lesson', 'From (approved by)'), lessons, (0.18, 0.54, 0.28))] if lessons else
          [('para', 'No approved lesson exists for these parts yet. Quality approves lessons when a change or CAPA is closed.')]),
        ('section', '6  Approvals in EIF Change Control'),
        ('para', words.approval_statement(approvals)),
        *([('para', reviewer)] if (reviewer := words.assigned_reviewer(((document.get('linked_quality') or {}).get('change') or {}).get('owner'), approvals)) else []),
        *([('table', ('Step', 'Name', 'Date and time', 'How'),
            [(words.STEP.get(str(a.get('action')), _text(a.get('action')).capitalize()), _text(a.get('by')), _when(a.get('at')), words.approval_way(a))
             for a in approvals], (0.28, 0.22, 0.24, 0.26))] if approvals else []),
        ('para', 'This record is advice. Approval and release of the change stay in Windchill.'),
        ('section', '7  References for traceability'),
        ('rows', [('EIF change request', e.get('change_request_number')), ('EIF change order', e.get('change_order_number')), ('EIF case', e.get('case_id')),
                  ('Windchill iteration', w.get('iteration')), ('Windchill object', w.get('object_id')), ('Decision run', e.get('decision_run_id')),
                  *evidence, ('Data file format', document.get('contract')), ('Data file SHA-256', json_sha256)]),
    ]


def _approved_in(approvals: list[dict]) -> str:
    if not approvals:
        return 'No approval recorded'
    return 'EIF (automatic)' if all(a.get('automatic') for a in approvals) else 'EIF Change Control'


def outcome_meta(document: dict[str, Any], json_sha256: str) -> dict[str, str]:
    w, e = document.get('windchill') or {}, document.get('eif') or {}
    return {'title': TITLE, 'record_number': f"EIF-IA-{w.get('change_number')}-{w.get('iteration')}",
            'prepared_by': 'EIF impact analysis agent', 'approved_in': _approved_in(document.get('approvals') or []),
            'reference': f"Windchill change {w.get('change_number')}", 'eif_reference': f"EIF {e.get('change_request_number') or ''}",
            'fingerprint': json_sha256,
            'note': 'Advisory record, uncontrolled when printed. The attached JSON file holds the same result as data.'}


class _Pages:
    def __init__(self, meta: dict[str, str], bottom: float = BODY_BOTTOM):
        self.figures: list = []
        self.bottom = bottom
        self.meta = meta
        self.generated = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
        self.y = 0.0
        self.new_page()

    def new_page(self):
        from matplotlib.figure import Figure
        self.fig = Figure(figsize=(PAGE_W, PAGE_H))
        self.figures.append(self.fig)
        self.y = BODY_TOP
        if len(self.figures) == 1:
            self.control_block()

    def need(self, height: float):
        if self.y - height < self.bottom:
            self.new_page()

    def rule(self, y: float, color: str = RULE, width: float = 0.6):
        from matplotlib.lines import Line2D
        self.fig.add_artist(Line2D([LEFT, RIGHT], [y, y], color=color, linewidth=width))

    def band(self, y: float, height: float, color: str = BAND):
        from matplotlib.patches import Rectangle
        self.fig.add_artist(Rectangle((LEFT, y - height), RIGHT - LEFT, height, facecolor=color, edgecolor='none', zorder=0))

    def put(self, x: float, y: float, text: str, size: float = 8.5, bold: bool = False, color: str = INK, ha: str = 'left'):
        self.fig.text(x, y, text, fontsize=size, weight='bold' if bold else 'normal', color=color, va='top', ha=ha,
                      family='DejaVu Sans')

    def control_block(self):
        m = self.meta
        self.put(LEFT, self.y, m['title'], 15, True, ACCENT)
        self.y -= 0.03
        rows = [('Record number', m['record_number'], 'Revision', m.get('revision', '1')),
                ('Prepared by', m['prepared_by'], 'Classification', 'Advisory - internal'),
                ('Approved in', m['approved_in'], 'Issued', self.generated)]
        top = self.y
        for label, value, label2, value2 in rows:
            self.band(self.y + 0.004, 0.019, BAND)
            self.put(LEFT + 0.008, self.y, label, 8, True, MUTED)
            self.put(LEFT + 0.16, self.y, _text(value), 8.5)
            self.put(0.53, self.y, label2, 8, True, MUTED)
            self.put(0.66, self.y, _text(value2), 8.5)
            self.y -= 0.021
        self.rule(top + 0.006, ACCENT, 1.2)
        self.rule(self.y + 0.004, ACCENT, 1.2)
        self.y -= 0.02

    def section(self, title: str):
        self.need(0.06)
        self.y -= 0.008
        self.put(LEFT, self.y, title, 10.5, True, ACCENT)
        self.y -= 0.019
        self.rule(self.y + 0.004, ACCENT, 0.8)
        self.y -= 0.006

    def lead(self, text: str):
        """The conclusion of the record, in one emphasised statement."""
        lines = textwrap.wrap(text, LEAD_CHARS) or ['']
        height = len(lines) * LINE * 1.25 + 0.014
        self.need(height)
        self.band(self.y + 0.004, height - 0.004, '#d9e1ee')
        for i, line in enumerate(lines):
            self.put(LEFT + 0.008, self.y - 0.003 - i * LINE * 1.25, line, 10, True)
        self.y -= height + 0.004

    def para(self, text: str):
        lines = textwrap.wrap(text, FULL_CHARS) or ['']
        self.need(len(lines) * LINE)
        for line in lines:
            self.put(LEFT, self.y, line)
            self.y -= LINE
        self.y -= 0.006

    def rows(self, rows: list):
        x_value = LEFT + LABEL_COL * (RIGHT - LEFT)
        for i, (label, value) in enumerate(rows):
            lines = textwrap.wrap(_text(value), VALUE_CHARS, break_long_words=True) or ['']
            height = len(lines) * LINE + 0.006
            self.need(height)
            if i % 2 == 0:
                self.band(self.y + 0.003, height)
            self.put(LEFT + 0.008, self.y, str(label), 8.5, True, MUTED)
            for j, line in enumerate(lines):
                self.put(x_value, self.y - j * LINE, line)
            self.y -= height
            self.rule(self.y + 0.003, RULE, 0.4)
        self.y -= 0.01

    def table(self, head: tuple, rows: list, widths: tuple = (0.06, 0.25, 0.35, 0.34)):
        """Columns as fractions of the body width; cells wrap and the row grows to the tallest cell."""
        body = RIGHT - LEFT
        xs = [LEFT + 0.008 + body * sum(widths[:i]) for i in range(len(widths))]
        chars = [max(4, int(w * FULL_CHARS) - 2) for w in widths]
        first = max([len(textwrap.wrap(_text(c), n) or ['']) for c, n in zip(rows[0], chars)] if rows else [1])
        self.need(LINE + 0.006 + first * LINE + 0.006)   # the heading never stands alone at the foot of a page
        self.band(self.y + 0.004, LINE + 0.006, '#d9e1ee')
        for x, h in zip(xs, head):
            self.put(x, self.y, h, 8.5, True)
        self.y -= LINE + 0.006
        for row in rows:
            cells = [textwrap.wrap(_text(c) if c not in (None, '') else '', n, break_long_words=True) or [''] for c, n in zip(row, chars)]
            height = max(len(c) for c in cells) * LINE + 0.006
            self.need(height)
            for x, lines in zip(xs, cells):
                for j, line in enumerate(lines):
                    self.put(x, self.y - j * LINE, line)
            self.y -= height
            self.rule(self.y + 0.003, RULE, 0.4)
        self.y -= 0.01

    def frame(self):
        total = len(self.figures)
        for n, fig in enumerate(self.figures, 1):
            self.fig = fig
            # Header
            self.put(LEFT, 0.962, 'Engineering Intelligence Fabric  |  Quality management record', 8, True, ACCENT)
            self.put(RIGHT, 0.962, f"{self.meta['reference']}  |  Rev {self.meta.get('revision', '1')}", 8, False, MUTED, 'right')
            self.put(LEFT, 0.945, self.meta['title'], 7.5, False, MUTED)
            self.put(RIGHT, 0.945, self.meta['eif_reference'], 7.5, False, MUTED, 'right')
            self.rule(0.927, ACCENT, 1.0)
            # Footer
            self.rule(0.062, RULE, 0.6)
            self.put(LEFT, 0.054, self.meta['note'][:120], 7, False, MUTED)
            self.put(RIGHT, 0.054, f'Page {n} of {total}', 7.5, True, INK, 'right')
            self.put(LEFT, 0.040, f"Generated {self.generated}  |  Fingerprint {self.meta['fingerprint'][:16]}...", 7, False, MUTED)


def render(document: dict[str, Any], json_sha256: str, revision: int = 1) -> bytes:
    """PDF bytes. Raises ImportError when matplotlib is not installed in this runtime."""
    return render_record({**outcome_meta(document, json_sha256), 'revision': str(revision)}, blocks(document, json_sha256))


def _fill(meta: dict[str, str], content: list[tuple], bottom: float) -> '_Pages':
    pages = _Pages(meta, bottom)
    for block in content:
        getattr(pages, block[0])(*block[1:])
    return pages


def layout(meta: dict[str, str], content: list[tuple]) -> '_Pages':
    """Lay out the record; a last page holding only a short tail (one or two rows) is avoided by using the space
    down to the footer rule, when that saves the page."""
    pages = _fill(meta, content, BODY_BOTTOM)
    if len(pages.figures) > 1 and BODY_TOP - pages.y < SHORT_TAIL:
        tight = _fill(meta, content, TIGHT_BOTTOM)
        if len(tight.figures) < len(pages.figures):
            pages = tight
    pages.frame()
    return pages


def render_record(meta: dict[str, str], content: list[tuple]) -> bytes:
    """PDF bytes for any EIF quality record (same header, footer and document-control block)."""
    from matplotlib.backends.backend_pdf import PdfPages
    pages = layout(meta, content)
    buffer = io.BytesIO()
    with PdfPages(buffer, metadata={'Title': f"{meta['title']} - {meta['reference']}", 'Creator': 'EIF'}) as pdf:
        for figure in pages.figures:
            pdf.savefig(figure)
    return buffer.getvalue()
