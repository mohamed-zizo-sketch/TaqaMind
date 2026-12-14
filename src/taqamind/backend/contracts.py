"""Public API representations shared by application and transport."""

from __future__ import annotations

from datetime import UTC
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_serializer,
    model_validator,
)

Label = Annotated[str, StringConstraints(min_length=1, max_length=160)]
Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Mode = Literal["production", "academic_demo"]
UTCDateTime = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Session(Contract):
    user_id: UUID
    display_name: Label
    expires_at: UTCDateTime
    csrf_token: Annotated[str, StringConstraints(min_length=32, max_length=512)]


class Login(Contract):
    identifier: Annotated[str, StringConstraints(min_length=1, max_length=254)]
    password: SecretStr = Field(min_length=1, max_length=1024)
    organization_id: UUID | None = Field(
        default=None,
        description="Required for PostgreSQL-backed login; binds the active organization.",
    )


class Organization(Contract):
    organization_id: UUID
    name: Label
    mode: Mode


class Factory(Contract):
    can_prepare: bool = False
    factory_id: UUID
    organization_id: UUID
    name: Label
    sector: Label
    mode: Mode


class Page[T](Contract):
    items: tuple[T, ...] = Field(max_length=100)
    next_cursor: str | None


class Task(Contract):
    sector: Label
    process: Label
    task_id: Label
    contract_version: Label
    contract_fingerprint: Digest
    target_unit: Label | None
    target_confirmation: Label
    mapping_targets: dict[str, str | None] = Field(default_factory=dict)
    production_execution: Literal["unavailable_pending_authority"]
    academic_demo_available: bool


class ColumnCandidate(Contract):
    field: str
    unit: str | None
    reason: Literal["spelling", "wording"]


class Dataset(Contract):
    review_candidates: dict[str, ColumnCandidate] = Field(default_factory=dict)
    dataset_id: UUID
    latest_revision_id: UUID
    task_id: Label
    filename: Label
    process_code: str | None = None
    source_columns: tuple[Label, ...] = ()
    mapping_memory: dict[str, Literal["remembered","conflict","unit_conflict"]] = Field(default_factory=dict)
    previous_units: dict[str,str] = Field(default_factory=dict)
    mapping_purpose: Literal["training", "prediction"] | None = None
    required_mapping_fields: tuple[str, ...] = ()
    unit_suggestions: dict[str,str] = Field(default_factory=dict)
    mapping_suggestions: dict[str, str] = Field(default_factory=dict)
    synthetic_reference: bool | None = None
    mode: Mode


class DatasetRevision(Contract):
    revision_id: UUID
    dataset_id: UUID
    content_sha256: Digest
    created_at: UTCDateTime
    mode: Mode


class ReadinessResult(Contract):
    revision_id: UUID
    assessed_revision_id: UUID
    engine_status: Literal["ready", "limited", "blocked"]
    mode: Mode


class ModelInfo(Contract):
    model_id: UUID
    task_id: Label
    contract_fingerprint: Digest
    feature_specification_fingerprint: Digest | None
    preparation_semantic_fingerprint: Digest | None = None
    model_status: Label | None = None
    qualification: Label
    mode: Mode


class ModelActivationCommand(Contract):
    operation_id: UUID
    expected_generation: Literal[0]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024)]


class ModelActivation(Contract):
    model_id: UUID
    transition_id: Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
    active_generation: int = Field(ge=1)
    replayed: bool
    comparison_sha256: Digest


class MappingCommand(Contract):
    target_confirmation: Literal["bakery_batch_waste_kg_v1"] | None = None
    confirmed_source_columns: tuple[Label, ...] = Field(default=(), max_length=128)
    source_units: dict[Label, Label] = Field(default_factory=dict, max_length=128)
    column_overrides: dict[Label, Label] = Field(default_factory=dict, max_length=128)


class MappingDecision(Contract):
    approval_id: UUID
    revision_id: UUID
    spec_sha256: Digest
    approved_at: UTCDateTime


class ReviewCommand(Contract):
    evidence_sha256: Digest
    decision: Literal["approved", "rejected", "deferred"]
    rationale: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1400)
    ]


class OperationalReview(Contract):
    review_id: UUID
    workflow_id: UUID
    opt_result_id: UUID
    decision: Literal["approved", "rejected", "deferred"]
    evidence_sha256: Digest


class JobCommand(Contract):
    kind: Literal[
        "dataset_readiness",
        "training",
        "prediction",
        "optimization",
        "valuation",
        "integrated_decision",
    ]
    task_id: Label
    dataset_revision_id: UUID | None = None
    model_id: UUID | None = None
    scenario_id: UUID | None = None
    mapping_approval_id: UUID | None = None
    prediction_id: UUID | None = None
    price_id: UUID | None = None

    @model_validator(mode="after")
    def require_exact_references(self) -> JobCommand:
        expected = {
            "dataset_readiness": (True, False, False),
            "training": (True, False, False),
            "prediction": (True, True, False),
            "optimization": (False, False, True),
            "valuation": (False, False, False),
            "integrated_decision": (False, False, True),
        }[self.kind]
        present = (
            self.dataset_revision_id is not None,
            self.model_id is not None,
            self.scenario_id is not None,
        )
        economic_references = (self.prediction_id is not None, self.price_id is not None)
        allows_economics = self.kind in {"valuation", "integrated_decision"}
        valid_economics = economic_references == (allows_economics, allows_economics)
        if self.kind == "integrated_decision" and economic_references == (False, False):
            valid_economics = True
        if (
            not valid_economics
            or present != expected
            or (
                self.mapping_approval_id is not None
                and self.kind not in {"dataset_readiness", "training", "prediction"}
            )
        ):
            raise ValueError("Incorrect references for the requested operation")
        return self


class JobResultLink(Contract):
    result_kind: Label
    result_id: UUID
    content_sha256: Digest


class JobStatus(Contract):
    job_id: UUID
    state: Label = Field(description="Exact state identifier supplied by accepted DB-WP03.")
    result_id: UUID | None = Field(
        description="The authoritative result when exactly one was committed."
    )
    results: tuple[JobResultLink, ...] = ()
    updated_at: UTCDateTime


class PredictionRow(Contract):
    new_observation: bool | None = None
    observation_id: UUID | Label | None
    row_position: int | None = Field(ge=0)
    value: float | None
    unit: Label
    status: Label


class PredictionResult(Contract):
    prediction_id: UUID
    model_id: UUID
    revision_id: UUID
    contract_fingerprint: Digest
    feature_specification_fingerprint: Digest | None
    qualification: Label
    batch_status: Label
    rows: tuple[PredictionRow, ...] = Field(max_length=100)
    next_cursor: str | None = None
    mode: Mode


class Money(Contract):
    amount: Decimal
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]

    @field_serializer("amount", when_used="json", return_type=str)
    def serialize_amount(self, value: Decimal) -> str:
        return format(value, "f")


class FinancialResult(Contract):
    prediction_id: UUID
    status: Label
    origin: Label
    qualification: Label
    indicative_amount: Money | None
    mode: Mode


class OptimizationResult(Contract):
    result_id: UUID
    formulation_id: Label | None
    operation_digest: Digest
    result_digest: Digest | None
    attestation_digest: Digest | None = None
    solver_status: Label | None = None
    objective_value: Decimal | None = None
    native_termination: tuple[Label, ...]
    decision_standing: Label
    objective: Money | None
    approval_required: bool
    mode: Mode


class IntegratedResult(Contract):
    result_id: UUID
    prediction_id: UUID
    optimization_result_id: UUID
    evidence_digest: Digest
    customer_evidence_digest: Digest | None
    status: Label
    approval_required: bool
    mode: Mode
