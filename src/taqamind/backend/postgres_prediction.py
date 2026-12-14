"""Signed APPLICATION preparation for a scoped Bakery prediction job."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from time import monotonic
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend import bakery_profile
from taqamind.backend.postgres_activation import ActivationScope, resolve_model_evidence
from taqamind.backend.postgres_jobs import JobReference, submitted_status
from taqamind.backend.postgres_training import LocalTrainingPreparation, PreparationScope, resolve
from taqamind.backend.prediction_execution import (
    PredictionInput,
    PreparedPrediction,
    decode_observations,
    prediction_identities,
)
from taqamind.backend.process_supervisor import ProcessJobSupervisor
from taqamind.backend.scientific_custody import MAX_CUSTODY_BYTES, read_bounded
from taqamind.backend.services import BackendError, Call
from taqamind.backend.worker import JobLease, ScientificExecutionFailed
from taqamind.core.persistence import (
    ArtifactLifecycleRepository,
    IndustrialDataRepository,
    MLRepository,
    OperationsRepository,
)
from taqamind.core.persistence.models import ArtifactAdmissionHandle
from taqamind.core.persistence.scientific_worker_repository import scientific_worker_payload

from .postgres_training import SOURCE, TASK

PREDICTION_PREP_ENTRYPOINT = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); from pathlib import Path; "
    "from taqamind.backend.prediction_execution import prepare_prediction; "
    "prepare_prediction(Path.cwd())"
)


@dataclass(frozen=True, slots=True)
class PredictionPreparationScope:
    source: PreparationScope
    model: ActivationScope

    @property
    def identity(self) -> dict[str, str]:
        return {
            "source_revision_id": str(self.source.source_revision),
            "source_mapping_approval_id": str(self.source.mapping_id),
            "database_model_version_id": str(self.model.model_id),
        }


def resolve_prediction(
    conn: Connection, organization: UUID, factory: UUID, actor: UUID, call: Call
) -> PredictionPreparationScope:
    assert call.job is not None
    if call.job.model_id is None:
        raise BackendError(422)
    source = resolve(conn, organization, factory, actor, call, purpose="prediction")
    pointer = MLRepository.get_active_model_pointer(
        conn, organization_id=organization, factory_id=factory, **TASK
    )
    if pointer is None or pointer.active_model_version_id != call.job.model_id:
        raise BackendError(409)
    model = resolve_model_evidence(conn, organization, factory, call.job.model_id)
    if source.raw_contract!=model.evidence.entry.version.contract_sha256:
        raise BackendError(409)
    return PredictionPreparationScope(source, model)


def replay(conn: Connection, scope: PredictionPreparationScope, key: str, references: JobReference):
    source = scope.source
    row = (
        conn.execute(
            text("""
              SELECT job_id,payload_jsonb FROM operations.durable_jobs
              WHERE organization_id=:org AND factory_id=:factory AND job_type='ml_predict'
                AND requested_by_user_id=:actor AND idempotency_key=:key
            """),
            {
                "org": source.organization,
                "factory": source.factory,
                "actor": source.actor,
                "key": key,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    if any(row["payload_jsonb"].get(key) != value for key, value in scope.identity.items()):
        raise BackendError(409)
    return submitted_status(conn, source.organization, source.factory, references, row["job_id"])


def compute(
    service: LocalTrainingPreparation, scope: PredictionPreparationScope, checkpoint
) -> tuple[PreparedPrediction, bytes, PredictionInput]:
    reference = uuid4()
    source = scope.source
    request = PredictionInput(
        reference=reference,
        factory_id=source.factory,
        source_revision_id=source.source_revision,
        scope_time=source.mapping_approved_at,
        execution_id=uuid5(
            NAMESPACE_URL, f"{source.source_revision}:{source.mapping_sha}:{scope.model.model_id}"
        ),
        model_id=scope.model.model_id,
        mapping=source.mapping,
        model_evidence=scope.model.evidence.encode(),
    )
    result = None

    def command(_, directory):
        (directory / "input.json").write_text(request.model_dump_json(), encoding="utf-8")
        (directory / "dataset.csv").write_bytes(service.custody.read_input(source.artifact))
        return (sys.executable, "-I", "-B", "-c", PREDICTION_PREP_ENTRYPOINT, SOURCE)

    def consume(directory, staged):
        nonlocal result
        output = PreparedPrediction.model_validate_json(
            read_bounded(directory / "outcome.json", 64 * 1024)
        )
        engineered = read_bounded(directory / "engineered.csv", MAX_CUSTODY_BYTES)
        if (staged.reference, output.reference, output.source_revision_id) != (
            reference,
            reference,
            source.source_revision,
        ):
            raise ScientificExecutionFailed("Prediction preparation identity mismatch")
        result = (output, engineered, request)

    supervisor = ProcessJobSupervisor(
        command,
        scratch_root=service.scratch,
        max_rss_bytes=1024**3,
        consume=consume,
        checkpoint_interval=0.25,
    )
    supervisor(
        JobLease(
            reference,
            "local-preparation",
            "",
            source.mapping_approved_at,
            "prediction_preparation",
            source.source_revision,
        ),
        deadline=monotonic() + 30,
        checkpoint=checkpoint,
    )
    if result is None:
        raise ScientificExecutionFailed("Prediction preparation produced no verified output")
    return result


def begin(
    conn: Connection, scope: PredictionPreparationScope, output: PreparedPrediction, content: bytes
) -> ArtifactAdmissionHandle:
    import hashlib

    if hashlib.sha256(content).hexdigest() != output.engineered_sha256:
        raise BackendError(409)
    return ArtifactLifecycleRepository.begin_admission(
        conn,
        factory_id=scope.source.factory,
        content_sha256=output.engineered_sha256,
        byte_size=len(content),
        media_type="text/csv",
        artifact_scope="factory",
        kms_key_ref=scope.source.kms_key,
        classification="confidential_customer",
    )


def register_and_admit(
    conn, scope, output, request, handle, idempotency_key: str, references: JobReference
):
    source = scope.source
    conn.execute(
        text("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:scope, 0))"),
        {"scope": f"taqamind:prediction:{source.organization}:{source.dataset}"},
    )
    previous = replay(conn, scope, idempotency_key, references)
    if previous is not None:
        return previous
    tenant = {"organization_id": source.organization, "factory_id": source.factory}
    revision_number = conn.execute(
        text("""SELECT coalesce(max(revision_number),0)+1 FROM industrial.dataset_revisions
                 WHERE organization_id=:org AND factory_id=:fac AND dataset_id=:dataset"""),
        {"org": source.organization, "fac": source.factory, "dataset": source.dataset},
    ).scalar_one()
    upload = IndustrialDataRepository.record_upload(
        conn,
        **tenant,
        sector_code=TASK["sector_code"],
        process_code=TASK["process_code"],
        artifact_id=handle.artifact_id,
        uploaded_by_user_id=source.actor,
        sanitized_filename="bakery-prediction-engineered.csv",
    )
    revision = IndustrialDataRepository.register_dataset_revision(
        conn,
        **tenant,
        dataset_id=source.dataset,
        revision_number=revision_number,
        parent_revision_id=source.source_revision,
        upload_id=upload.upload_id,
        artifact_id=handle.artifact_id,
        row_count=output.row_count,
        canonical_content_sha256=output.engineered_sha256,
        contract_sha256=scope.model.evidence.entry.version.contract_sha256,
        schema_fingerprint_sha256=output.schema_fingerprint,
        feature_identities=list(output.feature_names),
        is_synthetic_reference=source.synthetic,
    )
    identities = prediction_identities(decode_observations(output.observation_proof))
    if len(identities) != output.row_count or (
        any(row[2] is None for row in identities) and (not bakery_profile.lab() or source.synthetic)
    ):
        raise BackendError(422)
    receipt = OperationsRepository.submit_durable_job(
        conn,
        factory_id=source.factory,
        job_type="ml_predict",
        idempotency_key=idempotency_key,
        model_version_id=scope.model.model_id,
        dataset_revision_id=source.source_revision,
        engineered_revision_id=revision.revision_id,
        deadline_seconds=180,
        payload=scientific_worker_payload(
            scope.identity
            | {
                "mapping_approval_id": str(source.mapping_id),
                "execution_scope_time": request.scope_time.isoformat(),
                "execution_id": str(request.execution_id),
                "model_evidence": request.model_evidence,
                "observation_proof": output.observation_proof,
                "prediction_identities_v1": identities,
            }
        ),
    )
    return submitted_status(conn, source.organization, source.factory, references, receipt.job_id)
