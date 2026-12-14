"""SQLAlchemy metadata for the deployed persistence foundation and DB-WP02/DB-WP03 schemas."""

# Keep table registration in migration order. Re-exports preserve the public schema API.
# isort: off
from ._schema_base import (
    DOMAIN_SCHEMAS as DOMAIN_SCHEMAS,
    XID8 as XID8,
    metadata as metadata,
)
from ._schema_identity import (
    context_signing_keys as context_signing_keys,
    capability_registry as capability_registry,
    organizations as organizations,
    factories as factories,
    scientific_catalog_processes as scientific_catalog_processes,
    scientific_catalog_tasks as scientific_catalog_tasks,
    factory_enabled_processes as factory_enabled_processes,
    system_role_templates as system_role_templates,
    system_role_template_permissions as system_role_template_permissions,
    users as users,
    user_credentials as user_credentials,
    roles as roles,
    role_permissions as role_permissions,
    organization_memberships as organization_memberships,
    factory_access_grants as factory_access_grants,
    auth_sessions as auth_sessions,
    auth_tokens as auth_tokens,
)
from ._schema_industrial import (
    artifact_blobs as artifact_blobs,
    upload_records as upload_records,
    datasets as datasets,
    dataset_revisions as dataset_revisions,
    dataset_revision_status_events as dataset_revision_status_events,
    mapping_and_unit_approvals as mapping_and_unit_approvals,
    validation_and_readiness_records as validation_and_readiness_records,
    record_lineage_events as record_lineage_events,
    observed_measurements as observed_measurements,
)
from ._schema_audit import (
    audit_chain_heads as audit_chain_heads,
    security_audit_events as security_audit_events,
    audit_export_checkpoints as audit_export_checkpoints,
    legal_hold_records as legal_hold_records,
)
from ._schema_ml import (
    submitted_observation_batches as submitted_observation_batches,
    preprocessing_and_split_records as preprocessing_and_split_records,
    training_runs as training_runs,
    model_versions as model_versions,
    active_model_pointers as active_model_pointers,
    model_registry_transitions as model_registry_transitions,
    prediction_executions as prediction_executions,
    prediction_rows_and_drift as prediction_rows_and_drift,
)
from ._schema_analytics import (
    metric_definitions as metric_definitions,
    approved_material_prices as approved_material_prices,
    approved_energy_tariffs as approved_energy_tariffs,
    indicative_financial_outcomes as indicative_financial_outcomes,
    observed_financial_outcomes as observed_financial_outcomes,
    monitoring_matches_and_corrections as monitoring_matches_and_corrections,
)
from ._schema_optimization import (
    optimization_requests as optimization_requests,
    solver_policies as solver_policies,
    optimization_scenarios as optimization_scenarios,
    optimization_results_and_attestations as optimization_results_and_attestations,
    human_operational_approvals as human_operational_approvals,
)
from ._schema_integration import (
    integrated_workflows as integrated_workflows,
    workflow_idempotency_reservations as workflow_idempotency_reservations,
    integrated_decision_evidence as integrated_decision_evidence,
)
from ._schema_operations import (
    result_kind_registry as result_kind_registry,
    job_type_registry as job_type_registry,
    durable_jobs as durable_jobs,
    job_request_bindings as job_request_bindings,
    job_finalizations as job_finalizations,
    job_finalization_results as job_finalization_results,
    durable_job_attempts as durable_job_attempts,
    tenant_resource_quotas as tenant_resource_quotas,
    tenant_lifecycle_requests as tenant_lifecycle_requests,
)
from . import _schema_indexes as _schema_indexes
from ._schema_publication import (
    lineage_manifests_v1 as lineage_manifests_v1,
    scientific_publications_v2 as scientific_publications_v2,
    scientific_members_v2 as scientific_members_v2,
    scientific_worker_attempts as scientific_worker_attempts,
    scientific_worker_artifacts as scientific_worker_artifacts,
)
# isort: on
