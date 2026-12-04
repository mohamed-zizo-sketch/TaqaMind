"""Controlled execution, compiled model & receipt contracts (OR-WP04).

Distinguishes mathematical instance identity, compiled native model identity,
request/execution identity, native solver termination status, candidate
extraction status, independent mathematical verification status, and final
publication status. Never equates independent feasibility with global
optimality or operational execution approval.
"""

from __future__ import annotations

import math
from enum import StrEnum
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

from .attestation import EffectiveSolverPolicyRecord
from .canonical import canonical_sha256, canonicalize, freeze_value
from .contracts import (
    CandidateExtractionStatus,
    IndependentVerificationStatus,
    NativeTerminationStatus,
    NonEmptyStr,
    NumericalPolicyId,
    ResultPublicationStatus,
    SolverConfigurationDescriptor,
)


class ExecutionDisposition(StrEnum):
    VERIFIED_FEASIBLE = "verified_feasible"
    NATIVE_OBJECTIVE_CLAIM_MISMATCH = "native_objective_claim_mismatch"
    NATIVE_INFEASIBLE = "native_infeasible"
    NATIVE_UNBOUNDED = "native_unbounded"
    LIMIT_REACHED_WITHOUT_INCUMBENT = "limit_reached_without_incumbent"
    CANDIDATE_REJECTED_BY_VERIFIER = "candidate_rejected_by_verifier"
    NUMERICAL_EXTRACTION_FAILURE = "numerical_extraction_failure"
    UNSUPPORTED_CAPABILITY = "unsupported_capability"
    INVALID_REQUEST = "invalid_request"
    SOLVER_EXECUTION_FAILURE = "solver_execution_failure"


class _FrozenExecModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


class CompiledLinearModel(_FrozenExecModel):
    """Deterministic, immutable compiled LP/MILP model with canonical digest."""

    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    instance_digest: NonEmptyStr
    objective_id: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    variable_names: tuple[NonEmptyStr, ...]
    variable_kinds: tuple[NonEmptyStr, ...]
    var_lb: tuple[float, ...]
    var_ub: tuple[float, ...]
    obj_coeffs: tuple[float, ...]
    constraint_names: tuple[NonEmptyStr, ...]
    a_triplets: tuple[tuple[int, int, float], ...]
    con_lb: tuple[float, ...]
    con_ub: tuple[float, ...]
    requires_milp: bool
    metadata: Any = None
    compiled_model_digest: str = ""

    @field_validator("metadata", mode="before")
    @classmethod
    def _freeze_meta(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("metadata")
    def _ser_meta(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        def _enc(vals: tuple[float, ...]) -> list[float | str]:
            return [("-inf" if v < 0 else "+inf") if math.isinf(v) else v for v in vals]

        return canonical_sha256(
            {
                "formulation_id": self.formulation_id,
                "formulation_version": self.formulation_version,
                "instance_digest": self.instance_digest,
                "objective_id": self.objective_id,
                "numerical_policy_id": self.numerical_policy_id.value,
                "variable_names": list(self.variable_names),
                "variable_kinds": list(self.variable_kinds),
                "var_lb": _enc(self.var_lb),
                "var_ub": _enc(self.var_ub),
                "obj_coeffs": list(self.obj_coeffs),
                "constraint_names": list(self.constraint_names),
                "a_triplets": [list(t) for t in self.a_triplets],
                "con_lb": _enc(self.con_lb),
                "con_ub": _enc(self.con_ub),
                "requires_milp": self.requires_milp,
            }
        )

    @model_validator(mode="after")
    def _validate_and_seal(self) -> Self:
        n_v = len(self.variable_names)
        if not (
            n_v > 0
            and len(self.variable_kinds) == n_v
            and len(self.var_lb) == n_v
            and len(self.var_ub) == n_v
            and len(self.obj_coeffs) == n_v
        ):
            raise ValueError("Compiled variable array length mismatch.")
        n_c = len(self.constraint_names)
        if not (len(self.con_lb) == n_c and len(self.con_ub) == n_c):
            raise ValueError("Compiled constraint bound length mismatch.")
        for v in (*self.var_lb, *self.var_ub, *self.obj_coeffs, *self.con_lb, *self.con_ub):
            if math.isnan(v):
                raise ValueError("NaN detected in compiled model arrays.")
        for r, c, val in self.a_triplets:
            if not (0 <= r < n_c and 0 <= c < n_v) or not math.isfinite(val):
                raise ValueError(f"Invalid matrix triplet ({r}, {c}, {val}).")
        expected = self.compute_expected_digest()
        if self.compiled_model_digest and self.compiled_model_digest != expected:
            raise ValueError("Supplied compiled_model_digest does not match content.")
        object.__setattr__(self, "compiled_model_digest", expected)
        return self


class CompiledSchedulingIntervalModel(_FrozenExecModel):
    """Deterministic, immutable compiled integer-tick interval model for CP-SAT."""

    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    instance_digest: NonEmptyStr
    objective_id: NonEmptyStr
    objective_sense: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    jobs: tuple[NonEmptyStr, ...]
    machines: tuple[NonEmptyStr, ...]
    horizon_ticks: int
    release_applies_to: NonEmptyStr
    enabled_constraints: tuple[NonEmptyStr, ...]
    eligible_pairs: tuple[tuple[NonEmptyStr, NonEmptyStr], ...]
    proc_ticks: Any
    release_ticks: Any
    due_ticks: Any
    hard_deadlines: Any = None
    initial_setup_ticks: Any = None
    seq_setup_ticks: Any = None
    outage_windows: Any = None
    prohibited_transitions: tuple[tuple[str, str, str], ...] = ()
    precedence_arcs: tuple[tuple[str, str], ...] = ()
    frozen_commitments: Any = None
    shared_cip_capacity: int | None = None
    objective_caps: Any = None
    objective_floors: Any = None
    max_objective_bound: int = 0
    model_stats: Any = None
    compiled_model_digest: str = ""

    @field_validator(
        "proc_ticks",
        "release_ticks",
        "due_ticks",
        "hard_deadlines",
        "initial_setup_ticks",
        "seq_setup_ticks",
        "outage_windows",
        "frozen_commitments",
        "objective_caps",
        "objective_floors",
        "model_stats",
        mode="before",
    )
    @classmethod
    def _freeze_sched_fields(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer(
        "proc_ticks",
        "release_ticks",
        "due_ticks",
        "hard_deadlines",
        "initial_setup_ticks",
        "seq_setup_ticks",
        "outage_windows",
        "frozen_commitments",
        "objective_caps",
        "objective_floors",
        "model_stats",
    )
    def _ser_sched_fields(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        payload: dict[str, Any] = {
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "instance_digest": self.instance_digest,
            "objective_id": self.objective_id,
            "objective_sense": self.objective_sense,
            "numerical_policy_id": self.numerical_policy_id.value,
            "jobs": list(self.jobs),
            "machines": list(self.machines),
            "horizon_ticks": self.horizon_ticks,
            "release_applies_to": self.release_applies_to,
            "enabled_constraints": list(self.enabled_constraints),
            "eligible_pairs": [list(p) for p in self.eligible_pairs],
            "proc_ticks": self.proc_ticks,
            "release_ticks": self.release_ticks,
            "due_ticks": self.due_ticks,
            "hard_deadlines": self.hard_deadlines,
            "initial_setup_ticks": self.initial_setup_ticks,
            "seq_setup_ticks": self.seq_setup_ticks,
            "outage_windows": self.outage_windows,
            "prohibited_transitions": [list(t) for t in self.prohibited_transitions],
            "precedence_arcs": [list(a) for a in self.precedence_arcs],
            "frozen_commitments": self.frozen_commitments,
            "shared_cip_capacity": self.shared_cip_capacity,
            "objective_caps": self.objective_caps,
            "max_objective_bound": self.max_objective_bound,
        }
        if self.objective_floors:
            payload["objective_floors"] = self.objective_floors
        return canonical_sha256(payload)

    @model_validator(mode="after")
    def _seal_interval_model(self) -> Self:
        if self.horizon_ticks <= 0:
            raise ValueError("horizon_ticks must be > 0.")
        if not self.jobs or not self.machines or not self.eligible_pairs:
            raise ValueError("Compiled scheduling model requires non-empty jobs/machines/pairs.")
        expected = self.compute_expected_digest()
        if self.compiled_model_digest and self.compiled_model_digest != expected:
            raise ValueError("Supplied compiled_model_digest does not match content.")
        object.__setattr__(self, "compiled_model_digest", expected)
        return self


class RawNativeOutcome(_FrozenExecModel):
    """Unmodified native solver termination outcome and raw incumbent vector."""

    solver_name: NonEmptyStr
    solver_version: NonEmptyStr
    native_status: NativeTerminationStatus
    raw_status_code: int
    raw_message: str
    raw_x: tuple[float, ...] | None = None
    raw_solution_payload: Any = None
    native_objective: float | None = None
    native_bound: float | None = None
    mip_rel_gap: float | None = None
    solve_duration_s: float = 0.0
    applied_options: Any = None
    model_stats: Any = None
    is_simulated_fault: bool = False

    @field_validator("applied_options", "raw_solution_payload", "model_stats", mode="before")
    @classmethod
    def _freeze_opts(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("applied_options", "raw_solution_payload", "model_stats")
    def _ser_opts(self, v: Any) -> Any:
        return canonicalize(v)


class ExecutionTimingMetrics(_FrozenExecModel):
    compile_duration_s: float
    solve_duration_s: float
    extract_duration_s: float
    verify_duration_s: float
    total_duration_s: float
    num_variables: int
    num_binary_vars: int
    num_integer_vars: int
    num_constraints: int
    num_nonzeros: int
    num_intervals: int = 0


class OptimizationExecutionReceipt(_FrozenExecModel):
    """Authoritative execution evidence receipt sealed after independent verification."""

    execution_id: UUID = Field(default_factory=uuid4)
    request_id: UUID
    instance_digest: NonEmptyStr
    compiled_model_digest: str | None = None
    solver_family: NonEmptyStr
    requested_solver_family: str | None = None
    applied_solver_capability: str | None = None
    solver_version: str = "unavailable"
    requested_solver_config: SolverConfigurationDescriptor | None = None
    applied_solver_config: Any = None
    effective_solver_policy: EffectiveSolverPolicyRecord | None = None
    native_status: NativeTerminationStatus
    extraction_status: CandidateExtractionStatus
    verification_status: IndependentVerificationStatus
    publication_status: ResultPublicationStatus
    disposition: ExecutionDisposition
    candidate_digest: str | None = None
    verification_report_digest: str | None = None
    native_objective: float | None = None
    normalized_native_objective: float | None = None
    recomputed_objective: Any = None
    available_bound: float | None = None
    normalized_native_bound: float | None = None
    available_mip_rel_gap: float | None = None
    native_objective_claim_valid: bool | None = None
    solver_claimed_optimal: bool = False
    is_independently_verified_feasible: bool = False
    is_approved_for_execution: bool = False
    is_simulated_fault: bool = False
    objective_id: str | None = None
    objective_unit: str | None = None
    numerical_policy_id: NumericalPolicyId | None = None
    timing: ExecutionTimingMetrics | None = None
    errors: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    receipt_digest: str = ""

    @field_validator("applied_solver_config", "recomputed_objective", mode="before")
    @classmethod
    def _freeze_any(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("applied_solver_config", "recomputed_objective")
    def _ser_any(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_digest(self) -> str:
        payload: dict[str, Any] = {
            "execution_id": str(self.execution_id),
            "request_id": str(self.request_id),
            "instance_digest": self.instance_digest,
            "compiled_model_digest": self.compiled_model_digest,
            "solver_family": self.solver_family,
            "requested_solver_family": self.requested_solver_family,
            "applied_solver_capability": self.applied_solver_capability,
            "solver_version": self.solver_version,
            "applied_solver_config": self.applied_solver_config,
            "native_status": self.native_status.value,
            "extraction_status": self.extraction_status.value,
            "verification_status": self.verification_status.value,
            "publication_status": self.publication_status.value,
            "disposition": self.disposition.value,
            "candidate_digest": self.candidate_digest,
            "verification_report_digest": self.verification_report_digest,
            "native_objective": self.native_objective,
            "normalized_native_objective": self.normalized_native_objective,
            "recomputed_objective": self.recomputed_objective,
            "native_objective_claim_valid": self.native_objective_claim_valid,
            "solver_claimed_optimal": self.solver_claimed_optimal,
            "is_independently_verified_feasible": self.is_independently_verified_feasible,
            "is_simulated_fault": self.is_simulated_fault,
            "objective_id": self.objective_id,
            "objective_unit": self.objective_unit,
            "numerical_policy_id": (
                self.numerical_policy_id.value if self.numerical_policy_id is not None else None
            ),
            "errors": list(self.errors),
            "limitations": list(self.limitations),
        }
        if self.requested_solver_config is not None:
            payload["requested_solver_config"] = self.requested_solver_config.model_dump()
        if self.effective_solver_policy is not None:
            payload["effective_solver_policy_digest"] = self.effective_solver_policy.policy_digest
        return canonical_sha256(payload)

    @model_validator(mode="after")
    def _seal_receipt_after(self) -> Self:
        if self.is_approved_for_execution:
            raise ValueError("Execution receipt never grants operational execution approval.")
        if self.effective_solver_policy is not None:
            if (
                self.effective_solver_policy.policy_digest
                != self.effective_solver_policy.compute_expected_digest()
            ):
                raise ValueError("EffectiveSolverPolicyRecord digest mismatch inside receipt.")
            if (
                self.publication_status == ResultPublicationStatus.PUBLISHED
                and not self.effective_solver_policy.policy_consistent
                and not self.is_simulated_fault
            ):
                raise ValueError(
                    "PUBLISHED receipt requires consistent effective solver policy."
                )
        if self.publication_status == ResultPublicationStatus.PUBLISHED:
            if (
                self.disposition != ExecutionDisposition.VERIFIED_FEASIBLE
                or not self.is_independently_verified_feasible
                or self.verification_status != IndependentVerificationStatus.VERIFIED_FEASIBLE
                or self.verification_report_digest is None
                or self.native_objective_claim_valid is False
            ):
                raise ValueError(
                    "PUBLISHED receipt requires verified feasibility and valid objective claim."
                )
        expected = self.compute_expected_digest()
        if self.receipt_digest and self.receipt_digest != expected:
            raise ValueError("Supplied receipt_digest does not match validated receipt.")
        object.__setattr__(self, "receipt_digest", expected)
        return self
