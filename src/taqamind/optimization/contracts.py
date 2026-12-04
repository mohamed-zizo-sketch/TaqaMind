"""Production Pydantic v2 contracts for Shared Optimization Core (OR-WP02-B).

Adopted from accepted portable closure into src/taqamind/optimization/contracts.py.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_serializer,
    field_validator,
    model_validator,
)

from .canonical import canonical_sha256, canonicalize, decanonicalize, freeze_value

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
MAX_FEASIBILITY_TOL = 1e-3
MAX_INT_EXTRACTION_TOL = 1e-3


def _require_strict_finite_real(val: Any, field_name: str, *, allow_zero: bool) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{field_name} must be a strict finite real (got {type(val).__name__}).")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"{field_name} must be finite (got {val!r}).")
    if allow_zero:
        if fval < 0.0:
            raise ValueError(f"{field_name} must be >= 0 (got {fval}).")
    elif fval <= 0.0:
        raise ValueError(f"{field_name} must be > 0 (got {fval}).")
    return fval


def _require_strict_optional_int(val: Any, field_name: str, *, min_value: int) -> int | None:
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{field_name} must be a strict int (got {type(val).__name__}).")
    if val < min_value:
        raise ValueError(f"{field_name} must be >= {min_value} (got {val}).")
    return val


class MathFamily(StrEnum):
    ALLOCATION = "constrained_resource_and_production_allocation"
    SCHEDULING = "nonpreemptive_integer_tick_scheduling"


class NumericalPolicyId(StrEnum):
    DEC_1E12_1E18_EXACT = "DEC_1E12_1E18_EXACT"
    DEC_LP_1E7_TOL = "DEC_LP_1E7_TOL"
    INT_TICKS_V1 = "INT_TICKS_V1"
    IRON_KL_EXACT = "IRON_KL_EXACT"


class SolverCapability(StrEnum):
    CONTINUOUS_LP = "continuous_lp"
    FIXED_CHARGE_MILP = "fixed_charge_milp"
    DISCRETE_LOT_MILP = "discrete_lot_milp"
    EXACT_MIN_COST_FLOW = "exact_min_cost_flow"
    INTEGER_TICK_SCHEDULING = "integer_tick_scheduling"
    SHARED_CUMULATIVE_RESOURCE = "shared_cumulative_resource"


class ProvenanceOrigin(StrEnum):
    OBSERVED_INDUSTRIAL = "observed_industrial_input"
    QUALIFIED_PREDICTED = "qualified_predicted_input"
    HYPOTHETICAL_PLANNING = "hypothetical_planning_assumption"
    APPROVED_ECONOMIC = "approved_economic_parameter"
    EXPLICIT_SCENARIO = "explicit_scenario_variation"


class RequestAdmissionStatus(StrEnum):
    ADMITTED = "admitted"
    STRUCTURALLY_INVALID = "structurally_invalid"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"


class NativeTerminationStatus(StrEnum):
    NATIVE_OPTIMAL = "native_optimal"
    NATIVE_FEASIBLE = "native_feasible"
    INFEASIBLE = "infeasible"
    UNBOUNDED = "unbounded"
    TIMEOUT_WITH_CANDIDATE = "timeout_with_candidate"
    TIMEOUT_WITHOUT_CANDIDATE = "timeout_without_candidate"
    CANCELLED = "cancelled"
    EXECUTION_FAILURE = "execution_failure"


class CandidateExtractionStatus(StrEnum):
    EXTRACTED = "extracted"
    NUMERICAL_REJECTION = "numerical_rejection"
    NOT_AVAILABLE = "not_available"


class IndependentVerificationStatus(StrEnum):
    VERIFIED_FEASIBLE = "verified_feasible"
    CANDIDATE_REJECTED = "candidate_rejected"
    NOT_APPLICABLE = "not_applicable"


class ResultPublicationStatus(StrEnum):
    PUBLISHED = "published"
    WITHHELD = "withheld"


class OperationalApprovalStatus(StrEnum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVOKED = "revoked"
    SUPERSEDED = "superseded"


class _StrictFrozenModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


class NumericalPolicyDescriptor(_StrictFrozenModel):
    policy_id: NumericalPolicyId
    arithmetic_mode: NonEmptyStr
    feasibility_tol: float
    int_extraction_tol: float
    min_supported_demand: float | None = None
    max_scaled_qty: int | None = None
    max_scaled_obj: int | None = None
    sector_restriction_note: str = ""

    @field_validator("feasibility_tol", mode="before")
    @classmethod
    def _val_feas_tol(cls, v: Any) -> float:
        tol = _require_strict_finite_real(v, "feasibility_tol", allow_zero=True)
        if tol > MAX_FEASIBILITY_TOL:
            raise ValueError(f"feasibility_tol={tol} exceeds bound ({MAX_FEASIBILITY_TOL}).")
        return tol

    @field_validator("int_extraction_tol", mode="before")
    @classmethod
    def _val_int_tol(cls, v: Any) -> float:
        tol = _require_strict_finite_real(v, "int_extraction_tol", allow_zero=True)
        if tol > MAX_INT_EXTRACTION_TOL:
            raise ValueError(f"int_extraction_tol={tol} exceeds bound ({MAX_INT_EXTRACTION_TOL}).")
        return tol

    @model_validator(mode="after")
    def _check_policy_tol_compatibility(self) -> Self:
        exact_ids = {
            NumericalPolicyId.IRON_KL_EXACT,
            NumericalPolicyId.DEC_1E12_1E18_EXACT,
            NumericalPolicyId.INT_TICKS_V1,
        }
        if self.policy_id in exact_ids and self.feasibility_tol != 0.0:
            raise ValueError(f"Exact policy {self.policy_id} requires feasibility_tol == 0.0.")
        return self

    @field_validator("min_supported_demand", mode="before")
    @classmethod
    def _val_min_demand(cls, v: Any) -> float | None:
        if v is None:
            return None
        return _require_strict_finite_real(v, "min_supported_demand", allow_zero=False)

    @field_validator("max_scaled_qty", "max_scaled_obj", mode="before")
    @classmethod
    def _val_max_scaled(cls, v: Any) -> int | None:
        return _require_strict_optional_int(v, "max_scaled_bound", min_value=1)


class ObjectiveSpecification(_StrictFrozenModel):
    objective_id: NonEmptyStr
    formula_version: NonEmptyStr = "v1.0"
    sense: NonEmptyStr = "minimize"
    unit: NonEmptyStr
    priority_rank: int | None = None

    @field_validator("sense")
    @classmethod
    def _check_sense(cls, v: str) -> str:
        if v not in {"minimize", "maximize"}:
            raise ValueError(f"Unsupported objective sense: {v}")
        return v

    @field_validator("priority_rank", mode="before")
    @classmethod
    def _check_rank(cls, v: Any) -> int | None:
        return _require_strict_optional_int(v, "priority_rank", min_value=1)


class ConstraintConfiguration(_StrictFrozenModel):
    config_version: NonEmptyStr = "v1.0"
    enabled_constraints: tuple[NonEmptyStr, ...]
    release_applies_to: NonEmptyStr = "PROCESSING_ONLY"
    allow_signed_costs: bool = False

    @field_validator("release_applies_to")
    @classmethod
    def _check_release_mode(cls, v: str) -> str:
        if v not in {"PROCESSING_ONLY", "SETUP_AND_PROCESSING"}:
            raise ValueError(f"Unsupported release_applies_to: {v}")
        return v


class SolverConfigurationDescriptor(_StrictFrozenModel):
    """Requested solver configuration (distinct from actually applied config)."""

    solver_family: NonEmptyStr
    requested_time_limit_s: float = 10.0
    requested_mip_rel_gap: float = 0.0
    requested_threads: int | None = 1
    requested_seed: int | None = 42

    @field_validator("requested_time_limit_s", mode="before")
    @classmethod
    def _val_time_limit(cls, v: Any) -> float:
        return _require_strict_finite_real(v, "requested_time_limit_s", allow_zero=False)

    @field_validator("requested_mip_rel_gap", mode="before")
    @classmethod
    def _val_mip_gap(cls, v: Any) -> float:
        return _require_strict_finite_real(v, "requested_mip_rel_gap", allow_zero=True)

    @field_validator("requested_threads", mode="before")
    @classmethod
    def _val_threads(cls, v: Any) -> int | None:
        return _require_strict_optional_int(v, "requested_threads", min_value=1)

    @field_validator("requested_seed", mode="before")
    @classmethod
    def _val_seed(cls, v: Any) -> int | None:
        return _require_strict_optional_int(v, "requested_seed", min_value=0)


class InputProvenanceRecord(_StrictFrozenModel):
    """Records input provenance; caller flags NEVER prove actual authorization."""

    origin: ProvenanceOrigin
    external_authority_role: NonEmptyStr
    qualification_confirmed_externally: bool = False
    reference_id: str | None = None


class ScenarioDefinition(_StrictFrozenModel):
    """Scenario delta bound to a base parent_instance_digest (non-circular)."""

    scenario_id: NonEmptyStr
    parent_instance_digest: NonEmptyStr
    origin_tag: NonEmptyStr = "EXPLICIT_SCENARIO_VARIATION"
    parameter_deltas: Any
    scenario_digest: str = ""

    @field_validator("parameter_deltas", mode="before")
    @classmethod
    def _freeze_deltas(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("parameter_deltas")
    def _ser_deltas(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "scenario_id": self.scenario_id,
                "parent_instance_digest": self.parent_instance_digest,
                "origin_tag": self.origin_tag,
                "parameter_deltas": self.parameter_deltas,
            }
        )

    @model_validator(mode="after")
    def _seal_digest_after(self) -> Self:
        expected = self.compute_expected_digest()
        if self.scenario_digest and self.scenario_digest != expected:
            raise ValueError("Supplied scenario_digest does not match validated content.")
        object.__setattr__(self, "scenario_digest", expected)
        return self

    def model_copy(
        self, *, update: dict[str, Any] | None = None, deep: bool = False
    ) -> ScenarioDefinition:
        if not update:
            return self
        if "scenario_digest" in update:
            raise ValueError("Direct scenario_digest override is prohibited.")
        payload = self.to_canonical_dict()
        payload.pop("scenario_digest", None)
        merged = {**payload, **update}
        if "parameter_deltas" in update:
            merged["parameter_deltas"] = update["parameter_deltas"]
        else:
            merged["parameter_deltas"] = self.parameter_deltas
        return ScenarioDefinition.model_validate(merged)

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "parent_instance_digest": self.parent_instance_digest,
            "origin_tag": self.origin_tag,
            "parameter_deltas": canonicalize(self.parameter_deltas),
            "scenario_digest": self.scenario_digest,
        }

    def to_canonical_json(self) -> str:
        return json.dumps(
            self.to_canonical_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False
        )

    @classmethod
    def from_canonical_json(cls, raw: str) -> ScenarioDefinition:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Canonical ScenarioDefinition JSON must be an object.")
        if "parameter_deltas" in data:
            data["parameter_deltas"] = decanonicalize(data["parameter_deltas"])
        return cls.model_validate(data)


class OptimizationProblemDefinition(_StrictFrozenModel):
    problem_id: NonEmptyStr
    sector: NonEmptyStr
    family: MathFamily
    schema_version: NonEmptyStr = "v1.0"
    quantity_basis: NonEmptyStr
    supported_objectives: tuple[NonEmptyStr, ...]
    description: NonEmptyStr


class OptimizationFormulationDefinition(_StrictFrozenModel):
    """Formulation definition with authoritative mandatory constraints & capabilities."""

    formulation_id: NonEmptyStr
    problem_id: NonEmptyStr
    formulation_version: NonEmptyStr
    family: MathFamily
    variant: NonEmptyStr
    supported_numerical_policies: tuple[NumericalPolicyId, ...]
    mandatory_capabilities: tuple[SolverCapability, ...] = ()
    alternative_capability_groups: tuple[tuple[SolverCapability, ...], ...] = ()
    required_payload_keys: tuple[NonEmptyStr, ...]
    mandatory_constraints: tuple[NonEmptyStr, ...] = ()
    optional_supported_constraints: tuple[NonEmptyStr, ...] = ()
    sector_extensions: tuple[NonEmptyStr, ...] = ()


class OptimizationInstance(_StrictFrozenModel):
    """Deeply immutable content-addressed mathematical instance."""

    instance_id: NonEmptyStr
    schema_version: NonEmptyStr = "v1.0"
    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    unit_declarations: Any
    constraint_config: ConstraintConfiguration
    parameters: Any
    provenance: tuple[InputProvenanceRecord, ...]
    scenario_id: NonEmptyStr | None = None
    parent_instance_digest: NonEmptyStr | None = None
    scenario_digest: NonEmptyStr | None = None
    instance_digest: str = ""
    provenance_digest: str = ""

    @field_validator("unit_declarations", "parameters", mode="before")
    @classmethod
    def _freeze_payload(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("unit_declarations", "parameters")
    def _ser_payload(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        content = {
            "schema_version": self.schema_version,
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "numerical_policy_id": self.numerical_policy_id.value,
            "unit_declarations": self.unit_declarations,
            "constraint_config": self.constraint_config.model_dump(),
            "parameters": self.parameters,
            "scenario_id": self.scenario_id,
            "parent_instance_digest": self.parent_instance_digest,
            "scenario_digest": self.scenario_digest,
        }
        return canonical_sha256(content)

    def compute_expected_provenance_digest(self) -> str:
        records = [
            {
                "origin": p.origin.value,
                "external_authority_role": p.external_authority_role,
                "qualification_confirmed_externally": p.qualification_confirmed_externally,
                "reference_id": p.reference_id,
            }
            for p in self.provenance
        ]
        return canonical_sha256({"provenance": records})

    @model_validator(mode="after")
    def _seal_digests_after(self) -> Self:
        expected_inst = self.compute_expected_digest()
        if self.instance_digest and self.instance_digest != expected_inst:
            raise ValueError("Supplied instance_digest does not match validated content.")
        expected_prov = self.compute_expected_provenance_digest()
        if self.provenance_digest and self.provenance_digest != expected_prov:
            raise ValueError("Supplied provenance_digest does not match validated provenance.")
        object.__setattr__(self, "instance_digest", expected_inst)
        object.__setattr__(self, "provenance_digest", expected_prov)
        return self

    def model_copy(
        self, *, update: dict[str, Any] | None = None, deep: bool = False
    ) -> OptimizationInstance:
        """Revalidate and recompute digests on any supported copy update."""
        if not update:
            return self
        if "instance_digest" in update or "provenance_digest" in update:
            raise ValueError("Direct digest override via model_copy is prohibited.")
        base: dict[str, Any] = {
            "instance_id": self.instance_id,
            "schema_version": self.schema_version,
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "numerical_policy_id": self.numerical_policy_id,
            "unit_declarations": self.unit_declarations,
            "constraint_config": self.constraint_config,
            "parameters": self.parameters,
            "provenance": self.provenance,
            "scenario_id": self.scenario_id,
            "parent_instance_digest": self.parent_instance_digest,
            "scenario_digest": self.scenario_digest,
        }
        base.update(update)
        return OptimizationInstance.model_validate(base)

    def to_canonical_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "schema_version": self.schema_version,
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "numerical_policy_id": self.numerical_policy_id.value,
            "unit_declarations": canonicalize(self.unit_declarations),
            "constraint_config": self.constraint_config.model_dump(),
            "parameters": canonicalize(self.parameters),
            "provenance": [p.model_dump(mode="json") for p in self.provenance],
            "scenario_id": self.scenario_id,
            "parent_instance_digest": self.parent_instance_digest,
            "scenario_digest": self.scenario_digest,
            "instance_digest": self.instance_digest,
            "provenance_digest": self.provenance_digest,
        }

    def to_canonical_json(self) -> str:
        return json.dumps(
            self.to_canonical_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False
        )

    @classmethod
    def from_canonical_json(cls, raw: str) -> OptimizationInstance:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Canonical OptimizationInstance JSON must be an object.")
        if "unit_declarations" in data:
            data["unit_declarations"] = decanonicalize(data["unit_declarations"])
        if "parameters" in data:
            data["parameters"] = decanonicalize(data["parameters"])
        return cls.model_validate(data)


class OptimizationExecutionRequest(_StrictFrozenModel):
    """Execution request binding objective & solver config separately from instance."""

    request_id: UUID = Field(default_factory=uuid4)
    app_job_id: NonEmptyStr
    instance_digest: NonEmptyStr
    objective_spec: ObjectiveSpecification
    solver_config: SolverConfigurationDescriptor
    factory_id: NonEmptyStr
    requested_by: NonEmptyStr
    created_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))

    def to_canonical_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_canonical_json(cls, raw: str) -> OptimizationExecutionRequest:
        return cls.model_validate_json(raw)


class OperationalDecisionEvent(_StrictFrozenModel):
    """Separate append-only governance event; never mutates historical receipts."""

    event_id: UUID = Field(default_factory=uuid4)
    receipt_id: NonEmptyStr
    decision_status: OperationalApprovalStatus
    actor_role: NonEmptyStr
    reason: NonEmptyStr
    supersedes_receipt_id: str | None = None
    recorded_at_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))


def derive_scenario_instance(
    base_instance: OptimizationInstance,
    scenario: ScenarioDefinition,
    *,
    derived_instance_id: str | None = None,
) -> OptimizationInstance:
    """Deterministically derive a scenario instance from parent + authorized deltas."""
    if base_instance.scenario_id is not None:
        raise ValueError("Nested scenario derivation from a scenario instance is prohibited.")
    if base_instance.instance_digest != base_instance.compute_expected_digest():
        raise ValueError("Parent base_instance digest integrity check failed.")
    if scenario.scenario_digest != scenario.compute_expected_digest():
        raise ValueError("ScenarioDefinition digest integrity check failed.")
    if scenario.parent_instance_digest != base_instance.instance_digest:
        raise ValueError("ScenarioDefinition parent_instance_digest does not match base_instance.")
    if not isinstance(scenario.parameter_deltas, Mapping):
        raise ValueError("scenario.parameter_deltas must be a mapping.")
    if not isinstance(base_instance.parameters, Mapping):
        raise ValueError("base_instance.parameters must be a mapping.")

    merged: dict[str, Any] = dict(base_instance.parameters)
    for k, delta_val in scenario.parameter_deltas.items():
        if k not in merged:
            raise ValueError(f"Unsupported scenario delta key not present in base: {k}")
        base_val = merged[k]
        if isinstance(base_val, Mapping) and isinstance(delta_val, Mapping):
            sub = dict(base_val)
            sub.update(delta_val)
            merged[k] = sub
        else:
            merged[k] = delta_val

    target_id = derived_instance_id or f"{base_instance.instance_id}::{scenario.scenario_id}"
    return OptimizationInstance(
        instance_id=target_id,
        schema_version=base_instance.schema_version,
        formulation_id=base_instance.formulation_id,
        formulation_version=base_instance.formulation_version,
        numerical_policy_id=base_instance.numerical_policy_id,
        unit_declarations=base_instance.unit_declarations,
        constraint_config=base_instance.constraint_config,
        parameters=merged,
        provenance=base_instance.provenance,
        scenario_id=scenario.scenario_id,
        parent_instance_digest=base_instance.instance_digest,
        scenario_digest=scenario.scenario_digest,
    )
