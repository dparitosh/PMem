<# .SYNOPSIS Explains what is missing or wrong in .env.local: which setting, what it is for and what to enter.
   Read only and offline: no connection is made, nothing is changed and no value is printed.
   Exit code 1: a setting must be corrected before installation. 2: only an optional feature is incomplete. #>
[CmdletBinding()]
param([string]$EnvFile = '.env.local')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
. (Join-Path $PSScriptRoot 'runtime-config.ps1')
$path = if ([IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $root $EnvFile }
$reference = 'docs\installation\SETTINGS_REFERENCE.md'

# The catalogue that also produces the template and the reference.
$catalog = @{}; $features = @(); $title = ''
foreach ($line in [IO.File]::ReadAllLines((Join-Path $root 'config/settings-catalog.txt'))) {
  if (-not $line.Trim() -or $line.StartsWith(';')) { continue }
  if ($line -match '^\[\w+\]\s*(.+)$') { $title = $Matches[1]; $features += @{Title=$title; On=''; Needs=@()}; continue }
  if ($line -match '^on: ([A-Z0-9_]+)=(.+)$') { $features[-1].On = $Matches[1]; $features[-1].Value = $Matches[2].Trim(); continue }
  if ($line -match '^needs: (.+)$') { $features[-1].Needs = $Matches[1].Trim() -split '\s+'; continue }
  if ($line -match '^intro: ') { continue }
  $part = $line -split ' \| ', 5
  $catalog[$part[0].TrimStart('#').Trim()] = @{Default=$(if ($part[1] -eq '-') { '' } else { $part[1] }); Action=$part[2]; What=$part[3]; Enter=$part[4]; Section=$title}
}

$problems = New-Object System.Collections.Generic.List[object]
$notes = New-Object System.Collections.Generic.List[string]
function Add-Problem([string]$Name, [string]$Reason, [switch]$Feature) {
  if (-not @($problems | Where-Object { $_.Name -eq $Name }).Count) { $problems.Add([pscustomobject]@{Name=$Name; Reason=$Reason; Feature=[bool]$Feature}) }
}
function Test-Unset([string]$Value) { return (-not $Value) -or (-not $Value.Trim()) -or $Value -match '<[^<>]+>|configure-locally' }

Write-Host "Checking $path"
if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
  Write-Host 'There is no .env.local yet. Run Install-EIF.cmd: Setup asks for the values and creates it.' -ForegroundColor Yellow
  exit 1
}
try { $values = Read-EifEnvironment -Root $root -EnvFile $path }
catch { Write-Host "MUST FIX  The file cannot be read: $($_.Exception.Message)" -ForegroundColor Red; exit 1 }
try { Resolve-EifNeo4jConfiguration $values | Out-Null } catch { Add-Problem 'NEO4J_URI' $_.Exception.Message }
$get = { param([string]$Name) $v = [string]$values[$Name]; if (-not $v) { $v = [string][Environment]::GetEnvironmentVariable($Name) }; $v }

# 1. Values that have no usable default, and the keys Setup creates.
$memory = (& $get 'AGENT_MEMORY_ENABLED') -eq 'true'
$authMode = if ($values['AUTH_MODE']) { [string]$values['AUTH_MODE'] } else { 'token' }   # the services use token when it is absent
foreach ($name in $catalog.Keys) {
  $item = $catalog[$name]
  if ($item.Action -eq 'enter') {
    if ($name -in @('NEO4J_USER','NEO4J_PASS') -and $values['NEO4J_AUTH_MODE'] -eq 'none') { continue }
    if ($name -eq 'AGENT_MEMORY_SCOPE' -and -not $memory) { continue }
    if (Test-Unset ([string]$values[$name])) { Add-Problem $name 'has no value yet' }
  } elseif ($item.Action -eq 'auto' -and $authMode -eq 'token' -and (Test-Unset ([string]$values[$name]))) {
    # Added by a later release: services that need it use another key until it exists.
    if ($name -eq 'CHANGE_CONTROL_READ_TOKEN') { $notes.Add("$name is absent: created by a new installation; optional for an existing one.") }
    elseif ($name -eq 'ADMIN_API_KEY') { Add-Problem $name 'is missing. Restore it from your backup of .env.local. Without a backup, Install-EIF.cmd offers to create a new one, or run deploy\infra\deployment\set-eif-admin-key.ps1' }
    else { Add-Problem $name 'is missing. Setup creates it; restore it from your backup of .env.local' }
  }
}
$budget = 0
if ((-not $values['USE_LLM'] -or $values['USE_LLM'] -eq 'ollama') -and [int]::TryParse([string]$values['AGENTIC_MODEL_CONTEXT_TOKENS'], [ref]$budget) -and $budget -lt 32768) {
  $notes.Add("AGENTIC_MODEL_CONTEXT_TOKENS is below 32768: EIF then refuses ordinary questions. Set it to 32768; OLLAMA_NUM_CTX sets the window of the model.")
}
# 2. A feature that is on needs its other settings.
foreach ($feature in $features | Where-Object { $_.On }) {
  if ((& $get $feature.On) -ne $feature.Value) { $notes.Add("Off: $($feature.Title -replace '^\d+\. (Optional: )?','') ($($feature.On))"); continue }
  foreach ($name in $feature.Needs) { if (Test-Unset (& $get $name)) { Add-Problem $name "is needed because $($feature.On)=$($feature.Value)" -Feature } }
}
if ((& $get 'WINDCHILL_MCP_ENABLED') -eq 'true') {
  if ((& $get 'WINDCHILL_MCP_AUTH') -eq 'mcp-managed') {
    if ((& $get 'WINDCHILL_MCP_AUTH_ACKNOWLEDGED') -ne 'true') { Add-Problem 'WINDCHILL_MCP_AUTH_ACKNOWLEDGED' 'must be true with WINDCHILL_MCP_AUTH=mcp-managed' -Feature }
  } elseif (Test-Unset (& $get 'WINDCHILL_MCP_SERVICE_TOKEN')) { Add-Problem 'WINDCHILL_MCP_SERVICE_TOKEN' 'is needed with WINDCHILL_MCP_AUTH=service-token' -Feature }
}
$providers = @{openai=@('OPENAI_API_KEY','OPENAI_MODEL'); mistral=@('MISTRAL_API_KEY','MISTRAL_MODEL'); anthropic=@('ANTHROPIC_API_KEY','ANTHROPIC_MODEL'); aoi=@('AOI_BASE_URL','AOI_GATEWAY_TOKEN')}
foreach ($selector in @('USE_LLM','CI_LLM_PROVIDER','COMPANION_LLM_PROVIDER','COEM_LLM_PROVIDER')) {
  $provider = ([string]$values[$selector]).ToLowerInvariant()
  if ($provider -and $provider -notin @('ollama','openai','mistral','anthropic','aoi','azure')) { Add-Problem $selector 'is not a known provider' }
  if ($providers.ContainsKey($provider)) { foreach ($name in $providers[$provider]) { if (Test-Unset (& $get $name)) { Add-Problem $name "is needed because $selector=$provider" -Feature } } }
}
foreach ($pair in @(@('OSLC_REMOTE_ENABLED','OSLC_REMOTE_BASE_URL'), @('DT_AGENT_ENABLED','DT_AGENT_GATEWAY_URL'), @('DT_AGENT_ENABLED','DT_AGENT_GATEWAY_TOKEN'), @('OSLC_PROVIDER_APPROVALS_ENABLED','OSLC_APPROVAL_PROVIDER_ID'))) {
  if ($values[$pair[0]] -eq 'true' -and (Test-Unset ([string]$values[$pair[1]]))) { Add-Problem $pair[1] "is needed because $($pair[0])=true" -Feature }
}
# 3. The form of a value. A placeholder in an unused setting does no harm and is not reported.
foreach ($name in $values.Keys) {
  $value = ([string]$values[$name]).Trim()
  if (Test-Unset $value) { continue }
  if (-not $catalog.ContainsKey($name)) {
    if ($name -notmatch '_ACTOR$|_EXPIRES_AT$|^EIF_GATEWAY_|^EIF_REST_SECRET_|_SERVICE_URL$|^EIF_SPARK_|^(DATA_CATALOG_URL|SEMANTIC_REGISTRY_URL|EIF_JAVA_HOME|EIF_HADOOP_HOME|NEO4J_URL|NEO4J_USERNAME|NEO4J_PASSWORD)$|^(VITE|REACT_APP|AZURE_OPENAI|UNSTRUCTURED)_') {
      $notes.Add("$name is not in the settings reference. Check the spelling, or ignore this if support asked for it.")
    }
    continue
  }
  $default = $catalog[$name].Default
  if ($default -in @('true','false') -and $value.ToLowerInvariant() -notin @('true','false')) { Add-Problem $name 'must be true or false' }
  elseif ($default -match '^\d+$' -and $value -notmatch '^\d+(\.\d+)?$' -and $name -ne 'AGENT_PROMPT_VERSION') { Add-Problem $name 'must be a number' }
  elseif ($name -match '_URL$' -and $name -ne 'EIF_DATABASE_URL' -and $value -notmatch '^https?://[^/\s]+') { Add-Problem $name 'must start with http:// or https://' }
}
# 4. Values that must agree with each other.
$port = if ($values['EIF_FRONTEND_PORT']) { [string]$values['EIF_FRONTEND_PORT'] } else { '3000' }
foreach ($origin in ([string]$values['ALLOWED_ORIGINS']).Split(',') | ForEach-Object { $_.Trim() } | Where-Object { $_ }) {
  if ($origin -notmatch '^https?://[^/\s*]+$') { Add-Problem 'ALLOWED_ORIGINS' 'contains an address with a path, a slash at the end or *' }
}
if ($values['EIF_ROUTING_MODE'] -ne 'gateway' -and [string]$values['ALLOWED_ORIGINS'] -notmatch ":$port(,|\s|$)") { $notes.Add("ALLOWED_ORIGINS has no address with port $port (EIF_FRONTEND_PORT). Right only when people open EIF through another address.") }
$secureGraph = [string]$values['NEO4J_URI'] -match '^(bolt|neo4j)\+s'
if ($values['NEO4J_URI'] -and $values['NEO4J_TLS_MODE'] -and $secureGraph -ne ($values['NEO4J_TLS_MODE'] -eq 'required')) { Add-Problem 'NEO4J_TLS_MODE' 'does not agree with NEO4J_URI' }
if ([string]$values['EIF_DATABASE_URL'] -match '^postgres(?:ql)?://postgres(?::|@)') { Add-Problem 'EIF_DATABASE_URL' 'uses the postgres administrator; use the application role' }
if ($values['ARTIFACT_STORAGE'] -and -not [IO.Path]::IsPathRooted([string]$values['ARTIFACT_STORAGE'])) { Add-Problem 'ARTIFACT_STORAGE' 'must be a full path' }
if ($values['AUTH_MODE'] -eq 'entra' -and (Test-Unset ([string]$values['EIF_TRUSTED_GATEWAY_IPS']))) { Add-Problem 'EIF_TRUSTED_GATEWAY_IPS' 'is needed because AUTH_MODE=entra' }

# 5. Addresses that cannot work together. The messages name settings, never their values.
$loopback = @('127.0.0.1','localhost','::1','[::1]')
$hostOf = { param([string]$Url) $uri = $null; if ([Uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri)) { $uri.Host } else { '' } }
$serviceHost = [string](& $get 'EIF_SERVICE_HOST')
$networkOnly = $serviceHost -and $serviceHost -notin ($loopback + @('0.0.0.0','::'))   # then 127.0.0.1 does not answer
if ((& $get 'WINDCHILL_MCP_ENABLED') -eq 'true') {
  $plainAllowed = (& $get 'ALLOW_INSECURE_INTERNAL_HTTP') -eq 'true'
  foreach ($name in @('EIF_PLM_DATA_BASE','EIF_AGENTIC_BASE','EIF_OSLC_BASE','WINDCHILL_MCP_URL')) {
    $address = [string](& $get $name)
    if (-not $address) { continue }
    $isLocal = (& $hostOf $address) -in $loopback
    $isOwn = $serviceHost -and (& $hostOf $address) -eq $serviceHost.Trim('[]') -and $name -ne 'WINDCHILL_MCP_URL'
    if ($isLocal -and $networkOnly -and $name -ne 'WINDCHILL_MCP_URL') {
      Add-Problem $name 'points to this computer itself (127.0.0.1), but the services listen only on the address in EIF_SERVICE_HOST' -Feature
    } elseif ($address -like 'http://*' -and -not $isLocal -and -not $isOwn -and -not $plainAllowed -and $name -ne 'EIF_OSLC_BASE') {
      Add-Problem $name 'uses http on a network address, and the Windchill reader refuses to start. For an EIF service on a private address keep http and set ALLOW_INSECURE_INTERNAL_HTTP=true; for any other address use https' -Feature
    }
  }
  foreach ($name in @('WINDCHILL_AUTO_APPROVE','WINDCHILL_ESCAPE_WRITE_ENABLED')) {
    if ((& $get $name) -eq 'true') { $notes.Add("$name=true: $($catalog[$name].What) Keep it only if the Windchill owner agreed.") }
  }
}
$frontendHost = if ($values['EIF_FRONTEND_HOST']) { [string]$values['EIF_FRONTEND_HOST'] } elseif ($serviceHost) { $serviceHost } else { '127.0.0.1' }
if ($values['EIF_BROWSER_AUTH_MODE'] -eq 'local' -and $frontendHost -notin @('127.0.0.1','::1')) { Add-Problem 'EIF_BROWSER_AUTH_MODE' 'is local, but the web page listens on a network address. Use manual' }
if ($networkOnly -and (& $hostOf ([string]$values['OSLC_BASE_URL'])) -in $loopback) { $notes.Add('OSLC_BASE_URL points to 127.0.0.1, but the services listen only on EIF_SERVICE_HOST. Other tools cannot open EIF links. Links already published keep the old address.') }
if ($values['EIF_ROUTING_MODE'] -ne 'gateway') {
  $browserHost = if ($values['EIF_LOCAL_SERVICE_HOST']) { [string]$values['EIF_LOCAL_SERVICE_HOST'] } elseif ($networkOnly) { $serviceHost } else { '127.0.0.1' }
  $known = $loopback + @($browserHost, $frontendHost)
  $outside = @(([string]$values['ALLOWED_ORIGINS']).Split(',') | ForEach-Object { & $hostOf $_.Trim() } | Where-Object { $_ -and $_ -notin $known })
  if ($outside.Count) { $notes.Add("ALLOWED_ORIGINS has $($outside.Count) address(es) on another host than EIF_LOCAL_SERVICE_HOST. People there see data only if their computer also reaches that host on ports 8010 to 8019; otherwise use a gateway (EIF_ROUTING_MODE=gateway).") }
}
if (([string]$values['USE_LLM']).ToLowerInvariant() -eq 'ollama') {
  $roots = @('OLLAMA_API_URL','OLLAMA_BASE_URL') | ForEach-Object { ([string]$values[$_]).Trim().TrimEnd('/') -replace '/api(/(chat|generate|embed|embeddings|tags))?$','' } | Where-Object { $_ } | Select-Object -Unique
  if (@($roots).Count -gt 1) { Add-Problem 'OLLAMA_API_URL' 'and OLLAMA_BASE_URL name different servers. Keep one of them' -Feature }
  $plain = @('OLLAMA_API_URL','OLLAMA_BASE_URL','OLLAMA_CHAT_API_URL' | Where-Object { [string]$values[$_] -like 'http://*' -and (& $hostOf ([string]$values[$_])) -notin $loopback })
  if ($plain.Count -and -not (Test-Unset (& $get 'OLLAMA_API_KEY'))) { $notes.Add("OLLAMA_API_KEY travels without encryption because these addresses start with http://: $($plain -join ', '). Use https if the gateway offers it.") }
}

foreach ($problem in $problems | Sort-Object Feature, Name) {
  $item = $catalog[$problem.Name]
  if ($problem.Feature) { Write-Host "`nFEATURE   $($problem.Name) $($problem.Reason)." -ForegroundColor Yellow }
  else { Write-Host "`nMUST FIX  $($problem.Name) $($problem.Reason)." -ForegroundColor Red }
  Write-Host "  What it is for: $($item.What)"
  Write-Host "  What to enter:  $($item.Enter)"
}
if ($notes.Count) { Write-Host "`nFor information:" -ForegroundColor Cyan; foreach ($note in $notes | Sort-Object) { Write-Host "  $note" } }
Write-Host ''
$blocking = @($problems | Where-Object { -not $_.Feature }).Count
if ($blocking) {
  Write-Host "RESULT: $blocking setting(s) to correct in .env.local. Every setting is explained in $reference." -ForegroundColor Red
  exit 1
}
if ($problems.Count) {
  Write-Host "RESULT: EIF can run. Complete the FEATURE settings above before you use that feature. Reference: $reference" -ForegroundColor Yellow
  exit 2
}
Write-Host "RESULT: the settings are complete. Connections are tested by Install-EIF.cmd. Reference: $reference" -ForegroundColor Green
exit 0
