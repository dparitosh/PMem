param(
  [string]$EnvFile = '.env.local',
  [ValidateRange(1, 65535)][int]$Port = 3000,
  [string]$BindHost = ''
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$python = Join-Path $root 'backend\.dt_venv\Scripts\python.exe'
$dist = Join-Path $root 'frontend\dist'
$index = Join-Path $dist 'index.html'
$stateDir = Join-Path $root 'logs\windows-services'
$pidFile = Join-Path $stateDir 'frontend.pid'
$stdout = Join-Path $stateDir 'frontend.out.log'
$stderr = Join-Path $stateDir 'frontend.err.log'

if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
  throw "Project Python runtime was not found: $python. Complete the repository-root deploy/install-eif.ps1 first."
}
if (-not (Test-Path -LiteralPath $index -PathType Leaf)) {
  throw "Built frontend was not found: $index. Run deploy/infra/windows/build-eif-frontend.ps1 with the same -EnvFile after dependency installation."
}
. (Join-Path $PSScriptRoot 'runtime-config.ps1')
. (Join-Path $PSScriptRoot 'process-control.ps1')
. (Join-Path $PSScriptRoot 'deployment-process-guards.ps1')
Assert-EifWindowsManagementAccess
$values = Read-EifEnvironment -Root $root -EnvFile $EnvFile
$nodeRuntime = Get-EifNodeRuntime -Root $root -NodeJsDir $values['EIF_NODEJS_DIR']
Write-Host "Frontend prerequisite verified: Node.js $($nodeRuntime.Version)"
if (-not $BindHost) {
  $BindHost = if ($values['EIF_FRONTEND_HOST']) { $values['EIF_FRONTEND_HOST'] } elseif ($values['EIF_SERVICE_HOST']) { $values['EIF_SERVICE_HOST'] } else { '127.0.0.1' }
}
if (-not $PSBoundParameters.ContainsKey('Port') -and $values['EIF_FRONTEND_PORT']) { $Port = [int]$values['EIF_FRONTEND_PORT'] }
if ($Port -lt 1 -or $Port -gt 65535) { throw 'EIF_FRONTEND_PORT must be between 1 and 65535.' }
if ($BindHost -notmatch '^[A-Za-z0-9.:-]+$') { throw 'Invalid frontend bind address.' }
$probeHost = Get-EifProbeHost $BindHost
$frontendModule = 'backend.eif_platform.frontend_server'
$envPath = if ([IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $root $EnvFile }
$authMode = if ($values['EIF_BROWSER_AUTH_MODE']) { $values['EIF_BROWSER_AUTH_MODE'] } else { 'manual' }
if ($authMode -notin @('manual','local')) { throw 'EIF_BROWSER_AUTH_MODE must be manual or local.' }
if ($authMode -eq 'local' -and $BindHost -notin @('127.0.0.1','::1')) { throw 'Local browser authentication requires a loopback frontend bind.' }


$routing = Resolve-EifRouting $values
$browserRouting = @{}
foreach ($key in $routing.Keys) {
  if ($key.StartsWith('VITE_')) { $browserRouting[$key] = $routing[$key] }
}
if ($values['EIF_ROUTING_MODE'] -and (Get-Content -LiteralPath $index -Raw) -notmatch 'eif-runtime-config.js') {
  throw 'This frontend predates runtime routing. Rebuild using deploy/infra/windows/build-eif-frontend.ps1 with the same -EnvFile.'
}
$indexFile = Get-Item -LiteralPath $index
# Configuration, dependency and public asset changes also require a rebuild.
$frontendRoot = Join-Path $root 'frontend'
$buildInputs = @(Get-ChildItem -LiteralPath (Join-Path $frontendRoot 'src') -File -Recurse)
$publicRoot = Join-Path $frontendRoot 'public'
if (Test-Path -LiteralPath $publicRoot -PathType Container) {
  $buildInputs += @(Get-ChildItem -LiteralPath $publicRoot -File -Recurse)
}
$buildInputs += @(Get-ChildItem -LiteralPath $frontendRoot -File | Where-Object {
  $_.Name -like '.env*' -or $_.Name -like 'vite.config.*' -or
  $_.Name -in @('index.html', 'package.json', 'package-lock.json', 'buildReceipt.mjs')
})
# Compare content hashes as deployment copies may preserve timestamps.
$receiptPath = Join-Path $dist 'eif-build-receipt.json'
if (-not (Test-Path -LiteralPath $receiptPath -PathType Leaf)) {
  throw 'Frontend build has no build receipt. Run deploy/infra/windows/build-eif-frontend.ps1 with the same -EnvFile from the current release before starting it.'
}
$receipt = Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json
if ($receipt.version -ne 1 -or -not $receipt.inputs) { throw 'Invalid frontend build receipt; rebuild frontend.' }
$expectedInputs = @{}
foreach ($property in $receipt.inputs.PSObject.Properties) { $expectedInputs[$property.Name] = [string]$property.Value }
if ($expectedInputs.Count -ne $buildInputs.Count) { throw 'Frontend build inputs were added or removed; rebuild frontend.' }
foreach ($inputFile in $buildInputs) {
  $relativeInput = $inputFile.FullName.Substring($frontendRoot.Length + 1).Replace('\', '/')
  if (-not $expectedInputs.ContainsKey($relativeInput) -or
      (Get-FileHash -LiteralPath $inputFile.FullName -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expectedInputs[$relativeInput]) {
    throw "Frontend build does not match input $relativeInput. Rebuild frontend before starting it."
  }
}
function Test-EifLocalBrowserAccess {
  if ($values['EIF_BROWSER_AUTH_MODE'] -ne 'local') { return }
  Push-Location -LiteralPath $root
  try { $check = & $python -m backend.eif_platform.frontend_server $Port --bind $probeHost --directory $dist --env-file $envPath --verify-local-access; $checkExit = $LASTEXITCODE }
  finally { Pop-Location }
  if ($checkExit -ne 0) { throw 'Local browser access verification failed. Check central credential synchronization and the frontend broker configuration.' }
  Write-Host 'Local browser authentication and ontology reads verified.'
}
$indexContent = Get-Content -LiteralPath $index -Raw
$bundleMatch = [regex]::Match($indexContent, '<script[^>]+src="(/?assets/index-[^"]+\.js)"')
if (-not $bundleMatch.Success) { throw "Could not identify the production bundle in $index. Run deploy/infra/windows/build-eif-frontend.ps1 with the same -EnvFile." }
$bundleRelativePath = $bundleMatch.Groups[1].Value.TrimStart('/').Replace('/', [IO.Path]::DirectorySeparatorChar)
$bundlePath = Join-Path $dist $bundleRelativePath
if (-not (Test-Path -LiteralPath $bundlePath -PathType Leaf)) { throw "Frontend bundle referenced by index.html is missing: $bundlePath" }
if ($values['EIF_ROUTING_MODE'] -and (Get-Content -LiteralPath $bundlePath -Raw) -notmatch 'EIF_RUNTIME_CONFIG') {
  throw 'The frontend HTML includes runtime routing but the compiled application does not. Rebuild from the updated frontend source before serving it.'
}
New-Item -ItemType Directory -Path $stateDir -Force | Out-Null
Write-EifBrowserRouting -Root $root -EnvFile $EnvFile

if (Test-Path -LiteralPath $pidFile) {
  $recordedPid = [int](Get-Content -LiteralPath $pidFile)
  $existing = Get-Process -Id $recordedPid -ErrorAction SilentlyContinue
  $details = if ($existing) { Get-CimInstance Win32_Process -Filter "ProcessId = $recordedPid" -ErrorAction SilentlyContinue } else { $null }
  # A launcher started before the platform package rename runs backend.depo_platform.frontend_server.
  $recordedModule = if ($details -and $details.CommandLine -match 'backend\.(eif|depo)_platform\.frontend_server') { "backend.$($matches[1])_platform.frontend_server" } else { 'http.server' }
  if ($details -and $details.ExecutablePath -and $details.ExecutablePath.ToLowerInvariant() -eq $python.ToLowerInvariant() -and
      $details.CommandLine -match '(?:http\.server|backend\.(?:eif|depo)_platform\.frontend_server)' -and $details.CommandLine -match 'frontend[\\/]dist') {
    try {
      $response = Invoke-WebRequest -Uri "http://${probeHost}:$Port/" -UseBasicParsing -TimeoutSec 5
      if ($recordedModule -eq $frontendModule -and $details.CreationDate -and
          (Get-Item -LiteralPath $envPath).LastWriteTimeUtc -le ([datetime]$details.CreationDate).ToUniversalTime() -and
          $details.CommandLine.Contains($envPath) -and $response.StatusCode -eq 200 -and $response.Content -match '<div id="root"' -and
          $response.Content.Contains($bundleMatch.Groups[1].Value) -and
          (Test-EifListener $recordedPid $python $recordedModule $Port $BindHost)) {
        Test-EifLocalBrowserAccess
        Write-Host "EIF frontend is already ready at http://${probeHost}:$Port/ using $($bundleMatch.Groups[1].Value)"
        return
      }
    } catch {}
    Stop-EifProcessTree $recordedPid $python $recordedModule
  }
  Remove-Item -LiteralPath $pidFile -Force
}

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
if ($listener) {
  throw "Port $Port is already in use by process $($listener.OwningProcess). Stop that process or choose -Port <number>."
}

$process = Start-Process -FilePath $python `
  -ArgumentList @('-m', $frontendModule, $Port, '--bind', $BindHost, '--directory', 'frontend\dist', '--env-file', ('"' + $envPath + '"')) `
  -WorkingDirectory $root -WindowStyle Hidden `
  -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
try {
Set-Content -LiteralPath $pidFile -Value $process.Id

$deadline = (Get-Date).AddSeconds(30)
do {
  if (-not (Get-Process -Id $process.Id -ErrorAction SilentlyContinue)) {
    throw "EIF frontend exited during startup. Check $stderr."
  }
  try {
    $response = Invoke-WebRequest -Uri "http://${probeHost}:$Port/" -UseBasicParsing -TimeoutSec 3
    if ($response.StatusCode -eq 200 -and $response.Content -match '<div id="root"' -and
        $response.Content.Contains($bundleMatch.Groups[1].Value) -and
        (Test-EifListener $process.Id $python $frontendModule $Port $BindHost)) {
      Test-EifLocalBrowserAccess
      Write-Host "EIF frontend is ready at http://${probeHost}:$Port/ using $($bundleMatch.Groups[1].Value)"
      return
    }
  } catch {}
  Start-Sleep -Milliseconds 500
} while ((Get-Date) -lt $deadline)

throw "EIF frontend did not become ready within 30 seconds. Check $stderr."

} catch {
  $startupFailure = $_
  try { Stop-EifProcessTree $process.Id $python $frontendModule }
  catch { throw "Frontend startup failed: $($startupFailure.Exception.Message). Cleanup failed: $($_.Exception.Message). PID tracking is retained." }
  Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
  throw $startupFailure
}
