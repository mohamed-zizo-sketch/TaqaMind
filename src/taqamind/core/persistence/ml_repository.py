"""ML dataset splits, training runs, CAS model registry, and prediction persistence."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.models import (
    ActiveModelPointerRecord,
    ModelRegistryTransitionReceipt,
    ModelVersionRecord,
    PredictionExecutionRecord,
    PredictionRowDriftRecord,
    PreprocessingSplitRecord,
    TrainingRunRecord,
)
from taqamind.core.persistence.security import raise_mapped_db_error


class MLRepository:
    """Role-separated persistence for ML splits, training, promotion, and inference."""

    @staticmethod
    def create_preprocessing_split(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        dataset_revision_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
        split_strategy: str,
        preparation_semantic_sha256: str,
        split_manifest_artifact_id: UUID,
        train_row_count: int,
        val_row_count: int,
        test_row_count: int,
        leakage_checked: bool = True,
    ) -> PreprocessingSplitRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO ml.preprocessing_and_split_records (
                            organization_id, factory_id, dataset_revision_id,
                            sector_code, process_code, task_id, split_strategy,
                            preparation_semantic_sha256, split_manifest_artifact_id,
                            train_row_count, val_row_count, test_row_count, leakage_checked
                        ) VALUES (
                            :oid, :fid, :drid, :sec, :proc, :tid, :strat,
                            :psha, :art_id, :tr_cnt, :va_cnt, :te_cnt, :leak
                        )
                        RETURNING split_id, organization_id, factory_id, dataset_revision_id,
                                  sector_code, process_code, task_id, split_strategy,
                                  preparation_semantic_sha256, split_manifest_artifact_id,
                                  train_row_count, val_row_count, test_row_count,
                                  leakage_checked, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "drid": dataset_revision_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                        "strat": split_strategy,
                        "psha": preparation_semantic_sha256,
                        "art_id": split_manifest_artifact_id,
                        "tr_cnt": train_row_count,
                        "va_cnt": val_row_count,
                        "te_cnt": test_row_count,
                        "leak": leakage_checked,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_preprocessing_split")
        return PreprocessingSplitRecord.model_validate(dict(row))

    @staticmethod
    def create_training_run(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
        dataset_revision_id: UUID,
        split_id: UUID,
        requested_by_user_id: UUID,
        candidate_config: dict[str, Any],
        status: str = "queued",
    ) -> TrainingRunRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO ml.training_runs (
                            organization_id, factory_id, sector_code, process_code,
                            task_id, dataset_revision_id, split_id,
                            requested_by_user_id, status, candidate_config_jsonb
                        ) VALUES (
                            :oid, :fid, :sec, :proc, :tid, :drid, :sid,
                            :uid, :status, CAST(:cfg AS jsonb)
                        )
                        RETURNING training_run_id, organization_id, factory_id, sector_code,
                                  process_code, task_id, dataset_revision_id, split_id,
                                  requested_by_user_id, status, candidate_config_jsonb,
                                  started_at, finished_at, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                        "drid": dataset_revision_id,
                        "sid": split_id,
                        "uid": requested_by_user_id,
                        "status": status,
                        "cfg": json.dumps(candidate_config, sort_keys=True),
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_training_run")
        return TrainingRunRecord.model_validate(dict(row))

    @staticmethod
    def get_training_run(
        conn: Connection, *, organization_id: UUID, factory_id: UUID, training_run_id: UUID
    ) -> TrainingRunRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT training_run_id, organization_id, factory_id, sector_code,
                               process_code, task_id, dataset_revision_id, split_id,
                               requested_by_user_id, status, candidate_config_jsonb,
                               started_at, finished_at, created_at
                        FROM ml.training_runs
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND training_run_id = :trid
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "trid": training_run_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_training_run")
        return None if row is None else TrainingRunRecord.model_validate(dict(row))

    @staticmethod
    def publish_model_version(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        training_run_id: UUID,
        model_artifact_id: UUID,
        contract_sha256: str,
        implementation_sha256: str,
        preparation_semantic_sha256: str,
        primary_metric_name: str,
        primary_metric_value: Decimal,
        metrics: dict[str, Any],
        previous_model_version_id: UUID | None = None,
    ) -> tuple[UUID, int]:
        if not isinstance(primary_metric_value, Decimal) or not primary_metric_value.is_finite():
            raise ValueError("primary_metric_value must be a finite Decimal.")
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT model_version_id, version_number
                        FROM ml.publish_model_version(
                            CAST(:jid AS bigint),
                            CAST(:fence AS bigint),
                            CAST(:wid AS text),
                            CAST(:trid AS uuid),
                            CAST(:maid AS uuid),
                            CAST(:csha AS text),
                            CAST(:isha AS text),
                            CAST(:psha AS text),
                            CAST(:mname AS text),
                            CAST(:mval AS numeric),
                            CAST(:mjson AS jsonb),
                            CAST(:prev_mvid AS uuid)
                        )
                        """
                    ),
                    {
                        "jid": job_id,
                        "fence": fencing_token,
                        "wid": worker_id,
                        "trid": training_run_id,
                        "maid": model_artifact_id,
                        "csha": contract_sha256,
                        "isha": implementation_sha256,
                        "psha": preparation_semantic_sha256,
                        "mname": primary_metric_name,
                        "mval": primary_metric_value,
                        "mjson": json.dumps(metrics, sort_keys=True),
                        "prev_mvid": previous_model_version_id,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_model_version")
        return row["model_version_id"], int(row["version_number"])

    @staticmethod
    def list_model_versions(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
        limit: int = 50,
    ) -> list[ModelVersionRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT model_version_id, organization_id, factory_id, sector_code,
                               process_code, task_id, version_number, training_run_id,
                               training_dataset_revision_id, split_id, model_artifact_id,
                               contract_sha256, implementation_sha256,
                               preparation_semantic_sha256, status, primary_metric_name,
                               primary_metric_value, metrics_jsonb,
                               previous_model_version_id, source_job_id,
                               published_by_worker_id, published_fencing_token, created_at
                        FROM ml.model_versions
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND sector_code = :sec
                          AND process_code = :proc
                          AND task_id = :tid
                        ORDER BY version_number DESC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                        "lim": lim,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_model_versions")
        return [ModelVersionRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def get_active_model_pointer(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
    ) -> ActiveModelPointerRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT organization_id, factory_id, sector_code, process_code,
                               task_id, active_model_version_id, active_generation,
                               last_transition_id, promoted_by_user_id, promoted_at
                        FROM ml.active_model_pointers
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND sector_code = :sec
                          AND process_code = :proc
                          AND task_id = :tid
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                    },
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_active_model_pointer")
        return None if row is None else ActiveModelPointerRecord.model_validate(dict(row))

    @staticmethod
    def promote_model_version(
        conn: Connection,
        *,
        factory_id: UUID,
        action: str,
        operation_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
        expected_active_model_version_id: UUID | None,
        expected_generation: int | None,
        to_model_version_id: UUID,
        comparison_evidence_artifact_id: UUID | None,
        active_mae: Decimal | None,
        challenger_mae: Decimal | None,
        reason: str,
    ) -> ModelRegistryTransitionReceipt:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT transition_id, active_generation, replayed
                        FROM ml.promote_model_version(
                            CAST(:fid AS uuid),
                            CAST(:act AS text),
                            CAST(:opid AS uuid),
                            CAST(:sec AS text),
                            CAST(:proc AS text),
                            CAST(:tid AS text),
                            CAST(:exp_mvid AS uuid),
                            CAST(:exp_gen AS bigint),
                            CAST(:to_mvid AS uuid),
                            CAST(:evid_aid AS uuid),
                            CAST(:amae AS numeric),
                            CAST(:cmae AS numeric),
                            CAST(:reason AS text)
                        )
                        """
                    ),
                    {
                        "fid": factory_id,
                        "act": action,
                        "opid": operation_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                        "exp_mvid": expected_active_model_version_id,
                        "exp_gen": expected_generation,
                        "to_mvid": to_model_version_id,
                        "evid_aid": comparison_evidence_artifact_id,
                        "amae": active_mae,
                        "cmae": challenger_mae,
                        "reason": reason,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "promote_model_version")
        return ModelRegistryTransitionReceipt.model_validate(dict(row))

    @staticmethod
    def publish_prediction_execution(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        model_version_id: UUID,
        request_revision_id: UUID,
        engineered_revision_id: UUID,
        receipt_sha256: str,
        payload_sha256: str,
        canonical_payload_artifact_id: UUID,
        is_synthetic_reference: bool,
        rows: list[dict[str, Any]],
    ) -> UUID:
        try:
            pred_id = conn.execute(
                text(
                    """
                    SELECT ml.publish_prediction_execution(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:mvid AS uuid),
                        CAST(:rrid AS uuid),
                        CAST(:erid AS uuid),
                        CAST(:rsha AS text),
                        CAST(:psha AS text),
                        CAST(:cp_aid AS uuid),
                        CAST(:synth AS boolean),
                        CAST(:rows_json AS jsonb)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "mvid": model_version_id,
                    "rrid": request_revision_id,
                    "erid": engineered_revision_id,
                    "rsha": receipt_sha256,
                    "psha": payload_sha256,
                    "cp_aid": canonical_payload_artifact_id,
                    "synth": is_synthetic_reference,
                    "rows_json": json.dumps(rows, sort_keys=True),
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_prediction_execution")
        return pred_id

    @staticmethod
    def list_prediction_executions(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        limit: int = 50,
    ) -> list[PredictionExecutionRecord]:
        lim = max(1, min(int(limit), 500))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT prediction_id, organization_id, factory_id, sector_code,
                               process_code, task_id, model_version_id, request_revision_id,
                               engineered_revision_id, issuer_id, receipt_sha256,
                               payload_sha256, canonical_payload_artifact_id,
                               is_synthetic_reference, row_count, source_job_id,
                               published_by_worker_id, published_fencing_token, issued_at
                        FROM ml.prediction_executions
                        WHERE organization_id = :oid AND factory_id = :fid
                        ORDER BY issued_at DESC, prediction_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_prediction_executions")
        return [PredictionExecutionRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def list_prediction_rows(
        conn: Connection,
        *,
        organization_id: UUID,
        prediction_id: UUID,
        limit: int = 500,
    ) -> list[PredictionRowDriftRecord]:
        lim = max(1, min(int(limit), 5000))
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT prediction_row_id, organization_id, prediction_id,
                               observation_id, row_position, predicted_value,
                               prediction_status, drift_score, created_at
                        FROM ml.prediction_rows_and_drift
                        WHERE organization_id = :oid AND prediction_id = :pid
                        ORDER BY row_position ASC, prediction_row_id ASC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "pid": prediction_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_prediction_rows")
        return [PredictionRowDriftRecord.model_validate(dict(r)) for r in rows]
