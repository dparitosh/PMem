"""Structured PDF of the EIF outcome, attached to the change in Windchill.

Quality-record layout: every page has a header (record title, record number, Windchill change, revision) and a footer
(classification, generation time, JSON fingerprint, page x of y). Page 1 opens with a document-control block; the body
is numbered sections with label/value tables and an approvals table. The JSON stays the record of truth; the PDF
prints its SHA-256 so the two can be matched.
"""
from __future__ import annotations

import io
import textwrap
from datetime import datetime, timezone
from typing import Any

PAGE_W, PAGE_H = 8.27, 11.69            # A4, inches
LEFT, RIGHT = 0.08, 0.92                # figure fractions
BODY_TOP, BODY_BOTTOM = 0.875, 0.085
TIGHT_BOTTOM = 0.068                    # just above the footer rule (0.062): used only to keep a short tail on the page
SHORT_TAIL = 0.12                       # a last page holding less than this is folded back when it fits
LINE = 0.0145                           # height of one 8.5 pt line
INK, MUTED, RULE, BAND, ACCENT = '#1a1a1a', '#5f6368', '#b0b7c3', '#eef1f5', '#0b3d91'
LABEL_COL = 0.30                        # label column width (fraction of body width)
VALUE_CHARS, FULL_CHARS = 72, 104       # wrap widths at 8.5 pt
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


def _disposition(document: dict[str, Any]) -> list[tuple]:
    """Section 3: the checks behind the disposition, what it means for each option, and the dispositions not given."""
    a = document.get('disposition_analysis')
    if not a:
        return []
    out: list[tuple] = [
        ('para', f"Disposition analysis: {a['met']} of {a['total']} checks met. {a['rule']}"),
        ('table', ('Check', 'Result', 'Basis'), [(c['check'] + (' (deciding)' if c['decides'] else ''), c['result'].capitalize(), c['basis']) for c in a['checks']],
         (0.32, 0.14, 0.54))]
    if a['options']:
        out.append(('table', ('Option', 'Disposition', 'Why'), [(o['option'], o['result'], o['why']) for o in a['options']], (0.36, 0.20, 0.44)))
    out.append(('table', ('Disposition considered', 'Given', 'Why'),
                [(x['disposition'].capitalize(), 'Yes' if x['given'] else 'No', x['why']) for x in a['alternatives']], (0.26, 0.10, 0.64)))
    return out


def _linked_capas(document: dict[str, Any]) -> list[tuple]:
    """Section 4: each linked CAPA's root cause and selected options, and whether a person reviewed them."""
    from .linked_quality import CAUSE_WORDS
    found = document.get('linked_quality') or {}
    out: list[tuple] = []
    for c in found.get('capas') or []:
        out += [('rows', [('Linked CAPA', f"{c['number']} {c['title']}"),
                          ('Occurrence cause', f"{c['cause']} ({CAUSE_WORDS.get(c['cause_status'], 'status not recorded')})" if c['cause'] else 'No accepted root cause'),
                          ('Escape point', c['escape_point'] or 'Not shown by the evidence'),
                          ('Root cause review', f"Confirmed by {c['reviewed_by']}" if c['reviewed_by'] else 'Agent result, not yet confirmed by a reviewer'),
                          ('Option selection', f"Selected by {c['selected_by']}" if c['selected_by'] else 'Recommended by the agent, not yet selected by a reviewer'),
                          ('Why these options', c['rationale'])])]
        if c['options']:
            out += [('table', ('Option', 'Action', 'Parts', 'How its effect is verified'),
                     [(o['id'], f"{str(o['type'] or '').capitalize()}: {o['title']}", ', '.join(o['parts']) or '-', o['verification'] or 'Not recorded') for o in c['options']],
                     (0.08, 0.40, 0.18, 0.34))]
    if found.get('unread'):
        out.append(('para', 'The records linked to this change could not be read from Windchill when this was written.'))
    return out


def _past_records(document: dict[str, Any]) -> list[tuple]:
    """Section 5: earlier changes and CAPAs on the same parts with the decision EIF wrote on each."""
    found = document.get('linked_quality') or {}
    history = found.get('history') or []
    if not history:
        return []
    repeats = [h['number'] for h in history if h['same_title']]
    out = [('para', f"Other Windchill changes and CAPAs on the same parts: {found.get('history_total', len(history))}"
                    + (f', the {len(history)} most relevant are listed' if found.get('history_total', 0) > len(history) else '') + '.'
                    + (f" Changes {', '.join(repeats)} have the same title as this one: check whether this repeats them." if repeats else '')),
           ('table', ('Record', 'Title and state', 'Same parts', 'Decision recorded then'),
            [(h['number'] if h['number'].startswith('CAPA') else f"{'Change' if h['kind'] == 'CR' else 'CAPA'} {h['number']}", f"{h['title']} ({h['state']})", ', '.join(h['parts']), h['decision']) for h in history],
            (0.18, 0.30, 0.18, 0.34))]
    return out


def blocks(document: dict[str, Any], json_sha256: str) -> list[tuple]:
    """Layout-independent content: ('section', title) | ('rows', [(label, value)]) | ('table', head, rows) | ('para', text)."""
    w, e, d = document.get('windchill') or {}, document.get('eif') or {}, document.get('decision') or {}
    evidence = document.get('evidence') or {}
    if isinstance(evidence, dict):
        evidence = [(k.replace('_', ' ').capitalize(), v) for k, v in evidence.items()]
    else:
        evidence = [(f'Reference {i + 1}', v if isinstance(v, str) else ', '.join(f'{k} {x}' for k, x in v.items()))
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
    approvals = [(str(i + 1), _text(a.get('action')).capitalize(), _text(a.get('by')), _when(a.get('at')))
                 for i, a in enumerate(document.get('approvals') or [])]
    return [
        ('section', '1  Purpose and scope'),
        ('para', f"This record gives the EIF impact assessment for Windchill change {w.get('change_number')} "
                 f"(iteration {w.get('iteration')}). It is advisory: it changes nothing in Windchill, where approval "
                 'and release stay.'),
        ('section', '2  Change identification'),
        ('rows', [('Windchill change', w.get('change_number')), ('Iteration', w.get('iteration')),
                  ('Windchill object', w.get('object_id')), ('EIF change request', e.get('change_request_number')),
                  ('EIF change order', e.get('change_order_number')), ('EIF case', e.get('case_id'))]),
        ('section', '3  Assessment outcome'),
        ('rows', [('Disposition', _text(d.get('disposition')).replace('_', ' ').capitalize()), ('Summary', d.get('summary')),
                  ('Recommended option', d.get('recommendation')), ('Rationale', d.get('rationale')),
                  ('Next action', d.get('next_action')), ('Assessment completed', _when(e.get('completed_at')))]),
        *_disposition(document),
        ('section', '4  Evidence'),
        *_linked_capas(document),
        *([('table', ('#', 'Finding', 'Source record'), findings, (0.06, 0.34, 0.60))] if findings else []),
        *([('table', ('Option', 'What was checked'), options, (0.30, 0.70))] if options else []),
        ('rows', evidence or [('Evidence', None)]),
        ('section', '5  Historical precedents and lessons learned'),
        *([('para', f"{_text(precedent.get('summary'))} Past dispositions are weighed as evidence; each option was "
                    'checked again against current requirements.'),
           ('table', ('Past record', 'Disposition then', 'Current option and check'), precedents, (0.24, 0.38, 0.38))]
          if precedents else [] if (document.get('linked_quality') or {}).get('history') else [('para', 'No past case was linked to this assessment.')]),
        *_past_records(document),
        ('para', 'Lessons learned on the affected parts (approved by quality at earlier change or CAPA closure):'),
        ('table', ('Part', 'Lesson', 'From (approved by)'), lessons or [('-', 'No approved lesson on these parts yet.', '')],
         (0.18, 0.54, 0.28)),
        ('section', '6  Approvals (EIF Change Control)'),
        ('table', ('#', 'Step', 'By', 'Date / time'), approvals or [('-', 'None recorded', '', '')], (0.06, 0.25, 0.35, 0.34)),
        ('section', '7  Record integrity'),
        ('rows', [('Record format', document.get('contract')), ('JSON SHA-256', json_sha256),
                  ('Decision run', e.get('decision_run_id'))]),
    ]


def outcome_meta(document: dict[str, Any], json_sha256: str) -> dict[str, str]:
    w, e = document.get('windchill') or {}, document.get('eif') or {}
    return {'title': TITLE, 'record_number': f"EIF-IA-{w.get('change_number')}-{w.get('iteration')}",
            'prepared_by': 'EIF impact analysis agent', 'approved_in': 'EIF Change Control',
            'reference': f"Windchill change {w.get('change_number')}", 'eif_reference': f"EIF {e.get('change_request_number') or ''}",
            'fingerprint': json_sha256,
            'note': 'Advisory record - uncontrolled when printed. The JSON outcome is the record of truth.'}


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
        self.need(LINE * 3)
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
