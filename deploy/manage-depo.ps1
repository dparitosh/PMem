<# .SYNOPSIS Starts or stops an installed EIF Windows deployment. #>
[CmdletBinding()]
param(
  [Parameter(Mandatory=$true)][ValidateSet('Start','Stop','Restart')][string]$Action,
  [string]$EnvFile = '.env.local',
  [ValidateSet('Bootstrap','Production')][string]$Profile = 'Production',
  [switch]$SkipPostgres,
  [switch]$SkipFrontend,
  [switch]$SkipBaselineProvisioning,
  [switch]$ElevatedRetry
)
$ErrorActionPreference = 'Stop'
$DepoRoot = Split-Path -Parent $PSScriptRoot  # deploy/ lives under the release root
# Direct PowerShell invocation must protect nested release helpers too.
# This changes only this process; enforced organization policy remains authoritative.
if ((Get-ExecutionPolicy) -ne 'Bypass') {
  try { Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force -ErrorAction Stop }
  catch { throw 'PowerShell policy blocked setup. Run deploy/Setup-DEPO.cmd from the release root. If organization Group Policy enforces signing, use an approved signed release or contact your administrator; machine policy was not changed.' }
  if ((Get-ExecutionPolicy) -ne 'Bypass') {
    throw 'Process execution-policy bypass is overridden by organization policy. Use an approved signed release; machine policy was not changed.'
  }
}

. (Join-Path $DepoRoot 'deploy/infra/windows/native-install-command.ps1')
Invoke-DepoLoggedAction -Root $DepoRoot -Name ('manage-'+$Action) -AuditEnvFile $EnvFile -Action {
. (Join-Path $DepoRoot 'deploy/infra/windows/process-control.ps1')
$visibilityParameters = @{Root=$DepoRoot;Action=$Action;EnvFile=$EnvFile;Profile=$Profile;ElevatedRetry=$ElevatedRetry}
foreach($name in @('SkipPostgres','SkipFrontend','SkipBaselineProvisioning')) {
  if(Get-Variable -Name $name -ValueOnly){$visibilityParameters[$name]=$true}
}
if(Invoke-DepoVisibleManagement @visibilityParameters){return}
function Invoke-ManagedStep([string]$Script,[hashtable]$Parameters=@{}) {
  $global:LASTEXITCODE=0
  & $Script @Parameters
  if($LASTEXITCODE -ne 0){throw "EIF $Action failed; subsequent steps were not run."}
}
foreach($phase in $(if($Action -eq 'Restart'){@('Stop','Start')}else{@($Action)})) {
  if($phase -eq 'Stop' -and -not $SkipFrontend){Invoke-ManagedStep (Join-Path $DepoRoot 'deploy/infra/windows/stop-depo-frontend.ps1')}
  $parameters=@{Action=$phase;EnvFile=$EnvFile;Profile=$Profile}
  if($SkipPostgres){$parameters.SkipPostgres=$true}
  if($SkipBaselineProvisioning){$parameters.SkipBaselineProvisioning=$true}
  Invoke-ManagedStep (Join-Path $DepoRoot 'deploy/infra/deployment/invoke-depo-lifecycle.ps1') $parameters
  if($phase -eq 'Start' -and -not $SkipFrontend){Invoke-ManagedStep (Join-Path $DepoRoot 'deploy/infra/windows/start-depo-frontend.ps1') @{EnvFile=$EnvFile}}
}
Write-Host "EIF $Action completed. Database servers were not stopped."

}
