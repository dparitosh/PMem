<# .SYNOPSIS Creates the two customer-editable EIF configuration files. #>
[CmdletBinding()]
param(
  [ValidateSet('token','entra','disabled')][string]$AuthMode = 'token',
  [string]$GatewayUrl = '',
  [switch]$ConfirmInsecureLocalDemo,
  [switch]$CheckExisting,
  [switch]$UpdateMissing,
  [switch]$Force
)
$ErrorActionPreference = 'Stop'
$EifRoot = Split-Path -Parent $PSScriptRoot  # deploy/ lives under the release root
$root = $EifRoot
$server = Join-Path $root '.env.local'
$browser = Join-Path $root 'frontend\.env.local'
$serverGenerator = Join-Path $root 'deploy\infra\deployment\new-eif-deployment-config.ps1'
$browserTemplate = Join-Path $root 'frontend\.env.example'

if ($UpdateMissing) {
  if ($Force -or $CheckExisting) { throw '-UpdateMissing preserves existing values and cannot be combined with -Force or -CheckExisting.' }
  . (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
  $neo4jAliases = Get-EifNeo4jAliases
  $plans = @()
  foreach ($entry in @(@{ Path=$server; Template=(Join-Path $root 'config/deployment.env.example'); Name='Server' }, @{ Path=$browser; Template=$browserTemplate; Name='Frontend' })) {
    $present = Test-Path -LiteralPath $entry.Path -PathType Leaf
    if (-not $present -and $entry.Name -eq 'Server') { throw "Existing server configuration is required: $($entry.Path). Use deploy/configure-eif.ps1 for a first installation." }
    $existing = if ($present) { Read-EifEnvironment -Root $root -EnvFile $entry.Path } else { @{} }
    if ($entry.Name -eq 'Server') { Resolve-EifNeo4jConfiguration $existing | Out-Null }
    $defaults = Read-EifEnvironment -Root $root -EnvFile $entry.Template
    foreach ($name in @($existing.Keys | Where-Object { $_.StartsWith('VITE_') })) {
      $alias = 'REACT_APP_' + $name.Substring(5)
      if ($existing.ContainsKey($alias) -and $existing[$name] -and $existing[$alias] -and $existing[$name] -ne $existing[$alias]) { throw "Conflicting frontend aliases: $name and $alias. Values are hidden; no configuration files were updated." }
    }
    $additions = @()
    foreach ($line in [System.IO.File]::ReadAllLines($entry.Template)) {
      if ($line -notmatch '^([A-Za-z_][A-Za-z0-9_]*)=(.*)$') { continue }
      $name = $Matches[1]
      $otherAlias = if ($name.StartsWith('REACT_APP_')) { 'VITE_' + $name.Substring(10) } elseif ($name.StartsWith('VITE_')) { 'REACT_APP_' + $name.Substring(5) } else { '' }
      if ($existing.ContainsKey($name) -or ($otherAlias -and $existing.ContainsKey($otherAlias))) { continue }
      if ($neo4jAliases.ContainsKey($name) -and @($neo4jAliases[$name] | Where-Object { $existing[$_] }).Count) { continue }
      if ($name -eq 'OLLAMA_BASE_URL' -and $existing['OLLAMA_API_URL']) { continue }
      $additions += $line
    }
    $plans += @{ Path=$entry.Path; Name=$entry.Name; Original=$(if ($present) { [System.IO.File]::ReadAllText($entry.Path) } else { '' }); Additions=$additions }
  }
  foreach ($plan in $plans) {
    if (-not $plan.Additions.Count) { Write-Host "$($plan.Name): no missing template settings."; continue }
    $content = $plan.Original.TrimEnd("`r", "`n") + "`r`n`r`n# Missing settings appended by deploy/configure-eif.ps1 -UpdateMissing; complete customer placeholders.`r`n" + ($plan.Additions -join "`r`n") + "`r`n"
    $temporary = $plan.Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    try {
      $null = New-Item -ItemType Directory -Force -Path (Split-Path -Parent $plan.Path)
      [System.IO.File]::WriteAllText($temporary, $content, [System.Text.UTF8Encoding]::new($false))
      $null = Read-EifEnvironment -Root $root -EnvFile $temporary
      Move-Item -LiteralPath $temporary -Destination $plan.Path -Force
    } finally {
      if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force }
    }
    Write-Host "$($plan.Name): appended $($plan.Additions.Count) missing settings. Existing values were preserved."
  }
  Write-Host 'No keys were generated, rotated or synchronized. Complete customer placeholders, then run deploy/diagnose-eif.ps1; this update is not runtime certification.'
  return
}

if ($CheckExisting) {
  if ($Force) { throw '-CheckExisting is read-only and cannot be combined with -Force.' }
  . (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
  $neo4jAliases = Get-EifNeo4jAliases
  foreach ($entry in @(@{ Path=$server; Template=(Join-Path $root 'config/deployment.env.example'); Name='Server' }, @{ Path=$browser; Template=$browserTemplate; Name='Frontend' })) {
    $existing = Read-EifEnvironment -Root $root -EnvFile $entry.Path
    if ($entry.Name -eq 'Server') { Resolve-EifNeo4jConfiguration $existing | Out-Null }
    $defaults = Read-EifEnvironment -Root $root -EnvFile $entry.Template
    $missing = @($defaults.Keys | Where-Object {
      $name = $_
      $otherAlias = if ($name.StartsWith('REACT_APP_')) { 'VITE_' + $name.Substring(10) } elseif ($name.StartsWith('VITE_')) { 'REACT_APP_' + $name.Substring(5) } else { '' }
      -not $existing.ContainsKey($name) -and (-not $otherAlias -or -not $existing.ContainsKey($otherAlias)) -and
        -not ($neo4jAliases.ContainsKey($name) -and @($neo4jAliases[$name] | Where-Object { $existing[$_] }).Count) -and
        -not ($name -eq 'OLLAMA_BASE_URL' -and $existing['OLLAMA_API_URL'])
    } | Sort-Object)
    if ($missing.Count) { Write-Warning ('{0} settings absent from the existing file: {1}. Review template defaults and add settings needed for your features; existing values were preserved.' -f $entry.Name, ($missing -join ', ')) }
    else { Write-Host ('{0}: current template settings are represented.' -f $entry.Name) }
    foreach ($name in @($existing.Keys | Where-Object { $_.StartsWith('VITE_') })) {
      $alias = 'REACT_APP_' + $name.Substring(5)
      if ($existing.ContainsKey($alias) -and $existing[$name] -and $existing[$alias] -and $existing[$name] -ne $existing[$alias]) { throw "Conflicting frontend aliases: $name and $alias. Keep one or make values identical. Values are hidden." }
    }
    if ($existing['OLLAMA_API_URL'] -and $existing['OLLAMA_BASE_URL']) { Write-Warning 'Both Ollama URL settings exist. Keep one or ensure they resolve to the same API root.' }
  }
  Write-Host 'Read-only configuration audit completed. No keys were generated, credentials synchronized or files modified. Missing settings require review; this is not runtime certification.'
  return
}

if ((Test-Path -LiteralPath $server) -and -not $Force) { throw "$server already exists. Edit it in place, or use -Force only after preserving customer secrets." }
if ((Test-Path -LiteralPath $browser) -and -not $Force) { throw "$browser already exists. Edit it in place, or use -Force only after preserving it." }
if ($GatewayUrl -and $GatewayUrl -notmatch '^https://') { throw 'GatewayUrl must be empty for direct local services or an https:// customer URL.' }
if ($GatewayUrl -and $AuthMode -eq 'disabled') { throw 'Gateway routing requires authenticated access; disabled authentication is local-demo only.' }
if ($GatewayUrl) {
  . (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
  Resolve-EifRouting @{AUTH_MODE=$AuthMode;EIF_ROUTING_MODE='gateway';EIF_API_GATEWAY_URL=$GatewayUrl} | Out-Null
}

$parameters = @{ OutputPath = '.env.local'; AuthMode = $AuthMode }
if ($Force) { $parameters.Force = $true }
$global:LASTEXITCODE = 0
if ($ConfirmInsecureLocalDemo) { $parameters.ConfirmInsecureLocalDemo = $true }
& $serverGenerator @parameters
if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) { throw "Server configuration generation failed with exit code $LASTEXITCODE." }

if ($GatewayUrl) {
  $serverLines=[IO.File]::ReadAllLines($server)
  for($i=0;$i -lt $serverLines.Length;$i++) {
    if($serverLines[$i] -match '^EIF_ROUTING_MODE='){$serverLines[$i]='EIF_ROUTING_MODE=gateway'}
    if($serverLines[$i] -match '^EIF_API_GATEWAY_URL='){$serverLines[$i]='EIF_API_GATEWAY_URL='+$GatewayUrl.TrimEnd('/')}
  }
  [IO.File]::WriteAllLines($server,$serverLines)
}
Copy-Item -LiteralPath $browserTemplate -Destination $browser -Force
$content = Get-Content -LiteralPath $browser -Raw
$content = [regex]::Replace($content, '(?m)^VITE_API_GATEWAY_URL=.*$', [System.Text.RegularExpressions.MatchEvaluator]{param($match) "VITE_API_GATEWAY_URL=$GatewayUrl"})
Set-Content -LiteralPath $browser -Value $content -NoNewline
Write-Host 'Created exactly two configuration files:' -ForegroundColor Green
Write-Host "  $server"
Write-Host "  $browser"
Write-Host 'Complete the server placeholders; Check-EIF-Settings.cmd explains each one. Then run .\deploy\diagnose-eif.ps1 -Phase Prerequisites.'

Write-Host 'Every setting: docs/installation/SETTINGS_REFERENCE.md. Optional features: docs/installation/CONFIGURATION.md. Gateway provisioning and subscription keys: docs/installation/API_GATEWAY_SETUP.md. Local mode requires neither.'
