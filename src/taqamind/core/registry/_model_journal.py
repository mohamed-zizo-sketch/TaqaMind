"""Model lifecycle journal records, integrity checks and strict readers."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from taqamind.core.interfaces.artifacts import SHA256Digest, calculate_bytes_sha256
from taqamind.core.interfaces.dataset_registry import (
    RegistryConsistencyError,
)
from taqamind.core.interfaces.model_registry import (
    ActiveScopeState,
    ModelRegistryEntry,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRecord,
    ModelTransitionRequest,
    PromotionComparison,
)
from taqamind.core.registry._json_store import (
    load_json_model,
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
