# Shared configuration reader. Never prints values or changes machine environment.
function Get-EifReadinessProbeTimeoutSeconds([hashtable]$Values) {
  $seconds = 3.0
  $raw = [string]$Values['EIF_READINESS_TIMEOUT_SECONDS']
  if (-not [string]::IsNullOrWhiteSpace($raw)) {
    if (-not [double]::TryParse($raw, [Globalization.NumberStyles]::Float, [Globalization.CultureInfo]::InvariantCulture, [ref]$seconds) -or
        [double]::IsNaN($seconds) -or [double]::IsInfinity($seconds) -or $seconds -lt 1 -or $seconds -gt 30) {
      throw 'EIF_READINESS_TIMEOUT_SECONDS must be between 1 and 30 seconds.'
    }
  }
  # PostgreSQL connect/query and Neo4j connectivity/acquisition/query, plus margin.
  return [int][Math]::Ceiling(5 * $seconds + 5)
}

function Assert-EifIngestionConfiguration([hashtable]$Values, [string]$EnvPath = '', [hashtable]$LineNumbers = @{}) {
  foreach ($name in @('EIF_MAX_INGEST_BYTES','SYSML_V2_MAX_SNAPSHOT_BYTES')) {
    if (-not $Values.ContainsKey($name)) { continue } # Python supplies the documented defaults.
    $raw = ([string]$Values[$name]).Trim()
    $limit = [long]0
    if ($raw -notmatch '^\+?[0-9]+$' -or -not [long]::TryParse($raw, [ref]$limit) -or $limit -le 0) {
      $location = if ($EnvPath) { " in '$EnvPath'" } else { '' }
      if ($LineNumbers.ContainsKey($name)) { $location += " at line $($LineNumbers[$name])" }
      throw "$name must be a positive integer byte count (digits only, at most 9223372036854775807)$location. Remove units or appended console commands. The value is intentionally hidden."
    }
  }
}

function Read-EifEnvironment([string]$Root, [string]$EnvFile) {
  $path = if ([IO.Path]::IsPathRooted($EnvFile)) { $EnvFile } else { Join-Path $Root $EnvFile }
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing environment file: $path" }
  $seen = @{}
  $firstLines = @{}
  $lineNumber = 0
  foreach ($line in Get-Content -LiteralPath $path -Encoding UTF8) {
    $lineNumber++
    if ($lineNumber -eq 1) { $line = $line.TrimStart([char]0xFEFF) }
    if ($line -match '^\s*(?:#.*)?$') { continue }
    if ($line -notmatch '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
      throw "Invalid environment entry in '$path' at line ${lineNumber}. Use KEY=value; remove PowerShell commands, JSON, Markdown fences and wrapped value lines. The value is intentionally hidden."
    }
    $key = $matches[1]; $value = $matches[2].Trim()
    if ($value.StartsWith('"') -or $value.StartsWith("'")) {
      $quote = $value.Substring(0, 1)
      # Quotes are literal delimiters; never expand variables, escapes or code.
      $closingQuote = $value.LastIndexOf($quote)
      if ($closingQuote -lt 1 -or $value.Substring($closingQuote + 1).Trim() -notmatch '^(?:#.*)?$') {
        throw "Invalid quoted value for $key in '$path' at line ${lineNumber}. Close the quote on the same line. The value is intentionally hidden."
      }
      $value = $value.Substring(1, $closingQuote - 1)
    } else {
      # A hash without preceding whitespace belongs to the value (e.g. a URL).
      $value = ($value -replace '\s+#.*$', '').TrimEnd()
    }
    if ($seen.ContainsKey($key)) {
      if ([string]::Equals([string]$seen[$key], $value, [StringComparison]::Ordinal)) {
        Write-Warning "Repeated identical environment setting: $key in '$path' at lines $($firstLines[$key]) and ${lineNumber}; using the single unchanged value. Remove the extra entry when convenient."
        continue
      }
      throw "Conflicting duplicate environment setting: $key in '$path' at lines $($firstLines[$key]) and ${lineNumber}. Keep one intended value. Values are intentionally hidden."
    }
    $seen[$key] = $value
    $firstLines[$key] = $lineNumber
  }
  # Settings were renamed from DEPO_* to EIF_*. Accept old names until migrate-eif-settings.py rewrites the file.
  $legacy = @($seen.Keys | Where-Object { $_ -like 'DEPO_*' })
  foreach ($old in $legacy) {
    $new = 'EIF_' + $old.Substring(5)
    if (-not $seen.ContainsKey($new)) { $seen[$new] = $seen[$old]; $firstLines[$new] = $firstLines[$old] }
    $seen.Remove($old); $firstLines.Remove($old)
  }
  if ($legacy.Count) { Write-Warning ("'$path' uses $($legacy.Count) former DEPO_* setting name(s); they are read as EIF_*. Rename them with: python deploy/infra/deployment/migrate-eif-settings.py") }
  Assert-EifIngestionConfiguration -Values $seen -EnvPath $path -LineNumbers $firstLines
  if ($seen['EIF_SERVICE_RUNTIME_MODE'] -and $seen['EIF_SERVICE_RUNTIME_MODE'] -notin @('shared','isolated')) {
    throw 'EIF_SERVICE_RUNTIME_MODE must be shared or isolated.'
  }
  return $seen
}

function Resolve-EifRouting([hashtable]$Values) {
  $mode = [string]$Values['EIF_ROUTING_MODE']
  $result = @{}
  if (-not $mode) { return $result } # Preserve existing explicit deployments.
  $mode = $mode.Trim().ToLowerInvariant()
  if ($mode -notin @('local','gateway')) { throw 'EIF_ROUTING_MODE must be local or gateway.' }
  if ($mode -eq 'local' -and $Values['AUTH_MODE'] -ne 'token') { throw 'Local routing requires AUTH_MODE=token.' }
  $hostName = if ($Values['EIF_LOCAL_SERVICE_HOST']) { $Values['EIF_LOCAL_SERVICE_HOST'] } elseif ($Values['EIF_SERVICE_HOST'] -and $Values['EIF_SERVICE_HOST'] -notin @('0.0.0.0','::')) { $Values['EIF_SERVICE_HOST'] } else { '127.0.0.1' }
  if ($mode -eq 'local' -and ($hostName -notmatch '^[A-Za-z0-9.-]+$' -or $hostName -in @('0.0.0.0','*'))) { throw 'EIF_LOCAL_SERVICE_HOST must be a reachable IPv4 address or hostname without a port.' }
  $base = [string]$Values['EIF_API_GATEWAY_URL']
  if ($mode -eq 'gateway') {
    $uri = $null
    if (-not [Uri]::TryCreate($base, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -notin @('http','https') -or -not $uri.Host -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $base -match '[<>\s\\]' -or $base -notmatch '^https?://[^/]') { throw 'EIF_API_GATEWAY_URL must be a completed HTTP or HTTPS gateway base URL without credentials, query or fragment.' }
    $base = $base.TrimEnd('/')
    if ($Values['AUTH_MODE'] -eq 'entra' -and $uri.Scheme -ne 'https') { throw 'Entra gateway routing requires HTTPS.' }
  }
  $result['VITE_API_GATEWAY_URL'] = if ($mode -eq 'gateway') { $base } else { '' }
  $result['VITE_BACKEND_URL'] = ''
  # Local routing assigns consecutive ports from this base (default 8010), so a second
  # installation on the same host can use its own range without colliding.
  $basePort = 8010
  if ($Values['EIF_LOCAL_SERVICE_BASE_PORT']) {
    if (-not [int]::TryParse([string]$Values['EIF_LOCAL_SERVICE_BASE_PORT'], [ref]$basePort) -or $basePort -lt 1024 -or $basePort -gt 65520) { throw 'EIF_LOCAL_SERVICE_BASE_PORT must be an integer from 1024 to 65520.' }
  }
  $names = @('QIF','ONTOLOGY','AGENTIC','GRAPH','INGESTION','OSLC','CATALOG','DATA_PRODUCT','CEIM','DATA_PIPELINE')
  $paths = @('qif','ontology','agentic','graph','ingestion','oslc','catalog','data-products','ceim','data-pipeline')
  for ($i = 0; $i -lt $names.Count; $i++) {
    $path = if ($Values["EIF_GATEWAY_$($names[$i])_PATH"]) { [string]$Values["EIF_GATEWAY_$($names[$i])_PATH"] } else { $paths[$i] }
    if ($mode -eq 'gateway' -and ($path -notmatch '^[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*$' -or $path -match '(^|/)api/v1$')) { throw "Invalid gateway path for $($names[$i]); use relative segments without /api/v1." }
    $url = if ($mode -eq 'local') { "http://${hostName}:$($basePort + $i)" } else { "$base/$path" }
    $result["VITE_$($names[$i])_SERVICE_URL"] = $url
    $key = if ($names[$i] -eq 'CATALOG') { 'DATA_CATALOG_URL' } else { "$($names[$i])_SERVICE_URL" }
    $result[$key] = "$url/api/v1"
  }
  return $result
}

# Local routing assigns each service base+index (see Resolve-EifRouting). Apply the same ports to the
# service manifest so launchers and probes bind and check what the browser and peers are configured to call.
function Set-EifLocalServicePorts($Manifest, $Values) {
  $mode = ([string]$Values['EIF_ROUTING_MODE']).Trim().ToLowerInvariant()
  if ($mode -ne 'local') { return $Manifest }
  # Must match Resolve-EifRouting, which uses 8010 when no base port is configured.
  $basePort = if ($Values['EIF_LOCAL_SERVICE_BASE_PORT']) { [int]$Values['EIF_LOCAL_SERVICE_BASE_PORT'] } else { 8010 }
  $order = @('schema-sets','ontology','agentic','graph','ingestion','oslc','catalog','data-products','ceim','data-pipeline')
  foreach ($service in $Manifest.services) {
    $index = [array]::IndexOf($order, [string]$service.id)
    if ($index -ge 0) { $service.port = $basePort + $index }
  }
  return $Manifest
}

function Write-EifBrowserRouting([string]$Root, [string]$EnvFile = '.env.local') {
  $values = Read-EifEnvironment $Root $EnvFile
  $routing = Resolve-EifRouting $values
  $browser = @{}
  foreach ($key in $routing.Keys) { if ($key.StartsWith('VITE_')) { $browser[$key] = $routing[$key] } }
  $dist = Join-Path $Root 'frontend/dist'
  if (-not (Test-Path -LiteralPath $dist -PathType Container)) { throw 'Build the frontend before writing runtime routing.' }
  $json = ConvertTo-Json -InputObject $browser -Compress
  $target = Join-Path $dist 'eif-runtime-config.js'
  $temporary = Join-Path $dist ('eif-routing-' + [guid]::NewGuid().ToString('N') + '.tmp')
  $backup = $temporary + '.bak'
  try {
    [IO.File]::WriteAllText($temporary, "window.EIF_RUNTIME_CONFIG = $json;", (New-Object Text.UTF8Encoding($false)))
    if (Test-Path -LiteralPath $target) { [IO.File]::Replace($temporary, $target, $backup) } else { [IO.File]::Move($temporary, $target) }
  } finally {
    foreach ($leftover in @($temporary, $backup)) { if (Test-Path -LiteralPath $leftover) { Remove-Item -LiteralPath $leftover -Force } }
  }
  if ((Get-Item -LiteralPath (Join-Path $dist 'eif-runtime-config.js')).Length -eq 0) { throw 'Runtime routing file is empty.' }
}

function Get-EifNeo4jAliases {
  return @{
    NEO4J_URI = @('NEO4J_URL')
    NEO4J_USER = @('NEO4J_USERNAME')
    NEO4J_PASS = @('NEO4J_PASSWORD')
  }
}

function Resolve-EifNeo4jConfiguration([hashtable]$Values) {
  $resolved = @{}
  $aliases = Get-EifNeo4jAliases
  foreach ($canonical in $aliases.Keys) {
    $selected = $null
    $selectedName = ''
    foreach ($name in (@($canonical) + $aliases[$canonical])) {
      $candidate = [string]$Values[$name]
      if ([string]::IsNullOrWhiteSpace($candidate) -or $candidate -match '<.*>' -or
          ($canonical -eq 'NEO4J_URI' -and $candidate -match 'your-neo4j-instance')) { continue }
      if ($canonical -ne 'NEO4J_PASS') { $candidate = $candidate.Trim() }
      if ($null -ne $selected -and -not [string]::Equals($selected, $candidate, [StringComparison]::Ordinal)) {
        throw "Conflicting Neo4j aliases: $selectedName and $name. Keep one setting or identical values. Values are intentionally hidden."
      }
      $selected = $candidate
      $selectedName = $name
    }
    if ($null -ne $selected) { $resolved[$canonical] = $selected }
  }
  return $resolved
}

# EIF's own addresses follow EIF_SERVICE_HOST (the address the services listen on) and EIF_LOCAL_SERVICE_BASE_PORT.
# A setting that is missing or empty gets the derived value; a filled-in setting always wins. Same rules as
# backend/eif_platform/service_urls.py.
function Resolve-EifOwnAddresses([hashtable]$Values) {
  $result = @{}
  $basePort = 8010
  if ($Values['EIF_LOCAL_SERVICE_BASE_PORT']) { [void][int]::TryParse([string]$Values['EIF_LOCAL_SERVICE_BASE_PORT'], [ref]$basePort) }
  $wrap = { param([string]$HostName) if ($HostName.Contains(':') -and -not $HostName.StartsWith('[')) { '[' + $HostName + ']' } else { $HostName } }
  $peer = ([string]$Values['EIF_SERVICE_HOST']).Trim()
  if (-not $peer -or $peer -in @('0.0.0.0','::','*')) { $peer = '127.0.0.1' }
  $public = ([string]$Values['EIF_LOCAL_SERVICE_HOST']).Trim()
  if (-not $public) { $public = $peer }
  foreach ($entry in @(@('EIF_PLM_DATA_BASE', $peer, 9), @('EIF_AGENTIC_BASE', $peer, 2), @('EIF_OSLC_BASE', $peer, 5), @('OSLC_BASE_URL', $public, 5))) {
    if ($entry[0] -eq 'OSLC_BASE_URL' -and ([string]$Values['EIF_ROUTING_MODE']).Trim().ToLowerInvariant() -eq 'gateway') { continue }
    if (-not ([string]$Values[$entry[0]]).Trim()) { $result[$entry[0]] = 'http://' + (& $wrap $entry[1]) + ':' + ($basePort + $entry[2]) }
  }
  return $result
}

function Import-EifEnvironment([string]$Root, [string]$EnvFile) {
  $values = Read-EifEnvironment -Root $Root -EnvFile $EnvFile
  # Resolve everything before changing the process environment. Invalid aliases
  # or routing must not leave a partially imported deployment.
  $neo4j = Resolve-EifNeo4jConfiguration $values
  $routing = Resolve-EifRouting $values
  $previousNames = @()
  $tracked = [Environment]::GetEnvironmentVariable('EIF_IMPORTED_ENV_KEYS', 'Process')
  if ($tracked) {
    # Windows PowerShell emits a JSON array as one pipeline object. Assign it
    # directly so foreach sees its names rather than a nested array.
    try { $previousNames = ConvertFrom-Json -InputObject $tracked } catch { throw 'Invalid environment import bookkeeping. Open a fresh PowerShell session.' }
  }
  foreach ($limitName in @('EIF_MAX_INGEST_BYTES','SYSML_V2_MAX_SNAPSHOT_BYTES','EIF_SERVICE_RUNTIME_MODE')) {
    if (-not $values.ContainsKey($limitName)) { [Environment]::SetEnvironmentVariable($limitName, $null, 'Process') }
  }
  # These aliases are one setting. Clear a previously imported alias when the
  # selected file explicitly configures the other, so Python cannot prefer it.
  if ($values.ContainsKey('EIF_DATABASE_URL') -or $values.ContainsKey('DATABASE_URL')) {
    foreach ($databaseKey in @('EIF_DATABASE_URL','DATABASE_URL')) {
      if (-not $values.ContainsKey($databaseKey)) { [Environment]::SetEnvironmentVariable($databaseKey, $null, 'Process') }
    }
  }
  $aliases = Get-EifNeo4jAliases
  foreach ($canonical in $aliases.Keys) {
    $names = @($canonical) + $aliases[$canonical]
    if (@($names | Where-Object { $values.ContainsKey($_) }).Count) {
      foreach ($name in $names) {
        [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        $values.Remove($name)
      }
    }
  }
  foreach ($key in $neo4j.Keys) { $values[$key] = $neo4j[$key] }
  foreach ($key in $routing.Keys) { $values[$key] = $routing[$key] }
  $own = Resolve-EifOwnAddresses $values
  foreach ($key in $own.Keys) { $values[$key] = $own[$key] }
  # Track names, never values, across dot-sourced helpers and child scripts.
  # An omitted setting in the next selected file must return to its default.
  foreach ($name in $previousNames) {
    if ($name -is [string] -and $name -match '^[A-Za-z_][A-Za-z0-9_]*$' -and -not $values.ContainsKey($name)) {
      [Environment]::SetEnvironmentVariable($name, $null, 'Process')
    }
  }
  foreach ($key in $values.Keys) { [Environment]::SetEnvironmentVariable($key, $values[$key], 'Process') }
  [Environment]::SetEnvironmentVariable('EIF_IMPORTED_ENV_KEYS', (ConvertTo-Json -InputObject @($values.Keys) -Compress), 'Process')
  [Environment]::SetEnvironmentVariable('EIF_ENV_INJECTED', 'true', 'Process')
}

function Assert-EifNeo4jConfiguration([hashtable]$Values, [switch]$Production) {
  $resolved = Resolve-EifNeo4jConfiguration $Values
  foreach ($key in $resolved.Keys) { $Values[$key] = $resolved[$key] }
  $authMode = if ($Values['NEO4J_AUTH_MODE']) { $Values['NEO4J_AUTH_MODE'].ToLowerInvariant() } else { 'token' }
  $tlsMode = if ($Values['NEO4J_TLS_MODE']) { $Values['NEO4J_TLS_MODE'].ToLowerInvariant() } else { 'required' }
  if ($authMode -notin @('token','none')) { throw 'NEO4J_AUTH_MODE must be token or none.' }
  if ($tlsMode -notin @('required','disabled')) { throw 'NEO4J_TLS_MODE must be required or disabled.' }
  foreach ($key in @('NEO4J_URI','NEO4J_DATABASE')) {
    if ([string]::IsNullOrWhiteSpace([string]$Values[$key]) -or $Values[$key] -match '<.*>' -or
        ($key -eq 'NEO4J_URI' -and $Values[$key] -match 'your-neo4j-instance')) {
      throw "Missing Neo4j setting: $key. Complete the selected deployment environment file; NEO4J_URL is also accepted for the URI. Frontend configuration does not contain database settings."
    }
  }
  if ($authMode -eq 'token') {
    foreach ($key in @('NEO4J_USER','NEO4J_PASS')) { if ([string]::IsNullOrWhiteSpace([string]$Values[$key]) -or $Values[$key] -match '<.*>') { throw "Missing Neo4j setting: $key" } }
  }
  $uri = $null
  if (-not [Uri]::TryCreate($Values.NEO4J_URI, [UriKind]::Absolute, [ref]$uri) -or
      -not $uri.Host -or $uri.UserInfo -or $uri.Query -or $uri.Fragment -or $uri.AbsolutePath -notin @('', '/') -or
      $uri.Scheme -notin @('neo4j','bolt','neo4j+s','bolt+s','neo4j+ssc','bolt+ssc')) {
    throw 'Invalid Neo4j URI. Configure credentials separately from the URI.'
  }
  if ($Production -and $tlsMode -eq 'required' -and $uri.Scheme -notin @('neo4j+s','bolt+s')) {
    throw 'Production TLS mode requires certificate-verified TLS: neo4j+s:// or bolt+s://. For a trusted private on-premises network, explicitly set NEO4J_TLS_MODE=disabled, NEO4J_ENCRYPTED=false and use neo4j:// or bolt://.'
  }
  if ($tlsMode -eq 'disabled') {
    if ($uri.Scheme -notin @('neo4j','bolt')) { throw 'NEO4J_TLS_MODE=disabled requires a non-TLS neo4j:// or bolt:// URI.' }
    if ($Values['NEO4J_ENCRYPTED'] -ne 'false') { throw 'NEO4J_TLS_MODE=disabled requires NEO4J_ENCRYPTED=false.' }
  }
  if ($authMode -eq 'none' -and $uri.Scheme -notin @('neo4j','bolt')) { throw 'NEO4J_AUTH_MODE=none requires a non-TLS neo4j:// or bolt:// URI.' }
}

function Assert-EifOslcConfiguration([hashtable]$Values, [switch]$Required) {
  $baseUrl = [string]$Values['OSLC_BASE_URL']
  if (-not $baseUrl -and -not $Required) { return }
  $uri = $null
  if (-not $baseUrl -or $baseUrl -match '[<>\s\\]' -or $baseUrl -notmatch '^https?://[^/]' -or
      -not [Uri]::TryCreate($baseUrl, [UriKind]::Absolute, [ref]$uri) -or
      $uri.Scheme -notin @('http','https') -or -not $uri.Host -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) {
    throw 'OSLC_BASE_URL must be a completed HTTP or HTTPS API base URL, for example http://10.10.12.21:8015. Do not include credentials, query parameters, fragments or placeholders.'
  }
}

function Assert-EifSparkRuntime([string]$SparkHome, [string]$JavaHome, [string]$HadoopHome, [string]$OutputRoot = $env:EIF_SPARK_OUTPUT_ROOT) {
  foreach ($entry in @(@('EIF_SPARK_HOME',$SparkHome), @('EIF_JAVA_HOME',$JavaHome), @('EIF_HADOOP_HOME',$HadoopHome))) {
    if (-not $entry[1] -or -not [IO.Path]::IsPathRooted($entry[1])) { throw "$($entry[0]) must be an explicit absolute runtime path." }
  }
  foreach ($path in @((Join-Path $SparkHome 'bin/spark-submit.cmd'), (Join-Path $SparkHome 'python/lib/pyspark.zip'), (Join-Path $JavaHome 'bin/java.exe'), (Join-Path $HadoopHome 'bin/winutils.exe'), (Join-Path $HadoopHome 'bin/hadoop.dll'))) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Missing Spark runtime component: $path" }
  }
  if (-not @(Get-ChildItem -LiteralPath (Join-Path $SparkHome 'python/lib') -Filter 'py4j-*-src.zip').Count) { throw 'Spark distribution is missing its matching Py4J archive.' }
  if (-not (Test-Path -LiteralPath (Join-Path $SparkHome 'jars/spark-core_2.13-4.1.2.jar'))) { throw 'Expected the Spark 4.1.2 / Scala 2.13 binary distribution.' }
  $javaRelease = Join-Path $JavaHome 'release'
  if (-not (Test-Path -LiteralPath $javaRelease) -or (Get-Content -LiteralPath $javaRelease -Raw) -notmatch '(?m)^JAVA_VERSION="21(?:\.|"|\+)') { throw 'The release baseline requires JDK 21.' }
  if (-not $OutputRoot -or -not [IO.Path]::IsPathRooted($OutputRoot)) { throw 'EIF_SPARK_OUTPUT_ROOT must be an explicit absolute data path.' }
}

function Assert-EifSparkPostgresConfiguration([hashtable]$Values) {
  if (-not $Values.EIF_DATABASE_URL -or $Values.EIF_DATABASE_URL -match '<.*>') { throw 'EIF_DATABASE_URL is required for Spark PostgreSQL JDBC.' }
  $driver = $Values.EIF_SPARK_POSTGRES_DRIVER_JAR
  if (-not $driver -or -not [IO.Path]::IsPathRooted($driver) -or [IO.Path]::GetExtension($driver) -ne '.jar' -or -not (Test-Path -LiteralPath $driver -PathType Leaf)) {
    throw 'EIF_SPARK_POSTGRES_DRIVER_JAR must be an existing absolute PostgreSQL JDBC .jar path.'
  }
}

function Resolve-EifSparkOptions([hashtable]$Overrides) {
  $EnableSpark = [bool]$Overrides['EnableSpark']
  $EnableNeo4jSparkConnector = [bool]$Overrides['EnableNeo4jSparkConnector']
  $EnablePipelineScheduler = [bool]$Overrides['EnablePipelineScheduler']
  $EnablePostgresSparkConnector = [bool]$Overrides['EnablePostgresSparkConnector']
foreach ($key in @('EIF_SPARK_ENABLED','EIF_SPARK_NEO4J_ENABLED','EIF_SPARK_POSTGRES_ENABLED','EIF_PIPELINE_SCHEDULER_ENABLED')) {
  $value = [Environment]::GetEnvironmentVariable($key, 'Process')
  if ($value -and $value -notin @('true','false')) { throw "Invalid boolean setting: $key" }
}
if (-not $Overrides.ContainsKey('EnableSpark')) { $EnableSpark = $env:EIF_SPARK_ENABLED -eq 'true' }
if (-not $Overrides.ContainsKey('EnableNeo4jSparkConnector')) { $EnableNeo4jSparkConnector = $env:EIF_SPARK_NEO4J_ENABLED -eq 'true' }
if (-not $Overrides.ContainsKey('EnablePipelineScheduler')) { $EnablePipelineScheduler = $env:EIF_PIPELINE_SCHEDULER_ENABLED -eq 'true' }
if (-not $Overrides.ContainsKey('EnablePostgresSparkConnector')) { $EnablePostgresSparkConnector = $env:EIF_SPARK_POSTGRES_ENABLED -eq 'true' }
if (($EnableNeo4jSparkConnector -or $EnablePostgresSparkConnector) -and -not $EnableSpark) { throw 'Spark connectors require Spark enabled.' }
  return @{ EnableSpark = [bool]$EnableSpark; EnableNeo4jSparkConnector = [bool]$EnableNeo4jSparkConnector; EnablePostgresSparkConnector = [bool]$EnablePostgresSparkConnector; EnablePipelineScheduler = [bool]$EnablePipelineScheduler }
}

# All Windows frontend entry points share the same Node.js >=24 contract.
function Test-EifNodeVersion([string]$Version) {
  return ($Version.Trim() -match '^v?(\d+)\.\d+\.\d+$' -and [int]$Matches[1] -ge 24)
}
function Get-EifNodeRuntime([string]$Root, [string]$NodeJsDir='') {
  $candidates=@()
  if ($NodeJsDir) { $candidates=@($NodeJsDir) }
  else {
    foreach($command in @(Get-Command node.exe -All -ErrorAction SilentlyContinue)) { $candidates += Split-Path $command.Source }
    $candidates += Join-Path (Split-Path (Split-Path $Root)) 'NodeJS'
  }
  foreach($folder in @($candidates|Select-Object -Unique)) {
    $node=Join-Path $folder 'node.exe'; $npm=Join-Path $folder 'npm.cmd'
    if(-not(Test-Path -LiteralPath $node -PathType Leaf) -or -not(Test-Path -LiteralPath $npm -PathType Leaf)){continue}
    $version=& $node --version
    if($LASTEXITCODE -eq 0 -and (Test-EifNodeVersion ([string]$version))) {
      return @{Directory=$folder; Node=$node; Npm=$npm; Version=([string]$version).Trim()}
    }
  }
  throw 'Node.js 24 or newer with npm is required. Install a supported version, or set EIF_NODEJS_DIR to its directory. Older Node.js versions are not supported.'
}

# Settings the Windchill auto-pull needs before it can start, by name. Values are never returned or printed;
# a template placeholder counts as missing. Used by Start/Restart and Load-EIF-Demo.cmd.
function Get-EifWindchillMissingSettings {
  $unset = {
    param([string]$Name)
    $value = [string][Environment]::GetEnvironmentVariable($Name)
    return (-not $value.Trim()) -or $value -match 'configure-locally|^<.*>$'
  }
  $missing = @()
  foreach ($name in @('WINDCHILL_MCP_URL', 'EIF_PLM_SOURCE_ID', 'SPEED_EVENT_TOKEN')) {
    if (& $unset $name) { $missing += $name }
  }
  $auth = ([string]$env:WINDCHILL_MCP_AUTH).Trim().ToLowerInvariant()
  if ($auth -eq 'mcp-managed') {
    if ($env:WINDCHILL_MCP_AUTH_ACKNOWLEDGED -ne 'true') { $missing += 'WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true (needed with WINDCHILL_MCP_AUTH=mcp-managed)' }
  } elseif (& $unset 'WINDCHILL_MCP_SERVICE_TOKEN') {
    $missing += 'WINDCHILL_MCP_SERVICE_TOKEN (Windows environment variable), or WINDCHILL_MCP_AUTH=mcp-managed with WINDCHILL_MCP_AUTH_ACKNOWLEDGED=true'
  }
  return $missing
}
