"""SQLAlchemy definitions for industrial."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Numeric,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import (
    JSONB,
    UUID,
)

from ._schema_base import metadata

# =============================================================================
# SCHEMA 2: industrial (9 tables)
# =============================================================================
artifact_blobs = Table(
    "artifact_blobs",
    metadata,
    Column(
        "artifact_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("factory_id", UUID(as_uuid=True), nullable=True),
    Column("artifact_scope", Text, nullable=False, server_default=text("'factory'")),
    Column("content_sha256", Text, nullable=False),
    Column("byte_size", BigInteger, nullable=False),
    Column("media_type", Text, nullable=False),
    Column("storage_bucket", Text, nullable=False),
    Column("storage_key", Text, nullable=False),
    Column("storage_generation", BigInteger, nullable=False, server_default=text("1")),
    Column("kms_key_ref", Text, nullable=False),
    Column("classification", Text, nullable=False),
    Column("scan_status", Text, nullable=False, server_default=text("'pending'")),
    Column("scanner_attestation_sha256", Text, nullable=True),
    Column("scanned_at", DateTime(timezone=True), nullable=True),
    Column("scanned_by_role", Text, nullable=True),
    Column("lifecycle_state", Text, nullable=False, server_default=text("'pending_admission'")),
    Column("deletion_fence_token", BigInteger, nullable=False, server_default=text("0")),
    Column("deletion_started_at", DateTime(timezone=True), nullable=True),
    Column("deletion_worker_id", Text, nullable=True),
    Column("legal_hold_count", Integer, nullable=False, server_default=text("0")),
    Column("retention_until", DateTime(timezone=True), nullable=True),
    Column("deleted_at", DateTime(timezone=True), nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "artifact_id", name="uq_artifact_blobs_org_art"),
    UniqueConstraint(
        "storage_bucket", "storage_key", "storage_generation", name="uq_artifact_blobs_loc_gen"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id"],
        ["identity.factories.organization_id", "identity.factories.factory_id"],
        ondelete="RESTRICT",
        name="fk_artifact_blobs_factory",
    ),
    schema="industrial",
)

Index(
    "uq_artifact_blobs_active_content",
    artifact_blobs.c.organization_id,
    artifact_blobs.c.content_sha256,
    artifact_blobs.c.media_type,
    unique=True,
    postgresql_where=text(
        "lifecycle_state <> 'deleted' AND storage_bucket <> 'taqamind-worker-private'"
    ),
)
Index(
    "idx_artifact_blobs_org_active_lookup",
    artifact_blobs.c.organization_id,
    artifact_blobs.c.created_at.desc(),
    artifact_blobs.c.artifact_id,
    postgresql_include=[
        "factory_id",
        "artifact_scope",
        "content_sha256",
        "byte_size",
        "media_type",
        "storage_generation",
        "scan_status",
        "lifecycle_state",
        "legal_hold_count",
    ],
    postgresql_where=text("lifecycle_state <> 'deleted'"),
)
Index(
    "idx_artifact_blobs_stuck_deleting",
    artifact_blobs.c.deletion_started_at.asc(),
    postgresql_where=text("lifecycle_state = 'deleting'"),
)

upload_records = Table(
    "upload_records",
    metadata,
    Column(
        "upload_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    Column(
        "uploaded_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("sanitized_filename", Text, nullable=False),
    Column("ingestion_status", Text, nullable=False, server_default=text("'staged'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "upload_id", name="uq_upload_records_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_upload_records_process",
    ),
    ForeignKeyConstraint(
        ["organization_id", "artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_upload_records_artifact",
    ),
    schema="industrial",
)

Index(
    "idx_upload_records_org_factory_created",
    upload_records.c.organization_id,
    upload_records.c.factory_id,
    upload_records.c.created_at.desc(),
    upload_records.c.upload_id,
    postgresql_include=["sector_code", "process_code", "artifact_id", "ingestion_status"],
)
Index("idx_upload_records_artifact", upload_records.c.organization_id, upload_records.c.artifact_id)
Index("idx_upload_records_user", upload_records.c.uploaded_by_user_id)

datasets = Table(
    "datasets",
    metadata,
    Column(
        "dataset_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("purpose", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "dataset_id", name="uq_datasets_scope"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "sector_code",
        "process_code",
        "task_id",
        "dataset_id",
        name="uq_datasets_task_scope",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_datasets_process",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_datasets_task",
    ),
    schema="industrial",
)

Index(
    "idx_datasets_org_factory_task",
    datasets.c.organization_id,
    datasets.c.factory_id,
    datasets.c.task_id,
    datasets.c.created_at.desc(),
    datasets.c.dataset_id,
    postgresql_include=["sector_code", "process_code", "purpose", "display_name", "status"],
)

dataset_revisions = Table(
    "dataset_revisions",
    metadata,
    Column(
        "revision_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("dataset_id", UUID(as_uuid=True), nullable=False),
    Column("revision_number", Integer, nullable=False),
    Column("parent_revision_id", UUID(as_uuid=True), nullable=True),
    Column("upload_id", UUID(as_uuid=True), nullable=False),
    Column("artifact_id", UUID(as_uuid=True), nullable=False),
    Column("row_count", Integer, nullable=False),
    Column("canonical_content_sha256", Text, nullable=False),
    Column("contract_sha256", Text, nullable=False),
    Column("schema_fingerprint_sha256", Text, nullable=False),
    Column("feature_identities_jsonb", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("is_synthetic_reference", Boolean, nullable=False, server_default=text("false")),
    Column("status", Text, nullable=False, server_default=text("'registered'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "dataset_id", "revision_number", name="uq_drev_org_ds_num"),
    UniqueConstraint("organization_id", "factory_id", "revision_id", name="uq_drev_org_fac_rev"),
    UniqueConstraint(
        "organization_id", "factory_id", "dataset_id", "revision_id", name="uq_drev_full_scope"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_id"],
        [
            "industrial.datasets.organization_id",
            "industrial.datasets.factory_id",
            "industrial.datasets.dataset_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_dataset",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "dataset_id", "parent_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.dataset_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_parent_revision",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "upload_id"],
        [
            "industrial.upload_records.organization_id",
            "industrial.upload_records.factory_id",
            "industrial.upload_records.upload_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_upload",
    ),
    ForeignKeyConstraint(
        ["organization_id", "artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_drev_artifact",
    ),
    schema="industrial",
)

Index(
    "idx_dataset_revisions_org_dataset_rev",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.dataset_id,
    dataset_revisions.c.revision_number.desc(),
    dataset_revisions.c.revision_id,
    postgresql_include=[
        "factory_id",
        "parent_revision_id",
        "row_count",
        "status",
        "is_synthetic_reference",
        "canonical_content_sha256",
        "schema_fingerprint_sha256",
        "created_at",
    ],
)
Index(
    "idx_dataset_revisions_artifact",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.artifact_id,
)
Index(
    "idx_dataset_revisions_upload",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.factory_id,
    dataset_revisions.c.upload_id,
)
Index(
    "idx_dataset_revisions_parent",
    dataset_revisions.c.organization_id,
    dataset_revisions.c.factory_id,
    dataset_revisions.c.dataset_id,
    dataset_revisions.c.parent_revision_id,
)

dataset_revision_status_events = Table(
    "dataset_revision_status_events",
    metadata,
    Column(
        "revision_status_event_id",
        BigInteger,
        Identity(always=True),
        primary_key=True,
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("status", Text, nullable=False),
    Column(
        "changed_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("reason", Text, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_drev_status_events_rev",
    ),
    schema="industrial",
)

Index(
    "idx_dataset_rev_status_events_rev",
    dataset_revision_status_events.c.organization_id,
    dataset_revision_status_events.c.revision_id,
    dataset_revision_status_events.c.occurred_at.desc(),
)
Index(
    "idx_dataset_rev_status_events_actor",
    dataset_revision_status_events.c.changed_by_user_id,
)

mapping_and_unit_approvals = Table(
    "mapping_and_unit_approvals",
    metadata,
    Column(
        "approval_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("mapping_spec_jsonb", JSONB, nullable=False),
    Column("unit_conversions_jsonb", JSONB, nullable=False),
    Column("spec_sha256", Text, nullable=False),
    Column("approval_status", Text, nullable=False, server_default=text("'approved'")),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT"),
        nullable=False,
    ),
    Column("approved_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id", "revision_id", "spec_sha256", name="uq_map_app_org_rev_sha"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_map_app_rev",
    ),
    schema="industrial",
)

Index(
    "idx_mapping_approvals_rev",
    mapping_and_unit_approvals.c.organization_id,
    mapping_and_unit_approvals.c.factory_id,
    mapping_and_unit_approvals.c.revision_id,
    mapping_and_unit_approvals.c.approved_at.desc(),
)
Index("idx_mapping_approvals_actor", mapping_and_unit_approvals.c.approved_by_user_id)

validation_and_readiness_records = Table(
    "validation_and_readiness_records",
    metadata,
    Column(
        "validation_id",
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("readiness_status", Text, nullable=False),
    Column("blocking_issue_count", Integer, nullable=False),
    Column("warning_count", Integer, nullable=False),
    Column("profile_summary_jsonb", JSONB, nullable=False),
    Column("evidence_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("validated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("source_job_id", BigInteger),
    Column("published_by_worker_id", Text),
    Column("published_fencing_token", BigInteger),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_val_ready_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_val_ready_artifact",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_vrr_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_vrr_source_finalization",
    ),
    schema="industrial",
)

Index(
    "idx_validation_readiness_org_rev_time",
    validation_and_readiness_records.c.organization_id,
    validation_and_readiness_records.c.factory_id,
    validation_and_readiness_records.c.revision_id,
    validation_and_readiness_records.c.validated_at.desc(),
    postgresql_include=[
        "readiness_status",
        "blocking_issue_count",
        "warning_count",
        "evidence_artifact_id",
    ],
)
Index(
    "idx_validation_readiness_artifact",
    validation_and_readiness_records.c.organization_id,
    validation_and_readiness_records.c.evidence_artifact_id,
)

record_lineage_events = Table(
    "record_lineage_events",
    metadata,
    Column("lineage_id", BigInteger, Identity(always=True), primary_key=True),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("parent_revision_id", UUID(as_uuid=True), nullable=True),
    Column("record_canonical_id", Text, nullable=False),
    Column("observation_id", Text, nullable=False),
    Column("row_position", Integer, nullable=False),
    Column("record_sha256", Text, nullable=False),
    Column("trust_status", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("source_job_id", BigInteger),
    Column("published_by_worker_id", Text),
    Column("published_fencing_token", BigInteger),
    UniqueConstraint("organization_id", "revision_id", "row_position", name="uq_rec_lineage_row"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_rec_lineage_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "parent_revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_rec_lineage_parent_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_rle_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_rle_source_finalization",
    ),
    schema="industrial",
)

Index(
    "idx_record_lineage_org_rev_obs",
    record_lineage_events.c.organization_id,
    record_lineage_events.c.revision_id,
    record_lineage_events.c.observation_id,
    postgresql_include=["lineage_id", "row_position", "record_sha256", "trust_status"],
)
Index(
    "idx_record_lineage_parent",
    record_lineage_events.c.organization_id,
    record_lineage_events.c.factory_id,
    record_lineage_events.c.parent_revision_id,
)

observed_measurements = Table(
    "observed_measurements",
    metadata,
    Column("measurement_id", BigInteger, Identity(always=True), primary_key=True),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("revision_id", UUID(as_uuid=True), nullable=False),
    Column("event_id", Text, nullable=False),
    Column("observation_id", Text, nullable=False),
    Column("metric_code", Text, nullable=False),
    Column("measured_value", Numeric(20, 6), nullable=False),
    Column("unit_code", Text, nullable=False),
    Column("receipt_sha256", Text, nullable=False),
    Column("is_synthetic_reference", Boolean, nullable=False, server_default=text("false")),
    Column("measured_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("source_job_id", BigInteger),
    Column("published_by_worker_id", Text),
    Column("published_fencing_token", BigInteger),
    UniqueConstraint("organization_id", "factory_id", "measurement_id", name="uq_obs_meas_scope"),
    UniqueConstraint(
        "organization_id",
        "factory_id",
        "event_id",
        "observation_id",
        "metric_code",
        name="uq_obs_meas_event",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_obs_meas_process",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "revision_id"],
        [
            "industrial.dataset_revisions.organization_id",
            "industrial.dataset_revisions.factory_id",
            "industrial.dataset_revisions.revision_id",
        ],
        ondelete="RESTRICT",
        name="fk_obs_meas_rev",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_om_source_binding",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id", "published_fencing_token"],
        [
            "operations.job_finalizations.organization_id",
            "operations.job_finalizations.factory_id",
            "operations.job_finalizations.job_id",
            "operations.job_finalizations.fencing_token",
        ],
        ondelete="RESTRICT",
        name="fk_om_source_finalization",
    ),
    schema="industrial",
)

Index(
    "idx_observed_measurements_tenant_factory_metric_time",
    observed_measurements.c.organization_id,
    observed_measurements.c.factory_id,
    observed_measurements.c.metric_code,
    observed_measurements.c.measured_at.desc(),
    postgresql_include=[
        "measurement_id",
        "measured_value",
        "unit_code",
        "observation_id",
        "is_synthetic_reference",
    ],
)
