<# .SYNOPSIS Imports the ten manifest services into an existing Azure API Management instance. Does not create the APIM instance, product or subscription keys. See docs/installation/API_GATEWAY_SETUP.md. #>
param(
  [Parameter(Mandatory = $true)][string]$ResourceGroup,
  [Parameter(Mandatory = $true)][string]$SubscriptionId,
  [Parameter(Mandatory = $true)][string]$ApimServiceName,
  [Parameter(Mandatory = $true)][string]$OntologyServiceUrl,
  [Parameter(Mandatory = $true)][string]$GraphServiceUrl,
  [Parameter(Mandatory = $true)][string]$IngestionServiceUrl,
  [Parameter(Mandatory = $true)][string]$OslcServiceUrl,
  [Parameter(Mandatory = $true)][string]$QifServiceUrl,
  [Parameter(Mandatory = $true)][string]$AgenticServiceUrl,
  [Parameter(Mandatory = $true)][string]$CatalogServiceUrl,
  [Parameter(Mandatory = $true)][string]$DataProductsServiceUrl,
  [Parameter(Mandatory = $true)][string]$CeimServiceUrl,
  [Parameter(Mandatory = $true)][string]$DataPipelineServiceUrl,
  [switch]$AllowAnonymous
)

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..\..\..")).Path
$manifestPath = Join-Path $root "deploy\infra\deployment\services.json"
if (-not (Test-Path $manifestPath)) { throw "Deployment service manifest was not found: $manifestPath" }
$manifest = Get-Content -LiteralPath $manifestPath -Raw | ConvertFrom-Json

function Assert-HttpsUrl([string]$Name, [string]$Value) {
  $uri = $null
  if (-not [Uri]::TryCreate($Value, [UriKind]::Absolute, [ref]$uri) -or $uri.Scheme -ne "https" -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) {
    throw "$Name must be an absolute HTTPS URL."
  }
}

Assert-HttpsUrl "OntologyServiceUrl" $OntologyServiceUrl
Assert-HttpsUrl "GraphServiceUrl" $GraphServiceUrl
Assert-HttpsUrl "IngestionServiceUrl" $IngestionServiceUrl
Assert-HttpsUrl "OslcServiceUrl" $OslcServiceUrl
Assert-HttpsUrl "QifServiceUrl" $QifServiceUrl
Assert-HttpsUrl "AgenticServiceUrl" $AgenticServiceUrl
Assert-HttpsUrl "CatalogServiceUrl" $CatalogServiceUrl
Assert-HttpsUrl "DataProductsServiceUrl" $DataProductsServiceUrl
Assert-HttpsUrl "CeimServiceUrl" $CeimServiceUrl
Assert-HttpsUrl "DataPipelineServiceUrl" $DataPipelineServiceUrl

function Remove-EifLegacyApi([string]$ApiId) {
  # APIs registered before the EIF rename used the former id prefix and the same path; APIM rejects a
  # second API on that path, so the former API is deleted first. Its product memberships go with it.
  az apim api show --resource-group $ResourceGroup --service-name $ApimServiceName --api-id $ApiId --only-show-errors *> $null
  if ($LASTEXITCODE -ne 0) { return $false }
  az apim api delete --resource-group $ResourceGroup --service-name $ApimServiceName --api-id $ApiId --yes --only-show-errors
  if ($LASTEXITCODE -ne 0) { throw "Could not delete the former APIM API $ApiId; no replacement was imported for it." }
  Write-Host "Deleted former APIM API $ApiId."
  return $true
}

function Register-EifApi([string]$ApiId, [string]$Path, [string]$DisplayName, [string]$ServiceUrl) {
  $baseUrl = $ServiceUrl.TrimEnd('/')
  $subscriptionRequired = if ($AllowAnonymous) { "false" } else { "true" }
  az apim api import `
    --resource-group $ResourceGroup `
    --service-name $ApimServiceName `
    --api-id $ApiId `
    --path $Path `
    --display-name $DisplayName `
    --service-url $baseUrl `
    --specification-url "$baseUrl/openapi.json" `
    --specification-format OpenApiJson `
    --protocols https `
    --subscription-required $subscriptionRequired `
    --only-show-errors
  if ($LASTEXITCODE -ne 0) { throw "APIM OpenAPI import failed for $ApiId; later APIs were not imported." }
}

function Register-EifODataApi([string]$ApiId, [string]$Path, [string]$DisplayName, [string]$ServiceUrl) {
  $baseUrl = $ServiceUrl.TrimEnd('/')
  $subscriptionRequired = -not [bool]$AllowAnonymous
  $body = @{
    properties = @{
      type = "odata"
      format = "odata-link"
      path = $Path
      displayName = $DisplayName
      protocols = @("https")
      serviceUrl = "$baseUrl/odata"
      value = "$baseUrl/odata/`$metadata"
      subscriptionRequired = $subscriptionRequired
    }
  } | ConvertTo-Json -Depth 4 -Compress
  $uri = "https://management.azure.com/subscriptions/$SubscriptionId/resourceGroups/$ResourceGroup/providers/Microsoft.ApiManagement/service/$ApimServiceName/apis/$ApiId?api-version=2024-05-01"
  az rest --method put --uri $uri --body $body --only-show-errors
  if ($LASTEXITCODE -ne 0) { throw "APIM OData import failed for $ApiId; later APIs were not imported." }
}

if (-not (Get-Command az -ErrorAction SilentlyContinue)) { throw 'Azure CLI is required. Install it and run az login before gateway registration.' }
az account set --subscription $SubscriptionId --only-show-errors
if ($LASTEXITCODE -ne 0) { throw 'Cannot select the Azure subscription. Verify az login and the Azure subscription ID (not an APIM key).' }

$urls = @{ 'schema-sets'=$QifServiceUrl; ontology=$OntologyServiceUrl; agentic=$AgenticServiceUrl; graph=$GraphServiceUrl; ingestion=$IngestionServiceUrl; oslc=$OslcServiceUrl; catalog=$CatalogServiceUrl; 'data-products'=$DataProductsServiceUrl; ceim=$CeimServiceUrl; 'data-pipeline'=$DataPipelineServiceUrl }
# Keep the generated IDs stable for APIM policies and subscriptions.
# Examples: "eif-ontology-odata" and "eif-oslc-odata".
$script:removedLegacyApis = 0
foreach ($service in $manifest.services) {
  $url = $urls[$service.id]
  if (-not $url) { throw "Missing APIM service URL for $($service.id)." }
  foreach ($suffix in @('', '-odata')) {
    if (Remove-EifLegacyApi ('depo-' + $service.id + $suffix)) { $script:removedLegacyApis++ }
  }
  Register-EifApi "eif-$($service.id)" $service.apim_path $service.display_name $url
  Register-EifODataApi "eif-$($service.id)-odata" "$($service.apim_path)-odata" "$($service.display_name) OData" $url
}
if ($script:removedLegacyApis) {
  Write-Warning "Replaced $($script:removedLegacyApis) former APIM API(s) with eif- APIs. Add the new APIs to your APIM products again and re-run register-eif-policies.ps1."
}

Write-Host 'APIM APIs imported. Product membership, subscriptions, CORS and security policies require separate setup: docs/installation/API_GATEWAY_SETUP.md. No subscription key was generated or printed.'
