# Answers the guided Setup questions as a new user would, in an isolated folder, and checks the .env.local it creates.
# No database, service or customer file is touched.
$ErrorActionPreference = 'Stop'
$release = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$tokens = $null; $errors = $null
$tree = [Management.Automation.Language.Parser]::ParseFile((Join-Path $PSScriptRoot 'setup-eif.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw 'Setup syntax failed' }
foreach ($name in @('Read-SetupValue','Read-SetupSecret','Read-SetupModelSettings','ConvertTo-SetupEnvironmentValue')) {
  $function = $tree.Find({param($node) $node -is [Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name}, $true)
  . ([scriptblock]::Create($function.Extent.Text))
}
$questions = $tree.Find({param($node) $node -is [Management.Automation.Language.IfStatementAst] -and $node.Clauses[0].Item1.Extent.Text -eq '-not (Test-Path -LiteralPath $envPath)'}, $true)
. (Join-Path $PSScriptRoot 'runtime-config.ps1')
$global:setupAsked = New-Object System.Collections.Generic.List[string]
$global:setupAnswers = @{}
function Read-Host([string]$Prompt, [switch]$AsSecureString) {
  $global:setupAsked.Add($Prompt)
  $match = $global:setupAnswers.Keys | Where-Object { $Prompt -like "$_*" } | Select-Object -First 1
  $answer = if ($match) { $global:setupAnswers[$match] } else { '' }
  if (-not $AsSecureString) { return $answer }
  $secure = New-Object Security.SecureString; foreach ($c in $answer.ToCharArray()) { $secure.AppendChar($c) }; return $secure
}
function Invoke-Questions([hashtable]$Answers) {
  $global:setupAnswers = $Answers; $global:setupAsked.Clear()
  $root = Join-Path $release ('.release-test-tmp/questions-' + [guid]::NewGuid().ToString('N'))
  try {
    foreach ($relative in @('deploy/infra/deployment/new-eif-deployment-config.ps1','deploy/infra/deployment/set-eif-admin-key.ps1','deploy/infra/windows/runtime-config.ps1','config/deployment.env.example')) {
      New-Item -ItemType Directory -Force -Path (Split-Path (Join-Path $root $relative)) | Out-Null
      Copy-Item -LiteralPath (Join-Path $release $relative) -Destination (Join-Path $root $relative)
    }
    $envPath = Join-Path $root '.env.local'
    . ([scriptblock]::Create($questions.Extent.Text)) | Out-Null
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $release 'deploy/infra/windows/check-eif-settings.ps1') -EnvFile $envPath | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Setup created settings that the settings check rejects.' }
    & (Join-Path $release 'deploy/infra/deployment/test-eif-deployment.ps1') -EnvFile $envPath -Profile Production -SkipEndpointChecks | Out-Null
    return @{Values=(Read-EifEnvironment -Root $root -EnvFile $envPath); Text=[IO.File]::ReadAllText($envPath)}
  } finally { if (Test-Path -LiteralPath $root) { Remove-Item -LiteralPath $root -Recurse -Force } }
}
$passwords = @{'Database password'='p@ss word#1'; 'Neo4j password'='graph fixture'}
try {
  # 1. Enter on every question except the two passwords: this computer, no language model.
  $plain = Invoke-Questions $passwords
  if ($plain.Values.EIF_DATABASE_SCHEMA -ne 'eif' -or $plain.Values.EIF_DATABASE_URL -notlike '*p%40ss%20word%231@127.0.0.1:5432/eif?*' -or $plain.Values.COMPANION_LLM_ENABLED -ne 'false' -or $plain.Values.EIF_BROWSER_AUTH_MODE -ne 'local') { throw 'Default answers produced wrong settings.' }
  # 2. Another schema and Ollama behind a gateway.
  $ollama = Invoke-Questions ($passwords + @{'Schema inside'='eif_prod'; 'Language model'='1'; 'Ollama address'='https://gateway.example/ollama/'; 'Gateway key'='fixture-key'})
  $v = $ollama.Values
  if ($v.EIF_DATABASE_SCHEMA -ne 'eif_prod' -or $v.OLLAMA_BASE_URL -ne 'https://gateway.example/ollama' -or $v.OLLAMA_API_KEY -ne 'fixture-key' -or $v.OLLAMA_DISCOVERY_ENABLED -ne 'false' -or $v.OLLAMA_NUM_CTX -ne '8192' -or $v.AGENTIC_MODEL_CONTEXT_TOKENS -ne '32768' -or $v.COMPANION_LLM_ENABLED -ne 'true') { throw 'Ollama answers produced wrong settings.' }
  # 3. A cloud provider switches its commented lines on in place, below their explanation.
  $cloud = Invoke-Questions ($passwords + @{'Language model'='2'; 'Model id'='fixture-model'; 'API key'='fixture-key'})
  if ($cloud.Values.USE_LLM -ne 'openai' -or $cloud.Values.OPENAI_MODEL -ne 'fixture-model' -or $cloud.Values.EMBEDDING_VECTOR_DIMENSIONS -ne '1536' -or $cloud.Text -notmatch '(?m)^# Enter: From your OpenAI account[^\n]*\n(# [^\n]*\n)*OPENAI_API_KEY=') { throw 'Cloud answers produced wrong settings.' }
  # 4. A remote database without a decision on encryption keeps encryption on.
  $remote = Invoke-Questions ($passwords + @{'PostgreSQL host'='db.example'; 'Neo4j address'='bolt+s://graph.example:7687'})
  if ($remote.Values.EIF_DATABASE_URL -notlike '*sslmode=require' -or $remote.Values.NEO4J_TLS_MODE -ne 'required') { throw 'Remote connections are not encrypted by default.' }
  $stopped = $false
  try { Invoke-Questions ($passwords + @{'Schema inside'='Bad Name'}) | Out-Null } catch { $stopped = $_.Exception.Message -like 'Invalid schema name*' }
  if (-not $stopped) { throw 'An invalid schema name was accepted.' }
  Write-Host 'PASS: Setup answers (defaults, own schema, Ollama gateway, cloud model, remote encrypted servers) produce complete, valid settings.'
} finally { Remove-Variable setupAsked,setupAnswers -Scope Global -ErrorAction SilentlyContinue }
