param(
  [string]$EnvFile = ".env.local",
  [string]$PostgresBinDir = "",
  [string]$PostgresDataDir = "",
  [string]$BindHost = "",
  [ValidateRange(1, 3600)]
  [int]$ServiceStartupTimeoutSeconds = 600,
  [switch]$SkipPostgres,
  [switch]$EnableSpark,
  [switch]$EnablePipelineScheduler,
  [switch]$EnableNeo4jSparkConnector,
  [switch]$EnablePostgresSparkConnector
)

$ErrorActionPreference = "Stop"
Write-Host 'Starting EIF: checking backend release files (dependency runtimes are excluded)...' -ForegroundColor Cyan
if ($env:EIF_VANILLA_MAINTENANCE -eq 'true') { throw 'Close the isolated reset maintenance host before starting normal services. Do not persist EIF_VANILLA_MAINTENANCE in environment files.' }
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
if (Test-Path -LiteralPath (Join-Path $root 'logs/vanilla-reset/active.json')) { throw 'A vanilla reset has an incomplete or unverified outcome. Inspect logs/vanilla-reset and reconcile it in isolated maintenance before starting application services.' }
$resetLockPath = Join-Path $root 'logs/windows-services/vanilla-maintenance.lock'
if (Test-Path -LiteralPath $resetLockPath) {
  try {
    $resetProbe = [IO.File]::Open($resetLockPath, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    $resetProbe.Dispose()
  } catch { throw 'Isolated vanilla-reset maintenance is active. Close its console before starting application services.' }
}
$python = Join-Path $root "backend\.dt_venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "Project Python runtime was not found: $python" }
$codeCheck = Join-Path $root 'backend\eif_platform\release_code_check.py'
if (-not (Test-Path -LiteralPath $codeCheck)) { throw 'Incomplete backend release: release_code_check.py is missing. Deploy matching backend and Windows scripts.' }
$codeResult = & $python -B $codeCheck
if ($LASTEXITCODE -ne 0) { throw "Backend release validation failed: $codeResult" }
$backendFingerprint = ($codeResult | ConvertFrom-Json).backend_fingerprint
if (-not $backendFingerprint) { throw 'Backend release fingerprint is missing; refusing to start services.' }
Write-Host 'Backend release fingerprint verified. Loading deployment configuration...'

. (Join-Path $PSScriptRoot 'runtime-config.ps1')
. (Join-Path $PSScriptRoot 'process-control.ps1')
. (Join-Path $PSScriptRoot 'service-runtimes.ps1')
. (Join-Path $PSScriptRoot 'deployment-process-guards.ps1')
Assert-EifWindowsManagementAccess
Import-EifEnvironment -Root $root -EnvFile $EnvFile
if ($env:EIF_VANILLA_MAINTENANCE -eq 'true') { throw 'EIF_VANILLA_MAINTENANCE is reserved for the isolated maintenance launcher. Remove it from the environment file before normal startup.' }
$configuredAllowedOrigins = [string]$env:ALLOWED_ORIGINS
$corsProbeOrigin = @($configuredAllowedOrigins.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })[0]
if (-not $corsProbeOrigin) { throw 'ALLOWED_ORIGINS must contain at least one browser origin.' }
# Aura exports use USERNAME/PASSWORD while the customer template uses the
# shorter USER/PASS names. Normalize only the child-process environment so
# every Spark launch path receives the same credentials without duplicating
# them in the customer configuration file.
if (-not $env:NEO4J_USER -and $env:NEO4J_USERNAME) { $env:NEO4J_USER = $env:NEO4J_USERNAME }
if (-not $env:NEO4J_PASS -and $env:NEO4J_PASSWORD) { $env:NEO4J_PASS = $env:NEO4J_PASSWORD }
if (-not $PostgresBinDir) { $PostgresBinDir = $env:EIF_POSTGRES_BIN_DIR }
if (-not $PostgresDataDir) { $PostgresDataDir = $env:EIF_POSTGRES_DATA_DIR }
if (-not $BindHost) { $BindHost = if ($env:EIF_SERVICE_HOST) { $env:EIF_SERVICE_HOST } else { "127.0.0.1" } }
$peerHost = Get-EifProbeHost $BindHost
# Local peer URLs keep the control plane usable without duplicating service
# addresses in every developer .env.local. Customer deployments override them
# with private service discovery addresses.
$serviceUrls = @{
  AGENTIC_SERVICE_URL = 8012; ONTOLOGY_SERVICE_URL = 8011; GRAPH_SERVICE_URL = 8013; INGESTION_SERVICE_URL = 8014
  OSLC_SERVICE_URL = 8015; QIF_SERVICE_URL = 8010; DATA_CATALOG_URL = 8016
  DATA_PRODUCT_SERVICE_URL = 8017; CEIM_SERVICE_URL = 8018; DATA_PIPELINE_SERVICE_URL = 8019
}
foreach ($entry in $serviceUrls.GetEnumerator()) {
  if (-not [Environment]::GetEnvironmentVariable($entry.Key, 'Process')) {
    Set-Item -Path ("Env:" + $entry.Key) -Value ("http://${peerHost}:$($entry.Value)/api/v1")
  }
}

# Fail before launching processes when the agentic runtime is incomplete.
Push-Location $root
try {
  # Workers are launched below, after PostgreSQL. Their heartbeats are checked
  # by the agentic /readyz probe after every process has been started.
  Write-Host 'Checking agentic configuration...'
  & $python -m backend.agentic_service.configuration --preflight
  if ($LASTEXITCODE -ne 0) { throw 'Agentic configuration validation failed. Configure the listed settings before starting services.' }
} finally { Pop-Location }


$requestedSparkOptions = Resolve-EifSparkOptions $PSBoundParameters

Write-Host 'Checking embedded semantic foundation and bounded OWL-DL runtime...'
Push-Location $root
try {
  $foundationPython = Get-EifServicePython -Root $root -ServiceId 'ontology'
  & $foundationPython -B -m backend.ontology_service.foundation
  if ($LASTEXITCODE -ne 0) { throw 'Embedded foundation validation failed. Restore matching foundation files and the verified worker before starting services.' }
} finally { Pop-Location }

$manifestPath = Join-Path $root "deploy\infra\deployment\services.json"
if (-not (Test-Path $manifestPath)) { throw "Deployment service manifest was not found: $manifestPath" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json
$manifest = Set-EifLocalServicePorts $manifest (Read-EifEnvironment -Root $root -EnvFile $EnvFile)
$services = @($manifest.services | ForEach-Object { @{ Name=$_.id; Module=$_.module; Port=[int]$_.port } })
$services += @($manifest.workers | ForEach-Object { @{ Name=$_.id; Module=$_.module; Port=$null } })
if ($services.Count -ne 13) { throw "Deployment manifest must define ten HTTP services and three workers." }
foreach ($service in $services) {
  $service.Python = Get-EifServicePython -Root $root -ServiceId $service.Name
  if (-not (Test-Path -LiteralPath $service.Python -PathType Leaf)) { throw "Missing runtime for '$($service.Name)'. Run the installer using the selected EIF_SERVICE_RUNTIME_MODE." }
}

if (-not $SkipPostgres) {
  Write-Host 'Checking the selected PostgreSQL runtime...'
  & (Join-Path $PSScriptRoot 'start-eif-postgres.ps1') -EnvFile $EnvFile -PostgresBinDir $PostgresBinDir -PostgresDataDir $PostgresDataDir
}

# Installation and upgrades apply migrations while services are stopped.
# Ordinary startup only verifies the installed schema and never requires DDL ownership.
Write-Host 'Verifying installed PostgreSQL schema (read-only)...'
& (Join-Path $PSScriptRoot 'initialize-eif-schema.ps1') -EnvFile $EnvFile -CheckOnly

# Reconcile missing profiles and reject configuration conflicts before any API is launched.
if ($env:AUTH_MODE -eq 'token' -and $env:EIF_CREDENTIAL_STORE -eq 'postgres') {
  Write-Host 'Checking registered service credentials...'
  & (Join-Path $PSScriptRoot 'apply-eif-service-credentials.ps1') -EnvFile $EnvFile
}

# Apply CLI overrides after schema initialization reloads the selected file.
$sparkOptions = $requestedSparkOptions
$EnableSpark = $sparkOptions.EnableSpark
$EnableNeo4jSparkConnector = $sparkOptions.EnableNeo4jSparkConnector
$EnablePipelineScheduler = $sparkOptions.EnablePipelineScheduler
$EnablePostgresSparkConnector = $sparkOptions.EnablePostgresSparkConnector
# Python services inherit this: console and log output is UTF-8, not the Windows ANSI code page (1252), so text
# such as an en dash from Windchill is written as UTF-8 rather than as a single 1252 byte.
$env:PYTHONUTF8 = '1'
$env:EIF_SPARK_ENABLED = ([bool]$EnableSpark).ToString().ToLowerInvariant()
$env:EIF_SPARK_NEO4J_ENABLED = ([bool]$EnableNeo4jSparkConnector).ToString().ToLowerInvariant()
$env:EIF_PIPELINE_SCHEDULER_ENABLED = ([bool]$EnablePipelineScheduler).ToString().ToLowerInvariant()
$env:EIF_SPARK_POSTGRES_ENABLED = ([bool]$EnablePostgresSparkConnector).ToString().ToLowerInvariant()
if (-not $env:EIF_PIPELINE_EXECUTION_MODE) { $env:EIF_PIPELINE_EXECUTION_MODE = 'worker' }
if ($env:EIF_PIPELINE_EXECUTION_MODE -notin @('worker','inline')) { throw 'EIF_PIPELINE_EXECUTION_MODE must be worker or inline.' }
# Spark is deliberately opt-in: the data-pipeline API stays healthy without
# allocating a JVM, while this switch lets an operator enable the local Spark
# execution plane for bounded interactive transformations and telemetry.
if ($EnableSpark) {
  $env:EIF_SPARK_ENABLED = 'true'
  Assert-EifSparkRuntime $env:EIF_SPARK_HOME $env:EIF_JAVA_HOME $env:EIF_HADOOP_HOME
  $env:SPARK_HOME = $env:EIF_SPARK_HOME
  $env:JAVA_HOME = $env:EIF_JAVA_HOME
  $env:HADOOP_HOME = $env:EIF_HADOOP_HOME
  $env:hadoop_home = $env:EIF_HADOOP_HOME
  Add-EifRuntimePath -Directory (Join-Path $env:EIF_HADOOP_HOME 'bin')
  $env:PYSPARK_PYTHON = $python
  if ($EnableNeo4jSparkConnector) {
    $env:EIF_SPARK_NEO4J_ENABLED = 'true'
    if (-not $env:EIF_SPARK_NEO4J_PACKAGE) { $env:EIF_SPARK_NEO4J_PACKAGE = 'org.neo4j.connectors:spark:6.0.0-s_2.13' }
    $requiredNeo4jKeys = @('NEO4J_URI')
    if ($env:NEO4J_AUTH_MODE -ne 'none') { $requiredNeo4jKeys += @('NEO4J_USER', 'NEO4J_PASS') }
    foreach ($key in $requiredNeo4jKeys) {
      if (-not [Environment]::GetEnvironmentVariable($key, 'Process')) { throw "$key is required when -EnableNeo4jSparkConnector is used." }
    }
  }
  if ($EnablePostgresSparkConnector) {
    $values = Read-EifEnvironment -Root $root -EnvFile $EnvFile
    Assert-EifSparkPostgresConfiguration -Values $values
  }
}
if ($EnablePipelineScheduler) {
  $env:EIF_PIPELINE_SCHEDULER_ENABLED = 'true'
}


$stateDir = Join-Path $root "logs\windows-services"
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
$startedServices = @()
$configurationFingerprint = Get-EifConfigurationFingerprint -Root $root -EnvFile $EnvFile -Overrides @{
  BindHost=$BindHost; Spark=$EnableSpark; Neo4jSpark=$EnableNeo4jSparkConnector
  PostgresSpark=$EnablePostgresSparkConnector; Scheduler=$EnablePipelineScheduler
}
Write-Host 'Schema and credential checks passed. Checking tracked processes and launching services/workers...' -ForegroundColor Cyan
try {
foreach ($service in $services) {
  $python = $service.Python
  if ($EnableSpark) { $env:PYSPARK_PYTHON = $python; $env:PYSPARK_DRIVER_PYTHON = $python }
  Write-Host ("Checking startup for '{0}'{1}..." -f $service.Name, $(if ($service.Port) { " on port $($service.Port)" } else { ' worker' }))
  $pidFile = Join-Path $stateDir "$($service.Name).pid"
  $fingerprintFile = Join-Path $stateDir "$($service.Name).code.sha256"
  $configurationFile = Join-Path $stateDir "$($service.Name).config.sha256"
  # A PID may be reused after an unplanned shutdown.  Reuse it only when the
  # expected Python executable is still alive *and* the service port is
  # listening; otherwise an old PID can silently prevent recovery.
  $portListening = $false
  if ($service.Port) {
    $portListening = [bool](Get-NetTCPConnection -State Listen -ErrorAction Stop | Where-Object { $_.LocalPort -eq $service.Port } | Select-Object -First 1)
  }
  if (Test-Path $pidFile) {
    $recordedPid = [int](Get-Content $pidFile)
    $existing = Get-Process -Id $recordedPid -ErrorAction SilentlyContinue
    $processDetails = if ($existing) { Get-CimInstance Win32_Process -Filter "ProcessId = $recordedPid" -ErrorAction SilentlyContinue } else { $null }
    $expectedProcess = $existing -and $processDetails -and
      $processDetails.ExecutablePath -eq $python -and
      $processDetails.CommandLine -match [regex]::Escape($service.Module)
    if ($expectedProcess -and ($null -eq $service.Port -or (Test-EifListener $recordedPid $python $service.Module $service.Port $BindHost))) {
      # This process is refused below, so the failure cleanup must stop it as well;
      # otherwise the next attempt meets the same stale process.
      $startedServices += @{ ProcessId = $recordedPid; PidFile = $pidFile; Module = $service.Module; Python = $python }
      if (-not (Test-Path -LiteralPath $fingerprintFile) -or
          (Get-Content -LiteralPath $fingerprintFile -Raw).Trim() -ne $backendFingerprint) {
        throw "Service '$($service.Name)' was launched with older or unverified backend code. Run stop-eif-services.ps1, then start again; deploy the complete matching release first."
      }
      $expectedConfiguration = '{0}:{1}:{2}' -f $configurationFingerprint, $recordedPid, $existing.StartTime.ToUniversalTime().Ticks
      if (-not (Test-Path -LiteralPath $configurationFile) -or
          (Get-Content -LiteralPath $configurationFile -Raw).Trim() -ne $expectedConfiguration) {
        throw "Service '$($service.Name)' has changed or unverified configuration. Stop EIF services and start again to apply the selected environment."
      }
      Write-Host "Reusing tracked process for '$($service.Name)'; readiness validation follows."
      continue
    }
    if ($expectedProcess -and $portListening) { throw "Tracked service '$($service.Name)' does not own the expected listener/binding. Stop it before changing BindHost; PID tracking is retained." }
    if ($expectedProcess -and -not $portListening) { Stop-EifProcessTree $recordedPid $python $service.Module }
    Remove-Item -LiteralPath $pidFile -Force
  }
  # A healthy process may have lost its PID file (for example after a manual
  # recovery); never create a competing listener in that case.
  if ($service.Port -and $portListening) {
    throw "Port $($service.Port) for '$($service.Name)' is already in use by an untracked process; refusing to start a competing service. Stop the owner or remove the stale listener and retry."
  }
  $arguments = if ($service.Port) { "-m backend.eif_platform.windows_runtime uvicorn $($service.Module) --host $BindHost --port $($service.Port) --no-proxy-headers" } else { "-m backend.eif_platform.windows_runtime $($service.Module)" }
  $stdout = Join-Path $stateDir "$($service.Name).out.log"
  $stderr = Join-Path $stateDir "$($service.Name).err.log"
  $bootstrapStdout = Join-Path $stateDir "$($service.Name).bootstrap.out.log"
  $bootstrapStderr = Join-Path $stateDir "$($service.Name).bootstrap.err.log"
  # Start-Process truncates redirected files. Preserve the previous launch's
  # diagnostics before opening them again, including failed startup evidence.
  $priorLogs = @($stdout, $stderr, $bootstrapStdout, $bootstrapStderr) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) -and (Get-Item -LiteralPath $_).Length -gt 0 }
  if ($priorLogs.Count -gt 0) {
    $archiveDir = Join-Path $stateDir ('archive/' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $archiveDir -Force | Out-Null
    foreach ($priorLog in $priorLogs) { Copy-Item -LiteralPath $priorLog -Destination (Join-Path $archiveDir (Split-Path $priorLog -Leaf)) }
  }
  $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $bootstrapStdout -RedirectStandardError $bootstrapStderr -PassThru
  Write-Host "Launched '$($service.Name)' (PID $($process.Id)); readiness validation follows."
  # Roll back only processes launched by this invocation. Existing healthy
  # services are intentionally not part of a failed start attempt.
  $startedServices += @{ ProcessId = $process.Id; PidFile = $pidFile; Module = $service.Module; Python = $python }
  Set-Content -LiteralPath $pidFile -Value $process.Id
  Set-Content -LiteralPath $fingerprintFile -Value $backendFingerprint
  $processConfiguration = '{0}:{1}:{2}' -f $configurationFingerprint, $process.Id, $process.StartTime.ToUniversalTime().Ticks
  Set-Content -LiteralPath $configurationFile -Value $processConfiguration
}

foreach ($service in $services | Where-Object { $_.Port }) {
  $python = $service.Python
  Write-Host "Waiting up to $ServiceStartupTimeoutSeconds seconds for '$($service.Name)' readiness on port $($service.Port)..."
  $deadline = (Get-Date).AddSeconds($ServiceStartupTimeoutSeconds)
  $ready = $false
  $corsMismatch = ''
  $lastProbeFailure = 'No readiness response received.'
  do {
    $servicePidPath = Join-Path $stateDir "$($service.Name).pid"
    $servicePid = [int](Get-Content -LiteralPath $servicePidPath)
    if (-not (Get-Process -Id $servicePid -ErrorAction SilentlyContinue)) {
      throw "EIF service '$($service.Name)' exited before readiness (PID $servicePid). Inspect $stateDir\$($service.Name).err.log and $stateDir\$($service.Name).out.log and $stateDir\$($service.Name).bootstrap.err.log for the startup exception. Increasing the startup timeout will not repair an exited process."
    }
    try {
      # Liveness means a Python process exists; readiness also verifies every
      # configured shared dependency before a service is announced usable.
      # Dependency checks are sequential; five seconds can expire before
      # PostgreSQL and Neo4j finish. Keep each request within the outer budget.
      $readinessBudget = Get-EifReadinessProbeTimeoutSeconds @{'EIF_READINESS_TIMEOUT_SECONDS'=$env:EIF_READINESS_TIMEOUT_SECONDS}
      $probeSeconds = [Math]::Max(1, [Math]::Min($readinessBudget, [int][Math]::Ceiling(($deadline - (Get-Date)).TotalSeconds)))
      $response = Invoke-WebRequest -UseBasicParsing "http://${peerHost}:$($service.Port)/readyz" -Headers @{ Origin = $corsProbeOrigin } -TimeoutSec $probeSeconds -MaximumRedirection 0
      $lastProbeFailure = "Readiness responded HTTP $($response.StatusCode)."
      $listenerVerified = $false
      if ($response.StatusCode -eq 200) {
        $listenerVerified = Test-EifListener $servicePid $python $service.Module $service.Port $BindHost
        if (-not $listenerVerified) {
          $lastProbeFailure = "HTTP 200 readiness response received, but Windows listener ownership/binding could not be verified for tracked PID $servicePid on ${BindHost}:$($service.Port). Check Get-NetTCPConnection output, the process tree and the configured bind address; this is not an initialization timeout."
        }
      }
      $ready = $response.StatusCode -eq 200 -and $listenerVerified
      if ($ready) {
        $actualCorsOrigin = [string]$response.Headers['Access-Control-Allow-Origin']
        if ($actualCorsOrigin -ne $corsProbeOrigin) {
          $corsMismatch = "EIF service '$($service.Name)' is running with stale CORS configuration. Expected Access-Control-Allow-Origin '$corsProbeOrigin' but received '$actualCorsOrigin'. Stop all EIF services, then start them again so .env.local is reloaded."
          $ready = $false
          break
        }
      }
    } catch {
      $lastProbeFailure = $_.Exception.Message
    }
    if (-not $ready) { Start-Sleep -Milliseconds 500 }
  } while (-not $ready -and (Get-Date) -lt $deadline)
  if ($corsMismatch) { throw $corsMismatch }
  if (-not $ready) { throw "EIF service '$($service.Name)' did not become ready within $ServiceStartupTimeoutSeconds seconds. Last probe: $lastProbeFailure Check $stateDir\$($service.Name).err.log and $stateDir\$($service.Name).out.log. Increase the timeout only if the process is still initializing." }
  if ($env:AUTH_MODE -eq 'token') {
    try {
      $access = Invoke-RestMethod -Uri "http://${peerHost}:$($service.Port)/auth/access" -Headers @{ Authorization = "Bearer $($env:GRAPH_READ_TOKEN)" } -TimeoutSec 10
      if ($access.status -ne 'authorized') { throw 'Read access was not authorized.' }
    } catch {
      $probeStatus = 0
      if ($_.Exception.Response -and $_.Exception.Response.StatusCode) { $probeStatus = [int]$_.Exception.Response.StatusCode }
      $probeAction = switch ($probeStatus) {
        401 { 'Credential/session expiry: verify the active central profile before any rotation.' }
        403 { 'Authentication rejected: verify the selected read key and revocation state.' }
        404 { 'The /auth/access route is missing: deploy matching backend service files.' }
        500 { 'Backend execution failed: inspect schema-sets.err.log; do not rotate keys to repair a server exception.' }
        503 { 'Credential authority/dependency unavailable: inspect the service log and PostgreSQL privileges/connectivity.' }
        default { 'Inspect the service log and endpoint response; this failure is not proven to be a key mismatch.' }
      }
      Write-Warning "Read-access probe for '$($service.Name)' failed (HTTP $probeStatus; 0 means no HTTP status). $probeAction Log: $stateDir\$($service.Name).err.log"
      if ($probeStatus -notin @(401,403)) {
        throw "Service '$($service.Name)' read-access verification did not complete (HTTP $probeStatus). $probeAction This is not a confirmed credential rejection. Keep existing credentials; inspect service responsiveness, listener and dependency logs before retrying startup."
      }
      if ($env:EIF_CREDENTIAL_STORE -eq 'postgres') {
        throw "Service '$($service.Name)' rejected the root environment GRAPH_READ_TOKEN or its credential check failed. PostgreSQL stores the authoritative key; restart and schema migration preserve existing profiles. Check expiry/revocation and the selected file. If that file contains the intended replacement keys, deliberately run deploy/infra/windows/apply-eif-service-credentials.ps1 -EnvFile '$EnvFile' -ReplaceExisting, then retry startup. That command rotates all key profiles supplied in the file. Otherwise restore the current central read key in the file. Check service logs for database errors; ensure /auth/access exists in the deployed backend."
      }
      throw "Service '$($service.Name)' does not accept the configured read key. Stop and restart all services after key changes; deploy matching backend modules if /auth/access is missing."
    }
  }

}
# Workers have no readiness port. Require every worker started by this
# invocation to remain alive through the complete HTTP-service readiness pass.
foreach ($worker in $services | Where-Object { $null -eq $_.Port }) {
  $pidFile = Join-Path $stateDir "$($worker.Name).pid"
  if (-not (Test-Path -LiteralPath $pidFile)) { throw "Worker '$($worker.Name)' has no PID file." }
  $workerPid = [int](Get-Content -LiteralPath $pidFile)
  if (-not (Get-Process -Id $workerPid -ErrorAction SilentlyContinue)) {
    throw "EIF worker '$($worker.Name)' exited during startup. Check $stateDir\$($worker.Name).err.log."
  }
}
if ($env:EIF_PIPELINE_EXECUTION_MODE -eq 'worker') {
  $executionDeadline = (Get-Date).AddSeconds(30)
  $executionReady = $false
  # Use the manifest port; a hard-coded 8019 breaks any deployment on other ports.
  $pipelinePort = ($services | Where-Object { $_.Name -eq 'data-pipeline' } | Select-Object -First 1).Port
  if (-not $pipelinePort) { throw 'The service manifest has no data-pipeline port.' }
  do {
    try {
      $execution = Invoke-RestMethod -Uri "http://${peerHost}:${pipelinePort}/api/v1/pipeline/execution-ready" -TimeoutSec 5
      $executionReady = $execution.status -eq 'ready'
    } catch { $executionReady = $false }
    if (-not $executionReady) { Start-Sleep -Milliseconds 500 }
  } while (-not $executionReady -and (Get-Date) -lt $executionDeadline)
  if (-not $executionReady) { throw 'Pipeline API is alive but no current worker heartbeat is available. Check data-pipeline-worker logs and PostgreSQL connectivity.' }
}
} catch {
  Write-Warning 'Startup failed. Stopping services launched by this attempt and removing their PID files; startup logs are retained. Missing listeners after this cleanup do not identify the original readiness failure.'
  $cleanupDeadline = (Get-Date).AddSeconds(60)
  foreach ($startedService in $startedServices) {
    try {
      $process = Get-CimInstance Win32_Process -Filter "ProcessId = $($startedService.ProcessId)" -ErrorAction Stop
      if ($process -and $process.ExecutablePath -eq $startedService.Python -and
          $process.CommandLine -match [regex]::Escape($startedService.Module) -and
          $process.CommandLine -match 'backend\.(eif|depo)_platform\.windows_runtime') {
        Set-Content -LiteralPath (Join-Path $stateDir "stop-$($startedService.ProcessId).request") -Value 'stop' -NoNewline
      }
    } catch { Write-Warning "Graceful stop request failed for $($startedService.Module). Process cleanup follows." }
  }
  foreach ($startedService in @($startedServices | Sort-Object { [int]$_.ProcessId } -Descending)) {
    try { Stop-EifProcessTree $startedService.ProcessId $startedService.Python $startedService.Module $cleanupDeadline }
    catch { Write-Warning "Cleanup failed for $($startedService.Module): $($_.Exception.Message)"; continue }
    if (Test-Path -LiteralPath $startedService.PidFile) {
      Remove-Item -LiteralPath $startedService.PidFile -Force -ErrorAction SilentlyContinue
    }
  }
  throw
}

Write-Host "EIF services are ready on $BindHost. Use deploy/infra/windows/stop-eif-services.ps1 to stop them."

# Optional Windchill change auto-pull (backend/windchill_mcp/poller.py). It runs only when
# WINDCHILL_MCP_ENABLED=true, reads Windchill only, and is not a platform worker: if it stops,
# EIF keeps running and the next start launches it again. Log: logs\windows-services\windchill-poller.err.log
# Before starting it, name the settings it needs: without them the poller exits at once and only its log says why.
# Values are never printed; a template placeholder counts as missing. See docs/installation/CONFIGURATION.md (Windchill: turn it on).
$windchillMissing = @()
if ($env:WINDCHILL_MCP_ENABLED -eq 'true') {
  $windchillUnset = {
    param([string]$Name)
    $value = [string][Environment]::GetEnvironmentVariable($Name)
    return (-not $value.Trim()) -or $value -match 'configure-locally|^<.*>$'
  }
  foreach ($name in @('WINDCHILL_MCP_URL', 'EIF_PLM_SOURCE_ID', 'SPEED_EVENT_TOKEN')) {
    if (& $windchillUnset $name) { $windchillMissing += $name }
  }
  $windchillAuth = ([string]$env:WINDCHILL_MCP_AUTH).Trim().ToLowerInvariant()
  if ($windchillAuth -eq 'mcp-managed') {
    if ($env:WINDCHILL_MCP_AUTH_ACKNOWLEDGED -ne 'true') { $windchillMissing += 'WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true (needed with WINDCHILL_MCP_AUTH=mcp-managed)' }
  } elseif (& $windchillUnset 'WINDCHILL_MCP_SERVICE_TOKEN') {
    $windchillMissing += 'WINDCHILL_MCP_SERVICE_TOKEN (Windows environment variable), or WINDCHILL_MCP_AUTH=mcp-managed with WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true'
  }
  if ($windchillMissing.Count -gt 0) {
    Write-Warning ("Windchill auto-pull is on (WINDCHILL_MCP_ENABLED=true) but was not started. Missing: " + ($windchillMissing -join '; ') + '. See docs/installation/CONFIGURATION.md, section "Windchill: turn it on".')
  } elseif ($env:WINDCHILL_ORCHESTRATOR_ENABLED -ne 'true') {
    Write-Host 'Windchill auto-pull: WINDCHILL_ORCHESTRATOR_ENABLED is not true, so no agent starts on Windchill state changes.' -ForegroundColor Yellow
  }
}
if ($env:WINDCHILL_MCP_ENABLED -eq 'true' -and $windchillMissing.Count -eq 0) {
  $pollerPidFile = Join-Path $stateDir 'windchill-poller.pid'
  $pollerRunning = $false
  if (Test-Path -LiteralPath $pollerPidFile) {
    $pollerId = 0
    if ([int]::TryParse(([string](Get-Content -LiteralPath $pollerPidFile -Raw)).Trim(), [ref]$pollerId)) {
      $pollerProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $pollerId" -ErrorAction SilentlyContinue
      $pollerRunning = [bool]($pollerProcess -and $pollerProcess.CommandLine -match 'backend\.windchill_mcp\.poller')
    }
  }
  if (-not $pollerRunning) {
    $pollerPython = Get-EifServicePython -Root $root -ServiceId 'agentic-workflow-worker'
    $pollerProcess = Start-Process -FilePath $pollerPython -ArgumentList '-m backend.windchill_mcp.poller' -WorkingDirectory $root -WindowStyle Hidden `
      -RedirectStandardOutput (Join-Path $stateDir 'windchill-poller.out.log') -RedirectStandardError (Join-Path $stateDir 'windchill-poller.err.log') -PassThru
    Set-Content -LiteralPath $pollerPidFile -Value $pollerProcess.Id -NoNewline
    Start-Sleep -Seconds 3
    if ($pollerProcess.HasExited) {
      Remove-Item -LiteralPath $pollerPidFile -Force -ErrorAction SilentlyContinue
      Write-Warning "Windchill auto-pull did not start. EIF services are running. Check $stateDir\windchill-poller.err.log (RUNBOOK: Windchill auto-pull)."
    } else {
      Write-Host "Windchill auto-pull started. Log: $stateDir\windchill-poller.err.log" -ForegroundColor Cyan
    }
  } else {
    Write-Host 'Windchill auto-pull is already running.'
  }
}
