"""Local routing, the service start ports and the baseline seed must agree on the data-pipeline port."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'deploy' / 'infra' / 'windows' / 'runtime-config.ps1'
SEED = ROOT / 'deploy' / 'infra' / 'deployment' / 'seed-eif-baseline-data-jobs.ps1'
MANIFEST = ROOT / 'deploy' / 'infra' / 'deployment' / 'services.json'
POWERSHELL = shutil.which('powershell.exe') or shutil.which('pwsh')


def run_ps(script: str) -> dict:
    result = subprocess.run(
        [POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', script],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode != 0:
        raise AssertionError(result.stderr or result.stdout)
    return json.loads(result.stdout)


def mapped_pipeline_port(values: str) -> str:
    return (
        f"$v = @{{{values}}}; "
        f"$m = Set-EifLocalServicePorts (Get-Content -LiteralPath '{MANIFEST}' -Raw | ConvertFrom-Json) $v; "
        "$p = @($m.services | Where-Object { $_.id -eq 'data-pipeline' })[0].port; "
        "$r = Resolve-EifRouting $v; "
        "@{ manifest_port = $p; routing_url = $r['DATA_PIPELINE_SERVICE_URL'] } | ConvertTo-Json -Compress"
    )


@unittest.skipUnless(POWERSHELL, 'PowerShell is required')
class SeedPipelinePortTests(unittest.TestCase):
    def setUp(self):
        self.prefix = f". '{RUNTIME}'; "

    def test_local_routing_without_base_port_uses_routing_default(self):
        # Regression: services started on the manifest port (the standard 8019) while routing and the
        # seed script used 8019, so the baseline seed was refused.
        data = run_ps(self.prefix + mapped_pipeline_port("EIF_ROUTING_MODE='local';AUTH_MODE='token'"))
        self.assertEqual(data['manifest_port'], 8019)
        self.assertTrue(data['routing_url'].endswith(':8019/api/v1'), data['routing_url'])

    def test_explicit_base_port_moves_services_and_routing_together(self):
        data = run_ps(self.prefix + mapped_pipeline_port("EIF_ROUTING_MODE='local';AUTH_MODE='token';EIF_LOCAL_SERVICE_BASE_PORT='8020'"))
        self.assertEqual(data['manifest_port'], 8029)
        self.assertTrue(data['routing_url'].endswith(':8029/api/v1'), data['routing_url'])

    def test_gateway_routing_keeps_manifest_port(self):
        data = run_ps(self.prefix + mapped_pipeline_port("EIF_ROUTING_MODE='gateway';AUTH_MODE='token';EIF_API_GATEWAY_URL='https://gw.example.test'"))
        self.assertEqual(data['manifest_port'], 8019)

    def test_seed_script_does_not_hard_code_the_pipeline_port(self):
        text = SEED.read_text(encoding='utf-8')
        self.assertNotIn(':8019', text)
        self.assertIn("Set-EifLocalServicePorts", text)
        self.assertIn("services.json", text)


if __name__ == '__main__':
    unittest.main()
