"""Readable PDF copy of the EIF outcome JSON, for people opening the change in Windchill.

The JSON stays the record of truth; the PDF prints its SHA-256 so the two can be matched.
"""
from __future__ import annotations

import io
import textwrap
from typing import Any

WIDTH = 92          # characters per line at 9 pt on A4
LINES_PER_PAGE = 62


def _lines(document: dict[str, Any], json_sha256: str) -> list[tuple[str, bool]]:
    w, e, d = document.get('windchill') or {}, document.get('eif') or {}, document.get('decision') or {}
    out: list[tuple[str, bool]] = []

    def head(text):
        out.extend([('', False), (text, True)])

    def row(label, value):
        shown = value if value not in (None, "") else "Not recorded"
        text = f'- {shown}' if label == '-' else f'{label}: {shown}'
        out.extend((part, False) for part in textwrap.wrap(text, WIDTH, subsequent_indent='    ') or [''])

    out.append(('EIF decision record (advisory)', True))
    row('Windchill change', f"{w.get('change_number')}  iteration {w.get('iteration')}")
    row('Windchill object', w.get('object_id'))
    row('EIF change request', e.get('change_request_number'))
    row('EIF change order', e.get('change_order_number'))
    row('Case', e.get('case_id'))
    row('Decision completed', e.get('completed_at'))
    head('Decision')
    for key, label in (('disposition', 'Disposition'), ('summary', 'Summary'), ('recommendation', 'Recommended option'),
                       ('rationale', 'Rationale'), ('next_action', 'Next action')):
        value = d.get(key)
        row(label, value.get('option_iri') or value if isinstance(value, dict) else value)
    head('Evidence')
    evidence = document.get('evidence') or ['None recorded']
    if isinstance(evidence, dict):
        evidence = [f'{key}: {value}' for key, value in evidence.items()]
    for item in evidence:
        row('-', item if isinstance(item, str) else ', '.join(f'{k} {v}' for k, v in item.items()))
    head('Approvals in EIF Change Control')
    for item in document.get('approvals') or [{'action': 'None recorded'}]:
        row('-', ' '.join(str(item.get(k) or '') for k in ('action', 'by', 'at')).strip())
    head('Integrity')
    row('JSON SHA-256', json_sha256)
    row('Note', 'Advisory record from EIF. It changes nothing in Windchill; approval and release stay in Windchill.')
    return out


def render(document: dict[str, Any], json_sha256: str) -> bytes:
    """PDF bytes. Raises ImportError when matplotlib is not installed in this runtime."""
    from matplotlib.backends.backend_pdf import PdfPages
    from matplotlib.figure import Figure

    lines = _lines(document, json_sha256)
    buffer = io.BytesIO()
    with PdfPages(buffer, metadata={'Title': 'EIF decision record', 'Creator': 'EIF'}) as pdf:
        for start in range(0, len(lines), LINES_PER_PAGE):
            figure = Figure(figsize=(8.27, 11.69))
            for index, (text, bold) in enumerate(lines[start:start + LINES_PER_PAGE]):
                figure.text(0.07, 0.95 - index * 0.0145, text, family='monospace',
                            fontsize=10 if bold else 8.5, weight='bold' if bold else 'normal', va='top')
            pdf.savefig(figure)
    return buffer.getvalue()
