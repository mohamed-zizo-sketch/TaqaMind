"""Isolated development intake using frozen artifact admission and scanner roles."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Connection

from taqamind.backend.contracts import Dataset
from taqamind.backend.services import BackendError, Call
from taqamind.core.ingestion.safe_csv import SafeCsvError, SafeCsvReader
from taqamind.core.persistence import Database, DatabaseRole
from taqamind.core.persistence.industrial_repository import (
    ArtifactLifecycleRepository,
    IndustrialDataRepository,
    LocalIsolatedArtifactStore,
)
from taqamind.core.persistence.models import ArtifactAdmissionHandle

UPLOAD_MAX_BYTES = 8 * 1024 * 1024


def decode_filename(value: str) -> str:
    """A single percent-encoded UTF-8 basename. Storage keys never use this label."""
    try:
        name = unicodedata.normalize("NFC", unquote(value, errors="strict"))
    except UnicodeError:
        raise BackendError(422) from None
    if (
        not value.isascii()
        or not 5 <= len(name) <= 160
        or not name[0].isalnum()
        or not name.lower().endswith(".csv")
        or ".." in name
        or any(
            not (c.isalnum() or c in " _-.()" or unicodedata.category(c) in {"Mn", "Mc"})
            for c in name
        )
    ):
        raise BackendError(422)
    return name


@dataclass(frozen=True, slots=True)
class UploadSpec:
    organization: UUID
    factory: UUID
    user: UUID
    sector: str
    process: str
    task: str
    contract_sha: str
    purpose: str
    kms_key: str
    synthetic: bool


@dataclass(frozen=True, slots=True)
class InspectedCSV:
    raw: bytes
    filename: str
    content_sha: str
    columns: tuple[str, ...]
    schema_sha: str
    row_count: int


class LocalArtifactIntake:
    def __init__(self, scanner: Database, root: str | Path) -> None:
        if (scanner.config.role, scanner.config.username) != (
            DatabaseRole.SCANNER,
            "taqamind_scanner",
        ):
            raise ValueError("The approved scanner role is required")
        if scanner.config.host != "127.0.0.1":
            raise ValueError("Local artifact intake requires a loopback database")
        self.scanner = scanner
        self.store = LocalIsolatedArtifactStore(root)

    def inspect(self, raw: bytes, filename: str) -> InspectedCSV:
        try:
            frame = SafeCsvReader(
                max_bytes=UPLOAD_MAX_BYTES,
                max_rows=10_000,
                max_columns=128,
                max_cells=500_000,
            ).read(raw)
        except SafeCsvError:
            raise BackendError(422) from None
        if frame.empty:
            raise BackendError(422)
        columns = tuple(frame.columns)
        if any(
            len(c) > 160
            or c in {"__proto__", "constructor", "prototype"}
            or any(unicodedata.category(ch) in {"Cc", "Cf"} for ch in c)
            for c in columns
        ):
            raise BackendError(422)
        payload = json.dumps(columns, ensure_ascii=True, separators=(",", ":")).encode()
        return InspectedCSV(
            raw,
            filename,
            hashlib.sha256(raw).hexdigest(),
            columns,
            hashlib.sha256(payload).hexdigest(),
            len(frame),
        )

    def scan(self, handle: ArtifactAdmissionHandle, raw: bytes) -> None:
        location = handle.model_dump(
            include={"storage_bucket", "storage_key", "storage_generation"}
        )
        try:
            self.store.write_staged_blob(content=raw, **location)
            scanned = self.store.verify_and_scan_blob(**location)
        except OSError:
            raise BackendError(503) from None
        with self.scanner.transaction() as conn:
            result = ArtifactLifecycleRepository.finalize_admission(
                conn,
                artifact_id=handle.artifact_id,
                **location,
                **asdict(scanned),
            )
        if result["scan_status"] != "clean" or result["lifecycle_state"] != "admitted":
            raise BackendError(422)

    def close(self) -> None:
        self.scanner.dispose()


def resolve_upload_spec(
    conn: Connection, organization: UUID, factory: UUID, user: UUID, call: Call, task_id: str
) -> UploadSpec:
    rows = (
        conn.execute(
            text("""
        SELECT p.sector_code,p.process_code,t.contract_sha256,o.kms_key_alias
        FROM identity.factory_enabled_processes p
        JOIN identity.scientific_catalog_tasks t USING (sector_code,process_code)
        JOIN identity.organizations o ON o.organization_id=p.organization_id
        WHERE p.organization_id=:oid AND p.factory_id=:fid AND p.status='enabled'
          AND t.task_id=:task
          AND (CAST(:process AS text) IS NULL OR t.process_code=CAST(:process AS text))
        ORDER BY t.process_code LIMIT 2
    """),
            {"oid": organization, "fid": factory, "task": task_id, "process": call.upload_process},
        )
        .mappings()
        .all()
    )
    if not rows:
        raise BackendError(404)
    if len(rows) != 1:
        raise BackendError(409)
    row = rows[0]
    contract = row["contract_sha256"]
    if call.upload_model_id is not None:
        if call.upload_purpose != "prediction":
            raise BackendError(422)
        contract = conn.execute(
            text("""
                SELECT m.contract_sha256 FROM ml.active_model_pointers a
                JOIN ml.model_versions m ON (m.organization_id,m.factory_id,m.model_version_id) =
                    (a.organization_id,a.factory_id,a.active_model_version_id)
                WHERE m.organization_id=:org AND m.factory_id=:factory AND m.model_version_id=:model
                  AND m.sector_code=:sector AND m.process_code=:process AND m.task_id=:task
            """),
            {
                "org": organization,
                "factory": factory,
                "model": call.upload_model_id,
                "sector": row["sector_code"],
                "process": row["process_code"],
                "task": task_id,
            },
        ).scalar_one_or_none()
        if contract is None:
            raise BackendError(404)
    return UploadSpec(
        organization,
        factory,
        user,
        row["sector_code"],
        row["process_code"],
        task_id,
        contract,
        call.upload_purpose,
        row["kms_key_alias"],
        call.synthetic_reference,
    )


def replay_upload(
    conn: Connection, spec: UploadSpec, identifier: UUID, content: InspectedCSV
) -> Dataset | None:
    row = (
        conn.execute(
            text("""
        SELECT r.is_synthetic_reference,r.revision_id,r.canonical_content_sha256,
               r.contract_sha256,u.sanitized_filename,
               d.sector_code,d.process_code,d.task_id,d.purpose
        FROM industrial.datasets d
        JOIN industrial.dataset_revisions r USING (organization_id,factory_id,dataset_id)
        JOIN industrial.upload_records u USING (organization_id,factory_id,upload_id)
        WHERE d.organization_id=:oid AND d.factory_id=:fid AND d.dataset_id=:id
          AND r.revision_number=1
    """),
            {"oid": spec.organization, "fid": spec.factory, "id": identifier},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        return None
    if (
        row["is_synthetic_reference"],
        row["canonical_content_sha256"],
        row["sanitized_filename"],
        row["contract_sha256"],
        row["sector_code"],
        row["process_code"],
        row["task_id"],
        row["purpose"],
    ) != (
        spec.synthetic,
        content.content_sha,
        content.filename,
        spec.contract_sha,
        spec.sector,
        spec.process,
        spec.task,
        spec.purpose,
    ):
        raise BackendError(409)
    return Dataset(
        dataset_id=identifier,
        latest_revision_id=row["revision_id"],
        task_id=spec.task,
        filename=content.filename,
        process_code=spec.process,
        source_columns=content.columns,
        synthetic_reference=spec.synthetic,
        mode="production",
    )


def register_upload(
    conn: Connection,
    spec: UploadSpec,
    identifier: UUID,
    content: InspectedCSV,
    handle: ArtifactAdmissionHandle,
) -> Dataset:
    # The frozen create_dataset method generates the ID. This single insert uses the
    # same restricted relation and policies with a deterministic, scoped replay key.
    inserted = conn.execute(
        text("""
        INSERT INTO industrial.datasets (dataset_id, organization_id, factory_id, sector_code,
                                         process_code, task_id, purpose, display_name)
        VALUES (:id,:oid,:fid,:sector,:process,:task,:purpose,:name)
        ON CONFLICT (dataset_id) DO NOTHING RETURNING dataset_id
    """),
        {
            "id": identifier,
            "oid": spec.organization,
            "fid": spec.factory,
            "sector": spec.sector,
            "process": spec.process,
            "task": spec.task,
            "purpose": spec.purpose,
            "name": content.filename,
        },
    ).scalar_one_or_none()
    if inserted is None:
        replay = replay_upload(conn, spec, identifier, content)
        if replay is None:
            raise BackendError(409)
        return replay
    upload = IndustrialDataRepository.record_upload(
        conn,
        organization_id=spec.organization,
        factory_id=spec.factory,
        sector_code=spec.sector,
        process_code=spec.process,
        artifact_id=handle.artifact_id,
        uploaded_by_user_id=spec.user,
        sanitized_filename=content.filename,
    )
    revision = IndustrialDataRepository.register_dataset_revision(
        conn,
        organization_id=spec.organization,
        factory_id=spec.factory,
        dataset_id=identifier,
        revision_number=1,
        upload_id=upload.upload_id,
        artifact_id=handle.artifact_id,
        row_count=content.row_count,
        canonical_content_sha256=content.content_sha,
        contract_sha256=spec.contract_sha,
        schema_fingerprint_sha256=content.schema_sha,
        feature_identities=list(content.columns),
        is_synthetic_reference=spec.synthetic,
    )
    return Dataset(
        dataset_id=identifier,
        latest_revision_id=revision.revision_id,
        task_id=spec.task,
        filename=content.filename,
        process_code=spec.process,
        source_columns=content.columns,
        synthetic_reference=spec.synthetic,
        mode="production",
    )
