<#
.SYNOPSIS Start, stop or check the Computer OEM NPI module (rule viewer and governance API).
.DESCRIPTION
  Optional extension of the NEXUS release. It runs in the application's Python environment
  (backend\.dt_venv; all dependencies are already in backend\requirements-lock.txt) and reads the
  application's .env.local for database scope and the language-model provider. It listens on loopback
  only unless COEM_HOST is set; publish it to users only through the customer's HTTPS gateway.
  Rule proposals and decisions require a personal project approval key.
.EXAMPLE
  powershell -NoProfile -ExecutionPolicy Bypass -File .\backend\plugins\computer_oem_npi\scripts\manage-module.ps1 -Action Start
#>
[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][ValidateSet('Start', 'Stop', 'Status')][string]$Action,
  [int]$Port = 8190
)
$ErrorActionPreference = 'Stop'
$moduleRoot = Split-Path -Parent $PSScriptRoot
$releaseRoot = (Resolve-Path (Join-Path $moduleRoot '..\..\..')).Path
$python = Join-Path $releaseRoot 'backend\.dt_venv\Scripts\python.exe'
$logDir = Join-Path $releaseRoot 'logs\computer-oem-npi'
$pidFile = Join-Path $logDir 'viewer.pid'
New-Item -ItemType Directory -Force $logDir | Out-Null

function Get-ModuleProcess {
  if (-not (Test-Path -LiteralPath $pidFile)) { return $null }
  $id = [int](Get-Content -LiteralPath $pidFile -Raw)
  $process = Get-Process -Id $id -ErrorAction SilentlyContinue
  if ($process -and $process.ProcessName -like 'python*') { return $process }
  return $null
}

function Test-Ready {
  try { return (Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3).status -eq 'ok' } catch { return $false }
}

switch ($Action) {
  'Status' {
    $process = Get-ModuleProcess
    if ($process -and (Test-Ready)) { "Computer OEM NPI module is running (PID $($process.Id), port $Port)." }
    elseif ($process) { "Process $($process.Id) exists but /health is not answering on port $Port." }
    else { 'Computer OEM NPI module is not running.' }
  }
  'Stop' {
    $process = Get-ModuleProcess
    if ($process) { Stop-Process -Id $process.Id; "Stopped Computer OEM NPI module (PID $($process.Id))." }
    else { 'Computer OEM NPI module was not running.' }
    Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
  }
  'Start' {
    if (Get-ModuleProcess) { throw 'The module is already running. Use -Action Status or Stop first.' }
    if (-not (Test-Path -LiteralPath $python)) { throw "Application Python runtime not found: $python. Install the NEXUS release first." }
    $env:COEM_PORT = "$Port"
    $env:PYTHONDONTWRITEBYTECODE = '1'  # keep the backend release fingerprint stable
    $process = Start-Process -FilePath $python -ArgumentList '-m', 'computer_oem_npi.viewer' -WorkingDirectory $moduleRoot `
      -RedirectStandardOutput (Join-Path $logDir 'viewer.out.log') -RedirectStandardError (Join-Path $logDir 'viewer.err.log') `
      -WindowStyle Hidden -PassThru
    Set-Content -LiteralPath $pidFile -Value $process.Id
    # Allow up to 90 s: first start imports rdflib and loads the dataset, and no bytecode cache is written.
    for ($i = 0; $i -lt 90 -and -not (Test-Ready) -and -not $process.HasExited; $i++) { Start-Sleep -Seconds 1 }
    if (-not (Test-Ready)) {
      $errTail = (Get-Content -LiteralPath (Join-Path $logDir 'viewer.err.log') -Tail 15 -ErrorAction SilentlyContinue) -join "`n"
      $state = if ($process.HasExited) { "exited with code $($process.ExitCode)" } else { 'still running but not answering /health' }
      throw "The module did not become ready on port $Port ($state). Last stderr lines:`n$errTail`nFull logs: $logDir"
    }
    "Computer OEM NPI module ready at http://127.0.0.1:$Port/ (PID $($process.Id)). Logs: $logDir"
  }
}
