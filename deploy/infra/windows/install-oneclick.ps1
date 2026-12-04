<# .SYNOPSIS One-click EIF installation: package check, prerequisites, optional remote PostgreSQL provisioning, Setup, verification report.
   Started by Install-EIF.cmd in the release root. Secrets are typed by the operator and never written to the report. #>
[CmdletBinding()]
param([switch]$SkipDatabaseProvisioning, [switch]$VerifyOnly)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
Set-Location -LiteralPath $root
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$reportDir = Join-Path $root 'logs/installation'
New-Item -ItemType Directory -Path $reportDir -Force | Out-Null
$report = Join-Path $reportDir "install-report-$stamp.txt"
$results = New-Object System.Collections.Generic.List[object]

function Add-Result([string]$Stage, [string]$Check, [string]$Status, [string]$Detail) {
  $results.Add([pscustomobject]@{Stage=$Stage; Check=$Check; Status=$Status; Detail=$Detail})
  $color = @{PASS='Green'; FAIL='Red'; WARN='Yellow'; SKIP='Gray'}[$Status]
  Write-Host ("  [{0}] {1}{2}" -f $Status, $Check, $(if ($Detail) { " - $Detail" } else { '' })) -ForegroundColor $color
}
function Write-Report {
  $lines = @("EIF installation report $stamp", "Release root: $root", '')
  $lines += $results | ForEach-Object { '{0,-5} {1,-13} {2} {3}' -f $_.Status, $_.Stage, $_.Check, $(if ($_.Detail) { "- $($_.Detail)" } else { '' }) }
  $fails = @($results | Where-Object Status -eq 'FAIL').Count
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

# ---- Stage 1: release package ----------------------------------------------
Write-Host "`n1. Release package" -ForegroundColor Cyan
$jarPath = Join-Path $root 'backend/ontology_service/resources/reasoner/depo-owl-dl.jar'
if (-not (Test-Path -LiteralPath $jarPath -PathType Leaf)) {
  # A source download has no generated worker. Offer to build it when Maven and a JDK are available.
  $env:Path = [Environment]::GetEnvironmentVariable('Path','Machine') + ';' + [Environment]::GetEnvironmentVariable('Path','User') + ';' + $env:Path
  $mvn = Get-Command mvn.cmd -ErrorAction SilentlyContinue
  $javac = Get-Command javac -ErrorAction SilentlyContinue
  if ($mvn -and $javac) {
    if ((Read-Value 'The OWL-DL worker JAR is missing (source download). Build it now with Maven? (y/n)' 'y') -match '^[yY]') {
      if (-not $env:JAVA_HOME) { $env:JAVA_HOME = Split-Path (Split-Path $javac.Source) }
      $global:LASTEXITCODE = 0
      & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/reasoner/build.ps1')
      if ($LASTEXITCODE -eq 0 -and (Test-Path -LiteralPath $jarPath)) { Add-Result 'Package' 'Built OWL-DL worker with Maven' 'PASS' '' }
      else { Add-Result 'Package' 'Build OWL-DL worker' 'FAIL' "build.ps1 exit $LASTEXITCODE. If dependencies could not be downloaded, configure the Maven mirror or proxy in %USERPROFILE%\.m2\settings.xml." }
    }
  } else { Add-Result 'Package' 'Build OWL-DL worker' 'SKIP' 'Maven (mvn.cmd) and a JDK (javac) are not both on PATH, so the JAR cannot be built here.' }
}
if (Test-Path -LiteralPath (Join-Path $root '.git')) { Add-Result 'Package' 'Install source' 'WARN' 'This is a git checkout. Customers install from the release ZIP.' }
foreach ($p in @('deploy/Setup-EIF.cmd','deploy/infra/windows/setup-eif.ps1','backend/ontology_service/resources/reasoner/depo-owl-dl.jar','backend/ontology_service/resources/reasoner/manifest.json','deploy/infra/postgres/create-eif-database.sql')) {
  if (Test-Path -LiteralPath (Join-Path $root $p) -PathType Leaf) { Add-Result 'Package' $p 'PASS' '' }
  else { Add-Result 'Package' $p 'FAIL' 'Missing. Extract the complete customer release ZIP and run Install-EIF.cmd from its top folder, or from a source download install Maven and a JDK 17+ and run deploy/infra/reasoner/build.ps1 (Install-EIF.cmd offers this when both are on PATH).' }
}
if (@($results | Where-Object Status -eq 'FAIL').Count) { Stop-WithReport 'Release package is incomplete; nothing was installed.' }
$global:LASTEXITCODE = 0
$packageCheck = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/deployment/test-installation-package.ps1') 2>&1
if ($LASTEXITCODE -eq 0) { Add-Result 'Package' 'Package integrity and hashes' 'PASS' '' }
else { Add-Result 'Package' 'Package integrity and hashes' 'FAIL' (($packageCheck | Select-Object -Last 1) -as [string]); Stop-WithReport 'Package check failed; nothing was installed.' }

# ---- Stage 2: prerequisites -------------------------------------------------
Write-Host "`n2. Prerequisites" -ForegroundColor Cyan
$pyText = if (Get-Command py -ErrorAction SilentlyContinue) { & py -3.12 --version 2>&1 } elseif (Get-Command python -ErrorAction SilentlyContinue) { & python --version 2>&1 } else { '' }
$py = Get-VersionNumber "$pyText"
if ($py -and $py.Major -eq 3 -and $py.Minor -eq 12) { Add-Result 'Prerequisite' 'Python 3.12' 'PASS' "$pyText" } else { Add-Result 'Prerequisite' 'Python 3.12' 'FAIL' "Found '$pyText'. Install CPython 3.12 64-bit." }
$node = if (Get-Command node -ErrorAction SilentlyContinue) { Get-VersionNumber (& node --version) }
if ($node -and $node.Major -ge 24) { Add-Result 'Prerequisite' 'Node.js 24+' 'PASS' "$node" } else { Add-Result 'Prerequisite' 'Node.js 24+' 'FAIL' "Found '$node'. Install Node.js 24 or later (Setup can also use a portable NodeJS folder next to the release)." }
$javaText = if (Get-Command java -ErrorAction SilentlyContinue) { (& cmd /c 'java -version 2>&1' | Select-Object -First 1) } else { '' }
$java = Get-VersionNumber "$javaText"
if ($java -and ($java.Major -ge 17)) { Add-Result 'Prerequisite' 'Java 17+' 'PASS' "$javaText" } else { Add-Result 'Prerequisite' 'Java 17+' 'WARN' 'Not found. Install Java 17+ (for example Eclipse Temurin); ontology consistency checks return unknown without it.' }
$psql = Get-Command psql -ErrorAction SilentlyContinue
if (-not $psql) {
  $found = Get-ChildItem -Path (Join-Path $env:ProgramFiles 'PostgreSQL\*\bin\psql.exe'),(Join-Path ${env:ProgramFiles(x86)} 'PostgreSQL\*\bin\psql.exe') -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
  if ($found) { $env:Path = $found.DirectoryName + ";" + $env:Path; $psql = Get-Command psql -ErrorAction SilentlyContinue }
}
if ($psql) { Add-Result 'Prerequisite' 'PostgreSQL client (psql)' 'PASS' ((& psql --version) -as [string]) } else { Add-Result 'Prerequisite' 'PostgreSQL client (psql)' 'WARN' 'Not on PATH. Database provisioning is skipped; a DBA must create the database.' }
if (@($results | Where-Object Status -eq 'FAIL').Count) { Stop-WithReport 'Install the missing prerequisites, then run Install-EIF.cmd again. Nothing was installed.' }

# ---- Stage 3: PostgreSQL database (remote server) ---------------------------
Write-Host "`n3. PostgreSQL database" -ForegroundColor Cyan
function New-EifDatabase([string]$DbHost, [string]$DbPort, [string]$Role, [string]$DbName, [string]$SslMode) {
  $admin = Read-Value 'PostgreSQL administrator user' 'postgres'
  if ("$DbHost$admin$Role$DbName" -notmatch '^[A-Za-z0-9_.-]+$' -or $DbPort -notmatch '^\d+$') { Stop-WithReport 'Invalid host, port or identifier; nothing was created.' }
  Write-Host "psql prompts for the '$admin' password, then for the new '$Role' password (twice). The '$Role' password must match EIF_DATABASE_URL in .env.local."
  $env:PGSSLMODE = $SslMode; $env:PGGSSENCMODE = 'disable'
  try {
    $global:LASTEXITCODE = 0
    & psql -h $DbHost -p $DbPort -U $admin -d postgres -v eif_role=$Role -v eif_database=$DbName -v eif_schema=semantic -f (Join-Path $root 'deploy/infra/postgres/create-eif-database.sql')
    if ($LASTEXITCODE -eq 0) { Add-Result 'Database' "Created role $Role, database $DbName, schema semantic on ${DbHost}:$DbPort" 'PASS' '' }
    else { Add-Result 'Database' 'Create database' 'FAIL' "psql exit $LASTEXITCODE. The administrator may be blocked by pg_hba.conf from this server: run deploy/infra/postgres/create-eif-database.sql on the database server itself, or give it to the DBA."; Stop-WithReport 'Database creation failed; Setup was not started.' }
  } finally { Remove-Item Env:PGSSLMODE, Env:PGGSSENCMODE -ErrorAction SilentlyContinue }
}
$envFile = Join-Path $root '.env.local'
$firstInstall = -not (Test-Path -LiteralPath $envFile)
if ($VerifyOnly) { Add-Result 'Database' 'Provisioning' 'SKIP' 'VerifyOnly' }
elseif (-not $psql) { Add-Result 'Database' 'Provisioning' 'SKIP' 'psql not found; the database must already exist (created by a DBA).' }
elseif (-not $firstInstall) {
  # Existing configuration: prove the configured connection works instead of assuming the database exists.
  $line = (Select-String -LiteralPath $envFile -Pattern '^\s*EIF_DATABASE_URL\s*=' | Select-Object -Last 1).Line
  $url = if ($line) { ($line -split '=', 2)[1].Trim().Trim('"').Trim("'") } else { '' }
  if (-not $url) { Add-Result 'Database' 'EIF_DATABASE_URL' 'FAIL' 'Not set in .env.local.'; Stop-WithReport 'Set EIF_DATABASE_URL in .env.local, then run Install-EIF.cmd again.' }
  $parsed = [Uri]$url
  $role = [Uri]::UnescapeDataString(($parsed.UserInfo -split ':', 2)[0]); $dbName = [Uri]::UnescapeDataString($parsed.AbsolutePath.TrimStart('/'))
  $dbPort = if ($parsed.Port -gt 0) { [string]$parsed.Port } else { '5432' }
  $sslMode = if ($parsed.Query -match 'sslmode=([a-z-]+)') { $Matches[1] } else { 'prefer' }
  $previousPreference = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $probe = @(& psql $url -tAc 'select 1' 2>&1) } finally { $ErrorActionPreference = $previousPreference }
  $probeText = (@($probe | ForEach-Object { "$_".Trim() } | Where-Object { $_ }) -join ' ') -replace '(postgres(?:ql)?://[^:/@\s]+:)[^@\s]*@', '$1****@'
  if ($LASTEXITCODE -eq 0) { Add-Result 'Database' "Connected as $role to $dbName on $($parsed.Host):$dbPort (sslmode=$sslMode)" 'PASS' '' }
  else {
    Add-Result 'Database' "Connect as $role to $dbName on $($parsed.Host):$dbPort" 'FAIL' $probeText
    if ($probeText -match 'does not exist|password authentication failed') {
      Write-Host "The role '$role' or database '$dbName' may not exist yet. On a new server they must be created once by a PostgreSQL administrator." -ForegroundColor Yellow
      if ((Read-Value "Create role '$role', database '$dbName' and schema 'semantic' on $($parsed.Host) now? (y/n)" 'n') -match '^[yY]') {
        New-EifDatabase $parsed.Host $dbPort $role $dbName $(if ($sslMode -eq 'require' -or $sslMode -like 'verify*') { 'require' } else { 'disable' })
      } else { Stop-WithReport "Create the role and database (INSTALLATION.md 1.2), or correct the password in EIF_DATABASE_URL, then run Install-EIF.cmd again." }
    } elseif ($probeText -match 'pg_hba\.conf') { Stop-WithReport "The PostgreSQL server rejects this machine. On $($parsed.Host), add to pg_hba.conf: host  $dbName  $role  <this server IP>/32  scram-sha-256, then SELECT pg_reload_conf();" }
    elseif ($probeText -match 'does not support SSL') { Stop-WithReport 'The PostgreSQL server has no SSL. Use sslmode=disable&gssencmode=disable in EIF_DATABASE_URL (INSTALLATION.md, Network without SSL/TLS).' }
    elseif ($probeText -match 'closed the connection unexpectedly') { Stop-WithReport 'Add gssencmode=disable to EIF_DATABASE_URL, and check SSL support (INSTALLATION.md, Network without SSL/TLS).' }
    else { Stop-WithReport 'Fix the PostgreSQL connection shown above, then run Install-EIF.cmd again.' }
  }
}
elseif ($SkipDatabaseProvisioning) { Add-Result 'Database' 'Provisioning' 'SKIP' 'Database must already exist (created by a DBA).' }
else {
  $answer = Read-Value 'Has the EIF database, role and schema already been created on the PostgreSQL server? (y/n)' 'y'
  if ($answer -match '^[nN]') {
    $dbHost = Read-Value 'PostgreSQL server host' 'db-server'
    $dbPort = Read-Value 'PostgreSQL port' '5432'
    $role   = Read-Value 'Application role to create' 'eif_app'
    $dbName = Read-Value 'Database to create' 'eif'
    $sslMode = if ($dbHost -in @('127.0.0.1','localhost')) { 'disable' }
               elseif ((Read-Value 'Does the PostgreSQL server support SSL? (y/n)' 'y') -match '^[nN]') { 'disable' } else { 'require' }
    New-EifDatabase $dbHost $dbPort $role $dbName $sslMode
    Write-Host "In Setup use: host $dbHost, port $dbPort, database $dbName, user $role." -ForegroundColor Yellow
  } else { Add-Result 'Database' 'Provisioning' 'SKIP' 'Operator confirmed the database exists.' }
}

# ---- Stage 4: Setup ---------------------------------------------------------
Write-Host "`n4. Setup" -ForegroundColor Cyan
if ($VerifyOnly) { Add-Result 'Setup' 'Setup' 'SKIP' 'VerifyOnly' }
else {
  $global:LASTEXITCODE = 0
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'deploy/infra/windows/setup-eif.ps1') -Action Setup
  if ($LASTEXITCODE -eq 0) { Add-Result 'Setup' 'Setup (dependencies, migrations, credentials, services)' 'PASS' '' }
  else { Add-Result 'Setup' 'Setup' 'FAIL' "Exit $LASTEXITCODE. See the newest log in logs/installation/runs."; Stop-WithReport 'Setup failed. Fix the reported problem and run Install-EIF.cmd again; completed stages are reused.' }
  $module = Join-Path $root 'backend/plugins/computer_oem_npi/scripts/manage-module.ps1'
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $module -Action Status *> $null
  if ($LASTEXITCODE -ne 0) { & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $module -Action Start }
}

# ---- Stage 5: verification --------------------------------------------------
Write-Host "`n5. Verification" -ForegroundColor Cyan
. (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
$cfg = if (Test-Path -LiteralPath (Join-Path $root '.env.local')) { Read-EifEnvironment -Root $root -EnvFile (Join-Path $root '.env.local') } else { @{} }
$services = (Get-Content -LiteralPath (Join-Path $root 'deploy/infra/deployment/services.json') -Raw | ConvertFrom-Json).services
foreach ($s in $services) {
  try { $r = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$($s.port)/readyz" -TimeoutSec 20 -MaximumRedirection 0
        if ($r.StatusCode -eq 200) { Add-Result 'Verify' "$($s.display_name) ($($s.port))" 'PASS' '' } else { Add-Result 'Verify' "$($s.display_name) ($($s.port))" 'FAIL' "HTTP $($r.StatusCode)" } }
  catch { Add-Result 'Verify' "$($s.display_name) ($($s.port))" 'FAIL' "Not ready: $($_.Exception.Message). See logs/windows-services/$($s.id).err.log" }
}
$frontendPort = if ($cfg['EIF_FRONTEND_PORT']) { $cfg['EIF_FRONTEND_PORT'] } else { '3000' }
try { $r = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$frontendPort/" -TimeoutSec 20; Add-Result 'Verify' "Frontend ($frontendPort)" 'PASS' "http://127.0.0.1:$frontendPort" }
catch { Add-Result 'Verify' "Frontend ($frontendPort)" 'FAIL' $_.Exception.Message }
$viewer = if ($cfg['COEM_VIEWER_URL']) { $cfg['COEM_VIEWER_URL'] } else { 'http://127.0.0.1:8190' }
try { [void](Invoke-WebRequest -UseBasicParsing $viewer -TimeoutSec 15); Add-Result 'Verify' 'Rule viewer' 'PASS' $viewer }
catch { Add-Result 'Verify' 'Rule viewer' 'WARN' "$viewer not reachable. Start it: manage-module.ps1 -Action Start" }
Add-Result 'Verify' 'Business acceptance (INSTALLATION.md 3.1, checks 1-5)' 'WARN' 'Manual: run in the browser after this report.'

$fails = Write-Report
exit $(if ($fails) { 1 } else { 0 })
