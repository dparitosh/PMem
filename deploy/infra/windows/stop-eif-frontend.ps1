$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
. (Join-Path $PSScriptRoot 'process-control.ps1')
$expectedPython = Join-Path $root 'backend\.dt_venv\Scripts\python.exe'
$pidFile = Join-Path $root 'logs\windows-services\frontend.pid'

function Test-ProjectFrontend($Process) {
  return [bool]($Process -and $Process.ExecutablePath -ieq $expectedPython -and
    $Process.CommandLine -match '(?<![A-Za-z0-9_.])(?:http\.server|backend\.(?:eif|depo)_platform\.frontend_server)(?![A-Za-z0-9_.])' -and
    $Process.CommandLine -match 'frontend[\\/]dist')
}

# Inspect tracked and recoverable launchers from the same snapshot. A second
# CIM query can return different visibility or race with process termination.
$snapshot = @(Get-CimInstance Win32_Process -ErrorAction Stop)
$launchers = @($snapshot | Where-Object { Test-ProjectFrontend $_ })
if (Test-Path -LiteralPath $pidFile) {
  $recordedPid = 0
  if (-not [int]::TryParse(([string](Get-Content -LiteralPath $pidFile -Raw)).Trim(), [ref]$recordedPid) -or $recordedPid -le 0) {
    throw 'Invalid frontend PID file. Tracking retained for inspection.'
  }
  $recorded = $snapshot | Where-Object { $_.ProcessId -eq $recordedPid } | Select-Object -First 1
  if ($recorded -and (-not $recorded.ExecutablePath -or -not $recorded.CommandLine)) {
    throw "Windows did not expose the identity of frontend PID $recordedPid. Tracking retained; no process was stopped. Run manage-eif.ps1 from an elevated PowerShell or allow its UAC elevation request. If already elevated, inspect Windows process-access policy."
  }
  if ($recorded -and -not (Test-ProjectFrontend $recorded)) {
    throw "Recorded frontend PID $recordedPid has executable '$($recorded.ExecutablePath)', expected '$expectedPython', or its frontend command does not match. Tracking retained; no unrelated process was stopped."
  }
}
foreach ($launcher in $launchers) {
  # Launchers started before the platform package rename run backend.depo_platform.frontend_server.
  $module = if ($launcher.CommandLine -match 'backend\.(eif|depo)_platform\.frontend_server') { "backend.$($matches[1])_platform.frontend_server" } else { 'http.server' }
  Stop-EifProcessTree $launcher.ProcessId $expectedPython $module
}
if (Test-Path -LiteralPath $pidFile) { Remove-Item -LiteralPath $pidFile -Force }
Write-Host 'EIF frontend processes stopped. Untracked base-Python processes are not controlled.'
