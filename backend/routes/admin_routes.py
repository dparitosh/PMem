"""
Admin Routes - Schema Management
Provides endpoints for database cleaning and schema operations
"""

from backend.eif_platform.ontology_maintenance import ontology_cleanup
from fastapi import APIRouter, Depends, HTTPException, Request
import hmac
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
import logging
import json
import os
import re
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from functools import wraps
from starlette.concurrency import run_in_threadpool

try:
    from ..Services.oslc_trs_service import OSLCTRSService
except ImportError:
    from Services.oslc_trs_service import OSLCTRSService

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin", tags=["Admin"])
CLEAN_SCHEMA_CONFIRM_TOKEN = "CLEAN_NEO4J_SCHEMA"


def _maintenance_worker(handler):
    """Keep blocking graph/database/filesystem operations off the event loop."""
    @wraps(handler)
    async def run(*args, **kwargs):
        return await run_in_threadpool(handler, *args, **kwargs)
    return run


def _reconcile_reset():
    from backend.eif_platform.maintenance import reconcile_graph_reset, invalidate_shared_caches
    try:
        result = reconcile_graph_reset()
        invalidate_shared_caches()
        from backend.core.graphvis_cache import invalidate_graphvis_cache
        invalidate_graphvis_cache('admin graph reset')
        return result
    except Exception:
        logger.exception('Graph reset succeeded but registry reconciliation failed')
        return {'status': 'partial', 'message': 'Graph data was deleted, but registry/cache reconciliation failed. Check PostgreSQL connectivity and retry reconciliation.'}


async def require_admin_api_key(request: Request) -> None:
    """Require a verified admin credential for every maintenance request."""
    from backend.eif_platform.credentials import uses_postgres, verify_key
    if uses_postgres():
        supplied = request.headers.get('X-API-Key', '')
        if supplied.startswith('eif_session_'):
            from backend.eif_platform.browser_credentials import verify_session
            return await run_in_threadpool(verify_session, 'ADMIN_API_KEY', supplied, None, maintenance=True)
        else:
            return await run_in_threadpool(verify_key, 'ADMIN_API_KEY', supplied)
        return
    expected = os.getenv("ADMIN_API_KEY", "").strip()
    if not expected:
        raise HTTPException(status_code=503, detail="Admin API key is not configured")
    supplied = request.headers.get("X-API-Key", "")
    from backend.eif_platform.authorization import require_active_token
    require_active_token('ADMIN_API_KEY')
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing admin API key")


    from backend.eif_platform.authorization import token_actor
    return token_actor('ADMIN_API_KEY', 'administrator')


class NumberingSchemeRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    prefix: str = Field(pattern='^[A-Z][A-Z0-9]{0,11}$')
    digits: int = Field(ge=4, le=10)
    include_year: bool
    expected_revision: int = Field(ge=0)


from backend.eif_platform.authorization import graph_read_identity

@router.get('/numbering-schemes', dependencies=[Depends(graph_read_identity)])
@_maintenance_worker
def numbering_schemes():
    from backend.eif_platform.resource_identity import list_schemes
    return {'schemes': list_schemes(), 'existing_ids_unchanged': True}


@router.put('/numbering-schemes/{kind}')
@_maintenance_worker
def save_numbering_scheme(kind: str, payload: NumberingSchemeRequest, actor: str = Depends(require_admin_api_key)):
    from backend.eif_platform.resource_identity import update_scheme
    try: return update_scheme(kind, payload.model_dump(), actor)
    except ValueError as exc: raise HTTPException(409 if 'changed' in str(exc) else 422, str(exc)) from exc
    except RuntimeError as exc: raise HTTPException(409, 'Numbering is busy; refresh and retry.') from exc


from backend.eif_platform.confirmations import require_confirmation, issue as issue_confirmation


def _no_parameters(body, query):
    return {}


def _reset_parameters(body, query):
    return {'recreate_indexes': str(query.get('recreate_indexes', 'true')).lower() in ('1', 'true', 'yes', 'on')}


def _delete_parameters(body, query):
    if body.get('dry_run'):
        return None
    return {key: body.get(key) for key in ('label', 'prefix', 'property', 'value')} | {'batch_size': body.get('batch_size', 10000)}


class ConfirmationRequest(BaseModel):
    operation: str
    parameters: dict = {}


@router.post('/confirmations', status_code=201, dependencies=[Depends(require_admin_api_key)],
             summary='Issue a single-use human confirmation for a destructive admin operation',
             description='Returns a token valid for a few minutes, bound to the operation and exact parameters. '
                         'Send it once as X-EIF-Confirmation on the destructive request. Agent-initiated calls are refused.')
def create_confirmation(body: ConfirmationRequest, request: Request):
    return issue_confirmation(body.operation, body.parameters, request)


class CleanSchemaRequest(BaseModel):
    confirm: str | None = None


class DeleteDataRequest(BaseModel):
    label: str | None = None
    prefix: str | None = None
    property: str | None = None
    value: str | int | float | bool | None = None
    batch_size: int = 10000
    dry_run: bool = False
    confirm: str | None = None


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _mask_uri(uri: str | None) -> str:
    if not uri:
        return ""
    try:
        parsed = urlparse(uri)
        if not parsed.scheme:
            return "***"
        hostname = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        masked_host = "localhost" if hostname in {"localhost", "127.0.0.1"} else "***"
        return urlunparse((parsed.scheme, f"{masked_host}{port}", parsed.path, "", "", ""))
    except Exception:
        return "***"


def _env_candidates() -> list[Path]:
    root = _project_root()
    return [
        root / "backend" / ".env",
        root / ".env",
        root / "requirements" / ".env",
    ]


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                continue
            key, value = stripped.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    except Exception as exc:
        logger.warning("Could not read env file %s: %s", path, exc)
    return values


def _env_lookup(*keys: str) -> tuple[str, str]:
    for env_path in _env_candidates():
        env_values = _read_env_file(env_path)
        for key in keys:
            value = env_values.get(key)
            if value:
                return value.strip(), str(env_path.relative_to(_project_root()))
    for key in keys:
        value = os.getenv(key)
        if value:
            return value.strip(), "process"
    return "", "default"


def _frontend_mapped_paths() -> set[str]:
    config_path = _project_root() / "frontend" / "src" / "config.js"
    if not config_path.exists():
        return set()
    try:
        text = config_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return set()
    paths = set()
    for match in re.findall(r"['\"](/[^'\"]+)['\"]", text):
        paths.add(match.split("?", 1)[0])
    return paths


def _service_group(path: str, tag: str) -> str:
    if tag and tag != "default":
        return tag.replace("v1-", "").replace("_", " ").title()
    parts = [part for part in path.split("/") if part and not part.startswith("{")]
    if len(parts) >= 3 and parts[0] == "api" and parts[1] == "v1":
        return parts[2].replace("-", " ").title()
    return parts[0].replace("-", " ").title() if parts else "Core"


def _discover_api_routes(request: Request) -> list[dict]:
    mapped_paths = _frontend_mapped_paths()
    routes = []
    try:
        openapi = request.app.openapi()
        for path, methods in sorted(openapi.get("paths", {}).items()):
            for method, operation in sorted(methods.items()):
                if method.lower() not in {"get", "post", "put", "patch", "delete"}:
                    continue
                tag = (operation.get("tags") or ["default"])[0]
                frontend_mapped = path in mapped_paths or any(
                    path.replace("{", "{").startswith(mapped_path.rstrip("/{"))
                    for mapped_path in mapped_paths
                )
                routes.append({
                    "method": method.upper(),
                    "path": path,
                    "tag": tag,
                    "service_group": _service_group(path, tag),
                    "frontend_mapped": frontend_mapped,
                })
    except Exception as exc:
        logger.warning("OpenAPI route discovery failed: %s", exc)
    return routes


def _postgres_datasource() -> dict:
    """Describe the PostgreSQL application store from configuration only.

    The view is read-only: it does not open a connection, so an unreachable
    database cannot slow the registry page.
    """
    url, url_source = _env_lookup("EIF_DATABASE_URL", "DATABASE_URL")
    schema, schema_source = _env_lookup("EIF_DATABASE_SCHEMA")
    schema = schema or "eif"
    base = {
        "id": "postgresql",
        "name": "PostgreSQL Application Store",
        "type": "relational_database",
        "mutable": False,
    }
    if not url:
        return {**base, "status": "not_configured", "uri_masked": "", "database": "", "active_database": "",
                "configured_database": "", "configured_database_source": "", "database_status": "not_configured",
                "message": "EIF_DATABASE_URL is not set in the selected environment file.",
                "deployment_type": "", "schema": schema}
    parsed = urlparse(url)
    database = parsed.path.lstrip("/")
    deployment = "local" if (parsed.hostname or "") in {"localhost", "127.0.0.1", "::1"} else "remote"
    return {**base, "status": "configured", "uri_masked": _mask_uri(url), "database": database,
            "active_database": database, "configured_database": database,
            "configured_database_source": url_source, "database_status": "configured",
            "message": f"Schema '{schema}' from {schema_source or 'default'}. Connectivity is not tested by this view.",
            "deployment_type": deployment, "schema": schema}


def _neo4j_datasource() -> dict:
    try:
        try:
            from backend.core.db_config import get_config
        except ImportError:
            from core.db_config import get_config
        if hasattr(get_config, "cache_clear"):
            get_config.cache_clear()
        config = get_config()
        configured_database, configured_database_source = _env_lookup("NEO4J_DATABASE", "Neo4j_database")
        configured_database = configured_database or "neo4j"
        database_status = "active"
        database_message = ""
        if configured_database and configured_database != config.database:
            database_status = "mismatch"
            database_message = (
                f"Configured database is '{configured_database}' from {configured_database_source}, "
                f"but active backend config is '{config.database}'. Restart backend or clear config cache."
            )
        return {
            "id": "neo4j",
            "name": "Neo4j Knowledge Graph",
            "type": "graph_database",
            "status": "configured",
            "uri_masked": _mask_uri(config.uri),
            "database": config.database,
            "active_database": config.database,
            "configured_database": configured_database,
            "configured_database_source": configured_database_source,
            "database_status": database_status,
            "message": database_message,
            "deployment_type": config.deployment_type.value,
            "encrypted": config.encrypted,
            "query_timeout": config.query_timeout,
            "mutable": False,
        }
    except Exception as exc:
        logger.warning("Neo4j configuration is incomplete: %s", type(exc).__name__)
        return {
            "id": "neo4j",
            "name": "Neo4j Knowledge Graph",
            "type": "graph_database",
            "status": "degraded",
            "uri_masked": "",
            "database": "",
            "active_database": "",
            "configured_database": "",
            "configured_database_source": "",
            "database_status": "degraded",
            "mutable": False,
            "message": "Neo4j configuration is incomplete; review the required connection settings.",
        }


def _configuration_registry(neo4j: dict, llm: dict) -> list[dict]:
    uri, uri_source = _env_lookup("NEO4J_URI", "NEO4J_URL", "Neo4j_url")
    user, user_source = _env_lookup("NEO4J_USER", "NEO4J_USERNAME", "Neo4j_user")
    credential, credential_source = _env_lookup("NEO4J_PASS", "NEO4J_PASSWORD", "Neo4j_password")
    encrypted, encrypted_source = _env_lookup("NEO4J_ENCRYPTED")
    timeout, timeout_source = _env_lookup("NEO4J_QUERY_TIMEOUT")
    ollama_base, ollama_source = _env_lookup("OLLAMA_BASE_URL")
    llm_model, model_source = _env_lookup("LLM_MODEL_NAME")
    use_llm, use_llm_source = _env_lookup("USE_LLM")

    rows = [
        {
            "component": "Neo4j",
            "key": "NEO4J_URI",
            "configured_value": _mask_uri(uri),
            "active_value": neo4j.get("uri_masked", ""),
            "source": uri_source,
            "status": "configured" if uri else "missing",
            "mutable": False,
        },
        {
            "component": "Neo4j",
            "key": "NEO4J_USER",
            "configured_value": user,
            "active_value": user,
            "source": user_source,
            "status": "configured" if user else "missing",
            "mutable": False,
        },
        {
            "component": "Neo4j",
            "key": "NEO4J_CREDENTIAL",
            "configured_value": "configured" if credential else "missing",
            "active_value": "redacted" if credential else "missing",
            "source": credential_source,
            "status": "configured" if credential else "missing",
            "mutable": False,
        },
        {
            "component": "Neo4j",
            "key": "NEO4J_DATABASE",
            "configured_value": neo4j.get("configured_database", ""),
            "active_value": neo4j.get("active_database", ""),
            "source": neo4j.get("configured_database_source", ""),
            "status": neo4j.get("database_status", "unknown"),
            "mutable": False,
        },
        {
            "component": "Neo4j",
            "key": "NEO4J_ENCRYPTED",
            "configured_value": encrypted or str(neo4j.get("encrypted", "")),
            "active_value": str(neo4j.get("encrypted", "")),
            "source": encrypted_source,
            "status": "configured" if encrypted else "default",
            "mutable": False,
        },
        {
            "component": "Neo4j",
            "key": "NEO4J_QUERY_TIMEOUT",
            "configured_value": timeout or str(neo4j.get("query_timeout", "")),
            "active_value": str(neo4j.get("query_timeout", "")),
            "source": timeout_source,
            "status": "configured" if timeout else "default",
            "mutable": False,
        },
        {
            "component": "LLM",
            "key": "USE_LLM",
            "configured_value": use_llm or llm.get("provider", ""),
            "active_value": llm.get("provider", ""),
            "source": use_llm_source,
            "status": "configured" if use_llm else "default",
            "mutable": False,
        },
        {
            "component": "LLM",
            "key": llm.get("endpoint_key", "OLLAMA_BASE_URL"),
            "configured_value": _mask_uri(llm.get("endpoint", "")),
            "active_value": _mask_uri(llm.get("endpoint", "")),
            "source": llm.get("endpoint_source", ollama_source),
            "status": llm.get("status", "default"),
            "mutable": False,
        },
        {
            "component": "LLM",
            "key": llm.get("model_key", "LLM_MODEL_NAME"),
            "configured_value": llm.get("model", ""),
            "active_value": llm.get("model", ""),
            "source": llm.get("model_source", model_source),
            "status": llm.get("status", "default"),
            "mutable": False,
        },
    ]
    return rows


def _llm_settings() -> dict:
    provider, provider_source = _env_lookup("USE_LLM")
    model, model_source = _env_lookup("LLM_MODEL_NAME", "AZURE_OPENAI_DEPLOYMENT")
    endpoint, endpoint_source = _env_lookup("OLLAMA_BASE_URL", "AZURE_OPENAI_ENDPOINT")
    provider = (os.getenv("USE_LLM") or provider or "ollama").strip().lower()
    if provider in {'openai', 'mistral', 'aoi'}:
        from backend.core.llm_providers import cloud_settings
        try:
            selected = cloud_settings(provider)
            return {'provider': provider, 'model': selected.model, 'endpoint': selected.base_url,
                    'status': 'configured', 'provider_source': provider_source,
                    'model_key': provider.upper() + '_MODEL', 'endpoint_key': provider.upper() + '_BASE_URL',
                    'model_source': 'process', 'endpoint_source': 'process' if os.getenv(provider.upper() + '_BASE_URL') else 'default'}
        except ValueError:
            return {'provider': provider, 'model': '', 'endpoint': '', 'status': 'degraded',
                    'provider_source': provider_source, 'model_key': provider.upper() + '_MODEL',
                    'endpoint_key': provider.upper() + '_BASE_URL', 'model_source': 'process', 'endpoint_source': 'process'}
    model = model or "llama3:latest"
    endpoint = endpoint or "http://localhost:11434"
    status = "configured" if endpoint and model else "degraded"
    return {
        "provider": provider,
        "model": model,
        "endpoint": endpoint,
        "status": status,
        "provider_source": provider_source,
        "model_source": model_source,
        "endpoint_source": endpoint_source,
    }


def _workflow_registry() -> list[dict]:
    try:
        from backend.Services.workflow_registry import get_workflow_registry
    except ImportError:
        from Services.workflow_registry import get_workflow_registry

    return get_workflow_registry()


def _package_registry() -> list[dict]:
    package_path = _project_root() / "frontend" / "package.json"
    keep = {
        "@testing-library/dom",
        "@testing-library/jest-dom",
        "@testing-library/react",
        "@testing-library/user-event",
        "@siemens/ix",
        "@siemens/ix-react",
        "@xyflow/react",
        "echarts",
        "ag-grid-community",
        "ag-grid-react",
        "axios",
        "bootstrap",
        "d3",
        "dompurify",
        "lucide-react",
        "react",
        "react-dom",
        "react-scripts",
    }
    remove_candidates = {
        "@neo4j-nvl/base",
        "cytoscape-cose-bilkent",
        "cytoscape-expand-collapse",
        "framer-motion",
        "fuse",
        "fuse.js",
        "install",
        "neo4j",
        "neo4j-driver",
        "neo4j-driver-core",
        "primereact",
        "react-arborist",
        "react-cytoscapejs",
        "react-select",
        "rsuite",
        "rxjs",
        "sass",
        "three-spritetext",
    }
    packages = []
    try:
        data = json.loads(package_path.read_text(encoding="utf-8"))
        for name in sorted((data.get("dependencies") or {}).keys()):
            if name.startswith("@progress/") or name.startswith("@syncfusion/"):
                recommendation = "remove_candidate"
                used = False
                category = "legacy_ui_suite"
            elif name in remove_candidates:
                recommendation = "remove_candidate"
                used = False
                category = "legacy_or_unused"
            elif name in keep:
                recommendation = "keep"
                used = True
                category = "maintained_runtime_or_test_dependency"
            else:
                recommendation = "review"
                used = None
                category = "needs_import_audit"
            packages.append({
                "name": name,
                "category": category,
                "used": used,
                "recommendation": recommendation,
            })
    except Exception as exc:
        logger.warning("Package registry discovery failed: %s", exc)
    return packages


def _route_group_services(api_routes: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for route in api_routes:
        group = route.get("service_group") or "Core"
        item = groups.setdefault(group, {
            "id": f"api-{group.lower().replace(' ', '-').replace('_', '-')}",
            "name": f"{group} API",
            "type": "api_route_group",
            "status": "online",
            "owner": "Digital Engineering",
            "endpoint": "",
            "health_endpoint": "",
            "route_count": 0,
            "frontend_mapped_count": 0,
        })
        item["route_count"] += 1
        if route.get("frontend_mapped"):
            item["frontend_mapped_count"] += 1
    return sorted(groups.values(), key=lambda row: row["name"])


def _standalone_service_registry() -> list[dict]:
    """Expose the deployed service topology in the Admin UI, not only route groups."""
    manifest_path = Path(__file__).resolve().parents[2] / "deploy" / "infra" / "deployment" / "services.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Standalone service manifest unavailable: %s", exc)
        return []
    from backend.eif_platform.service_catalog import service_rows
    try:
        return service_rows(manifest)
    except (ValueError, KeyError) as exc:
        raise HTTPException(503, 'Service catalog configuration is invalid; verify central routing settings') from exc


def _route_available(api_routes: list[dict], path: str) -> str:
    return path if any(route.get("path") == path for route in api_routes) else ""


def _empty_schema_stats() -> dict:
    return {
        "total_nodes": 0,
        "total_relationships": 0,
        "node_types": [],
        "relationship_types": [],
        "indexes_count": 0,
        "lookup_indexes_count": 0,
        "constraints_count": 0,
    }


def _is_missing_database_error(exc: Exception) -> bool:
    message = str(exc).lower()
    return "databasenotfound" in message or "database does not exist" in message

# Test endpoint
@router.get("/health")
async def admin_health():
    """Admin health check - always accessible"""
    return {"status": "admin_ok", "message": "Admin routes loaded"}


@router.get("/registry")
async def get_admin_registry(request: Request):
    """
    Read-only operational catalog for frontend services, APIs, datasources,
    agents, workflows, and package rationalization.
    """
    llm = _llm_settings()
    neo4j = _neo4j_datasource()
    api_routes = _discover_api_routes(request)
    backend_endpoint = str(request.base_url).rstrip("/")
    route_group_services = _route_group_services(api_routes)
    backend_health = _route_available(api_routes, "/health")
    llm_health = _route_available(api_routes, "/api/v1/import/ollama/health")
    chat_health = _route_available(api_routes, "/chat/health")
    from backend.agentic_service.catalog_loader import load_catalog
    from backend.agentic_service.agent_usage import describe
    try:
        registered_agents = describe(load_catalog())
    except (ValueError, OSError, KeyError) as exc:
        raise HTTPException(503, 'Agent catalog configuration is invalid; verify AGENTIC_CATALOG_PATH') from exc

    return {
        "services": [
            {
                "id": "frontend-ui",
                "name": "EIF Frontend Workspace",
                "type": "frontend",
                "status": "configured",
                "owner": "Digital Engineering",
                "endpoint": next(iter(os.getenv('ALLOWED_ORIGINS', '').split(',')), '').strip(),
                "health_endpoint": "",
                "config_source": "root .env.local: ALLOWED_ORIGINS",
                "route_count": 0,
                "frontend_mapped_count": 0,
            },
            {
                "id": "backend-api",
                "name": "EIF FastAPI Service",
                "type": "api",
                "status": "online",
                "owner": "Digital Engineering",
                "endpoint": backend_endpoint,
                "health_endpoint": backend_health,
                "config_source": "root .env.local / process environment",
                "route_count": len(api_routes),
                "frontend_mapped_count": sum(1 for route in api_routes if route.get("frontend_mapped")),
            },
            {
                "id": "llm-agent-runtime",
                "name": "LLM / Agent Runtime",
                "type": "agent",
                "status": llm["status"],
                "owner": "Semantic AI",
                "endpoint": _mask_uri(llm.get("endpoint")),
                "health_endpoint": llm_health,
                "config_source": llm.get("endpoint_source", ""),
                "route_count": 0,
                "frontend_mapped_count": 0,
                "model": llm.get("model", ""),
            },
        ] + _standalone_service_registry() + route_group_services,
        "api_routes": api_routes,
        "data_sources": [
            neo4j,
            _postgres_datasource(),
        ],
        "configuration": _configuration_registry(neo4j, llm),
        "agents": [{**agent, 'status': agent['registration_status'], 'config_source': 'AGENTIC_CATALOG_PATH / backend/agentic_service/catalog.json'} for agent in registered_agents],
        "workflows": _workflow_registry(),
        "packages": _package_registry(),
    }

# Import schema cleaner (optional - graceful fallback if not available)
try:
    from backend.Services.neo4j_schema_cleaner import Neo4jSchemaCleaner
    SCHEMA_CLEANER_AVAILABLE = True
except Exception as e:
    try:
        from Services.neo4j_schema_cleaner import Neo4jSchemaCleaner
        SCHEMA_CLEANER_AVAILABLE = True
    except Exception as fallback_error:
        logger.warning(f"Schema cleaner not available: {e}; fallback failed: {fallback_error}")
        SCHEMA_CLEANER_AVAILABLE = False
        Neo4jSchemaCleaner = None


@router.post("/clean-schema", dependencies=[Depends(require_admin_api_key), Depends(require_confirmation("clean-schema", _no_parameters))])
@_maintenance_worker
@ontology_cleanup
def clean_neo4j_schema(body: CleanSchemaRequest | None = None):
    """
    Clean Neo4j database: delete all nodes, relationships, AND ontology metadata
    ✅ UPDATED: Also clears orphaned ontology metadata from filesystem
    WARNING: This is destructive. Use only in testing/development.
    """
    if not SCHEMA_CLEANER_AVAILABLE or not Neo4jSchemaCleaner:
        raise HTTPException(status_code=503, detail="Schema cleaner not available")

    if not body or body.confirm != CLEAN_SCHEMA_CONFIRM_TOKEN:
        raise HTTPException(
            status_code=400,
            detail=f"Confirmation token required: confirm='{CLEAN_SCHEMA_CONFIRM_TOKEN}'",
        )
    
    receipt = None
    try:
        from backend.eif_platform.import_cleanup import clear_import_workflows
        # Reject active/uncertain imports before any graph data is removed.
        try:
            clear_import_workflows(dry_run=True)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        # 1. Clean database and schema. The UI action is a destructive full schema clean,
        # so leave indexes/constraints empty instead of recreating default indexes.
        from backend.eif_platform.cleanup_receipts import CleanupReceipt
        from backend.mesh_store import PostgresRegistry
        receipt = CleanupReceipt(PostgresRegistry('admin_cleanup_runs_v1'))
        receipt.phase('graph', 'running', required=True)
        cleaner = Neo4jSchemaCleaner()
        try:
            result = cleaner.reset_database(recreate_indexes=False)
        finally:
            cleaner.close()

        graph_complete = result.get("status") == "SUCCESS"
        receipt.phase('graph', 'completed' if graph_complete else 'partial')
        if not graph_complete and not result.get('data_deleted'):
            raise HTTPException(status_code=500, detail=result.get("message", "Schema cleanup failed"))
        # Once graph data has been deleted, complete metadata cleanup even when
        # dropping constraints/indexes failed. Preserve that failure in the result.
        reconciliation = _reconcile_reset()
        receipt.phase('reconciliation', 'partial' if reconciliation['status'] == 'partial' else 'completed')
        from backend.eif_platform.ontology_cleanup import clear_ontology_registrations
        metadata_result = clear_ontology_registrations()
        receipt.phase('ontology_metadata', 'completed' if metadata_result.get('status') == 'success' else 'partial')
        try:
            import_result = clear_import_workflows()
        except Exception as exc:
            logger.exception('Graph reset completed but Import cleanup failed')
            import_result = {'status': 'partial', 'error_type': type(exc).__name__}
        receipt.phase('import_workflows', 'completed' if import_result.get('status') == 'success' else 'partial')
        metadata_cleared = metadata_result['cleared']
        # Publish again after file deletion so peers cannot retain a list cached
        # between graph reset and the filesystem cleanup.
        try:
            from backend.eif_platform.maintenance import invalidate_shared_caches
            invalidate_shared_caches()
        except Exception:
            reconciliation = {'status': 'partial', 'message': 'Files were processed, but shared cache invalidation failed; check PostgreSQL connectivity.'}
            receipt.phase('reconciliation', 'partial')
        
        try:
            OSLCTRSService.publish_event(
                OSLCTRSService.base_resource_uri(),
                "Modification",
                title="Neo4j schema cleaned",
                metadata={"operation": "clean-schema", "metadata_cleared": metadata_cleared},
            )
        except Exception as exc:
            logger.warning("OSLC TRS publish skipped for clean-schema: %s", exc)

        cleanup_receipt = receipt.finish()
        complete = cleanup_receipt['status'] == 'completed'
        return {
            'cleanup_receipt': cleanup_receipt,
            "success": complete,
            "status": "SUCCESS" if complete else 'partial',
            "registry_reconciliation": reconciliation,
            "graph_cleanup_status": result.get("status"),
            "graph_cleanup_message": result.get("message") if not graph_complete else None,
            "registry_verification": metadata_result["verification"],
            "message": result.get("message", "Graph cleanup processed") + f" [Metadata files cleared: {metadata_cleared}]",
            "before": result.get("before"),
            "after": result.get("after"),
            "metadata_cleared": metadata_cleared,
            "import_cleanup": import_result,
            "metadata_cleanup_status": metadata_result.get('status'),
            "metadata_failed": metadata_result.get('failed', []),
            "metadata_cleanup_message": 'Ontology registry cleanup is incomplete or unverified; inspect registry_verification and server logs.' if metadata_result.get('status') != 'success' else None,
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e),
            headers={'X-EIF-Cleanup-ID': receipt.record['run_id']} if receipt is not None else None)
    except HTTPException as exc:
        if receipt is not None:
            exc.headers = {**(exc.headers or {}), 'X-EIF-Cleanup-ID': receipt.record['run_id']}
        raise
    except Exception as e:
        logger.exception("Failed to clean schema")
        raise HTTPException(status_code=500, detail="Unable to clean the Neo4j schema",
            headers={'X-EIF-Cleanup-ID': receipt.record['run_id']} if receipt is not None else None) from e
    finally:
        if receipt is not None and receipt.record['status'] == 'running':
            for phase, status in list(receipt.record['phases'].items()):
                if status == 'running':
                    receipt.record['phases'][phase] = 'outcome_unverified'
            receipt.finish()


@router.get('/cleanup-runs/{run_id}', dependencies=[Depends(require_admin_api_key)])
def cleanup_run_status(run_id: str):
    import re
    from backend.mesh_store import PostgresRegistry
    if not re.fullmatch(r'cleanup-[0-9a-f]{32}', run_id):
        raise HTTPException(422, 'Invalid cleanup run identity')
    record = PostgresRegistry('admin_cleanup_runs_v1').get(run_id)
    if record is None:
        raise HTTPException(404, 'Cleanup receipt not found')
    return record


@router.post("/delete-data", dependencies=[Depends(require_admin_api_key), Depends(require_confirmation("delete-data", _delete_parameters))])
@_maintenance_worker
def delete_data_by_label(body: DeleteDataRequest):
    """
    Delete large Neo4j node sets in batches.

    Example Cypher shape:
    MATCH (n:LabelName)
    WHERE n.property = $value
    CALL {
        WITH n
        DETACH DELETE n
    } IN TRANSACTIONS OF 10000 ROWS
    """
    if not SCHEMA_CLEANER_AVAILABLE or not Neo4jSchemaCleaner:
        raise HTTPException(status_code=503, detail="Schema cleaner not available")

    if body.confirm != "DELETE_NEO4J_DATA":
        raise HTTPException(
            status_code=400,
            detail="Confirmation token required: confirm='DELETE_NEO4J_DATA'",
        )
    if not body.label and not body.prefix:
        raise HTTPException(status_code=400, detail="Provide either label or prefix.")
    if body.label and body.prefix:
        raise HTTPException(status_code=400, detail="Use either label or prefix, not both.")
    if body.property and body.value is None:
        raise HTTPException(status_code=400, detail="Property value is required when property is provided.")
    if not body.property and body.value is not None:
        raise HTTPException(status_code=400, detail="Property name is required when value is provided.")

    cleaner = None
    try:
        cleaner = Neo4jSchemaCleaner()
        if body.dry_run and body.prefix:
            kwargs = {"prefix": body.prefix}
            if body.property:
                kwargs["property_name"] = body.property
                kwargs["property_value"] = body.value
            result = cleaner.count_nodes_by_prefix(**kwargs)
        elif body.dry_run:
            result = cleaner.count_nodes_by_label_property(
                label=body.label or "",
                property_name=body.property,
                property_value=body.value,
            )
        elif body.prefix:
            kwargs = {
                "prefix": body.prefix,
                "batch_size": body.batch_size,
            }
            if body.property:
                kwargs["property_name"] = body.property
                kwargs["property_value"] = body.value
            result = cleaner.delete_nodes_by_prefix(**kwargs)
        else:
            result = cleaner.delete_nodes_by_label_property(
                label=body.label or "",
                property_name=body.property,
                property_value=body.value,
                batch_size=body.batch_size,
            )
        if result.get("status") != "SUCCESS":
            raise HTTPException(status_code=400, detail=result.get("message", "Delete failed"))
        if not body.dry_run:
            try:
                OSLCTRSService.publish_event(
                    OSLCTRSService.base_resource_uri(),
                    "Modification",
                    title="Neo4j data deleted",
                    metadata={"operation": "delete-data", "label": body.label, "prefix": body.prefix, "property": body.property, "batch_size": body.batch_size},
                )
            except Exception as exc:
                logger.warning("OSLC TRS publish skipped for delete-data: %s", exc)
        return {"success": True, "dry_run": body.dry_run, **result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to delete Neo4j data")
        raise HTTPException(status_code=500, detail="Unable to delete Neo4j data") from e
    finally:
        if cleaner is not None:
            cleaner.close()


@router.get("/schema-stats")
@_maintenance_worker
def get_schema_stats():
    """Get current Neo4j schema statistics"""
    if not SCHEMA_CLEANER_AVAILABLE or not Neo4jSchemaCleaner:
        raise HTTPException(status_code=503, detail="Schema cleaner not available")
    
    try:
        cleaner = Neo4jSchemaCleaner()
        stats = cleaner.get_schema_stats()
        cleaner.close()
        custom_indexes = [
            index
            for index in stats.indexes
            if ": LOOKUP" not in str(index).upper()
        ]
        lookup_indexes = [
            index
            for index in stats.indexes
            if ": LOOKUP" in str(index).upper()
        ]
        
        return {
            "status": "success",
            "stats": {
                "total_nodes": stats.total_nodes,
                "total_relationships": stats.total_relationships,
                "node_types": stats.node_types,
                "relationship_types": stats.relationship_types,
                "indexes_count": len(custom_indexes),
                "lookup_indexes_count": len(lookup_indexes),
                "constraints_count": len(stats.constraints)
            }
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        if _is_missing_database_error(e):
            neo4j = _neo4j_datasource()
            database = neo4j.get("configured_database") or neo4j.get("active_database") or "configured database"
            raise HTTPException(
                status_code=503,
                detail=(
                    f"Neo4j is configured from {neo4j.get('configured_database_source') or 'backend/.env'} "
                    f"to use database '{database}', but that database does not exist in the running Neo4j instance."
                ),
            ) from e
        logger.exception("Failed to get schema stats")
        raise HTTPException(status_code=500, detail="Unable to retrieve schema statistics") from e


@router.get("/ontology-duplicate-audit")
@_maintenance_worker
def ontology_duplicate_audit(limit: int = 100):
    """Read-only audit for duplicate ontology schema nodes that block uniqueness constraints."""
    try:
        try:
            from backend.core.db_config import get_config, get_driver
        except ImportError:
            from core.db_config import get_config, get_driver

        config = get_config()
        driver = get_driver()
        query = """
        CALL () {
          MATCH (n:OntologyClass)
          WHERE n.uri IS NOT NULL
          WITH 'OntologyClass.uri' AS key, n.uri AS value, collect(elementId(n)) AS ids, count(*) AS count
          WHERE count > 1
          RETURN key, value, ids, count
          UNION ALL
          MATCH (n:OntologyProperty)
          WHERE n.uri IS NOT NULL
          WITH 'OntologyProperty.uri' AS key, n.uri AS value, collect(elementId(n)) AS ids, count(*) AS count
          WHERE count > 1
          RETURN key, value, ids, count
          UNION ALL
          MATCH (n:OntologyClass)
          WITH 'OntologyClass.prefix_name' AS key,
               coalesce(n.ontology_prefix, n.prefix, '') + '::' + coalesce(n.name, n.label, '') AS value,
               collect(elementId(n)) AS ids,
               count(*) AS count
          WHERE value <> '::' AND count > 1
          RETURN key, value, ids, count
          UNION ALL
          MATCH (n:OntologyProperty)
          WITH 'OntologyProperty.prefix_name' AS key,
               coalesce(n.ontology_prefix, n.prefix, '') + '::' + coalesce(n.name, n.label, '') AS value,
               collect(elementId(n)) AS ids,
               count(*) AS count
          WHERE value <> '::' AND count > 1
          RETURN key, value, ids, count
        }
        RETURN key, value, count, ids[0..5] AS sample_element_ids
        ORDER BY count DESC, key, value
        LIMIT toInteger($limit)
        """
        with driver.session(database=config.database) as session:
            rows = [dict(record) for record in session.run(query, {"limit": max(1, min(int(limit or 100), 500))})]
        return {
            "status": "ok",
            "duplicate_group_count": len(rows),
            "duplicates": rows,
            "destructive_cleanup_required": len(rows) > 0,
            "recommendation": (
                "Duplicates exist. Reprocess after clean-schema or run a targeted reviewed cleanup before creating uniqueness constraints."
                if rows else
                "No duplicate ontology schema keys found for the audited fields."
            ),
        }
    except Exception as e:
        logger.exception("Failed to audit ontology duplicates")
        raise HTTPException(status_code=500, detail="Unable to audit ontology duplicates") from e


@router.post("/reset-database", dependencies=[Depends(require_admin_api_key), Depends(require_confirmation("reset-database", _reset_parameters))])
@_maintenance_worker
def reset_database(recreate_indexes: bool = True):
    """
    Complete database reset with optional index recreation
    """
    if not SCHEMA_CLEANER_AVAILABLE or not Neo4jSchemaCleaner:
        raise HTTPException(status_code=503, detail="Schema cleaner not available")
    
    try:
        cleaner = Neo4jSchemaCleaner()
        try:
            result = cleaner.reset_database(recreate_indexes=recreate_indexes)
        finally:
            cleaner.close()
        if result.get('status') != 'SUCCESS':
            if result.get('data_deleted'):
                _reconcile_reset()
            raise HTTPException(500, detail=result.get('message') or 'Graph reset failed; inspect server logs before retrying')
        reconciliation = _reconcile_reset()
        result['registry_reconciliation'] = reconciliation
        if reconciliation['status'] == 'partial':
            result['status'] = 'partial'
            result['message'] = reconciliation['message']
        
        try:
            OSLCTRSService.publish_event(
                OSLCTRSService.base_resource_uri(),
                "Modification",
                title="Neo4j database reset",
                metadata={"operation": "reset-database", "recreate_indexes": recreate_indexes},
            )
        except Exception as exc:
            logger.warning("OSLC TRS publish skipped for reset-database: %s", exc)
        return result
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to reset database")
        raise HTTPException(status_code=500, detail="Unable to reset the Neo4j database") from e


class ClearImportWorkflowsRequest(BaseModel):
    confirm: str


class VanillaResetRequest(BaseModel):
    confirm: str
    preview_digest: str


@router.get('/reset-vanilla/preview', dependencies=[Depends(require_admin_api_key)])
@_maintenance_worker
@ontology_cleanup
def preview_vanilla_reset():
    from backend.eif_platform.vanilla_reset import inventory, assert_isolated
    from backend.mesh_store import PostgresRegistry
    try:
        with PostgresRegistry('maintenance_state')._connect() as db:
            plan = inventory(db, _project_root())
        try:
            assert_isolated(_project_root())
            plan['can_execute'] = True
        except ValueError as exc:
            plan.update(can_execute=False, maintenance_instruction=str(exc))
        return plan
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post('/reset-vanilla', dependencies=[Depends(require_admin_api_key)])
@_maintenance_worker
@ontology_cleanup
def reset_vanilla(body: VanillaResetRequest):
    if body.confirm != 'RESET EIF TO VANILLA':
        raise HTTPException(400, 'Typed reset confirmation is required')
    from backend.eif_platform.vanilla_reset import reset
    from backend.mesh_store import PostgresRegistry
    try:
        cleaner = Neo4jSchemaCleaner()
        try:
            with PostgresRegistry('maintenance_state')._connect() as db:
                return reset(db, _project_root(), expected_digest=body.preview_digest,
                             graph_reset=lambda: cleaner.reset_database(recreate_indexes=True))
        finally:
            cleaner.close()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        logger.exception('Vanilla reset failed before completion')
        raise HTTPException(500, 'Reset could not complete; inspect logs/vanilla-reset before recovery') from exc


@router.post('/clear-import-workflows', dependencies=[Depends(require_admin_api_key), Depends(require_confirmation('clear-import-workflows', _no_parameters))])
@_maintenance_worker
@ontology_cleanup
def clear_import_workflow_history(body: ClearImportWorkflowsRequest):
    if body.confirm != 'CLEAR_IMPORT_WORKFLOWS':
        raise HTTPException(400, 'Confirmation required: CLEAR_IMPORT_WORKFLOWS')
    from backend.eif_platform.import_cleanup import clear_import_workflows
    try:
        return clear_import_workflows()
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        logger.exception('Import workflow cleanup failed')
        raise HTTPException(500, 'Import workflow cleanup failed; inspect service logs') from exc


@router.post("/clear-cache", dependencies=[Depends(require_admin_api_key)])
@_maintenance_worker
def clear_cache():
    """
    Clear non-destructive application caches used by admin and graph views.
    This does not delete Neo4j data.
    """
    cleared = {
        "graph_cache": False,
        "ontology_list_cache": False,
        "config_cache": False,
        "shared_cache_generation": False,
    }
    try:
        from backend.eif_platform.maintenance import invalidate_shared_caches
        cleared['shared_cache_generation'] = invalidate_shared_caches()
    except Exception:
        logger.exception('Shared cache invalidation failed')
    try:
        try:
            from backend.core.graphvis_cache import invalidate_graphvis_cache
        except ImportError:
            from core.graphvis_cache import invalidate_graphvis_cache
        invalidate_graphvis_cache("admin clear-cache")
        cleared["graph_cache"] = True
    except Exception as exc:
        logger.warning("Could not clear graph cache: %s", exc)

    try:
        from backend.Services.ontology_upload_manager import OntologyUploadManager
        OntologyUploadManager._invalidate_list_cache()
        cleared["ontology_list_cache"] = True
    except Exception as exc:
        logger.warning("Could not clear ontology list cache: %s", exc)

    try:
        try:
            from backend.core.db_config import get_config
        except ImportError:
            from core.db_config import get_config
        if hasattr(get_config, "cache_clear"):
            get_config.cache_clear()
            cleared["config_cache"] = True
    except Exception as exc:
        logger.warning("Could not clear config cache: %s", exc)

    return {
        "status": "success" if all(cleared.values()) else "partial",
        "message": "Local caches cleared and shared cache invalidation published." if all(cleared.values()) else "Some caches could not be cleared; check server logs.",
        "cleared": cleared,
    }


class ApprovalMatrixStage(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')
    action: Literal['accept','authorize']
    function: str = Field(min_length=1,max_length=120)
    mode: Literal['ALL','ANY']
    members: list[str] = Field(min_length=1,max_length=30)


class ApprovalMatrixRequest(BaseModel):
    model_config=ConfigDict(strict=True,extra='forbid')
    name: str = Field(min_length=1,max_length=120)
    separate_requester: bool
    distinct_stage_actors: bool
    stages: list[ApprovalMatrixStage] = Field(min_length=2,max_length=2)
    expected_revision: int = Field(ge=0)


from backend.eif_platform.project_approval import ApprovalRole


class ProjectApprovalMemberRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    subject: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    active: bool
    roles: set[ApprovalRole]


@router.get('/project-approval-members')
@_maintenance_worker
def project_approval_members(actor: str = Depends(require_admin_api_key)):
    from backend.eif_platform.project_approval import directory, scope

    organization, project = scope()
    members = directory()
    return {'organization_id': organization, 'project_id': project,
            'configured': members is not None, 'members': members or []}


@router.put('/project-approval-members')
@_maintenance_worker
def save_project_approval_member(payload: ProjectApprovalMemberRequest, actor: str = Depends(require_admin_api_key)):
    from backend.eif_platform.project_approval import save_member

    save_member(payload.subject, payload.display_name, payload.active, payload.roles, actor)
    return project_approval_members.__wrapped__(actor)


@router.post('/project-approval-members/{subject}/key')
@_maintenance_worker
def issue_project_approval_key(subject: str, actor: str = Depends(require_admin_api_key)):
    from fastapi.responses import JSONResponse
    from backend.eif_platform.project_approval import issue_key

    return JSONResponse(issue_key(subject, actor), headers={'Cache-Control': 'no-store'})


@router.get('/approval-matrix', dependencies=[Depends(graph_read_identity)])
@_maintenance_worker
def approval_matrix_settings():
    from backend.eif_platform.approval_matrix import current
    return current()


@router.put('/approval-matrix')
@_maintenance_worker
def save_approval_matrix(payload: ApprovalMatrixRequest, actor: str = Depends(require_admin_api_key)):
    from backend.eif_platform.approval_matrix import update
    try:return update(payload.model_dump(),actor)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
