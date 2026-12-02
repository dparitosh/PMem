"""
Durable workflow artifact storage.

Each workflow task gets a stable folder under uploads/workflow_artifacts/<task_id>/ by default.
Generated files are recorded in manifest.json so UI/API services can show what
was produced and downstream workflows can reuse outputs without relying on
in-memory task state.
"""

import json
import mimetypes
import os
import re
import hashlib
import threading
import uuid
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional
from contextlib import contextmanager
from functools import wraps
from backend.eif_platform.ontology_maintenance import ontology_writer


def task_writer(function):
    @ontology_writer
    @wraps(function)
    def guarded(cls, task_id, *args, **kwargs):
        with cls._task_lock(task_id): return function(cls, task_id, *args, **kwargs)
    return guarded



def _temp_name() -> str:
    """Short sibling temp name: keeps artifact paths under the Windows 260-character limit."""
    return f".{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp"

class WorkflowArtifactService:
    ARTIFACT_ROOT = Path(
        os.getenv("WORKFLOW_ARTIFACT_ROOT")
        or str(Path(__file__).parent.parent.parent / "uploads" / "workflow_artifacts")
    )
    _manifest_lock = threading.RLock()
    _held_locks = threading.local()

    @classmethod
    def _registry(cls):
        if not (os.getenv('EIF_DATABASE_URL') or os.getenv('DATABASE_URL')): return None
        from backend.mesh_store import PostgresRegistry
        return PostgresRegistry('workflow_artifact_manifests_v1')

    @classmethod
    @contextmanager
    def _task_lock(cls, task_id):
        from backend.eif_platform.import_cleanup import cleared
        if cleared(task_id, cls.ARTIFACT_ROOT):
            raise ValueError('Import workflow was cleared by an administrator')
        key = str(cls.task_dir(task_id).resolve())
        with cls._manifest_lock:
            held = getattr(cls._held_locks, 'tasks', set())
            if key in held:
                yield
                return
            registry = cls._registry()
            if registry is not None:
                lock = registry.advisory_lock(task_id)
            else:
                from backend.artifact_store import ArtifactStore
                lock = ArtifactStore(root=cls.ARTIFACT_ROOT)._write_lock(cls.task_dir(task_id))
            with lock as acquired:
                if acquired is False: raise ValueError('Workflow artifact task is being updated; retry')
                cls._held_locks.tasks = held | {key}
                try: yield
                finally: cls._held_locks.tasks = held

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @classmethod
    def task_dir(cls, task_id: str) -> Path:
        raw_task = str(task_id or "").strip()
        if not raw_task:
            raise ValueError("task_id is required")
        safe_task = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_task)
        if safe_task != raw_task:
            safe_task = f"{safe_task}_{hashlib.sha256(raw_task.encode('utf-8')).hexdigest()[:10]}"
        return cls.ARTIFACT_ROOT / safe_task

    @classmethod
    def manifest_path(cls, task_id: str) -> Path:
        return cls.task_dir(task_id) / "manifest.json"

    @classmethod
    @ontology_writer
    def ensure_task(cls, task_id: str, workflow_id: str = "", filename: str = "") -> Path:
        with cls._task_lock(task_id):
            root = cls.task_dir(task_id)
            for folder in ("source", "preview", "ontology", "validation", "reports", "manifests"):
                (root / folder).mkdir(parents=True, exist_ok=True)

            manifest = cls.get_manifest(task_id) or {
                "task_id": task_id,
                "workflow_id": workflow_id,
                "source_filename": filename,
                "created_at": cls._now(),
                "updated_at": cls._now(),
                "artifacts": [],
            }
            if workflow_id and not manifest.get("workflow_id"):
                manifest["workflow_id"] = workflow_id
            if filename and not manifest.get("source_filename"):
                manifest["source_filename"] = filename
            cls._write_manifest(task_id, manifest)
            return root

    @classmethod
    def _write_manifest(cls, task_id: str, manifest: Dict[str, Any]) -> None:
        with cls._task_lock(task_id):
            path = cls.manifest_path(task_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            manifest["updated_at"] = cls._now()
            temp_path = path.with_name(_temp_name())
            try:
                with open(temp_path, "w", encoding="utf-8") as handle:
                    json.dump(manifest, handle, indent=2, ensure_ascii=True, default=str)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp_path, path)
                registry = cls._registry()
                if registry is not None: registry.put(task_id, manifest)
            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)

    @classmethod
    def get_manifest(cls, task_id: str) -> Optional[Dict[str, Any]]:
        from backend.eif_platform.import_cleanup import cleared
        if cleared(task_id, cls.ARTIFACT_ROOT):
            return None
        registry = cls._registry()
        retained = registry.get(task_id) if registry is not None else None
        path = cls.manifest_path(task_id)
        if retained is None and not path.exists():
            return None
        try:
            manifest = retained if retained is not None else json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(manifest, dict) or not isinstance(manifest.get('artifacts', []), list):
                raise ValueError('Invalid manifest shape')
            if any(not isinstance(item, dict) for item in manifest.get('artifacts', [])):
                raise ValueError('Invalid artifact entry')
        except (ValueError, UnicodeError) as exc:
            from fastapi import HTTPException
            raise HTTPException(503, 'Retained artifact manifest is invalid; restore it from backup before retrying. No artifacts were deleted.') from exc
        for artifact in manifest.get("artifacts", []):
            artifact.pop("absolute_path", None)
        return manifest

    @classmethod
    def resolve_artifact_path(cls, task_id: str, artifact_path: str) -> Optional[Path]:
        manifest = cls.get_manifest(task_id)
        if not manifest:
            return None
        normalized = Path(artifact_path).as_posix().lstrip("/")
        if not any(a.get("path") == normalized for a in manifest.get("artifacts", [])):
            return None
        root = cls.task_dir(task_id).resolve()
        candidate = (root / normalized).resolve()
        if root != candidate and root not in candidate.parents:
            return None
        return candidate if candidate.exists() else None

    @classmethod
    @task_writer
    def write_bytes(
        cls,
        task_id: str,
        category: str,
        filename: str,
        content: bytes,
        artifact_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        cls.ensure_task(task_id)
        safe_category = re.sub(r"[^a-zA-Z0-9_-]", "_", category or "reports")
        safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", filename or "artifact.bin")
        rel_path = Path(safe_category) / safe_name
        abs_path = cls.task_dir(task_id) / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = abs_path.with_name(_temp_name())
        try:
            temp_path.write_bytes(content)
            os.replace(temp_path, abs_path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
        return cls._record(task_id, rel_path, artifact_type, metadata)

    @classmethod
    @task_writer
    def copy_file(
        cls,
        task_id: str,
        category: str,
        filename: str,
        source_path: str | Path,
        artifact_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Stream a local file into durable artifact storage using atomic replacement."""
        cls.ensure_task(task_id)
        source = Path(source_path).resolve()
        if not source.is_file():
            raise FileNotFoundError(f"Artifact source file not found: {source}")
        safe_category = re.sub(r"[^a-zA-Z0-9_-]", "_", category or "source")
        safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "_", filename or source.name or "artifact.bin")
        rel_path = Path(safe_category) / safe_name
        abs_path = cls.task_dir(task_id) / rel_path
        abs_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = abs_path.with_name(_temp_name())
        try:
            with source.open("rb") as input_handle, temp_path.open("wb") as output_handle:
                shutil.copyfileobj(input_handle, output_handle, length=1024 * 1024)
                output_handle.flush()
                os.fsync(output_handle.fileno())
            os.replace(temp_path, abs_path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
        return cls._record(task_id, rel_path, artifact_type, metadata)

    @classmethod
    def write_text(
        cls,
        task_id: str,
        category: str,
        filename: str,
        content: str,
        artifact_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return cls.write_bytes(
            task_id=task_id,
            category=category,
            filename=filename,
            content=(content or "").encode("utf-8"),
            artifact_type=artifact_type,
            metadata=metadata,
        )

    @classmethod
    def write_json(
        cls,
        task_id: str,
        category: str,
        filename: str,
        content: Any,
        artifact_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        return cls.write_text(
            task_id=task_id,
            category=category,
            filename=filename,
            content=json.dumps(content, indent=2, ensure_ascii=True, default=str),
            artifact_type=artifact_type,
            metadata=metadata,
        )

    @classmethod
    def _record(
        cls,
        task_id: str,
        rel_path: Path,
        artifact_type: str,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        abs_path = cls.task_dir(task_id) / rel_path
        with cls._task_lock(task_id):
            manifest = cls.get_manifest(task_id) or {
                "task_id": task_id,
                "created_at": cls._now(),
                "artifacts": [],
            }
            rel_posix = rel_path.as_posix()
            checksum = hashlib.sha256()
            if abs_path.is_file():
                with abs_path.open("rb") as handle:
                    for block in iter(lambda: handle.read(1024 * 1024), b""):
                        checksum.update(block)
            artifact = {
                "id": hashlib.sha256(f"{artifact_type}:{rel_posix}".encode("utf-8")).hexdigest()[:20],
                "type": artifact_type,
                "path": rel_posix,
                "size_bytes": abs_path.stat().st_size if abs_path.exists() else 0,
                "sha256": checksum.hexdigest() if abs_path.is_file() else "",
                "mime_type": mimetypes.guess_type(abs_path.name)[0] or "application/octet-stream",
                "created_at": cls._now(),
                "metadata": metadata or {},
            }
            artifacts = [a for a in manifest.get("artifacts", []) if a.get("path") != rel_posix]
            artifacts.append(artifact)
            manifest["artifacts"] = artifacts
            cls._write_manifest(task_id, manifest)
            return artifact
