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
Assert-EifTrackedServiceIdentities -Root $root -Snapshot $snapshot
# Request graceful shutdown together, before waiting on any individual service.
# Only verified launchers receive requests; PID reuse is rechecked by tree control.
foreach ($entry in $entries) {
  $allowedRuntimes = @((Get-EifServicePython -Root $root -ServiceId $entry.id -Mode shared), (Get-EifServicePython -Root $root -ServiceId $entry.id -Mode isolated))
  $pattern = '(?<![A-Za-z0-9_.])' + [regex]::Escape([string]$entry.module) + '(?![A-Za-z0-9_.])'
  foreach ($candidate in @($snapshot | Where-Object {
    $_.ExecutablePath -in $allowedRuntimes -and $_.CommandLine -match $pattern -and
    $_.CommandLine -match 'backend\.(eif|depo)_platform\.windows_runtime'
  })) {
    Set-Content -LiteralPath (Join-Path $stateDir "stop-$($candidate.ProcessId).request") -Value 'stop' -NoNewline
  }
}
$batchDeadline = (Get-Date).AddSeconds($ShutdownGraceSeconds)
Write-Host "Stopping EIF services together; shared graceful shutdown allowance: $ShutdownGraceSeconds seconds."
foreach ($entry in $entries) {
  $allowedRuntimes = @((Get-EifServicePython -Root $root -ServiceId $entry.id -Mode shared), (Get-EifServicePython -Root $root -ServiceId $entry.id -Mode isolated))
  Write-Host "Stopping $($entry.id)..."
  $module = [string]$entry.module
  $pattern = '(?<![A-Za-z0-9_.])' + [regex]::Escape($module) + '(?![A-Za-z0-9_.])'
  $roots = @($snapshot | Where-Object {
    $_.ExecutablePath -in $allowedRuntimes -and $_.CommandLine -match $pattern
  })
  foreach ($candidate in $roots) {
    Stop-EifProcessTree ([int]$candidate.ProcessId) $candidate.ExecutablePath $module $batchDeadline
    Remove-Item -LiteralPath (Join-Path $stateDir "stop-$($candidate.ProcessId).request") -Force -ErrorAction SilentlyContinue
  }
  $pidPath = Join-Path $stateDir ($entry.id + '.pid')
  if (Test-Path -LiteralPath $pidPath) {
    $trackedPid = [int](Get-Content -LiteralPath $pidPath)
    $current = Get-CimInstance Win32_Process -Filter "ProcessId = $trackedPid" -ErrorAction Stop
    $identity = Get-EifTrackedProcessState $current $allowedRuntimes $module
    if ($identity -eq 'reused') {
      $archive = Join-Path $stateDir 'stale-tracking'
      New-Item -ItemType Directory -Path $archive -Force | Out-Null
      $saved = Join-Path $archive ($entry.id + '-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N') + '.pid')
      Move-Item -LiteralPath $pidPath -Destination $saved -ErrorAction Stop
      Write-Warning "Archived stale tracking for $($entry.id), PID $trackedPid. Unrelated process was not stopped. Evidence: $saved"
      continue
    }
    if ($identity -eq 'owned') {
      Stop-EifProcessTree $trackedPid $current.ExecutablePath $module $batchDeadline
    }
    Remove-Item -LiteralPath $pidPath -Force
  }
}
if ($StopPostgres) {
  . (Join-Path $PSScriptRoot 'runtime-config.ps1')
  Import-EifEnvironment -Root $root -EnvFile $EnvFile
  if ($env:EIF_POSTGRES_MODE -eq 'service') {
    if (-not $env:EIF_POSTGRES_SERVICE_NAME) { throw 'Specify EIF_POSTGRES_SERVICE_NAME before stopping PostgreSQL.' }
    Stop-Service -Name $env:EIF_POSTGRES_SERVICE_NAME -ErrorAction Stop
  } elseif ($env:EIF_POSTGRES_MODE -eq 'portable') {
    if (-not $PostgresBinDir) { $PostgresBinDir = $env:EIF_POSTGRES_BIN_DIR }
    if (-not $PostgresDataDir) { $PostgresDataDir = $env:EIF_POSTGRES_DATA_DIR }
    if (-not $PostgresBinDir -or -not $PostgresDataDir) { throw 'Explicit PostgreSQL binary/data paths are required.' }
    & (Join-Path $PostgresBinDir 'pg_ctl.exe') stop -D $PostgresDataDir -m fast -w -t 60
    if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL stop failed.' }
  } else {
    throw 'Refusing to stop an external or unspecified PostgreSQL instance.'
  }
}
$pollerPidFile = Join-Path $stateDir 'windchill-poller.pid'
if (Test-Path -LiteralPath $pollerPidFile) {
  $pollerId = 0
  if ([int]::TryParse(([string](Get-Content -LiteralPath $pollerPidFile -Raw)).Trim(), [ref]$pollerId)) {
    $pollerProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $pollerId" -ErrorAction SilentlyContinue
    # Stop only the auto-pull process this file names; a reused PID is left alone.
    if ($pollerProcess -and $pollerProcess.CommandLine -match 'backend\.windchill_mcp\.poller') { Stop-Process -Id $pollerId -Force -ErrorAction SilentlyContinue }
  }
  Remove-Item -LiteralPath $pollerPidFile -Force -ErrorAction SilentlyContinue
}
Write-Host "EIF services stopped."
