[CmdletBinding()]
param(
  [string]$EnvFile = '.env.local',
  [string]$Schema,
  [switch]$Execute,
  [string]$ConfirmTarget
)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
. (Join-Path $root 'deploy/infra/windows/runtime-config.ps1')
$values = Read-DepoEnvironment -Root $root -EnvFile $EnvFile
if (-not $Schema) { $Schema = if ($values['DEPO_DATABASE_SCHEMA']) { $values['DEPO_DATABASE_SCHEMA'] } else { 'eif' } }
$python = Join-Path $root 'backend/.dt_venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw 'Install the EIF backend runtime before preparing the PostgreSQL schema.' }
$arguments = @('-m', 'backend.depo_platform.reset_eif_schema', '--schema', $Schema)
if ($Execute) {
  if (-not $ConfirmTarget) { throw 'Review the preview and supply the exact database/schema as -ConfirmTarget.' }
  $arguments += @('--execute', '--confirm-target', $ConfirmTarget)
}
$original = @{}
try {
  foreach ($entry in $values.GetEnumerator()) {
    $name = [string]$entry.Key
    $original[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, [string]$entry.Value, 'Process')
  }
  Push-Location $root
  try { & $python @arguments } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { throw 'EIF schema operation failed. No partial schema reset was committed.' }
} finally {
  foreach ($name in $original.Keys) { [Environment]::SetEnvironmentVariable($name, $original[$name], 'Process') }
}
