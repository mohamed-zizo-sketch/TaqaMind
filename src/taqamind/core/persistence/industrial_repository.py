"""Industrial dataset, artifact lifecycle, and isolated local storage persistence."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence.exceptions import PersistenceError
from taqamind.core.persistence.models import (
    ArtifactAdmissionHandle,
    ArtifactBlobRecord,
    ArtifactDeletionLease,
    DatasetRecord,
    DatasetRevisionRecord,
    MappingApprovalRecord,
    ObservedMeasurementRecord,
    RecordLineageEventRecord,
    SubmittedObservationBatchRecord,
    UploadRecord,
    ValidationReadinessRecord,
)
from taqamind.core.persistence.security import raise_mapped_db_error


def _clamp_limit(limit: int) -> int:
    if limit <= 0 or limit > 100:
        raise ValueError("Pagination limit must be between 1 and 100.")
    return limit


@dataclass(frozen=True, slots=True)
class LocalScanResult:
    verified_sha256: str
    verified_byte_size: int
    scan_status: str
    scanner_attestation_sha256: str


def _ensure_non_production_local_store() -> None:
    for env_var in ("TAQAMIND_ENV", "ENVIRONMENT", "APP_ENV", "ENV"):
        val = (os.environ.get(env_var) or "").strip().lower()
        if val in {"prod", "production"}:
            raise PersistenceError(
                "LocalIsolatedArtifactStore and synthetic scanner cannot run in production."
            )


class LocalIsolatedArtifactStore:
    """Path-traversal-safe isolated local blob adapter for non-cloud verification."""

    def __init__(self, root_dir: str | Path) -> None:
        _ensure_non_production_local_store()
        self._root = Path(root_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    @property
    def root_dir(self) -> Path:
        return self._root

    def resolve_generation_path(
        self, *, storage_bucket: str, storage_key: str, storage_generation: int
    ) -> Path:
        if (
            not storage_bucket
            or "/" in storage_bucket
            or "\\" in storage_bucket
            or storage_key.startswith("/")
            or storage_generation < 1
        ):
            raise ValueError("Invalid bucket or storage generation.")
        parts = [p for p in storage_key.split("/") if p]
        if not parts or any(p in {".", ".."} or "\\" in p for p in parts):
            raise ValueError("Unsafe artifact storage key.")
        candidate = (
            self._root / storage_bucket / Path(*parts) / f"gen-{storage_generation}.blob"
        ).resolve()
        if not candidate.is_relative_to(self._root):
            raise ValueError("Resolved artifact path escapes isolated root.")
        return candidate

    def write_staged_blob(
        self,
        *,
        storage_bucket: str,
        storage_key: str,
        storage_generation: int,
        content: bytes,
    ) -> Path:
        _ensure_non_production_local_store()
        target = self.resolve_generation_path(
            storage_bucket=storage_bucket,
            storage_key=storage_key,
            storage_generation=storage_generation,
        )
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with target.open("xb") as handle:
                handle.write(content)
        except FileExistsError:
            raise PersistenceError(
                "Refused overwrite of existing immutable artifact generation blob."
            ) from None
        return target

    def verify_and_scan_blob(
        self,
        *,
        storage_bucket: str,
        storage_key: str,
        storage_generation: int,
        scanner_secret_salt: str = "taqamind-local-scanner-v1",
        quarantine_if_contains: bytes | None = None,
    ) -> LocalScanResult:
        _ensure_non_production_local_store()
        target = self.resolve_generation_path(
            storage_bucket=storage_bucket,
            storage_key=storage_key,
            storage_generation=storage_generation,
        )
        if not target.is_file():
            raise FileNotFoundError("Staged blob does not exist in isolated local store.")
        raw = target.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        size = len(raw)
        status = (
            "quarantined"
            if quarantine_if_contains is not None and quarantine_if_contains in raw
            else "clean"
        )
        attestation = hashlib.sha256(
            f"{scanner_secret_salt}|{storage_bucket}/{storage_key}@{storage_generation}|{digest}|{size}|{status}".encode()
        ).hexdigest()
        return LocalScanResult(
            verified_sha256=digest,
            verified_byte_size=size,
            scan_status=status,
            scanner_attestation_sha256=attestation,
        )

    def delete_blob_generation(
        self, *, storage_bucket: str, storage_key: str, storage_generation: int
    ) -> bool:
        target = self.resolve_generation_path(
            storage_bucket=storage_bucket,
            storage_key=storage_key,
            storage_generation=storage_generation,
        )
        if target.is_file():
            target.unlink()
            return True
        return False


class IndustrialDataRepository:
    """Tenant/factory-scoped industrial upload, dataset, revision, approval, and readiness repo."""

    @staticmethod
    def record_upload(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        artifact_id: UUID,
        uploaded_by_user_id: UUID,
        sanitized_filename: str,
        ingestion_status: str = "staged",
    ) -> UploadRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO industrial.upload_records (
                            organization_id, factory_id, sector_code, process_code,
                            artifact_id, uploaded_by_user_id, sanitized_filename, ingestion_status
                        ) VALUES (:oid, :fid, :sec, :proc, :aid, :uid, :fname, :status)
                        RETURNING upload_id, organization_id, factory_id, sector_code,
                                  process_code, artifact_id, uploaded_by_user_id,
                                  sanitized_filename, ingestion_status, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "aid": artifact_id,
                        "uid": uploaded_by_user_id,
                        "fname": sanitized_filename,
                        "status": ingestion_status,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "record_upload")
        return UploadRecord.model_validate(dict(row))

    @staticmethod
    def create_dataset(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        task_id: str,
        purpose: str,
        display_name: str,
    ) -> DatasetRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO industrial.datasets (
                            organization_id, factory_id, sector_code, process_code,
                            task_id, purpose, display_name
                        ) VALUES (:oid, :fid, :sec, :proc, :tid, :purpose, :name)
                        RETURNING dataset_id, organization_id, factory_id, sector_code,
                                  process_code, task_id, purpose, display_name, status, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "tid": task_id,
                        "purpose": purpose,
                        "name": display_name.strip(),
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "create_dataset")
        return DatasetRecord.model_validate(dict(row))

    @staticmethod
    def list_datasets(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        task_id: str | None = None,
        after_created_at: datetime | None = None,
        after_dataset_id: UUID | None = None,
        limit: int = 50,
    ) -> list[DatasetRecord]:
        page_limit = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT dataset_id, organization_id, factory_id, sector_code,
                               process_code, task_id, purpose, display_name, status, created_at
                        FROM industrial.datasets
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND (CAST(:tid AS text) IS NULL OR task_id = CAST(:tid AS text))
                          AND (
                              CAST(:cur_ts AS timestamptz) IS NULL
                              OR (created_at, dataset_id) < (
                                  CAST(:cur_ts AS timestamptz),
                                  CAST(:cur_id AS uuid)
                              )
                          )
                        ORDER BY created_at DESC, dataset_id DESC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "tid": task_id,
                        "cur_ts": after_created_at,
                        "cur_id": after_dataset_id,
                        "lim": page_limit,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_datasets")
        return [DatasetRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def register_dataset_revision(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        dataset_id: UUID,
        revision_number: int,
        upload_id: UUID,
        artifact_id: UUID,
        row_count: int,
        canonical_content_sha256: str,
        contract_sha256: str,
        schema_fingerprint_sha256: str,
        feature_identities: list[str],
        parent_revision_id: UUID | None = None,
        is_synthetic_reference: bool = False,
        status: str = "registered",
    ) -> DatasetRevisionRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO industrial.dataset_revisions (
                            organization_id, factory_id, dataset_id, revision_number,
                            parent_revision_id, upload_id, artifact_id, row_count,
                            canonical_content_sha256, contract_sha256,
                            schema_fingerprint_sha256, feature_identities_jsonb,
                            is_synthetic_reference, status
                        ) VALUES (
                            :oid, :fid, :dsid, :rnum, :parent_id, :uid, :aid, :rows,
                            :sha, :csha, :ssha, CAST(:feats AS jsonb), :synth, :status
                        )
                        RETURNING revision_id, organization_id, factory_id, dataset_id,
                                  revision_number, parent_revision_id, upload_id, artifact_id,
                                  row_count, canonical_content_sha256, contract_sha256,
                                  schema_fingerprint_sha256, feature_identities_jsonb,
                                  is_synthetic_reference, status, created_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "dsid": dataset_id,
                        "rnum": revision_number,
                        "parent_id": parent_revision_id,
                        "uid": upload_id,
                        "aid": artifact_id,
                        "rows": row_count,
                        "sha": canonical_content_sha256,
                        "csha": contract_sha256,
                        "ssha": schema_fingerprint_sha256,
                        "feats": json.dumps(feature_identities),
                        "synth": is_synthetic_reference,
                        "status": status,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "register_dataset_revision")
        return DatasetRevisionRecord.model_validate(dict(row))

    @staticmethod
    def list_dataset_revisions(
        conn: Connection,
        *,
        organization_id: UUID,
        dataset_id: UUID,
        before_revision_number: int | None = None,
        limit: int = 50,
    ) -> list[DatasetRevisionRecord]:
        page_limit = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT revision_id, organization_id, factory_id, dataset_id,
                               revision_number, parent_revision_id, upload_id, artifact_id,
                               row_count, canonical_content_sha256, contract_sha256,
                               schema_fingerprint_sha256, feature_identities_jsonb,
                               is_synthetic_reference, status, created_at
                        FROM industrial.dataset_revisions
                        WHERE organization_id = :oid
                          AND dataset_id = :dsid
                          AND (
                              CAST(:cur_rev AS integer) IS NULL
                              OR revision_number < CAST(:cur_rev AS integer)
                          )
                        ORDER BY revision_number DESC, revision_id DESC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "dsid": dataset_id,
                        "cur_rev": before_revision_number,
                        "lim": page_limit,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_dataset_revisions")
        return [DatasetRevisionRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def record_revision_status_event(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        revision_id: UUID,
        status: str,
        changed_by_user_id: UUID,
        reason: str,
    ) -> int:
        try:
            return int(
                conn.execute(
                    text(
                        """
                        INSERT INTO industrial.dataset_revision_status_events (
                            organization_id, factory_id, revision_id, status,
                            changed_by_user_id, reason
                        ) VALUES (:oid, :fid, :rid, :status, :uid, :reason)
                        RETURNING revision_status_event_id
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "rid": revision_id,
                        "status": status,
                        "uid": changed_by_user_id,
                        "reason": reason,
                    },
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "record_revision_status_event")

    @staticmethod
    def record_mapping_approval(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        revision_id: UUID,
        mapping_spec: dict,
        unit_conversions: dict,
        spec_sha256: str,
        approved_by_user_id: UUID,
        approval_status: str = "approved",
    ) -> MappingApprovalRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO industrial.mapping_and_unit_approvals (
                            organization_id, factory_id, revision_id, mapping_spec_jsonb,
                            unit_conversions_jsonb, spec_sha256, approval_status,
                            approved_by_user_id
                        ) VALUES (
                            :oid, :fid, :rid, CAST(:mspec AS jsonb),
                            CAST(:uconv AS jsonb), :sha, :status, :uid
                        )
                        RETURNING approval_id, organization_id, factory_id, revision_id,
                                  spec_sha256, approval_status, approved_by_user_id, approved_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "rid": revision_id,
                        "mspec": json.dumps(mapping_spec, sort_keys=True),
                        "uconv": json.dumps(unit_conversions, sort_keys=True),
                        "sha": spec_sha256,
                        "status": approval_status,
                        "uid": approved_by_user_id,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "record_mapping_approval")
        return MappingApprovalRecord.model_validate(dict(row))

    @staticmethod
    def get_latest_readiness(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        revision_id: UUID,
    ) -> ValidationReadinessRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT validation_id, organization_id, factory_id, revision_id,
                               readiness_status, blocking_issue_count, warning_count,
                               profile_summary_jsonb, evidence_artifact_id, validated_at,
                               source_job_id, published_by_worker_id, published_fencing_token
                        FROM industrial.validation_and_readiness_records
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND revision_id = :rid
                        ORDER BY validated_at DESC
                        LIMIT 1
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "rid": revision_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_latest_readiness")
        return None if row is None else ValidationReadinessRecord.model_validate(dict(row))

    @staticmethod
    def submit_observation_batch(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        sector_code: str,
        process_code: str,
        source_artifact_id: UUID,
        submitted_by_user_id: UUID,
        batch_label: str,
        observation_payload_sha256: str,
        row_count: int,
        dataset_revision_id: UUID | None = None,
        submission_notes: dict[str, object] | None = None,
    ) -> SubmittedObservationBatchRecord:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        INSERT INTO industrial.submitted_observation_batches (
                            organization_id, factory_id, sector_code, process_code,
                            dataset_revision_id, source_artifact_id, submitted_by_user_id,
                            batch_label, observation_payload_sha256, row_count,
                            submission_notes_jsonb
                        ) VALUES (
                            :oid, :fid, :sec, :proc,
                            CAST(:rid AS uuid), :art_id, :uid,
                            :label, :sha, :rows,
                            CAST(:notes AS jsonb)
                        )
                        RETURNING submission_batch_id, organization_id, factory_id,
                                  sector_code, process_code, dataset_revision_id,
                                  source_artifact_id, submitted_by_user_id, batch_label,
                                  observation_payload_sha256, row_count,
                                  submission_notes_jsonb, submitted_at
                        """
                    ),
                    {
                        "oid": organization_id,
                        "fid": factory_id,
                        "sec": sector_code,
                        "proc": process_code,
                        "rid": dataset_revision_id,
                        "art_id": source_artifact_id,
                        "uid": submitted_by_user_id,
                        "label": batch_label,
                        "sha": observation_payload_sha256,
                        "rows": row_count,
                        "notes": json.dumps(submission_notes or {}, sort_keys=True),
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "submit_observation_batch")
        return SubmittedObservationBatchRecord.model_validate(dict(row))

    @staticmethod
    def list_submitted_observation_batches(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        limit: int = 100,
    ) -> list[SubmittedObservationBatchRecord]:
        lim = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT submission_batch_id, organization_id, factory_id,
                               sector_code, process_code, dataset_revision_id,
                               source_artifact_id, submitted_by_user_id, batch_label,
                               observation_payload_sha256, row_count,
                               submission_notes_jsonb, submitted_at
                        FROM industrial.submitted_observation_batches
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                        ORDER BY submitted_at DESC, submission_batch_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_submitted_observation_batches")
        return [SubmittedObservationBatchRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def publish_validation_readiness(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        revision_id: UUID,
        readiness_status: str,
        blocking_issue_count: int,
        warning_count: int,
        profile_summary: dict[str, object],
        evidence_artifact_id: UUID,
        evidence_sha256: str,
    ) -> UUID:
        try:
            val_id = conn.execute(
                text(
                    """
                    SELECT industrial.publish_dataset_validation_readiness(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:rid AS uuid),
                        CAST(:status AS text),
                        CAST(:blocks AS integer),
                        CAST(:warns AS integer),
                        CAST(:summary AS jsonb),
                        CAST(:evid_aid AS uuid),
                        CAST(:evid_sha AS text)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "rid": revision_id,
                    "status": readiness_status,
                    "blocks": blocking_issue_count,
                    "warns": warning_count,
                    "summary": json.dumps(profile_summary, sort_keys=True),
                    "evid_aid": evidence_artifact_id,
                    "evid_sha": evidence_sha256,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_validation_readiness")
        return val_id

    @staticmethod
    def publish_record_lineage_event(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        revision_id: UUID,
        upload_id: UUID,
        row_position: int,
        record_canonical_id: str,
        observation_id: str,
        record_sha256: str,
        trust_status: str,
        source_artifact_generation: int,
    ) -> int:
        try:
            lineage_id = conn.execute(
                text(
                    """
                    SELECT industrial.publish_record_lineage_event(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:rid AS uuid),
                        CAST(:uid AS uuid),
                        CAST(:rpos AS integer),
                        CAST(:canonical_id AS text),
                        CAST(:obs AS text),
                        CAST(:rsha AS text),
                        CAST(:tstatus AS text),
                        CAST(:sgen AS bigint)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "rid": revision_id,
                    "uid": upload_id,
                    "rpos": row_position,
                    "canonical_id": record_canonical_id,
                    "obs": observation_id,
                    "rsha": record_sha256,
                    "tstatus": trust_status,
                    "sgen": source_artifact_generation,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_record_lineage_event")
        return int(lineage_id)

    @staticmethod
    def publish_verified_observed_measurement(
        conn: Connection,
        *,
        job_id: int,
        fencing_token: int,
        worker_id: str,
        submission_batch_id: UUID,
        revision_id: UUID,
        event_id: str,
        observation_id: str,
        metric_code: str,
        measured_value: Decimal,
        unit_code: str,
        receipt_sha256: str,
        measured_at: datetime,
        is_synthetic_reference: bool = False,
    ) -> int:
        if not isinstance(measured_value, Decimal) or not measured_value.is_finite():
            raise ValueError("Measured value must be a finite Decimal.")
        try:
            measurement_id = conn.execute(
                text(
                    """
                    SELECT industrial.publish_verified_observed_measurement(
                        CAST(:jid AS bigint),
                        CAST(:fence AS bigint),
                        CAST(:wid AS text),
                        CAST(:sbid AS uuid),
                        CAST(:rid AS uuid),
                        CAST(:eid AS text),
                        CAST(:obs AS text),
                        CAST(:mcode AS text),
                        CAST(:val AS numeric),
                        CAST(:unit AS text),
                        CAST(:sha AS text),
                        CAST(:m_at AS timestamptz),
                        CAST(:synth AS boolean)
                    )
                    """
                ),
                {
                    "jid": job_id,
                    "fence": fencing_token,
                    "wid": worker_id,
                    "sbid": submission_batch_id,
                    "rid": revision_id,
                    "eid": event_id,
                    "obs": observation_id,
                    "mcode": metric_code,
                    "val": measured_value,
                    "unit": unit_code,
                    "sha": receipt_sha256,
                    "m_at": measured_at,
                    "synth": is_synthetic_reference,
                },
            ).scalar_one()
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "publish_verified_observed_measurement")
        return int(measurement_id)

    @staticmethod
    def list_record_lineage_events(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        revision_id: UUID,
        limit: int = 100,
    ) -> list[RecordLineageEventRecord]:
        lim = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT lineage_id, organization_id, factory_id, revision_id,
                               parent_revision_id, record_canonical_id, observation_id,
                               row_position, record_sha256, trust_status, created_at,
                               source_job_id, published_by_worker_id, published_fencing_token
                        FROM industrial.record_lineage_events
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND revision_id = :rid
                        ORDER BY row_position ASC, lineage_id ASC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "rid": revision_id, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_record_lineage_events")
        return [RecordLineageEventRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def list_observed_measurements(
        conn: Connection,
        *,
        organization_id: UUID,
        factory_id: UUID,
        metric_code: str | None = None,
        limit: int = 100,
    ) -> list[ObservedMeasurementRecord]:
        lim = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT measurement_id, organization_id, factory_id, sector_code,
                               process_code, revision_id, event_id, observation_id,
                               metric_code, measured_value, unit_code, receipt_sha256,
                               is_synthetic_reference, measured_at, created_at,
                               source_job_id, published_by_worker_id, published_fencing_token
                        FROM industrial.observed_measurements
                        WHERE organization_id = :oid
                          AND factory_id = :fid
                          AND (CAST(:mcode AS text) IS NULL OR metric_code = CAST(:mcode AS text))
                        ORDER BY measured_at DESC, measurement_id DESC
                        LIMIT :lim
                        """
                    ),
                    {"oid": organization_id, "fid": factory_id, "mcode": metric_code, "lim": lim},
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_observed_measurements")
        return [ObservedMeasurementRecord.model_validate(dict(r)) for r in rows]


class ArtifactLifecycleRepository:
    """Role-separated artifact admission, trusted scan, lookup, and generation-fenced GC."""

    @staticmethod
    def begin_admission(
        conn: Connection,
        *,
        factory_id: UUID | None,
        content_sha256: str,
        byte_size: int,
        media_type: str,
        kms_key_ref: str,
        classification: str,
        artifact_scope: str = "factory",
    ) -> ArtifactAdmissionHandle:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT artifact_id, storage_bucket, storage_key,
                               storage_generation, lifecycle_state
                        FROM industrial.begin_artifact_admission(
                            :fid, :sha, :size, :mtype, :kms, :cls, :scope
                        )
                        """
                    ),
                    {
                        "fid": factory_id,
                        "sha": content_sha256,
                        "size": byte_size,
                        "mtype": media_type,
                        "kms": kms_key_ref,
                        "cls": classification,
                        "scope": artifact_scope,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "begin_artifact_admission")
        return ArtifactAdmissionHandle.model_validate(dict(row))

    @staticmethod
    def finalize_admission(
        conn: Connection,
        *,
        artifact_id: UUID,
        storage_generation: int,
        verified_sha256: str,
        verified_byte_size: int,
        storage_bucket: str,
        storage_key: str,
        scan_status: str,
        scanner_attestation_sha256: str | None,
    ) -> dict:
        """Trusted taqamind_scanner-only finalization verifying gen, digest, size, and attest."""
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT artifact_id, storage_generation, lifecycle_state, scan_status
                        FROM industrial.finalize_artifact_admission(
                            :aid, :gen, :sha, :size, :bucket, :key, :status, :attest
                        )
                        """
                    ),
                    {
                        "aid": artifact_id,
                        "gen": storage_generation,
                        "sha": verified_sha256,
                        "size": verified_byte_size,
                        "bucket": storage_bucket,
                        "key": storage_key,
                        "status": scan_status,
                        "attest": scanner_attestation_sha256,
                    },
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "finalize_artifact_admission")
        return dict(row)

    @staticmethod
    def get_artifact(
        conn: Connection, *, organization_id: UUID, artifact_id: UUID
    ) -> ArtifactBlobRecord | None:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT artifact_id, organization_id, factory_id, artifact_scope,
                               content_sha256, byte_size, media_type, storage_bucket,
                               storage_key, storage_generation, kms_key_ref, classification,
                               scan_status, scanner_attestation_sha256, scanned_at,
                               scanned_by_role, lifecycle_state, deletion_fence_token,
                               legal_hold_count, deleted_at, created_at
                        FROM industrial.artifact_blobs
                        WHERE organization_id = :oid AND artifact_id = :aid
                        """
                    ),
                    {"oid": organization_id, "aid": artifact_id},
                )
                .mappings()
                .one_or_none()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "get_artifact")
        return None if row is None else ArtifactBlobRecord.model_validate(dict(row))

    @staticmethod
    def list_artifacts(
        conn: Connection,
        *,
        organization_id: UUID,
        after_created_at: datetime | None = None,
        after_artifact_id: UUID | None = None,
        limit: int = 50,
    ) -> list[ArtifactBlobRecord]:
        page_limit = _clamp_limit(limit)
        try:
            rows = (
                conn.execute(
                    text(
                        """
                        SELECT artifact_id, organization_id, factory_id, artifact_scope,
                               content_sha256, byte_size, media_type, storage_bucket,
                               storage_key, storage_generation, kms_key_ref, classification,
                               scan_status, scanner_attestation_sha256, scanned_at,
                               scanned_by_role, lifecycle_state, deletion_fence_token,
                               legal_hold_count, deleted_at, created_at
                        FROM industrial.artifact_blobs
                        WHERE organization_id = :oid
                          AND lifecycle_state <> 'deleted'
                          AND (
                              CAST(:cur_ts AS timestamptz) IS NULL
                              OR (created_at, artifact_id) < (
                                  CAST(:cur_ts AS timestamptz),
                                  CAST(:cur_id AS uuid)
                              )
                          )
                        ORDER BY created_at DESC, artifact_id DESC
                        LIMIT :lim
                        """
                    ),
                    {
                        "oid": organization_id,
                        "cur_ts": after_created_at,
                        "cur_id": after_artifact_id,
                        "lim": page_limit,
                    },
                )
                .mappings()
                .all()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "list_artifacts")
        return [ArtifactBlobRecord.model_validate(dict(r)) for r in rows]

    @staticmethod
    def mark_deletion_eligible(conn: Connection, *, artifact_id: UUID) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT industrial.mark_artifact_deletion_eligible(:aid)"),
                    {"aid": artifact_id},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "mark_artifact_deletion_eligible")

    @staticmethod
    def begin_deletion(
        conn: Connection, *, artifact_id: UUID, worker_id: str
    ) -> ArtifactDeletionLease:
        try:
            row = (
                conn.execute(
                    text(
                        """
                        SELECT artifact_id, storage_bucket, storage_key,
                               storage_generation, deletion_fence_token
                        FROM industrial.begin_artifact_deletion(:aid, :wid)
                        """
                    ),
                    {"aid": artifact_id, "wid": worker_id},
                )
                .mappings()
                .one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "begin_artifact_deletion")
        return ArtifactDeletionLease.model_validate(dict(row))

    @staticmethod
    def complete_deletion(
        conn: Connection, *, artifact_id: UUID, storage_generation: int, fence_token: int
    ) -> bool:
        try:
            return bool(
                conn.execute(
                    text("SELECT industrial.complete_artifact_deletion(:aid, :gen, :tok)"),
                    {"aid": artifact_id, "gen": storage_generation, "tok": fence_token},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "complete_artifact_deletion")

    @staticmethod
    def recover_stuck_deletions(conn: Connection, *, stale_seconds: int = 300) -> int:
        try:
            return int(
                conn.execute(
                    text("SELECT industrial.recover_stuck_artifact_deletions(:secs)"),
                    {"secs": stale_seconds},
                ).scalar_one()
            )
        except DBAPIError as exc:
            raise_mapped_db_error(exc, "recover_stuck_artifact_deletions")
