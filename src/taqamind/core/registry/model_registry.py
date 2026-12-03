"""Authoritative local ModelRegistry with commit-point recovery and O(1) indexes."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.interfaces.artifacts import SHA256Digest, calculate_bytes_sha256
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
    RegistryNotFoundError,
)
from taqamind.core.interfaces.evaluation import EvaluationDecision, FinalEvaluationResult
from taqamind.core.interfaces.model_registry import (
    ActiveModelSnapshot,
    ActiveScopeState,
    AuthoritativeModelLifecycleRegistry,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRecord,
    ModelTransitionRequest,
    ModelVersion,
    PromotionComparison,
    ScopeReconciliationReport,
    build_promotion_comparison_from_evaluation,
    validate_model_transition,
)
from taqamind.core.interfaces.storage import ModelArtifactStorage
from taqamind.core.interfaces.training_registry import (
    AuthoritativeEvaluationReader,
    TrainingMode,
    TrainingRegistry,
    canonical_record_fingerprint,
)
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


class _ScopeIndex(BaseModel):
    """Durable per-scope index enabling O(1) version numbering and transition sequencing."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    index_version: Literal[1] = 1
    scope: ModelScope
    highest_version_number: int = Field(default=0, ge=0)
    last_event_sequence: int = Field(default=0, ge=0)
    activated_version_ids: tuple[UUID, ...] = ()
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class _TransitionRequestReceipt(BaseModel):
    """Immutable idempotency receipt bound to a committed transition event."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_version: Literal[1] = 1
    request_id: UUID
    request_sha256: SHA256Digest
    transition_id: UUID
    sequence_number: int | None = Field(default=None, ge=1)
    resulting_entry: ModelRegistryEntry
    recorded_at: datetime


class _PendingRegistrationJournal(BaseModel):
    """Crash-recovery journal covering atomic candidate registration and index initialization."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    journal_version: Literal[1] = 1
    registration_id: UUID
    scope: ModelScope
    entry: ModelRegistryEntry
    before_index: _ScopeIndex
    after_index: _ScopeIndex
    before_pointer: ActiveScopeState
    after_pointer: ActiveScopeState
    started_at: datetime


class _PendingTransitionJournal(BaseModel):
    """Before/after crash-recovery journal written prior to mutating scope state."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    journal_version: Literal[1] = 1
    transition_id: UUID
    request_id: UUID
    request_sha256: SHA256Digest
    scope: ModelScope
    action: ModelTransitionAction
    before_target: ModelRegistryEntry
    before_previous_active: ModelRegistryEntry | None = None
    before_pointer: ActiveScopeState
    before_index: _ScopeIndex | None = None
    after_target: ModelRegistryEntry
    after_previous_active: ModelRegistryEntry | None = None
    after_pointer: ActiveScopeState
    after_index: _ScopeIndex | None = None
    transition_record: ModelTransitionRecord
    request_receipt: _TransitionRequestReceipt
    started_at: datetime


class _LegacyAuditRecord(BaseModel):
    """Validated legacy transitions.jsonl line for pre-WP08 audit governance."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action: ModelTransitionAction
    target_model_version_id: UUID
    previous_active_model_version_id: UUID | None = None
    requested_by: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    timestamp: datetime


def _canonical_request_digest(request: ModelTransitionRequest) -> str:
    """Compute canonical SHA-256 over semantic transition request fields."""
    payload = request.model_dump(mode="json")
    if isinstance(payload.get("comparison"), dict):
        payload["comparison"].pop("comparison_id", None)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return calculate_bytes_sha256(canonical.encode("utf-8"))


def _file_matches_sha256(path: Path, expected_sha256: str) -> bool:
    """Compare persisted UTF-8 text content via normalized SHA-256."""
    if not path.is_file():
        return False
    try:
        normalized = path.read_text(encoding="utf-8").encode("utf-8")
        return calculate_bytes_sha256(normalized) == expected_sha256
    except (OSError, UnicodeDecodeError):
        return False


def _comparisons_match(supplied: PromotionComparison, expected: PromotionComparison) -> bool:
    """Require exact canonical equality excluding ephemeral generated comparison_id."""
    return supplied.model_copy(update={"comparison_id": expected.comparison_id}) == expected


def _dir_has_json_files(directory: Path) -> bool:
    """Check in O(1) whether directory contains at least one non-temporary JSON file."""
    if not directory.is_dir():
        return False
    with os.scandir(directory) as it:
        for item in it:
            if (
                item.is_file()
                and item.name.endswith(".json")
                and not item.name.startswith(".tmp-")
                and not item.name.startswith(".pending_")
            ):
                return True
    return False


def _validate_transition_journal(journal: _PendingTransitionJournal, scope: ModelScope) -> None:
    """Verify internal cross-field consistency of a pending transition journal."""
    rec = journal.transition_record
    rcpt = journal.request_receipt
    if journal.scope != scope or rec.scope != scope:
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending journal scope mismatch."
        )
    if (
        journal.before_pointer.scope != scope
        or journal.after_pointer.scope != scope
        or journal.transition_id != rec.transition_id
        or journal.transition_id != rcpt.transition_id
        or journal.request_id != rec.request_id
        or journal.request_id != rcpt.request_id
        or journal.request_sha256 != rec.request_sha256
        or journal.request_sha256 != rcpt.request_sha256
        or journal.action != rec.action
    ):
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending journal identifiers are inconsistent."
        )
    if (
        journal.after_target.status != ModelStatus.ACTIVE
        or journal.after_target != rcpt.resulting_entry
        or journal.after_pointer.active_model_version_id
        != journal.after_target.version.model_version_id
        or rec.target_model_version_id != journal.after_target.version.model_version_id
        or rec.new_target_status != ModelStatus.ACTIVE
        or rec.prior_target_status != journal.before_target.status
        or journal.after_pointer.active_generation != rec.new_active_generation
        or rec.new_active_generation != journal.before_pointer.active_generation + 1
        or rec.previous_active_generation != journal.before_pointer.active_generation
        or journal.after_pointer.activation_id != rec.activation_id
        or rec.evaluation_id != journal.after_target.evaluation_id
        or rec.target_artifact_id != journal.after_target.version.artifact.artifact_id
        or rec.target_artifact_sha256 != journal.after_target.version.artifact.content_sha256
    ):
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending journal state invariants violated."
        )
    if journal.before_previous_active is not None:
        if (
            journal.after_previous_active is None
            or journal.after_previous_active.status != ModelStatus.ARCHIVED
            or journal.before_previous_active.status != ModelStatus.ACTIVE
            or rec.previous_active_model_version_id
            != journal.before_previous_active.version.model_version_id
            or journal.after_previous_active.version != journal.before_previous_active.version
        ):
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending journal previous active state invalid."
            )
    elif (
        journal.after_previous_active is not None
        or rec.previous_active_model_version_id is not None
    ):
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Unexpected previous active reference in journal."
        )
    if journal.before_index is None or journal.after_index is None:
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending transition journal lacks "
            "scope index snapshots."
        )
    expected_after_ver = max(
        journal.before_index.highest_version_number, journal.after_target.version.version_number
    )
    expected_after_activated = tuple(
        dict.fromkeys(
            (
                *journal.before_index.activated_version_ids,
                journal.after_target.version.model_version_id,
            )
        )
    )
    if (
        journal.before_index.scope != scope
        or journal.after_index.scope != scope
        or not journal.before_pointer.initialized
        or not journal.after_pointer.initialized
        or journal.before_index.highest_version_number
        < journal.before_target.version.version_number
        or journal.after_index.highest_version_number != expected_after_ver
        or journal.before_index.last_event_sequence + 1 != rec.sequence_number
        or journal.after_index.last_event_sequence != rec.sequence_number
        or journal.after_index.activated_version_ids != expected_after_activated
    ):
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending transition journal index "
            "invariants violated."
        )
    expected_before_active_id = (
        journal.before_previous_active.version.model_version_id
        if journal.before_previous_active is not None
        else None
    )
    if journal.before_pointer.active_model_version_id != expected_before_active_id:
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending journal before_pointer disagrees "
            "with before_previous_active."
        )


def _validate_registration_journal(journal: _PendingRegistrationJournal, scope: ModelScope) -> None:
    """Verify internal cross-field consistency of a pending registration journal."""
    if journal.scope != scope:
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending registration scope mismatch."
        )
    try:
        scope.validate_identity(journal.entry.version.identity)
    except ValueError as exc:
        raise RegistryConsistencyError(
            f"MODEL_REGISTRY_RECOVERY_REQUIRED: Pending registration identity invalid: {exc}"
        ) from exc
    if (
        journal.entry.status != ModelStatus.CANDIDATE
        or journal.entry.evaluation_id is not None
        or journal.before_index.scope != scope
        or journal.after_index.scope != scope
        or journal.before_pointer.scope != scope
        or journal.after_pointer.scope != scope
        or journal.entry.version.version_number <= journal.before_index.highest_version_number
        or journal.after_index.highest_version_number != journal.entry.version.version_number
        or journal.after_index.last_event_sequence != journal.before_index.last_event_sequence
        or journal.after_index.activated_version_ids != journal.before_index.activated_version_ids
    ):
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending registration journal invariants violated."
        )
    if journal.before_pointer.initialized:
        if journal.after_pointer != journal.before_pointer:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending registration mutated pointer on "
                "initialized scope."
            )
    elif (
        journal.before_pointer.active_model_version_id is not None
        or journal.before_pointer.active_generation != 0
        or journal.before_pointer.activation_id is not None
        or journal.before_index.highest_version_number != 0
        or journal.before_index.last_event_sequence != 0
        or journal.before_index.activated_version_ids != ()
        or not journal.after_pointer.initialized
        or journal.after_pointer.active_model_version_id is not None
        or journal.after_pointer.active_generation != 0
        or journal.after_pointer.activation_id is not None
    ):
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: Pending first-registration journal state invalid."
        )


def _load_strict_optional_scope_index(path: Path, scope: ModelScope) -> _ScopeIndex | None:
    if not path.is_file():
        return None
    try:
        idx = load_json_model(path, _ScopeIndex)
    except (OSError, ValueError) as exc:
        raise RegistryConsistencyError(
            f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt scope_index.json: {exc}",
            diagnostics=(str(exc),),
        ) from exc
    if idx.scope != scope:
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: scope_index.json scope mismatch."
        )
    return idx


def _load_strict_optional_pointer(path: Path, scope: ModelScope) -> ActiveScopeState | None:
    if not path.is_file():
        return None
    try:
        ptr = load_json_model(path, ActiveScopeState)
    except (OSError, ValueError) as exc:
        raise RegistryConsistencyError(
            f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt active_pointer.json: {exc}",
            diagnostics=(str(exc),),
        ) from exc
    if ptr.scope != scope:
        raise RegistryConsistencyError(
            "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json scope mismatch."
        )
    return ptr


def _load_optional_entry(path: Path) -> tuple[bool, ModelRegistryEntry | None]:
    if not path.is_file():
        return False, None
    try:
        return True, load_json_model(path, ModelRegistryEntry)
    except (OSError, ValueError):
        return True, None


class LocalModelRegistry(AuthoritativeModelLifecycleRegistry):
    """JSON-backed factory-scoped model registry with fail-closed authority enforcement."""

    def __init__(
        self,
        *,
        root_dir: Path,
        model_storage: ModelArtifactStorage,
        evaluation_registry: AuthoritativeEvaluationReader | None = None,
        training_registry: TrainingRegistry | None = None,
    ) -> None:
        self._root = Path(root_dir)
        self._root.mkdir(parents=True, exist_ok=True)
        self._model_storage = model_storage
        self._evaluation_registry = evaluation_registry
        self._training_registry = training_registry

    def _scope_dir(self, scope: ModelScope) -> Path:
        return safe_resolve(
            self._root,
            f"{scope.factory_id}/{scope.domain}/{scope.process}/{scope.task_id}",
        )

    def _versions_dir(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "versions")

    def _version_path(self, scope: ModelScope, model_version_id: UUID) -> Path:
        return safe_resolve(self._versions_dir(scope), f"{model_version_id}.json")

    def _events_dir(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "events")

    def _event_path(self, scope: ModelScope, *, sequence_number: int, transition_id: UUID) -> Path:
        return safe_resolve(self._events_dir(scope), f"{sequence_number:06d}_{transition_id}.json")

    def _requests_dir(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "requests")

    def _request_receipt_path(self, scope: ModelScope, request_id: UUID) -> Path:
        return safe_resolve(self._requests_dir(scope), f"{request_id}.json")

    def _active_pointer_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "active_pointer.json")

    def _scope_index_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "scope_index.json")

    def _audit_log_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "transitions.jsonl")

    def _lock_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), "registry.lock")

    def _pending_transition_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), ".pending_transition.json")

    def _pending_registration_path(self, scope: ModelScope) -> Path:
        return safe_resolve(self._scope_dir(scope), ".pending_registration.json")

    def _require_authority_dependencies(
        self,
    ) -> tuple[AuthoritativeEvaluationReader, TrainingRegistry]:
        if self._evaluation_registry is None or self._training_registry is None:
            raise RegistryConsistencyError(
                "MISSING_PROVENANCE_DEPENDENCY: LocalModelRegistry requires explicit "
                "evaluation_registry and training_registry for authoritative writes."
            )
        return self._evaluation_registry, self._training_registry

    def _has_existing_scope_artifacts_unlocked(self, scope: ModelScope) -> bool:
        return (
            _dir_has_json_files(self._versions_dir(scope))
            or _dir_has_json_files(self._events_dir(scope))
            or _dir_has_json_files(self._requests_dir(scope))
            or self._audit_log_path(scope).is_file()
        )

    def _require_no_pending_markers_unlocked(self, scope: ModelScope) -> None:
        for marker in (
            self._pending_transition_path(scope),
            self._pending_registration_path(scope),
        ):
            if marker.is_file():
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: Incomplete model lifecycle operation "
                    "detected in scope; authoritative model access is blocked until recovery.",
                    diagnostics=(f"Pending marker exists: {marker.name}",),
                )

    def _load_or_init_read_pointer_unlocked(self, scope: ModelScope) -> ActiveScopeState:
        self._require_no_pending_markers_unlocked(scope)
        pointer_path = self._active_pointer_path(scope)
        if pointer_path.is_file():
            try:
                pointer = load_json_model(pointer_path, ActiveScopeState)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt active_pointer.json: {exc}",
                    diagnostics=(str(exc),),
                ) from exc
            if pointer.scope != scope:
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json scope mismatch."
                )
            return pointer

        if self._has_existing_scope_artifacts_unlocked(scope) or (
            self._scope_index_path(scope).is_file()
        ):
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing active_pointer.json for existing "
                "model scope; run reconcile_scope() before authoritative access.",
                diagnostics=("Missing active_pointer.json",),
            )

        return ActiveScopeState(
            scope=scope,
            initialized=False,
            active_model_version_id=None,
            active_generation=0,
            activation_id=None,
        )

    def _load_or_init_scope_index_unlocked(self, scope: ModelScope) -> _ScopeIndex:
        self._require_no_pending_markers_unlocked(scope)
        index_path = self._scope_index_path(scope)
        if index_path.is_file():
            try:
                idx = load_json_model(index_path, _ScopeIndex)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt scope_index.json: {exc}",
                    diagnostics=(str(exc),),
                ) from exc
            if idx.scope != scope:
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: scope_index.json scope mismatch."
                )
            return idx

        if self._has_existing_scope_artifacts_unlocked(scope) or (
            self._active_pointer_path(scope).is_file()
        ):
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing scope_index.json for existing "
                "model scope; run reconcile_scope() before authoritative access.",
                diagnostics=("Missing scope_index.json",),
            )

        return _ScopeIndex(scope=scope)

    def _require_consistent_scope_unlocked(
        self, scope: ModelScope
    ) -> tuple[ActiveScopeState, _ScopeIndex]:
        pointer = self._load_or_init_read_pointer_unlocked(scope)
        scope_index = self._load_or_init_scope_index_unlocked(scope)
        if pointer.active_model_version_id is not None:
            active_path = self._version_path(scope, pointer.active_model_version_id)
            if not active_path.is_file():
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json references missing "
                    f"model '{pointer.active_model_version_id}'."
                )
            entry = load_json_model(active_path, ModelRegistryEntry)
            if (
                entry.status != ModelStatus.ACTIVE
                or entry.version.model_version_id != pointer.active_model_version_id
            ):
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json disagrees with "
                    f"version entry '{pointer.active_model_version_id}' (status={entry.status})."
                )
            if (
                scope_index.highest_version_number < entry.version.version_number
                or scope_index.last_event_sequence < pointer.active_generation
            ):
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: scope_index.json contradicts "
                    "active_pointer.json state."
                )
        elif (
            pointer.active_generation != 0
            or pointer.activation_id is not None
            or (scope_index.last_event_sequence == 0 and scope_index.activated_version_ids)
        ):
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Unactivated scope state contradicts "
                "scope_index.json."
            )
        return pointer, scope_index

    def _get_active_snapshot_unlocked(self, *, scope: ModelScope) -> ActiveModelSnapshot:
        pointer, _ = self._require_consistent_scope_unlocked(scope)
        if pointer.active_model_version_id is None:
            return ActiveModelSnapshot(entry=None, active_generation=0, activation_id=None)
        entry = load_json_model(
            self._version_path(scope, pointer.active_model_version_id), ModelRegistryEntry
        )
        return ActiveModelSnapshot(
            entry=entry,
            active_generation=pointer.active_generation,
            activation_id=pointer.activation_id,
        )

    def _list_transitions_unlocked(self, *, scope: ModelScope) -> tuple[ModelTransitionRecord, ...]:
        events_dir = self._events_dir(scope)
        if not events_dir.is_dir():
            return ()
        records = list(iter_json_models(events_dir, ModelTransitionRecord))
        records.sort(key=lambda r: (r.sequence_number, r.timestamp, str(r.transition_id)))
        return tuple(records)

    def _read_legacy_transitions_unlocked(
        self, scope: ModelScope
    ) -> tuple[tuple[_LegacyAuditRecord, ...], bool]:
        """Parse legacy transitions.jsonl strictly, verifying sequential active continuity."""
        audit_path = self._audit_log_path(scope)
        if not audit_path.is_file():
            return (), True
        try:
            text = audit_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return (), False
        records: list[_LegacyAuditRecord] = []
        current_active: UUID | None = None
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                rec = _LegacyAuditRecord.model_validate_json(stripped)
            except ValueError:
                return tuple(records), False
            if rec.action == ModelTransitionAction.FIRST_ACTIVATION:
                if rec.previous_active_model_version_id is not None or current_active is not None:
                    return tuple(records), False
            else:
                if (
                    rec.previous_active_model_version_id is None
                    or rec.previous_active_model_version_id != current_active
                    or rec.target_model_version_id == current_active
                ):
                    return tuple(records), False
            current_active = rec.target_model_version_id
            records.append(rec)
        return tuple(records), True

    def _verify_training_run_provenance(
        self,
        *,
        scope: ModelScope,
        version: ModelVersion,
        training_registry: TrainingRegistry,
    ) -> None:
        run = training_registry.get_result(
            factory_id=scope.factory_id,
            training_run_id=version.training_run_id,
        )
        if not run.eligible_for_final_evaluation:
            raise RegistryConflictError(
                "Training run is not eligible for final evaluation or candidate registration."
            )
        selected_result = run.best_challenger
        if (
            selected_result is None
            or selected_result.candidate_id != version.candidate.candidate_id
        ):
            raise RegistryConflictError(
                "Candidate is not the selected best challenger of the training run."
            )
        selected_cfg = run.configuration.get_candidate(selected_result.candidate_id)
        if version.candidate != selected_cfg or selected_result.model_reference != version.artifact:
            raise RegistryConflictError(
                "Model candidate/artifact reference does not match selected training challenger."
            )
        if version.created_at < selected_result.timing.finished_at:
            raise RegistryConflictError(
                "Model version timestamp precedes completion of the selected challenger."
            )
        run_ctx = run.development_split.context
        run_scope = ModelScope(
            factory_id=run_ctx.factory_id,
            domain=run_ctx.domain,
            process=run_ctx.process,
            task_id=run_ctx.task_id,
        )
        if run_scope != scope:
            raise RegistryConflictError("Training run scope does not match model scope.")
        if (
            run_ctx.dataset_id != version.identity.dataset_id
            or run_ctx.contract_version != version.identity.contract_version
            or run_ctx.task_version != version.identity.task_version
            or run_ctx.target_version != version.identity.target_version
        ):
            raise RegistryConflictError("Training run metadata disagrees with model identity.")
        if run.development_split.split_id != version.split_id:
            raise RegistryConflictError("Model split_id disagrees with registered training run.")
        if run.development_split.dataset_revision_id != version.training_dataset_revision_id:
            raise RegistryConflictError(
                "Model training_dataset_revision_id disagrees with registered training run."
            )
        if run.provenance is None:
            raise RegistryConflictError("Training run lacks execution provenance metadata.")
        if (
            run.provenance.split_id != version.split_id
            or run.provenance.dataset_revision_id != version.training_dataset_revision_id
            or run.provenance.contract_sha256 != version.contract_sha256
            or run.provenance.implementation_sha256 != version.implementation_sha256
            or run.provenance.preparation_semantic_sha256 != version.preparation_semantic_sha256
        ):
            raise RegistryConflictError(
                "Model contract/split/implementation/preparation provenance disagrees with "
                "training run."
            )

        auth_source_fn = getattr(training_registry, "get_authoritative_training_source", None)
        if callable(auth_source_fn):
            src_run, intent, _ = auth_source_fn(
                factory_id=scope.factory_id,
                training_run_id=version.training_run_id,
            )
            if src_run != run:
                raise RegistryConflictError(
                    "Authoritative training source disagrees with registered training run."
                )
            if intent.previous_model_version_id != version.previous_model_version_id or (
                (intent.mode == TrainingMode.RETRAINING)
                != (version.previous_model_version_id is not None)
            ):
                raise RegistryConflictError(
                    "Model lineage disagrees with registered training intent mode/previous model."
                )

    def _verify_authoritative_eval(
        self,
        *,
        scope: ModelScope,
        evaluation_id: UUID,
        evaluation_registry: AuthoritativeEvaluationReader,
        training_registry: TrainingRegistry,
        expected_previous_model_version_id: UUID | None = None,
    ) -> FinalEvaluationResult:
        auth_eval = evaluation_registry.get_authoritative_evaluation(
            factory_id=scope.factory_id,
            evaluation_id=evaluation_id,
        )
        if auth_eval.selection.authority is None or auth_eval.evidence is None:
            raise RegistryConflictError(
                "Evaluation lacks authoritative WP07 selection/exposure evidence."
            )
        run = auth_eval.selection.training_run
        if (
            auth_eval.split_manifest.split_id != run.development_split.split_id
            or auth_eval.split_manifest.dataset_revision_id
            != run.development_split.dataset_revision_id
            or auth_eval.split_manifest.context != run.development_split.context
        ):
            raise RegistryConflictError(
                "Evaluation split manifest disagrees with training run development split."
            )
        trained = training_registry.get_result(
            factory_id=scope.factory_id,
            training_run_id=run.training_run_id,
        )
        if trained != run:
            raise RegistryConflictError("Evaluation training run provenance mismatch.")
        auth_source_fn = getattr(training_registry, "get_authoritative_training_source", None)
        if callable(auth_source_fn):
            src_run, intent, policy = auth_source_fn(
                factory_id=scope.factory_id,
                training_run_id=run.training_run_id,
            )
            if (
                src_run != run
                or auth_eval.selection.policy != policy
                or canonical_record_fingerprint(policy)
                != auth_eval.selection.authority.policy_sha256
                or canonical_record_fingerprint(run)
                != auth_eval.selection.authority.training_sha256
                or canonical_record_fingerprint(intent)
                != auth_eval.selection.authority.intent_sha256
            ):
                raise RegistryConflictError(
                    "Evaluation selection authority disagrees with training intent/policy."
                )
            if intent.previous_model_version_id != expected_previous_model_version_id:
                raise RegistryConflictError(
                    "Evaluation intent previous_model_version_id disagrees with model lineage."
                )
        return auth_eval

    def _verify_historical_rollback_authority(
        self,
        *,
        scope: ModelScope,
        target: ModelRegistryEntry,
        evaluation_registry: AuthoritativeEvaluationReader,
        training_registry: TrainingRegistry,
    ) -> None:
        """Validate pre-WP07 legacy archived target using historical evaluation & integrity."""
        assert target.evaluation_id is not None
        get_eval_fn = getattr(evaluation_registry, "get_evaluation", None)
        if not callable(get_eval_fn):
            raise RegistryConflictError(
                "Historical rollback target lacks current evaluation and historical reader."
            )
        try:
            hist_eval = get_eval_fn(
                factory_id=scope.factory_id,
                evaluation_id=target.evaluation_id,
            )
        except (RegistryNotFoundError, RegistryConsistencyError, ValueError) as exc:
            raise RegistryConflictError(
                f"Historical rollback target evaluation '{target.evaluation_id}' "
                f"is missing or invalid: {exc}"
            ) from exc
        if hist_eval.decision != EvaluationDecision.ACCEPTED:
            raise RegistryConflictError("Historical rollback evaluation was not ACCEPTED.")
        try:
            target.validate_evaluation(hist_eval)
        except ValueError as exc:
            raise RegistryConflictError(
                f"Historical rollback target disagrees with evaluation: {exc}"
            ) from exc
        if hist_eval.selection.authority is not None and (
            hist_eval.selection.authority.contract_sha256 != target.version.contract_sha256
            or hist_eval.selection.training_run.provenance is None
            or hist_eval.selection.training_run.provenance.implementation_sha256
            != target.version.implementation_sha256
        ):
            raise RegistryConflictError(
                "Historical rollback authority disagrees with target contract/implementation."
            )
        try:
            trained = training_registry.get_result(
                factory_id=scope.factory_id,
                training_run_id=target.version.training_run_id,
            )
            if trained.training_run_id != target.version.training_run_id:
                raise RegistryConflictError("Historical training run mismatch.")
        except RegistryNotFoundError as exc:
            # Pre-WP06 legacy models may predate LocalTrainingRegistry triple storage;
            # still enforce exact selection/artifact binding from hist_eval.
            best = hist_eval.selection.training_run.best_challenger
            if best is None or best.model_reference != target.version.artifact:
                raise RegistryConflictError(
                    "Historical rollback artifact disagrees with historical evaluation."
                ) from exc

    def get_active_state(self, *, scope: ModelScope) -> ActiveScopeState:
        with locked_path(self._lock_path(scope)):
            pointer, _ = self._require_consistent_scope_unlocked(scope)
            return pointer

    def get_active_snapshot(self, *, scope: ModelScope) -> ActiveModelSnapshot:
        with locked_path(self._lock_path(scope)):
            return self._get_active_snapshot_unlocked(scope=scope)

    def get_active(self, *, scope: ModelScope) -> ModelRegistryEntry | None:
        with locked_path(self._lock_path(scope)):
            return self._get_active_snapshot_unlocked(scope=scope).entry

    def get(
        self,
        *,
        scope: ModelScope,
        model_version_id: UUID,
    ) -> ModelRegistryEntry:
        with locked_path(self._lock_path(scope)):
            self._require_no_pending_markers_unlocked(scope)
            path = self._version_path(scope, model_version_id)
            if not path.exists():
                raise RegistryNotFoundError(f"Model version '{model_version_id}' not found.")
            return load_json_model(path, ModelRegistryEntry)

    def list_versions(
        self,
        *,
        scope: ModelScope,
    ) -> tuple[ModelRegistryEntry, ...]:
        with locked_path(self._lock_path(scope)):
            self._require_no_pending_markers_unlocked(scope)
            entries = list(iter_json_models(self._versions_dir(scope), ModelRegistryEntry))
            entries.sort(key=lambda e: (e.version.created_at, str(e.version.model_version_id)))
            return tuple(entries)

    def list_transitions(
        self,
        *,
        scope: ModelScope,
    ) -> tuple[ModelTransitionRecord, ...]:
        with locked_path(self._lock_path(scope)):
            self._require_no_pending_markers_unlocked(scope)
            return self._list_transitions_unlocked(scope=scope)

    def _reconcile_pending_registration_unlocked(
        self, scope: ModelScope
    ) -> tuple[bool, Literal["none", "rolled_forward", "rolled_back"]]:
        pending_reg = self._pending_registration_path(scope)
        if not pending_reg.is_file():
            return False, "none"
        try:
            journal = load_json_model(pending_reg, _PendingRegistrationJournal)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt pending registration journal: {exc}",
                diagnostics=(str(exc),),
            ) from exc
        _validate_registration_journal(journal, scope)
        index_path = self._scope_index_path(scope)
        pointer_path = self._active_pointer_path(scope)
        disk_index = _load_strict_optional_scope_index(index_path, scope)
        disk_pointer = _load_strict_optional_pointer(pointer_path, scope)
        first_uninit = not journal.before_pointer.initialized
        if disk_index is None and not first_uninit:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing initialized scope_index.json "
                "during pending registration recovery."
            )
        if disk_pointer is None and not first_uninit:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing initialized active_pointer.json "
                "during pending registration recovery."
            )

        v_path = self._version_path(scope, journal.entry.version.model_version_id)
        exists, disk_entry = _load_optional_entry(v_path)
        if exists and disk_entry is None:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt candidate entry during registration "
                "recovery."
            )
        if exists and disk_entry != journal.entry:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Conflicting candidate entry on disk against "
                "pending registration journal."
            )
        if exists and disk_entry == journal.entry:
            allowed_indexes = (
                (None, journal.before_index, journal.after_index)
                if first_uninit
                else (journal.before_index, journal.after_index)
            )
            allowed_pointers = (
                (None, journal.before_pointer, journal.after_pointer)
                if first_uninit
                else (journal.before_pointer, journal.after_pointer)
            )
            if disk_index not in allowed_indexes or disk_pointer not in allowed_pointers:
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: Conflicting scope_index.json or "
                    "active_pointer.json during pending registration roll-forward."
                )
            atomic_write_text(index_path, dump_json_model(journal.after_index))
            if journal.after_pointer.initialized and not pointer_path.is_file():
                atomic_write_text(pointer_path, dump_json_model(journal.after_pointer))
            outcome: Literal["rolled_forward", "rolled_back"] = "rolled_forward"
        else:
            allowed_indexes = (
                (None, journal.before_index) if first_uninit else (journal.before_index,)
            )
            allowed_pointers = (
                (None, journal.before_pointer) if first_uninit else (journal.before_pointer,)
            )
            if disk_index not in allowed_indexes or disk_pointer not in allowed_pointers:
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: Conflicting scope_index.json or "
                    "active_pointer.json during pending registration roll-back."
                )
            if journal.before_index.highest_version_number > 0 or index_path.is_file():
                atomic_write_text(index_path, dump_json_model(journal.before_index))
            outcome = "rolled_back"
        pending_reg.unlink(missing_ok=True)
        fsync_directory(self._scope_dir(scope))
        return True, outcome

    def _reconcile_pending_transition_unlocked(
        self, scope: ModelScope
    ) -> tuple[bool, Literal["none", "rolled_forward", "rolled_back"], UUID | None]:
        pending_path = self._pending_transition_path(scope)
        if not pending_path.is_file():
            return False, "none", None
        try:
            journal = load_json_model(pending_path, _PendingTransitionJournal)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt pending transition journal: {exc}",
                diagnostics=(str(exc),),
            ) from exc
        _validate_transition_journal(journal, scope)

        target_path = self._version_path(scope, journal.after_target.version.model_version_id)
        target_exists, disk_target = _load_optional_entry(target_path)
        if not target_exists or disk_target is None:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing or corrupt target model during recovery."
            )

        prev_ok = True
        if journal.before_previous_active is not None:
            assert journal.after_previous_active is not None
            prev_path = self._version_path(
                scope, journal.before_previous_active.version.model_version_id
            )
            prev_exists, disk_prev = _load_optional_entry(prev_path)
            prev_ok = prev_exists and disk_prev in (
                journal.before_previous_active,
                journal.after_previous_active,
            )

        pointer_path = self._active_pointer_path(scope)
        disk_pointer: ActiveScopeState | None = None
        if pointer_path.is_file():
            try:
                disk_pointer = load_json_model(pointer_path, ActiveScopeState)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt active_pointer.json: {exc}"
                ) from exc

        event_path = self._event_path(
            scope,
            sequence_number=journal.transition_record.sequence_number,
            transition_id=journal.transition_id,
        )
        disk_event: ModelTransitionRecord | None = None
        if event_path.is_file():
            try:
                disk_event = load_json_model(event_path, ModelTransitionRecord)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt transition event: {exc}"
                ) from exc

        receipt_path = self._request_receipt_path(scope, journal.request_id)
        disk_receipt: _TransitionRequestReceipt | None = None
        if receipt_path.is_file():
            try:
                disk_receipt = load_json_model(receipt_path, _TransitionRequestReceipt)
            except (OSError, ValueError) as exc:
                raise RegistryConsistencyError(
                    f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt request receipt: {exc}"
                ) from exc

        index_path = self._scope_index_path(scope)
        disk_index = _load_strict_optional_scope_index(index_path, scope)
        if disk_index is None:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing initialized scope_index.json "
                "during pending transition recovery."
            )

        event_matches_or_absent = disk_event is None or disk_event == journal.transition_record
        receipt_matches_or_absent = disk_receipt is None or disk_receipt == journal.request_receipt
        index_matches_after = (
            disk_index == journal.after_index
            and disk_pointer == journal.after_pointer
            and disk_event == journal.transition_record
            and disk_receipt == journal.request_receipt
        )
        index_ok_forward = disk_index == journal.before_index or index_matches_after

        if (
            disk_target == journal.after_target
            and prev_ok
            and (
                disk_pointer is None
                or disk_pointer in (journal.before_pointer, journal.after_pointer)
            )
            and event_matches_or_absent
            and receipt_matches_or_absent
            and index_ok_forward
        ):
            if journal.after_previous_active is not None:
                prev_path = self._version_path(
                    scope, journal.after_previous_active.version.model_version_id
                )
                atomic_write_text(prev_path, dump_json_model(journal.after_previous_active))
            atomic_write_text(target_path, dump_json_model(journal.after_target))
            atomic_write_text(pointer_path, dump_json_model(journal.after_pointer))
            atomic_write_text(event_path, dump_json_model(journal.transition_record))
            atomic_write_text(receipt_path, dump_json_model(journal.request_receipt))
            if journal.after_index is not None:
                atomic_write_text(index_path, dump_json_model(journal.after_index))
            pending_outcome: Literal["rolled_forward", "rolled_back"] = "rolled_forward"
        elif (
            disk_target == journal.before_target
            and prev_ok
            and (disk_pointer is None or disk_pointer == journal.before_pointer)
            and disk_event is None
            and disk_receipt is None
            and disk_index == journal.before_index
        ):
            if journal.before_previous_active is not None:
                prev_path = self._version_path(
                    scope, journal.before_previous_active.version.model_version_id
                )
                atomic_write_text(prev_path, dump_json_model(journal.before_previous_active))
            atomic_write_text(target_path, dump_json_model(journal.before_target))
            if journal.before_pointer.initialized or pointer_path.is_file():
                atomic_write_text(pointer_path, dump_json_model(journal.before_pointer))
            if journal.before_index is not None and (
                journal.before_index.highest_version_number > 0
                or self._scope_index_path(scope).is_file()
            ):
                atomic_write_text(
                    self._scope_index_path(scope), dump_json_model(journal.before_index)
                )
            pending_outcome = "rolled_back"
        else:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Unexplained conflicting persisted state "
                "detected against pending transition journal."
            )

        pending_path.unlink(missing_ok=True)
        fsync_directory(self._scope_dir(scope))
        return True, pending_outcome, journal.transition_id

    def reconcile_scope(
        self,
        *,
        scope: ModelScope,
    ) -> ScopeReconciliationReport:
        with locked_path(self._lock_path(scope)):
            if (
                self._pending_registration_path(scope).is_file()
                and self._pending_transition_path(scope).is_file()
            ):
                raise RegistryConsistencyError(
                    "MODEL_REGISTRY_RECOVERY_REQUIRED: Coexisting pending registration and "
                    "pending transition journals detected; manual inspection required."
                )
            rec_reg, reg_outcome = self._reconcile_pending_registration_unlocked(scope)
            rec_trn, pending_outcome, trn_id = self._reconcile_pending_transition_unlocked(scope)

            entries = iter_json_models(self._versions_dir(scope), ModelRegistryEntry)
            active_entries = [entry for entry in entries if entry.status == ModelStatus.ACTIVE]
            if len(active_entries) > 1:
                raise RegistryConsistencyError(
                    "Multiple active models detected in scope during reconciliation.",
                    diagnostics=tuple(str(e.version.model_version_id) for e in active_entries),
                )
            disk_active = active_entries[0] if active_entries else None
            disk_active_id = disk_active.version.model_version_id if disk_active else None
            events = self._list_transitions_unlocked(scope=scope)
            legacy_records, legacy_valid = self._read_legacy_transitions_unlocked(scope)

            pointer_path = self._active_pointer_path(scope)
            index_path = self._scope_index_path(scope)
            is_initialized_scope = (
                bool(events)
                or _dir_has_json_files(self._requests_dir(scope))
                or pointer_path.is_file()
                or index_path.is_file()
            )
            pointer_repaired = False
            index_repaired = False
            legacy_initialized = False
            needs_pointer_write = False

            if not is_initialized_scope and entries:
                # Case 1: Genuinely uninitialized pre-WP08 legacy scope.
                if not legacy_valid:
                    raise RegistryConsistencyError(
                        "MODEL_REGISTRY_RECOVERY_REQUIRED: Malformed or contradictory legacy "
                        "transitions.jsonl prevents legacy scope initialization."
                    )
                if disk_active is not None:
                    if not legacy_records or (
                        legacy_records[-1].target_model_version_id != disk_active_id
                    ):
                        raise RegistryConsistencyError(
                            "MODEL_REGISTRY_RECOVERY_REQUIRED: Legacy ACTIVE model lacks "
                            "matching final activation record in transitions.jsonl."
                        )
                    final_pointer = ActiveScopeState(
                        scope=scope,
                        initialized=True,
                        active_model_version_id=disk_active_id,
                        active_generation=1,
                        activation_id=uuid4(),
                        updated_at=max(datetime.now(UTC), disk_active.updated_at),
                    )
                else:
                    final_pointer = ActiveScopeState(
                        scope=scope,
                        initialized=True,
                        active_model_version_id=None,
                        active_generation=0,
                        activation_id=None,
                    )
                needs_pointer_write = True
                legacy_initialized = True
            elif pointer_path.is_file():
                try:
                    current_pointer = load_json_model(pointer_path, ActiveScopeState)
                except (OSError, ValueError) as exc:
                    raise RegistryConsistencyError(
                        f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt active_pointer.json: {exc}"
                    ) from exc
                if current_pointer.scope != scope:
                    raise RegistryConsistencyError(
                        "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json scope mismatch."
                    )
                if current_pointer.active_model_version_id != disk_active_id:
                    raise RegistryConsistencyError(
                        "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json disagrees with "
                        "version state without a pending transition journal."
                    )
                if events:
                    last_ev = events[-1]
                    if (
                        last_ev.target_model_version_id != disk_active_id
                        or last_ev.new_active_generation != current_pointer.active_generation
                        or last_ev.activation_id != current_pointer.activation_id
                    ):
                        raise RegistryConsistencyError(
                            "MODEL_REGISTRY_RECOVERY_REQUIRED: active_pointer.json disagrees with "
                            "latest immutable transition event."
                        )
                final_pointer = current_pointer
            else:
                # Initialized scope (e.g., events/ or index present) with missing pointer.
                if disk_active is not None:
                    if not events:
                        raise RegistryConsistencyError(
                            "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing active_pointer.json in "
                            "initialized scope without immutable activation event."
                        )
                    last_ev = events[-1]
                    if (
                        last_ev.target_model_version_id != disk_active_id
                        or last_ev.new_target_status != ModelStatus.ACTIVE
                    ):
                        raise RegistryConsistencyError(
                            "MODEL_REGISTRY_RECOVERY_REQUIRED: Latest transition event disagrees "
                            "with active model on disk."
                        )
                    final_pointer = ActiveScopeState(
                        scope=scope,
                        initialized=True,
                        active_model_version_id=disk_active_id,
                        active_generation=last_ev.new_active_generation,
                        activation_id=last_ev.activation_id,
                        updated_at=max(
                            datetime.now(UTC), last_ev.timestamp, disk_active.updated_at
                        ),
                    )
                else:
                    if events:
                        raise RegistryConsistencyError(
                            "MODEL_REGISTRY_RECOVERY_REQUIRED: Transition events exist while no "
                            "active model is present on disk."
                        )
                    final_pointer = ActiveScopeState(
                        scope=scope,
                        initialized=True,
                        active_model_version_id=None,
                        active_generation=0,
                        activation_id=None,
                    )
                needs_pointer_write = True

            # Verify scope_index.json before performing any persistent pointer/index repair.
            max_ver = max((e.version.version_number for e in entries), default=0)
            max_seq = events[-1].sequence_number if events else len(legacy_records)
            activated_ids = tuple(
                dict.fromkeys(
                    ev.target_model_version_id
                    for ev in events
                    if ev.new_target_status == ModelStatus.ACTIVE
                )
            )
            expected_index = _ScopeIndex(
                scope=scope,
                highest_version_number=max_ver,
                last_event_sequence=max_seq,
                activated_version_ids=activated_ids,
                updated_at=datetime.now(UTC),
            )
            existing_idx = _load_strict_optional_scope_index(index_path, scope)
            if existing_idx is not None:
                if (
                    existing_idx.highest_version_number != max_ver
                    or existing_idx.last_event_sequence != max_seq
                    or set(existing_idx.activated_version_ids) != set(activated_ids)
                ):
                    raise RegistryConsistencyError(
                        "MODEL_REGISTRY_RECOVERY_REQUIRED: scope_index.json contradicts persisted "
                        "versions or immutable transition events without a pending journal."
                    )

            if needs_pointer_write:
                atomic_write_text(pointer_path, dump_json_model(final_pointer))
                pointer_repaired = True
            if existing_idx is None:
                atomic_write_text(index_path, dump_json_model(expected_index))
                index_repaired = True

            return ScopeReconciliationReport(
                scope=scope,
                active_model_version_id=final_pointer.active_model_version_id,
                active_generation=final_pointer.active_generation,
                recovered_pending_transition=rec_trn,
                pending_outcome=pending_outcome,
                recovered_pending_registration=rec_reg,
                registration_outcome=reg_outcome,
                pointer_repaired=pointer_repaired,
                index_repaired=index_repaired,
                legacy_initialized=legacy_initialized,
                highest_version_number=expected_index.highest_version_number,
                event_count=len(events),
                reconciled_transition_id=trn_id,
            )

    def register_candidate(
        self,
        *,
        scope: ModelScope,
        version: ModelVersion,
    ) -> ModelRegistryEntry:
        _, training_registry = self._require_authority_dependencies()
        scope.validate_identity(version.identity)
        with self._model_storage.open_verified(
            factory_id=scope.factory_id,
            reference=version.artifact,
        ):
            pass
        self._verify_training_run_provenance(
            scope=scope,
            version=version,
            training_registry=training_registry,
        )

        path = self._version_path(scope, version.model_version_id)
        pointer_path = self._active_pointer_path(scope)
        index_path = self._scope_index_path(scope)
        pending_reg_path = self._pending_registration_path(scope)

        with locked_path(self._lock_path(scope)):
            pointer, scope_index = self._require_consistent_scope_unlocked(scope)
            if path.exists():
                existing = load_json_model(path, ModelRegistryEntry)
                if existing.version != version:
                    raise RegistryConflictError(
                        f"Conflicting model version '{version.model_version_id}' already exists."
                    )
                return existing

            if version.version_number <= scope_index.highest_version_number:
                raise RegistryConflictError(
                    f"Non-monotonic model version_number {version.version_number}; "
                    f"must exceed highest registered version {scope_index.highest_version_number}."
                )

            now = max(version.created_at, datetime.now(UTC))
            entry = ModelRegistryEntry(
                version=version,
                status=ModelStatus.CANDIDATE,
                updated_at=now,
            )
            after_index = scope_index.model_copy(
                update={
                    "highest_version_number": version.version_number,
                    "updated_at": now,
                }
            )
            after_pointer = (
                pointer
                if pointer.initialized
                else ActiveScopeState(
                    scope=scope,
                    initialized=True,
                    active_model_version_id=None,
                    active_generation=0,
                    activation_id=None,
                    updated_at=now,
                )
            )
            journal = _PendingRegistrationJournal(
                registration_id=uuid4(),
                scope=scope,
                entry=entry,
                before_index=scope_index,
                after_index=after_index,
                before_pointer=pointer,
                after_pointer=after_pointer,
                started_at=now,
            )
            write_marker_text(pending_reg_path, dump_json_model(journal))

            entry_text = dump_json_model(entry)
            entry_sha = calculate_bytes_sha256(entry_text.encode("utf-8"))
            attempted_path: Path | None = None
            attempted_sha: str | None = None
            version_committed = False
            try:
                attempted_path = path
                attempted_sha = entry_sha
                atomic_write_text(path, entry_text)
                version_committed = True
                attempted_path = None
                attempted_sha = None

                idx_text = dump_json_model(after_index)
                attempted_path = index_path
                attempted_sha = calculate_bytes_sha256(idx_text.encode("utf-8"))
                atomic_write_text(index_path, idx_text)
                attempted_path = None
                attempted_sha = None

                if not pointer.initialized:
                    ptr_text = dump_json_model(after_pointer)
                    attempted_path = pointer_path
                    attempted_sha = calculate_bytes_sha256(ptr_text.encode("utf-8"))
                    atomic_write_text(pointer_path, ptr_text)
                    attempted_path = None
                    attempted_sha = None
            except BaseException:
                landed = (
                    version_committed
                    or (
                        attempted_path is not None
                        and attempted_sha is not None
                        and _file_matches_sha256(attempted_path, attempted_sha)
                    )
                    or _file_matches_sha256(path, entry_sha)
                )
                if not landed:
                    pending_reg_path.unlink(missing_ok=True)
                    fsync_directory(self._scope_dir(scope))
                raise

            pending_reg_path.unlink(missing_ok=True)
            fsync_directory(self._scope_dir(scope))
            return entry

    def apply_evaluation(
        self,
        *,
        scope: ModelScope,
        model_version_id: UUID,
        evaluation: FinalEvaluationResult,
    ) -> ModelRegistryEntry:
        evaluation_registry, training_registry = self._require_authority_dependencies()
        path = self._version_path(scope, model_version_id)
        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            if not path.exists():
                raise RegistryNotFoundError(f"Model version '{model_version_id}' not found.")
            entry = load_json_model(path, ModelRegistryEntry)

        with self._model_storage.open_verified(
            factory_id=scope.factory_id,
            reference=entry.version.artifact,
        ):
            pass
        self._verify_training_run_provenance(
            scope=scope,
            version=entry.version,
            training_registry=training_registry,
        )
        auth_eval = self._verify_authoritative_eval(
            scope=scope,
            evaluation_id=evaluation.evaluation_id,
            evaluation_registry=evaluation_registry,
            training_registry=training_registry,
            expected_previous_model_version_id=entry.version.previous_model_version_id,
        )
        if auth_eval != evaluation:
            raise RegistryConflictError(
                "Submitted evaluation differs from authoritative evaluation record."
            )

        with locked_path(self._lock_path(scope)):
            self._require_consistent_scope_unlocked(scope)
            if not path.exists():
                raise RegistryNotFoundError(f"Model version '{model_version_id}' not found.")
            current_entry = load_json_model(path, ModelRegistryEntry)
            if current_entry.version != entry.version:
                raise RegistryConflictError(
                    "Candidate version changed concurrently before evaluation application."
                )
            if (
                auth_eval.selection.authority.contract_sha256
                != current_entry.version.contract_sha256
                or auth_eval.selection.training_run.provenance.implementation_sha256
                != current_entry.version.implementation_sha256
            ):
                raise RegistryConflictError(
                    "Evaluation authority contract/implementation hash disagrees with candidate."
                )
            if current_entry.status != ModelStatus.CANDIDATE:
                if current_entry.evaluation_id != auth_eval.evaluation_id:
                    raise RegistryConflictError("A different evaluation is already applied.")
                current_entry.validate_evaluation(auth_eval)
                return current_entry
            updated = current_entry.apply_evaluation(auth_eval)
            atomic_write_text(path, dump_json_model(updated))
            return updated

    def _verify_replay_receipt_unlocked(
        self,
        *,
        scope: ModelScope,
        request: ModelTransitionRequest,
        request_sha256: str,
        receipt: _TransitionRequestReceipt,
    ) -> ModelRegistryEntry:
        if receipt.request_id != request.request_id or receipt.request_sha256 != request_sha256:
            raise RegistryConflictError(
                f"Conflicting transition payload for request_id '{request.request_id}'."
            )
        if receipt.sequence_number is None:
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Request receipt lacks event sequence binding."
            )
        event_path = self._event_path(
            scope,
            sequence_number=receipt.sequence_number,
            transition_id=receipt.transition_id,
        )
        if not event_path.is_file():
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Missing immutable transition event for "
                f"committed request '{request.request_id}'."
            )
        try:
            event = load_json_model(event_path, ModelTransitionRecord)
        except (OSError, ValueError) as exc:
            raise RegistryConsistencyError(
                f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt transition event for replay: {exc}"
            ) from exc
        if (
            event.transition_id != receipt.transition_id
            or event.sequence_number != receipt.sequence_number
            or event.request_id != receipt.request_id
            or event.request_sha256 != receipt.request_sha256
            or event.scope != scope
            or event.action != request.action
            or event.target_model_version_id != receipt.resulting_entry.version.model_version_id
            or event.new_target_status != ModelStatus.ACTIVE
            or receipt.resulting_entry.status != ModelStatus.ACTIVE
            or event.evaluation_id != receipt.resulting_entry.evaluation_id
            or event.target_artifact_id != receipt.resulting_entry.version.artifact.artifact_id
            or event.target_artifact_sha256
            != receipt.resulting_entry.version.artifact.content_sha256
        ):
            raise RegistryConsistencyError(
                "MODEL_REGISTRY_RECOVERY_REQUIRED: Request receipt disagrees with bound "
                "immutable transition event."
            )
        return receipt.resulting_entry

    def transition(
        self,
        *,
        request: ModelTransitionRequest,
    ) -> ModelRegistryEntry:
        evaluation_registry, training_registry = self._require_authority_dependencies()
        scope = request.scope
        request_sha256 = _canonical_request_digest(request)

        # Phase 1: short lock to replay idempotency or capture consistent mutable state snapshot.
        with locked_path(self._lock_path(scope)):
            pointer, scope_index = self._require_consistent_scope_unlocked(scope)
            receipt_path = self._request_receipt_path(scope, request.request_id)
            if receipt_path.is_file():
                try:
                    receipt = load_json_model(receipt_path, _TransitionRequestReceipt)
                except (OSError, ValueError) as exc:
                    raise RegistryConsistencyError(
                        f"MODEL_REGISTRY_RECOVERY_REQUIRED: Corrupt request receipt: {exc}"
                    ) from exc
                return self._verify_replay_receipt_unlocked(
                    scope=scope,
                    request=request,
                    request_sha256=request_sha256,
                    receipt=receipt,
                )

            target_path = self._version_path(scope, request.target_model_version_id)
            if not target_path.exists():
                raise RegistryNotFoundError(
                    f"Target model '{request.target_model_version_id}' not found."
                )
            target = load_json_model(target_path, ModelRegistryEntry)
            snapshot = self._get_active_snapshot_unlocked(scope=scope)
            active = snapshot.entry
            legacy_records: tuple[_LegacyAuditRecord, ...] = ()
            legacy_valid = True
            if (
                request.action == ModelTransitionAction.ROLLBACK
                and request.target_model_version_id not in scope_index.activated_version_ids
            ):
                legacy_records, legacy_valid = self._read_legacy_transitions_unlocked(scope)
            next_seq = scope_index.last_event_sequence + 1

        # Phase 2: validate transition and external WP06/WP07 authority OUTSIDE registry.lock.
        validate_model_transition(request=request, target=target, active=active)
        if (
            active is not None
            and active.version.model_version_id == request.target_model_version_id
        ):
            raise RegistryConflictError("Target model is already active.")

        with self._model_storage.open_verified(
            factory_id=scope.factory_id,
            reference=target.version.artifact,
        ):
            pass
        if active is not None:
            with self._model_storage.open_verified(
                factory_id=scope.factory_id,
                reference=active.version.artifact,
            ):
                pass

        if target.evaluation_id is None:
            raise RegistryConflictError("Target model lacks an evaluation_id.")

        is_legacy_rollback = (
            request.action == ModelTransitionAction.ROLLBACK
            and request.target_model_version_id not in scope_index.activated_version_ids
        )
        policy_sha256: str
        if is_legacy_rollback:
            if not legacy_valid:
                raise RegistryConsistencyError(
                    "Corrupt or contradictory legacy transition history blocks rollback."
                )
            if not any(
                rec.target_model_version_id == target.version.model_version_id
                for rec in legacy_records
            ):
                raise RegistryConflictError(
                    "Rollback target lacks verifiable prior activation provenance."
                )
            try:
                target_eval = self._verify_authoritative_eval(
                    scope=scope,
                    evaluation_id=target.evaluation_id,
                    evaluation_registry=evaluation_registry,
                    training_registry=training_registry,
                    expected_previous_model_version_id=target.version.previous_model_version_id,
                )
                self._verify_training_run_provenance(
                    scope=scope,
                    version=target.version,
                    training_registry=training_registry,
                )
                target.validate_evaluation(target_eval)
                policy_sha256 = target_eval.selection.authority.policy_sha256
            except RegistryNotFoundError:
                self._verify_historical_rollback_authority(
                    scope=scope,
                    target=target,
                    evaluation_registry=evaluation_registry,
                    training_registry=training_registry,
                )
                policy_sha256 = calculate_bytes_sha256(f"legacy:{target.evaluation_id}".encode())
        else:
            self._verify_training_run_provenance(
                scope=scope,
                version=target.version,
                training_registry=training_registry,
            )
            target_eval = self._verify_authoritative_eval(
                scope=scope,
                evaluation_id=target.evaluation_id,
                evaluation_registry=evaluation_registry,
                training_registry=training_registry,
                expected_previous_model_version_id=target.version.previous_model_version_id,
            )
            target.validate_evaluation(target_eval)
            if target_eval.decision != EvaluationDecision.ACCEPTED:
                raise RegistryConflictError("Only ACCEPTED evaluations can transition to ACTIVE.")
            if (
                target_eval.selection.authority.contract_sha256 != target.version.contract_sha256
                or target_eval.selection.training_run.provenance.implementation_sha256
                != target.version.implementation_sha256
            ):
                raise RegistryConflictError(
                    "Target evaluation provenance disagrees with model version."
                )
            policy_sha256 = target_eval.selection.authority.policy_sha256

            if request.action == ModelTransitionAction.PROMOTION:
                assert active is not None
                assert active.evaluation_id is not None
                if target_eval.evidence is None:
                    raise RegistryConflictError(
                        "Promotion requires authoritative evaluation evidence."
                    )
                active_cmp = target_eval.evidence.active
                if (
                    active_cmp.result is None
                    or active_cmp.unavailable_reason is not None
                    or active_cmp.model_version_id != active.version.model_version_id
                    or active_cmp.source_evaluation_id != active.evaluation_id
                    or active_cmp.artifact_id != active.version.artifact.artifact_id
                    or active_cmp.artifact_sha256 != active.version.artifact.content_sha256
                    or active_cmp.artifact_size_bytes != active.version.artifact.size_bytes
                ):
                    raise RegistryConflictError(
                        "Authoritative evaluation active comparison disagrees with active model."
                    )
                if active_cmp.active_generation != snapshot.active_generation:
                    raise RegistryConflictError(
                        "Stale active generation: evaluation was pinned against generation "
                        f"{active_cmp.active_generation}, current active generation is "
                        f"{snapshot.active_generation}."
                    )
                expected_comparison = build_promotion_comparison_from_evaluation(
                    scope=scope,
                    active_model_version_id=active.version.model_version_id,
                    challenger_model_version_id=target.version.model_version_id,
                    evaluation=target_eval,
                )
                if request.comparison is None or not _comparisons_match(
                    request.comparison, expected_comparison
                ):
                    raise RegistryConflictError(
                        "PromotionComparison does not match authoritative WP07 evaluation metrics."
                    )
                if not expected_comparison.passes:
                    raise RegistryConflictError(
                        "Authoritative comparison does not satisfy minimum promotion improvement."
                    )

        # Phase 3: re-acquire registry.lock, CAS check snapshot, write journal & commit durably.
        with locked_path(self._lock_path(scope)):
            current_pointer, current_index = self._require_consistent_scope_unlocked(scope)
            if receipt_path.is_file():
                receipt = load_json_model(receipt_path, _TransitionRequestReceipt)
                return self._verify_replay_receipt_unlocked(
                    scope=scope,
                    request=request,
                    request_sha256=request_sha256,
                    receipt=receipt,
                )

            current_target = load_json_model(target_path, ModelRegistryEntry)
            current_snapshot = self._get_active_snapshot_unlocked(scope=scope)
            if (
                current_pointer != pointer
                or current_index != scope_index
                or current_target != target
                or current_snapshot != snapshot
            ):
                raise RegistryConflictError(
                    "Model lifecycle state changed concurrently before commit."
                )

            now = max(
                datetime.now(UTC),
                target.updated_at,
                active.updated_at if active is not None else target.updated_at,
            )
            new_generation = snapshot.active_generation + 1
            activation_id = uuid4()
            transition_id = uuid4()

            active_path: Path | None = None
            active_backup: str | None = None
            archived: ModelRegistryEntry | None = None
            if active is not None:
                active_path = self._version_path(scope, active.version.model_version_id)
                active_backup = active_path.read_text(encoding="utf-8")
                archived = ModelRegistryEntry(
                    version=active.version,
                    status=ModelStatus.ARCHIVED,
                    evaluation_id=active.evaluation_id,
                    updated_at=now,
                )

            activated = ModelRegistryEntry(
                version=target.version,
                status=ModelStatus.ACTIVE,
                evaluation_id=target.evaluation_id,
                updated_at=now,
            )
            new_pointer = ActiveScopeState(
                scope=scope,
                initialized=True,
                active_model_version_id=target.version.model_version_id,
                active_generation=new_generation,
                activation_id=activation_id,
                updated_at=now,
            )
            new_activated_ids = tuple(
                dict.fromkeys((*scope_index.activated_version_ids, target.version.model_version_id))
            )
            after_index = scope_index.model_copy(
                update={
                    "highest_version_number": max(
                        scope_index.highest_version_number, target.version.version_number
                    ),
                    "last_event_sequence": next_seq,
                    "activated_version_ids": new_activated_ids,
                    "updated_at": now,
                }
            )
            assert target.evaluation_id is not None
            transition_record = ModelTransitionRecord(
                sequence_number=next_seq,
                transition_id=transition_id,
                request_id=request.request_id,
                request_sha256=request_sha256,
                scope=scope,
                action=request.action,
                prior_target_status=target.status,
                new_target_status=ModelStatus.ACTIVE,
                previous_active_model_version_id=(
                    active.version.model_version_id if active is not None else None
                ),
                target_model_version_id=target.version.model_version_id,
                previous_active_generation=snapshot.active_generation,
                new_active_generation=new_generation,
                activation_id=activation_id,
                evaluation_id=target.evaluation_id,
                policy_sha256=policy_sha256,
                target_artifact_id=target.version.artifact.artifact_id,
                target_artifact_sha256=target.version.artifact.content_sha256,
                previous_artifact_id=active.version.artifact.artifact_id if active else None,
                previous_artifact_sha256=(
                    active.version.artifact.content_sha256 if active else None
                ),
                requested_by=request.requested_by,
                reason=request.reason,
                timestamp=now,
            )
            request_receipt = _TransitionRequestReceipt(
                request_id=request.request_id,
                request_sha256=request_sha256,
                transition_id=transition_id,
                sequence_number=next_seq,
                resulting_entry=activated,
                recorded_at=now,
            )
            journal = _PendingTransitionJournal(
                transition_id=transition_id,
                request_id=request.request_id,
                request_sha256=request_sha256,
                scope=scope,
                action=request.action,
                before_target=target,
                before_previous_active=active,
                before_pointer=pointer,
                before_index=scope_index,
                after_target=activated,
                after_previous_active=archived,
                after_pointer=new_pointer,
                after_index=after_index,
                transition_record=transition_record,
                request_receipt=request_receipt,
                started_at=now,
            )

            marker_path = self._pending_transition_path(scope)
            pointer_path = self._active_pointer_path(scope)
            index_path = self._scope_index_path(scope)
            event_path = self._event_path(
                scope, sequence_number=next_seq, transition_id=transition_id
            )
            write_marker_text(marker_path, dump_json_model(journal))

            target_text = dump_json_model(activated)
            target_sha = calculate_bytes_sha256(target_text.encode("utf-8"))
            post_commit_stages: list[tuple[Path, str]] = [
                (pointer_path, dump_json_model(new_pointer)),
                (event_path, dump_json_model(transition_record)),
                (receipt_path, dump_json_model(request_receipt)),
                (index_path, dump_json_model(after_index)),
            ]

            prev_written = False
            prev_attempted_sha: str | None = None
            target_committed = False
            attempted_path: Path | None = None
            attempted_sha: str | None = None
            try:
                # Pre-commit step: archive previous active model.
                if active_path is not None and archived is not None:
                    prev_text = dump_json_model(archived)
                    prev_attempted_sha = calculate_bytes_sha256(prev_text.encode("utf-8"))
                    attempted_path = active_path
                    attempted_sha = prev_attempted_sha
                    atomic_write_text(active_path, prev_text)
                    prev_written = True
                    attempted_path = None
                    attempted_sha = None

                # Explicit durable COMMIT POINT: publish target entry as ACTIVE.
                attempted_path = target_path
                attempted_sha = target_sha
                atomic_write_text(target_path, target_text)
                target_committed = True
                attempted_path = None
                attempted_sha = None

                # Post-commit metadata propagation (never rolled back on subsequent failure).
                for stage_path, stage_content in post_commit_stages:
                    attempted_path = stage_path
                    attempted_sha = calculate_bytes_sha256(stage_content.encode("utf-8"))
                    atomic_write_text(stage_path, stage_content)
                    attempted_path = None
                    attempted_sha = None
            except BaseException:
                # Commit point check: if target already replaced on disk, never roll back!
                target_landed = target_committed or _file_matches_sha256(target_path, target_sha)
                if target_landed:
                    raise

                # Pre-commit failure on prev_path after os.replace -> keep journal for recovery.
                if (
                    not prev_written
                    and attempted_path is not None
                    and attempted_sha is not None
                    and _file_matches_sha256(attempted_path, attempted_sha)
                ):
                    raise

                rollback_errors: list[str] = []
                if prev_written and active_path is not None and active_backup is not None:
                    try:
                        atomic_write_text(active_path, active_backup)
                    except BaseException as rb_exc:
                        rollback_errors.append(f"{active_path.name}: {rb_exc}")

                if not rollback_errors:
                    marker_path.unlink(missing_ok=True)
                    fsync_directory(self._scope_dir(scope))
                raise

            marker_path.unlink(missing_ok=True)
            fsync_directory(self._scope_dir(scope))
            return activated


__all__ = ["LocalModelRegistry"]
