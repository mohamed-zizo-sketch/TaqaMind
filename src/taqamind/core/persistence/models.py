"""Secret-safe Pydantic persistence records for identity, tenancy, industrial data, and audit."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict


def validate_page_limit(limit: int) -> int:
    if limit <= 0 or limit > 100:
        raise ValueError("Pagination limit must be between 1 and 100.")
    return limit


class _FrozenRecord(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class UserAccountRecord(_FrozenRecord):
    user_id: UUID
    email_normalized: str
    display_name: str
    account_status: str
    mfa_enforced: bool
    created_at: datetime
    deleted_at: datetime | None = None


class OrganizationRecord(_FrozenRecord):
    organization_id: UUID
    slug: str
    display_name: str
    status: str
    isolation_tier: str
    kms_key_alias: str
    legal_hold_active: bool
    offboarding_state: str
    created_at: datetime
    updated_at: datetime


class AuthSessionRecord(_FrozenRecord):
    session_id: UUID
    user_id: UUID
    active_organization_id: UUID
    created_at: datetime
    last_seen_at: datetime
    expires_at: datetime
    revoked_at: datetime | None = None


class IssuedSession(_FrozenRecord):
    session: AuthSessionRecord
    raw_token: str

    def __repr__(self) -> str:
        return f"IssuedSession(session={self.session!r}, raw_token='***')"


class AuthTokenRecord(_FrozenRecord):
    token_id: UUID
    user_id: UUID
    organization_id: UUID | None
    token_purpose: str
    token_family_id: UUID | None
    expires_at: datetime
    consumed_at: datetime | None = None
    revoked_at: datetime | None = None
    created_at: datetime


class IssuedAuthToken(_FrozenRecord):
    token: AuthTokenRecord
    raw_token: str

    def __repr__(self) -> str:
        return f"IssuedAuthToken(token={self.token!r}, raw_token='***')"


class SessionContextClaims(_FrozenRecord):
    session_id: UUID
    user_id: UUID
    active_organization_id: UUID
    role_code: str


class FactoryRecord(_FrozenRecord):
    factory_id: UUID
    organization_id: UUID
    sector_code: str
    factory_code: str
    display_name: str
    timezone: str
    status: str
    created_at: datetime


class OrganizationRosterMember(_FrozenRecord):
    user_id: UUID
    email_normalized: str
    display_name: str
    account_status: str
    role_code: str
    membership_status: str


class UploadRecord(_FrozenRecord):
    upload_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    artifact_id: UUID
    uploaded_by_user_id: UUID
    sanitized_filename: str
    ingestion_status: str
    created_at: datetime


class DatasetRecord(_FrozenRecord):
    dataset_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    purpose: str
    display_name: str
    status: str
    created_at: datetime


class DatasetRevisionRecord(_FrozenRecord):
    revision_id: UUID
    organization_id: UUID
    factory_id: UUID
    dataset_id: UUID
    revision_number: int
    parent_revision_id: UUID | None
    upload_id: UUID
    artifact_id: UUID
    row_count: int
    canonical_content_sha256: str
    contract_sha256: str
    schema_fingerprint_sha256: str
    feature_identities_jsonb: list[Any]
    is_synthetic_reference: bool
    status: str
    created_at: datetime


class MappingApprovalRecord(_FrozenRecord):
    approval_id: UUID
    organization_id: UUID
    factory_id: UUID
    revision_id: UUID
    spec_sha256: str
    approval_status: str
    approved_by_user_id: UUID
    approved_at: datetime


class ValidationReadinessRecord(_FrozenRecord):
    validation_id: UUID
    organization_id: UUID
    factory_id: UUID
    revision_id: UUID
    readiness_status: str
    blocking_issue_count: int
    warning_count: int
    profile_summary_jsonb: dict[str, Any]
    evidence_artifact_id: UUID
    validated_at: datetime
    source_job_id: int | None = None
    published_by_worker_id: str | None = None
    published_fencing_token: int | None = None


class ObservedMeasurementRecord(_FrozenRecord):
    measurement_id: int
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    revision_id: UUID
    event_id: str
    observation_id: str
    metric_code: str
    measured_value: Decimal
    unit_code: str
    receipt_sha256: str
    is_synthetic_reference: bool
    measured_at: datetime
    created_at: datetime
    source_job_id: int | None = None
    published_by_worker_id: str | None = None
    published_fencing_token: int | None = None


class SubmittedObservationBatchRecord(_FrozenRecord):
    submission_batch_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    dataset_revision_id: UUID | None
    source_artifact_id: UUID
    submitted_by_user_id: UUID
    batch_label: str
    observation_payload_sha256: str
    row_count: int
    submission_notes_jsonb: dict[str, Any]
    submitted_at: datetime


class RecordLineageEventRecord(_FrozenRecord):
    lineage_id: int
    organization_id: UUID
    factory_id: UUID
    revision_id: UUID
    parent_revision_id: UUID | None
    record_canonical_id: str
    observation_id: str
    row_position: int
    record_sha256: str
    trust_status: str
    created_at: datetime
    source_job_id: int | None = None
    published_by_worker_id: str | None = None
    published_fencing_token: int | None = None


class ArtifactAdmissionHandle(_FrozenRecord):
    artifact_id: UUID
    storage_bucket: str
    storage_key: str
    storage_generation: int
    lifecycle_state: str


class ArtifactBlobRecord(_FrozenRecord):
    artifact_id: UUID
    organization_id: UUID
    factory_id: UUID | None
    artifact_scope: str
    content_sha256: str
    byte_size: int
    media_type: str
    storage_bucket: str
    storage_key: str
    storage_generation: int
    kms_key_ref: str
    classification: str
    scan_status: str
    scanner_attestation_sha256: str | None
    scanned_at: datetime | None
    scanned_by_role: str | None
    lifecycle_state: str
    deletion_fence_token: int
    legal_hold_count: int
    deleted_at: datetime | None
    created_at: datetime


class ArtifactDeletionLease(_FrozenRecord):
    artifact_id: UUID
    storage_bucket: str
    storage_key: str
    storage_generation: int
    deletion_fence_token: int


class AuditEventReceipt(_FrozenRecord):
    audit_event_id: int
    chain_seq: int
    event_sha256: str
    occurred_at: datetime


class AuditChainVerification(_FrozenRecord):
    verified: bool
    event_count: int
    first_broken_seq: int | None
    chain_tip_sha256: str


# =============================================================================
# DB-WP03: Operations, ML, Analytics, Optimization, and Integration Records
# =============================================================================
class DurableJobSubmission(_FrozenRecord):
    job_id: int
    status: str
    replayed: bool
    canonical_request_sha256: str


class ClaimedDurableJob(_FrozenRecord):
    job_id: int
    organization_id: UUID
    factory_id: UUID | None
    requested_by_user_id: UUID
    job_type: str
    payload_jsonb: dict[str, Any]
    fencing_token: int
    attempt_count: int
    lease_expires_at: datetime


class JobRequestBindingRecord(_FrozenRecord):
    organization_id: UUID
    factory_id: UUID | None
    job_id: int
    job_type: str
    request_kind: str
    requested_by_user_id: UUID
    sector_code: str | None
    process_code: str | None
    task_id: str | None
    training_run_id: UUID | None
    dataset_revision_id: UUID | None
    engineered_revision_id: UUID | None
    model_version_id: UUID | None
    prediction_id: UUID | None
    price_id: UUID | None
    tariff_id: UUID | None
    opt_request_id: UUID | None
    scenario_id: UUID | None
    operation_type: str | None
    workflow_id: UUID | None
    submission_batch_id: UUID | None
    measurement_revision_id: UUID | None
    supersedes_outcome_id: UUID | None
    expected_result_kinds: list[str]
    payload_sha256: str
    canonical_request_sha256: str
    created_at: datetime


class JobHeartbeatReceipt(_FrozenRecord):
    extended: bool
    cancel_requested: bool


class JobFinalizationHandle(_FrozenRecord):
    finalization_state: str
    organization_id: UUID
    factory_id: UUID
    expected_result_kinds: list[str]


class JobCommitReceipt(_FrozenRecord):
    job_status: str
    published_set_sha256: str


class JobFailureReceipt(_FrozenRecord):
    new_status: str
    rejected_stale: bool


class DurableJobRecord(_FrozenRecord):
    job_id: int
    organization_id: UUID
    factory_id: UUID | None
    job_type: str
    subject_id: UUID | None
    requested_by_user_id: UUID
    status: str
    priority: int
    idempotency_key: str
    payload_sha256: str
    fencing_token: int
    attempt_count: int
    max_attempts: int
    deadline_at: datetime
    cancel_requested_at: datetime | None
    result_digest_sha256: str | None
    result_artifact_id: UUID | None
    lease_expires_at: datetime | None
    locked_by_worker_id: str | None
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class TenantResourceQuotaRecord(_FrozenRecord):
    organization_id: UUID
    max_concurrent_jobs: int
    active_leased_jobs: int
    max_concurrent_ml_jobs: int
    max_concurrent_or_jobs: int
    max_upload_bytes: int
    max_storage_bytes: int
    api_rpm_limit: int
    updated_at: datetime


class TenantLifecycleRequestRecord(_FrozenRecord):
    lifecycle_request_id: UUID
    organization_id: UUID
    request_type: str
    target_user_id: UUID | None
    status: str
    requested_by_user_id: UUID
    approved_by_user_id: UUID | None
    export_artifact_id: UUID | None
    retention_deadline_at: datetime | None
    created_at: datetime
    completed_at: datetime | None


class PreprocessingSplitRecord(_FrozenRecord):
    split_id: UUID
    organization_id: UUID
    factory_id: UUID
    dataset_revision_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    split_strategy: str
    preparation_semantic_sha256: str
    split_manifest_artifact_id: UUID
    train_row_count: int
    val_row_count: int
    test_row_count: int
    leakage_checked: bool
    created_at: datetime


class TrainingRunRecord(_FrozenRecord):
    training_run_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    dataset_revision_id: UUID
    split_id: UUID
    requested_by_user_id: UUID
    status: str
    candidate_config_jsonb: dict[str, Any]
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class ModelVersionRecord(_FrozenRecord):
    model_version_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    version_number: int
    training_run_id: UUID
    training_dataset_revision_id: UUID
    split_id: UUID
    model_artifact_id: UUID
    contract_sha256: str
    implementation_sha256: str
    preparation_semantic_sha256: str
    status: str
    primary_metric_name: str
    primary_metric_value: Decimal
    metrics_jsonb: dict[str, Any]
    previous_model_version_id: UUID | None
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    created_at: datetime


class ActiveModelPointerRecord(_FrozenRecord):
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    active_model_version_id: UUID
    active_generation: int
    last_transition_id: int
    promoted_by_user_id: UUID
    promoted_at: datetime


class ModelRegistryTransitionReceipt(_FrozenRecord):
    transition_id: int
    active_generation: int
    replayed: bool


class PredictionExecutionRecord(_FrozenRecord):
    prediction_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    model_version_id: UUID
    request_revision_id: UUID
    engineered_revision_id: UUID
    issuer_id: str
    receipt_sha256: str
    payload_sha256: str
    canonical_payload_artifact_id: UUID
    is_synthetic_reference: bool
    row_count: int
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    issued_at: datetime


class PredictionRowDriftRecord(_FrozenRecord):
    prediction_row_id: int
    organization_id: UUID
    prediction_id: UUID
    observation_id: str
    row_position: int
    predicted_value: Decimal | None
    prediction_status: str
    drift_score: Decimal | None
    created_at: datetime


class MetricDefinitionRecord(_FrozenRecord):
    metric_def_id: UUID
    organization_id: UUID
    metric_code: str
    sector_code: str
    platform_module: str
    formula_version: str
    unit_code: str
    assumptions_jsonb: dict[str, Any]
    definition_sha256: str
    created_at: datetime


class ApprovedMaterialPriceRecord(_FrozenRecord):
    price_id: UUID
    organization_id: UUID
    factory_id: UUID
    material_code: str
    price_kind: str
    currency_code: str
    unit_price: Decimal
    unit_code: str
    effective_from: datetime | None
    effective_to: datetime | None
    policy_version: str
    content_sha256: str
    approved_by_user_id: UUID
    approved_at: datetime


class ApprovedEnergyTariffRecord(_FrozenRecord):
    tariff_id: UUID
    organization_id: UUID
    factory_id: UUID
    billing_scope: str
    tariff_mode: str
    currency_code: str
    rate_per_kwh: Decimal
    demand_charge: Decimal
    effective_from: datetime | None
    effective_to: datetime | None
    tariff_schedule_jsonb: dict[str, Any]
    content_sha256: str
    approved_by_user_id: UUID
    approved_at: datetime


class IndicativeFinancialOutcomeRecord(_FrozenRecord):
    outcome_id: UUID
    organization_id: UUID
    factory_id: UUID
    prediction_id: UUID
    platform_module: str
    accounting_scope: str
    price_id: UUID | None
    tariff_id: UUID | None
    currency_code: str
    indicative_amount: Decimal
    is_realized_savings: bool
    is_synthetic_reference: bool
    canonical_evidence_artifact_id: UUID
    evidence_sha256: str
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    as_of: datetime
    created_at: datetime


class ObservedFinancialOutcomeRecord(_FrozenRecord):
    observed_outcome_id: UUID
    organization_id: UUID
    factory_id: UUID
    platform_module: str
    accounting_scope: str
    measurement_revision_id: UUID
    price_id: UUID | None
    tariff_id: UUID | None
    currency_code: str
    approved_accounting_cost: Decimal
    period_from: datetime | None
    period_to: datetime | None
    supersedes_outcome_id: UUID | None
    canonical_evidence_artifact_id: UUID
    evidence_sha256: str
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    created_at: datetime


class MonitoringMatchRecord(_FrozenRecord):
    match_id: int
    organization_id: UUID
    factory_id: UUID
    prediction_id: UUID
    measurement_id: int
    observation_id: str
    predicted_value: Decimal
    observed_value: Decimal
    absolute_error: Decimal
    qualification_status: str
    monitoring_result_sha256: str
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    matched_at: datetime


class SolverPolicyRecord(_FrozenRecord):
    solver_policy_id: UUID
    organization_id: UUID
    solver_engine: str
    policy_version: str
    max_time_seconds: int
    mip_gap_tolerance: Decimal
    deterministic_seed: int
    policy_config_jsonb: dict[str, Any]
    policy_sha256: str
    is_active: bool
    created_at: datetime


class OptimizationRequestRecord(_FrozenRecord):
    opt_request_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    task_id: str
    operation_type: str
    requested_by_user_id: UUID
    status: str
    idempotency_key: str
    request_payload_sha256: str
    canonical_request_artifact_id: UUID
    created_at: datetime


class OptimizationScenarioRecord(_FrozenRecord):
    scenario_id: UUID
    organization_id: UUID
    factory_id: UUID
    opt_request_id: UUID
    solver_policy_id: UUID
    scenario_name: str
    problem_digest_sha256: str
    canonical_problem_artifact_id: UUID
    constraints_summary_jsonb: dict[str, Any]
    created_at: datetime


class OptimizationResultRecord(_FrozenRecord):
    opt_result_id: UUID
    organization_id: UUID
    factory_id: UUID
    opt_request_id: UUID
    scenario_id: UUID
    solver_status: str
    objective_value: Decimal | None
    effective_policy_consistent: bool
    operation_digest_sha256: str
    attestation_digest_sha256: str
    canonical_attestation_artifact_id: UUID
    is_approved_operational_decision: bool
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    created_at: datetime


class HumanOperationalApprovalRecord(_FrozenRecord):
    human_approval_id: UUID
    organization_id: UUID
    factory_id: UUID
    opt_result_id: UUID
    decision_status: str
    approved_by_user_id: UUID
    approval_rationale: str
    approval_signature_sha256: str
    decided_at: datetime


class IntegratedWorkflowRecord(_FrozenRecord):
    workflow_id: UUID
    organization_id: UUID
    factory_id: UUID
    sector_code: str
    process_code: str
    workflow_kind: str
    request_id: UUID
    status: str
    prediction_id: UUID | None
    indicative_outcome_id: UUID | None
    observed_outcome_id: UUID | None
    opt_result_id: UUID | None
    is_replayed: bool
    requested_by_user_id: UUID
    created_at: datetime
    completed_at: datetime | None


class WorkflowIdempotencyReservationRecord(_FrozenRecord):
    reservation_id: UUID
    organization_id: UUID
    factory_id: UUID
    workflow_kind: str
    scope_fingerprint_sha256: str
    idempotency_key: str
    request_sha256: str
    workflow_id: UUID | None
    reservation_state: str
    lease_expires_at: datetime
    created_at: datetime


class IntegratedDecisionEvidenceRecord(_FrozenRecord):
    evidence_id: UUID
    organization_id: UUID
    factory_id: UUID
    workflow_id: UUID
    dependency_binding_sha256: str
    projection_sha256: str
    economics_sha256: str
    evidence_sha256: str
    issuance_receipt_sha256: str
    canonical_evidence_artifact_id: UUID
    non_execution_attestation: bool
    source_job_id: int
    published_by_worker_id: str
    published_fencing_token: int
    issued_at: datetime
