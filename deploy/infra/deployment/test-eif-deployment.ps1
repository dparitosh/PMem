param(
  [string]$EnvFile = ".env.local",
  [string]$ManifestPath = "",
  [ValidateSet("Bootstrap", "Production")][string]$Profile = "Bootstrap",
  [switch]$SkipEndpointChecks
)

function Invoke-EifContractProbe {
  param([string]$Uri, [string]$Origin, [int]$TimeoutSeconds, [string]$ServiceName)
  for ($probeAttempt = 1; $probeAttempt -le 3; $probeAttempt++) {
    try { return Invoke-WebRequest -Uri $Uri -Headers @{ Origin = $Origin } -UseBasicParsing -TimeoutSec $TimeoutSeconds }
    catch {
      $probeFailure = $_
      $httpStatus = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
      if ($probeAttempt -ge 3 -or ($httpStatus -ge 400 -and $httpStatus -lt 500)) {
        throw "$ServiceName did not respond successfully at ${Uri} after $probeAttempt probe(s): $($probeFailure.Exception.Message)"
      }
      Write-Warning "$ServiceName endpoint probe $probeAttempt of 3 failed for $Uri; retrying this read-only startup check."
      Start-Sleep -Milliseconds (500 * $probeAttempt)
    }
  }
}

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
if (-not $ManifestPath) { $ManifestPath = Join-Path $PSScriptRoot "services.json" }
if (-not (Test-Path $ManifestPath)) { throw "Service manifest is missing: $ManifestPath" }
$manifest = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json
if ($manifest.services.Count -ne 10) { throw "Expected 10 HTTP services in the deployment manifest." }
if ($manifest.workers.Count -ne 3) { throw "Expected the data-product outbox, data-pipeline and agentic workflow workers in the deployment manifest." }
$ids = @($manifest.services | ForEach-Object { $_.id })
if (($ids | Sort-Object -Unique).Count -ne $ids.Count) { throw "Service manifest contains duplicate ids." }
if (($manifest.services | ForEach-Object { $_.port } | Sort-Object -Unique).Count -ne $manifest.services.Count) { throw "Service manifest contains duplicate ports." }
if (-not (($ids -contains "ceim") -and ($ids -contains "data-pipeline"))) { throw "Service manifest must include CEIM and Data Pipeline." }

$path = if ([System.IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $root $EnvFile }
if (-not (Test-Path $path)) { throw "Missing environment file: $path" }
. (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
Write-Host "Validating deployment environment file: $path"
$values = Read-EifEnvironment -Root $root -EnvFile $EnvFile
$manifest = Set-EifLocalServicePorts $manifest $values
if ($values.EIF_SERVICE_RUNTIME_MODE -eq 'isolated') {
  foreach ($entry in (@($manifest.services) + @($manifest.workers))) {
    if (-not (Test-Path -LiteralPath (Join-Path $root ("backend/dependency-profiles/{0}.txt" -f $entry.id)) -PathType Leaf)) {
      throw "Missing reviewed dependency profile for '$($entry.id)'. Restore the complete release."
    }
  }
}
$resolvedRouting = Resolve-EifRouting $values
foreach ($key in $resolvedRouting.Keys) { $values[$key] = $resolvedRouting[$key] }
Assert-EifNeo4jConfiguration -Values $values -Production:($Profile -eq 'Production')
if ($values.EIF_POSTGRES_MODE -notin @('external','service','portable')) { throw 'Set EIF_POSTGRES_MODE to external, service or portable.' }
if ($values.EIF_POSTGRES_MODE -eq 'service' -and -not $values.EIF_POSTGRES_SERVICE_NAME) { throw 'Service mode requires EIF_POSTGRES_SERVICE_NAME.' }
if ($values.EIF_POSTGRES_MODE -eq 'portable' -and (-not $values.EIF_POSTGRES_BIN_DIR -or -not $values.EIF_POSTGRES_DATA_DIR)) { throw 'Portable mode requires PostgreSQL binary and initialized data paths.' }
$sparkFlags = @('EIF_SPARK_ENABLED','EIF_SPARK_NEO4J_ENABLED','EIF_SPARK_POSTGRES_ENABLED','EIF_PIPELINE_SCHEDULER_ENABLED')
foreach ($name in $sparkFlags) {
  if ($values[$name] -and $values[$name] -notin @('true','false')) { throw "Invalid boolean setting: $name" }
}
$sparkEnabled = $values.EIF_SPARK_ENABLED -eq 'true'
$neo4jSparkEnabled = $values.EIF_SPARK_NEO4J_ENABLED -eq 'true'
$postgresSparkEnabled = $values.EIF_SPARK_POSTGRES_ENABLED -eq 'true'
$schedulerEnabled = $values.EIF_PIPELINE_SCHEDULER_ENABLED -eq 'true'
if (($neo4jSparkEnabled -or $postgresSparkEnabled) -and -not $sparkEnabled) {
  throw 'Spark connectors require EIF_SPARK_ENABLED=true.'
}
if ($sparkEnabled) {
  Assert-EifSparkRuntime $values.EIF_SPARK_HOME $values.EIF_JAVA_HOME $values.EIF_HADOOP_HOME $values.EIF_SPARK_OUTPUT_ROOT
  if ($postgresSparkEnabled) { Assert-EifSparkPostgresConfiguration -Values $values }
  if ($neo4jSparkEnabled -and (-not $values.EIF_SPARK_NEO4J_PACKAGE -or $values.EIF_SPARK_NEO4J_PACKAGE -match '<.*>')) {
    throw 'EIF_SPARK_NEO4J_PACKAGE is required when the Spark Neo4j connector is enabled.'
  }
}
$required = @("EIF_DATABASE_URL", "EIF_DATABASE_SCHEMA", "AUTH_MODE", "NEO4J_URI", "NEO4J_DATABASE", "ALLOWED_ORIGINS")
$neo4jAuthMode = if ($values.NEO4J_AUTH_MODE) { $values.NEO4J_AUTH_MODE } else { 'token' }
if ($neo4jAuthMode -ne 'none') { $required += @('NEO4J_USER', 'NEO4J_PASS') }
foreach ($name in $required) { if (-not $values[$name] -or $values[$name] -match '<.*>') { throw "Missing customer value for $name in $path. Double-click Check-EIF-Settings.cmd: it explains what to enter." } }
$allowedOrigins = @($values.ALLOWED_ORIGINS.Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ })
if (-not $allowedOrigins.Count) { throw 'ALLOWED_ORIGINS must contain at least one exact HTTP or HTTPS browser origin.' }
foreach ($origin in $allowedOrigins) {
  $parsedOrigin = $null
  if (-not [Uri]::TryCreate($origin, [UriKind]::Absolute, [ref]$parsedOrigin) -or
      $parsedOrigin.Scheme -notin @('http','https') -or
      $parsedOrigin.GetLeftPart([UriPartial]::Authority) -ne $origin) {
    throw "Invalid ALLOWED_ORIGINS entry '$origin'. Use an exact origin such as http://127.0.0.1:3000 with no path or trailing slash."
  }
}
$own = Resolve-EifOwnAddresses $values
foreach ($key in $own.Keys) { $values[$key] = $own[$key] }
Assert-EifOslcConfiguration -Values $values -Required:($Profile -eq 'Production')
if ($Profile -eq "Production") {
  if ($values.EIF_DATABASE_URL -match '^postgres(?:ql)?://postgres(?::|@)') {
    throw 'Production cannot use the PostgreSQL postgres administrator. Configure the application role described in INSTALLATION.md step 1.3 before installation.'
  }
  if ($values.AUTH_MODE -notin @('token', 'entra')) { throw 'Production requires API-key authentication (AUTH_MODE=token) or a configured gateway identity profile.' }
  # Exact HTTP and HTTPS browser origins are supported in every profile.
  # The customer's network and reverse proxy determine frontend transport.
  if ($values.AUTH_MODE -eq 'entra' -and (-not $values.EIF_TRUSTED_GATEWAY_IPS -or $values.EIF_TRUSTED_GATEWAY_IPS -match '<.*>')) { throw "Gateway identity mode requires EIF_TRUSTED_GATEWAY_IPS." }
  if ($values.EIF_PIPELINE_EXECUTION_MODE -ne 'worker') { throw 'Production requires EIF_PIPELINE_EXECUTION_MODE=worker so Spark jobs do not execute inside HTTP requests.' }
  if (-not $values.ARTIFACT_STORAGE -or -not [System.IO.Path]::IsPathRooted($values.ARTIFACT_STORAGE)) { throw 'Production requires an absolute ARTIFACT_STORAGE path accessible to the API and pipeline worker.' }
}
if ($Profile -eq "Bootstrap" -and $values.AUTH_MODE -notin @("token", "entra", "disabled")) { throw "Bootstrap requires AUTH_MODE=token, AUTH_MODE=entra or an explicit loopback-only disabled-auth demo." }
if ($values.AUTH_MODE -eq "disabled") {
  $hostName = if ($values.EIF_SERVICE_HOST) { $values.EIF_SERVICE_HOST } else { "127.0.0.1" }
  if ($Profile -ne "Bootstrap" -or $values.EIF_ALLOW_INSECURE_LOCAL_AUTH -ne "true" -or $hostName -notin @("127.0.0.1", "localhost", "::1")) {
    throw "AUTH_MODE=disabled requires Bootstrap, EIF_ALLOW_INSECURE_LOCAL_AUTH=true and a loopback-only EIF_SERVICE_HOST."
  }
}
if ($values.AUTH_MODE -eq "token") {
  if (-not $values.ONTOLOGY_APPROVAL_TOKEN -or $values.ONTOLOGY_APPROVAL_TOKEN -match '<.*>') { throw 'Missing generated bootstrap token: ONTOLOGY_APPROVAL_TOKEN' }
  $tokenKeys = @("DATA_PRODUCT_APPROVAL_TOKEN", "AGENTIC_APPROVAL_TOKEN", "ARTIFACT_RETENTION_APPROVAL_TOKEN", "DATA_JOB_EXECUTION_TOKEN", "DATA_JOB_APPROVAL_TOKEN", "CEIM_PUBLISH_APPROVAL_TOKEN", "CEIM_RESOLUTION_APPROVAL_TOKEN", "SPEED_PATH_APPROVAL_TOKEN", "SPEED_EVENT_TOKEN", "SPARQL_FEDERATION_APPROVAL_TOKEN", "VOCABULARY_APPROVAL_TOKEN", "GRAPH_READ_TOKEN", "GRAPH_PUBLICATION_TOKEN", "INGESTION_WRITE_TOKEN", "CATALOG_SERVICE_TOKEN")
  if ($values.EIF_CREDENTIAL_STORE -eq 'postgres') { $tokenKeys += 'ADMIN_API_KEY' }
  foreach ($name in ($tokenKeys + 'ONTOLOGY_APPROVAL_TOKEN')) {
    if (-not $values[$name] -or $values[$name] -match '<.*>') { throw "Missing API key: $name" }
    if ($Profile -eq 'Production' -and $values[$name].Length -lt 32) { throw "Production API key must be at least 32 characters: $name" }
  }
}

if (-not $SkipEndpointChecks) {
  $readinessTimeout = Get-EifReadinessProbeTimeoutSeconds $values
  $hostName = if ($values.EIF_SERVICE_HOST) { $values.EIF_SERVICE_HOST } else { "127.0.0.1" }
  if ($hostName -in @('0.0.0.0','::')) { $hostName = '127.0.0.1' }
  if ($hostName.Contains(':') -and -not $hostName.StartsWith('[')) { $hostName = '[' + $hostName + ']' }
  foreach ($service in $manifest.services) {
    $corsChecked = $false
    foreach ($endpoint in $manifest.contract_endpoints) {
      $uri = "http://${hostName}:$($service.port)$endpoint"
      $endpointTimeout = if ($endpoint -eq '/readyz') { $readinessTimeout } else { 10 }
      $response = Invoke-EifContractProbe -Uri $uri -Origin $allowedOrigins[0] -TimeoutSeconds $endpointTimeout -ServiceName $service.id
      if ($response.StatusCode -ne 200) { throw "$($service.id) returned HTTP $($response.StatusCode) for $endpoint" }
      if (-not $corsChecked) {
        $corsOrigin = [string]$response.Headers['Access-Control-Allow-Origin']
        if ($corsOrigin -ne $allowedOrigins[0]) {
          throw "$($service.id) is running without ALLOWED_ORIGINS=$($allowedOrigins[0]). Restart the EIF services after editing .env.local."
        }
        $corsChecked = $true
      }
    }
    # Each browser origin and non-simple authenticated request must work. A
    # successful health GET for the first origin does not validate preflight.
    foreach ($browserOrigin in $allowedOrigins) {
      $preflightUri = "http://${hostName}:$($service.port)/auth/browser-session"
      try {
        $preflight = Invoke-WebRequest -Uri $preflightUri -Method Options -Headers @{
          Origin = $browserOrigin
          'Access-Control-Request-Method' = 'POST'
          'Access-Control-Request-Headers' = 'authorization,content-type,x-api-key,x-request-id'
        } -UseBasicParsing -TimeoutSec 10
      } catch { throw "$($service.id) CORS preflight failed for $browserOrigin. Check the running ALLOWED_ORIGINS and OPTIONS forwarding; no credential was sent." }
      $corsMethods = @(([string]$preflight.Headers['Access-Control-Allow-Methods']).ToUpperInvariant().Split(',') | ForEach-Object { $_.Trim() })
      $corsHeaders = @(([string]$preflight.Headers['Access-Control-Allow-Headers']).ToLowerInvariant().Split(',') | ForEach-Object { $_.Trim() })
      if ([string]$preflight.Headers['Access-Control-Allow-Origin'] -ne $browserOrigin -or $corsMethods -notcontains 'POST' -or
          @('authorization','content-type','x-api-key','x-request-id' | Where-Object { $corsHeaders -notcontains $_ }).Count -gt 0) {
        throw "$($service.id) CORS preflight contract is incomplete for $browserOrigin. Restart after configuration changes and verify proxy header forwarding."
      }
    }
    if ($values.AUTH_MODE -eq 'token') {
      try {
        $access = Invoke-RestMethod -Uri "http://${hostName}:$($service.port)/auth/access" -Headers @{ Authorization = "Bearer $($values.GRAPH_READ_TOKEN)" } -TimeoutSec 10
        if ($access.status -ne 'authorized') { throw 'Access was not authorized.' }
      } catch { throw "$($service.id) rejected the configured read key. Restart services after key changes and verify matching release versions." }
    }
    if ($service.id -eq 'data-pipeline' -and $values.EIF_PIPELINE_EXECUTION_MODE -eq 'worker') {
      try {
        $execution = Invoke-RestMethod -Uri "http://${hostName}:$($service.port)/api/v1/pipeline/execution-ready" -TimeoutSec 10
        if ($execution.status -ne 'ready') { throw 'No current worker heartbeat.' }
      } catch { throw 'Pipeline execution is unavailable although the HTTP API may be alive; check durable worker heartbeat and logs.' }
    }
    $openapi = Invoke-RestMethod -Uri "http://${hostName}:$($service.port)/openapi.json" -TimeoutSec 10
    if ($openapi.openapi -ne "3.0.3") { throw "$($service.id) is not publishing OpenAPI 3.0.3." }
    $contractPython = Join-Path $root 'backend\.dt_venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $contractPython -PathType Leaf)) { throw 'Backend runtime is required to validate generated OpenAPI contracts.' }
    Push-Location $root
    try {
      $openapi | ConvertTo-Json -Depth 100 -Compress | & $contractPython -m backend.eif_platform.openapi_contract
      if ($LASTEXITCODE -ne 0) { throw "$($service.id) has an incompatible OpenAPI schema or duplicate operation IDs." }
    } finally { Pop-Location }
    $odata = Invoke-RestMethod -Uri "http://${hostName}:$($service.port)/odata/ServiceCapabilities?`$count=true" -TimeoutSec 10
    $capabilityIds = @($odata.value | ForEach-Object { $_.Id })
    if (($capabilityIds | Sort-Object -Unique).Count -ne $capabilityIds.Count) { throw "$($service.id) has duplicate OData capability identities." }
  }
}
Write-Host "EIF deployment validation passed for $Profile using manifest $ManifestPath."
