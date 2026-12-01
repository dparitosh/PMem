# No downloads, subprocess installation or database access. Run in a fresh shell.
$ErrorActionPreference = 'Stop'
# The test copies the installer to an isolated directory. Keep the test usable
# on customer machines where locally copied PowerShell files are blocked by the
# effective execution policy; this setting applies only to this process.
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$testParent = Join-Path $root '.release-test-tmp'
$testRoot = Join-Path $testParent ('install-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Force -Path (Join-Path $testRoot 'deploy/infra/windows'), (Join-Path $testRoot 'frontend'), (Join-Path $testRoot 'backend') | Out-Null
function TestPython {
  if ($args[0] -ne '-c') { throw 'Unexpected Python installation attempted.' }
  $global:LASTEXITCODE = 0
  if ($args[1] -like '*sys.maxsize*') { return $global:depoTestPythonBits }
  $global:depoTestPythonVersion
}
function node {
  if ($args[0] -ne '--version') { throw 'Unexpected Node execution.' }
  $global:LASTEXITCODE = 0
  $global:depoTestNodeVersion
}
function npm.cmd {
  if ($args[0] -ne '--version') { throw 'Unexpected npm installation attempted.' }
  $global:LASTEXITCODE = 0
  $global:depoTestNpmVersion
}
function Assert-Rejected([string]$Expected) {
  $message = ''
  try { & $script:installer -Python TestPython -CheckPrerequisites } catch { $message = $_.Exception.Message }
  if ($message -notlike "*$Expected*") { throw "Expected rejection containing '$Expected'; received '$message'." }
}
try {
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'deploy/install-depo.ps1') -Destination (Join-Path $testRoot 'deploy/infra/windows')
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'native-install-command.ps1') -Destination (Join-Path $testRoot 'deploy/infra/windows')
  # Isolate OS inspection and executable discovery, while exercising the real
  # installer's version/lock checks. No dependency installation is permitted.
  Set-Content -LiteralPath (Join-Path $testRoot 'deploy/infra/windows/deployment-process-guards.ps1') -Value 'function Assert-DepoWindowsManagementAccess {}'
  Set-Content -LiteralPath (Join-Path $testRoot 'deploy/infra/windows/runtime-config.ps1') -Value @'
function Read-DepoEnvironment { @{} }
function Get-DepoNodeRuntime {
  if ([version]$global:depoTestNodeVersion.TrimStart('v') -lt [version]'24.0.0') { throw 'Node.js 24 or newer is required.' }
  @{ Directory=$PSScriptRoot; Version=$global:depoTestNodeVersion; Npm='npm.cmd' }
}
'@
  Set-Content -LiteralPath (Join-Path $testRoot 'frontend/package-lock.json') -Value '{}'
  Set-Content -LiteralPath (Join-Path $testRoot 'backend/requirements-lock.txt') -Value ('example==1.0 --hash=sha256:' + ('a' * 64))
  $script:installer = Join-Path $testRoot 'deploy/infra/windows/install-depo.ps1'
  $global:depoTestPythonVersion = '3.12.12'
  $global:depoTestPythonBits = '64'
  $global:depoTestNodeVersion = 'v24.0.0'
  $global:depoTestNpmVersion = '10.2.0'
  & $script:installer -Python TestPython -CheckPrerequisites -Development
  $global:depoTestPythonVersion = '3.11.9'
  Assert-Rejected 'CPython 3.12'
  $global:depoTestPythonVersion = '3.12.12'
  $global:depoTestPythonBits = '32'
  Assert-Rejected '64-bit CPython'
  $global:depoTestPythonBits = '64'
  $global:depoTestNodeVersion = 'v20.0.0'
  Assert-Rejected 'Node.js 24'
  $global:depoTestNodeVersion = 'v24.0.0'
  $global:depoTestNpmVersion = '10.1.0'
  Assert-Rejected 'npm 10.2'
  # Backend-only checking must not require a compatible frontend runtime.
  & $script:installer -Python TestPython -CheckPrerequisites -SkipFrontend
  $global:depoTestNpmVersion = '10.2.0'
  Remove-Item -LiteralPath (Join-Path $testRoot 'frontend/package-lock.json')
  Assert-Rejected 'Missing frontend/package-lock.json'
  if (Test-Path -LiteralPath (Join-Path $testRoot 'backend/.dt_venv')) { throw 'Check-only mode created an environment.' }
  Write-Output 'PASS: prerequisite acceptance, old Python/Node/npm rejection, backend-only mode, missing lockfile and no installation side effects.'
} finally {
  $resolved = (Resolve-Path -LiteralPath $testRoot).Path
  if (-not $resolved.StartsWith([IO.Path]::GetFullPath($testParent) + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) { throw 'Unsafe test cleanup path.' }
  Remove-Item -LiteralPath $resolved -Recurse -Force
}
