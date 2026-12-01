"""Profile-routed, governed source import boundary.

Raw engineering files are retained once, normalized only by a declared
adapter, then submitted to an already approved pipeline job.  This service
never publishes graph data and never creates or approves a job definition.
"""
from __future__ import annotations

import os
import asyncio
import re
from backend.depo_platform.service_urls import service_url
from pathlib import Path
from typing import Any

import httpx
from starlette.concurrency import run_in_threadpool

from backend.artifact_store import ArtifactStore
from backend.ceim.ap242_adapter import ap242_to_ceim_batch
from backend.ceim.contract import contract
from backend.ceim.plmxml_adapter import plmxml_to_ceim_batch
from backend.ceim.qif_adapter import qif_to_ceim_batch
from backend.ceim.reqif_adapter import reqif_to_ceim_batch
from backend.ceim.mbse_adapter import mbse_to_ceim_batch


def profile_for_filename(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    profiles = {
        ".stp": "ap242-step-mbd", ".step": "ap242-step-mbd", ".stpx": "ap242-step-mbd",
        ".reqif": "reqif", ".reqifz": "reqif", ".qif": "qif", ".plmxml": "plmxml",
        ".xmi": "sysml-v1", ".mdxml": "sysml-v1",
    }
    if suffix not in profiles:
        raise ValueError("No governed instance profile is registered for this extension; select a declared source profile for XML, JSON, XMI, XSD, or EXPRESS")
    return profiles[suffix]


class GovernedRunNotFound(Exception):
    """Data Flow confirmed that the submission does not have a retained run."""


class GovernedImportService:
    def __init__(self) -> None:
        self.pipeline_url = service_url("DATA_PIPELINE_SERVICE_URL", "http://127.0.0.1:8019/api/v1")
        from backend.depo_platform.network import service_request_timeout_seconds
        self.timeout = service_request_timeout_seconds()

    def normalize(self, *, filename: str, content: bytes, profile: str = "auto", source_system: str = "") -> dict[str, Any]:
        if not content:
            raise ValueError("Source content is empty")
        selected = profile_for_filename(filename) if profile in {"", "auto"} else profile.strip().lower()
        adapters = {
            "sysml-v1": lambda: mbse_to_ceim_batch(content, version="1"),
            "sysml-v2": lambda: mbse_to_ceim_batch(content, version="2"),
            "ap242-step-mbd": lambda: ap242_to_ceim_batch(content, filename=filename),
            "reqif": lambda: reqif_to_ceim_batch(content),
            "qif": lambda: qif_to_ceim_batch(content),
            "plmxml": lambda: plmxml_to_ceim_batch(content),
        }
        adapter = adapters.get(selected)
        if adapter is None:
            raise ValueError("The selected profile is not a governed instance profile")
        return {**adapter(), "profile": selected, "source_system": source_system or None}

    def retain_source(self, *, filename: str, content: bytes, normalized: dict[str, Any]) -> dict[str, Any]:
        profile = normalized["profile"]
        return ArtifactStore().ingest_bytes(
            content, filename=filename, kind=f"source-{normalized['standard']}",
            media_type=('application/json' if profile == 'sysml-v2' else
                        'text/plain' if profile == 'ap242-step-mbd' and Path(filename).suffix.lower() in {'.stp', '.step'}
                        else 'application/xml'),
            provenance={"profile": profile, "source_system": normalized["source_system"] or ""},
        )

    def review_scope(self, scope: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any] | None]:
        from fastapi import HTTPException
        from backend.depo_platform.network import service_bearer_headers

        headers = service_bearer_headers('GRAPH_READ_TOKEN', service_name='governed import review', endpoint=self.pipeline_url)
        job_id, version = scope['job_id'], scope['job_version']
        try:
            with httpx.Client(timeout=self.timeout, headers=headers, trust_env=False) as client:
                response = client.get(f"{self.pipeline_url}/pipeline/jobs/definitions/{job_id}/{version}")
                if response.status_code == 404:
                    raise HTTPException(409, 'The selected workflow version is unavailable')
                response.raise_for_status()
                definition = response.json()
                if (not isinstance(definition, dict) or definition.get('job_id') != job_id
                    or definition.get('version') != version or definition.get('lifecycle_state') != 'approved'
                    or definition.get('enabled') is not True or scope['standard'] not in definition.get('allowed_standards', ())):
                    raise HTTPException(409, 'Select an approved workflow version compatible with this source')
                configuration_id = scope.get('configuration_id')
                if not configuration_id:
                    return definition, None
                response = client.get(f"{self.pipeline_url}/pipeline/semantic/configurations/{configuration_id}")
                if response.status_code == 404:
                    raise HTTPException(409, 'The selected configuration is unavailable')
                response.raise_for_status()
                configuration = response.json()
                if not isinstance(configuration, dict) or configuration.get('configuration_id') != configuration_id:
                    raise HTTPException(409, 'The selected configuration does not match the retained baseline')
                return definition, configuration
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(503, 'Data Flow could not verify the governed import scope') from exc

    async def get_retained_run(self, run_id: str) -> dict[str, Any]:
        from urllib.parse import quote
        from fastapi import HTTPException
        from backend.depo_platform.network import service_bearer_headers

        endpoint = f"{self.pipeline_url}/pipeline/jobs/runs/{quote(run_id, safe='')}"
        headers = service_bearer_headers('GRAPH_READ_TOKEN', service_name='governed import reconciliation', endpoint=endpoint)
        try:
            async with httpx.AsyncClient(timeout=self.timeout, headers=headers, trust_env=False) as client:
                response = await client.get(endpoint)
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(503, 'The retained Data Flow run could not be verified') from exc
        if not isinstance(data, dict) or data.get('run_id') != run_id:
            raise HTTPException(503, 'Data Flow returned a different run identity')
        return data

    async def run_job(
        self, *, filename: str, content: bytes, job_id: str, job_version: str,
        profile: str = "auto", source_system: str = "", request_id: str = "", submission_id: str = "",
        change_scope: dict[str, Any] | None = None, recover_only: bool = False,
    ) -> dict[str, Any]:
        if not re.fullmatch(r'[a-z][a-z0-9-]{2,62}',job_id) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',job_version):
            raise ValueError('Select a valid configured job identity and version')
        normalized = await run_in_threadpool(self.normalize, filename=filename, content=content, profile=profile, source_system=source_system)
        # A secured deployment must not rely on the caller's browser context
        # reaching an internal service.  The ingestion service uses its scoped
        # execution credential; local disabled-auth remains loopback-only in
        # the data-pipeline service.
        from backend.depo_platform.network import gateway_subscription_headers, service_bearer_headers
        headers = gateway_subscription_headers(self.pipeline_url)
        if request_id:
            headers["X-Request-ID"] = request_id
        execution_token = os.getenv("DATA_PIPELINE_SERVICE_TOKEN", "").strip()
        if execution_token:
            headers["Authorization"] = f"Bearer {execution_token}"
        async with asyncio.timeout(self.timeout), httpx.AsyncClient(timeout=self.timeout, headers=headers, trust_env=False) as client:
            definition_response = await client.get(f"{self.pipeline_url}/pipeline/jobs/definitions/{job_id}/{job_version}",
                headers=service_bearer_headers('GRAPH_READ_TOKEN',service_name='configured job routing',endpoint=self.pipeline_url))
            from uuid import NAMESPACE_URL, uuid4, uuid5
            source_id = str(uuid5(NAMESPACE_URL, "eif:governed-import:" + submission_id)) if submission_id else str(uuid4())
            if definition_response.is_error and definition_response.status_code != 404:
                raise RuntimeError('Configured job could not be verified; no run was queued')
            definition = None if definition_response.status_code == 404 else definition_response.json()
            if definition_response.status_code != 404 and (
                not isinstance(definition, dict) or definition.get('job_id') != job_id or definition.get('version') != job_version
            ):
                raise RuntimeError('Configured job identity did not match; no run was queued')
            enabled = bool(definition and definition.get('lifecycle_state') == 'approved' and definition.get('enabled') is True)
            compatible = bool(definition and normalized['standard'] in definition.get('allowed_standards', []))
            receipt_only = recover_only or not (enabled and compatible)
            if receipt_only:
                if not submission_id:
                    if enabled:
                        raise ValueError(f"Selected job does not allow {normalized['standard']}; no run was queued.")
                    raise ValueError('Select an approved, enabled data-job definition')
                from hashlib import sha256
                artifact_id = 'sha256:' + sha256(content).hexdigest()
                file_object_id = source_id
            else:
                source = await run_in_threadpool(self.retain_source, filename=filename, content=content, normalized=normalized)
                artifact_id = source["artifact_id"]
                from backend.depo_platform.resource_identity import identify
                file_identity = await run_in_threadpool(
                    identify, 'FILE', 'ingestion', source_id, name=filename,
                    links={'artifact_id': artifact_id, 'content_sha256': artifact_id.removeprefix('sha256:'), 'workflow_id': job_id},
                )
                file_object_id = file_identity["object_id"]
            payload = {
                "standard": normalized["standard"], "representation": "normalized-ceim-v1",
                "ceim_version": normalized.get("ceim_version", contract.version), "entities": normalized["entities"],
                "relationships": normalized["relationships"], "artifact_ids": [artifact_id],
                "source_system": source_system or None, "source_file_id": file_object_id,
            }
            payload["approved_by"] = os.getenv("DATA_PIPELINE_SERVICE_ACTOR", "governed-ingestion-service")
            payload["approval_token"] = os.getenv("DATA_JOB_EXECUTION_TOKEN", execution_token)
            if submission_id:
                payload["idempotency_key"] = submission_id
            if change_scope:
                payload.update(change_scope)
            response = await client.post(f"{self.pipeline_url}/pipeline/jobs/definitions/{job_id}/{job_version}/run" + ("?receipt_only=true" if receipt_only else ""), json=payload)
        if response.status_code == 404 and recover_only:
            try:
                missing = response.json().get('detail') == 'No retained run matches this submission'
            except (AttributeError, ValueError):
                missing = False
            if missing:
                raise GovernedRunNotFound
        if response.status_code == 404 and receipt_only:
            from fastapi import HTTPException
            reason = 'The workflow is unavailable or does not support this source. No retained run was found for this submission.'
            raise HTTPException(409, reason)
        if response.status_code == 404:
            raise ValueError(f"Configured job {job_id}:{job_version} was not found; create and approve it before importing")
        if response.status_code == 409:
            from fastapi import HTTPException

            messages = {
                'Submission reference is already bound to different inputs':
                    'This import is bound to different inputs. Start a new import for the changed file or settings.',
                'Submission is active. Retry with the same reference.':
                    'This import is already being submitted. Retry from the same import row.',
                'Only an approved and enabled data-job definition can run':
                    'The selected Data Flow workflow is no longer approved and enabled.',
            }
            try:
                detail = response.json().get('detail')
            except (AttributeError, ValueError):
                detail = None
            raise HTTPException(409, messages.get(detail) if isinstance(detail, str) and detail in messages
                                else 'Data Flow could not accept this submission. Check the retained run before retrying.')
        if response.is_error:
            raise RuntimeError(f"Data pipeline returned HTTP {response.status_code}: {response.text[:500]}")
        result = response.json()
        preview_ids = {e["id"] for e in normalized["entities"][:2000]}
        return {"status": result.get("status", "completed"), "profile": normalized["profile"], "standard": normalized["standard"],
                "source_artifact_id": artifact_id, "source_summary": normalized["source_summary"],
                "data_job": result.get("configured_job"), "run_manifest": result.get("run_manifest"),
                "validation": result.get("validation"), "mapping": result.get("mapping"),
                "preview": {"entities": normalized["entities"][:2000],
                            "relationships": [r for r in normalized["relationships"] if r.get("source_id") in preview_ids and r.get("target_id") in preview_ids][:10000]},
                "preview_scope": "bounded source normalization, not publication evidence"}


governed_import = GovernedImportService()
