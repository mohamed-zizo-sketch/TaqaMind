"""Durable job queue, atomic publication finalization, quotas, and tenant lifecycle."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import (
    ClaimedDurableJob,
    DurableJobRecord,
    DurableJobSubmission,
    JobCommitReceipt,
    JobFailureReceipt,
    JobFinalizationHandle,
    JobHeartbeatReceipt,
    JobRequestBindingRecord,
    TenantLifecycleRequestRecord,
    TenantResourceQuotaRecord,
)
from taqamind.core.persistence.publication_manifest import (
    MAX_LINEAGE_ROWS,
    LineageManifestEntry,
    LineagePublicationReceipt,
    LineagePublicationRow,
    _ordered_entries,
)
from taqamind.core.persistence.scientific_publication import (
    MonitoringMatchPublicationRow,
    ObservedMeasurementPublicationRow,
    ScientificManifestEntry,
    ScientificPublicationHandle,
    ordered_scientific_manifest_entries,
)
from taqamind.core.persistence.security import raise_mapped_db_error


class OperationsRepository:
    """Role-separated durable job admission, fenced worker claims, and atomic commits."""

    @staticmethod
    def submit_durable_job(
        conn: Connection,
        *,
        factory_id: UUID | None,
        job_type: str,
        idempotency_key: str,
        payload: dict[str, Any],
        training_run_id: UUID | None = None,
        model_version_id: UUID | None = None,
        dataset_revision_id: UUID | None = None,
        engineered_revision_id: UUID | None = None,
        prediction_id: UUID | None = None,
        price_id: UUID | None = None,
        tariff_id: UUID | None = None,
        opt_request_id: UUID | None = None,
        scenario_id: UUID | None = None,
        workflow_id: UUID | None = None,
        submission_batch_id: UUID | None = None,
        measurement_revision_id: UUID | None = None,
        supersedes_outcome_id: UUID | None = None,
        expected_canonical_sha256: str | None = None,
        deadline_seconds: int = 3600,
        priority: int = 100,
    ) -> DurableJobSubmission:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT job_id, status, replayed, canonical_request_sha256
                        FROM operations.submit_durable_job(
                            CAST(:fid AS uuid),
                            CAST(:jtype AS text),
                            CAST(:idem AS text),
                            CAST(:payload AS jsonb),
                            CAST(:trid AS uuid),
                            CAST(:mvid AS uuid),
                            CAST(:drid AS uuid),
                            CAST(:erid AS uuid),
                            CAST(:pid AS uuid),
                            CAST(:price_id AS uuid),
                            CAST(:tariff_id AS uuid),
                            CAST(:orq_id AS uuid),
                            CAST(:scen_id AS uuid),
                            CAST(:wf_id AS uuid),
                            CAST(:sb_id AS uuid),
                            CAST(:mr_id AS uuid),
                            CAST(:sup_id AS uuid),
                            CAST(:exp_sha AS text),
                            CAST(:dsec AS integer),
                            CAST(:prio AS smallint)
                        )
                        """
                    ),
                    {
                        "fid": factory_id,
                        "jtype": job_type,
                        "idem": idempotency_key,
                        "payload": json.dumps(payload, sort_keys=True),
                        "trid": training_run_id,
                        "mvid": model_version_id,
                        "drid": dataset_revision_id,
                        "erid": engineered_revision_id,
                        "pid": prediction_id,
                        "price_id": price_id,
                        "tariff_id": tariff_id,
                        "orq_id": opt_request_id,
                        "scen_id": scenario_id,
                        "wf_id": workflow_id,
                        "sb_id": submission_batch_id,
                        "mr_id": measurement_revision_id,
                        "sup_id": supersedes_outcome_id,
                        "exp_sha": expected_canonical_sha256,
                        "dsec": deadline_seconds,
                        "prio": priority,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "submit_durable_job")
        return DurableJobSubmission.model_validate(dict(row))

    @staticmethod
    def claim_next_durable_job(
        conn: Connection,
        *,
        worker_id: str,
        lease_seconds: int = 120,
    ) -> ClaimedDurableJob | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT job_id, organization_id, factory_id, requested_by_user_id,
                               job_type, payload_jsonb, fencing_token, attempt_count,
                               lease_expires_at
                        FROM operations.claim_next_durable_job(
                            CAST(:wid AS text),
                            CAST(:lsec AS integer)
                        )
                        """
                    ),
                    {"wid": worker_id, "lsec": lease_seconds},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "claim_next_durable_job")
        return None if row is None else ClaimedDurableJob.model_validate(dict(row))

    @staticmethod
    def get_job_request_binding(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
    ) -> JobRequestBindingRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT organization_id, factory_id, job_id, job_type, request_kind,
                               requested_by_user_id, sector_code, process_code, task_id,
                               training_run_id, dataset_revision_id, engineered_revision_id,
                               model_version_id, prediction_id, price_id, tariff_id,
                               opt_request_id, scenario_id, operation_type, workflow_id,
                               submission_batch_id, measurement_revision_id,
                               supersedes_outcome_id, expected_result_kinds,
                               payload_sha256, canonical_request_sha256, created_at
                        FROM operations.get_job_request_binding(
                            CAST(:jid AS bigint),
                            CAST(:fence AS bigint),
                            CAST(:wid AS text)
                        )
                        """
                    ),
                    {"jid": job_id, "fence": fencing_token, "wid": worker_id},
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_job_request_binding")
        return JobRequestBindingRecord.model_validate(dict(row))

    @staticmethod
    def heartbeat_durable_job(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        extend_seconds: int = 120,
    ) -> JobHeartbeatReceipt:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT extended, cancel_requested
                        FROM operations.heartbeat_durable_job(
                            CAST(:jid AS bigint),
                            CAST(:fence AS bigint),
                            CAST(:wid AS text),
                            CAST(:esec AS integer)
                        )
                        """
                    ),
                    {
                        "jid": job_id,
                        "fence": fencing_token,
                        "wid": worker_id,
                        "esec": extend_seconds,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "heartbeat_durable_job")
        return JobHeartbeatReceipt.model_validate(dict(row))

    @staticmethod
    def request_cancel_durable_job(conn: Connection, *, job_id: int) -> str:
        try:
            status = conn.execute(
                text("SELECT operations.request_cancel_durable_job(CAST(:jid AS bigint))"),
                {"jid": job_id},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "request_cancel_durable_job")
        return str(status)

    @staticmethod
    def publish_lineage_manifest_v1(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        revision_id: UUID,
        upload_id: UUID,
        storage_generation: int,
        canonical_request_sha256: str,
        expected: Sequence[LineageManifestEntry],
        rows: Sequence[LineagePublicationRow] = (),
    ) -> LineagePublicationReceipt:
        """Publish a complete bounded lineage batch in one authoritative RPC.

        Use the same manifest and an empty batch to reconcile a lost commit response.
        The caller owns the transaction and only returns the receipt after commit.
        """
        if len(rows) > MAX_LINEAGE_ROWS:
            raise ValueError("Unsupported V1 lineage batch size.")
        entries = _ordered_entries(expected)
        try:
            row = (
                conn.execute(
                    text(
                        """
                    SELECT finalization_state, manifest_sha256, published_set_sha256, row_count
                    FROM industrial.publish_lineage_manifest_v1(
                        :job, :fence, :wid, :rev, :upload, :generation, :request_hash,
                        CAST(:expected AS jsonb), CAST(:batch AS jsonb)
                    )
                    """
                    ),
                    {
                        "job": job_id,
                        "fence": fencing_token,
                        "wid": worker_id,
                        "rev": revision_id,
                        "upload": upload_id,
                        "generation": storage_generation,
                        "request_hash": canonical_request_sha256,
                        "expected": json.dumps([entry.model_dump() for entry in entries]),
                        "batch": json.dumps([item.model_dump() for item in rows]),
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_lineage_manifest_v1")
        return LineagePublicationReceipt.model_validate(dict(row))

    @staticmethod
    def begin_scientific_publication_v2(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        canonical_request_sha256: str,
        expected: Sequence[ScientificManifestEntry],
    ) -> ScientificPublicationHandle:
        """Admit exact expected results, or reconcile an already committed attempt."""
        entries = ordered_scientific_manifest_entries(expected)
        try:
            row = (
                conn.execute(
                    text("""
                    SELECT * FROM operations.begin_scientific_publication_v2(
                        :org, :factory, :job, :fence, :worker, :request_hash,
                        CAST(:expected AS jsonb)
                    )
                """),
                    {
                        "org": organization_id,
                        "factory": factory_id,
                        "job": job_id,
                        "fence": fencing_token,
                        "worker": worker_id,
                        "request_hash": canonical_request_sha256,
                        "expected": json.dumps([entry.model_dump() for entry in entries]),
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "begin_scientific_publication_v2")
        return ScientificPublicationHandle.model_validate(dict(row))

    @staticmethod
    def reconcile_scientific_publication_v2(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        canonical_request_sha256: str,
        manifest_sha256: str,
    ) -> ScientificPublicationHandle:
        """Read an exact committed receipt in a read-only READ COMMITTED transaction."""
        try:
            row = (
                conn.execute(
                    text("""
                        SELECT * FROM operations.reconcile_scientific_publication_v2(
                            :org, :factory, :job, :fence, :worker, :request_hash, :manifest_hash
                        )
                    """),
                    {
                        "org": organization_id,
                        "factory": factory_id,
                        "job": job_id,
                        "fence": fencing_token,
                        "worker": worker_id,
                        "request_hash": canonical_request_sha256,
                        "manifest_hash": manifest_sha256,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "reconcile_scientific_publication_v2")
        return ScientificPublicationHandle.model_validate(dict(row))

    @staticmethod
    def publish_lineage_batch_v2(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        revision_id: UUID,
        upload_id: UUID,
        storage_generation: int,
        rows: Sequence[LineagePublicationRow],
    ) -> int:
        """Write one bounded slice of the admitted V2 lineage set without committing."""
        if not 1 <= len(rows) <= 512:
            raise ValueError("A lineage transport batch requires 1 to 512 rows.")
        try:
            return conn.execute(
                text("""
                    SELECT industrial.publish_lineage_batch_v2(
                        :job, :fence, :worker, :revision, :upload, :generation, CAST(:rows AS jsonb)
                    )
                """),
                {
                    "job": job_id,
                    "fence": fencing_token,
                    "worker": worker_id,
                    "revision": revision_id,
                    "upload": upload_id,
                    "generation": storage_generation,
                    "rows": json.dumps([row.model_dump() for row in rows]),
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_lineage_batch_v2")

    @staticmethod
    def publish_observed_batch_v2(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        submission_batch_id: UUID,
        revision_id: UUID,
        rows: Sequence[ObservedMeasurementPublicationRow],
    ) -> int:
        """Write one bounded observation slice under an open V2 publication."""
        if not 1 <= len(rows) <= 512:
            raise ValueError("An observation transport batch requires 1 to 512 rows.")
        try:
            return conn.execute(
                text("""
                    SELECT industrial.publish_observed_batch_v2(
                        :job, :fence, :worker, :submission, :revision, CAST(:rows AS jsonb)
                    )
                """),
                {
                    "job": job_id,
                    "fence": fencing_token,
                    "worker": worker_id,
                    "submission": submission_batch_id,
                    "revision": revision_id,
                    "rows": json.dumps([row.model_dump(mode="json") for row in rows]),
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_observed_batch_v2")

    @staticmethod
    def publish_monitoring_batch_v2(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        prediction_id: UUID,
        rows: Sequence[MonitoringMatchPublicationRow],
    ) -> int:
        """Write one bounded monitoring slice under an open V2 publication."""
        if not 1 <= len(rows) <= 512:
            raise ValueError("A monitoring transport batch requires 1 to 512 rows.")
        try:
            return conn.execute(
                text("""
                    SELECT analytics.publish_monitoring_batch_v2(
                        :job, :fence, :worker, :prediction, CAST(:rows AS jsonb)
                    )
                """),
                {
                    "job": job_id,
                    "fence": fencing_token,
                    "worker": worker_id,
                    "prediction": prediction_id,
                    "rows": json.dumps([row.model_dump(mode="json") for row in rows]),
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_monitoring_batch_v2")

    @staticmethod
    def begin_job_finalization(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        result_manifest_sha256: str,
    ) -> JobFinalizationHandle:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT finalization_state, organization_id, factory_id,
                               expected_result_kinds
                        FROM operations.begin_job_finalization(
                            CAST(:jid AS bigint),
                            CAST(:fence AS bigint),
                            CAST(:wid AS text),
                            CAST(:msha AS text)
                        )
                        """
                    ),
                    {
                        "jid": job_id,
                        "fence": fencing_token,
                        "wid": worker_id,
                        "msha": result_manifest_sha256,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "begin_job_finalization")
        return JobFinalizationHandle.model_validate(dict(row))

    @staticmethod
    def commit_job_finalization(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
    ) -> JobCommitReceipt:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT job_status, published_set_sha256
                        FROM operations.commit_job_finalization(
                            CAST(:jid AS bigint),
                            CAST(:fence AS bigint),
                            CAST(:wid AS text)
                        )
                        """
                    ),
                    {"jid": job_id, "fence": fencing_token, "wid": worker_id},
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "commit_job_finalization")
        return JobCommitReceipt.model_validate(dict(row))

    @staticmethod
    def fail_durable_job(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        retryable: bool,
        error_class: str,
        error_summary: str,
    ) -> JobFailureReceipt:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT new_status, rejected_stale
                        FROM operations.fail_durable_job(
                            CAST(:jid AS bigint),
                            CAST(:fence AS bigint),
                            CAST(:wid AS text),
                            CAST(:retryable AS boolean),
                            CAST(:err_cls AS text),
                            CAST(:err_sum AS text)
                        )
                        """
                    ),
                    {
                        "jid": job_id,
                        "fence": fencing_token,
                        "wid": worker_id,
                        "retryable": retryable,
                        "err_cls": error_class,
                        "err_sum": error_summary,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "fail_durable_job")
        return JobFailureReceipt.model_validate(dict(row))

    @staticmethod
    def reclaim_expired_durable_jobs(conn: Connection, *, max_batch: int = 100) -> int:
        try:
            count = conn.execute(
                text("SELECT operations.reclaim_expired_durable_jobs(CAST(:lim AS integer))"),
                {"lim": max_batch},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "reclaim_expired_durable_jobs")
        return int(count)

    @staticmethod
    def get_durable_job(
        conn: Connection, *, organization_id: UUID, job_id: int
    ) -> DurableJobRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT job_id, organization_id, factory_id, job_type, subject_id,
                               requested_by_user_id, status, priority, idempotency_key,
                               payload_sha256, fencing_token, attempt_count, max_attempts,
                               deadline_at, cancel_requested_at, result_digest_sha256,
                               result_artifact_id, lease_expires_at, locked_by_worker_id,
                               completed_at, created_at, updated_at
                        FROM operations.durable_jobs
                        WHERE organization_id = :oid AND job_id = :jid
                        """
                    ),
                    {"oid": organization_id, "jid": job_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_durable_job")
        return None if row is None else DurableJobRecord.model_validate(dict(row))

    @staticmethod
    def get_tenant_resource_quota(
        conn: Connection, *, organization_id: UUID
    ) -> TenantResourceQuotaRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT organization_id, max_concurrent_jobs, active_leased_jobs,
                               max_concurrent_ml_jobs, max_concurrent_or_jobs,
                               max_upload_bytes, max_storage_bytes, api_rpm_limit, updated_at
                        FROM operations.tenant_resource_quotas
                        WHERE organization_id = :oid
                        """
                    ),
                    {"oid": organization_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_tenant_resource_quota")
        return None if row is None else TenantResourceQuotaRecord.model_validate(dict(row))

    @staticmethod
    def submit_tenant_lifecycle_request(
        conn: Connection,
        *,
        request_type: str,
        target_user_id: UUID | None = None,
        export_artifact_id: UUID | None = None,
    ) -> UUID:
        try:
            req_id = conn.execute(
                text(
                    """
                    SELECT operations.submit_tenant_lifecycle_request(
                        CAST(:rtype AS text),
                        CAST(:tuid AS uuid),
                        CAST(:eaid AS uuid)
                    )
                    """
                ),
                {
                    "rtype": request_type,
                    "tuid": target_user_id,
                    "eaid": export_artifact_id,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "submit_tenant_lifecycle_request")
        return req_id

    @staticmethod
    def approve_tenant_lifecycle_request(
        conn: Connection,
        *,
        lifecycle_request_id: UUID,
        approve: bool,
    ) -> str:
        try:
            status = conn.execute(
                text(
                    """
                    SELECT operations.approve_tenant_lifecycle_request(
                        CAST(:lrid AS uuid),
                        CAST(:approve AS boolean)
                    )
                    """
                ),
                {"lrid": lifecycle_request_id, "approve": approve},
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "approve_tenant_lifecycle_request")
        return str(status)

    @staticmethod
    def list_tenant_lifecycle_requests(
        conn: Connection, *, organization_id: UUID, limit: int = 50
    ) -> list[TenantLifecycleRequestRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT lifecycle_request_id, organization_id, request_type,
                               target_user_id, status, requested_by_user_id,
                               approved_by_user_id, export_artifact_id,
                               retention_deadline_at, created_at, completed_at
                        FROM operations.tenant_lifecycle_requests
                        WHERE organization_id = :oid
                        ORDER BY created_at DESC, lifecycle_request_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_tenant_lifecycle_requests")
        return [TenantLifecycleRequestRecord.model_validate(dict(r)) for r in rows]
