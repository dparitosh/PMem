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
LINE = 0.0145                           # height of one 8.5 pt line
INK, MUTED, RULE, BAND, ACCENT = '#1a1a1a', '#5f6368', '#b0b7c3', '#eef1f5', '#0b3d91'
LABEL_COL = 0.30                        # label column width (fraction of body width)
VALUE_CHARS, FULL_CHARS = 72, 104       # wrap widths at 8.5 pt
TITLE = 'Change Impact Assessment Record'


def _text(value: Any) -> str:
    if value in (None, '', [], {}):
        return 'Not recorded'
    if isinstance(value, dict):
        return str(value.get('option_iri') or ', '.join(f'{k}: {v}' for k, v in value.items()))
    return str(value)


def _when(value: Any) -> str:
    text = str(value or '')
    return text[:16].replace('T', ' ') + ' UTC' if len(text) >= 16 else _text(value)


def blocks(document: dict[str, Any], json_sha256: str) -> list[tuple]:
    """Layout-independent content: ('section', title) | ('rows', [(label, value)]) | ('table', head, rows) | ('para', text)."""
    w, e, d = document.get('windchill') or {}, document.get('eif') or {}, document.get('decision') or {}
    evidence = document.get('evidence') or {}
    if isinstance(evidence, dict):
        evidence = [(k.replace('_', ' ').capitalize(), v) for k, v in evidence.items()]
    else:
        evidence = [(f'Item {i + 1}', v if isinstance(v, str) else ', '.join(f'{k} {x}' for k, x in v.items()))
                    for i, v in enumerate(evidence)]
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
        ('section', '4  Evidence references'),
        ('rows', evidence or [('Evidence', None)]),
        ('section', '5  Approvals (EIF Change Control)'),
        ('table', ('#', 'Step', 'By', 'Date / time'), approvals or [('-', 'None recorded', '', '')]),
        ('section', '6  Record integrity'),
        ('rows', [('Record format', document.get('contract')), ('JSON SHA-256', json_sha256),
                  ('Decision run', e.get('decision_run_id'))]),
    ]


class _Pages:
    def __init__(self, document: dict[str, Any], json_sha256: str):
        self.figures: list = []
        self.w, self.e = document.get('windchill') or {}, document.get('eif') or {}
        self.sha = json_sha256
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
        if self.y - height < BODY_BOTTOM:
            self.new_page()

    def rule(self, y: float, color: str = RULE, width: float = 0.6):
        self.fig.add_artist(__import__('matplotlib.lines', fromlist=['Line2D']).Line2D(
            [LEFT, RIGHT], [y, y], color=color, linewidth=width))

    def band(self, y: float, height: float, color: str = BAND):
        from matplotlib.patches import Rectangle
        self.fig.add_artist(Rectangle((LEFT, y - height), RIGHT - LEFT, height, facecolor=color, edgecolor='none', zorder=0))

    def put(self, x: float, y: float, text: str, size: float = 8.5, bold: bool = False, color: str = INK, ha: str = 'left'):
        self.fig.text(x, y, text, fontsize=size, weight='bold' if bold else 'normal', color=color, va='top', ha=ha,
                      family='DejaVu Sans')

    def control_block(self):
        self.put(LEFT, self.y, TITLE, 15, True, ACCENT)
        self.y -= 0.03
        rows = [('Record number', f"EIF-IA-{self.w.get('change_number')}-{self.w.get('iteration')}", 'Revision', '1'),
                ('Prepared by', 'EIF impact analysis agent', 'Classification', 'Advisory - internal'),
                ('Approved in', 'EIF Change Control', 'Issued', self.generated)]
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

    def table(self, head: tuple, rows: list):
        cols = [LEFT + 0.008, LEFT + 0.05, LEFT + 0.25, LEFT + 0.56]
        self.need(LINE * 3)
        self.band(self.y + 0.004, LINE + 0.006, '#d9e1ee')
        for x, h in zip(cols, head):
            self.put(x, self.y, h, 8.5, True)
        self.y -= LINE + 0.006
        for row in rows:
            self.need(LINE + 0.006)
            for x, cell in zip(cols, row):
                self.put(x, self.y, textwrap.shorten(str(cell), 40, placeholder='...'))
            self.y -= LINE + 0.006
            self.rule(self.y + 0.003, RULE, 0.4)
        self.y -= 0.01

    def frame(self):
        total = len(self.figures)
        for n, fig in enumerate(self.figures, 1):
            self.fig = fig
            # Header
            self.put(LEFT, 0.962, 'Enterprise Intelligence Framework  |  Quality management record', 8, True, ACCENT)
            self.put(RIGHT, 0.962, f"Windchill change {self.w.get('change_number')}  |  Rev 1", 8, False, MUTED, 'right')
            self.put(LEFT, 0.945, TITLE, 7.5, False, MUTED)
            self.put(RIGHT, 0.945, f"EIF {self.e.get('change_request_number') or ''}", 7.5, False, MUTED, 'right')
            self.rule(0.927, ACCENT, 1.0)
            # Footer
            self.rule(0.062, RULE, 0.6)
            self.put(LEFT, 0.054, 'Advisory record - uncontrolled when printed. The JSON outcome is the record of truth.', 7, False, MUTED)
            self.put(RIGHT, 0.054, f'Page {n} of {total}', 7.5, True, INK, 'right')
            self.put(LEFT, 0.040, f'Generated {self.generated}  |  JSON SHA-256 {self.sha[:16]}...', 7, False, MUTED)


def render(document: dict[str, Any], json_sha256: str) -> bytes:
    """PDF bytes. Raises ImportError when matplotlib is not installed in this runtime."""
    from matplotlib.backends.backend_pdf import PdfPages

    pages = _Pages(document, json_sha256)
    for block in blocks(document, json_sha256):
        getattr(pages, block[0])(*block[1:])
    pages.frame()
    buffer = io.BytesIO()
    title = f"{TITLE} - Windchill change {(document.get('windchill') or {}).get('change_number')}"
    with PdfPages(buffer, metadata={'Title': title, 'Creator': 'EIF', 'Subject': 'Change impact assessment'}) as pdf:
        for figure in pages.figures:
            pdf.savefig(figure)
    return buffer.getvalue()
