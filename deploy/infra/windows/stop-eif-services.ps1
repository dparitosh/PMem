param(
  [switch]$StopPostgres,
  [string]$EnvFile = '.env.local',
  [string]$PostgresBinDir = "",
  [string]$PostgresDataDir = "",
  [ValidateRange(5,600)][int]$ShutdownGraceSeconds = 60
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$stateDir = Join-Path $root "logs\windows-services"
$manifestPath = Join-Path $root "deploy\infra\deployment\services.json"
. (Join-Path $PSScriptRoot 'process-control.ps1')
. (Join-Path $PSScriptRoot 'service-runtimes.ps1')
if (-not (Test-Path -LiteralPath $manifestPath)) { throw 'Service manifest is required for safe shutdown.' }
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$entries = @($manifest.workers) + @($manifest.services)
# Discover verified launchers even if tracking was lost. Shared tree control
# checks creation times, stops children first, and verifies listener cleanup.
$snapshot = @(Get-CimInstance Win32_Process -ErrorAction Stop)
Assert-DepoTrackedServiceIdentities -Root $root -Snapshot $snapshot
# Request graceful shutdown together, before waiting on any individual service.
# Only verified launchers receive requests; PID reuse is rechecked by tree control.
foreach ($entry in $entries) {
  $allowedRuntimes = @((Get-DepoServicePython -Root $root -ServiceId $entry.id -Mode shared), (Get-DepoServicePython -Root $root -ServiceId $entry.id -Mode isolated))
  $pattern = '(?<![A-Za-z0-9_.])' + [regex]::Escape([string]$entry.module) + '(?![A-Za-z0-9_.])'
  foreach ($candidate in @($snapshot | Where-Object {
    $_.ExecutablePath -in $allowedRuntimes -and $_.CommandLine -match $pattern -and
    $_.CommandLine -match 'backend\.depo_platform\.windows_runtime'
  })) {
    Set-Content -LiteralPath (Join-Path $stateDir "stop-$($candidate.ProcessId).request") -Value 'stop' -NoNewline
  }
}
$batchDeadline = (Get-Date).AddSeconds($ShutdownGraceSeconds)
Write-Host "Stopping EIF services together; shared graceful shutdown allowance: $ShutdownGraceSeconds seconds."
foreach ($entry in $entries) {
  $allowedRuntimes = @((Get-DepoServicePython -Root $root -ServiceId $entry.id -Mode shared), (Get-DepoServicePython -Root $root -ServiceId $entry.id -Mode isolated))
  Write-Host "Stopping $($entry.id)..."
  $module = [string]$entry.module
  $pattern = '(?<![A-Za-z0-9_.])' + [regex]::Escape($module) + '(?![A-Za-z0-9_.])'
  $roots = @($snapshot | Where-Object {
    $_.ExecutablePath -in $allowedRuntimes -and $_.CommandLine -match $pattern
  })
  foreach ($candidate in $roots) {
    Stop-DepoProcessTree ([int]$candidate.ProcessId) $candidate.ExecutablePath $module $batchDeadline
    Remove-Item -LiteralPath (Join-Path $stateDir "stop-$($candidate.ProcessId).request") -Force -ErrorAction SilentlyContinue
  }
  $pidPath = Join-Path $stateDir ($entry.id + '.pid')
  if (Test-Path -LiteralPath $pidPath) {
    $trackedPid = [int](Get-Content -LiteralPath $pidPath)
    $current = Get-CimInstance Win32_Process -Filter "ProcessId = $trackedPid" -ErrorAction Stop
    $identity = Get-DepoTrackedProcessState $current $allowedRuntimes $module
    if ($identity -eq 'reused') {
      $archive = Join-Path $stateDir 'stale-tracking'
      New-Item -ItemType Directory -Path $archive -Force | Out-Null
      $saved = Join-Path $archive ($entry.id + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N') + '.pid')
      Move-Item -LiteralPath $pidPath -Destination $saved -ErrorAction Stop
      Write-Warning "Archived stale tracking for $($entry.id), PID $trackedPid. Unrelated process was not stopped. Evidence: $saved"
      continue
    }
    if ($identity -eq 'owned') {
      Stop-DepoProcessTree $trackedPid $current.ExecutablePath $module $batchDeadline
    }
    Remove-Item -LiteralPath $pidPath -Force
  }
}
if ($StopPostgres) {
  . (Join-Path $PSScriptRoot 'runtime-config.ps1')
  Import-DepoEnvironment -Root $root -EnvFile $EnvFile
  if ($env:DEPO_POSTGRES_MODE -eq 'service') {
    if (-not $env:DEPO_POSTGRES_SERVICE_NAME) { throw 'Specify DEPO_POSTGRES_SERVICE_NAME before stopping PostgreSQL.' }
    Stop-Service -Name $env:DEPO_POSTGRES_SERVICE_NAME -ErrorAction Stop
  } elseif ($env:DEPO_POSTGRES_MODE -eq 'portable') {
    if (-not $PostgresBinDir) { $PostgresBinDir = $env:DEPO_POSTGRES_BIN_DIR }
    if (-not $PostgresDataDir) { $PostgresDataDir = $env:DEPO_POSTGRES_DATA_DIR }
    if (-not $PostgresBinDir -or -not $PostgresDataDir) { throw 'Explicit PostgreSQL binary/data paths are required.' }
    & (Join-Path $PostgresBinDir 'pg_ctl.exe') stop -D $PostgresDataDir -m fast -w -t 60
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL stop failed.' }
  } else {
    throw 'Refusing to stop an external or unspecified PostgreSQL instance.'
  }
}
Write-Host "EIF services stopped."
