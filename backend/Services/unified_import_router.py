"""
Unified Data Import Router
Compatibility ontology source staging, browsing, read-only merge preview and cleanup.
Tracked instance imports are served by ingestion_service.tracked_import.
"""
from backend.depo_platform.request_bodies import LegacyCleanupBody, LegacyMergeBody


import logging
from fastapi import APIRouter, UploadFile, File, HTTPException, Form, Request
from starlette.concurrency import run_in_threadpool


from .unified_data_import import UnifiedDataImportService
from .ontology_upload_manager import OntologyUploadManager

logger = logging.getLogger(__name__)

# Initialize services
UnifiedDataImportService.initialize()
OntologyUploadManager.initialize()

router = APIRouter(prefix="/import", tags=["data-import"])

# Router for ontology-specific operations
ontology_router = APIRouter(prefix="/ontology", tags=["ontology"])


@ontology_router.post("/upload", summary="Attach an ontology source to a draft Change Request")
async def upload_ontology_file(
    request: Request,
    file: UploadFile = File(...),
    ontology_name: str = Form(...),
    prefix: str = Form(""),
    generation_type: str = Form(...),
    description: str = Form(""),
    schema_type: str = Form("schema"),
    dependencies: list[UploadFile] = File(default=[]),
    dependency_paths: str = Form("[]"),
    change_id: str = Form("", max_length=36),
) -> dict:
    from backend.ingestion_service.router import run_engineering_workflow

    return await run_engineering_workflow(
        request=request, file=file, ontology_name=ontology_name, prefix=prefix, description=description,
        register_ontology=True, publish=False, enforce_quality=True, policy_exception_ids=[],
        dependencies=dependencies, dependency_paths=dependency_paths, include_conversion=False,
        change_id=change_id, generation_type=generation_type, schema_type=schema_type,
    )


@ontology_router.get(
    "/registered",
    summary="List Registered Ontologies",
    description="Retrieve all registered ontologies with their metadata including name, prefix, file type, generation type, and upload timestamp",
    tags=["ontology"],
    responses={
        200: {
            "description": "List of registered ontologies",
            "content": {
                "application/json": {
                    "example": {
                        "status": "success",
                        "ontologies": [
                            {
                                "ontology_id": "ap239_1735123456",
                                "ontology_name": "AP239 Product Model",
                                "prefix": "ap239",
                                "file_type": "xsd",
                                "generation_type": "shacl",
                                "uploaded_at": "2026-05-25T12:30:45.123456",
                                "file_size": 125460
                            }
                        ]
                    }
                }
            }
        },
        500: {"description": "Server error while retrieving ontologies"}
    }
)
async def list_registered_ontologies():
    """List all registered ontologies with metadata.
    Merges file-based upload registry with ontologies discovered directly in Neo4j
    (e.g. loaded via scripts rather than the upload pipeline).
    """
    try:
        try:
            from core.graph import graph as _g
        except ModuleNotFoundError:
            from ..core.graph import graph as _g
    except Exception as e:
        logger.warning(f"[registered] Neo4j unavailable for count enrichment: {e}")
        _g = None

    return await run_in_threadpool(OntologyUploadManager.list_ontologies_with_neo4j_counts, _g)


@ontology_router.get(
    "/{ontology_id}",
    summary="Get Registered Ontology",
    description="Retrieve public metadata for one registered ontology by its stable identifier.",
    tags=["ontology"],
    responses={404: {"description": "Ontology not found"}},
)
async def get_registered_ontology(ontology_id: str):
    """Return ontology metadata without exposing server-side storage paths."""
    result = await run_in_threadpool(OntologyUploadManager.get_ontology, ontology_id)
    if result.get("status") != "success":
        error = result.get("error", "Ontology not found")
        status_code = 404 if str(error).lower() == "ontology not found" else 400 if str(error).startswith("Invalid ontology_id") else 500
        raise HTTPException(status_code=status_code, detail=error)

    metadata = result.get("metadata") or {}
    public_fields = {
        "ontology_id",
        "ontology_name",
        "prefix",
        "file_type",
        "generation_type",
        "description",
        "schema_type",
        "version",
        "status",
        "uploaded_at",
        "file_size",
        "source_namespace",
        "target_namespace",
        "is_latest",
        "replaces",
        "superseded_by",
        "merged_into",
    }
    public_metadata = {
        key: value
        for key, value in metadata.items()
        if key in public_fields
    }
    public_metadata.setdefault("ontology_id", ontology_id)
    return {
        "status": "success",
        "metadata": public_metadata,
        "file_exists": bool(result.get("file_exists")),
    }


@ontology_router.post(
    "/merge",
    summary="Preview legacy ontology merge impact",
    description="Read-only impact preview when dry_run=true. Direct writes return 409; use the governed merge preview and approval workflow to create a merged draft.",
    tags=["ontology"],
)
async def merge_ontologies(body: LegacyMergeBody):
    """
    Read-only legacy impact preview; writes require the governed merge workflow.
    Body: { "from_ontology_id": "...", "to_ontology_id": "..." }
    """
    from_id = str(body.get("from_ontology_id") or "").strip()
    to_id = str(body.get("to_ontology_id") or "").strip()
    raw_dry_run = body.get("dry_run", False)
    if isinstance(raw_dry_run, str):
        dry_run = raw_dry_run.strip().lower() in {"1", "true", "yes", "y", "on"}
    else:
        dry_run = bool(raw_dry_run)

    if not dry_run:
        raise HTTPException(409, detail='Direct graph prefix mutation is retired. Create a governed merge preview in Ontology Junction, review it, and approve that exact preview.')

    if not from_id or not to_id:
        raise HTTPException(status_code=422, detail="Both from_ontology_id and to_ontology_id are required.")
    if from_id == to_id:
        raise HTTPException(status_code=422, detail="from_ontology_id and to_ontology_id must be different.")

    # Resolve prefixes from registry.
    # IMPORTANT: The UI uses /ontology/registered which merges file-uploaded ontologies
    # with Neo4j-discovered prefixes (e.g. ds3dx/sysml). Merge must accept those too.
    all_onts = {o.get("ontology_id"): o for o in (await list_registered_ontologies()).get("ontologies", []) if o.get("ontology_id")}
    if from_id not in all_onts:
        raise HTTPException(status_code=404, detail=f"Ontology not found: {from_id}")
    if to_id not in all_onts:
        raise HTTPException(status_code=404, detail=f"Ontology not found: {to_id}")

    from_prefix = all_onts[from_id].get("prefix", from_id)
    to_prefix = all_onts[to_id].get("prefix", to_id)
    to_name = all_onts[to_id].get("ontology_name", to_id)

    # Read-only candidate count; this endpoint performs no mutation.
    try:
        try:
            from core.graph import graph as _g
        except ModuleNotFoundError:
            from ..core.graph import graph as _g

        ontology_labels = [
            "Ontology", "OntologyClass", "OntologyProperty", "OntologyMetadata",
            "OntologyResource", "OntologyRestriction", "OntologyIndividual",
        ]
        ontology_scope = """
            any(label IN labels(n) WHERE label IN $ontology_labels)
        """
        count_rows = _g.query(
            f"MATCH (n) WHERE {ontology_scope} AND (coalesce(n.ontology_prefix, n.prefix) = $from_p OR n.ontology_id = $from_id) RETURN count(n) AS total",
            {"from_p": from_prefix, "from_id": from_id, "ontology_labels": ontology_labels},
        )
        candidate_nodes = count_rows[0]["total"] if count_rows else 0

        return {
            "status": "success", "mode": "dry_run",
            "message": f"Read-only impact preview for '{from_prefix}' and '{to_prefix}' ({to_name}); use the governed merge workflow to create a draft.",
            "candidate_nodes": candidate_nodes,
            "from_ontology_id": from_id, "to_ontology_id": to_id,
        }
    except Exception as neo_err:
        logger.exception("Neo4j merge failed")
        raise HTTPException(
            status_code=500,
            detail=f"Merge failed in Neo4j: {type(neo_err).__name__}: {neo_err}",
        )


@ontology_router.post(
    "/cleanup-old-xsd",
    summary="Delete old ingested XSD schemas",
    description=(
        "Delete superseded/merged non-latest XSD ontology uploads. "
        "Supports dry-run preview and optional Neo4j cleanup."
    ),
    tags=["ontology"],
)
async def cleanup_old_xsd_schemas(body: LegacyCleanupBody):
    """
    Cleanup old XSD ontology uploads.

    Body options:
    - dry_run: bool (default true)
    - delete_from_neo4j: bool (default true)
    - confirm: must be exactly "DELETE_OLD_XSD" when dry_run is false
    - batch_size: int (default 25, min 1, max 200)
    """
    raw_dry_run = body.get("dry_run", True)
    if isinstance(raw_dry_run, str):
        dry_run = raw_dry_run.strip().lower() in {"1", "true", "yes", "y", "on"}
    else:
        dry_run = bool(raw_dry_run)

    raw_delete_from_neo4j = body.get("delete_from_neo4j", True)
    if isinstance(raw_delete_from_neo4j, str):
        delete_from_neo4j = raw_delete_from_neo4j.strip().lower() in {"1", "true", "yes", "y", "on"}
    else:
        delete_from_neo4j = bool(raw_delete_from_neo4j)

    confirm_token = str(body.get("confirm", "")).strip()

    raw_batch_size = body.get("batch_size", 25)
    try:
        batch_size = int(raw_batch_size)
    except Exception:
        raise HTTPException(status_code=422, detail="batch_size must be an integer")
    if batch_size < 1 or batch_size > 200:
        raise HTTPException(status_code=422, detail="batch_size must be between 1 and 200")

    all_result = OntologyUploadManager.list_all_ontologies()
    if all_result.get("status") != "success":
        raise HTTPException(status_code=500, detail=all_result.get("error", "Failed to list ontologies"))

    candidates = []
    for ont in all_result.get("ontologies", []):
        if str(ont.get("file_type", "")).lower() != "xsd":
            continue
        if ont.get("is_latest", True) and not ont.get("merged_into"):
            continue
        candidates.append(ont)

    candidate_ids = [o.get("ontology_id") for o in candidates if o.get("ontology_id")]
    candidate_prefixes = sorted({o.get("prefix") for o in candidates if o.get("prefix")})

    # Only allow prefix-wide cleanup when no remaining non-candidate ontology keeps that prefix.
    all_ontology_ids = {o.get("ontology_id") for o in all_result.get("ontologies", []) if o.get("ontology_id")}
    candidate_id_set = set(candidate_ids)
    remaining_ids = all_ontology_ids - candidate_id_set
    safe_prefixes = sorted({
        p for p in candidate_prefixes
        if not any((o.get("prefix") == p and o.get("ontology_id") in remaining_ids) for o in all_result.get("ontologies", []))
    })

    id_to_prefix = {
        o.get("ontology_id"): o.get("prefix")
        for o in candidates
        if o.get("ontology_id")
    }

    if dry_run:
        return {
            "status": "success",
            "mode": "dry_run",
            "candidate_count": len(candidate_ids),
            "candidate_ontology_ids": candidate_ids,
            "candidate_prefixes": candidate_prefixes,
            "safe_prefixes_for_cleanup": safe_prefixes,
            "estimated_batches": (len(candidate_ids) + batch_size - 1) // batch_size,
            "batch_size": batch_size,
            "required_confirm_token": "DELETE_OLD_XSD",
        }

    if confirm_token != "DELETE_OLD_XSD":
        raise HTTPException(
            status_code=422,
            detail="Confirmation token required: confirm='DELETE_OLD_XSD'",
        )

    neo4j_deleted_by_id_or_source = 0
    neo4j_deleted_by_prefix = 0
    deleted_ontology_ids = []
    errors = []
    total_batches = (len(candidate_ids) + batch_size - 1) // batch_size
    batches = []

    for batch_index in range(total_batches):
        start = batch_index * batch_size
        end = start + batch_size
        batch_ids = candidate_ids[start:end]
        batch_prefixes = sorted({
            id_to_prefix.get(oid)
            for oid in batch_ids
            if id_to_prefix.get(oid) in safe_prefixes
        })

        batch_neo4j_primary = 0
        batch_neo4j_prefix = 0

        if delete_from_neo4j and batch_ids:
            try:
                try:
                    from core.graph import graph as _g
                except ModuleNotFoundError:
                    from ..core.graph import graph as _g

                rows_primary = _g.query(
                    """
                    MATCH (n)
                    WHERE n.ontology_id IN $ontology_ids
                       OR n.source_ontology IN $ontology_ids
                    WITH count(n) AS before_count
                    MATCH (m)
                    WHERE m.ontology_id IN $ontology_ids
                       OR m.source_ontology IN $ontology_ids
                    DETACH DELETE m
                    RETURN before_count AS deleted
                    """,
                    {"ontology_ids": batch_ids},
                )
                batch_neo4j_primary = rows_primary[0].get("deleted", 0) if rows_primary else 0

                if batch_prefixes:
                    rows_prefix = _g.query(
                        """
                        MATCH (n)
                        WHERE n.ontology_prefix IN $prefixes
                          AND (
                            n.ontology_id IS NULL
                            OR NOT n.ontology_id IN $ontology_ids
                          )
                          AND (
                            n.source_ontology IS NULL
                            OR NOT n.source_ontology IN $ontology_ids
                          )
                        WITH count(n) AS before_count
                        MATCH (m)
                        WHERE m.ontology_prefix IN $prefixes
                          AND (
                            m.ontology_id IS NULL
                            OR NOT m.ontology_id IN $ontology_ids
                          )
                          AND (
                            m.source_ontology IS NULL
                            OR NOT m.source_ontology IN $ontology_ids
                          )
                        DETACH DELETE m
                        RETURN before_count AS deleted
                        """,
                        {"prefixes": batch_prefixes, "ontology_ids": batch_ids},
                    )
                    batch_neo4j_prefix = rows_prefix[0].get("deleted", 0) if rows_prefix else 0
            except Exception as neo_err:
                logger.exception("Neo4j cleanup failed for old XSD schemas")
                raise HTTPException(
                    status_code=500,
                    detail=f"Neo4j cleanup failed in batch {batch_index + 1}: {type(neo_err).__name__}: {neo_err}",
                )

        batch_deleted = []
        for ontology_id in batch_ids:
            result = OntologyUploadManager.delete_ontology(ontology_id)
            if result.get("status") == "success":
                deleted_ontology_ids.append(ontology_id)
                batch_deleted.append(ontology_id)
            else:
                errors.append({"batch": batch_index + 1, "ontology_id": ontology_id, "error": result.get("error", "Unknown error")})

        neo4j_deleted_by_id_or_source += batch_neo4j_primary
        neo4j_deleted_by_prefix += batch_neo4j_prefix
        neo4j_deleted_by_id_or_source + neo4j_deleted_by_prefix

        batches.append({
            "batch": batch_index + 1,
            "batch_size": len(batch_ids),
            "deleted_ontology_ids": batch_deleted,
            "neo4j_deleted_by_id_or_source": batch_neo4j_primary,
            "neo4j_deleted_by_prefix": batch_neo4j_prefix,
        })

    if deleted_ontology_ids:
        try:
            from backend.ontology_service.catalog import catalog
            native_result = catalog.clear_registration_metadata(deleted_ontology_ids)
            errors.extend({'ontology_id': identifier, 'error': 'Native catalog cleanup failed'} for identifier in native_result['failed'])
            from backend.depo_platform.maintenance import invalidate_shared_caches
            invalidate_shared_caches()
        except Exception:
            logger.exception('Native catalog reconciliation failed after old XSD cleanup')
            errors.append({'error': 'Native catalog reconciliation failed; retry cleanup with administrator review'})
    return {
        'status': 'partial' if errors else 'success', 'mode': 'apply',
        'deleted_count': len(deleted_ontology_ids), 'deleted_ontology_ids': deleted_ontology_ids,
        'neo4j_deleted_nodes': neo4j_deleted_by_id_or_source + neo4j_deleted_by_prefix,
        'batches': batches, 'errors': errors,
    }
