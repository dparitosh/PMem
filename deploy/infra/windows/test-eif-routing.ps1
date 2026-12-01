$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'runtime-config.ps1')
$local = Resolve-DepoRouting @{ EIF_ROUTING_MODE='local'; AUTH_MODE='token' }
if ($local.GRAPH_SERVICE_URL -ne 'http://127.0.0.1:8013/api/v1' -or $local.VITE_DATA_PIPELINE_SERVICE_URL -ne 'http://127.0.0.1:8019') { throw 'Local mapping failed.' }
$gateway = Resolve-DepoRouting @{ EIF_ROUTING_MODE='gateway'; EIF_API_GATEWAY_URL='https://customer.example/depo/' }
if ($gateway.DATA_CATALOG_URL -ne 'https://customer.example/depo/catalog/api/v1' -or $gateway.VITE_CEIM_SERVICE_URL -ne 'https://customer.example/depo/ceim') { throw 'Gateway mapping failed.' }
if ((Resolve-DepoRouting @{}).Count -ne 0) { throw 'Legacy settings changed.' }
$custom = Resolve-DepoRouting @{ EIF_ROUTING_MODE='gateway'; EIF_API_GATEWAY_URL='https://customer.example'; EIF_GATEWAY_GRAPH_PATH='engineering/graph' }
if ($custom.GRAPH_SERVICE_URL -ne 'https://customer.example/engineering/graph/api/v1') { throw 'Custom gateway mapping failed.' }
$bound = Resolve-DepoRouting @{ EIF_ROUTING_MODE='local'; AUTH_MODE='token'; EIF_SERVICE_HOST='10.0.2.16' }
if ($bound.VITE_GRAPH_SERVICE_URL -ne 'http://10.0.2.16:8013') { throw 'Bound host was not inherited.' }
$unused = Resolve-DepoRouting @{ EIF_ROUTING_MODE='gateway'; EIF_API_GATEWAY_URL='https://customer.example'; EIF_LOCAL_SERVICE_HOST='<unused>' }
if (-not $unused.GRAPH_SERVICE_URL) { throw 'Unused local setting broke gateway routing.' }
foreach ($invalid in @(
  @{ EIF_ROUTING_MODE='local'; AUTH_MODE='token'; EIF_LOCAL_SERVICE_HOST='user@attacker.example' },
  @{ EIF_ROUTING_MODE='invalid' },
  @{ EIF_ROUTING_MODE='local'; AUTH_MODE='entra' },
  @{ EIF_ROUTING_MODE='local'; AUTH_MODE='disabled' },
  @{ EIF_ROUTING_MODE='local' },
  @{ EIF_ROUTING_MODE='gateway'; EIF_API_GATEWAY_URL='http:////bad' },
  @{ EIF_ROUTING_MODE='gateway'; EIF_API_GATEWAY_URL='https://user:password@example.com' }
  @{ EIF_ROUTING_MODE='gateway'; AUTH_MODE='entra'; EIF_API_GATEWAY_URL='http://customer.example' }
  @{ EIF_ROUTING_MODE='gateway'; EIF_API_GATEWAY_URL='https://customer.example'; EIF_GATEWAY_GRAPH_PATH='../other' }
)) {
  $rejected = $false
  try { Resolve-DepoRouting $invalid | Out-Null } catch { $rejected = $true }
  if (-not $rejected) { throw 'Invalid routing was accepted.' }
}
Write-Host 'PASS: local, gateway, legacy and invalid routing configurations.'
