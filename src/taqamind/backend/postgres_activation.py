"""Explicit human activation with scanner-admitted comparison evidence."""

from __future__ import annotations

import os
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend import bakery_profile as bp
from taqamind.backend.contracts import ModelActivation, ModelActivationCommand
from taqamind.backend.model_evidence import EVIDENCE_FIELD, ModelEvidence
from taqamind.backend.services import BackendError
from taqamind.core.persistence import ArtifactLifecycleRepository, MLRepository
from taqamind.core.persistence.models import ArtifactAdmissionHandle
from taqamind.domains.food_beverage.processes.bakery import TASK_ID


def local_owner(org: UUID, factory: UUID, user: UUID) -> bool:
    """Only an operator-pinned lab identity. Existing DB grants remain mandatory."""
    return (
        bp.lab()
        and os.environ.get("TAQAMIND_BACKEND_BROWSER_ORIGIN") == "https://127.0.0.1:4198"
        and f"{org}/{factory}/{user}" in os.environ.get("TQ_LOCAL_OWNER_SCOPES", "").split(",")
    )


@dataclass(frozen=True, slots=True)
class ActivationScope:
    organization: UUID
    factory: UUID
    model_id: UUID
    kms_key: str
    evidence: ModelEvidence


def resolve_model_evidence(
    conn: Connection,
    organization: UUID,
    factory: UUID,
    model_id: UUID,
    *,
    reviewer: UUID | None = None,
) -> ActivationScope:
    row = (
        conn.execute(
            text("""
                SELECT m.metrics_jsonb, m.contract_sha256, m.implementation_sha256,
                       m.preparation_semantic_sha256, m.status, o.kms_key_alias,
                       a.content_sha256, a.byte_size, r.is_synthetic_reference,
                       u.uploaded_by_user_id
                FROM ml.model_versions m
                JOIN industrial.dataset_revisions r
                  ON (r.organization_id,r.factory_id,r.revision_id)=
                     (m.organization_id,m.factory_id,m.training_dataset_revision_id)
                JOIN industrial.upload_records u ON
                 (r.organization_id,r.factory_id,r.upload_id)=
                 (u.organization_id,u.factory_id,u.upload_id)
                JOIN industrial.artifact_blobs a
                  ON (a.organization_id,a.factory_id,a.artifact_id)=
                     (m.organization_id,m.factory_id,m.model_artifact_id)
                JOIN identity.organizations o ON o.organization_id=m.organization_id
                WHERE m.organization_id=:organization AND m.factory_id=:factory
                  AND m.model_version_id=:model AND m.sector_code='food_beverage'
                  AND m.process_code='bakery' AND m.task_id=:task
                  AND a.lifecycle_state='admitted' AND a.scan_status='clean'
            """),
            {"organization": organization, "factory": factory, "model": model_id, "task": TASK_ID},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise BackendError(404)
    if bp.lab() and reviewer is not None:
        original = conn.execute(
            text("""
            SELECT u.uploaded_by_user_id FROM ml.model_versions m
            JOIN industrial.dataset_revisions r ON (r.organization_id,r.factory_id,r.revision_id)=
                (m.organization_id,m.factory_id,m.training_dataset_revision_id)
            JOIN industrial.dataset_revisions raw ON
            (raw.organization_id,raw.factory_id,raw.dataset_id,raw.revision_id)=
                (r.organization_id,r.factory_id,r.dataset_id,r.parent_revision_id)
            JOIN industrial.upload_records u ON (u.organization_id,u.factory_id,u.upload_id)=
                (raw.organization_id,raw.factory_id,raw.upload_id)
            WHERE m.organization_id=:o AND m.factory_id=:f AND m.model_version_id=:mid
        """),
            dict(o=organization, f=factory, mid=model_id),
        ).scalar_one_or_none()
        if (
            not original
            or not row["uploaded_by_user_id"]
            or (
                reviewer in (original, row["uploaded_by_user_id"])
                and not (reviewer == original == row["uploaded_by_user_id"]
                         and local_owner(organization, factory, reviewer))
            )
        ):
            raise BackendError(403)
    if row["is_synthetic_reference"] == bp.lab():
        raise BackendError(503)
    try:
        evidence = ModelEvidence.decode(row["metrics_jsonb"].get(EVIDENCE_FIELD))
    except ValueError:
        raise BackendError(409) from None
    if (evidence.profile == "synthetic_bakery_initial") != row["is_synthetic_reference"]:
        raise BackendError(409)
    version = evidence.entry.version
    if (
        version.scope.factory_id != factory
        or version.scope.task_id != TASK_ID
        or (
            version.contract_sha256,
            version.implementation_sha256,
            version.preparation_semantic_sha256,
            version.artifact.content_sha256,
            version.artifact.size_bytes,
        )
        != (
            row["contract_sha256"],
            row["implementation_sha256"],
            row["preparation_semantic_sha256"],
            row["content_sha256"],
            row["byte_size"],
        )
    ):
        raise BackendError(409)
    return ActivationScope(organization, factory, model_id, row["kms_key_alias"], evidence)


def replay(
    conn: Connection,
    scope: ActivationScope,
    actor: UUID,
    request: ModelActivationCommand,
) -> ModelActivation | None:
    row = (
        conn.execute(
            text("""
            SELECT t.transition_id,t.resulting_generation,t.expected_generation,t.reason,
                   t.action,t.to_model_version_id,t.requested_by_user_id,a.content_sha256
            FROM ml.model_registry_transitions t
            JOIN industrial.artifact_blobs a
              ON a.organization_id=t.organization_id
             AND a.artifact_id=t.comparison_evidence_artifact_id
            WHERE t.organization_id=:org AND t.factory_id=:factory AND t.request_id=:request
        """),
            {"org": scope.organization, "factory": scope.factory, "request": request.operation_id},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    if (
        row["action"],
        row["to_model_version_id"],
        row["requested_by_user_id"],
        row["expected_generation"],
        row["reason"],
        row["content_sha256"],
    ) != (
        "promote",
        scope.model_id,
        actor,
        request.expected_generation,
        request.reason,
        scope.evidence.sha256,
    ):
        raise BackendError(409)
    return ModelActivation(
        model_id=scope.model_id,
        transition_id=str(row["transition_id"]),
        active_generation=row["resulting_generation"],
        replayed=True,
        comparison_sha256=scope.evidence.sha256,
    )


def begin_comparison(conn: Connection, scope: ActivationScope) -> ArtifactAdmissionHandle:
    evidence = scope.evidence
    content = evidence.evaluation_bytes(evidence.evaluation)
    return ArtifactLifecycleRepository.begin_admission(
        conn,
        factory_id=scope.factory,
        content_sha256=evidence.sha256,
        byte_size=len(content),
        media_type="application/json",
        kms_key_ref=scope.kms_key,
        classification="confidential_customer",
        artifact_scope="factory",
    )


def promote(
    conn: Connection,
    scope: ActivationScope,
    artifact: ArtifactAdmissionHandle,
    request: ModelActivationCommand,
) -> ModelActivation:
    blob = ArtifactLifecycleRepository.get_artifact(
        conn, organization_id=scope.organization, artifact_id=artifact.artifact_id
    )
    if (
        blob is None
        or blob.factory_id != scope.factory
        or blob.lifecycle_state != "admitted"
        or blob.scan_status != "clean"
        or blob.content_sha256 != scope.evidence.sha256
    ):
        raise BackendError(409)
    receipt = MLRepository.promote_model_version(
        conn,
        factory_id=scope.factory,
        sector_code="food_beverage",
        process_code="bakery",
        task_id=TASK_ID,
        action="promote",
        operation_id=request.operation_id,
        expected_active_model_version_id=None,
        expected_generation=request.expected_generation,
        to_model_version_id=scope.model_id,
        comparison_evidence_artifact_id=artifact.artifact_id,
        active_mae=None,
        challenger_mae=None,
        reason=request.reason,
    )
    return ModelActivation(
        model_id=scope.model_id,
        transition_id=str(receipt.transition_id),
        active_generation=receipt.active_generation,
        replayed=receipt.replayed,
        comparison_sha256=scope.evidence.sha256,
    )
