"""The sign-in start waits for the graph database, then runs the normal start. Uses a copied script tree, never real services."""
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SHELL = shutil.which('powershell.exe')
SCRIPT = ROOT / 'deploy/infra/windows/eif-autostart.ps1'
pytestmark = pytest.mark.skipif(not SHELL, reason='Windows PowerShell required')


def _tree(tmp_path, port, failures=0):
    root = tmp_path / 'release with spaces'
    windows = root / 'deploy/infra/windows'
    windows.mkdir(parents=True)
    shutil.copy(SCRIPT, windows)
    (windows / 'runtime-config.ps1').write_text(
        f"function Read-EifEnvironment([string]$Root,[string]$EnvFile) {{ @{{NEO4J_URI='bolt://127.0.0.1:{port}'}} }}")
    (root / 'deploy/manage-eif.ps1').write_text(
        'param($Action,$EnvFile,[switch]$ElevatedRetry)\n'
        '$log=Join-Path $PSScriptRoot "calls.txt"; Add-Content $log "$Action $ElevatedRetry $(Split-Path $EnvFile -Leaf)"\n'
        f'if(@(Get-Content $log).Count -le {failures}){{exit 7}}; exit 0\n')
    (root / '.env.local').write_text('')
    tracking = root / 'logs/windows-services'
    tracking.mkdir(parents=True)
    (tracking / 'old.pid').write_text('4')
    os.utime(tracking / 'old.pid', (0, 10 ** 9))
    (tracking / 'current.pid').write_text('4')
    return root


def _run(root, attempts=3):
    return subprocess.Popen([SHELL, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(root / 'deploy/infra/windows/eif-autostart.ps1'),
                             '-Action', 'Run', '-PollSeconds', '1', '-RetrySeconds', '1', '-Attempts', str(attempts)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def _calls(root):
    path = root / 'deploy/calls.txt'
    return path.read_text().splitlines() if path.exists() else []


def test_it_waits_for_the_graph_database_then_starts_once(tmp_path):
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        root = _tree(tmp_path, server.getsockname()[1])
        process = _run(root)
        log = root / 'logs/windows-services/autostart.log'
        deadline = time.time() + 60
        while time.time() < deadline and not (log.exists() and 'Waiting for the graph database' in log.read_text()):
            time.sleep(.2)
        assert 'Waiting for the graph database' in log.read_text() and not _calls(root)
        server.listen(5)
        output, _ = process.communicate(timeout=90)
    assert process.returncode == 0, output
    assert _calls(root) == ['Start True .env.local']   # never asks for administrator rights at sign-in
    tracking = root / 'logs/windows-services'
    assert not (tracking / 'old.pid').exists() and (tracking / 'current.pid').exists()


@pytest.mark.parametrize('failures,code,calls', [(1, 0, 2), (9, 1, 2)])
def test_a_failed_start_is_tried_again_and_then_reported(tmp_path, failures, code, calls):
    with socket.socket() as server:
        server.bind(('127.0.0.1', 0))
        server.listen(5)
        root = _tree(tmp_path, server.getsockname()[1], failures)
        process = _run(root, attempts=2)
        output, _ = process.communicate(timeout=120)
    assert process.returncode == code and len(_calls(root)) == calls, output
    assert 'The start failed (code 7)' in output
