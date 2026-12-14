<# .SYNOPSIS Guided workstation setup; reuse this launcher to resume installation. #>
[CmdletBinding()]
param([string]$Python='py', [switch]$ForceReinstall, [ValidateSet('Menu','Setup','Start','Stop','Restart')][string]$Action='Menu', [ValidateSet('Synchronize','Validate')][string]$CredentialPolicy='Synchronize')
$ErrorActionPreference='Stop'
Write-Host 'API gateway: optional. The default local routing (EIF_ROUTING_MODE=local) needs no gateway URL or subscription key. Only for remote access through Azure APIM, see docs/installation/API_GATEWAY_SETUP.md.'
# Direct PowerShell invocation must protect nested release helpers too.
# This changes only this process; enforced organization policy remains authoritative.
if ((Get-ExecutionPolicy) -ne 'Bypass') {
  try { Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force -ErrorAction Stop }
  catch { throw 'PowerShell policy blocked setup. Run Setup-EIF.cmd from the release root. If organization Group Policy enforces signing, use an approved signed release or contact your administrator; machine policy was not changed.' }
  if ((Get-ExecutionPolicy) -ne 'Bypass') {
    throw 'Process execution-policy bypass is overridden by organization policy. Use an approved signed release; machine policy was not changed.'
  }
}

$root=(Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
. (Join-Path $PSScriptRoot 'native-install-command.ps1')
Invoke-EifLoggedAction -Root $root -Name ('setup-'+$Action) -Action {
Set-Location -LiteralPath $root
if($Action -eq 'Menu') {
  Write-Host '1. Install / update / repair'
  Write-Host '2. Start EIF'
  Write-Host '3. Stop EIF'
  Write-Host '4. Restart EIF'
  Write-Host '5. Check settings (.env.local)'
  Write-Host '0. Exit'
  switch(Read-Host 'Choose an action') {
    '1' {$Action='Setup'}
    '2' {$Action='Start'}
    '3' {$Action='Stop'}
    '4' {$Action='Restart'}
    '5' {& (Join-Path $PSScriptRoot 'check-eif-settings.ps1'); return}
    '0' {return}
    default {throw 'Choose 0, 1, 2, 3, 4 or 5.'}
  }
}
if($Action -ne 'Setup') {
  & (Join-Path $root 'deploy/manage-eif.ps1') -Action $Action
  return
}
. (Join-Path $PSScriptRoot 'runtime-config.ps1')
function Invoke-EifSetupPreflight([string]$Root, [string]$EnvPath, [string]$Python) {
  function Invoke-SetupCheck([string]$Path, [hashtable]$Arguments) {
    $global:LASTEXITCODE=0
    & (Join-Path $Root $Path) @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Setup preflight failed: $Path (exit $LASTEXITCODE). Application processes were not stopped." }
  }
  $installedPython = Join-Path $Root 'backend/.dt_venv/Scripts/python.exe'
  $mode = 'new'
  if (Test-Path -LiteralPath $installedPython -PathType Leaf) {
    Push-Location $Root
    try {
      $hasDriver = & $installedPython -c "from importlib.util import find_spec; print('yes' if find_spec('psycopg') else 'no')"
      if ($LASTEXITCODE -ne 0) { throw 'Unable to check the installed Python runtime before setup.' }
      if ($hasDriver -eq 'yes') {
        Import-EifEnvironment -Root $Root -EnvFile $EnvPath
        # Capture stderr so the operator sees the real cause (for example a
        # missing role or a pg_hba.conf rejection), not only "Traceback".
        $previousPreference = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { $output = @(& $installedPython -m backend.eif_platform.ontology_upgrade --root $Root --detect 2>&1) }
        finally { $ErrorActionPreference = $previousPreference }
        $result = @($output | Where-Object { $_ -isnot [Management.Automation.ErrorRecord] })
        if ($LASTEXITCODE -ne 0) {
          $cause = @($output | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) | Select-Object -Last 1
          $cause = $cause -replace '(postgres(?:ql)?://[^:/@\s]+:)[^@\s]*@', '$1****@'
          throw "Database deployment detection failed: $cause. Check that the PostgreSQL role, database and schema exist, that pg_hba.conf allows this server, and the password and sslmode in EIF_DATABASE_URL (INSTALLATION.md step 1.3). No application processes were stopped."
        }
        $mode = ($result | ConvertFrom-Json).mode
        if ($mode -notin @('new','existing')) { throw 'Invalid deployment detection response.' }
      }
    } finally { Pop-Location }
  }
  if ($mode -eq 'existing') {
    # Reuse the same read-only upgrade checks as the advanced customer path.
    Invoke-SetupCheck 'deploy/infra/windows/update-eif-windows.ps1' @{EnvFile=$EnvPath; Python=$Python; PreflightOnly=$true; InstallDependencies=$true}
  } else {
    Invoke-SetupCheck 'deploy/infra/deployment/test-installation-package.ps1' @{}
    Invoke-SetupCheck 'deploy/infra/deployment/test-eif-deployment.ps1' @{EnvFile=$EnvPath; Profile='Production'; SkipEndpointChecks=$true}
    Invoke-SetupCheck 'deploy/infra/deployment/test-eif-frontend-config.ps1' @{RootEnvFile=$EnvPath}
    Invoke-SetupCheck 'deploy/infra/windows/install-eif.ps1' @{EnvFile=$EnvPath; Python=$Python; CheckPrerequisites=$true}
  }
  $configuration=Read-EifEnvironment -Root $Root -EnvFile $EnvPath
  $storage=$configuration['ARTIFACT_STORAGE']
  if (-not $storage -or -not [IO.Path]::IsPathRooted($storage)) { throw 'ARTIFACT_STORAGE must be an absolute durable directory. Application processes were not stopped.' }
  New-Item -ItemType Directory -Path $storage -Force | Out-Null
  $probe=Join-Path $storage ('.eif-write-probe-'+[guid]::NewGuid().ToString('N'))
  try { [IO.File]::WriteAllText($probe,'Setup storage probe') }
  finally { if(Test-Path -LiteralPath $probe){Remove-Item -LiteralPath $probe -Force} }
}
function Read-SetupValue([string]$Label,[string]$Default) {
  $value=Read-Host "$Label [$Default]"
  if ([string]::IsNullOrWhiteSpace($value)) { return $Default }
  if ($value -match '[\r\n]') { throw 'Connection values must be one line.' }
  return $value
}
function Read-SetupSecret([string]$Label) {
  $secret=Read-Host $Label -AsSecureString
  $pointer=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secret)
  try { return [Runtime.InteropServices.Marshal]::PtrToStringBSTR($pointer) }
  finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($pointer) }
}
function Read-SetupModelSettings {
  Write-Host '  1  Ollama, your own server (works without internet)'
  Write-Host '  2  OpenAI      3  Mistral      4  Anthropic      (account and key needed; data leaves your network)'
  Write-Host '  0  Not now'
  $choice=Read-SetupValue 'Language model' '0'
  if ($choice -eq '0') { return @{} }
  $on=@{COMPANION_LLM_ENABLED='true'; ONTOLOGY_AGENT_LLM_ENABLED='true'}
  if ($choice -eq '1') {
    $url=(Read-SetupValue 'Ollama address (without /api/chat)' 'http://127.0.0.1:11434').TrimEnd('/')
    if ($url -notmatch '^https?://[^/\s]+') { throw 'The Ollama address must start with http:// or https://. No configuration was created.' }
    $key=Read-SetupSecret 'Gateway key (hidden; press Enter for a plain Ollama server)'
    $on.USE_LLM='ollama'; $on.OLLAMA_BASE_URL=$url
    $on.LLM_MODEL_NAME=Read-SetupValue 'Model for answers (exact name from "ollama list")' 'llama3:latest'
    $on.EMBED_MODEL_NAME=Read-SetupValue 'Model for document search' 'nomic-embed-text:latest'
    # The model window is OLLAMA_NUM_CTX. AGENTIC_MODEL_CONTEXT_TOKENS keeps its default: a low value refuses ordinary questions.
    $on.OLLAMA_NUM_CTX=Read-SetupValue 'Context window of the answer model in tokens (llama3: 8192)' '8192'
    if ($on.OLLAMA_NUM_CTX -notmatch '^\d{4,7}$') { throw 'The context window must be a number such as 8192. No configuration was created.' }
    if ($key) {
      $on.OLLAMA_API_KEY=$key; $on.OLLAMA_DISCOVERY_ENABLED='false'
      $on.OLLAMA_API_KEY_HEADER=Read-SetupValue 'Header name for that key (ask the gateway team)' 'api-key'
    }
    return $on
  }
  $cloud=@{'2'=@('openai','OPENAI','1536'); '3'=@('mistral','MISTRAL','1024'); '4'=@('anthropic','ANTHROPIC','')}[$choice]
  if (-not $cloud) { throw 'Choose 0, 1, 2, 3 or 4. No configuration was created.' }
  $model=Read-SetupValue 'Model id enabled for your account' ''
  $key=Read-SetupSecret 'API key (hidden)'
  if (-not $model -or -not $key) { throw 'The model id and the API key are both needed. Run Setup again, or choose 0 and add them later. No configuration was created.' }
  $on.USE_LLM=$cloud[0]; $on[$cloud[1]+'_MODEL']=$model; $on[$cloud[1]+'_API_KEY']=$key
  if ($cloud[2]) { $on.EMBEDDING_VECTOR_DIMENSIONS=$cloud[2] }
  else { $on.USE_EMBEDDER='ollama'; Write-Host 'Anthropic has no model for document search; EIF uses Ollama for that (OLLAMA_BASE_URL, EMBED_MODEL_NAME).' -ForegroundColor Yellow }
  return $on
}
function ConvertTo-SetupEnvironmentValue([string]$Value) {
  if ($Value -match '[\r\n]') { throw 'Configuration values must be one line; the value is hidden.' }
  if ($Value -match '^\s|\s$|\s+#|^["'']') {
    if (-not $Value.Contains("'")) { return "'"+$Value+"'" }
    if (-not $Value.Contains('"')) { return '"'+$Value+'"' }
    throw 'A configuration value needs manual quoting; no configuration was created. The value is hidden.'
  }
  return $Value
}
$nodeSettings=@{}
if(Test-Path -LiteralPath (Join-Path $root '.env.local')){$nodeSettings=Read-EifEnvironment -Root $root -EnvFile '.env.local'}
$nodeRuntime=Get-EifNodeRuntime -Root $root -NodeJsDir $nodeSettings['EIF_NODEJS_DIR']
$env:Path=$nodeRuntime.Directory+';'+$env:Path
Write-Host "Setup using Node.js $($nodeRuntime.Version)"
if ($Python -eq 'py' -and -not (Get-Command py -ErrorAction SilentlyContinue)) {
  $portablePython=Join-Path $root '../../../Python312/python.exe'
  if(Test-Path -LiteralPath $portablePython){$Python=$portablePython}
}
$envPath=Join-Path $root '.env.local'
if (-not (Test-Path -LiteralPath $envPath)) {
  Write-Host "First installation. Setup asks 3 things: PostgreSQL, Neo4j and (optional) the language model. Have the values from INSTALLATION.md step 1.4 ready." -ForegroundColor Cyan
  Write-Host 'Press Enter to accept the value in [brackets]. Keys are created for you. No database is deleted or recreated.'
  Write-Host "`n1 of 3  PostgreSQL: where EIF keeps its records and approvals. Values: database administrator (created in step 1.3)." -ForegroundColor Cyan
  $dbHost=Read-SetupValue 'PostgreSQL host' '127.0.0.1'
  $dbPort=Read-SetupValue 'PostgreSQL port' '5432'
  $dbName=Read-SetupValue 'Existing application database' 'eif'
  $dbSchema=Read-SetupValue 'Schema inside that database (the eif_schema name of step 1.3)' 'eif'
  $dbUser=Read-SetupValue 'Application database user (not the postgres administrator)' 'eif_app'
  $dbPassword=Read-SetupSecret 'Database password (hidden)'
  Write-Host "`n2 of 3  Neo4j: where EIF keeps the knowledge graph. Values: Neo4j administrator." -ForegroundColor Cyan
  Write-Host 'Address with encryption: bolt+s://server:7687. Without: bolt://server:7687 (this computer or a trusted private network only).'
  $graphUri=Read-SetupValue 'Neo4j address (URI)' 'bolt://127.0.0.1:7687'
  $graphDatabase=Read-SetupValue 'Neo4j database' 'neo4j'
  $graphUser=Read-SetupValue 'Neo4j user' 'neo4j'
  $graphPassword=Read-SetupSecret 'Neo4j password (hidden)'
  if ([string]::IsNullOrEmpty($dbPassword) -or [string]::IsNullOrEmpty($graphPassword)) { throw 'Database passwords are required; no configuration was created.' }
  if ($dbHost -notmatch '^[a-zA-Z0-9.-]+$' -or $dbPort -notmatch '^\d+$' -or [int]$dbPort -lt 1 -or [int]$dbPort -gt 65535) { throw 'Invalid PostgreSQL host or port.' }
  $graphParsed=[Uri]$graphUri
  if ($graphParsed.Scheme -notin @('bolt','neo4j','bolt+s','neo4j+s') -or $graphParsed.UserInfo -or -not $graphParsed.Host) { throw 'Use a Neo4j URI without embedded credentials.' }
  if ($dbSchema -notmatch '^[a-z_][a-z0-9_]{0,62}$') { throw 'Invalid schema name: use lower-case letters, digits and underscores, exactly as created in step 1.3.' }
  if (($graphUser+$graphDatabase+$graphPassword) -match '[\r\n]') { throw 'Neo4j settings must be one line.' }
  $remoteDb = $dbHost -notin @('127.0.0.1','localhost')
  $tls=if($graphParsed.Scheme.EndsWith('+s')){'required'}else{'disabled'}
  $noTlsNetwork = $false
  if ($remoteDb -or ($tls -eq 'disabled' -and -not $graphParsed.IsLoopback)) {
    # Some private on-premises networks run PostgreSQL and Neo4j without SSL/TLS.
    # Unencrypted remote connections are allowed only after an explicit operator decision.
    $answer = Read-SetupValue 'Do the PostgreSQL and Neo4j servers support SSL/TLS? (y = encrypted, n = private network without SSL)' 'y'
    $noTlsNetwork = $answer -match '^[nN]'
    if ($noTlsNetwork) {
      Write-Host 'Unencrypted database connections selected: passwords and data cross the network in clear text. Use only on a trusted private network.' -ForegroundColor Yellow
      if ((Read-SetupValue 'Type YES to confirm' 'no') -cne 'YES') { throw 'Unencrypted connections were not confirmed; no configuration was created.' }
    }
  }
  $sslMode=if(-not $remoteDb -or $noTlsNetwork){'disable&gssencmode=disable'}else{'require'}
  if ($tls -eq 'disabled' -and -not $graphParsed.IsLoopback -and -not $noTlsNetwork) { throw 'Use bolt+s or neo4j+s for a remote Neo4j server, or answer n to the SSL/TLS question for a private network without TLS.' }
  if ($tls -eq 'required' -and $noTlsNetwork) { throw 'A bolt+s/neo4j+s URI needs TLS on the Neo4j server. For a network without TLS use bolt:// or neo4j://.' }
  $updates=@{
    EIF_DATABASE_URL=('postgresql://'+[Uri]::EscapeDataString($dbUser)+':'+[Uri]::EscapeDataString($dbPassword)+'@'+$dbHost+':'+$dbPort+'/'+[Uri]::EscapeDataString($dbName)+'?sslmode='+$sslMode)
    ARTIFACT_STORAGE=(Join-Path $root 'data/artifacts'); ALLOWED_ORIGINS='http://127.0.0.1:3000,http://localhost:3000'; OSLC_BASE_URL='http://127.0.0.1:8015'
    EIF_DATABASE_SCHEMA=$dbSchema
    NEO4J_URI=$graphUri; NEO4J_USER=$graphUser; NEO4J_PASS=$graphPassword; NEO4J_DATABASE=$graphDatabase
    NEO4J_TLS_MODE=$tls; NEO4J_ENCRYPTED=([string]($tls -eq 'required')).ToLower(); NEO4J_TLS_VERIFY='true'
    EIF_BROWSER_AUTH_MODE='local'; EIF_LOCAL_BROWSER_WRITES='true'; EIF_LOCAL_SESSION_AUTHORITY_URL='http://127.0.0.1:8011'
    EIF_TENANT_ID='local'; EIF_PROJECT_ID='pmem'; AGENT_MEMORY_SCOPE='local:pmem'
  }
  Write-Host "`n3 of 3  Language model (optional): needed only for AI answers and recommendations. You can add it later in .env.local." -ForegroundColor Cyan
  $modelSettings=Read-SetupModelSettings
  foreach($key in $modelSettings.Keys) { $updates[$key]=$modelSettings[$key] }
  foreach($key in @($updates.Keys)) { $updates[$key]=ConvertTo-SetupEnvironmentValue ([string]$updates[$key]) }
  $finalEnvPath=$envPath
  $stagingDir=Join-Path $root ('.setup-'+[guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $stagingDir -ErrorAction Stop | Out-Null
  $envPath=Join-Path $stagingDir '.env.local'
  try {
  & (Join-Path $root 'deploy/infra/deployment/new-eif-deployment-config.ps1') -OutputPath $envPath -AuthMode token
  $lines=[Collections.Generic.List[string]]::new()
  foreach($line in [IO.File]::ReadAllLines($envPath)) {
    if($line -match '^(?:# )?([A-Z0-9_]+)=') {  # a commented setting is switched on in place, below its explanation
      $key=$Matches[1]
      if($updates.ContainsKey($key)) { $value=[string]$updates[$key]
        $lines.Add($key+'='+$value); $updates.Remove($key); continue }
    }
    $lines.Add($line)
  }
  foreach($key in $updates.Keys) { $lines.Add($key+'='+$updates[$key]) }
  [IO.File]::WriteAllLines($envPath,$lines,[Text.UTF8Encoding]::new($false))
  $null=Read-EifEnvironment -Root $root -EnvFile $envPath
  Move-Item -LiteralPath $envPath -Destination $finalEnvPath -ErrorAction Stop
  } finally {
    if(Test-Path -LiteralPath $envPath -PathType Leaf){Remove-Item -LiteralPath $envPath -Force}
    Remove-Item -LiteralPath $stagingDir -ErrorAction Stop
    $envPath=$finalEnvPath
  }
  $dbPassword=$null; $graphPassword=$null; $updates=$null; $modelSettings=$null
} else { Write-Host 'Existing configuration and application keys retained.' }
$browser=Join-Path $root 'frontend/.env.local'
if(-not(Test-Path -LiteralPath $browser)){Copy-Item -LiteralPath (Join-Path $root 'frontend/.env.example') -Destination $browser}
Write-Host 'Validating release, configuration and prerequisites before stopping PMem...'
Invoke-EifSetupPreflight -Root $root -EnvPath $envPath -Python $Python
$setupConfiguration=Read-EifEnvironment -Root $root -EnvFile $envPath
$synchronizeCredentials=($CredentialPolicy -eq 'Synchronize' -and $setupConfiguration['AUTH_MODE'] -eq 'token' -and $setupConfiguration['EIF_CREDENTIAL_STORE'] -eq 'postgres')
if($synchronizeCredentials) { Write-Host 'Credential policy: Synchronize. Changed supplied application profiles will be updated from root .env.local after migration; matching and omitted profiles are retained. Changed keys require clients to reconnect.' }
else { Write-Host 'Credential replacement is disabled for this setup; existing central profiles must match when central token storage is enabled.' }
Write-Host 'Preflight passed. Stopping tracked PMem processes before upgrade; database servers remain running.'
foreach($name in @('stop-eif-frontend','stop-eif-services')) {
  $global:LASTEXITCODE=0
  & (Join-Path $PSScriptRoot ($name+'.ps1'))
  if($LASTEXITCODE -ne 0){throw "Managed shutdown failed: $name"}
}
$global:LASTEXITCODE=0
& (Join-Path $root 'deploy/install-eif.ps1') -EnvFile $envPath -Python $Python -ForceReinstall:$ForceReinstall -StageOntologyUpdates -ReplaceExistingCredentials:$synchronizeCredentials
if ($LASTEXITCODE -ne 0) { throw 'Installation failed; see the reported stage and audit log.' }
Write-Host "Setup finished. Credential policy: $CredentialPolicy. PostgreSQL migrations and Neo4j schema provisioning were handled by the installer."

}
