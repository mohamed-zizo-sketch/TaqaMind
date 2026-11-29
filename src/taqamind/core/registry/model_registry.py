"""Core P1.8 local ModelRegistry implementation with single-active-model & atomic rollback."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import FinalEvaluationResult
from taqamind.core.interfaces.model_registry import (
    ModelRegistry,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
    ModelTransitionRequest,
    ModelVersion,
    validate_model_transition,
)
from taqamind.core.interfaces.storage import ModelArtifactStorage
from taqamind.core.registry._concurrency import locked_path
from taqamind.core.registry._json_store import (
    atomic_write_text,
    dump_json_model,
    fsync_directory,
    iter_json_models,
    load_json_model,
    safe_resolve,
    write_marker_text,
)


class LocalModelRegistry(ModelRegistry):
    """JSON-backed factory-scoped model registry with locked reads and resilient rollback."""

    def __init__(
        self,
        *,
        root_dir: Path,
        model_storage: ModelArtifactStorage,
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._model_storage = model_storage

    def _scope_dir(self, scope: ModelScope) -> Path:
        return safe_resolve(
            self._root,
            f"{scope.factory_id}/{scope.domain}/{scope.process}/{scope.task_id}",
        )

    def _versions_dir(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "versions")

    def _version_path(self, scope: ModelScope, model_version_id: UUID) -> Path:
        return safe_resolve(self._versions_dir(scope), f"{model_version_id}.json")

    def _audit_log_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "transitions.jsonl")

    def _lock_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "registry.lock")

    def _pending_transition_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), ".pending_transition.json")

    def _require_consistent_scope_unlocked(self, scope: ModelScope) -> None:
        pending = self._pending_transition_path(scope)
        if pending.is_file():
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Incomplete model lifecycle transition "
                "detected in scope; authoritative model access is blocked until explicit recovery.",
                diagnostics=(f"Pending transition marker exists: {pending.name}",),
            )

    def _get_active_unlocked(self, *, scope: ModelScope) -> ModelRegistryEntry | None:
        self._require_consistent_scope_unlocked(scope)
        active = [
            entry
            for entry in iter_json_models(self._versions_dir(scope), ModelRegistryEntry)
            if entry.status == ModelStatus.ACTIVE
        ]
        if len(active) > 1:
            raise RegistryConsistencyError(
                "Multiple active models detected in scope.",
                diagnostics=tuple(str(entry.version.model_version_id) for entry in active),
            )
        return active[0] if active else None

    def register_candidate(
        self,
        *,
        scope: ModelScope,
        version: ModelVersion,
    ) -> ModelRegistryEntry:
        scope.validate_identity(version.identity)
        with self._model_storage.open_verified(
            factory_id=scope.factory_id,
            reference=version.artifact,
        ):
            pass

        path = self._version_path(scope, version.model_version_id)
        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            if path.exists():
                existing = load_json_model(path, ModelRegistryEntry)
                if existing.version != version:
                    raise RegistryConflictError(
                        f"Conflicting model version '{version.model_version_id}' already exists."
                    )
                return existing
            entry = ModelRegistryEntry(
                version=version,
                status=ModelStatus.CANDIDATE,
                updated_at=max(version.created_at, datetime.now(UTC)),
            )
            atomic_write_text(path, dump_json_model(entry))
            return entry

    def apply_evaluation(
        self,
        *,
        scope: ModelScope,
        model_version_id: UUID,
        evaluation: FinalEvaluationResult,
    ) -> ModelRegistryEntry:
        path = self._version_path(scope, model_version_id)
        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            if not path.exists():
                raise RegistryNotFoundError(f"Model version '{model_version_id}' not found.")
            entry = load_json_model(path, ModelRegistryEntry)
            updated = entry.apply_evaluation(evaluation)
            atomic_write_text(path, dump_json_model(updated))
            return updated

    def get(
        self,
        *,
        scope: ModelScope,
        model_version_id: UUID,
    ) -> ModelRegistryEntry:
        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            path = self._version_path(scope, model_version_id)
            if not path.exists():
                raise RegistryNotFoundError(f"Model version '{model_version_id}' not found.")
            return load_json_model(path, ModelRegistryEntry)

    def get_active(
        self,
        *,
        scope: ModelScope,
    ) -> ModelRegistryEntry | None:
        with locked_path(self._lock_path(scope)):
            return self._get_active_unlocked(scope=scope)

    def list_versions(
        self,
        *,
        scope: ModelScope,
    ) -> tuple[ModelRegistryEntry, ...]:
        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            entries = list(iter_json_models(self._versions_dir(scope), ModelRegistryEntry))
            entries.sort(key=lambda e: (e.version.created_at, str(e.version.model_version_id)))
            return tuple(entries)

    def transition(
        self,
        *,
        request: ModelTransitionRequest,
    ) -> ModelRegistryEntry:
        scope = request.scope
        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            target_path = self._version_path(scope, request.target_model_version_id)
            if not target_path.exists():
                raise RegistryNotFoundError(
                    f"Target model '{request.target_model_version_id}' not found."
                )
            target = load_json_model(target_path, ModelRegistryEntry)
            active = self._get_active_unlocked(scope=scope)

            validate_model_transition(request=request, target=target, active=active)

            # Verify target bundle integrity before mutating any persisted model status.
            with self._model_storage.open_verified(
                factory_id=scope.factory_id,
                reference=target.version.artifact,
            ):
                pass

            now = datetime.now(UTC)
            active_path: Path | None = None
            active_backup: str | None = None
            archived: ModelRegistryEntry | None = None
            target_backup = target_path.read_text(encoding="utf-8")
            if active is not None:
                active_path = self._version_path(scope, active.version.model_version_id)
                active_backup = active_path.read_text(encoding="utf-8")
                archived = ModelRegistryEntry(
                    version=active.version,
                    status=ModelStatus.ARCHIVED,
                    evaluation_id=active.evaluation_id,
                    updated_at=max(now, active.updated_at),
                )

            activated = ModelRegistryEntry(
                version=target.version,
                status=ModelStatus.ACTIVE,
                evaluation_id=target.evaluation_id,
                updated_at=max(now, target.updated_at),
            )

            audit_path = self._audit_log_path(scope)
            audit_backup: str | None = (
                audit_path.read_text(encoding="utf-8") if audit_path.is_file() else None
            )
            audit_record = {
                "action": request.action.value,
                "target_model_version_id": str(request.target_model_version_id),
                "previous_active_model_version_id": (
                    str(active.version.model_version_id) if active is not None else None
                ),
                "requested_by": request.requested_by,
                "reason": request.reason,
                "timestamp": now.isoformat(),
            }
            new_audit_content = (audit_backup or "") + json.dumps(audit_record) + "\n"

            marker_path = self._pending_transition_path(scope)
            write_marker_text(
                marker_path,
                json.dumps(
                    {
                        "action": request.action.value,
                        "target_model_version_id": str(request.target_model_version_id),
                        "previous_active_model_version_id": (
                            str(active.version.model_version_id) if active is not None else None
                        ),
                        "started_at": now.isoformat(),
                    },
                    indent=2,
                ),
            )

            active_written = False
            target_written = False
            audit_written = False
            try:
                if active_path is not None and archived is not None:
                    atomic_write_text(active_path, dump_json_model(archived))
                    active_written = True

                atomic_write_text(target_path, dump_json_model(activated))
                target_written = True

                atomic_write_text(audit_path, new_audit_content)
                audit_written = True
            except BaseException:
                rollback_errors: list[str] = []
                # Restore previous active model FIRST so a persistent target-path failure
                # never leaves the scope with zero active models.
                if active_written and active_path is not None and active_backup is not None:
                    try:
                        atomic_write_text(active_path, active_backup)
                    except BaseException as rb_exc:
                        rollback_errors.append(f"active_restore: {rb_exc}")

                if target_written:
                    try:
                        atomic_write_text(target_path, target_backup)
                    except BaseException as rb_exc:
                        rollback_errors.append(f"target_restore: {rb_exc}")

                if audit_written:
                    try:
                        if audit_backup is None:
                            audit_path.unlink(missing_ok=True)
                        else:
                            atomic_write_text(audit_path, audit_backup)
                    except BaseException as rb_exc:
                        rollback_errors.append(f"audit_restore: {rb_exc}")

                if not rollback_errors:
                    marker_path.unlink(missing_ok=True)
                    fsync_directory(self._scope_dir(scope))
                else:
                    try:
                        write_marker_text(
                            marker_path,
                            json.dumps(
                                {
                                    "action": request.action.value,
                                    "status": "rollback_incomplete",
                                    "rollback_errors": rollback_errors,
                                },
                                indent=2,
                            ),
                        )
                    except OSError:
                        pass
                raise

            marker_path.unlink(missing_ok=True)
            fsync_directory(self._scope_dir(scope))
            return activated


__all__ = ["LocalModelRegistry"]
