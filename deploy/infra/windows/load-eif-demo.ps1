# Loads the EIF demo into a running installation. Safe to run again: each step skips what is already done.
# It does only operator steps. Approvals, release and publication stay with the named owners in Change Control.
#   1. Checks EIF is running and lists any missing Windchill setting (names only, never values).
#   2. Engineering ODS: generates the two demo investigations (INV-2026-031 with its historical 8D case, and the
#      follow-up INV-2026-044), registers them and requests review.
#   3. Shipped ontologies: registers the Decision ontology 1.1 and QIF quality characteristics in the catalog and
#      requests review (once each).
#   4. Registers and approves the Windchill PLM source the poller records under, and names the Windchill ontology
#      settings (refresh from ingested data, merge with the Decision ontology) that are still off.
#   5. Checks that the SysML import and KPI reporting workflows are approved and whether KPI reports exist (read only).
#   6. Prints what owners and the Windchill team still do.
# Runtime state goes to data\demo\engineering-ods (not in git). Tokens come from .env.local and are never printed.
param(
  [string]$EnvFile = '.env.local',
  [switch]$SkipWindchill
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
. (Join-Path $PSScriptRoot 'runtime-config.ps1')
Import-EifEnvironment -Root $root -EnvFile $EnvFile
$python = Join-Path $root 'backend\.dt_venv\Scripts\python.exe'
# The services listen on EIF_SERVICE_HOST (127.0.0.1 when empty) from EIF_LOCAL_SERVICE_BASE_PORT (8010 when empty).
$serviceHost = ([string]$env:EIF_SERVICE_HOST).Trim()
if (-not $serviceHost -or $serviceHost -in @('0.0.0.0','::','*')) { $serviceHost = '127.0.0.1' }
$urlHost = if ($serviceHost.Contains(':') -and -not $serviceHost.StartsWith('[')) { '[' + $serviceHost + ']' } else { $serviceHost }
$basePort = 8010
if ($env:EIF_LOCAL_SERVICE_BASE_PORT) { $basePort = [int]$env:EIF_LOCAL_SERVICE_BASE_PORT }
if (-not (Test-Path -LiteralPath $python)) { throw "EIF is not installed here: $python is missing. Run Install-EIF.cmd first." }
$toolkit = Join-Path $root 'deploy\standalone\engineering_ods'
$todo = New-Object System.Collections.Generic.List[string]

function Write-Step([string]$Text) { Write-Host ''; Write-Host "== $Text" -ForegroundColor Cyan }

function Test-EifPort([int]$Port) {
  $client = New-Object System.Net.Sockets.TcpClient
  try { return $client.ConnectAsync($serviceHost.Trim('[]'), $Port).Wait(2000) -and $client.Connected } catch { return $false } finally { $client.Dispose() }
}

function Invoke-Ods([string]$Config, [string[]]$Arguments) {
  # The toolkit prints JSON on success and one ERROR line (no credentials, no URLs) on failure.
  $output = & $python -B (Join-Path $toolkit 'eif_ods.py') --config $Config @Arguments 2>&1
  $text = ($output | ForEach-Object { [string]$_ }) -join "`n"
  $json = $null
  if ($LASTEXITCODE -eq 0 -or $text.TrimStart().StartsWith('{')) { try { $json = $text | ConvertFrom-Json } catch { $json = $null } }
  return [pscustomobject]@{ Ok = ($LASTEXITCODE -eq 0); Json = $json; Text = $text }
}

# 1. EIF running
Write-Step 'Checking EIF is running'
$ports = [ordered]@{}
foreach ($entry in @(@('ontology / session', 1), @('agentic', 2), @('OSLC change control', 5), @('data pipeline', 9))) {
  $ports["$($entry[0]) ($serviceHost`:$($basePort + $entry[1]))"] = $basePort + $entry[1]
}
$ontologyPort = $basePort + 1; $oslcPort = $basePort + 5; $pipelinePort = $basePort + 9
$down = @($ports.Keys | Where-Object { -not (Test-EifPort $ports[$_]) })
if ($down.Count) { throw ('EIF services not reachable: ' + ($down -join ', ') + '. Start EIF (Start-EIF / manage-eif.ps1 -Action Start), then run this again.') }
Write-Host 'EIF services are up.'
foreach ($token in @('GRAPH_READ_TOKEN', 'ONTOLOGY_APPROVAL_TOKEN')) {
  if (-not ([string][Environment]::GetEnvironmentVariable($token)).Trim()) { throw "$token is not set in $EnvFile. Run Install-EIF.cmd (Setup writes it), then run this again." }
}

# 2. Engineering ODS demo investigations
Write-Step 'Engineering ODS: historical case, decisions and demo investigations'
$demoRoot = Join-Path $root 'data\demo\engineering-ods'
New-Item -ItemType Directory -Force -Path $demoRoot | Out-Null
$datasets = @(
  @{ Name = 'original'; Label = 'INV-2026-031 bearing overheating, with its 2024 historical 8D case'; Config = 'config.example.json' },
  @{ Name = 'followup'; Label = 'INV-2026-044 follow-up, which recalls INV-2026-031'; Config = 'config.2026-12-08.json' }
)
foreach ($dataset in $datasets) {
  Write-Host ''
  Write-Host $dataset.Label -ForegroundColor White
  # A per-installation copy of the shipped config: same data, output kept under data\demo (outside git).
  $source = Get-Content -LiteralPath (Join-Path $toolkit $dataset.Config) -Raw | ConvertFrom-Json
  $source.output = $dataset.Name
  $source.scenario = (Join-Path $toolkit $source.scenario)
  # The shipped config names 127.0.0.1; point it at the address the services listen on.
  $source.ontology_api = "http://${urlHost}:$ontologyPort/api/v1/ontologies"
  $source.oslc_api = "http://${urlHost}:$oslcPort/api/v1/change-control"
  $config = Join-Path $demoRoot ($dataset.Name + '.json')
  $source | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $config -Encoding UTF8
  $output = Join-Path $demoRoot $dataset.Name
  $statePath = Join-Path $output 'load-state.json'

  if (-not (Test-Path -LiteralPath $statePath)) {
    $generated = Invoke-Ods $config @('generate')
    if (-not $generated.Ok) { throw "Generating $($dataset.Name) failed: $($generated.Text)" }
    $registered = Invoke-Ods $config @('register')
    if (-not $registered.Ok) { throw "Registering $($dataset.Name) failed: $($registered.Text)" }
    Write-Host "  Generated and registered ($($registered.Json.ontology_id))."
    $review = Invoke-Ods $config @('lifecycle', '--target', 'in_review', '--reason', 'Demo dataset loaded by Load-EIF-Demo; requesting owner review.')
    if ($review.Ok) { Write-Host '  Review requested.' } else { Write-Warning "  Review request was not accepted: $($review.Text)" }
  } else {
    $registered = Invoke-Ods $config @('register')
    if (-not $registered.Ok) { throw "The saved $($dataset.Name) registration no longer matches this EIF: $($registered.Text) See deploy\standalone\engineering_ods\CUSTOMER_RUNBOOK.md section 7." }
    Write-Host "  Already registered ($($registered.Json.ontology_id))."
  }

  $published = Invoke-Ods $config @('verify')
  if ($published.Json -and $published.Json.verified) {
    Write-Host "  Published and verified: $($published.Json.resources) resources, $($published.Json.relationships) relationships." -ForegroundColor Green
  } else {
    $status = if ($published.Json) { $published.Json.status } else { 'not published' }
    Write-Host "  Not published yet (status: $status)." -ForegroundColor Yellow
    $todo.Add("ODS $($dataset.Name): owners approve, release and publish it, then run Load-EIF-Demo.cmd again to confirm. Commands per step, with config $config :`n      lifecycle --target approved | release | change --action submit | accept | authorize | execute  (CUSTOMER_RUNBOOK.md section 4)")
  }
}

# 3. Ontologies shipped with EIF (Decision ontology, QIF)
Write-Step 'Ontologies shipped with EIF'
$ontologyBase = "http://${urlHost}:$ontologyPort"
$shipped = & $python -B (Join-Path $PSScriptRoot 'demo_shipped_ontologies.py') --base $ontologyBase 2>&1
$shippedText = ($shipped | ForEach-Object { [string]$_ }) -join ' '
try { $shippedJson = $shippedText | ConvertFrom-Json } catch { $shippedJson = $null }
if ($LASTEXITCODE -ne 0 -or -not $shippedJson -or $shippedJson.status -ne 'ok') {
  Write-Warning "  Shipped ontologies could not be registered: $shippedText"
  $todo.Add('Shipped ontologies: fix the error above (ontology service and ONTOLOGY_APPROVAL_TOKEN), then run Load-EIF-Demo.cmd again.')
} else {
  foreach ($item in $shippedJson.ontologies) {
    $verb = if ($item.status -eq 'registered') { 'Registered and sent for review' } else { 'Already in the catalog' }
    Write-Host "  $($item.family): $verb ($($item.ontology_id), $($item.lifecycle))."
    if ($item.lifecycle -ne 'approved') {
      $todo.Add("$($item.family) ($($item.ontology_id)): the ontology owner approves and publishes it on Ontology & Vocabularies > Ontology stack > Open.")
    }
  }
}

# 4. Windchill source
Write-Step 'Windchill'
if ($SkipWindchill) {
  Write-Host 'Skipped (-SkipWindchill).'
} elseif ($env:WINDCHILL_MCP_ENABLED -ne 'true') {
  Write-Host 'WINDCHILL_MCP_ENABLED is not true: the Windchill part of the demo is off.' -ForegroundColor Yellow
  $todo.Add('Windchill: copy the block in docs\installation\CONFIGURATION.md ("Windchill: turn it on") into .env.local, Restart, then run Load-EIF-Demo.cmd again.')
} else {
  $missing = @(Get-EifWindchillMissingSettings)
  if ($missing.Count) {
    Write-Warning ('Windchill settings missing: ' + ($missing -join '; '))
    $todo.Add('Windchill: set the missing settings (CONFIGURATION.md, "Windchill: turn it on"), Restart, then run Load-EIF-Demo.cmd again.')
  }
  $owner = ([string]$env:EIF_PLM_SOURCE_OWNER).Trim()
  if (-not $owner -or -not ([string]$env:SPEED_PATH_APPROVAL_TOKEN).Trim()) {
    $todo.Add('Windchill source: set EIF_PLM_SOURCE_OWNER (identity behind SPEED_EVENT_TOKEN) and SPEED_PATH_APPROVAL_TOKEN in .env.local, then run Load-EIF-Demo.cmd again.')
  } else {
    $sourceId = if (([string]$env:EIF_PLM_SOURCE_ID).Trim()) { $env:EIF_PLM_SOURCE_ID.Trim() } else { 'windchill-prod' }
    Push-Location $root
    try { $setup = & $python -B -m backend.windchill_mcp.setup_source --owner $owner --source-id $sourceId 2>&1 } finally { Pop-Location }
    if ($LASTEXITCODE -eq 0) { Write-Host "  PLM source '$sourceId' is approved and enabled." -ForegroundColor Green }
    else { Write-Warning ('  Windchill source setup failed: ' + (($setup | ForEach-Object { [string]$_ }) -join ' ')); $todo.Add('Windchill source: fix the error above and run Load-EIF-Demo.cmd again.') }
  }
  if ($env:WINDCHILL_ORCHESTRATOR_ENABLED -ne 'true') { $todo.Add('Set WINDCHILL_ORCHESTRATOR_ENABLED=true and Restart, so agents start on Windchill states.') }
  $ontologyOff = @('WINDCHILL_ONTOLOGY_REFRESH_ENABLED', 'WINDCHILL_ONTOLOGY_MERGE_ENABLED' | Where-Object { [Environment]::GetEnvironmentVariable($_) -ne 'true' })
  if ($ontologyOff.Count) {
    $todo.Add('Windchill ontology: set ' + ($ontologyOff -join '=true and ') + '=true in .env.local and Restart. The poller then builds the Windchill ontology from the ingested data (a draft) and prepares its merge with the Decision ontology; owners approve both (CONFIGURATION.md, "Windchill ontology and decision merge").')
  }
  $todo.Add('Windchill team: load deliverables\windchill-bearing-demo (CSV files, see its README), set EIF_SOURCE_ID=CHG-INV-031 on the demo change, then move the CR to AI_PENDING. Start any workflow review only after EIF_STATUS=COMPLETED_IMPACT.')
}

# 5. SysML import and KPI reporting (read only)
Write-Step 'SysML import and KPI reporting'
$pipelineUrl = ([string]$env:DATA_PIPELINE_SERVICE_URL).TrimEnd('/')
if (-not $pipelineUrl) { $pipelineUrl = "http://${urlHost}:$pipelinePort/api/v1" }
$readHeaders = @{ Authorization = "Bearer $($env:GRAPH_READ_TOKEN)" }
if ($env:EIF_APIM_SUBSCRIPTION_KEY) { $readHeaders['Ocp-Apim-Subscription-Key'] = $env:EIF_APIM_SUBSCRIPTION_KEY }
try {
  $ready = @((Invoke-RestMethod -Uri "$pipelineUrl/pipeline/jobs/definitions" -Headers $readHeaders -TimeoutSec 30).definitions |
    Where-Object { $_.lifecycle_state -eq 'approved' -and $_.enabled })
  if (@($ready | Where-Object { $_.job_type -eq 'validate-semantic-batch' -and $_.allowed_standards -contains 'sysml-v1' }).Count) {
    Write-Host '  SysML v1 models can be imported.' -ForegroundColor Green
    $todo.Add('SysML model: Import > Import instance graph, source format "SysML model", then approve it in Change Control (docs\DEMO-USER-GUIDE.md section 1). Skip this if it is already loaded.')
  } else { $todo.Add('SysML import is not approved: run Install / update / repair, or approve the pending workflow in Change Control (INSTALLATION.md section 3.2).') }
  $absent = @('graph-source-snapshot', 'rdf-semantic-materialize', 'semantic-business-mart' | Where-Object { $_ -notin @($ready | ForEach-Object { $_.job_type }) })
  if ($absent.Count) { $todo.Add('KPI reporting workflows not approved: ' + ($absent -join ', ') + '. Run Install / update / repair, or approve them in Change Control (INSTALLATION.md section 3.2).') }
  $reports = @((Invoke-RestMethod -Uri "$pipelineUrl/pipeline/semantic/marts" -Headers $readHeaders -TimeoutSec 30).marts | Where-Object { $_.model_status -eq 'approved' })
  if ($reports.Count) { Write-Host "  KPI reports available: $($reports.Count)." -ForegroundColor Green }
  else { $todo.Add('KPI reports: prepare them once in Data Products > Prepare data (docs\DATA_PRODUCT_INGESTION.md, "Prepare the KPI reports").') }
} catch {
  Write-Warning "  Could not read the workflows: $($_.Exception.Message)"
  $todo.Add('SysML import and KPI reporting could not be checked. Check the data pipeline service, then run Load-EIF-Demo.cmd again.')
}

# 6. What is left
Write-Step 'Still to do'
if ($todo.Count -eq 0) { Write-Host 'Nothing. The demo is loaded.' -ForegroundColor Green }
else { $i = 1; foreach ($item in $todo) { Write-Host ("{0}. {1}" -f $i, $item); $i++ } }
Write-Host ''
Write-Host 'The demo data is authored for demonstration; it is not customer or engineering-approved data.'
exit 0
