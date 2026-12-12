import json
import pytest
from backend.ceim.mbse_adapter import mbse_to_ceim_batch
from backend.ceim.reqif_adapter import reqif_to_ceim_batch


def test_v1_preserves_requirement_and_satisfaction():
    data = b'<x:XMI xmlns:x="http://www.omg.org/XMI" xmlns:s="urn:sysml"><packagedElement x:id="b" x:type="uml:Class" name="Block"/><packagedElement x:id="r" x:type="uml:Class"/><packagedElement x:id="d" x:type="uml:Dependency" client="b" supplier="r"/><s:Requirement base_Class="r"/><s:Satisfy base_Dependency="d"/></x:XMI>'
    batch = mbse_to_ceim_batch(data, version='1')
    assert next(e for e in batch['entities'] if e['id'].endswith(':r'))['ceim_type'] == 'Requirement'
    assert batch['relationships'][0]['relationship'] == 'SATISFIES'


def test_v2_preserves_containment_and_rejects_missing_owner():
    data = [{'@id': 'p', '@type': 'Package'}, {'@id': 'r', '@type': 'RequirementUsage', 'owner': {'@id': 'p'}}]
    batch = mbse_to_ceim_batch(json.dumps(data).encode(), version='2')
    assert batch['relationships'][0]['relationship'] == 'HAS_PART'
    assert batch['entities'][1]['ceim_type'] == 'Requirement'
    with pytest.raises(ValueError, match='unresolved'):
        mbse_to_ceim_batch(json.dumps(data[1:]).encode(), version='2')


def test_reqif_nested_references():
    batch = reqif_to_ceim_batch(b'<REQ-IF><SPEC-OBJECT IDENTIFIER="a"/><SPEC-OBJECT IDENTIFIER="b"/><SPEC-RELATION IDENTIFIER="relation-ab"><SOURCE><SPEC-OBJECT-REF>a</SPEC-OBJECT-REF></SOURCE><TARGET><SPEC-OBJECT-REF>b</SPEC-OBJECT-REF></TARGET></SPEC-RELATION></REQ-IF>')
    assert len(batch['relationships']) == 1


def test_v1_specialised_requirements_and_stereotypes_describe_one_element():
    data = (b'<x:XMI xmlns:x="http://www.omg.org/spec/XMI/20131001" xmlns:s="http://www.omg.org/spec/SysML/20181001/SysML" xmlns:t="urn:tool">'
            b'<packagedElement x:id="b" x:type="uml:Class" name="Motor"/><packagedElement x:id="r" x:type="uml:Class" name="Speed"/>'
            b'<packagedElement x:id="d" x:type="uml:Abstraction" client="b" supplier="r"/>'
            b'<s:Block x:id="sb" base_Class="b"/><t:Owner x:id="tb" base_Class="b"/>'
            b'<s:functionalRequirement x:id="sr" base_Class="r" Text="High speed" Id="11"/><t:Owner x:id="tr" base_Class="r"/>'
            b'<s:Refine x:id="sd" base_Abstraction="d"/></x:XMI>')
    batch = mbse_to_ceim_batch(data, version='1')
    found = {item['id'].split(':')[-1]: item for item in batch['entities']}
    assert set(found) == {'b', 'r', 'd'}
    assert found['b']['properties']['model_type'] == 'Block'
    assert found['r']['ceim_type'] == 'Requirement'
    assert (found['r']['properties']['requirementText'], found['r']['properties']['identifier']) == ('High speed', '11')
    assert [(r['relationship'], r['provenance']['source_type']) for r in batch['relationships']] == [('TRACE_TO', 'REFINE')]
