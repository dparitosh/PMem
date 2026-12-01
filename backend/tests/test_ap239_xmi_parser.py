"""AP239 (product life cycle support) XMI parsing across UML XMI export styles."""
from backend.Services.ap239_parser import parse_ap239_xmi, model_statistics

XMI_25 = """<?xml version="1.0" encoding="UTF-8"?>
<xmi:XMI xmlns:xmi="http://www.omg.org/spec/XMI/20131001" xmlns:uml="http://www.omg.org/spec/UML/20131001">
  <uml:Model xmi:id="m" xmi:type="uml:Model">
    <packagedElement xmi:id="pkg" xmi:type="uml:Package">
      <name>Domain_model</name>
      <packagedElement xmi:id="c1" xmi:type="uml:Class"><name>PartVersion</name></packagedElement>
      <packagedElement xmi:id="c2" xmi:type="uml:Class"><name>ActivityMethod</name></packagedElement>
      <packagedElement xmi:id="c3" xmi:type="uml:Class"><name>RequirementVersion</name></packagedElement>
      <packagedElement xmi:id="c4" xmi:type="uml:Class"><name>DocumentVersion</name></packagedElement>
      <packagedElement xmi:id="c5" xmi:type="uml:Class" name="AssemblyDefinition"/>
      <packagedElement xmi:id="a1" xmi:type="uml:Association"><name>uses</name></packagedElement>
    </packagedElement>
  </uml:Model>
</xmi:XMI>
"""


def test_xmi_25_packaged_classes_with_name_children_are_classified(tmp_path):
    # SMRL v12 STEPlib exports declare classes as packagedElement xmi:type="uml:Class"
    # with the name in a <name> child; older exports use a name attribute.
    path = tmp_path / "Domain_model.xmi"
    path.write_text(XMI_25, encoding="utf-8")
    model = parse_ap239_xmi(path)
    assert sorted(p.name for p in model.parts.values()) == ["AssemblyDefinition", "PartVersion"]
    assert [a.name for a in model.activities.values()] == ["ActivityMethod"]
    assert [r.name for r in model.requirements.values()] == ["RequirementVersion"]
    assert [d.name for d in model.documents.values()] == ["DocumentVersion"]
    assert model_statistics(model)["total_elements"] == 5
