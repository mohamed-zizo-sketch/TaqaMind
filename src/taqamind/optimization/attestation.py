"""Canonical Optimization Operation Attestation & Effective Solver Policy Contracts.

Owned exclusively by Shared Optimization Core (`src/taqamind/optimization/`).
Reuses `canonical.py` for context-independent Decimal/structure canonicalization
and SHA-256 content addressing without introducing a duplicate canonicalizer.

Distinguishes five complementary Optimization identities:
1. Mathematical instance identity (`instance_digest`, `compiled_model_digest`).
2. Requested operation identity (`operation_digest` over full admitted scope,
   formulation, factory, objectives, full requested solver config / campaign
   budget, full epsilon grid including unexecuted suffixes, robust mode, and
   scenario definitions/instances — independent of ephemeral `request_id`).
3. Execution attempt identity (`request_id`, `execution_id`, `campaign_id`).
4. Authoritative result & receipt identity (`receipt_digest`, `result_digest`),
   including sealed requested vs effective solver policy records.
5. Semantic replay identity (`replay_fingerprint`, preserved unchanged).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    field_serializer,
    field_validator,
    model_validator,
)

from .canonical import canonical_sha256, canonicalize, freeze_value
from .contracts import (
    NonEmptyStr,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
)

if TYPE_CHECKING:
    from .campaign_contracts import CampaignResourceBudget, RobustMode

OPERATION_ATTESTATION_SCHEMA_VERSION = "taqamind.optimization.operation_attestation.v1"
EFFECTIVE_POLICY_SCHEMA_VERSION = "taqamind.optimization.effective_policy.v1"

_HIGHS_FAMILY_ALIASES = frozenset({"SciPy_HiGHS", "HiGHS_LP", "HiGHS_MILP"})
_CPSAT_FAMILY_ALIASES = frozenset({"OR_Tools_CP_SAT", "CP_SAT"})


class AttestationVerificationStatus(StrEnum):
    """Explicit operation-attestation and historical compatibility classification."""

    VERIFIED_ATTESTED = "verified_attested"
    UNATTESTED_HISTORICAL = "unattested_historical"
    MISSING_REQUIRED_ATTESTATION = "missing_required_attestation"
    OPERATION_MISMATCH = "operation_mismatch"
    ATTESTATION_INVALID = "attestation_invalid"


class _FrozenAttestationModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)


def _float_match(a: Any, b: float) -> bool:
    if isinstance(a, bool) or not isinstance(a, (int, float)):
        return False
    fa = float(a)
    if not math.isfinite(fa):
        return False
    return math.isclose(fa, float(b), rel_tol=0.0, abs_tol=1e-12)


def _int_match(a: Any, b: int) -> bool:
    return not isinstance(a, bool) and isinstance(a, int) and a == b


def _bool_match(a: Any, b: bool) -> bool:
    return type(a) is bool and a is b


class EffectiveSolverPolicyRecord(_FrozenAttestationModel):
    """Sealed evidence comparing requested solver configuration against native applied options."""

    schema_version: NonEmptyStr = EFFECTIVE_POLICY_SCHEMA_VERSION
    requested_solver_family: NonEmptyStr
    effective_solver_family: NonEmptyStr
    applied_solver_capability: NonEmptyStr
    solver_version: NonEmptyStr
    requested_options: Any
    applied_options: Any = None
    unsupported_requested_options: tuple[str, ...] = ()
    not_applicable_options: tuple[str, ...] = ()
    policy_consistent: bool = True
    policy_mismatch_reasons: tuple[str, ...] = ()
    policy_digest: str = ""

    @field_validator("requested_options", "applied_options", mode="before")
    @classmethod
    def _freeze_opts(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("requested_options", "applied_options")
    def _ser_opts(self, v: Any) -> Any:
        return canonicalize(v)

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        if not update:
            return self
        if "policy_digest" in update:
            raise ValueError("Direct policy_digest override via model_copy is prohibited.")
        data = {name: getattr(self, name) for name in self.__class__.model_fields}
        data.update(update)
        data["policy_digest"] = ""
        return self.__class__.model_validate(data)

    def compute_expected_digest(self) -> str:
        return canonical_sha256(
            {
                "schema_version": self.schema_version,
                "requested_solver_family": self.requested_solver_family,
                "effective_solver_family": self.effective_solver_family,
                "applied_solver_capability": self.applied_solver_capability,
                "solver_version": self.solver_version,
                "requested_options": self.requested_options,
                "applied_options": self.applied_options,
                "unsupported_requested_options": list(self.unsupported_requested_options),
                "not_applicable_options": list(self.not_applicable_options),
                "policy_consistent": self.policy_consistent,
                "policy_mismatch_reasons": list(self.policy_mismatch_reasons),
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        if self.policy_consistent and self.policy_mismatch_reasons:
            raise ValueError(
                "policy_consistent cannot be True when policy_mismatch_reasons is non-empty."
            )
        expected = self.compute_expected_digest()
        if self.policy_digest and self.policy_digest != expected:
            raise ValueError("Supplied policy_digest does not match EffectiveSolverPolicyRecord.")
        object.__setattr__(self, "policy_digest", expected)
        return self


def _family_compatible(requested_family: str, effective_family: str) -> bool:
    if requested_family in _HIGHS_FAMILY_ALIASES and effective_family == "SciPy_HiGHS":
        return True
    return requested_family in _CPSAT_FAMILY_ALIASES and effective_family == "OR_Tools_CP_SAT"


def build_effective_solver_policy(
    *,
    requested_config: SolverConfigurationDescriptor,
    effective_solver_family: str,
    applied_solver_capability: str,
    solver_version: str,
    requires_milp: bool,
    applied_options: Mapping[str, Any] | None,
    is_simulated_fault: bool = False,
) -> EffectiveSolverPolicyRecord:
    """Distinguish requested vs applied solver policy without inventing unsupported capabilities."""
    req_family = requested_config.solver_family
    req_opts = requested_config.model_dump()
    mismatches: list[str] = []
    unsupported: list[str] = []
    not_applicable: list[str] = []

    if req_family in _CPSAT_FAMILY_ALIASES or effective_solver_family == "OR_Tools_CP_SAT":
        if not _family_compatible(req_family, effective_solver_family):
            mismatches.append(
                f"SOLVER_FAMILY_SUBSTITUTION:requested={req_family}:effective={effective_solver_family}"
            )
        if applied_solver_capability != "OR_Tools_CP_SAT":
            mismatches.append(
                f"APPLIED_CAPABILITY_MISMATCH:got={applied_solver_capability!r}"
                ":expected='OR_Tools_CP_SAT'"
            )
        if applied_options is None:
            mismatches.append(
                "SIMULATED_FAULT_OMITTED_APPLIED_OPTIONS"
                if is_simulated_fault
                else "MISSING_APPLIED_SOLVER_OPTIONS"
            )
        elif not isinstance(applied_options, Mapping):
            mismatches.append("INVALID_APPLIED_OPTIONS_TYPE")
        else:
            exp_workers = (
                int(requested_config.requested_threads)
                if requested_config.requested_threads is not None
                else 1
            )
            exp_seed = (
                int(requested_config.requested_seed)
                if requested_config.requested_seed is not None
                else 42
            )
            if not _float_match(
                applied_options.get("max_time_in_seconds"),
                requested_config.requested_time_limit_s,
            ):
                mismatches.append(
                    f"APPLIED_TIME_LIMIT_MISMATCH:got={applied_options.get('max_time_in_seconds')!r}"
                    f":expected={requested_config.requested_time_limit_s!r}"
                )
            if not _float_match(
                applied_options.get("relative_gap_limit"),
                requested_config.requested_mip_rel_gap,
            ):
                mismatches.append(
                    f"APPLIED_MIP_REL_GAP_MISMATCH:got={applied_options.get('relative_gap_limit')!r}"
                    f":expected={requested_config.requested_mip_rel_gap!r}"
                )
            if not _int_match(applied_options.get("num_search_workers"), exp_workers):
                mismatches.append(
                    f"APPLIED_THREADS_MISMATCH:got={applied_options.get('num_search_workers')!r}"
                    f":expected={exp_workers!r}"
                )
            if not _int_match(applied_options.get("random_seed"), exp_seed):
                mismatches.append(
                    f"APPLIED_SEED_MISMATCH:got={applied_options.get('random_seed')!r}"
                    f":expected={exp_seed!r}"
                )
            allowed = {
                "max_time_in_seconds",
                "num_search_workers",
                "random_seed",
                "relative_gap_limit",
            }
            for k in sorted(str(key) for key in applied_options):
                if k not in allowed:
                    mismatches.append(f"UNDECLARED_APPLIED_OPTION:{k}")

    elif req_family in _HIGHS_FAMILY_ALIASES or effective_solver_family == "SciPy_HiGHS":
        if not _family_compatible(req_family, effective_solver_family):
            mismatches.append(
                f"SOLVER_FAMILY_SUBSTITUTION:requested={req_family}:effective={effective_solver_family}"
            )
        if req_family == "HiGHS_LP" and requires_milp:
            mismatches.append("REQUESTED_CAPABILITY_MISMATCH:HiGHS_LP_CANNOT_SOLVE_MILP")
        elif req_family == "HiGHS_MILP" and not requires_milp:
            mismatches.append(
                "REQUESTED_CAPABILITY_MISMATCH:HiGHS_MILP_REQUESTED_FOR_CONTINUOUS_LP"
            )
        expected_cap = "SciPy_HiGHS_MILP" if requires_milp else "SciPy_HiGHS_LP"
        if applied_solver_capability != expected_cap:
            mismatches.append(
                f"APPLIED_CAPABILITY_MISMATCH:got={applied_solver_capability!r}"
                f":expected={expected_cap!r}"
            )
        if requested_config.requested_threads is not None:
            unsupported.append("requested_threads")
        if requested_config.requested_seed is not None:
            unsupported.append("requested_seed")
        if not requires_milp:
            not_applicable.append("requested_mip_rel_gap")

        if applied_options is None:
            mismatches.append(
                "SIMULATED_FAULT_OMITTED_APPLIED_OPTIONS"
                if is_simulated_fault
                else "MISSING_APPLIED_SOLVER_OPTIONS"
            )
        elif not isinstance(applied_options, Mapping):
            mismatches.append("INVALID_APPLIED_OPTIONS_TYPE")
        else:
            if not _float_match(
                applied_options.get("time_limit"), requested_config.requested_time_limit_s
            ):
                mismatches.append(
                    f"APPLIED_TIME_LIMIT_MISMATCH:got={applied_options.get('time_limit')!r}"
                    f":expected={requested_config.requested_time_limit_s!r}"
                )
            if "presolve" not in applied_options:
                mismatches.append("MISSING_APPLIED_PRESOLVE_OPTION")
            elif not _bool_match(applied_options.get("presolve"), True):
                mismatches.append(
                    f"APPLIED_PRESOLVE_MISMATCH:got={applied_options.get('presolve')!r}"
                    ":expected=True"
                )
            if requires_milp:
                if not _float_match(
                    applied_options.get("mip_rel_gap"), requested_config.requested_mip_rel_gap
                ):
                    mismatches.append(
                        f"APPLIED_MIP_REL_GAP_MISMATCH:got={applied_options.get('mip_rel_gap')!r}"
                        f":expected={requested_config.requested_mip_rel_gap!r}"
                    )
                allowed = {"time_limit", "presolve", "mip_rel_gap"}
            else:
                if "mip_rel_gap" in applied_options:
                    mismatches.append("UNSUPPORTED_OR_NOT_APPLICABLE_OPTION_CLAIMED_AS_APPLIED:mip_rel_gap")
                allowed = {"time_limit", "presolve"}
            for k in sorted(str(key) for key in applied_options):
                if k not in allowed:
                    mismatches.append(f"UNSUPPORTED_OR_NOT_APPLICABLE_OPTION_CLAIMED_AS_APPLIED:{k}")
    else:
        mismatches.append(
            f"UNSUPPORTED_SOLVER_FAMILY_OR_CAPABILITY:requested={req_family}"
            f":effective={effective_solver_family}:capability={applied_solver_capability}"
        )
        if applied_options is None:
            mismatches.append(
                "SIMULATED_FAULT_OMITTED_APPLIED_OPTIONS"
                if is_simulated_fault
                else "MISSING_APPLIED_SOLVER_OPTIONS"
            )
        elif not isinstance(applied_options, Mapping):
            mismatches.append("INVALID_APPLIED_OPTIONS_TYPE")

    return EffectiveSolverPolicyRecord(
        requested_solver_family=req_family,
        effective_solver_family=effective_solver_family,
        applied_solver_capability=applied_solver_capability,
        solver_version=solver_version,
        requested_options=req_opts,
        applied_options=dict(applied_options) if isinstance(applied_options, Mapping) else applied_options,
        unsupported_requested_options=tuple(unsupported),
        not_applicable_options=tuple(not_applicable),
        policy_consistent=(len(mismatches) == 0),
        policy_mismatch_reasons=tuple(mismatches),
    )


class OptimizationOperationSpec(_FrozenAttestationModel):
    """Canonical definition & operation identity of an admitted Optimization operation."""

    schema_version: NonEmptyStr = OPERATION_ATTESTATION_SCHEMA_VERSION
    operation_kind: NonEmptyStr
    factory_id: NonEmptyStr
    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    instance_digest: NonEmptyStr
    requested_solver_family: NonEmptyStr
    ordered_objectives: tuple[ObjectiveSpecification, ...]
    canonical_operation_payload: Any
    operation_digest: str = ""

    @field_validator("canonical_operation_payload", mode="before")
    @classmethod
    def _freeze_payload(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("canonical_operation_payload")
    def _ser_payload(self, v: Any) -> Any:
        return canonicalize(v)

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        if not update:
            return self
        if "operation_digest" in update:
            raise ValueError("Direct operation_digest override via model_copy is prohibited.")
        data = {name: getattr(self, name) for name in self.__class__.model_fields}
        data.update(update)
        data["operation_digest"] = ""
        return self.__class__.model_validate(data)

    def compute_expected_operation_digest(self) -> str:
        return canonical_sha256(
            {
                "schema_version": self.schema_version,
                "operation_kind": self.operation_kind,
                "canonical_operation_payload": self.canonical_operation_payload,
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        expected = self.compute_expected_operation_digest()
        if self.operation_digest and self.operation_digest != expected:
            raise ValueError("Supplied operation_digest does not match OptimizationOperationSpec.")
        object.__setattr__(self, "operation_digest", expected)
        return self


class OptimizationOperationAttestation(_FrozenAttestationModel):
    """Full sealed attestation binding an admitted Optimization operation and effective policy."""

    schema_version: NonEmptyStr = OPERATION_ATTESTATION_SCHEMA_VERSION
    operation_kind: NonEmptyStr
    factory_id: NonEmptyStr
    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    numerical_policy_id: NumericalPolicyId
    instance_digest: NonEmptyStr
    requested_solver_family: NonEmptyStr
    ordered_objectives: tuple[ObjectiveSpecification, ...]
    canonical_operation_payload: Any
    operation_digest: str = ""
    effective_solver_policies: tuple[EffectiveSolverPolicyRecord, ...] = ()
    effective_policy_consistent: bool = True
    attestation_digest: str = ""

    @field_validator("canonical_operation_payload", mode="before")
    @classmethod
    def _freeze_payload(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("canonical_operation_payload")
    def _ser_payload(self, v: Any) -> Any:
        return canonicalize(v)

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        if not update:
            return self
        if "operation_digest" in update or "attestation_digest" in update:
            raise ValueError("Direct digest override via model_copy is prohibited.")
        data = {name: getattr(self, name) for name in self.__class__.model_fields}
        data.update(update)
        data["operation_digest"] = ""
        data["attestation_digest"] = ""
        return self.__class__.model_validate(data)

    def compute_expected_operation_digest(self) -> str:
        return canonical_sha256(
            {
                "schema_version": self.schema_version,
                "operation_kind": self.operation_kind,
                "canonical_operation_payload": self.canonical_operation_payload,
            }
        )

    def compute_expected_attestation_digest(self) -> str:
        return canonical_sha256(
            {
                "schema_version": self.schema_version,
                "operation_digest": self.compute_expected_operation_digest(),
                "effective_policy_digests": [
                    p.policy_digest for p in self.effective_solver_policies
                ],
                "effective_policy_consistent": self.effective_policy_consistent,
            }
        )

    @model_validator(mode="after")
    def _seal(self) -> Self:
        for p in self.effective_solver_policies:
            if p.policy_digest != p.compute_expected_digest():
                raise ValueError("Nested EffectiveSolverPolicyRecord digest mismatch.")
        if self.effective_policy_consistent and not all(
            p.policy_consistent for p in self.effective_solver_policies
        ):
            raise ValueError(
                "effective_policy_consistent cannot be True when an effective policy is inconsistent."
            )
        exp_op = self.compute_expected_operation_digest()
        if self.operation_digest and self.operation_digest != exp_op:
            raise ValueError(
                "Supplied operation_digest does not match OptimizationOperationAttestation."
            )
        object.__setattr__(self, "operation_digest", exp_op)
        exp_att = self.compute_expected_attestation_digest()
        if self.attestation_digest and self.attestation_digest != exp_att:
            raise ValueError(
                "Supplied attestation_digest does not match OptimizationOperationAttestation."
            )
        object.__setattr__(self, "attestation_digest", exp_att)
        return self


def build_operation_attestation(
    spec: OptimizationOperationSpec,
    *,
    effective_solver_policies: Sequence[EffectiveSolverPolicyRecord] = (),
    force_policy_inconsistent: bool = False,
) -> OptimizationOperationAttestation:
    """Promote an admitted OptimizationOperationSpec into a sealed execution attestation."""
    pols = tuple(effective_solver_policies)
    consistent = (not force_policy_inconsistent) and all(p.policy_consistent for p in pols)
    return OptimizationOperationAttestation(
        schema_version=spec.schema_version,
        operation_kind=spec.operation_kind,
        factory_id=spec.factory_id,
        formulation_id=spec.formulation_id,
        formulation_version=spec.formulation_version,
        numerical_policy_id=spec.numerical_policy_id,
        instance_digest=spec.instance_digest,
        requested_solver_family=spec.requested_solver_family,
        ordered_objectives=spec.ordered_objectives,
        canonical_operation_payload=spec.canonical_operation_payload,
        operation_digest=spec.operation_digest,
        effective_solver_policies=pols,
        effective_policy_consistent=consistent,
    )


def build_single_objective_operation_spec(
    request: OptimizationExecutionRequest,
    instance: OptimizationInstance,
    *,
    objective_caps: Mapping[str, Any] | None = None,
    objective_floors: Mapping[str, Any] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> OptimizationOperationSpec:
    """Build canonical operation identity for a single-objective request (excludes ephemeral IDs)."""
    fid = request.factory_id.strip()
    scn_id = scenario.scenario_id if scenario is not None else instance.scenario_id
    scn_dig = scenario.scenario_digest if scenario is not None else instance.scenario_digest
    parent_dig = (
        parent_instance.instance_digest
        if parent_instance is not None
        else instance.parent_instance_digest
    )
    caps_payload = {str(k): v for k, v in sorted(objective_caps.items())} if objective_caps else None
    floors_payload = (
        {str(k): v for k, v in sorted(objective_floors.items())} if objective_floors else None
    )
    payload = {
        "schema_version": OPERATION_ATTESTATION_SCHEMA_VERSION,
        "operation_kind": "single_objective",
        "factory_id": fid,
        "formulation_id": instance.formulation_id,
        "formulation_version": instance.formulation_version,
        "numerical_policy_id": instance.numerical_policy_id.value,
        "instance_digest": instance.instance_digest,
        "scenario_id": scn_id,
        "scenario_digest": scn_dig,
        "parent_instance_digest": parent_dig,
        "ordered_objectives": [request.objective_spec.model_dump()],
        "requested_solver_family": request.solver_config.solver_family,
        "requested_solver_config": request.solver_config.model_dump(),
        "objective_caps": caps_payload,
        "objective_floors": floors_payload,
    }
    return OptimizationOperationSpec(
        operation_kind="single_objective",
        factory_id=fid,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        instance_digest=instance.instance_digest,
        requested_solver_family=request.solver_config.solver_family,
        ordered_objectives=(request.objective_spec,),
        canonical_operation_payload=payload,
    )


def build_lexicographic_operation_spec(
    instance: OptimizationInstance,
    objective_specs: Sequence[ObjectiveSpecification],
    *,
    factory_id: str,
    solver_family: str = "SciPy_HiGHS",
    budget: CampaignResourceBudget | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> OptimizationOperationSpec:
    """Build canonical operation identity for a lexicographic optimization campaign."""
    from .campaign_contracts import CampaignResourceBudget

    fid = str(factory_id).strip()
    active_budget = budget or CampaignResourceBudget()
    ordered = tuple(
        sorted(
            objective_specs,
            key=lambda s: (s.priority_rank is None, s.priority_rank or 0),
        )
    )
    scn_id = scenario.scenario_id if scenario is not None else instance.scenario_id
    scn_dig = scenario.scenario_digest if scenario is not None else instance.scenario_digest
    parent_dig = (
        parent_instance.instance_digest
        if parent_instance is not None
        else instance.parent_instance_digest
    )
    payload = {
        "schema_version": OPERATION_ATTESTATION_SCHEMA_VERSION,
        "operation_kind": "lexicographic",
        "factory_id": fid,
        "formulation_id": instance.formulation_id,
        "formulation_version": instance.formulation_version,
        "numerical_policy_id": instance.numerical_policy_id.value,
        "instance_digest": instance.instance_digest,
        "scenario_id": scn_id,
        "scenario_digest": scn_dig,
        "parent_instance_digest": parent_dig,
        "ordered_objectives": [o.model_dump() for o in ordered],
        "requested_solver_family": solver_family,
        "requested_campaign_budget": active_budget.model_dump(),
    }
    return OptimizationOperationSpec(
        operation_kind="lexicographic",
        factory_id=fid,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        instance_digest=instance.instance_digest,
        requested_solver_family=solver_family,
        ordered_objectives=ordered,
        canonical_operation_payload=payload,
    )


def build_epsilon_constraint_operation_spec(
    instance: OptimizationInstance,
    primary_objective: ObjectiveSpecification,
    constrained_objectives: Sequence[ObjectiveSpecification],
    epsilon_grid: Sequence[Mapping[str, Any]],
    *,
    factory_id: str,
    solver_family: str = "SciPy_HiGHS",
    budget: CampaignResourceBudget | None = None,
    tolerances: Mapping[str, float] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> OptimizationOperationSpec:
    """Build canonical operation identity for an epsilon-constraint campaign (including suffix grid)."""
    from .campaign_contracts import CampaignResourceBudget

    fid = str(factory_id).strip()
    active_budget = budget or CampaignResourceBudget()
    con_specs = tuple(constrained_objectives)
    all_specs = (primary_objective, *con_specs)
    scn_id = scenario.scenario_id if scenario is not None else instance.scenario_id
    scn_dig = scenario.scenario_digest if scenario is not None else instance.scenario_digest
    parent_dig = (
        parent_instance.instance_digest
        if parent_instance is not None
        else instance.parent_instance_digest
    )
    grid_payload = [{str(k): v for k, v in pt.items()} for pt in epsilon_grid]
    tol_payload = (
        {str(k): float(v) for k, v in sorted(tolerances.items())} if tolerances is not None else None
    )
    payload = {
        "schema_version": OPERATION_ATTESTATION_SCHEMA_VERSION,
        "operation_kind": "epsilon_constraint",
        "factory_id": fid,
        "formulation_id": instance.formulation_id,
        "formulation_version": instance.formulation_version,
        "numerical_policy_id": instance.numerical_policy_id.value,
        "instance_digest": instance.instance_digest,
        "scenario_id": scn_id,
        "scenario_digest": scn_dig,
        "parent_instance_digest": parent_dig,
        "primary_objective": primary_objective.model_dump(),
        "constrained_objectives": [o.model_dump() for o in con_specs],
        "ordered_objectives": [o.model_dump() for o in all_specs],
        "requested_solver_family": solver_family,
        "requested_campaign_budget": active_budget.model_dump(),
        "requested_epsilon_grid": grid_payload,
        "requested_tolerances": tol_payload,
    }
    return OptimizationOperationSpec(
        operation_kind="epsilon_constraint",
        factory_id=fid,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        instance_digest=instance.instance_digest,
        requested_solver_family=solver_family,
        ordered_objectives=all_specs,
        canonical_operation_payload=payload,
    )


def build_robust_allocation_operation_spec(
    scenario_instances: Sequence[OptimizationInstance],
    objective_spec: ObjectiveSpecification,
    mode: RobustMode,
    *,
    factory_id: str,
    budget: CampaignResourceBudget | None = None,
    compute_reference_optima: bool | None = None,
    allow_tolerance_qualified_regret: bool = False,
    solver_family: str = "SciPy_HiGHS",
    parent_instance: OptimizationInstance | None = None,
    scenario_definitions: Mapping[str, ScenarioDefinition] | None = None,
) -> OptimizationOperationSpec:
    """Build canonical operation identity for a finite-scenario robust allocation operation."""
    from .campaign_contracts import CampaignResourceBudget, RobustMode as _RobustMode

    fid = str(factory_id).strip()
    active_budget = budget or CampaignResourceBudget()
    first = scenario_instances[0] if scenario_instances else None
    formulation_id = (
        first.formulation_id
        if first is not None
        else (parent_instance.formulation_id if parent_instance is not None else "NONE")
    )
    formulation_version = (
        first.formulation_version
        if first is not None
        else (parent_instance.formulation_version if parent_instance is not None else "v0")
    )
    numerical_policy_id = (
        first.numerical_policy_id
        if first is not None
        else (
            parent_instance.numerical_policy_id
            if parent_instance is not None
            else NumericalPolicyId.DEC_LP_1E7_TOL
        )
    )
    root_instance_digest = (
        parent_instance.instance_digest
        if parent_instance is not None
        else (first.instance_digest if first is not None else "EMPTY_SCENARIO_SET")
    )
    scenario_ids: list[str] = []
    scenario_instance_digests: list[str] = []
    scenario_definition_digests: list[str | None] = []
    for inst in scenario_instances:
        sid = inst.scenario_id if inst.scenario_id is not None else inst.instance_id
        scenario_ids.append(sid)
        scenario_instance_digests.append(inst.instance_digest)
        s_def = scenario_definitions.get(sid) if scenario_definitions is not None else None
        scenario_definition_digests.append(
            s_def.scenario_digest if s_def is not None else inst.scenario_digest
        )

    eff_ref_optima = (
        True if mode == _RobustMode.MINIMAX_REGRET else bool(compute_reference_optima)
    )
    payload = {
        "schema_version": OPERATION_ATTESTATION_SCHEMA_VERSION,
        "operation_kind": "robust_allocation",
        "factory_id": fid,
        "formulation_id": formulation_id,
        "formulation_version": formulation_version,
        "numerical_policy_id": numerical_policy_id.value,
        "instance_digest": root_instance_digest,
        "parent_instance_digest": (
            parent_instance.instance_digest if parent_instance is not None else None
        ),
        "ordered_objectives": [objective_spec.model_dump()],
        "requested_solver_family": solver_family,
        "requested_campaign_budget": active_budget.model_dump(),
        "robust_mode": mode.value,
        "scenario_ids": scenario_ids,
        "scenario_instance_digests": scenario_instance_digests,
        "scenario_definition_digests": scenario_definition_digests,
        "requested_compute_reference_optima": compute_reference_optima,
        "effective_compute_reference_optima": eff_ref_optima,
        "allow_tolerance_qualified_regret": bool(allow_tolerance_qualified_regret),
    }
    return OptimizationOperationSpec(
        operation_kind="robust_allocation",
        factory_id=fid,
        formulation_id=formulation_id,
        formulation_version=formulation_version,
        numerical_policy_id=numerical_policy_id,
        instance_digest=root_instance_digest,
        requested_solver_family=solver_family,
        ordered_objectives=(objective_spec,),
        canonical_operation_payload=payload,
    )
