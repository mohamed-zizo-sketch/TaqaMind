"""SQLAlchemy definitions for optimization."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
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

optimization_requests = Table(
    "optimization_requests",
    metadata,
    Column(
        "opt_request_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("sector_code", Text, nullable=False),
    Column("process_code", Text, nullable=False),
    Column("task_id", Text, nullable=False),
    Column("operation_type", Text, nullable=False),
    Column(
        "requested_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_orq_user"),
        nullable=False,
    ),
    Column("status", Text, nullable=False),
    Column("idempotency_key", Text, nullable=False),
    Column("request_payload_sha256", Text, nullable=False),
    Column("canonical_request_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "opt_request_id", name="uq_orq_scope"),
    UniqueConstraint(
        "organization_id", "factory_id", "operation_type", "idempotency_key", name="uq_orq_idem"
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
        name="fk_orq_proc",
    ),
    ForeignKeyConstraint(
        ["sector_code", "process_code", "task_id"],
        [
            "identity.scientific_catalog_tasks.sector_code",
            "identity.scientific_catalog_tasks.process_code",
            "identity.scientific_catalog_tasks.task_id",
        ],
        ondelete="RESTRICT",
        name="fk_orq_task",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_request_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_orq_art",
    ),
    PrimaryKeyConstraint("opt_request_id", name="pk_optimization_requests"),
    schema="optimization",
)

solver_policies = Table(
    "solver_policies",
    metadata,
    Column(
        "solver_policy_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column(
        "organization_id",
        UUID(as_uuid=True),
        ForeignKey("identity.organizations.organization_id", ondelete="RESTRICT", name="fk_sp_org"),
        nullable=False,
    ),
    Column("solver_engine", Text, nullable=False),
    Column("policy_version", Text, nullable=False),
    Column("max_time_seconds", Integer, nullable=False),
    Column("mip_gap_tolerance", Numeric(12, 8), nullable=False),
    Column("deterministic_seed", Integer, nullable=False),
    Column("policy_config_jsonb", JSONB, nullable=False),
    Column("policy_sha256", Text, nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "solver_policy_id", name="uq_sp_org_id"),
    UniqueConstraint("organization_id", "solver_engine", "policy_version", name="uq_sp_org_ver"),
    PrimaryKeyConstraint("solver_policy_id", name="pk_solver_policies"),
    schema="optimization",
)

optimization_scenarios = Table(
    "optimization_scenarios",
    metadata,
    Column(
        "scenario_id", UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("opt_request_id", UUID(as_uuid=True), nullable=False),
    Column("solver_policy_id", UUID(as_uuid=True), nullable=False),
    Column("scenario_name", Text, nullable=False),
    Column("problem_digest_sha256", Text, nullable=False),
    Column("canonical_problem_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("constraints_summary_jsonb", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "scenario_id", name="uq_os_scope"),
    UniqueConstraint(
        "organization_id", "factory_id", "opt_request_id", "scenario_id", name="uq_os_req_scen"
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_request_id"],
        [
            "optimization.optimization_requests.organization_id",
            "optimization.optimization_requests.factory_id",
            "optimization.optimization_requests.opt_request_id",
        ],
        ondelete="RESTRICT",
        name="fk_os_req",
    ),
    ForeignKeyConstraint(
        ["organization_id", "solver_policy_id"],
        [
            "optimization.solver_policies.organization_id",
            "optimization.solver_policies.solver_policy_id",
        ],
        ondelete="RESTRICT",
        name="fk_os_pol",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_problem_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_os_art",
    ),
    PrimaryKeyConstraint("scenario_id", name="pk_optimization_scenarios"),
    schema="optimization",
)

optimization_results_and_attestations = Table(
    "optimization_results_and_attestations",
    metadata,
    Column(
        "opt_result_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("opt_request_id", UUID(as_uuid=True), nullable=False),
    Column("scenario_id", UUID(as_uuid=True), nullable=False),
    Column("solver_status", Text, nullable=False),
    Column("objective_value", Numeric(20, 6), nullable=True),
    Column("effective_policy_consistent", Boolean, nullable=False),
    Column(
        "is_approved_operational_decision", Boolean, nullable=False, server_default=text("false")
    ),
    Column("operation_digest_sha256", Text, nullable=False),
    Column("attestation_digest_sha256", Text, nullable=False),
    Column("canonical_attestation_artifact_id", UUID(as_uuid=True), nullable=False),
    Column("source_job_id", BigInteger, nullable=False),
    Column("published_by_worker_id", Text, nullable=False),
    Column("published_fencing_token", BigInteger, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "factory_id", "opt_result_id", name="uq_ora_scope"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_request_id"],
        [
            "optimization.optimization_requests.organization_id",
            "optimization.optimization_requests.factory_id",
            "optimization.optimization_requests.opt_request_id",
        ],
        ondelete="RESTRICT",
        name="fk_ora_req",
    ),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "scenario_id"],
        [
            "optimization.optimization_scenarios.organization_id",
            "optimization.optimization_scenarios.factory_id",
            "optimization.optimization_scenarios.scenario_id",
        ],
        ondelete="RESTRICT",
        name="fk_ora_scen",
    ),
    ForeignKeyConstraint(
        ["organization_id", "canonical_attestation_artifact_id"],
        ["industrial.artifact_blobs.organization_id", "industrial.artifact_blobs.artifact_id"],
        ondelete="RESTRICT",
        name="fk_ora_art",
    ),
    PrimaryKeyConstraint("opt_result_id", name="pk_optimization_results_and_attestations"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "source_job_id"],
        [
            "operations.job_request_bindings.organization_id",
            "operations.job_request_bindings.factory_id",
            "operations.job_request_bindings.job_id",
        ],
        ondelete="RESTRICT",
        name="fk_ora_source_binding",
        use_alter=True,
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
        name="fk_ora_source_finalization",
        use_alter=True,
    ),
    UniqueConstraint("organization_id", "factory_id", "source_job_id", name="uq_ora_source_job"),
    schema="optimization",
)

human_operational_approvals = Table(
    "human_operational_approvals",
    metadata,
    Column(
        "human_approval_id",
        UUID(as_uuid=True),
        nullable=False,
        server_default=text("gen_random_uuid()"),
    ),
    Column("organization_id", UUID(as_uuid=True), nullable=False),
    Column("factory_id", UUID(as_uuid=True), nullable=False),
    Column("opt_result_id", UUID(as_uuid=True), nullable=False),
    Column("decision_status", Text, nullable=False),
    Column(
        "approved_by_user_id",
        UUID(as_uuid=True),
        ForeignKey("identity.users.user_id", ondelete="RESTRICT", name="fk_hoa_user"),
        nullable=False,
    ),
    Column("approval_rationale", Text, nullable=False),
    Column("approval_signature_sha256", Text, nullable=False),
    Column("decided_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("organization_id", "opt_result_id", name="uq_hoa_res"),
    ForeignKeyConstraint(
        ["organization_id", "factory_id", "opt_result_id"],
        [
            "optimization.optimization_results_and_attestations.organization_id",
            "optimization.optimization_results_and_attestations.factory_id",
            "optimization.optimization_results_and_attestations.opt_result_id",
        ],
        ondelete="RESTRICT",
        name="fk_hoa_res",
    ),
    PrimaryKeyConstraint("human_approval_id", name="pk_human_operational_approvals"),
    schema="optimization",
)
