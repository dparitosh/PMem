# Generates every Engineering ODS demo investigation offline. Calls no service and writes no credentials.
# Usage (from this folder):  powershell -ExecutionPolicy Bypass -File .\generate-demo-investigations.ps1 -Python '.\.venv\Scripts\python.exe'
param(
    [string]$Python = 'python',
    [string[]]$Configs = @('config.example.json', 'config.2026-12-08.json')
)

$ErrorActionPreference = 'Stop'
Set-Location -Path $PSScriptRoot

foreach ($config in $Configs) {
    if (-not (Test-Path -LiteralPath $config)) { throw "Config not found: $config" }
    $output = Join-Path $PSScriptRoot ((Get-Content -LiteralPath $config -Raw | ConvertFrom-Json).output)
    if (Test-Path -LiteralPath (Join-Path $output 'load-state.json')) {
        # A registered output is never overwritten. Use a new output folder for a new version.
        Write-Host "Skipped ${config}: ${output} already has registration state."
        continue
    }
    Write-Host "Generating from $config"
    & $Python eif_ods.py --config $config generate
    if ($LASTEXITCODE -ne 0) { throw "Generation failed for $config." }
}
Write-Host 'Done. Register each output separately with: eif_ods.py --config <config> register'
