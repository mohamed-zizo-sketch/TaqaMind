"""SQLAlchemy definitions for integration."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import (
    UUID,
)

from ._schema_base import metadata

integrated_workflows = Table(
    "integrated_workflows",
    metadata,
    Column(
        "workflow_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("workflow_kind", Text, nullable=False),
    Column("request_id", UUID(as_uuid=True), nullable=False),
    Column("status", Text, nullable=False),
    Column("prediction_id", UUID(as_uuid=True), nullable=True),
    Column("indicative_outcome_id", UUID(as_uuid=True), nullable=True),
    Column("observed_outcome_id", UUID(as_uuid=True), nullable=True),
    Column("opt_result_id", UUID(as_uuid=True), nullable=True),
    Column("is_replayed", Boolean, nullable=False, server_default=text("false")),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_iw_user"),
        nullable=False,
    ),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("completed_at", DateTime(timezone=True), nullable=True),
    UniqueConstraint("organization_id", "factory_id", "workflow_id", name="uq_iw_scope"),
    UniqueConstraint("organization_id", "request_id", name="uq_iw_req"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "sector_code", "process_code"],
        [
            "identity.factory_enabled_processes.organization_id",
            "identity.factory_enabled_processes.factory_id",
            "identity.factory_enabled_processes.sector_code",
            "identity.factory_enabled_processes.process_code",
        ],
        ondelete="RESTRICT",
        name="fk_iw_proc",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "prediction_id"],
        [
            "ml.prediction_executions.organization_id",
            "ml.prediction_executions.factory_id",
            "ml.prediction_executions.prediction_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_pred",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "indicative_outcome_id"],
        [
            "analytics.indicative_financial_outcomes.organization_id",
            "analytics.indicative_financial_outcomes.factory_id",
            "analytics.indicative_financial_outcomes.outcome_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_ind",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "observed_outcome_id"],
        [
            "analytics.observed_financial_outcomes.organization_id",
            "analytics.observed_financial_outcomes.factory_id",
            "analytics.observed_financial_outcomes.observed_outcome_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_obs",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_result_id"],
        [
            "optimization.optimization_results_and_attestations.organization_id",
            "optimization.optimization_results_and_attestations.factory_id",
            "optimization.optimization_results_and_attestations.opt_result_id",
        ],
        ondelete="RESTRICT",
        name="fk_iw_or",
    ),
    PrimaryKeyConstraint("workflow_id", name="pk_integrated_workflows"),
    schema="integration",
)

workflow_idempotency_reservations = Table(
    "workflow_idempotency_reservations",
    metadata,
    Column(
        "reservation_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("workflow_kind", Text, nullable=False),
    Column("scope_fingerprint_sha256", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("request_sha256", Text, nullable=False),
    Column("workflow_id", UUID(as_uuid=True), nullable=True),
    Column("reservation_state", Text, nullable=False),
    Column("lease_expires_at", DateTime(timezone=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint(
        "organization_id", "factory_id", "workflow_kind", "idempotency_key", name="uq_wir_idem"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "workflow_id"],
        [
            "integration.integrated_workflows.organization_id",
            "integration.integrated_workflows.factory_id",
            "integration.integrated_workflows.workflow_id",
        ],
        ondelete="RESTRICT",
        name="fk_wir_wf",
    ),
    PrimaryKeyConstraint("reservation_id", name="pk_workflow_idempotency_reservations"),
    schema="integration",
)

integrated_decision_evidence = Table(
    "integrated_decision_evidence",
    metadata,
    Column(
        "evidence_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("workflow_id", UUID(as_uuid=True), nullable=False),
    Column("dependency_binding_sha256", Text, nullable=False),
    Column("projection_sha256", Text, nullable=False),
    Column("economics_sha256", Text, nullable=False),
    Column("evidence_sha256", Text, nullable=False),
    Column("issuance_receipt_sha256", Text, nullable=False),
    Column("canonical_evidence_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("non_execution_attestation", Boolean, nullable=False, server_default=text("true")),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "workflow_id", name="uq_ide_wf"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "workflow_id"],
        [
            "integration.integrated_workflows.organization_id",
            "integration.integrated_workflows.factory_id",
            "integration.integrated_workflows.workflow_id",
        ],
        ondelete="RESTRICT",
        name="fk_ide_wf",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_evidence_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_ide_art",
    ),
    PrimaryKeyConstraint("evidence_id", name="pk_integrated_decision_evidence"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_ide_source_binding",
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
        name="fk_ide_source_finalization",
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_ide_source_job"),
    schema="integration",
)
