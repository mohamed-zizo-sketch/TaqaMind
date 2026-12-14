"""Short signed APPLICATION transactions around bounded scientific preparation."""

from __future__ import annotations

from taqamind.backend import bakery_profile as bp

import hashlib
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from time import monotonic
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.ml_preparation import PreparationInput, PreparationOutput
from taqamind.backend.postgres_jobs import JobReference, submitted_status
from taqamind.backend.process_supervisor import ProcessJobSupervisor
from taqamind.backend.scientific_custody import (
    MAX_CUSTODY_BYTES,
    LocalScientificCustody,
    read_bounded,
)
from taqamind.backend.services import BackendError, Call
from taqamind.backend.worker import JobLease, LeaseLost, ScientificExecutionFailed
from taqamind.core.persistence import (
    ArtifactLifecycleRepository,
    IndustrialDataRepository,
    MLRepository,
    OperationsRepository,
)
from taqamind.core.persistence.models import ArtifactAdmissionHandle
from taqamind.core.persistence.scientific_worker_repository import (
    ScientificInputArtifact,
    scientific_worker_payload,
)
from taqamind.core.workflow import MappingApproval
from taqamind.domains.food_beverage.processes.bakery import TASK_ID

PREPARATION_SECONDS = 30
TASK = {"sector_code": "food_beverage", "process_code": "bakery", "task_id": TASK_ID}
SOURCE = str(Path(__file__).resolve().parents[2])
PREPARATION_ENTRYPOINT = (
    "import sys; sys.path.insert(0, sys.argv.pop(1)); from pathlib import Path; "
    "from taqamind.backend.ml_preparation import prepare_training; prepare_training(Path.cwd())"
)


@dataclass(frozen=True, slots=True)
class PreparationScope:
    organization: UUID
    factory: UUID
    actor: UUID
    source_revision: UUID
    dataset: UUID
    mapping_id: UUID
    mapping_sha: str
    mapping_approved_at: datetime
    mapping: MappingApproval
    kms_key: str
    artifact: ScientificInputArtifact
    synthetic: bool
    raw_contract: str

    @property
    def identity(self) -> dict[str, str]:
        return {
            "preparation_profile": "local_bakery_synthetic_temporal_v1" if self.synthetic else "local_bakery_confirmed_v1",
            "source_revision_id": str(self.source_revision),
            "source_content_sha256": self.artifact.content_sha256,
            "source_mapping_approval_id": str(self.mapping_id),
        }


@dataclass(frozen=True, slots=True)
class PreparedTraining:
    outcome: PreparationOutput
    engineered: bytes
    split: bytes
    leakage_sha: str


def resolve(
    conn: Connection,
    organization: UUID,
    factory: UUID,
    actor: UUID,
    call: Call,
    *,
    purpose: str = "training",
):
    command = call.job
    assert command is not None
    if command.task_id != TASK_ID or command.mapping_approval_id is None:
        raise BackendError(422)
    row = (
        conn.execute(
            text("""
          SELECT r.dataset_id,r.artifact_id,r.canonical_content_sha256,r.contract_sha256,r.is_synthetic_reference,m.approved_by_user_id,
                 m.spec_sha256,m.mapping_spec_jsonb,m.unit_conversions_jsonb,m.approved_at,o.kms_key_alias
          FROM industrial.dataset_revisions r
          JOIN industrial.datasets d USING (organization_id,factory_id,dataset_id)
          JOIN industrial.mapping_and_unit_approvals m
            USING (organization_id,factory_id,revision_id)
          JOIN identity.organizations o USING (organization_id)
          WHERE r.organization_id=:org AND r.factory_id=:fac AND r.revision_id=:rev
            AND m.approval_id=:mapping AND m.approval_status='approved'
            AND d.sector_code='food_beverage' AND d.process_code='bakery'
            AND d.task_id=:task AND d.purpose=:purpose
            AND r.parent_revision_id IS NULL
        """),
            {
                "org": organization,
                "fac": factory,
                "rev": command.dataset_revision_id,
                "mapping": command.mapping_approval_id,
                "task": TASK_ID,
                "purpose": purpose,
            },
        )
        .mappings()
        .one_or_none()
    )
    if row is None or command.dataset_revision_id is None:
        raise BackendError(404)
    blob = ArtifactLifecycleRepository.get_artifact(
        conn, organization_id=organization, artifact_id=row["artifact_id"]
    )
    if (
        blob is None
        or blob.factory_id != factory
        or blob.scan_status != "clean"
        or blob.lifecycle_state != "admitted"
        or blob.content_sha256 != row["canonical_content_sha256"]
    ):
        raise BackendError(409)
    try:
        mapping=bp.unpack(row["mapping_spec_jsonb"],row["is_synthetic_reference"],training=purpose=="training")
    except ValueError:
        raise BackendError(422) from None
    if bp.lab():
        if str(row["approved_by_user_id"])!=mapping.approved_by:
            raise BackendError(409)
        if purpose=="training":
            ready=IndustrialDataRepository.get_latest_readiness(conn,organization_id=organization,factory_id=factory,revision_id=command.dataset_revision_id)
            if (ready is None or ready.readiness_status not in {"ready","ready_with_warnings"} or ready.blocking_issue_count
                or ready.profile_summary_jsonb.get("approval_id")!=str(command.mapping_approval_id)
                or ready.profile_summary_jsonb.get("approved_mapping_sha256")!=row["spec_sha256"]
                or ready.profile_summary_jsonb.get("synthetic_reference") is not False):
                raise BackendError(409)
    if mapping.source_units != row["unit_conversions_jsonb"]:
        raise BackendError(409)
    artifact = ScientificInputArtifact(
        role="raw_dataset", **blob.model_dump(include=set(ScientificInputArtifact.model_fields))
    )
    return PreparationScope(
        organization,
        factory,
        actor,
        command.dataset_revision_id,
        row["dataset_id"],
        command.mapping_approval_id,
        row["spec_sha256"],
        row["approved_at"],
        mapping,
        row["kms_key_alias"],
        artifact,row["is_synthetic_reference"],row["contract_sha256"],
    )


def replay(conn: Connection, scope: PreparationScope, key: str, references: JobReference):
    job = (
        conn.execute(
            text("""
          SELECT job_id,factory_id,job_type,payload_jsonb FROM operations.durable_jobs
          WHERE organization_id=:org AND factory_id=:factory AND job_type='ml_train'
            AND requested_by_user_id=:actor AND idempotency_key=:key
        """),
            {"org": scope.organization, "factory": scope.factory, "actor": scope.actor, "key": key},
        )
        .mappings()
        .one_or_none()
    )
    if job is None:
        return None
    if (
        job["factory_id"] != scope.factory
        or job["job_type"] != "ml_train"
        or any(job["payload_jsonb"].get(name) != value for name, value in scope.identity.items())
    ):
        raise BackendError(409)
    return submitted_status(conn, scope.organization, scope.factory, references, job["job_id"])


class LocalTrainingPreparation:
    def __init__(self, custody: LocalScientificCustody, scratch: Path):
        self.custody = custody
        self.scratch = scratch.resolve()
        if any(
            self.scratch.is_relative_to(root) or root.is_relative_to(self.scratch)
            for root in (custody.store.root_dir, custody.spool)
        ):
            raise ValueError("Separate training preparation scratch from custody")
        self.scratch.mkdir(mode=0o700, parents=True, exist_ok=True)

    def compute(self, scope: PreparationScope, checkpoint: Callable[[], None]) -> PreparedTraining:
        reference = uuid4()
        request = PreparationInput(
            reference=reference,
            organization_id=scope.organization,
            factory_id=scope.factory,
            source_revision_id=scope.source_revision,
            confirmed_at=scope.mapping_approved_at,synthetic=scope.synthetic,
            mapping=scope.mapping,
            execution_id=uuid5(NAMESPACE_URL, f"{scope.source_revision}:{scope.mapping_sha}"),
        )
        result = None

        def command(_, directory):
            (directory / "input.json").write_text(request.model_dump_json(), encoding="utf-8")
            (directory / "dataset.csv").write_bytes(self.custody.read_input(scope.artifact))
            return (sys.executable, "-I", "-B", "-c", PREPARATION_ENTRYPOINT, SOURCE)

        def consume(directory, staged):
            nonlocal result
            output = PreparationOutput.model_validate_json(
                read_bounded(directory / "outcome.json", MAX_CUSTODY_BYTES)
            )
            engineered = read_bounded(directory / "engineered.csv", MAX_CUSTODY_BYTES)
            split = read_bounded(directory / "split.json", MAX_CUSTODY_BYTES)
            leakage = read_bounded(directory / "leakage.json", MAX_CUSTODY_BYTES)
            if (
                output.reference != reference
                or staged.reference != reference
                or output.source_revision_id != scope.source_revision
                or output.engineered_sha256 != hashlib.sha256(engineered).hexdigest()
            ):
                raise ScientificExecutionFailed("Preparation returned an unrelated output")
            result = PreparedTraining(
                output, engineered, split, hashlib.sha256(leakage).hexdigest()
            )

        supervisor = ProcessJobSupervisor(
            command,
            scratch_root=self.scratch,
            max_rss_bytes=1024**3,
            consume=consume,
            checkpoint_interval=0.25,
        )
        supervisor(
            JobLease(
                reference,
                "local-preparation",
                "",
                datetime.now(UTC) + timedelta(seconds=PREPARATION_SECONDS),
                "training_preparation",
                scope.source_revision,
            ),
            deadline=monotonic() + PREPARATION_SECONDS,
            checkpoint=checkpoint,
        )
        if result is None:
            raise ScientificExecutionFailed("No verified preparation artifacts")
        return result


def begin_artifacts(
    conn, scope, prepared
) -> tuple[ArtifactAdmissionHandle, ArtifactAdmissionHandle]:
    handles = []
    for content, media in ((prepared.engineered, "text/csv"), (prepared.split, "application/json")):
        handles.append(
            ArtifactLifecycleRepository.begin_admission(
                conn,
                factory_id=scope.factory,
                content_sha256=hashlib.sha256(content).hexdigest(),
                byte_size=len(content),
                media_type=media,
                artifact_scope="factory",
                kms_key_ref=scope.kms_key,
                classification="confidential_customer",
            )
        )
    return tuple(handles)


def register_and_admit(conn, scope, prepared, handles, key, references):
    # Serialize registration only. Computation and custody complete before this transaction.
    conn.execute(
        text("SELECT pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(:scope, 0))"),
        {
            "scope": (
                f"taqamind:training:{scope.organization}:{scope.factory}:"
                f"{scope.artifact.content_sha256}"
            )
        },
    )
    existing = replay(conn, scope, key, references)
    if existing is not None:
        return existing
    prior = conn.execute(
        text("""
            SELECT 1 FROM operations.durable_jobs
            WHERE organization_id=:org AND factory_id=:factory AND job_type='ml_train'
              AND payload_jsonb->>'source_content_sha256'=:digest
            LIMIT 1
        """),
        {
            "org": scope.organization,
            "factory": scope.factory,
            "digest": scope.artifact.content_sha256,
        },
    ).scalar_one_or_none()
    if prior is not None:
        raise BackendError(409)
    outcome = prepared.outcome
    tenant = {"organization_id": scope.organization, "factory_id": scope.factory}
    engineered, split = handles
    number = conn.execute(
        text("""SELECT coalesce(max(revision_number),0)+1 FROM industrial.dataset_revisions
                 WHERE organization_id=:org AND factory_id=:fac AND dataset_id=:dataset"""),
        {"org": scope.organization, "fac": scope.factory, "dataset": scope.dataset},
    ).scalar_one()
    upload = IndustrialDataRepository.record_upload(
        conn,
        **tenant,
        sector_code=TASK["sector_code"],
        process_code=TASK["process_code"],
        artifact_id=engineered.artifact_id,
        uploaded_by_user_id=scope.actor,
        sanitized_filename="bakery-engineered.csv",
    )
    revision = IndustrialDataRepository.register_dataset_revision(
        conn,
        **tenant,
        dataset_id=scope.dataset,
        revision_number=number,
        parent_revision_id=scope.source_revision,
        upload_id=upload.upload_id,
        artifact_id=engineered.artifact_id,
        row_count=outcome.row_count,
        canonical_content_sha256=outcome.engineered_sha256,
        contract_sha256=outcome.contract_sha256,
        schema_fingerprint_sha256=outcome.schema_fingerprint,
        feature_identities=list(outcome.features),
        is_synthetic_reference=scope.synthetic,
    )
    mapping = outcome.mapping.model_dump(mode="json")
    if not scope.synthetic:
        mapping["target_confirmation"]=bp.MARKER
    approved = IndustrialDataRepository.record_mapping_approval(
        conn,
        **tenant,
        revision_id=revision.revision_id,
        mapping_spec=mapping,
        unit_conversions=outcome.mapping.source_units,
        spec_sha256=scope.mapping_sha,
        approved_by_user_id=scope.actor,
    )
    split_row = MLRepository.create_preprocessing_split(
        conn,
        **tenant,
        **TASK,
        dataset_revision_id=revision.revision_id,
        split_strategy="time",
        preparation_semantic_sha256=outcome.preparation_sha256,
        split_manifest_artifact_id=split.artifact_id,
        train_row_count=outcome.train_rows,
        val_row_count=outcome.validation_rows,
        test_row_count=outcome.test_rows,
        leakage_checked=True,
    )
    training = MLRepository.create_training_run(
        conn,
        **tenant,
        **TASK,
        dataset_revision_id=revision.revision_id,
        split_id=split_row.split_id,
        requested_by_user_id=scope.actor,
        candidate_config=outcome.candidate_config.model_dump(mode="json"),
    )
    receipt = OperationsRepository.submit_durable_job(
        conn,
        factory_id=scope.factory,
        job_type="ml_train",
        idempotency_key=key,
        training_run_id=training.training_run_id,
        deadline_seconds=600,
        payload=scientific_worker_payload(
            scope.identity
            | {
                "mapping_approval_id": str(approved.approval_id),
                "leakage_evidence_sha256": prepared.leakage_sha,
                "lineage_snapshot_zlib": outcome.lineage_snapshot.encode(),
            }
        ),
    )
    return submitted_status(conn, scope.organization, scope.factory, references, receipt.job_id)


def bounded_checkpoint(stop: Event, deadline: float) -> None:
    if stop.is_set() or monotonic() >= deadline:
        raise LeaseLost
