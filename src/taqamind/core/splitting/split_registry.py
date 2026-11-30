"""Core P1.6 LocalSplitRegistry and LocalRecordUsageRegistry implementations."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.leakage import (
    LeakageValidationResult,
    TrainingAuthorization,
)
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.splitting import SplitManifest
from taqamind.core.interfaces.training import DevelopmentSplit
from taqamind.core.interfaces.training_registry import (
    GuardedRecordUsageRegistry,
    RecordUsage,
    ValidatedSplitRegistry,
    find_previously_exposed_test_records,
)
from taqamind.core.registry._concurrency import locked_path
from taqamind.core.registry._json_store import (
    atomic_write_text,
    dump_json_model,
    fsync_directory,
    load_json_model,
    safe_resolve,
    write_marker_text,
)


class _PendingUsageBatchDescriptor(BaseModel):
    """Durable write-ahead descriptor for atomic multi-record usage publication."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: int = 1
    operation: Literal["record_usage_batch"] = "record_usage_batch"
    operation_id: UUID
    scope: RecordScope
    records: tuple[RecordUsage, ...] = Field(min_length=1)
    started_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class LocalSplitRegistry(ValidatedSplitRegistry):
    """Persist immutable SplitManifest, LeakageValidationResult, and TrainingAuthorization."""

    def __init__(self, registry_dir: str | Path) -> None:
        self._root = Path(registry_dir).resolve()

    def _split_path(self, factory_id: UUID, split_id: UUID) -> Path:
        return safe_resolve(self._root, "splits", str(factory_id), f"{split_id}.json")

    def _validation_path(self, factory_id: UUID, validation_id: UUID) -> Path:
        return safe_resolve(
            self._root, "leakage_validations", str(factory_id), f"{validation_id}.json"
        )

    def _validations_dir(self, factory_id: UUID) -> Path:
        return safe_resolve(self._root, "leakage_validations", str(factory_id))

    def _factory_lock(self, factory_id: UUID) -> Path:
        return safe_resolve(self._root, "splits", str(factory_id), ".split_registry.lock")

    def _get_split_unlocked(self, *, factory_id: UUID, split_id: UUID) -> SplitManifest:
        path = self._split_path(factory_id, split_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Split '{split_id}' not found.")
        manifest = load_json_model(path, SplitManifest)
        if manifest.context.factory_id != factory_id:
            raise RegistryScopeError("Stored split manifest factory mismatch.")
        if manifest.split_id != split_id:
            raise RegistryConsistencyError(f"Stored split '{path.name}' split_id mismatch.")
        return manifest

    def register_split(self, *, factory_id: UUID, manifest: SplitManifest) -> SplitManifest:
        if manifest.context.factory_id != factory_id:
            raise RegistryScopeError("Split manifest factory mismatch.")
        with locked_path(self._factory_lock(factory_id)):
            path = self._split_path(factory_id, manifest.split_id)
            if path.is_file():
                existing = load_json_model(path, SplitManifest)
                if existing == manifest:
                    return existing
                raise RegistryConflictError("Conflicting split manifest for existing split_id.")
            atomic_write_text(path, dump_json_model(manifest))
            return manifest

    def get_split(self, *, factory_id: UUID, split_id: UUID) -> SplitManifest:
        with locked_path(self._factory_lock(factory_id)):
            return self._get_split_unlocked(factory_id=factory_id, split_id=split_id)

    def register_leakage_validation(
        self, *, factory_id: UUID, validation: LeakageValidationResult
    ) -> None:
        if validation.manifest.context.factory_id != factory_id:
            raise RegistryScopeError("Leakage validation factory mismatch.")
        with locked_path(self._factory_lock(factory_id)):
            self._require_registered_manifest_unlocked(factory_id, validation.manifest)
            path = self._validation_path(factory_id, validation.validation_id)
            if path.is_file():
                existing = load_json_model(path, LeakageValidationResult)
                if existing == validation:
                    return
                raise RegistryConflictError("Conflicting leakage validation record.")
            atomic_write_text(path, dump_json_model(validation))

    def _require_registered_manifest_unlocked(
        self, factory_id: UUID, manifest: SplitManifest
    ) -> None:
        registered = self._get_split_unlocked(factory_id=factory_id, split_id=manifest.split_id)
        if registered != manifest:
            raise RegistryConflictError(
                "Leakage validation manifest differs from the registered split."
            )

    def _get_leakage_validation_unlocked(
        self, *, factory_id: UUID, validation_id: UUID
    ) -> LeakageValidationResult:
        path = self._validation_path(factory_id, validation_id)
        if not path.is_file():
            raise RegistryNotFoundError(f"Leakage validation '{validation_id}' not found.")
        validation = load_json_model(path, LeakageValidationResult)
        if validation.manifest.context.factory_id != factory_id:
            raise RegistryScopeError("Stored leakage validation factory mismatch.")
        if validation.validation_id != validation_id:
            raise RegistryConsistencyError(
                f"Stored leakage validation '{path.name}' validation_id mismatch."
            )
        self._require_registered_manifest_unlocked(factory_id, validation.manifest)
        return validation

    def get_leakage_validation(
        self, *, factory_id: UUID, validation_id: UUID
    ) -> LeakageValidationResult:
        with locked_path(self._factory_lock(factory_id)):
            return self._get_leakage_validation_unlocked(
                factory_id=factory_id, validation_id=validation_id
            )

    def find_leakage_validation_for_split(
        self, *, factory_id: UUID, split_id: UUID
    ) -> LeakageValidationResult | None:
        with locked_path(self._factory_lock(factory_id)):
            val_dir = self._validations_dir(factory_id)
            if not val_dir.is_dir():
                return None
            matches: list[LeakageValidationResult] = []
            for path in sorted(val_dir.iterdir(), key=lambda p: p.name):
                if (
                    not path.is_file()
                    or path.suffix != ".json"
                    or path.name.startswith(".tmp-")
                    or path.name.startswith(".pending_")
                ):
                    continue
                try:
                    validation = load_json_model(path, LeakageValidationResult)
                except (OSError, ValueError) as exc:
                    raise RegistryConsistencyError(
                        f"Corrupt or unreadable leakage validation file '{path.name}': {exc}",
                        diagnostics=(str(exc),),
                    ) from exc
                if validation.manifest.context.factory_id != factory_id:
                    raise RegistryConsistencyError(
                        f"Stored leakage validation '{path.name}' factory scope mismatch."
                    )
                if validation.manifest.split_id == split_id:
                    if path.name != f"{validation.validation_id}.json":
                        raise RegistryConsistencyError(
                            f"Stored leakage validation '{path.name}' validation_id mismatch."
                        )
                    self._require_registered_manifest_unlocked(factory_id, validation.manifest)
                    matches.append(validation)
            if not matches:
                return None
            first = matches[0]
            for other in matches[1:]:
                if (
                    other.manifest != first.manifest
                    or other.readiness.contract != first.readiness.contract
                    or other.eligible_for_training != first.eligible_for_training
                ):
                    raise RegistryConflictError(
                        f"Conflicting leakage validations registered for split '{split_id}'."
                    )
            eligible = [m for m in matches if m.eligible_for_training]
            return eligible[-1] if eligible else matches[-1]

    def issue_training_authorization(
        self, *, factory_id: UUID, validation_id: UUID
    ) -> TrainingAuthorization:
        validation = self.get_leakage_validation(factory_id=factory_id, validation_id=validation_id)
        return TrainingAuthorization.from_validation(validation)

    def verify_training_authorization(
        self, *, factory_id: UUID, authorization: TrainingAuthorization
    ) -> None:
        if authorization.development_split.context.factory_id != factory_id:
            raise RegistryScopeError("Authorization factory mismatch.")
        validation = self.get_leakage_validation(
            factory_id=factory_id, validation_id=authorization.leakage_validation_id
        )
        validation.require_training_eligibility()
        if authorization.development_split != DevelopmentSplit.from_manifest(validation.manifest):
            raise RegistryConflictError("Authorization split mismatch.")


class LocalRecordUsageRegistry(GuardedRecordUsageRegistry):
    """Append-only local JSON persistence for historical ML record exposures."""

    def __init__(self, registry_dir: str | Path) -> None:
        self._root = Path(registry_dir).resolve()

    def _scope_dir(self, scope: RecordScope) -> Path:
        return safe_resolve(
            self._root,
            "record_usage",
            str(scope.factory_id),
            scope.domain,
            scope.process,
            scope.dataset_id,
            scope.identity_namespace,
            scope.identity_version,
        )

    def _scope_lock(self, scope: RecordScope) -> Path:
        return safe_resolve(self._scope_dir(scope), ".usage.lock")

    def _pending_descriptor_path(self, scope: RecordScope, operation_id: UUID) -> Path:
        return safe_resolve(self._scope_dir(scope), f".pending_usage_{operation_id}.json")

    def _validate_persisted_usage_unlocked(self, *, path: Path, scope: RecordScope) -> RecordUsage:
        try:
            existing = load_json_model(path, RecordUsage)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                f"Corrupt or unreadable RecordUsage file '{path.name}': {exc}",
                diagnostics=(str(exc),),
            ) from exc
        if existing.scope != scope or path.stem != str(existing.usage_id):
            raise RegistryConsistencyError(
                f"Stored RecordUsage file '{path.name}' failed scope or filename check."
            )
        return existing

    def _reconcile_pending_locked(self, *, scope: RecordScope) -> None:
        scope_dir = self._scope_dir(scope)
        if not scope_dir.is_dir():
            return
        pending_files = sorted(
            path
            for path in scope_dir.iterdir()
            if path.is_file() and path.name.startswith(".pending_")
        )
        for desc_path in pending_files:
            if not (desc_path.name.startswith(".pending_usage_") and desc_path.suffix == ".json"):
                raise RegistryConsistencyError(
                    f"USAGE_RECOVERY_REQUIRED: Unexpected pending descriptor '{desc_path.name}'.",
                    diagnostics=(desc_path.name,),
                )
            try:
                descriptor = load_json_model(desc_path, _PendingUsageBatchDescriptor)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"USAGE_RECOVERY_FAILED: Corrupt pending usage descriptor "
                    f"'{desc_path.name}': {exc}",
                    diagnostics=(str(exc),),
                ) from exc

            if descriptor.schema_version != 1 or descriptor.scope != scope:
                raise RegistryConsistencyError(
                    f"USAGE_RECOVERY_FAILED: Pending usage descriptor '{desc_path.name}' "
                    "does not match requested scope or schema version.",
                    diagnostics=(desc_path.name,),
                )
            if f".pending_usage_{descriptor.operation_id}.json" != desc_path.name:
                raise RegistryConsistencyError(
                    f"USAGE_RECOVERY_FAILED: Pending usage descriptor '{desc_path.name}' "
                    "operation_id mismatch.",
                    diagnostics=(desc_path.name,),
                )

            expected_by_id: dict[UUID, RecordUsage] = {}
            missing_writes: list[tuple[Path, RecordUsage]] = []
            for rec in descriptor.records:
                if rec.scope != scope:
                    raise RegistryConsistencyError(
                        "USAGE_RECOVERY_FAILED: Descriptor contains record with mismatched scope."
                    )
                prior = expected_by_id.get(rec.usage_id)
                if prior is not None:
                    if prior != rec:
                        raise RegistryConsistencyError(
                            "USAGE_RECOVERY_FAILED: Descriptor contains conflicting duplicate "
                            "usage_id."
                        )
                    continue
                expected_by_id[rec.usage_id] = rec
                rec_path = safe_resolve(scope_dir, f"{rec.usage_id}.json")
                if rec_path.is_file():
                    existing = self._validate_persisted_usage_unlocked(path=rec_path, scope=scope)
                    if existing != rec:
                        raise RegistryConsistencyError(
                            f"USAGE_RECOVERY_CONFLICT: Persisted RecordUsage '{rec_path.name}' "
                            "does not match pending batch descriptor.",
                            diagnostics=(rec_path.name,),
                        )
                else:
                    missing_writes.append((rec_path, rec))

            for rec_path, rec in missing_writes:
                atomic_write_text(rec_path, dump_json_model(rec))

            for usage_id, rec in expected_by_id.items():
                rec_path = safe_resolve(scope_dir, f"{usage_id}.json")
                if not rec_path.is_file():
                    raise RegistryConsistencyError(
                        f"USAGE_RECOVERY_FAILED: RecordUsage '{rec_path.name}' missing after "
                        "recovery."
                    )
                verified = self._validate_persisted_usage_unlocked(path=rec_path, scope=scope)
                if verified != rec:
                    raise RegistryConsistencyError(
                        f"USAGE_RECOVERY_CONFLICT: Verified RecordUsage '{rec_path.name}' mismatch."
                    )

            desc_path.unlink(missing_ok=True)
            fsync_directory(scope_dir)

    def record_usage(self, *, scope: RecordScope, usages: tuple[RecordUsage, ...]) -> None:
        if not usages:
            return
        with locked_path(self._scope_lock(scope)):
            self._reconcile_pending_locked(scope=scope)
            self._record_usage_locked(scope=scope, usages=usages)

    def record_usage_if_test_unexposed(
        self, *, scope: RecordScope, manifest: SplitManifest, usages: tuple[RecordUsage, ...]
    ) -> None:
        with locked_path(self._scope_lock(scope)):
            self._reconcile_pending_locked(scope=scope)
            history = self._get_history_locked(scope=scope, record_ids=manifest.test.record_ids)
            exposed = find_previously_exposed_test_records(
                manifest=manifest, scope=scope, history=history
            )
            if exposed:
                raise DataAccessDeniedError(
                    "Protected test records already exposed in prior ML history."
                )
            self._record_usage_locked(scope=scope, usages=usages)

    def _record_usage_locked(self, *, scope: RecordScope, usages: tuple[RecordUsage, ...]) -> None:
        scope_dir = self._scope_dir(scope)
        pending: list[tuple[Path, RecordUsage]] = []
        seen_in_batch: dict[UUID, RecordUsage] = {}
        for usage in usages:
            if usage.scope != scope:
                raise RegistryScopeError("RecordUsage scope mismatch.")

            prior_in_batch = seen_in_batch.get(usage.usage_id)
            if prior_in_batch is not None:
                if prior_in_batch != usage:
                    raise RegistryConflictError(
                        "Conflicting RecordUsage entries with duplicate usage_id inside batch."
                    )
                continue
            seen_in_batch[usage.usage_id] = usage

            path = safe_resolve(scope_dir, f"{usage.usage_id}.json")
            if path.is_file():
                existing = self._validate_persisted_usage_unlocked(path=path, scope=scope)
                if existing != usage:
                    raise RegistryConflictError("Conflicting RecordUsage for existing usage_id.")
                continue
            pending.append((path, usage))

        if not pending:
            return

        op_id = uuid4()
        descriptor = _PendingUsageBatchDescriptor(
            operation_id=op_id,
            scope=scope,
            records=tuple(seen_in_batch.values()),
        )
        desc_path = self._pending_descriptor_path(scope, op_id)
        write_marker_text(desc_path, dump_json_model(descriptor))

        created_paths: list[Path] = []
        attempted_path: Path | None = None
        try:
            for path, usage in pending:
                attempted_path = path
                atomic_write_text(path, dump_json_model(usage))
                created_paths.append(path)
                attempted_path = None
            for usage_id, expected_usage in seen_in_batch.items():
                verify_path = safe_resolve(scope_dir, f"{usage_id}.json")
                if not verify_path.is_file():
                    raise RegistryConsistencyError(
                        f"Usage publication verification failed: missing '{verify_path.name}'."
                    )
                verified = self._validate_persisted_usage_unlocked(path=verify_path, scope=scope)
                if verified != expected_usage:
                    raise RegistryConsistencyError(
                        f"Usage publication verification mismatch for '{verify_path.name}'."
                    )
        except BaseException:
            # A failed directory flush can leave the replacement visible.
            if attempted_path is not None and attempted_path.exists():
                raise
            rollback_failed = False
            for created in reversed(created_paths):
                try:
                    created.unlink(missing_ok=True)
                except OSError:
                    rollback_failed = True
            if not rollback_failed:
                try:
                    desc_path.unlink(missing_ok=True)
                    fsync_directory(scope_dir)
                except OSError:
                    pass
            raise

        desc_path.unlink(missing_ok=True)
        fsync_directory(scope_dir)

    def get_history(
        self, *, scope: RecordScope, record_ids: tuple[UUID, ...]
    ) -> tuple[RecordUsage, ...]:
        with locked_path(self._scope_lock(scope)):
            self._reconcile_pending_locked(scope=scope)
            return self._get_history_locked(scope=scope, record_ids=record_ids)

    def _get_history_locked(
        self, *, scope: RecordScope, record_ids: tuple[UUID, ...]
    ) -> tuple[RecordUsage, ...]:
        scope_dir = self._scope_dir(scope)
        if not scope_dir.is_dir():
            return ()
        wanted = set(record_ids)
        paths = sorted(
            path
            for path in scope_dir.iterdir()
            if path.is_file()
            and path.suffix == ".json"
            and not path.name.startswith(".tmp-")
            and not path.name.startswith(".pending_")
        )
        matched: list[RecordUsage] = []
        for path in paths:
            usage = self._validate_persisted_usage_unlocked(path=path, scope=scope)
            if usage.record_id in wanted:
                matched.append(usage)
        matched.sort(key=lambda u: (u.exposed_at, str(u.usage_id)))
        return tuple(matched)
