param(
  [string]$OutputPath = ".env.local",
  [ValidateSet("token", "entra", "disabled")][string]$AuthMode = "token",
  [switch]$ConfirmInsecureLocalDemo,
  [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$template = Join-Path $root "config\deployment.env.example"
$target = if ([System.IO.Path]::IsPathRooted($OutputPath)) { $OutputPath } else { Join-Path $root $OutputPath }
$target = [IO.Path]::GetFullPath($target)
if ([IO.Path]::GetFileName($target) -ne '.env.local' -or -not $target.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
  throw 'OutputPath must be a .env.local file inside the deployment directory so all generated keys are protected consistently.'
}
if (-not (Test-Path $template)) { throw "Missing deployment configuration template: $template" }
if ((Test-Path $target) -and -not $Force) { throw "Refusing to overwrite existing configuration: $target. Use -Force only after preserving customer secrets." }
if ($AuthMode -eq "disabled" -and -not $ConfirmInsecureLocalDemo) {
  throw "Disabled authentication requires -ConfirmInsecureLocalDemo and is restricted to loopback-only local demonstrations."
}
Copy-Item -LiteralPath $template -Destination $target -Force
function New-DeploymentSecret {
  $bytes = New-Object byte[] 48
  [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
  return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}
$content = Get-Content -LiteralPath $target -Raw
$content = $content -replace '(?m)^AUTH_MODE=.*$', "AUTH_MODE=$AuthMode"
$content = [regex]::Replace($content, '(?m)^(?<key>[A-Z0-9_]*TOKEN)=<[^>\r\n]+>\r?$', {
  param($match)
  "$($match.Groups['key'].Value)=$(New-DeploymentSecret)"
})
if ($AuthMode -eq "disabled") {
  $content = $content -replace '(?m)^DEPO_ALLOW_INSECURE_LOCAL_AUTH=.*$', 'DEPO_ALLOW_INSECURE_LOCAL_AUTH=true'
  $content = $content -replace '(?m)^DEPO_SERVICE_HOST=.*$', 'DEPO_SERVICE_HOST=127.0.0.1'
  # Browser origins remain customer-managed in the generated environment.
}
if ($AuthMode -ne 'token') {
  $content = $content -replace '(?m)^DEPO_ROUTING_MODE=.*$', 'DEPO_ROUTING_MODE='
}
Set-Content -LiteralPath $target -Value $content -NoNewline
if ([IO.Path]::GetFileName($target) -eq '.env.local') {
  & (Join-Path $PSScriptRoot 'set-depo-admin-key.ps1') -EnvFile $OutputPath
}
Write-Host "Created $target with generated bootstrap secrets. Set database and graph credentials before starting services. Secrets were not printed."
