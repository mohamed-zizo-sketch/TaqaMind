"""Typed lease-scoped scientific execution on the existing PostgreSQL authorities."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import (
    ArtifactAdmissionHandle,
    DatasetRevisionRecord,
    JobCommitReceipt,
    JobFailureReceipt,
    JobHeartbeatReceipt,
    JobRequestBindingRecord,
    OptimizationRequestRecord,
    OptimizationScenarioRecord,
)
from taqamind.core.persistence.operations_repository import OperationsRepository
from taqamind.core.persistence.publication_manifest import Sha256
from taqamind.core.persistence.scientific_publication import (
    ScientificManifestEntry,
    ScientificPublicationHandle,
    ordered_scientific_manifest_entries,
)
from taqamind.core.persistence.security import raise_mapped_db_error

SCOPED_WORKER_PROTOCOL = "lease_scoped_v1"
ScientificOutputKind = Literal[
    "dataset_validation_readiness",
    "model_version",
    "prediction_execution",
    "indicative_financial_outcome",
    "optimization_result",
    "integrated_decision_evidence",
]


class _WorkerRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class ScientificWorkerLease(_WorkerRecord):
    job_id: int
    organization_id: UUID
    factory_id: UUID
    fencing_token: int
    worker_id: str
    lease_token: SecretStr = Field(repr=False, exclude=True)
    lease_expires_at: datetime
    job_type: str
    canonical_request_sha256: Sha256

    def publication_arguments(self) -> dict[str, Any]:
        """Pass to the existing publishers only inside the scoped V2 transaction."""
        return {
            "job_id": self.job_id,
            "fencing_token": self.fencing_token,
            "worker_id": self.worker_id,
        }


class ScientificInputArtifact(_WorkerRecord):
    role: Literal[
        "raw_dataset",
        "source_dataset",
        "engineered_dataset",
        "split_manifest",
        "readiness_evidence",
        "model",
        "prediction",
        "optimization_request",
        "optimization_scenario",
    ]
    artifact_id: UUID
    content_sha256: Sha256
    byte_size: int
    media_type: str
    storage_bucket: str
    storage_key: str
    storage_generation: int


class ScientificMappingInput(_WorkerRecord):
    approval_id: UUID
    revision_id: UUID
    spec_sha256: Sha256
    mapping_spec_jsonb: dict[str, Any]
    unit_conversions_jsonb: dict[str, Any]


class ScientificTrainingInput(_WorkerRecord):
    training_run_id: UUID
    candidate_config_jsonb: dict[str, Any]
    split_id: UUID
    preparation_semantic_sha256: Sha256
    split_manifest_artifact_id: UUID
    split_strategy: str
    train_row_count: int
    val_row_count: int
    test_row_count: int


class ScientificModelInput(_WorkerRecord):
    model_version_id: UUID
    contract_sha256: Sha256
    implementation_sha256: Sha256
    preparation_semantic_sha256: Sha256
    model_artifact_id: UUID


class ScientificWorkerInputs(_WorkerRecord):
    binding: JobRequestBindingRecord
    payload: dict[str, Any]
    lease_expires_at: datetime
    deadline_at: datetime
    dataset: DatasetRevisionRecord | None
    source_dataset: DatasetRevisionRecord | None
    engineered: DatasetRevisionRecord | None
    mapping: ScientificMappingInput | None
    readiness: dict[str, Any] | None
    training: ScientificTrainingInput | None
    model: ScientificModelInput | None
    prediction: dict[str, Any] | None
    price: dict[str, Any] | None
    tariff: dict[str, Any] | None
    optimization_request: OptimizationRequestRecord | None
    scenario: OptimizationScenarioRecord | None
    solver_policy: dict[str, Any] | None
    workflow: dict[str, Any] | None
    artifacts: tuple[ScientificInputArtifact, ...]


class CommittedScientificResult(_WorkerRecord):
    result_kind: str
    result_id: UUID
    content_sha256: Sha256


def scientific_worker_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Opt in before durable admission so the immutable digest includes the protocol."""
    if "worker_authority" in payload and payload["worker_authority"] != SCOPED_WORKER_PROTOCOL:
        raise ValueError("Conflicting scientific worker protocol.")
    return {**payload, "worker_authority": SCOPED_WORKER_PROTOCOL}


def _lease_args(lease: ScientificWorkerLease) -> dict[str, Any]:
    return {
        "jid": lease.job_id,
        "fence": lease.fencing_token,
        "token": lease.lease_token.get_secret_value(),
        "request": lease.canonical_request_sha256,
    }


def _execute(conn: Connection, sql: str, parameters: dict[str, Any], operation: str):
    try:
        return conn.execute(text(sql), parameters)
    except DBAPIError as exc:
        raise_mapped_db_error(exc, operation)


class ScientificWorkerRepository:
    """Caller owns each short transaction. Do storage I/O and compute after checkout ends."""

    @staticmethod
    def claim(conn: Connection, *, lease_seconds: int = 120) -> ScientificWorkerLease | None:
        row = (
            _execute(
                conn,
                "SELECT * FROM operations.claim_scientific_worker_job(:seconds)",
                {"seconds": lease_seconds},
                "claim_scientific_worker_job",
            )
            .mappings()
            .one_or_none()
        )
        return None if row is None else ScientificWorkerLease.model_validate(dict(row))

    @staticmethod
    def resolve_inputs(conn: Connection, *, lease: ScientificWorkerLease) -> ScientificWorkerInputs:
        document = _execute(
            conn,
            "SELECT operations.get_scientific_worker_inputs(:jid,:fence,:token,:request)::text",
            _lease_args(lease),
            "get_scientific_worker_inputs",
        ).scalar_one()
        return ScientificWorkerInputs.model_validate(json.loads(document, parse_float=Decimal))

    @staticmethod
    def renew(
        conn: Connection, *, lease: ScientificWorkerLease, extend_seconds: int = 120
    ) -> JobHeartbeatReceipt:
        row = (
            _execute(
                conn,
                "SELECT * FROM operations.renew_scientific_worker_job("
                ":jid,:fence,:token,:request,:seconds)",
                {**_lease_args(lease), "seconds": extend_seconds},
                "renew_scientific_worker_job",
            )
            .mappings()
            .one()
        )
        return JobHeartbeatReceipt.model_validate(dict(row))

    @staticmethod
    def fail(
        conn: Connection, *, lease: ScientificWorkerLease, retryable: bool, failure_code: str
    ) -> JobFailureReceipt:
        row = (
            _execute(
                conn,
                "SELECT * FROM operations.fail_scientific_worker_job("
                ":jid,:fence,:token,:request,:retry,:code)",
                {**_lease_args(lease), "retry": retryable, "code": failure_code},
                "fail_scientific_worker_job",
            )
            .mappings()
            .one()
        )
        return JobFailureReceipt.model_validate(dict(row))

    @staticmethod
    def stage_output(
        conn: Connection,
        *,
        lease: ScientificWorkerLease,
        kind: ScientificOutputKind,
        content_sha256: str,
        byte_size: int,
        media_type: str,
    ) -> ArtifactAdmissionHandle:
        row = (
            _execute(
                conn,
                "SELECT * FROM industrial.stage_scientific_worker_artifact("
                ":jid,:fence,:token,:request,:kind,:digest,:size,:media)",
                {
                    **_lease_args(lease),
                    "kind": kind,
                    "digest": content_sha256,
                    "size": byte_size,
                    "media": media_type,
                },
                "stage_scientific_worker_artifact",
            )
            .mappings()
            .one()
        )
        return ArtifactAdmissionHandle.model_validate(dict(row))

    @staticmethod
    def begin_publication(
        conn: Connection,
        *,
        lease: ScientificWorkerLease,
        entries: Sequence[ScientificManifestEntry],
    ) -> ScientificPublicationHandle:
        expected = ordered_scientific_manifest_entries(entries)
        row = (
            _execute(
                conn,
                "SELECT * FROM operations.begin_scoped_scientific_publication("
                ":jid,:fence,:token,:request,CAST(:expected AS jsonb))",
                {
                    **_lease_args(lease),
                    "expected": json.dumps([e.model_dump(mode="json") for e in expected]),
                },
                "begin_scoped_scientific_publication",
            )
            .mappings()
            .one()
        )
        return ScientificPublicationHandle.model_validate(dict(row))

    @staticmethod
    def commit_publication(conn: Connection, *, lease: ScientificWorkerLease) -> JobCommitReceipt:
        """Finalize in the same transaction as the scoped begin and canonical publishers."""
        return OperationsRepository.commit_job_finalization(conn, **lease.publication_arguments())

    @staticmethod
    def reconcile_publication(
        conn: Connection, *, lease: ScientificWorkerLease, manifest_sha256: str
    ) -> ScientificPublicationHandle:
        """Call in a separate read-only READ COMMITTED transaction after ambiguous transport."""
        row = (
            _execute(
                conn,
                "SELECT * FROM operations.reconcile_scoped_scientific_publication("
                ":jid,:fence,:token,:request,:manifest)",
                {**_lease_args(lease), "manifest": manifest_sha256},
                "reconcile_scoped_scientific_publication",
            )
            .mappings()
            .one()
        )
        return ScientificPublicationHandle.model_validate(dict(row))

    @staticmethod
    def committed_results(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, job_id: int
    ) -> tuple[CommittedScientificResult, ...]:
        """Use the API role with the established verified browser session context."""
        rows = _execute(
            conn,
            "SELECT * FROM operations.get_committed_scientific_results(:org,:fac,:jid)",
            {"org": organization_id, "fac": factory_id, "jid": job_id},
            "get_committed_scientific_results",
        ).mappings()
        return tuple(CommittedScientificResult.model_validate(dict(row)) for row in rows)

    @staticmethod
    def mark_abandoned_outputs(conn: Connection, *, limit: int = 100) -> tuple[UUID, ...]:
        ids = _execute(
            conn,
            "SELECT industrial.mark_abandoned_scientific_artifacts(:limit)",
            {"limit": limit},
            "mark_abandoned_scientific_artifacts",
        ).scalars()
        return tuple(ids)
