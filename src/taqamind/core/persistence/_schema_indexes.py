"""SQLAlchemy definitions for indexes."""

from sqlalchemy import (
    Index,
    text,
)

from ._schema_analytics import (
    approved_energy_tariffs,
    approved_material_prices,
    indicative_financial_outcomes,
    monitoring_matches_and_corrections,
    observed_financial_outcomes,
)
from ._schema_integration import (
    integrated_workflows,
    workflow_idempotency_reservations,
)
from ._schema_ml import (
    model_registry_transitions,
    model_versions,
    prediction_executions,
    prediction_rows_and_drift,
    preprocessing_and_split_records,
    training_runs,
)
from ._schema_operations import (
    durable_job_attempts,
    durable_jobs,
    job_finalizations,
)
from ._schema_optimization import (
    optimization_requests,
    optimization_results_and_attestations,
    optimization_scenarios,
)

Index(
    "idx_prep_splits_org_rev",
    preprocessing_and_split_records.c.organization_id,
    preprocessing_and_split_records.c.factory_id,
    preprocessing_and_split_records.c.dataset_revision_id,
    preprocessing_and_split_records.c.task_id,
)

Index(
    "idx_prep_splits_artifact",
    preprocessing_and_split_records.c.organization_id,
    preprocessing_and_split_records.c.split_manifest_artifact_id,
)

Index(
    "idx_training_runs_org_scope_created",
    training_runs.c.organization_id,
    training_runs.c.factory_id,
    training_runs.c.task_id,
    training_runs.c.created_at.desc(),
    postgresql_include=["status", "dataset_revision_id", "split_id"],
)

Index(
    "idx_model_versions_registry_list",
    model_versions.c.organization_id,
    model_versions.c.factory_id,
    model_versions.c.sector_code,
    model_versions.c.process_code,
    model_versions.c.task_id,
    model_versions.c.version_number.desc(),
    postgresql_include=[
        "model_version_id",
        "status",
        "primary_metric_name",
        "primary_metric_value",
        "model_artifact_id",
        "source_job_id",
        "created_at",
    ],
)

Index(
    "idx_model_versions_artifact",
    model_versions.c.organization_id,
    model_versions.c.model_artifact_id,
)

Index(
    "idx_model_transitions_org_scope_time",
    model_registry_transitions.c.organization_id,
    model_registry_transitions.c.factory_id,
    model_registry_transitions.c.task_id,
    model_registry_transitions.c.occurred_at.desc(),
    model_registry_transitions.c.transition_id.desc(),
)

Index(
    "uq_mrt_promote_evidence_once",
    model_registry_transitions.c.organization_id,
    model_registry_transitions.c.comparison_evidence_artifact_id,
    unique=True,
    postgresql_where=text("action = 'promote'"),
)

Index(
    "uq_mrt_scope_generation",
    model_registry_transitions.c.organization_id,
    model_registry_transitions.c.factory_id,
    model_registry_transitions.c.sector_code,
    model_registry_transitions.c.process_code,
    model_registry_transitions.c.task_id,
    model_registry_transitions.c.resulting_generation,
    unique=True,
    postgresql_where=text("action IN ('promote', 'rollback')"),
)

Index(
    "idx_prediction_exec_org_factory_issued",
    prediction_executions.c.organization_id,
    prediction_executions.c.factory_id,
    prediction_executions.c.issued_at.desc(),
    prediction_executions.c.prediction_id.desc(),
    postgresql_include=[
        "sector_code",
        "process_code",
        "task_id",
        "model_version_id",
        "receipt_sha256",
        "is_synthetic_reference",
        "row_count",
        "source_job_id",
    ],
)

Index(
    "idx_prediction_exec_artifact",
    prediction_executions.c.organization_id,
    prediction_executions.c.canonical_payload_artifact_id,
)

Index(
    "idx_prediction_exec_model",
    prediction_executions.c.organization_id,
    prediction_executions.c.factory_id,
    prediction_executions.c.sector_code,
    prediction_executions.c.process_code,
    prediction_executions.c.task_id,
    prediction_executions.c.model_version_id,
)

Index(
    "idx_prediction_rows_org_pred_obs",
    prediction_rows_and_drift.c.organization_id,
    prediction_rows_and_drift.c.prediction_id,
    prediction_rows_and_drift.c.observation_id,
    postgresql_include=[
        "prediction_row_id",
        "row_position",
        "predicted_value",
        "prediction_status",
        "drift_score",
    ],
)

Index(
    "idx_material_prices_lookup",
    approved_material_prices.c.organization_id,
    approved_material_prices.c.factory_id,
    approved_material_prices.c.material_code,
    approved_material_prices.c.price_kind,
    approved_material_prices.c.effective_range,
    postgresql_using="gist",
    postgresql_ops={
        "organization_id": "extensions.gist_uuid_ops",
        "factory_id": "extensions.gist_uuid_ops",
        "material_code": "extensions.gist_text_ops",
        "price_kind": "extensions.gist_text_ops",
    },
)

Index(
    "idx_energy_tariffs_lookup",
    approved_energy_tariffs.c.organization_id,
    approved_energy_tariffs.c.factory_id,
    approved_energy_tariffs.c.billing_scope,
    approved_energy_tariffs.c.tariff_mode,
    approved_energy_tariffs.c.effective_range,
    postgresql_using="gist",
    postgresql_ops={
        "organization_id": "extensions.gist_uuid_ops",
        "factory_id": "extensions.gist_uuid_ops",
        "billing_scope": "extensions.gist_text_ops",
        "tariff_mode": "extensions.gist_text_ops",
    },
)

Index(
    "idx_indicative_outcomes_dashboard",
    indicative_financial_outcomes.c.organization_id,
    indicative_financial_outcomes.c.factory_id,
    indicative_financial_outcomes.c.platform_module,
    indicative_financial_outcomes.c.as_of.desc(),
    indicative_financial_outcomes.c.outcome_id.desc(),
    postgresql_include=[
        "indicative_amount",
        "currency_code",
        "is_realized_savings",
        "is_synthetic_reference",
        "prediction_id",
    ],
)

Index(
    "idx_observed_outcomes_dashboard",
    observed_financial_outcomes.c.organization_id,
    observed_financial_outcomes.c.factory_id,
    observed_financial_outcomes.c.platform_module,
    observed_financial_outcomes.c.created_at.desc(),
    observed_financial_outcomes.c.observed_outcome_id.desc(),
    postgresql_include=[
        "approved_accounting_cost",
        "currency_code",
        "measurement_revision_id",
        "supersedes_outcome_id",
    ],
)

Index(
    "idx_monitoring_matches_org_pred",
    monitoring_matches_and_corrections.c.organization_id,
    monitoring_matches_and_corrections.c.factory_id,
    monitoring_matches_and_corrections.c.prediction_id,
    monitoring_matches_and_corrections.c.matched_at.desc(),
)

Index(
    "idx_opt_requests_history",
    optimization_requests.c.organization_id,
    optimization_requests.c.factory_id,
    optimization_requests.c.created_at.desc(),
    optimization_requests.c.opt_request_id.desc(),
    postgresql_include=["operation_type", "sector_code", "process_code", "task_id", "status"],
)

Index(
    "idx_opt_scenarios_request",
    optimization_scenarios.c.organization_id,
    optimization_scenarios.c.factory_id,
    optimization_scenarios.c.opt_request_id,
)

Index(
    "idx_opt_results_request",
    optimization_results_and_attestations.c.organization_id,
    optimization_results_and_attestations.c.factory_id,
    optimization_results_and_attestations.c.opt_request_id,
    optimization_results_and_attestations.c.created_at.desc(),
    postgresql_include=[
        "solver_status",
        "objective_value",
        "is_approved_operational_decision",
        "attestation_digest_sha256",
    ],
)

Index(
    "idx_integrated_workflows_history",
    integrated_workflows.c.organization_id,
    integrated_workflows.c.factory_id,
    integrated_workflows.c.created_at.desc(),
    integrated_workflows.c.workflow_id.desc(),
    postgresql_include=[
        "workflow_kind",
        "sector_code",
        "process_code",
        "status",
        "is_replayed",
        "prediction_id",
        "opt_result_id",
    ],
)

Index(
    "idx_idempotency_reservations_expiry",
    workflow_idempotency_reservations.c.lease_expires_at,
    postgresql_where=text("reservation_state = 'reserved'"),
)

Index(
    "idx_durable_jobs_claim_queue",
    durable_jobs.c.priority.asc(),
    durable_jobs.c.available_at.asc(),
    durable_jobs.c.job_id.asc(),
    postgresql_where=text(
        "status IN ('queued', 'failed_retryable') AND cancel_requested_at IS NULL"
    ),
)

Index(
    "idx_durable_jobs_org_queued",
    durable_jobs.c.organization_id,
    durable_jobs.c.priority.asc(),
    durable_jobs.c.available_at.asc(),
    durable_jobs.c.job_id.asc(),
    postgresql_where=text(
        "status IN ('queued', 'failed_retryable') AND cancel_requested_at IS NULL"
    ),
)

Index(
    "idx_durable_jobs_lease_expiry",
    durable_jobs.c.lease_expires_at.asc(),
    postgresql_where=text("status IN ('leased', 'running')"),
)

Index(
    "idx_durable_job_attempts_org_job",
    durable_job_attempts.c.organization_id,
    durable_job_attempts.c.job_id,
    durable_job_attempts.c.attempt_number.desc(),
)

Index(
    "idx_durable_job_attempts_org_factory_job",
    durable_job_attempts.c.organization_id,
    durable_job_attempts.c.factory_id,
    durable_job_attempts.c.job_id,
    durable_job_attempts.c.attempt_id.desc(),
)

Index(
    "uq_job_finalizations_one_committed",
    job_finalizations.c.organization_id,
    job_finalizations.c.job_id,
    unique=True,
    postgresql_where=text("state = 'committed'"),
)
