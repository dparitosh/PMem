"""The installer's "Fix now?" step runs in Windows PowerShell; it once stopped with 'Argument types do not match'."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
POWERSHELL = shutil.which('powershell.exe')


@pytest.mark.skipif(not POWERSHELL, reason='Windows PowerShell only')
@pytest.mark.parametrize('kind,expected', [('db-existing', 'CREATED db.example'), ('db-new', 'ASKED-CREATED')])
def test_each_offered_fix_is_asked_and_run(tmp_path, kind, expected):
    source = (ROOT / 'deploy/infra/windows/install-oneclick.ps1').read_text(encoding='utf-8-sig')
    step = source[source.index('function Invoke-Fixes {'):source.index('# ====', source.index('function Invoke-Fixes {'))]
    script = tmp_path / 'offer.ps1'
    script.write_text('''$ErrorActionPreference = 'Stop'
$fixes = New-Object System.Collections.Generic.List[object]
$fixes.Add(@{Name='fixture'; Kind='%s'; Host='db.example'; Port='5432'; Role='r'; Db='d'; Schema='s'; Ssl='disable'})
function Read-Value([string]$Label, [string]$Default) { if ($Label -like 'Has the EIF database*') { 'n' } else { $Default } }
function New-EifDatabase { if ($args[0] -eq 'db.example') { Write-Host 'CREATED db.example' } else { Write-Host 'ASKED-CREATED' }; $true }
%s
Invoke-Fixes
''' % (kind, step), encoding='utf-8-sig')
    run = subprocess.run([POWERSHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0 and expected in run.stdout, run.stdout + run.stderr
