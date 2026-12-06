"""Integrated CEI workflow reservations, orchestration intake, and issuance evidence."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import (
    IntegratedDecisionEvidenceRecord,
    IntegratedWorkflowRecord,
    WorkflowIdempotencyReservationRecord,
)
from taqamind.core.persistence.security import raise_mapped_db_error


class IntegrationRepository:
    """Role-separated persistence for integrated CEI workflows and issuance evidence."""

    @staticmethod
    def reserve_idempotency(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        workflow_kind: str,
        scope_fingerprint_sha256: str,
        idempotency_key: str,
        request_sha256: str,
        lease_expires_at: datetime,
        reservation_state: str = "reserved",
    ) -> WorkflowIdempotencyReservationRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO integration.workflow_idempotency_reservations (
                            organization_id, factory_id, workflow_kind,
                            scope_fingerprint_sha256, idempotency_key,
                            request_sha256, reservation_state, lease_expires_at
                        ) VALUES (
                            :oid, :fid, :wkind, :sfp, :idem, :rsha, :rstate, :lexp
                        )
                        RETURNING reservation_id, organization_id, factory_id,
                                  workflow_kind, scope_fingerprint_sha256,
                                  idempotency_key, request_sha256, workflow_id,
                                  reservation_state, lease_expires_at, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "wkind": workflow_kind,
                        "sfp": scope_fingerprint_sha256,
                        "idem": idempotency_key,
                        "rsha": request_sha256,
                        "rstate": reservation_state,
                        "lexp": lease_expires_at,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "reserve_idempotency")
        return WorkflowIdempotencyReservationRecord.model_validate(dict(row))

    @staticmethod
    def create_integrated_workflow(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        workflow_kind: str,
        request_id: UUID,
        requested_by_user_id: UUID,
        status: str = "pending",
        is_replayed: bool = False,
    ) -> IntegratedWorkflowRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO integration.integrated_workflows (
                            organization_id, factory_id, sector_code, process_code,
                            workflow_kind, request_id, status, is_replayed,
                            requested_by_user_id
                        ) VALUES (
                            :oid, :fid, :sec, :proc, :wkind, :req_id,
                            :status, :replayed, :uid
                        )
                        RETURNING workflow_id, organization_id, factory_id, sector_code,
                                  process_code, workflow_kind, request_id, status,
                                  prediction_id, indicative_outcome_id, observed_outcome_id,
                                  opt_result_id, is_replayed, requested_by_user_id,
                                  created_at, completed_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "wkind": workflow_kind,
                        "req_id": request_id,
                        "status": status,
                        "replayed": is_replayed,
                        "uid": requested_by_user_id,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_integrated_workflow")
        return IntegratedWorkflowRecord.model_validate(dict(row))

    @staticmethod
    def get_integrated_workflow(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, workflow_id: UUID
    ) -> IntegratedWorkflowRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT workflow_id, organization_id, factory_id, sector_code,
                               process_code, workflow_kind, request_id, status,
                               prediction_id, indicative_outcome_id, observed_outcome_id,
                               opt_result_id, is_replayed, requested_by_user_id,
                               created_at, completed_at
                        FROM integration.integrated_workflows
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND workflow_id = :wf_id
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "wf_id": workflow_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_integrated_workflow")
        return None if row is None else IntegratedWorkflowRecord.model_validate(dict(row))

    @staticmethod
    def list_integrated_workflows(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, limit: int = 50
    ) -> list[IntegratedWorkflowRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT workflow_id, organization_id, factory_id, sector_code,
                               process_code, workflow_kind, request_id, status,
                               prediction_id, indicative_outcome_id, observed_outcome_id,
                               opt_result_id, is_replayed, requested_by_user_id,
                               created_at, completed_at
                        FROM integration.integrated_workflows
                        WHERE organization_id = :oid AND factory_id = :fid
                        ORDER BY created_at DESC, workflow_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_integrated_workflows")
        return [IntegratedWorkflowRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def publish_integrated_decision_evidence(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        workflow_id: UUID,
        dependency_binding_sha256: str,
        projection_sha256: str,
        economics_sha256: str,
        evidence_sha256: str,
        issuance_receipt_sha256: str,
        canonical_evidence_artifact_id: UUID,
    ) -> UUID:
        try:
            evid_id = conn.execute(
                text(
                    """
                    SELECT integration.publish_integrated_decision_evidence(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:wf_id AS uuid),
                        CAST(:dsha AS text),
                        CAST(:psha AS text),
                        CAST(:ecsha AS text),
                        CAST(:evsha AS text),
                        CAST(:isha AS text),
                        CAST(:art_id AS uuid)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "wf_id": workflow_id,
                    "dsha": dependency_binding_sha256,
                    "psha": projection_sha256,
                    "ecsha": economics_sha256,
                    "evsha": evidence_sha256,
                    "isha": issuance_receipt_sha256,
                    "art_id": canonical_evidence_artifact_id,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_integrated_decision_evidence")
        return evid_id

    @staticmethod
    def get_integrated_decision_evidence(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, workflow_id: UUID
    ) -> IntegratedDecisionEvidenceRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT evidence_id, organization_id, factory_id, workflow_id,
                               dependency_binding_sha256, projection_sha256,
                               economics_sha256, evidence_sha256, issuance_receipt_sha256,
                               canonical_evidence_artifact_id, non_execution_attestation,
                               source_job_id, published_by_worker_id,
                               published_fencing_token, created_at AS issued_at
                        FROM integration.integrated_decision_evidence
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND workflow_id = :wf_id
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "wf_id": workflow_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_integrated_decision_evidence")
        return None if row is None else IntegratedDecisionEvidenceRecord.model_validate(dict(row))
