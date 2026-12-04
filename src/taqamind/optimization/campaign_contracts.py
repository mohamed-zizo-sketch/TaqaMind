"""Controlled Multi-Objective & Finite-Scenario Robust Campaign Contracts (OR-WP06).

Defines deeply immutable, content-addressed Pydantic v2 contracts for:
- Campaign-level resource budgets (max subproblems, total wall-clock limit,
  per-solve limit, max scenarios, max epsilon samples, threads, seed, MIP gap).
- Subproblem execution provenance and explicit optimality qualification
  (proven optimal vs within tolerance vs feasible incumbent only).
- Lexicographic and epsilon-constraint multi-objective trade-off campaigns,
  Pareto dominance classification, and independent multi-objective verification.
- Finite-scenario robust optimization (minimax worst-case and minimax regret),
  scenario compatibility, independently verified scenario reference optima,
  shared-decision multi-scenario evaluation, and independent robust verification.

Never grants operational approval (`is_approved_for_execution` is always False)
and never claims global Pareto completeness from finite sampled sets.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from .canonical import canonical_sha256, canonicalize, freeze_value
from .contracts import (
    NativeTerminationStatus,
    NonEmptyStr,
    NumericalPolicyId,
    ObjectiveSpecification,
    ResultPublicationStatus,
)
from .execution_contracts import OptimizationExecutionReceipt
from .verification_contracts import CandidateSolution

MAX_CAMPAIGN_SUBPROBLEMS = 500
MAX_CAMPAIGN_SCENARIOS = 200
MAX_CAMPAIGN_EPSILON_SAMPLES = 200


def _strict_pos_real(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a strict finite real (got {type(val).__name__}).")
    f = float(val)
    if not math.isfinite(f) or f <= 0.0:
        raise ValueError(f"{name} must be finite and > 0 (got {val!r}).")
    return f


def _strict_nonneg_real(val: Any, name: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a strict finite real (got {type(val).__name__}).")
    f = float(val)
    if not math.isfinite(f) or f < 0.0:
        raise ValueError(f"{name} must be finite and >= 0 (got {val!r}).")
    return f


def _strict_bounded_int(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be a strict int (got {type(val).__name__}).")
    if val < lo or val > hi:
        raise ValueError(f"{name} must be in [{lo}, {hi}] (got {val}).")
    return val


class CampaignStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL_BUDGET_EXHAUSTED = "partial_budget_exhausted"
    INFEASIBLE = "infeasible"
    FAILED = "failed"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    INVALID_REQUEST = "invalid_request"


class OptimalityQualification(StrEnum):
    SOLVER_PROVEN_OPTIMAL = "solver_proven_optimal"
    OPTIMAL_WITHIN_TOLERANCE = "optimal_within_tolerance"
    FEASIBLE_INCUMBENT_ONLY = "feasible_incumbent_only"
    NOT_AVAILABLE = "not_available"


class ParetoCoverageClaim(StrEnum):
    EVALUATED_SET_NON_DOMINATED_ONLY = "evaluated_set_non_dominated_only"
    NOT_APPLICABLE = "not_applicable"


class RobustMode(StrEnum):
    MINIMAX_COST = "minimax_cost"
    MINIMAX_REGRET = "minimax_regret"


class ReferenceOptimumAuthorityMode(StrEnum):
    TRUSTED_HOST_VERIFIED = "trusted_host_verified"
    CALLER_SUPPLIED_DIAGNOSTIC_ONLY = "caller_supplied_diagnostic_only"
    NOT_APPLICABLE = "not_applicable"


class _FrozenCampaignModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


class CampaignResourceBudget(_FrozenCampaignModel):
    """Explicit campaign-level execution budget enforced before every subproblem."""

    max_subproblems: int = 20
    total_campaign_time_limit_s: float = 30.0
    per_solve_time_limit_s: float = 10.0
    max_scenarios: int = 25
    max_epsilon_samples: int = 25
    requested_threads: int | None = 1
    requested_seed: int | None = 42
    requested_mip_rel_gap: float = 0.0

    @field_validator("max_subproblems", mode="before")
    @classmethod
    def _val_max_sub(cls, v: Any) -> int:
        return _strict_bounded_int(v, "max_subproblems", 1, MAX_CAMPAIGN_SUBPROBLEMS)

    @field_validator("max_scenarios", mode="before")
    @classmethod
    def _val_max_scn(cls, v: Any) -> int:
        return _strict_bounded_int(v, "max_scenarios", 1, MAX_CAMPAIGN_SCENARIOS)

    @field_validator("max_epsilon_samples", mode="before")
    @classmethod
    def _val_max_eps(cls, v: Any) -> int:
        return _strict_bounded_int(v, "max_epsilon_samples", 1, MAX_CAMPAIGN_EPSILON_SAMPLES)

    @field_validator("total_campaign_time_limit_s", "per_solve_time_limit_s", mode="before")
    @classmethod
    def _val_time_limits(cls, v: Any) -> float:
        return _strict_pos_real(v, "time_limit_s")

    @field_validator("requested_mip_rel_gap", mode="before")
    @classmethod
    def _val_mip_gap(cls, v: Any) -> float:
        return _strict_nonneg_real(v, "requested_mip_rel_gap")

    @field_validator("requested_threads", mode="before")
    @classmethod
    def _val_threads(cls, v: Any) -> int | None:
        if v is None:
            return None
        return _strict_bounded_int(v, "requested_threads", 1, 128)

    @field_validator("requested_seed", mode="before")
    @classmethod
    def _val_seed(cls, v: Any) -> int | None:
        if v is None:
            return None
        return _strict_bounded_int(v, "requested_seed", 0, 2**31 - 1)


class SubproblemExecutionRecord(_FrozenCampaignModel):
    """Preserved evidence record for a single subproblem solve inside a campaign."""

    subproblem_label: NonEmptyStr
    objective_id: NonEmptyStr
    objective_sense: NonEmptyStr
    applied_objective_caps: Any = None
    applied_objective_floors: Any = None
    applied_time_limit_s: float
    receipt: OptimizationExecutionReceipt
    optimality_qualification: OptimalityQualification
    candidate_digest: str | None = None
    verification_report_digest: str | None = None
    recomputed_objectives: Any = None
    errors: tuple[str, ...] = ()

    @field_validator(
        "applied_objective_caps",
        "applied_objective_floors",
        "recomputed_objectives",
        mode="before",
    )
    @classmethod
    def _freeze_maps(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer(
        "applied_objective_caps",
        "applied_objective_floors",
        "recomputed_objectives",
    )
    def _ser_maps(self, v: Any) -> Any:
        return canonicalize(v)


class ParetoCandidateRecord(_FrozenCampaignModel):
    """Single evaluated candidate with explicit multi-objective dominance labels."""

    candidate_label: NonEmptyStr
    candidate_digest: str | None = None
    subproblem_label: str | None = None
    objective_vector: Any
    objective_units: Any
    is_non_dominated: bool
    dominated_by: tuple[str, ...] = ()
    duplicate_of: str | None = None
    optimality_qualification: OptimalityQualification = OptimalityQualification.NOT_AVAILABLE
    verified_feasible: bool = True

    @field_validator("objective_vector", "objective_units", mode="before")
    @classmethod
    def _freeze_vec(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("objective_vector", "objective_units")
    def _ser_vec(self, v: Any) -> Any:
        return canonicalize(v)


class MultiObjectiveVerificationReport(_FrozenCampaignModel):
    """Independent verification summary for a multi-objective campaign."""

    verified: bool
    instance_digest: NonEmptyStr
    checked_candidates: int
    checked_non_dominated: int
    dominance_consistent: bool
    bounds_consistent: bool
    optimality_claims_consistent: bool
    coverage_claims_consistent: bool
    errors: tuple[str, ...] = ()
    report_digest: str = ""

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "verified": self.verified,
                "instance_digest": self.instance_digest,
                "checked_candidates": self.checked_candidates,
                "checked_non_dominated": self.checked_non_dominated,
                "dominance_consistent": self.dominance_consistent,
                "bounds_consistent": self.bounds_consistent,
                "optimality_claims_consistent": self.optimality_claims_consistent,
                "coverage_claims_consistent": self.coverage_claims_consistent,
                "errors": list(self.errors),
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        expected = self.compute_expected_digest()
        if self.report_digest and self.report_digest != expected:
            raise ValueError(
                "Supplied report_digest does not match MultiObjectiveVerificationReport."
            )
        object.__setattr__(self, "report_digest", expected)
        return self


class LexicographicOptimizationResult(_FrozenCampaignModel):
    """Authoritative result contract for a lexicographic optimization campaign."""

    campaign_id: UUID = Field(default_factory=uuid4)
    instance_digest: NonEmptyStr
    ordered_objectives: tuple[ObjectiveSpecification, ...]
    status: CampaignStatus
    publication_status: ResultPublicationStatus
    subproblems: tuple[SubproblemExecutionRecord, ...] = ()
    final_candidate: CandidateSolution | None = None
    final_objective_vector: Any = None
    optimality_qualification: OptimalityQualification = OptimalityQualification.NOT_AVAILABLE
    lexicographic_optimality_proven: bool = False
    is_approved_for_execution: bool = False
    contains_simulated_fault_evidence: bool = False
    budget_used_subproblems: int = 0
    budget_elapsed_s: float = 0.0
    verification_report: MultiObjectiveVerificationReport | None = None
    errors: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    result_digest: str = ""

    @field_validator("final_objective_vector", mode="before")
    @classmethod
    def _freeze_vec(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("final_objective_vector")
    def _ser_vec(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "campaign_id": str(self.campaign_id),
                "instance_digest": self.instance_digest,
                "ordered_objectives": [o.model_dump() for o in self.ordered_objectives],
                "status": self.status.value,
                "publication_status": self.publication_status.value,
                "subproblem_receipts": [s.receipt.receipt_digest for s in self.subproblems],
                "final_candidate_digest": (
                    self.final_candidate.candidate_digest if self.final_candidate else None
                ),
                "final_objective_vector": self.final_objective_vector,
                "optimality_qualification": self.optimality_qualification.value,
                "lexicographic_optimality_proven": self.lexicographic_optimality_proven,
                "errors": list(self.errors),
                "limitations": list(self.limitations),
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        if self.is_approved_for_execution:
            raise ValueError("Lexicographic result never grants operational execution approval.")
        if self.lexicographic_optimality_proven and self.optimality_qualification not in {
            OptimalityQualification.SOLVER_PROVEN_OPTIMAL,
            OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE,
        }:
            raise ValueError(
                "lexicographic_optimality_proven requires proven optimality across all stages."
            )
        expected = self.compute_expected_digest()
        if self.result_digest and self.result_digest != expected:
            raise ValueError(
                "Supplied result_digest does not match LexicographicOptimizationResult."
            )
        object.__setattr__(self, "result_digest", expected)
        return self


class EpsilonConstraintResult(_FrozenCampaignModel):
    """Authoritative result contract for a finite epsilon-constraint trade-off campaign."""

    campaign_id: UUID = Field(default_factory=uuid4)
    instance_digest: NonEmptyStr
    primary_objective: ObjectiveSpecification
    constrained_objectives: tuple[ObjectiveSpecification, ...]
    status: CampaignStatus
    publication_status: ResultPublicationStatus
    coverage_claim: ParetoCoverageClaim = ParetoCoverageClaim.EVALUATED_SET_NON_DOMINATED_ONLY
    is_globally_pareto_complete: bool = False
    is_approved_for_execution: bool = False
    contains_simulated_fault_evidence: bool = False
    subproblems: tuple[SubproblemExecutionRecord, ...] = ()
    evaluated_candidates: tuple[ParetoCandidateRecord, ...] = ()
    non_dominated_frontier: tuple[ParetoCandidateRecord, ...] = ()
    verified_candidates_by_label: Any = None
    budget_used_subproblems: int = 0
    budget_elapsed_s: float = 0.0
    verification_report: MultiObjectiveVerificationReport | None = None
    errors: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    result_digest: str = ""

    @field_validator("verified_candidates_by_label", mode="before")
    @classmethod
    def _freeze_cands(cls, v: Any) -> Any:
        if v is None:
            return None
        if not isinstance(v, Mapping):
            raise ValueError("verified_candidates_by_label must be a mapping.")
        clean: dict[str, CandidateSolution] = {}
        for k, val in v.items():
            if not isinstance(k, str) or not k.strip():
                raise ValueError("Candidate label keys must be non-empty strings.")
            if not isinstance(val, CandidateSolution):
                raise ValueError(
                    f"verified_candidates_by_label[{k!r}] must be a CandidateSolution."
                )
            clean[k] = val
        return MappingProxyType(clean)

    @field_serializer("verified_candidates_by_label")
    def _ser_cands(self, v: Any) -> Any:
        if v is None:
            return None
        return {k: val.model_dump() for k, val in sorted(v.items())}

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "campaign_id": str(self.campaign_id),
                "instance_digest": self.instance_digest,
                "primary_objective": self.primary_objective.model_dump(),
                "constrained_objectives": [o.model_dump() for o in self.constrained_objectives],
                "status": self.status.value,
                "publication_status": self.publication_status.value,
                "coverage_claim": self.coverage_claim.value,
                "is_globally_pareto_complete": self.is_globally_pareto_complete,
                "subproblem_receipts": [s.receipt.receipt_digest for s in self.subproblems],
                "non_dominated_labels": [c.candidate_label for c in self.non_dominated_frontier],
                "errors": list(self.errors),
                "limitations": list(self.limitations),
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        if self.is_approved_for_execution:
            raise ValueError("Epsilon-constraint result never grants operational approval.")
        if self.is_globally_pareto_complete:
            raise ValueError(
                "Finite epsilon-constraint sampling must never claim global Pareto completeness."
            )
        expected = self.compute_expected_digest()
        if self.result_digest and self.result_digest != expected:
            raise ValueError("Supplied result_digest does not match EpsilonConstraintResult.")
        object.__setattr__(self, "result_digest", expected)
        return self


class ScenarioCompatibilityReport(_FrozenCampaignModel):
    """Verification report establishing shared decision compatibility across scenarios."""

    compatible: bool
    formulation_id: str | None = None
    formulation_version: str | None = None
    scenario_ids: tuple[str, ...] = ()
    shared_decision_arcs: tuple[tuple[str, str], ...] = ()
    shared_orders: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


class TrustedScenarioReferenceEvidence(_FrozenCampaignModel):
    """Host-controlled authoritative scenario reference optimum evidence (OR-WP07 F03/R04)."""

    scenario_id: NonEmptyStr
    scenario_instance_digest: NonEmptyStr
    parent_instance_digest: str | None = None
    scenario_definition_digest: str | None = None
    objective_id: NonEmptyStr
    objective_sense: NonEmptyStr
    objective_unit: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    candidate_digest: NonEmptyStr
    execution_receipt_digest: NonEmptyStr
    verification_report_digest: NonEmptyStr
    native_termination_status: NativeTerminationStatus
    optimality_qualification: OptimalityQualification
    reference_primal_value: Any
    reference_dual_bound: float | None = None
    available_mip_rel_gap: float | None = None
    is_simulated_fault: bool = False
    usable_for_exact_regret: bool = False
    authority_store_id: NonEmptyStr
    host_authority_seal: str = ""
    evidence_digest: str = ""

    @field_validator("reference_primal_value", mode="before")
    @classmethod
    def _freeze_primal(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("reference_primal_value")
    def _ser_primal(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "scenario_id": self.scenario_id,
                "scenario_instance_digest": self.scenario_instance_digest,
                "parent_instance_digest": self.parent_instance_digest,
                "scenario_definition_digest": self.scenario_definition_digest,
                "objective_id": self.objective_id,
                "objective_sense": self.objective_sense,
                "objective_unit": self.objective_unit,
                "numerical_policy_id": self.numerical_policy_id.value,
                "candidate_digest": self.candidate_digest,
                "execution_receipt_digest": self.execution_receipt_digest,
                "verification_report_digest": self.verification_report_digest,
                "native_termination_status": self.native_termination_status.value,
                "optimality_qualification": self.optimality_qualification.value,
                "reference_primal_value": self.reference_primal_value,
                "reference_dual_bound": self.reference_dual_bound,
                "available_mip_rel_gap": self.available_mip_rel_gap,
                "is_simulated_fault": self.is_simulated_fault,
                "usable_for_exact_regret": self.usable_for_exact_regret,
                "authority_store_id": self.authority_store_id,
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        if (
            self.usable_for_exact_regret
            and self.optimality_qualification != OptimalityQualification.SOLVER_PROVEN_OPTIMAL
        ):
            raise ValueError(
                "usable_for_exact_regret requires SOLVER_PROVEN_OPTIMAL qualification (R04)."
            )
        expected = self.compute_expected_digest()
        if self.evidence_digest and self.evidence_digest != expected:
            raise ValueError("Supplied evidence_digest does not match TrustedScenarioReference.")
        object.__setattr__(self, "evidence_digest", expected)
        return self


class ScenarioReferenceOptimumRecord(_FrozenCampaignModel):
    """Independently verified per-scenario optimum used for regret computation."""

    scenario_id: NonEmptyStr
    scenario_instance_digest: NonEmptyStr
    reference_receipt: OptimizationExecutionReceipt
    optimality_qualification: OptimalityQualification
    reference_optimal_value: Any = None
    reference_dual_bound: float | None = None
    available_mip_rel_gap: float | None = None
    usable_for_exact_regret: bool = False
    is_simulated_fault: bool = False
    trusted_evidence: TrustedScenarioReferenceEvidence | None = None
    errors: tuple[str, ...] = ()

    @field_validator("reference_optimal_value", mode="before")
    @classmethod
    def _freeze_ref(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("reference_optimal_value")
    def _ser_ref(self, v: Any) -> Any:
        return canonicalize(v)


class ScenarioEvaluationRecord(_FrozenCampaignModel):
    """Independent verification outcome of a shared decision inside one scenario."""

    scenario_id: NonEmptyStr
    scenario_instance_digest: NonEmptyStr
    verification_report_digest: str | None = None
    verified_feasible: bool
    recomputed_objective: Any = None
    reference_optimal_value: Any = None
    recomputed_regret: Any = None
    recomputed_regret_upper_bound: Any = None
    epigraph_satisfied: bool | None = None
    errors: tuple[str, ...] = ()

    @field_validator(
        "recomputed_objective",
        "reference_optimal_value",
        "recomputed_regret",
        "recomputed_regret_upper_bound",
        mode="before",
    )
    @classmethod
    def _freeze_vals(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer(
        "recomputed_objective",
        "reference_optimal_value",
        "recomputed_regret",
        "recomputed_regret_upper_bound",
    )
    def _ser_vals(self, v: Any) -> Any:
        return canonicalize(v)


class RobustVerificationReport(_FrozenCampaignModel):
    """Independent multi-scenario verification report for a robust decision."""

    verified: bool
    robustly_feasible_all_scenarios: bool
    mode: RobustMode
    objective_id: NonEmptyStr
    objective_unit: NonEmptyStr
    scenario_evaluations: tuple[ScenarioEvaluationRecord, ...] = ()
    recomputed_worst_case: Any = None
    recomputed_max_regret: Any = None
    recomputed_max_regret_upper_bound: Any = None
    regret_is_exact: bool | None = None
    native_metric_claim_valid: bool | None = None
    epigraph_z_value: float | None = None
    epigraph_constraints_satisfied: bool | None = None
    epigraph_tight: bool | None = None
    reference_authority_mode: ReferenceOptimumAuthorityMode = (
        ReferenceOptimumAuthorityMode.NOT_APPLICABLE
    )
    reference_optima_authoritative: bool | None = None
    reference_optima_valid: bool | None = None
    errors: tuple[str, ...] = ()
    report_digest: str = ""

    @field_validator(
        "recomputed_worst_case",
        "recomputed_max_regret",
        "recomputed_max_regret_upper_bound",
        mode="before",
    )
    @classmethod
    def _freeze_m(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer(
        "recomputed_worst_case",
        "recomputed_max_regret",
        "recomputed_max_regret_upper_bound",
    )
    def _ser_m(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "verified": self.verified,
                "robustly_feasible_all_scenarios": self.robustly_feasible_all_scenarios,
                "mode": self.mode.value,
                "objective_id": self.objective_id,
                "objective_unit": self.objective_unit,
                "scenario_evaluations": [
                    {
                        "scenario_id": e.scenario_id,
                        "verified_feasible": e.verified_feasible,
                        "recomputed_objective": e.recomputed_objective,
                        "recomputed_regret": e.recomputed_regret,
                        "recomputed_regret_upper_bound": e.recomputed_regret_upper_bound,
                        "epigraph_satisfied": e.epigraph_satisfied,
                    }
                    for e in self.scenario_evaluations
                ],
                "recomputed_worst_case": self.recomputed_worst_case,
                "recomputed_max_regret": self.recomputed_max_regret,
                "recomputed_max_regret_upper_bound": self.recomputed_max_regret_upper_bound,
                "regret_is_exact": self.regret_is_exact,
                "native_metric_claim_valid": self.native_metric_claim_valid,
                "epigraph_z_value": self.epigraph_z_value,
                "epigraph_constraints_satisfied": self.epigraph_constraints_satisfied,
                "epigraph_tight": self.epigraph_tight,
                "reference_authority_mode": self.reference_authority_mode.value,
                "reference_optima_authoritative": self.reference_optima_authoritative,
                "reference_optima_valid": self.reference_optima_valid,
                "errors": list(self.errors),
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        expected = self.compute_expected_digest()
        if self.report_digest and self.report_digest != expected:
            raise ValueError("Supplied report_digest does not match RobustVerificationReport.")
        object.__setattr__(self, "report_digest", expected)
        return self


class RobustOptimizationResult(_FrozenCampaignModel):
    """Authoritative result contract for a finite-scenario robust optimization run."""

    campaign_id: UUID = Field(default_factory=uuid4)
    mode: RobustMode
    objective_spec: ObjectiveSpecification
    status: CampaignStatus
    publication_status: ResultPublicationStatus
    compatibility: ScenarioCompatibilityReport
    reference_optima: tuple[ScenarioReferenceOptimumRecord, ...] = ()
    shared_decision_values: Any = None
    compiled_epigraph_digest: str | None = None
    native_termination_status: NativeTerminationStatus | None = None
    native_epigraph_z_value: float | None = None
    native_epigraph_objective: float | None = None
    native_epigraph_bound: float | None = None
    native_epigraph_mip_rel_gap: float | None = None
    epigraph_receipt: OptimizationExecutionReceipt | None = None
    optimality_qualification: OptimalityQualification = OptimalityQualification.NOT_AVAILABLE
    recomputed_worst_case: Any = None
    recomputed_max_regret: Any = None
    recomputed_max_regret_upper_bound: Any = None
    regret_is_exact: bool | None = None
    verification_report: RobustVerificationReport | None = None
    is_approved_for_execution: bool = False
    contains_simulated_fault_evidence: bool = False
    budget_used_subproblems: int = 0
    budget_elapsed_s: float = 0.0
    errors: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    result_digest: str = ""

    @field_validator(
        "shared_decision_values",
        "recomputed_worst_case",
        "recomputed_max_regret",
        "recomputed_max_regret_upper_bound",
        mode="before",
    )
    @classmethod
    def _freeze_rob(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer(
        "shared_decision_values",
        "recomputed_worst_case",
        "recomputed_max_regret",
        "recomputed_max_regret_upper_bound",
    )
    def _ser_rob(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        payload: dict[str, Any] = {
            "campaign_id": str(self.campaign_id),
            "mode": self.mode.value,
            "objective_spec": self.objective_spec.model_dump(),
            "status": self.status.value,
            "publication_status": self.publication_status.value,
            "scenario_ids": list(self.compatibility.scenario_ids),
            "shared_decision_values": self.shared_decision_values,
            "compiled_epigraph_digest": self.compiled_epigraph_digest,
            "native_termination_status": (
                self.native_termination_status.value
                if self.native_termination_status is not None
                else None
            ),
            "native_epigraph_z_value": self.native_epigraph_z_value,
            "native_epigraph_objective": self.native_epigraph_objective,
            "native_epigraph_bound": self.native_epigraph_bound,
            "native_epigraph_mip_rel_gap": self.native_epigraph_mip_rel_gap,
            "optimality_qualification": self.optimality_qualification.value,
            "recomputed_worst_case": self.recomputed_worst_case,
            "recomputed_max_regret": self.recomputed_max_regret,
            "recomputed_max_regret_upper_bound": self.recomputed_max_regret_upper_bound,
            "regret_is_exact": self.regret_is_exact,
            "contains_simulated_fault_evidence": self.contains_simulated_fault_evidence,
            "verification_digest": (
                self.verification_report.report_digest if self.verification_report else None
            ),
            "errors": list(self.errors),
            "limitations": list(self.limitations),
        }
        if self.epigraph_receipt is not None:
            payload["epigraph_receipt_digest"] = self.epigraph_receipt.receipt_digest
        return canonical_sha256(payload)

    @model_validator(mode="after")
    def _seal(self) -> Self:
        if self.is_approved_for_execution:
            raise ValueError("Robust optimization result never grants operational approval.")
        if self.epigraph_receipt is not None and (
            self.epigraph_receipt.receipt_digest != self.epigraph_receipt.compute_expected_digest()
        ):
            raise ValueError("epigraph_receipt digest mismatch inside RobustOptimizationResult.")
        if self.publication_status == ResultPublicationStatus.PUBLISHED:
            if (
                self.verification_report is None
                or not self.verification_report.verified
                or not self.verification_report.robustly_feasible_all_scenarios
                or self.verification_report.native_metric_claim_valid is False
                or self.verification_report.epigraph_constraints_satisfied is False
            ):
                raise ValueError(
                    "PUBLISHED robust result requires verified multi-scenario & epigraph integrity."
                )
            if self.mode == RobustMode.MINIMAX_REGRET and (
                self.verification_report.reference_authority_mode
                != ReferenceOptimumAuthorityMode.TRUSTED_HOST_VERIFIED
                or self.verification_report.reference_optima_authoritative is not True
            ):
                raise ValueError(
                    "PUBLISHED MINIMAX_REGRET requires host-verified trusted reference evidence."
                )
        if (
            self.optimality_qualification == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
            and self.mode == RobustMode.MINIMAX_REGRET
            and self.regret_is_exact is False
        ):
            raise ValueError(
                "Approximate tolerance-qualified regret cannot claim SOLVER_PROVEN_OPTIMAL."
            )
        expected = self.compute_expected_digest()
        if self.result_digest and self.result_digest != expected:
            raise ValueError("Supplied result_digest does not match RobustOptimizationResult.")
        object.__setattr__(self, "result_digest", expected)
        return self
