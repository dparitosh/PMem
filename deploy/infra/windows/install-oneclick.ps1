<# .SYNOPSIS One-click EIF installation. Diagnostics run first and report every problem at once; installation starts only when no check has failed.
   Started by Install-EIF.cmd in the release root. Secrets are typed by the operator and never written to the report.
   -DiagnoseOnly  runs the diagnostics and stops (no changes).
   -VerifyOnly    checks an installed system (services, frontend, rule viewer). #>
[CmdletBinding()]
param([Alias("Diagnose","Diagnostics")][switch]$DiagnoseOnly, [switch]$VerifyOnly, [switch]$SkipDatabaseProvisioning)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
Set-Location -LiteralPath $root
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$reportDir = Join-Path $root 'logs/installation'
New-Item -ItemType Directory -Path $reportDir -Force | Out-Null
$report = Join-Path $reportDir "install-report-$stamp.txt"
$results = New-Object System.Collections.Generic.List[object]
$fixes = New-Object System.Collections.Generic.List[object]   # remediation actions offered after diagnostics
$envFile = Join-Path $root '.env.local'
$jarPath = Join-Path $root 'backend/ontology_service/resources/reasoner/depo-owl-dl.jar'
$maskUrl = '(postgres(?:ql)?://[^:/@\s]+:)[^@\s]*@'

function Get-ErrorLine([string]$Text) {
  # Return the script's own error message, without PowerShell's position/category noise.
  $ids = [regex]::Matches([string]$Text, 'FullyQualifiedErrorId\s*:\s*(.+)')
  if ($ids.Count -gt 0) { $last = $ids[$ids.Count - 1].Groups[1].Value.Trim(); if ($last -notmatch '^[A-Za-z.]+(,[\w.]+)?$') { return $last } }
  $lines = @(([string]$Text -split "`r?`n") | Where-Object { $_.Trim() -and $_ -notmatch '^\s*(At |\+|CategoryInfo|FullyQualifiedErrorId|Validating |~)' })
  if ($lines.Count -gt 0) { return (($lines | Select-Object -Last 2) -join ' ') -replace '^powershell\.exe : ', '' }
  $t = ([string]$Text).Trim(); if ($t) { return $t.Substring([Math]::Max(0, $t.Length - 300)) }
  return 'No error text was returned; run the check shown in INSTALLATION.md to see it.'
}

function Add-Result([string]$Stage, [string]$Check, [string]$Status, [string]$Detail) {
  $results.Add([pscustomobject]@{Stage=$Stage; Check=$Check; Status=$Status; Detail=$Detail})
  $color = @{PASS='Green'; FAIL='Red'; WARN='Yellow'; SKIP='Gray'}[$Status]
  Write-Host ("  [{0}] {1}{2}" -f $Status, $Check, $(if ($Detail) { " - $Detail" } else { '' })) -ForegroundColor $color
}
function Get-FailCount { @($results | Where-Object Status -eq 'FAIL').Count }
function Write-Report([string]$Title = 'EIF installation report') {
  $lines = @("$Title $stamp", "Release root: $root", '')
  $lines += $results | ForEach-Object { '{0,-5} {1,-13} {2} {3}' -f $_.Status, $_.Stage, $_.Check, $(if ($_.Detail) { "- $($_.Detail)" } else { '' }) }
  $fails = Get-FailCount
  $lines += '', $(if ($fails) { "RESULT: FAIL ($fails check(s) failed)" } else { 'RESULT: PASS' })
  Set-Content -LiteralPath $report -Value $lines -Encoding UTF8
  Write-Host ''
  Write-Host $lines[-1] -ForegroundColor $(if ($fails) { 'Red' } else { 'Green' })
  Write-Host "Report: $report"
  return $fails
}
function Stop-WithReport([string]$Message) { Write-Host $Message -ForegroundColor Red; [void](Write-Report); exit 1 }
function Get-VersionNumber([string]$Text) { if ($Text -match '(\d+)\.(\d+)(?:\.(\d+))?') { [version]('{0}.{1}.{2}' -f $Matches[1], $Matches[2], $(if ($Matches[3]) { $Matches[3] } else { 0 })) } }
function Read-Value([string]$Label, [string]$Default) { $v = Read-Host "$Label [$Default]"; if ([string]::IsNullOrWhiteSpace($v)) { $Default } else { $v.Trim() } }
function Invoke-Quiet([scriptblock]$Command) {
  # Runs a native command, returning combined output without turning stderr into a terminating error.
  $previous = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $global:LASTEXITCODE = 0; $out = @(& $Command 2>&1); return [pscustomobject]@{Exit=$LASTEXITCODE; Text=((@($out | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) -join ' ') -replace $maskUrl, '$1****@')} }
  finally { $ErrorActionPreference = $previous }
}
function Test-TcpPort([string]$HostName, [int]$Port) {
  $client = New-Object Net.Sockets.TcpClient
  try { $task = $client.ConnectAsync($HostName, $Port); return ($task.Wait(5000) -and $client.Connected) } catch { return $false } finally { $client.Dispose() }
}
function New-EifDatabase([string]$DbHost, [string]$DbPort, [string]$Role, [string]$DbName, [string]$SslMode, [string]$Schema) {
  $admin = Read-Value 'PostgreSQL administrator user' 'postgres'
  if ("$DbHost$admin$Role$DbName$Schema" -notmatch '^[A-Za-z0-9_.-]+$' -or $DbPort -notmatch '^\d+$') { Write-Host 'Invalid host, port or identifier; nothing was created.' -ForegroundColor Red; return $false }
  Write-Host "psql prompts for the '$admin' password, then for the new '$Role' password (twice). The '$Role' password must match EIF_DATABASE_URL in .env.local."
  $env:PGSSLMODE = $SslMode; $env:PGGSSENCMODE = 'disable'
  try {
    $global:LASTEXITCODE = 0
    & psql -h $DbHost -p $DbPort -U $admin -d postgres -v eif_role=$Role -v eif_database=$DbName -v eif_schema=$Schema -f (Join-Path $root 'deploy/infra/postgres/create-eif-database.sql')
    if ($LASTEXITCODE -eq 0) { Write-Host "Created role $Role, database $DbName and schema $Schema on ${DbHost}:$DbPort." -ForegroundColor Green; return $true }
    Write-Host "psql exit $LASTEXITCODE. If the administrator is blocked by pg_hba.conf from this server, run deploy/infra/postgres/create-eif-database.sql on the database server itself, or give it to the DBA." -ForegroundColor Red
    return $false
  } finally { Remove-Item Env:PGSSLMODE, Env:PGGSSENCMODE -ErrorAction SilentlyContinue }
}

# =============================================================================
# Diagnostics: read-only, every check runs, all problems are reported together.
# =============================================================================
function Invoke-Diagnostics {
  $results.Clear(); $fixes.Clear()
  $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') + ';' + $env:Path

  Write-Host "`nA. Release package" -ForegroundColor Cyan
  if (Test-Path -LiteralPath (Join-Path $root '.git')) { Add-Result 'Package' 'Install source' 'WARN' 'This is a git checkout. Customers install from the release ZIP.' }
  $missing = $false
  foreach ($p in @('deploy/Setup-EIF.cmd','deploy/infra/windows/setup-eif.ps1','backend/ontology_service/resources/reasoner/manifest.json','deploy/infra/postgres/create-eif-database.sql','deploy/infra/deployment/services.json')) {
    if (Test-Path -LiteralPath (Join-Path $root $p) -PathType Leaf) { Add-Result 'Package' $p 'PASS' '' }
    else { $missing = $true; Add-Result 'Package' $p 'FAIL' 'Missing. Extract the complete customer release ZIP and run Install-EIF.cmd from its top folder.' }
  }
  $mvn = Get-Command mvn.cmd -ErrorAction SilentlyContinue; $javac = Get-Command javac -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath $jarPath -PathType Leaf) { Add-Result 'Package' 'OWL-DL worker JAR' 'PASS' '' }
  elseif ($mvn -and $javac) { Add-Result 'Package' 'OWL-DL worker JAR' 'FAIL' 'Missing (source download). Can be built now with Maven.'; $fixes.Add(@{Name='Build the OWL-DL worker JAR with Maven'; Kind='jar'}) }
  else { Add-Result 'Package' 'OWL-DL worker JAR' 'FAIL' 'Missing. Use the customer release ZIP, or install Maven and a JDK 17+ and run deploy/infra/reasoner/build.ps1 (INSTALLATION.md step 1.1).' }
  if (-not $missing -and (Test-Path -LiteralPath $jarPath)) {
    $r = Invoke-Quiet { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/deployment/test-installation-package.ps1') }
    if ($r.Exit -eq 0) { Add-Result 'Package' 'Package integrity and hashes' 'PASS' '' } else { Add-Result 'Package' 'Package integrity and hashes' 'FAIL' (Get-ErrorLine $r.Text) }
  } else { Add-Result 'Package' 'Package integrity and hashes' 'SKIP' 'Runs once the files above are present.' }

  Write-Host "`nB. Machine and prerequisites" -ForegroundColor Cyan
  $isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  Add-Result 'Machine' 'Administrator PowerShell' $(if ($isAdmin) { 'PASS' } else { 'WARN' }) $(if ($isAdmin) { '' } else { 'Not elevated. Fine unless host policy requires administrator rights for process and port inspection.' })
  $drive = Get-PSDrive -Name ($root.Substring(0,1)) -ErrorAction SilentlyContinue
  if ($drive) { $gb = [Math]::Round($drive.Free / 1GB, 1)
    Add-Result 'Machine' "Free disk space on $($drive.Name):" $(if ($gb -lt 5) { 'FAIL' } elseif ($gb -lt 10) { 'WARN' } else { 'PASS' }) "$gb GB (at least 10 GB recommended)" }
  $pyText = if (Get-Command py -ErrorAction SilentlyContinue) { (Invoke-Quiet { & py -3.12 --version }).Text } elseif (Get-Command python -ErrorAction SilentlyContinue) { (Invoke-Quiet { & python --version }).Text } else { '' }
  $py = Get-VersionNumber "$pyText"
  if ($py -and $py.Major -eq 3 -and $py.Minor -eq 12) { Add-Result 'Prerequisite' 'Python 3.12' 'PASS' $pyText } else { Add-Result 'Prerequisite' 'Python 3.12' 'FAIL' "Found '$pyText'. Install CPython 3.12 64-bit with the py launcher." }
  $node = if (Get-Command node -ErrorAction SilentlyContinue) { Get-VersionNumber (& node --version) }
  if ($node -and $node.Major -ge 24) { Add-Result 'Prerequisite' 'Node.js 24+' 'PASS' "$node" } else { Add-Result 'Prerequisite' 'Node.js 24+' 'FAIL' "Found '$node'. Install Node.js 24 or later." }
  $javaText = if (Get-Command java -ErrorAction SilentlyContinue) { (Invoke-Quiet { & java -version }).Text } else { '' }
  $java = Get-VersionNumber "$javaText"
  if ($java -and $java.Major -ge 17) { Add-Result 'Prerequisite' 'Java 17+' 'PASS' ($javaText.Substring(0, [Math]::Min(60, $javaText.Length))) } else { Add-Result 'Prerequisite' 'Java 17+' 'WARN' 'Not found. Install Java 17+ (Eclipse Temurin); ontology consistency checks return unknown without it.' }
  $script:psql = Get-Command psql -ErrorAction SilentlyContinue
  if (-not $script:psql) {
    $found = Get-ChildItem -Path (Join-Path $env:ProgramFiles 'PostgreSQL\*\bin\psql.exe'),(Join-Path ${env:ProgramFiles(x86)} 'PostgreSQL\*\bin\psql.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
    if ($found) { $env:Path = $found.DirectoryName + ';' + $env:Path; $script:psql = Get-Command psql -ErrorAction SilentlyContinue }
  }
  if ($script:psql) { Add-Result 'Prerequisite' 'PostgreSQL client (psql)' 'PASS' ((Invoke-Quiet { & psql --version }).Text) } else { Add-Result 'Prerequisite' 'PostgreSQL client (psql)' 'WARN' 'Not found. The database connection cannot be tested before Setup; a DBA must create the database.' }

  Write-Host "`nC. Configuration and connections" -ForegroundColor Cyan
  if (-not (Test-Path -LiteralPath $envFile)) {
    Add-Result 'Config' '.env.local' 'SKIP' 'First installation: Setup asks for the database and Neo4j connections.'
    if (-not $SkipDatabaseProvisioning -and $script:psql) { $fixes.Add(@{Name='Create the PostgreSQL role, database and schema (first installation)'; Kind='db-new'}) }
    return
  }
  . (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
  $cfg = Read-EifEnvironment -Root $root -EnvFile $envFile
  $r = Invoke-Quiet { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/deployment/test-eif-deployment.ps1') -EnvFile $envFile -Profile Production -SkipEndpointChecks }
  if ($r.Exit -eq 0) { Add-Result 'Config' '.env.local settings' 'PASS' '' } else { Add-Result 'Config' '.env.local settings' 'FAIL' (Get-ErrorLine $r.Text) }
  $check = Invoke-Quiet { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'check-eif-settings.ps1') -EnvFile $envFile }
  if ($check.Exit -eq 0) { Add-Result 'Config' 'Settings complete' 'PASS' '' }
  elseif ($check.Exit -eq 2) { Add-Result 'Config' 'Settings complete' 'WARN' 'EIF can run, but an optional feature that is on is incomplete. Double-click Check-EIF-Settings.cmd.' }
  else {
    if ([string]$cfg['ADMIN_API_KEY'] -match '^\s*(<[^>]*>)?\s*$') { $fixes.Add(@{Name='Create a new ADMIN_API_KEY in .env.local (answer n if you have the old one in a backup)'; Kind='admin-key'}) }
    Add-Result 'Config' 'Settings complete' 'FAIL' 'Each setting to correct is explained below (or double-click Check-EIF-Settings.cmd).'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'check-eif-settings.ps1') -EnvFile $envFile | Out-Host
  }
  $routing = if ($cfg['EIF_ROUTING_MODE']) { $cfg['EIF_ROUTING_MODE'] } else { 'local' }
  if ($routing -eq 'gateway') { Add-Result 'Config' 'API gateway' 'WARN' 'EIF_ROUTING_MODE=gateway: complete docs/installation/API_GATEWAY_SETUP.md; the gateway is not tested here.' }
  else { Add-Result 'Config' 'API gateway' 'PASS' "Not required (EIF_ROUTING_MODE=$routing)" }

  # PostgreSQL
  $url = [string]$cfg['EIF_DATABASE_URL']
  if (-not $url) { Add-Result 'Database' 'EIF_DATABASE_URL' 'FAIL' 'Not set in .env.local.' }
  else {
    $parsed = [Uri]$url
    $role = [Uri]::UnescapeDataString(($parsed.UserInfo -split ':', 2)[0]); $dbName = [Uri]::UnescapeDataString($parsed.AbsolutePath.TrimStart('/'))
    $dbPort = if ($parsed.Port -gt 0) { $parsed.Port } else { 5432 }
    $sslMode = if ($parsed.Query -match 'sslmode=([a-z-]+)') { $Matches[1] } else { 'prefer' }
    $target = "$($parsed.Host):$dbPort"
    $schemaName = if ($cfg['EIF_DATABASE_SCHEMA']) { $cfg['EIF_DATABASE_SCHEMA'] } else { 'eif' }
    if (-not (Test-TcpPort $parsed.Host $dbPort)) { Add-Result 'Database' "PostgreSQL port $target" 'FAIL' 'Not reachable. Check the host, the PostgreSQL service and the firewall.' }
    elseif (-not $script:psql) { Add-Result 'Database' "PostgreSQL port $target" 'PASS' 'Reachable; login not tested (psql missing).' }
    else {
      $probe = Invoke-Quiet { & psql $url -tAc 'select 1' }
      if ($probe.Exit -eq 0) { Add-Result 'Database' "Login as $role to $dbName on $target (sslmode=$sslMode)" 'PASS' '' }
      else {
        $hint = if ($probe.Text -match 'pg_hba\.conf') { "On $($parsed.Host) add to pg_hba.conf: host $dbName $role <this server IP>/32 scram-sha-256, then SELECT pg_reload_conf();" }
                elseif ($probe.Text -match 'does not support SSL') { 'Server has no SSL: use sslmode=disable&gssencmode=disable (INSTALLATION.md, Network without SSL/TLS).' }
                elseif ($probe.Text -match 'closed the connection unexpectedly') { 'Add gssencmode=disable to EIF_DATABASE_URL and check SSL support.' }
                elseif ($probe.Text -match 'does not exist|password authentication failed') { $fixes.Add(@{Name="Create role $role, database $dbName and schema $schemaName on $($parsed.Host)"; Kind='db-existing'; Host=$parsed.Host; Port="$dbPort"; Role=$role; Db=$dbName; Schema=$schemaName; Ssl=$(if ($sslMode -eq 'require' -or $sslMode -like 'verify*') { 'require' } else { 'disable' })}); 'Role or database missing, or wrong password in EIF_DATABASE_URL.' }
                else { 'See INSTALLATION.md step 1.3.' }
        Add-Result 'Database' "Login as $role to $dbName on $target" 'FAIL' "$($probe.Text) $hint"
      }
    }
  }
  # Neo4j
  $graphUri = if ($cfg['NEO4J_URI']) { $cfg['NEO4J_URI'] } else { $cfg['NEO4J_URL'] }
  if (-not $graphUri) { Add-Result 'Graph' 'NEO4J_URI' 'FAIL' 'Not set in .env.local.' }
  else {
    $g = [Uri]$graphUri; $gPort = if ($g.Port -gt 0) { $g.Port } else { 7687 }
    if (Test-TcpPort $g.Host $gPort) { Add-Result 'Graph' "Neo4j port $($g.Host):$gPort" 'PASS' "$($g.Scheme)://, TLS mode $($cfg['NEO4J_TLS_MODE'])" }
    else { Add-Result 'Graph' "Neo4j port $($g.Host):$gPort" 'FAIL' 'Not reachable. Check the host, the Neo4j service and the firewall.' }
    if ($g.Scheme -in @('bolt','neo4j') -and -not $g.IsLoopback -and $cfg['NEO4J_TLS_MODE'] -ne 'disabled') { Add-Result 'Graph' 'Neo4j TLS settings' 'FAIL' 'bolt:// to a remote server needs NEO4J_TLS_MODE=disabled and NEO4J_ENCRYPTED=false (INSTALLATION.md, Network without SSL/TLS).' }
  }
  # LLM
  $llm = [string]$cfg['USE_LLM']
  $llmUrl = if ($llm -eq 'ollama' -or -not $llm) { if ($cfg['OLLAMA_BASE_URL']) { $cfg['OLLAMA_BASE_URL'] } else { $cfg['OLLAMA_API_URL'] } }
  if ($llmUrl -and $cfg['OLLAMA_DISCOVERY_ENABLED'] -eq 'false') { Add-Result 'LLM' 'Ollama behind a gateway' 'SKIP' 'OLLAMA_DISCOVERY_ENABLED=false: test it after installation with deploy/infra/windows/test-eif-ollama.ps1 -ProbeChat.' }
  elseif ($llmUrl) {
    $llmHeaders = @{}
    if ($cfg['OLLAMA_API_KEY']) {
      $keyHeader = if ($cfg['OLLAMA_API_KEY_HEADER']) { $cfg['OLLAMA_API_KEY_HEADER'] } else { 'api-key' }
      $llmHeaders[$keyHeader] = if ($keyHeader -eq 'Authorization') { "Bearer $($cfg['OLLAMA_API_KEY'])" } else { $cfg['OLLAMA_API_KEY'] }
    }
    try { [void](Invoke-WebRequest -UseBasicParsing ($llmUrl.TrimEnd('/') + '/api/tags') -Headers $llmHeaders -TimeoutSec 8); Add-Result 'LLM' "Ollama at $llmUrl" 'PASS' '' }
    catch {
      # A server that answers with an error is reachable: say which answer, so the network is not searched for nothing.
      $code = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 }
      $why = if ($code -in @(401,403)) { "It answered HTTP ${code}: it needs a key or refuses this one. Check OLLAMA_API_KEY." }
             elseif ($code -eq 404) { 'It answered HTTP 404: no Ollama at this address. Check the path in OLLAMA_BASE_URL; for a gateway without a model list set OLLAMA_DISCOVERY_ENABLED=false.' }
             elseif ($code) { "It answered HTTP ${code}: the server behind this address has a fault." }
             else { "No answer from this server. Check that Ollama runs there, listens on the network address (OLLAMA_HOST=0.0.0.0) and that the firewall allows the port." }
      Add-Result 'LLM' "Ollama at $llmUrl" 'WARN' "$why Installation can continue; AI features stay unavailable until it responds."
    }
  } else { Add-Result 'LLM' "Provider $(if ($llm) { $llm } else { 'not set' })" 'SKIP' 'Hosted provider endpoints are checked after installation.' }
  # Ports
  $base = if ($cfg['EIF_LOCAL_SERVICE_BASE_PORT']) { [int]$cfg['EIF_LOCAL_SERVICE_BASE_PORT'] } else { 8010 }
  $front = if ($cfg['EIF_FRONTEND_PORT']) { [int]$cfg['EIF_FRONTEND_PORT'] } else { 3000 }
  $busy = @(@(0..9 | ForEach-Object { $base + $_ }) + $front | Where-Object { Get-NetTCPConnection -LocalPort $_ -State Listen -ErrorAction SilentlyContinue })
  Add-Result 'Machine' "Ports $base-$($base+9) and $front" $(if ($busy) { 'WARN' } else { 'PASS' }) $(if ($busy) { "In use: $($busy -join ', '). Fine if EIF is already running; otherwise stop the other program." } else { 'Free' })
}

function Invoke-Fixes {
  foreach ($fix in $fixes.ToArray()) {   # not @($fixes): Windows PowerShell 5.1 cannot unpack this list
    if ((Read-Value "Fix now: $($fix.Name)? (y/n)" 'y') -notmatch '^[yY]') { continue }
    switch ($fix.Kind) {
      'jar' {
        if (-not $env:JAVA_HOME) { $env:JAVA_HOME = Split-Path (Split-Path (Get-Command javac).Source) }
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/reasoner/build.ps1')
      }
      'admin-key' { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/deployment/set-eif-admin-key.ps1') -EnvFile $envFile | Out-Host }
      'db-existing' { [void](New-EifDatabase $fix.Host $fix.Port $fix.Role $fix.Db $fix.Ssl $fix.Schema) }
      'db-new' {
        if ((Read-Value 'Has the EIF database, role and schema already been created on the PostgreSQL server? (y/n)' 'y') -match '^[nN]') {
          $h = Read-Value 'PostgreSQL server host' 'db-server'; $p = Read-Value 'PostgreSQL port' '5432'
          $ro = Read-Value 'Application role to create' 'eif_app'; $d = Read-Value 'Database to create' 'eif'; $sc = Read-Value 'Schema to create in it' 'eif'
          $s = if ($h -in @('127.0.0.1','localhost')) { 'disable' } elseif ((Read-Value 'Does the PostgreSQL server support SSL? (y/n)' 'y') -match '^[nN]') { 'disable' } else { 'require' }
          if (New-EifDatabase $h $p $ro $d $s $sc) { Write-Host "In Setup use: host $h, port $p, database $d, schema $sc, user $ro." -ForegroundColor Yellow }
        }
      }
    }
  }
}

# =============================================================================
# Main flow
# =============================================================================
if (-not $VerifyOnly) {
  Write-Host "`n=== Diagnostics (no changes are made) ===" -ForegroundColor Cyan
  Invoke-Diagnostics
  if ($DiagnoseOnly) { $f = Write-Report 'EIF diagnostics report'; exit $(if ($f) { 1 } else { 0 }) }
  $blocking = @($fixes | Where-Object Kind -ne 'db-new')
  if ($fixes.Count) {
    Write-Host "`n=== Fixes available ===" -ForegroundColor Cyan
    Invoke-Fixes
    if ($blocking.Count) { Write-Host "`n=== Diagnostics again ===" -ForegroundColor Cyan; Invoke-Diagnostics; $fixes.Clear() }
  }
  if (Get-FailCount) { Stop-WithReport 'Diagnostics found problems (listed above with their fixes). Nothing was installed. Correct them and run Install-EIF.cmd again.' }
  Write-Host "`nAll diagnostics passed. Starting installation." -ForegroundColor Green

  # A reinstall over running EIF services: Setup and Start refuse processes launched with other code or configuration
  # ("older or unverified backend code", first seen on schema-sets). Stop the tracked services first; nothing else is stopped.
  Write-Host "`n=== Stop running EIF services ===" -ForegroundColor Cyan
  $global:LASTEXITCODE = 0
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/manage-eif.ps1') -Action Stop
  if ($LASTEXITCODE -ne 0) { Add-Result 'Stop' 'Stop running EIF services' 'WARN' "Exit $LASTEXITCODE; Start below stops and relaunches them." }
  Write-Host "`n=== Setup ===" -ForegroundColor Cyan
  $global:LASTEXITCODE = 0
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/windows/setup-eif.ps1') -Action Setup
  if ($LASTEXITCODE -eq 0) { Add-Result 'Setup' 'Setup (dependencies, migrations, credentials)' 'PASS' '' }
  else { Add-Result 'Setup' 'Setup' 'FAIL' "Exit $LASTEXITCODE. See the newest log in logs/installation/runs."; Stop-WithReport 'Setup failed. Fix the reported problem and run Install-EIF.cmd again; completed stages are reused.' }
  # Setup only provisions; the EIF services and frontend are started here, otherwise verification finds nothing listening.
  # Restart, not Start: Setup launches some services (schema-sets) before credentials and configuration are final, and
  # Start refuses a process whose configuration fingerprint changed. Restart stops them and starts all from this release.
  $global:LASTEXITCODE = 0
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/manage-eif.ps1') -Action Restart
  if ($LASTEXITCODE -eq 0) { Add-Result 'Start' 'Start EIF services and frontend' 'PASS' '' }
  else { Add-Result 'Start' 'Start EIF services and frontend' 'FAIL' "Exit $LASTEXITCODE. See logs/windows-services/*.err.log and the newest log in logs/installation/runs."; Stop-WithReport 'Service start failed. Fix the reported problem and run Install-EIF.cmd again.' }
  $module = Join-Path $root 'backend/plugins/computer_oem_npi/scripts/manage-module.ps1'
  # manage-module.ps1 -Action Status always exits 0, so read its text rather than the exit code.
  $status = Invoke-Quiet { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $module -Action Status }
  if ($status.Text -match 'is running') { Add-Result 'Module' 'Computer OEM NPI rule viewer (8190)' 'PASS' 'Already running' }
  else {
    $started = Invoke-Quiet { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $module -Action Start }
    if ($started.Exit -eq 0) { Add-Result 'Module' 'Computer OEM NPI rule viewer (8190)' 'PASS' $started.Text }
    else { Add-Result 'Module' 'Computer OEM NPI rule viewer (8190)' 'WARN' "Did not start: $($started.Text). Logs: logs/computer-oem-npi" }
  }
}

Write-Host "`n=== Verification ===" -ForegroundColor Cyan
. (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
$cfg = if (Test-Path -LiteralPath $envFile) { Read-EifEnvironment -Root $root -EnvFile $envFile } else { @{} }
$services = (Get-Content -LiteralPath (Join-Path $root 'deploy/infra/deployment/services.json') -Raw | ConvertFrom-Json).services
# Probe where the services listen: EIF_SERVICE_HOST (127.0.0.1 when empty or 0.0.0.0), ports from the base port.
$probeHost = ([string]$cfg['EIF_SERVICE_HOST']).Trim()
if (-not $probeHost -or $probeHost -in @('0.0.0.0','::','*')) { $probeHost = '127.0.0.1' }
if ($probeHost.Contains(':') -and -not $probeHost.StartsWith('[')) { $probeHost = '[' + $probeHost + ']' }
$frontendProbe = ([string]$cfg['EIF_FRONTEND_HOST']).Trim()
if (-not $frontendProbe) { $frontendProbe = $probeHost } elseif ($frontendProbe -in @('0.0.0.0','::','*')) { $frontendProbe = '127.0.0.1' }
$services = @(Set-EifLocalServicePorts ([pscustomobject]@{ services = $services }) @{ EIF_ROUTING_MODE = 'local'; EIF_LOCAL_SERVICE_BASE_PORT = $cfg['EIF_LOCAL_SERVICE_BASE_PORT'] }).services
foreach ($s in $services) {
  try { $r = Invoke-WebRequest -UseBasicParsing "http://${probeHost}:$($s.port)/readyz" -TimeoutSec 20 -MaximumRedirection 0
        if ($r.StatusCode -eq 200) { Add-Result 'Verify' "$($s.display_name) ($($s.port))" 'PASS' '' } else { Add-Result 'Verify' "$($s.display_name) ($($s.port))" 'FAIL' "HTTP $($r.StatusCode)" } }
  catch { Add-Result 'Verify' "$($s.display_name) ($($s.port))" 'FAIL' "Not ready: $($_.Exception.Message). See logs/windows-services/$($s.id).err.log" }
}
$frontendPort = if ($cfg['EIF_FRONTEND_PORT']) { $cfg['EIF_FRONTEND_PORT'] } else { '3000' }
try { [void](Invoke-WebRequest -UseBasicParsing "http://${frontendProbe}:$frontendPort/" -TimeoutSec 20); Add-Result 'Verify' "Frontend ($frontendPort)" 'PASS' "http://${frontendProbe}:$frontendPort" }
catch { Add-Result 'Verify' "Frontend ($frontendPort)" 'FAIL' $_.Exception.Message }
$viewer = if ($cfg['COEM_VIEWER_URL']) { $cfg['COEM_VIEWER_URL'] } else { 'http://127.0.0.1:8190' }
try { [void](Invoke-WebRequest -UseBasicParsing $viewer -TimeoutSec 15); Add-Result 'Verify' 'Rule viewer' 'PASS' $viewer }
catch { Add-Result 'Verify' 'Rule viewer' 'WARN' "$viewer not reachable. Start it: manage-module.ps1 -Action Start" }
Add-Result 'Verify' 'Business acceptance (INSTALLATION.md 3.1, checks 1-5)' 'WARN' 'Manual: run in the browser after this report.'

$fails = Write-Report
exit $(if ($fails) { 1 } else { 0 })
