# Offline contract check of check-eif-settings.ps1 with made-up settings. Never reads the customer .env.local.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$fixture = Join-Path $root ('.release-test-tmp/settings-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $fixture -Force | Out-Null
$file = Join-Path $fixture '.env.local'
$template = [IO.File]::ReadAllText((Join-Path $root 'config/deployment.env.example'))
$secret = 'fixture-secret-value-0123456789-0123456789'
function Set-Value([string]$Text, [string]$Name, [string]$Value) { [regex]::Replace($Text, "(?m)^(# )?$Name=.*$", "$Name=" + $Value.Replace('$', '$$')) }
function Invoke-Check([string]$Text, [int]$Expected, [string]$Needle) {
  [IO.File]::WriteAllText($file, $Text)
  $output = (& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'check-eif-settings.ps1') -EnvFile $file) -join "`n"
  if ($LASTEXITCODE -ne $Expected) { throw "Expected exit $Expected, got $LASTEXITCODE for '$Needle': $output" }
  if ($Needle -and $output -notlike "*$Needle*") { throw "Missing explanation '$Needle': $output" }
  if ($output -like "*$secret*") { throw 'A value was printed.' }
}
try {
  Invoke-Check $template 1 'MUST FIX  EIF_DATABASE_URL has no value yet'
  $good = [regex]::Replace($template, '(?m)^([A-Z0-9_]*TOKEN|ADMIN_API_KEY)=(<[^>]+>)?\r?$', { param($m) if ($m.Value -match '^(OSLC_REMOTE|DT_AGENT)') { $m.Value } else { $m.Groups[1].Value + '=' + $secret } })
  foreach ($pair in @(@('EIF_DATABASE_URL', "postgresql://eif_app:$secret@db.example:5432/eif?sslmode=require"), @('NEO4J_URI', 'bolt+s://graph.example:7687'), @('NEO4J_PASS', $secret), @('EIF_TENANT_ID', 'acme'), @('EIF_PROJECT_ID', 'bearings'))) { $good = Set-Value $good $pair[0] $pair[1] }
  Invoke-Check $good 0 'the settings are complete'
  Invoke-Check (Set-Value $good 'EIF_FRONTEND_PORT' '3000rr') 1 'EIF_FRONTEND_PORT must be a number'
  Invoke-Check (Set-Value $good 'COMPANION_LLM_ENABLED' 'yes') 1 'COMPANION_LLM_ENABLED must be true or false'
  Invoke-Check (Set-Value $good 'ALLOWED_ORIGINS' 'http://127.0.0.1:3000/') 1 'a slash at the end'
  Invoke-Check (Set-Value $good 'NEO4J_URI' 'bolt://graph.example:7687') 1 'NEO4J_TLS_MODE does not agree'
  Invoke-Check (Set-Value $good 'ONTOLOGY_APPROVAL_TOKEN' '') 1 'restore it from your backup'
  Invoke-Check ($good + "`nEIF_DATABSE_SCHEMA=x`n") 0 'EIF_DATABSE_SCHEMA is not in the settings reference'
  Invoke-Check ($good + "`nUSE_LLM=openai`n") 1 'cannot be read'
  Invoke-Check (Set-Value $good 'WINDCHILL_MCP_ENABLED' 'true') 2 'WINDCHILL_MCP_URL is needed because WINDCHILL_MCP_ENABLED=true'
  Invoke-Check (Set-Value $good 'USE_LLM' 'anthropic') 2 'ANTHROPIC_API_KEY is needed because USE_LLM=anthropic'
  Write-Host 'PASS: missing, misspelled, badly formed and contradictory settings are explained without printing a value.'
} finally { Remove-Item -LiteralPath $fixture -Recurse -Force }
