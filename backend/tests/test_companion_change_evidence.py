"""The Companion reads change orders, agent workflows and supplier notices named in a question."""
import asyncio

from backend.agentic_service import change_intelligence_routes as routes
from backend.agentic_service.companion_context import change_context


def test_named_change_order_and_notice_become_citable_evidence(tmp_path, monkeypatch):
    routes._module()
    from computer_oem_npi import change, change_workflow
    monkeypatch.setattr(change, 'STORE', tmp_path / 'change-intake.json')
    from computer_oem_npi import viewer
    flow = change_workflow.start(viewer.DS, 'ECO-NB14-0031', ['SITE-AUS'], 'analyst')
    result = asyncio.run(change_context('What is the impact of eco-nb14-0031 and SN-2026-0412?'))
    assert result['status'] == 'available'
    labels = [e['label'] for e in result['evidence']]
    assert labels[0].startswith('ECO-NB14-0031') and labels[1] == f"Agent workflow {flow['id']} for ECO-NB14-0031" and labels[2] == 'Supplier notice SN-2026-0412'
    eco = result['evidence'][0]
    assert eco['resource_id'] == 'https://plm.eif-dt.example/change/ECO-NB14-0031' and eco['source_id'] == 'ECO-NB14-0031'
    assert 'ssd-1t rev A -> ssd-1t-c rev A' in eco['description'] and 'golden baseline' in eco['description']
    assert '2027-01-18' in result['evidence'][1]['description']


def test_questions_without_change_identifiers_add_nothing():
    assert asyncio.run(change_context('Which parts have PMI?')) == {'evidence': [], 'status': 'not_requested'}
    assert asyncio.run(change_context('ECO-UNKNOWN-1'))['status'] == 'not_found'
