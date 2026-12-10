import pytest

pytest.importorskip('matplotlib')
from backend.windchill_mcp import outcome_pdf

DOC = {'contract': 'eif-windchill-outcome-v1', 'windchill': {'change_number': '00004', 'iteration': 'v1', 'object_id': 'OR:x:1'},
       'eif': {'change_request_number': 'CR-1', 'completed_at': '2026-12-09T10:25:43Z'},
       'decision': {'disposition': 'needs_evidence', 'rationale': 'r ' * 300}, 'evidence': {'run_id': 'x'},
       'approvals': [{'action': 'accept', 'by': 'a', 'at': '2026-12-09T10:20:57Z'}] * 40}


def test_structured_sections_and_pages():
    titles = [b[1] for b in outcome_pdf.blocks(DOC, 'f' * 64) if b[0] == 'section']
    assert titles[0].startswith('1  Purpose') and titles[-1].startswith('6  Record integrity')
    pages = outcome_pdf._Pages(DOC, 'f' * 64)
    for block in outcome_pdf.blocks(DOC, 'f' * 64):
        getattr(pages, block[0])(*block[1:])
    assert len(pages.figures) >= 2   # long content flows onto further pages, each framed
    assert outcome_pdf.render(DOC, 'f' * 64).startswith(b'%PDF')
