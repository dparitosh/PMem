"""A new installation must approve every workflow the Import and KPI pages need."""
import json
from pathlib import Path

from backend.ceim.contract import contract
from backend.data_pipeline_service.job_definitions import validate_definition

ROOT = Path(__file__).resolve().parents[2]
DEFINITIONS = json.loads((ROOT / 'deploy/infra/deployment/baseline-data-jobs.json').read_text(encoding='utf-8'))['definitions']


def test_every_bundled_workflow_is_valid_and_unique():
    assert [validate_definition(item) for item in DEFINITIONS] == [[]] * len(DEFINITIONS)
    keys = [(item['job_id'], item['version']) for item in DEFINITIONS]
    assert len(set(keys)) == len(keys)


def test_newest_import_workflow_accepts_every_source_of_the_earlier_ones():
    versions = sorted((tuple(map(int, item['version'].split('.'))), set(item['allowed_standards']))
                      for item in DEFINITIONS if item['job_id'] == 'semantic-source-validation')
    newest = versions[-1][1]
    assert 'sysml-v1' in newest
    assert all(standards <= newest for _, standards in versions)
    for standard in newest:
        contract.mapping_pack(standard)


def test_reporting_tables_can_be_prepared_after_installation():
    assert {'graph-source-snapshot', 'rdf-semantic-materialize', 'semantic-business-mart'} <= {item['job_type'] for item in DEFINITIONS}
