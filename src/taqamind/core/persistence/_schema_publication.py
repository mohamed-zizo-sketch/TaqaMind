"""SQLAlchemy definitions for publication."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import (
    UUID,
)

from ._schema_base import XID8, metadata
from ._schema_operations import (
    durable_jobs,
)

lineage_manifests_v1 = Table(
    "lineage_manifests_v1",
    metadata,
    Column("organization_id", UUID(as_uuid=True), primary_key=True),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("fencing_token", BigInteger, primary_key=True, autoincrement=False),
    Column("xact_id", XID8(), nullable=False),
    Column("manifest_sha256", Text, nullable=False),
    Column("row_count", Integer, nullable=False),
    CheckConstraint("manifest_sha256 ~ '^[0-9a-f]{64}$'", name="hash"),
    CheckConstraint("row_count BETWEEN 1 AND 256", name="bound"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        name="fk_lineage_manifests_v1_binding",
        ondelete="RESTRICT",
    ),
    Index("ix_lineage_manifests_v1_binding", "organization_id", "factory_id", "job_id"),
    schema="operations",
)

scientific_publications_v2 = Table(
    "scientific_publications_v2",
    metadata,
    Column("organization_id", UUID(as_uuid=True), primary_key=True),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("fencing_token", BigInteger, primary_key=True, autoincrement=False),
    Column("xact_id", XID8(), nullable=False),
    Column("manifest_sha256", Text, nullable=False),
    CheckConstraint("fencing_token > 0", name="fence"),
    CheckConstraint("manifest_sha256 ~ '^[0-9a-f]{64}$'", name="manifest_sha"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "job_id",
        "fencing_token",
        name="uq_scientific_publications_v2_scope",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        name="fk_scientific_publications_v2_binding",
    ),
    schema="operations",
)

scientific_members_v2 = Table(
    "scientific_members_v2",
    metadata,
    Column("organization_id", UUID(as_uuid=True), primary_key=True),
    Column("factory_id", UUID(as_uuid=True), primary_key=True),
    Column("job_id", BigInteger, primary_key=True, autoincrement=False),
    Column("fencing_token", BigInteger, primary_key=True, autoincrement=False),
    Column("kind", Text(collation="C"), primary_key=True),
    Column("member_key_sha256", Text(collation="C"), primary_key=True),
    Column("content_sha256", Text, nullable=False),
    Column("verified", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("member_key_sha256 ~ '^[0-9a-f]{64}$'", name="key_sha"),
    CheckConstraint("content_sha256 ~ '^[0-9a-f]{64}$'", name="content_sha"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id", "fencing_token"],
        [
            "operations.scientific_publications_v2.organization_id",
            "operations.scientific_publications_v2.factory_id",
            "operations.scientific_publications_v2.job_id",
            "operations.scientific_publications_v2.fencing_token",
        ],
        name="fk_scientific_members_v2_publication",
    ),
    schema="operations",
)


scientific_worker_attempts = Table(
    "scientific_worker_attempts",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True),
    Column("fencing_token", BigInteger, primary_key=True),
    Column("worker_principal", Text, nullable=False),
    Column("worker_id", Text, nullable=False),
    Column("credential_sha256", LargeBinary, nullable=False),
    Column("execution_xid", XID8(), nullable=True),
    Column("publication_xid", XID8(), nullable=True),
    UniqueConstraint(
        "organization_id", "factory_id", "job_id", "fencing_token", name="uq_worker_attempt_scope"
    ),
    ForeignKeyConstraint(
        ["organization_id", "job_id", "factory_id"],
        [
            "operations.durable_jobs.organization_id",
            "operations.durable_jobs.job_id",
            "operations.durable_jobs.factory_id",
        ],
        name="fk_worker_attempt_job",
    ),
    schema="operations",
)

scientific_worker_artifacts = Table(
    "scientific_worker_artifacts",
    metadata,
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("job_id", BigInteger, primary_key=True),
    Column("fencing_token", BigInteger, primary_key=True),
    Column("output_kind", Text, primary_key=True),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    UniqueConstraint("artifact_id", name="uq_worker_artifact_blob"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "job_id", "fencing_token"],
        [
            "operations.scientific_worker_attempts.organization_id",
            "operations.scientific_worker_attempts.factory_id",
            "operations.scientific_worker_attempts.job_id",
            "operations.scientific_worker_attempts.fencing_token",
        ],
        name="fk_worker_artifact_attempt",
    ),
    ForeignKeyConstraint(
        ["organization_id", "artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        name="fk_worker_artifact_blob",
    ),
    schema="industrial",
)


durable_jobs.append_constraint(
    CheckConstraint(
        "payload_jsonb->>'worker_authority' IS DISTINCT FROM 'lease_scoped_v1' "
        "OR job_type IN ('ml_train','ml_predict','batch_predict','financial_valuation',"
        "'or_solve','integrated_cei','dataset_validation')",
        name="worker_authority_job_kind",
    )
)
