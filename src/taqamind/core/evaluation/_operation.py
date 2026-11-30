"""Durable state and in-process owner of one protected evaluation."""

from datetime import datetime
from threading import get_ident
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from taqamind.core.interfaces.artifacts import SHA256Digest
from taqamind.core.interfaces.evaluation import FinalEvaluationResult, FrozenModelSelection
from taqamind.core.interfaces.training_registry import (
    EvaluationReservation,
    canonical_record_fingerprint,
)


class OperationRecord(BaseModel):
    """One atomic snapshot of a reserved, exposed or completed operation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    version: Literal[1] = 1
    selection: FrozenModelSelection
    reservation: EvaluationReservation
    phase: Literal[
        "reserved", "preflight", "exposed", "failed_unexposed", "exposed_incomplete", "complete"
    ]
    exposed_at: datetime | None = None
    projection_sha256: SHA256Digest | None = None
    result: FinalEvaluationResult | None = None
    failure_type: str | None = None

    @model_validator(mode="after")
    def validate_state(self) -> Self:
        if self.selection.authority is None or self.reservation.selection_id != self.operation_id:
            raise ValueError("Operation must bind an authoritative frozen selection.")
        if self.selection.authority.training_sha256 != canonical_record_fingerprint(
            self.selection.training_run
        ) or self.selection.authority.policy_sha256 != canonical_record_fingerprint(
            self.selection.policy
        ):
            raise ValueError("Operation selection digests do not match their stored sources.")
        development = self.selection.training_run.development_split
        self.reservation.scope.validate_context(development.context)
        if (
            self.reservation.split_id != development.split_id
            or self.reservation.execution_id != development.context.execution_id
        ):
            raise ValueError("Operation reservation differs from the frozen training scope.")
        if (self.exposed_at is None) != (self.projection_sha256 is None):
            raise ValueError("Exposure receipt fields must be present together.")
        if self.phase in ("reserved", "preflight", "failed_unexposed") and self.exposed_at:
            raise ValueError("Unexposed operation cannot contain an exposure receipt.")
        if self.phase in ("exposed", "complete") and self.exposed_at is None:
            raise ValueError("Exposed operation requires a verified projection receipt.")
        if (self.phase == "complete") != (self.result is not None):
            raise ValueError("Operation state and authoritative result disagree.")
        if self.result is not None:
            evidence = self.result.evidence
            if (
                self.result.evaluation_id != self.operation_id
                or self.result.selection != self.selection
                or evidence is None
                or evidence.reservation_id != self.reservation.reservation_id
                or evidence.exposed_at != self.exposed_at
                or evidence.projection_sha256 != self.projection_sha256
                or evidence.selection_sha256 != canonical_record_fingerprint(self.selection)
                or self.result.split_manifest.test.record_ids != self.reservation.test_record_ids
            ):
                raise ValueError("Completed evaluation evidence differs from its operation.")
        return self

    @property
    def operation_id(self) -> UUID:
        return self.selection.selection_id


class EvaluationOperation:
    """Request-scoped evaluator capability, valid only within the owner's lease."""

    def __init__(self, registry, record: OperationRecord, membership, artifact, *, replay=False):
        self._registry = registry
        self.owner_thread = get_ident()
        self.record = record
        self.membership = membership
        self.artifact = artifact
        self.replay = replay
        self.projection = None

    @property
    def selection(self):
        return self.record.selection

    @property
    def reservation(self):
        return self.record.reservation

    def preflight_verified(self):
        self._registry._set_preflight(self)

    def publish(self, result):
        return self._registry._publish_operation(self, result)
