"""Trusted Optimization Consumer Interface (OR-WP08 Hardened).

Provides the smallest coherent host-controlled consumer interface exposing
verified Optimization outcomes (single-objective, lexicographic, finite
epsilon-constraint / evaluated-set Pareto, and finite-scenario robust
allocation) with authoritative factory scoping, authorization-before-existence
disclosure, revocation support, content identity, replay compatibility, and
strict semantic standing separation.

Trust & Governance Guarantees (OR-WP08 Section 6 Hardened):
- Host-controlled issuance: `OptimizationConsumerService` owns its private
  `AuthoritativeEvidenceStore` capability; arbitrary callers CANNOT seal or
  register fabricated consumer results or pass untrusted solver adapters to
  obtain a `PUBLISHED` consumer result.
- Authorization before existence disclosure: factory authorization & revocation
  are checked BEFORE store lookup; cross-factory `get_result` returns `None`
  identically to non-existent IDs (zero existence or owner disclosure).
- Untrusted caller adapters: rejected by default (`allow_injected_test_adapters=False`).
  Even when enabled for controlled testing, any injected adapter output is
  unconditionally tagged `contains_simulated_fault_evidence=True` and `WITHHELD`.
- Strictly separates solver-proven optima, tolerance-qualified optima, feasible
  incumbents, evaluated-set non-dominated candidates, economic estimates, and
  approved operational decisions (`is_approved_operational_decision` ALWAYS False).
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping, Sequence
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

from .attestation import (
    AttestationVerificationStatus,
    EffectiveSolverPolicyRecord,
    OptimizationOperationAttestation,
    build_epsilon_constraint_operation_spec,
    build_lexicographic_operation_spec,
    build_operation_attestation,
    build_robust_allocation_operation_spec,
    build_single_objective_operation_spec,
)
from .campaign_contracts import (
    CampaignResourceBudget,
    EpsilonConstraintResult,
    LexicographicOptimizationResult,
    OptimalityQualification,
    ParetoCoverageClaim,
    RobustMode,
    RobustOptimizationResult,
)
from .canonical import canonical_sha256, canonicalize, freeze_value
from .contracts import (
    NativeTerminationStatus,
    NonEmptyStr,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    ResultPublicationStatus,
    ScenarioDefinition,
)
from .evidence_authority import AuthoritativeEvidenceStore
from .execution import execute_optimization_request
from .execution_contracts import ExecutionDisposition, OptimizationExecutionReceipt
from .highs_adapter import SolverAdapter
from .multi_objective import (
    classify_optimality_qualification,
    execute_epsilon_constraint_optimization,
    execute_lexicographic_optimization,
)
from .registry import OptimizationRegistry
from .robust import execute_robust_optimization
from .verification_contracts import CandidateSolution, IndependentVerificationReport

_CURRENCY_UNITS = frozenset({"CUR", "EGP", "USD", "EUR"})


class ConsumerResultKind(StrEnum):
    SINGLE_OBJECTIVE = "single_objective"
    LEXICOGRAPHIC = "lexicographic"
    EPSILON_CONSTRAINT = "epsilon_constraint"
    ROBUST_ALLOCATION = "robust_allocation"


class ConsumerDecisionStanding(StrEnum):
    """Explicit semantic standing separating mathematical vs operational claims."""

    SOLVER_PROVEN_OPTIMUM = "solver_proven_optimum"
    TOLERANCE_QUALIFIED_OPTIMUM = "tolerance_qualified_optimum"
    FEASIBLE_INCUMBENT_ONLY = "feasible_incumbent_only"
    EVALUATED_SET_NON_DOMINATED = "evaluated_set_non_dominated"
    VERIFIED_FEASIBLE_ONLY = "verified_feasible_only"
    NON_PUBLISHABLE_OUTCOME = "non_publishable_outcome"


class _FrozenConsumerModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, arbitrary_types_allowed=True)

    def model_copy(
        self,
        *,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        """Re-validate invariants on every model_copy so approval/actuation cannot be bypassed."""
        data = {name: getattr(self, name) for name in self.__class__.model_fields}
        if update:
            data.update(update)
            if "result_digest" not in update and "result_digest" in data:
                data["result_digest"] = ""
            if "replay_fingerprint" not in update and "replay_fingerprint" in data:
                data["replay_fingerprint"] = ""
        return self.__class__.model_validate(data)


class ConsumerTrustVerification(_FrozenConsumerModel):
    """Outcome of verifying a consumer envelope against host authority & factory scope."""

    trusted: bool
    factory_scope_valid: bool
    digest_valid: bool
    seal_valid: bool
    store_registered: bool
    operation_attested: bool = False
    operation_match_valid: bool | None = None
    attestation_status: AttestationVerificationStatus = (
        AttestationVerificationStatus.UNATTESTED_HISTORICAL
    )
    attested_operation_digest: str | None = None
    errors: tuple[str, ...] = ()


class TrustedOptimizationConsumerResult(_FrozenConsumerModel):
    """Immutable, factory-scoped, host-sealed consumer envelope (OR-WP07/OR-WP08)."""

    result_id: UUID = Field(default_factory=uuid4)
    authority_store_id: NonEmptyStr
    factory_id: NonEmptyStr
    result_kind: ConsumerResultKind
    formulation_id: NonEmptyStr
    formulation_version: NonEmptyStr
    instance_digest: NonEmptyStr
    scenario_ids: tuple[str, ...] = ()
    scenario_instance_digests: tuple[str, ...] = ()
    numerical_policy_id: NumericalPolicyId
    objective_specs: tuple[ObjectiveSpecification, ...]
    candidate_digests: tuple[str, ...] = ()
    execution_receipt_digests: tuple[str, ...] = ()
    verification_report_digests: tuple[str, ...] = ()
    native_termination_statuses: tuple[NativeTerminationStatus, ...] = ()
    optimality_qualification: OptimalityQualification
    decision_standing: ConsumerDecisionStanding
    publication_status: ResultPublicationStatus
    outcome_status: NonEmptyStr
    coverage_claim: ParetoCoverageClaim = ParetoCoverageClaim.NOT_APPLICABLE
    is_globally_pareto_complete: bool = False
    is_economic_estimate_only: bool = False
    is_approved_operational_decision: bool = False
    is_automated_industrial_actuation: bool = False
    contains_simulated_fault_evidence: bool = False
    limitations: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    payload: Any = None
    operation_attestation: OptimizationOperationAttestation | None = None
    replay_fingerprint: str = ""
    result_digest: str = ""
    host_authority_seal: str = ""

    @field_validator("payload", mode="before")
    @classmethod
    def _freeze_payload(cls, v: Any) -> Any:
        return freeze_value(v)

    @field_serializer("payload")
    def _ser_payload(self, v: Any) -> Any:
        return canonicalize(v)

    def compute_expected_replay_fingerprint(self) -> str:
        """Deterministic content identity across identical replays (excludes random UUID)."""
        return canonical_sha256(
            {
                "factory_id": self.factory_id,
                "result_kind": self.result_kind.value,
                "formulation_id": self.formulation_id,
                "formulation_version": self.formulation_version,
                "instance_digest": self.instance_digest,
                "scenario_ids": list(self.scenario_ids),
                "scenario_instance_digests": list(self.scenario_instance_digests),
                "numerical_policy_id": self.numerical_policy_id.value,
                "objective_specs": [o.model_dump() for o in self.objective_specs],
                "candidate_digests": list(self.candidate_digests),
                "verification_report_digests": list(self.verification_report_digests),
                "optimality_qualification": self.optimality_qualification.value,
                "decision_standing": self.decision_standing.value,
                "publication_status": self.publication_status.value,
                "outcome_status": self.outcome_status,
                "payload": self.payload,
            }
        )

    def compute_expected_digest(self) -> str:
        payload: dict[str, Any] = {
            "result_id": str(self.result_id),
            "authority_store_id": self.authority_store_id,
            "factory_id": self.factory_id,
            "result_kind": self.result_kind.value,
            "formulation_id": self.formulation_id,
            "formulation_version": self.formulation_version,
            "instance_digest": self.instance_digest,
            "scenario_ids": list(self.scenario_ids),
            "scenario_instance_digests": list(self.scenario_instance_digests),
            "numerical_policy_id": self.numerical_policy_id.value,
            "objective_specs": [o.model_dump() for o in self.objective_specs],
            "candidate_digests": list(self.candidate_digests),
            "execution_receipt_digests": list(self.execution_receipt_digests),
            "verification_report_digests": list(self.verification_report_digests),
            "native_termination_statuses": [s.value for s in self.native_termination_statuses],
            "optimality_qualification": self.optimality_qualification.value,
            "decision_standing": self.decision_standing.value,
            "publication_status": self.publication_status.value,
            "outcome_status": self.outcome_status,
            "coverage_claim": self.coverage_claim.value,
            "is_globally_pareto_complete": self.is_globally_pareto_complete,
            "is_economic_estimate_only": self.is_economic_estimate_only,
            "contains_simulated_fault_evidence": self.contains_simulated_fault_evidence,
            "limitations": list(self.limitations),
            "errors": list(self.errors),
            "payload": self.payload,
            "replay_fingerprint": self.compute_expected_replay_fingerprint(),
        }
        if self.operation_attestation is not None:
            payload["operation_digest"] = self.operation_attestation.operation_digest
            payload["operation_attestation_digest"] = self.operation_attestation.attestation_digest
        return canonical_sha256(payload)

    @model_validator(mode="after")
    def _seal_invariants(self) -> Self:
        if self.is_approved_operational_decision:
            raise ValueError(
                "No Optimization consumer result may become an approved operational decision."
            )
        if self.is_automated_industrial_actuation:
            raise ValueError("Automated industrial actuation is strictly prohibited.")
        if self.is_globally_pareto_complete:
            raise ValueError("Finite evaluated sets must never claim global Pareto completeness.")
        if (
            self.contains_simulated_fault_evidence
            and self.publication_status == ResultPublicationStatus.PUBLISHED
        ):
            raise ValueError(
                "Simulated fault-injection outcomes cannot be PUBLISHED as consumer results."
            )
        if (
            self.publication_status == ResultPublicationStatus.PUBLISHED
            and self.decision_standing == ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME
        ):
            raise ValueError("NON_PUBLISHABLE_OUTCOME cannot carry PUBLISHED status.")
        if self.operation_attestation is not None:
            att = self.operation_attestation
            if att.operation_digest != att.compute_expected_operation_digest():
                raise ValueError("operation_attestation.operation_digest mismatch.")
            if att.attestation_digest != att.compute_expected_attestation_digest():
                raise ValueError("operation_attestation.attestation_digest mismatch.")
            if (
                self.publication_status == ResultPublicationStatus.PUBLISHED
                and not att.effective_policy_consistent
            ):
                raise ValueError(
                    "PUBLISHED consumer result requires effective_policy_consistent=True."
                )
        exp_rp = self.compute_expected_replay_fingerprint()
        if self.replay_fingerprint and self.replay_fingerprint != exp_rp:
            raise ValueError("Supplied replay_fingerprint does not match envelope contents.")
        object.__setattr__(self, "replay_fingerprint", exp_rp)
        exp_dig = self.compute_expected_digest()
        if self.result_digest and self.result_digest != exp_dig:
            raise ValueError("Supplied result_digest does not match envelope contents.")
        object.__setattr__(self, "result_digest", exp_dig)
        return self


def _has_financial_unit(specs: Sequence[ObjectiveSpecification]) -> bool:
    return any(s.unit in _CURRENCY_UNITS for s in specs)


def _standing_from_qual(
    pub: ResultPublicationStatus, qual: OptimalityQualification
) -> ConsumerDecisionStanding:
    if pub != ResultPublicationStatus.PUBLISHED:
        return ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME
    if qual == OptimalityQualification.SOLVER_PROVEN_OPTIMAL:
        return ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM
    if qual == OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE:
        return ConsumerDecisionStanding.TOLERANCE_QUALIFIED_OPTIMUM
    if qual == OptimalityQualification.FEASIBLE_INCUMBENT_ONLY:
        return ConsumerDecisionStanding.FEASIBLE_INCUMBENT_ONLY
    return ConsumerDecisionStanding.VERIFIED_FEASIBLE_ONLY


class OptimizationConsumerService:
    """Host-controlled trusted facade exposing verified Optimization outcomes."""

    def __init__(
        self,
        registry: OptimizationRegistry,
        *,
        evidence_store: AuthoritativeEvidenceStore | None = None,
        authorized_factories: Iterable[str] | None = None,
        allow_injected_test_adapters: bool = False,
    ) -> None:
        self._registry = registry
        self._store = evidence_store or AuthoritativeEvidenceStore()
        self._allow_injected = bool(allow_injected_test_adapters)
        self._auth_lock = threading.RLock()
        self._allowed_factories: set[str] | None = (
            {str(f).strip() for f in authorized_factories if str(f).strip()}
            if authorized_factories is not None
            else None
        )
        self._revoked_factories: set[str] = set()

    @property
    def authority_store_id(self) -> str:
        """Public read-only identifier of the host authority store."""
        return self._store.store_id

    @property
    def evidence_store(self) -> AuthoritativeEvidenceStore:
        """Read-only reference to the host store (signing/minting are capability-gated)."""
        return self._store

    def revoke_factory(self, factory_id: str) -> None:
        """Revoke a factory's authorization for execution, retrieval, and verification."""
        fid = str(factory_id).strip()
        if not fid:
            raise ValueError("factory_id must be a non-empty string.")
        with self._auth_lock:
            self._revoked_factories.add(fid)

    def authorize_factory(self, factory_id: str) -> None:
        """Explicitly authorize (or re-authorize) a factory_id."""
        fid = str(factory_id).strip()
        if not fid:
            raise ValueError("factory_id must be a non-empty string.")
        with self._auth_lock:
            self._revoked_factories.discard(fid)
            if self._allowed_factories is not None:
                self._allowed_factories.add(fid)

    def is_factory_authorized(self, factory_id: str) -> tuple[bool, str | None]:
        """Check factory authorization strictly BEFORE accessing or disclosing any record."""
        if not isinstance(factory_id, str) or not factory_id.strip():
            return False, "INVALID_FACTORY_ID"
        fid = factory_id.strip()
        with self._auth_lock:
            if fid in self._revoked_factories:
                return False, "FACTORY_AUTHORIZATION_REVOKED"
            if self._allowed_factories is not None and fid not in self._allowed_factories:
                return False, "FACTORY_NOT_AUTHORIZED"
        return True, None

    def _enforce_factory_auth(self, factory_id: str) -> str:
        ok, err = self.is_factory_authorized(factory_id)
        if not ok:
            raise PermissionError(err or "FACTORY_NOT_AUTHORIZED")
        return factory_id.strip()

    def _check_injected_adapter(self, has_injected: bool) -> None:
        if has_injected and not self._allow_injected:
            raise PermissionError("UNTRUSTED_CALLER_ADAPTER_PROHIBITED")

    def _seal_and_store(
        self, unsealed: TrustedOptimizationConsumerResult
    ) -> TrustedOptimizationConsumerResult:
        if unsealed.operation_attestation is not None:
            att = unsealed.operation_attestation
            if (
                att.operation_kind != unsealed.result_kind.value
                or att.factory_id != unsealed.factory_id
                or att.formulation_id != unsealed.formulation_id
                or att.formulation_version != unsealed.formulation_version
                or att.numerical_policy_id != unsealed.numerical_policy_id
                or att.instance_digest != unsealed.instance_digest
                or att.ordered_objectives != unsealed.objective_specs
            ):
                raise ValueError(
                    "operation_attestation core fields do not match consumer envelope."
                )
        cap = self._store._host_capability
        seal = self._store._seal_digest("consumer_result", unsealed.result_digest, capability=cap)
        sealed = unsealed.model_copy(update={"host_authority_seal": seal})
        self._store._register_consumer_result(
            capability=cap,
            factory_id=sealed.factory_id,
            result_id=str(sealed.result_id),
            envelope=sealed,
        )
        return sealed

    def run_single_objective(
        self,
        request: OptimizationExecutionRequest,
        instance: OptimizationInstance,
        *,
        objective_caps: Mapping[str, Any] | None = None,
        objective_floors: Mapping[str, Any] | None = None,
        scenario: ScenarioDefinition | None = None,
        parent_instance: OptimizationInstance | None = None,
        adapter: SolverAdapter | None = None,
    ) -> tuple[
        TrustedOptimizationConsumerResult,
        OptimizationExecutionReceipt,
        CandidateSolution | None,
        IndependentVerificationReport | None,
    ]:
        """Execute a single-objective request and return a host-sealed consumer envelope."""
        fid = self._enforce_factory_auth(request.factory_id)
        has_injected = adapter is not None
        self._check_injected_adapter(has_injected)

        op_spec = build_single_objective_operation_spec(
            request,
            instance,
            objective_caps=objective_caps,
            objective_floors=objective_floors,
            scenario=scenario,
            parent_instance=parent_instance,
        )
        rec, cand, rep = execute_optimization_request(
            self._registry,
            request,
            instance,
            objective_caps=objective_caps,
            objective_floors=objective_floors,
            scenario=scenario,
            parent_instance=parent_instance,
            adapter=adapter,
        )
        qual = classify_optimality_qualification(rec, request.solver_config.requested_mip_rel_gap)
        lims: list[str] = []
        is_sim = rec.is_simulated_fault or has_injected
        pub = rec.publication_status
        policies: tuple[EffectiveSolverPolicyRecord, ...] = (
            (rec.effective_solver_policy,) if rec.effective_solver_policy is not None else ()
        )
        policy_ok = bool(policies) and all(p.policy_consistent for p in policies)
        if is_sim and pub == ResultPublicationStatus.PUBLISHED:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("SIMULATED_FAULT_EVIDENCE_WITHHELD_FROM_CONSUMER_PUBLICATION")
        if pub == ResultPublicationStatus.PUBLISHED and not policy_ok:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("EFFECTIVE_SOLVER_POLICY_INCONSISTENT_WITHHELD")
        if _has_financial_unit((request.objective_spec,)):
            lims.append("ECONOMIC_ESTIMATE_ONLY:not_audited_accounting_or_realized_cash_authority")
        standing = _standing_from_qual(pub, qual)
        attestation = build_operation_attestation(
            op_spec,
            effective_solver_policies=policies,
            force_policy_inconsistent=(pub == ResultPublicationStatus.PUBLISHED and not policy_ok),
        )
        env = self._seal_and_store(
            TrustedOptimizationConsumerResult(
                authority_store_id=self._store.store_id,
                factory_id=fid,
                result_kind=ConsumerResultKind.SINGLE_OBJECTIVE,
                formulation_id=instance.formulation_id,
                formulation_version=instance.formulation_version,
                instance_digest=instance.instance_digest,
                scenario_ids=(instance.scenario_id,) if instance.scenario_id else (),
                scenario_instance_digests=(
                    (instance.instance_digest,) if instance.scenario_id else ()
                ),
                numerical_policy_id=instance.numerical_policy_id,
                objective_specs=(request.objective_spec,),
                candidate_digests=(cand.candidate_digest,) if cand else (),
                execution_receipt_digests=(rec.receipt_digest,),
                verification_report_digests=(rep.report_digest,) if rep else (),
                native_termination_statuses=(rec.native_status,),
                optimality_qualification=qual,
                decision_standing=standing,
                publication_status=pub,
                outcome_status=rec.disposition.value,
                is_economic_estimate_only=_has_financial_unit((request.objective_spec,)),
                contains_simulated_fault_evidence=is_sim,
                limitations=tuple(lims),
                errors=rec.errors,
                operation_attestation=attestation,
                payload={
                    "objective_id": request.objective_spec.objective_id,
                    "objective_unit": request.objective_spec.unit,
                    "recomputed_objective": rec.recomputed_objective,
                    "available_bound": rec.available_bound,
                    "available_mip_rel_gap": rec.available_mip_rel_gap,
                    "verified_feasible": rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE,
                },
            )
        )
        return env, rec, cand, rep

    def run_lexicographic(
        self,
        instance: OptimizationInstance,
        objective_specs: Sequence[ObjectiveSpecification],
        *,
        factory_id: str,
        solver_family: str = "SciPy_HiGHS",
        budget: CampaignResourceBudget | None = None,
        requested_by: str = "consumer_lexicographic",
        scenario: ScenarioDefinition | None = None,
        parent_instance: OptimizationInstance | None = None,
        adapter: SolverAdapter | None = None,
        stage_adapters: Mapping[int, SolverAdapter] | None = None,
    ) -> tuple[TrustedOptimizationConsumerResult, LexicographicOptimizationResult]:
        """Execute a lexicographic campaign and return a host-sealed consumer envelope."""
        fid = self._enforce_factory_auth(factory_id)
        has_injected = (adapter is not None) or bool(stage_adapters)
        self._check_injected_adapter(has_injected)

        op_spec = build_lexicographic_operation_spec(
            instance,
            objective_specs,
            factory_id=fid,
            solver_family=solver_family,
            budget=budget,
            scenario=scenario,
            parent_instance=parent_instance,
        )
        res = execute_lexicographic_optimization(
            self._registry,
            instance,
            objective_specs,
            solver_family=solver_family,
            budget=budget,
            factory_id=fid,
            requested_by=requested_by,
            scenario=scenario,
            parent_instance=parent_instance,
            adapter=adapter,
            stage_adapters=stage_adapters,
        )
        lims = list(res.limitations)
        is_sim = res.contains_simulated_fault_evidence or has_injected
        pub = res.publication_status
        policies = tuple(
            sp.receipt.effective_solver_policy
            for sp in res.subproblems
            if sp.receipt.effective_solver_policy is not None
        )
        policy_ok = (len(policies) == len(res.subproblems)) and bool(policies) and all(
            p.policy_consistent for p in policies
        )
        if is_sim and pub == ResultPublicationStatus.PUBLISHED:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("SIMULATED_FAULT_EVIDENCE_WITHHELD_FROM_CONSUMER_PUBLICATION")
        if pub == ResultPublicationStatus.PUBLISHED and not policy_ok:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("EFFECTIVE_SOLVER_POLICY_INCONSISTENT_WITHHELD")
        if _has_financial_unit(res.ordered_objectives):
            lims.append("ECONOMIC_ESTIMATE_ONLY:not_audited_accounting_or_realized_cash_authority")
        standing = _standing_from_qual(pub, res.optimality_qualification)
        attestation = build_operation_attestation(
            op_spec,
            effective_solver_policies=policies,
            force_policy_inconsistent=(pub == ResultPublicationStatus.PUBLISHED and not policy_ok),
        )
        env = self._seal_and_store(
            TrustedOptimizationConsumerResult(
                authority_store_id=self._store.store_id,
                factory_id=fid,
                result_kind=ConsumerResultKind.LEXICOGRAPHIC,
                formulation_id=instance.formulation_id,
                formulation_version=instance.formulation_version,
                instance_digest=instance.instance_digest,
                scenario_ids=(instance.scenario_id,) if instance.scenario_id else (),
                scenario_instance_digests=(
                    (instance.instance_digest,) if instance.scenario_id else ()
                ),
                numerical_policy_id=instance.numerical_policy_id,
                objective_specs=res.ordered_objectives,
                candidate_digests=(
                    (res.final_candidate.candidate_digest,) if res.final_candidate else ()
                ),
                execution_receipt_digests=tuple(
                    sp.receipt.receipt_digest for sp in res.subproblems
                ),
                verification_report_digests=(
                    (res.verification_report.report_digest,) if res.verification_report else ()
                ),
                native_termination_statuses=tuple(
                    sp.receipt.native_status for sp in res.subproblems
                ),
                optimality_qualification=res.optimality_qualification,
                decision_standing=standing,
                publication_status=pub,
                outcome_status=res.status.value,
                is_economic_estimate_only=_has_financial_unit(res.ordered_objectives),
                contains_simulated_fault_evidence=is_sim,
                limitations=tuple(lims),
                errors=res.errors,
                operation_attestation=attestation,
                payload={
                    "final_objective_vector": res.final_objective_vector,
                    "lexicographic_optimality_proven": res.lexicographic_optimality_proven,
                    "stages_executed": len(res.subproblems),
                },
            )
        )
        return env, res

    def run_epsilon_constraint(
        self,
        instance: OptimizationInstance,
        primary_objective: ObjectiveSpecification,
        constrained_objectives: Sequence[ObjectiveSpecification],
        epsilon_grid: Sequence[Mapping[str, Any]],
        *,
        factory_id: str,
        solver_family: str = "SciPy_HiGHS",
        budget: CampaignResourceBudget | None = None,
        requested_by: str = "consumer_epsilon",
        tolerances: Mapping[str, float] | None = None,
        scenario: ScenarioDefinition | None = None,
        parent_instance: OptimizationInstance | None = None,
        adapter: SolverAdapter | None = None,
        sample_adapters: Mapping[int, SolverAdapter] | None = None,
    ) -> tuple[TrustedOptimizationConsumerResult, EpsilonConstraintResult]:
        """Execute a finite epsilon-constraint campaign and return a host-sealed envelope."""
        fid = self._enforce_factory_auth(factory_id)
        has_injected = (adapter is not None) or bool(sample_adapters)
        self._check_injected_adapter(has_injected)

        op_spec = build_epsilon_constraint_operation_spec(
            instance,
            primary_objective,
            constrained_objectives,
            epsilon_grid,
            factory_id=fid,
            solver_family=solver_family,
            budget=budget,
            tolerances=tolerances,
            scenario=scenario,
            parent_instance=parent_instance,
        )
        res = execute_epsilon_constraint_optimization(
            self._registry,
            instance,
            primary_objective,
            constrained_objectives,
            epsilon_grid,
            solver_family=solver_family,
            budget=budget,
            factory_id=fid,
            requested_by=requested_by,
            tolerances=tolerances,
            scenario=scenario,
            parent_instance=parent_instance,
            adapter=adapter,
            sample_adapters=sample_adapters,
        )
        all_specs = (primary_objective, *tuple(constrained_objectives))
        lims = list(res.limitations)
        is_sim = res.contains_simulated_fault_evidence or has_injected
        pub = res.publication_status
        policies = tuple(
            sp.receipt.effective_solver_policy
            for sp in res.subproblems
            if sp.receipt.effective_solver_policy is not None
        )
        policy_ok = (len(policies) == len(res.subproblems)) and bool(policies) and all(
            p.policy_consistent for p in policies
        )
        if is_sim and pub == ResultPublicationStatus.PUBLISHED:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("SIMULATED_FAULT_EVIDENCE_WITHHELD_FROM_CONSUMER_PUBLICATION")
        if pub == ResultPublicationStatus.PUBLISHED and not policy_ok:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("EFFECTIVE_SOLVER_POLICY_INCONSISTENT_WITHHELD")
        if _has_financial_unit(all_specs):
            lims.append("ECONOMIC_ESTIMATE_ONLY:not_audited_accounting_or_realized_cash_authority")
        standing = (
            ConsumerDecisionStanding.EVALUATED_SET_NON_DOMINATED
            if pub == ResultPublicationStatus.PUBLISHED and len(res.non_dominated_frontier) > 0
            else ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME
        )
        frontier_quals = {c.optimality_qualification for c in res.non_dominated_frontier}
        if not frontier_quals or pub != ResultPublicationStatus.PUBLISHED:
            agg_qual = OptimalityQualification.NOT_AVAILABLE
        elif frontier_quals == {OptimalityQualification.SOLVER_PROVEN_OPTIMAL}:
            agg_qual = OptimalityQualification.SOLVER_PROVEN_OPTIMAL
        elif frontier_quals <= {
            OptimalityQualification.SOLVER_PROVEN_OPTIMAL,
            OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE,
        }:
            agg_qual = OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
        else:
            agg_qual = OptimalityQualification.FEASIBLE_INCUMBENT_ONLY

        attestation = build_operation_attestation(
            op_spec,
            effective_solver_policies=policies,
            force_policy_inconsistent=(pub == ResultPublicationStatus.PUBLISHED and not policy_ok),
        )
        env = self._seal_and_store(
            TrustedOptimizationConsumerResult(
                authority_store_id=self._store.store_id,
                factory_id=fid,
                result_kind=ConsumerResultKind.EPSILON_CONSTRAINT,
                formulation_id=instance.formulation_id,
                formulation_version=instance.formulation_version,
                instance_digest=instance.instance_digest,
                scenario_ids=(instance.scenario_id,) if instance.scenario_id else (),
                scenario_instance_digests=(
                    (instance.instance_digest,) if instance.scenario_id else ()
                ),
                numerical_policy_id=instance.numerical_policy_id,
                objective_specs=all_specs,
                candidate_digests=tuple(
                    c.candidate_digest
                    for c in res.non_dominated_frontier
                    if c.candidate_digest is not None
                ),
                execution_receipt_digests=tuple(
                    sp.receipt.receipt_digest for sp in res.subproblems
                ),
                verification_report_digests=(
                    (res.verification_report.report_digest,) if res.verification_report else ()
                ),
                native_termination_statuses=tuple(
                    sp.receipt.native_status for sp in res.subproblems
                ),
                optimality_qualification=agg_qual,
                decision_standing=standing,
                publication_status=pub,
                outcome_status=res.status.value,
                coverage_claim=ParetoCoverageClaim.EVALUATED_SET_NON_DOMINATED_ONLY,
                is_globally_pareto_complete=False,
                is_economic_estimate_only=_has_financial_unit(all_specs),
                contains_simulated_fault_evidence=is_sim,
                limitations=tuple(lims),
                errors=res.errors,
                operation_attestation=attestation,
                payload={
                    "samples_executed": len(res.subproblems),
                    "evaluated_feasible_count": len(res.evaluated_candidates),
                    "non_dominated_frontier": [
                        {
                            "candidate_label": c.candidate_label,
                            "candidate_digest": c.candidate_digest,
                            "objective_vector": c.objective_vector,
                            "objective_units": c.objective_units,
                            "optimality_qualification": c.optimality_qualification.value,
                        }
                        for c in res.non_dominated_frontier
                    ],
                },
            )
        )
        return env, res

    def run_robust_allocation(
        self,
        scenario_instances: Sequence[OptimizationInstance],
        objective_spec: ObjectiveSpecification,
        mode: RobustMode,
        *,
        factory_id: str,
        budget: CampaignResourceBudget | None = None,
        compute_reference_optima: bool | None = None,
        allow_tolerance_qualified_regret: bool = False,
        solver_family: str = "SciPy_HiGHS",
        requested_by: str = "consumer_robust",
        parent_instance: OptimizationInstance | None = None,
        scenario_definitions: Mapping[str, ScenarioDefinition] | None = None,
        reference_adapters: Mapping[str, SolverAdapter] | None = None,
        epigraph_adapter: SolverAdapter | None = None,
    ) -> tuple[TrustedOptimizationConsumerResult, RobustOptimizationResult]:
        """Execute a finite-scenario robust allocation run and return a sealed envelope."""
        fid = self._enforce_factory_auth(factory_id)
        has_injected = (epigraph_adapter is not None) or bool(reference_adapters)
        self._check_injected_adapter(has_injected)

        op_spec = build_robust_allocation_operation_spec(
            scenario_instances,
            objective_spec,
            mode,
            factory_id=fid,
            budget=budget,
            compute_reference_optima=compute_reference_optima,
            allow_tolerance_qualified_regret=allow_tolerance_qualified_regret,
            solver_family=solver_family,
            parent_instance=parent_instance,
            scenario_definitions=scenario_definitions,
        )
        res = execute_robust_optimization(
            self._registry,
            scenario_instances,
            objective_spec,
            mode,
            budget=budget,
            compute_reference_optima=compute_reference_optima,
            allow_tolerance_qualified_regret=allow_tolerance_qualified_regret,
            evidence_store=self._store,
            solver_family=solver_family,
            factory_id=fid,
            requested_by=requested_by,
            parent_instance=parent_instance,
            scenario_definitions=scenario_definitions,
            reference_adapters=reference_adapters,
            epigraph_adapter=epigraph_adapter,
        )
        first = scenario_instances[0] if scenario_instances else None
        lims = list(res.limitations)
        is_sim = res.contains_simulated_fault_evidence or has_injected
        pub = res.publication_status
        policies_list: list[EffectiveSolverPolicyRecord] = [
            r.reference_receipt.effective_solver_policy
            for r in res.reference_optima
            if r.reference_receipt.effective_solver_policy is not None
        ]
        if res.epigraph_receipt is not None and res.epigraph_receipt.effective_solver_policy is not None:
            policies_list.append(res.epigraph_receipt.effective_solver_policy)
        policies = tuple(policies_list)
        epi_policy_ok = (
            res.epigraph_receipt is not None
            and res.epigraph_receipt.effective_solver_policy is not None
            and res.epigraph_receipt.effective_solver_policy.policy_consistent
        )
        policy_ok = epi_policy_ok and (
            len(policies_list) == len(res.reference_optima) + 1
        ) and all(p.policy_consistent for p in policies_list)
        if is_sim and pub == ResultPublicationStatus.PUBLISHED:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("SIMULATED_FAULT_EVIDENCE_WITHHELD_FROM_CONSUMER_PUBLICATION")
        if pub == ResultPublicationStatus.PUBLISHED and not policy_ok:
            pub = ResultPublicationStatus.WITHHELD
            lims.append("EFFECTIVE_SOLVER_POLICY_INCONSISTENT_WITHHELD")
        if _has_financial_unit((objective_spec,)):
            lims.append("ECONOMIC_ESTIMATE_ONLY:not_audited_accounting_or_realized_cash_authority")
        standing = _standing_from_qual(pub, res.optimality_qualification)
        term_statuses: list[NativeTerminationStatus] = [
            r.reference_receipt.native_status for r in res.reference_optima
        ]
        if res.native_termination_status is not None:
            term_statuses.append(res.native_termination_status)

        receipt_digests = [r.reference_receipt.receipt_digest for r in res.reference_optima]
        if res.epigraph_receipt is not None:
            receipt_digests.append(res.epigraph_receipt.receipt_digest)

        attestation = build_operation_attestation(
            op_spec,
            effective_solver_policies=policies,
            force_policy_inconsistent=(pub == ResultPublicationStatus.PUBLISHED and not policy_ok),
        )
        env = self._seal_and_store(
            TrustedOptimizationConsumerResult(
                authority_store_id=self._store.store_id,
                factory_id=fid,
                result_kind=ConsumerResultKind.ROBUST_ALLOCATION,
                formulation_id=(
                    first.formulation_id if first else (res.compatibility.formulation_id or "NONE")
                ),
                formulation_version=(
                    first.formulation_version
                    if first
                    else (res.compatibility.formulation_version or "v0")
                ),
                instance_digest=(
                    parent_instance.instance_digest
                    if parent_instance is not None
                    else (first.instance_digest if first else "EMPTY_SCENARIO_SET")
                ),
                scenario_ids=res.compatibility.scenario_ids,
                scenario_instance_digests=tuple(s.instance_digest for s in scenario_instances),
                numerical_policy_id=(
                    first.numerical_policy_id if first else NumericalPolicyId.DEC_LP_1E7_TOL
                ),
                objective_specs=(objective_spec,),
                candidate_digests=tuple(
                    r.trusted_evidence.candidate_digest
                    for r in res.reference_optima
                    if r.trusted_evidence is not None
                ),
                execution_receipt_digests=tuple(receipt_digests),
                verification_report_digests=(
                    (res.verification_report.report_digest,) if res.verification_report else ()
                ),
                native_termination_statuses=tuple(term_statuses),
                optimality_qualification=res.optimality_qualification,
                decision_standing=standing,
                publication_status=pub,
                outcome_status=res.status.value,
                is_economic_estimate_only=_has_financial_unit((objective_spec,)),
                contains_simulated_fault_evidence=is_sim,
                limitations=tuple(lims),
                errors=res.errors,
                operation_attestation=attestation,
                payload={
                    "robust_mode": mode.value,
                    "recomputed_worst_case": res.recomputed_worst_case,
                    "recomputed_max_regret": res.recomputed_max_regret,
                    "recomputed_max_regret_upper_bound": res.recomputed_max_regret_upper_bound,
                    "regret_is_exact": res.regret_is_exact,
                    "reference_authority_mode": (
                        res.verification_report.reference_authority_mode.value
                        if res.verification_report
                        else None
                    ),
                    "shared_decision_values": (
                        res.shared_decision_values
                        if pub == ResultPublicationStatus.PUBLISHED
                        else None
                    ),
                },
            )
        )
        return env, res

    def get_result(
        self, result_id: UUID | str, *, factory_id: str
    ) -> TrustedOptimizationConsumerResult | None:
        """Authorization-first, non-disclosing factory-scoped result retrieval.

        Checks factory authorization BEFORE accessing the store. Returns `None`
        identically whether `result_id` does not exist or belongs to another
        factory (zero existence or owner disclosure).
        """
        fid = self._enforce_factory_auth(factory_id)
        return self._store.get_scoped_consumer_result(factory_id=fid, result_id=str(result_id))

    def verify_consumer_result(
        self,
        envelope: TrustedOptimizationConsumerResult,
        *,
        expected_factory_id: str,
        expected_operation_digest: str | None = None,
        require_operation_attestation: bool = False,
    ) -> ConsumerTrustVerification:
        """Verify factory authorization, scope, digest, store registration, HMAC seal, and operation attestation."""
        errs: list[str] = []
        auth_ok, auth_err = self.is_factory_authorized(expected_factory_id)
        if not auth_ok:
            return ConsumerTrustVerification(
                trusted=False,
                factory_scope_valid=False,
                digest_valid=False,
                seal_valid=False,
                store_registered=False,
                operation_attested=False,
                operation_match_valid=(False if expected_operation_digest is not None else None),
                attestation_status=(
                    AttestationVerificationStatus.MISSING_REQUIRED_ATTESTATION
                    if (require_operation_attestation or expected_operation_digest is not None)
                    else AttestationVerificationStatus.UNATTESTED_HISTORICAL
                ),
                errors=(auth_err or "FACTORY_NOT_AUTHORIZED",),
            )
        fid = expected_factory_id.strip()
        factory_ok = envelope.factory_id == fid
        if not factory_ok:
            errs.append("FACTORY_SCOPE_MISMATCH")

        digest_ok = (
            envelope.result_digest == envelope.compute_expected_digest()
            and envelope.replay_fingerprint == envelope.compute_expected_replay_fingerprint()
        )
        if not digest_ok:
            errs.append("CONSUMER_ENVELOPE_DIGEST_MISMATCH")

        stored = (
            self._store.get_scoped_consumer_result(
                factory_id=fid, result_id=str(envelope.result_id)
            )
            if factory_ok
            else None
        )
        store_ok = stored is not None and stored == envelope
        if not store_ok:
            errs.append("UNREGISTERED_OR_FORGED_CONSUMER_RESULT")

        seal_ok = envelope.authority_store_id == self._store.store_id and self._store.verify_seal(
            "consumer_result", envelope.result_digest, envelope.host_authority_seal
        )
        if not seal_ok:
            errs.append("INVALID_HOST_AUTHORITY_SEAL")

        att = envelope.operation_attestation
        op_attested = False
        op_match: bool | None = True if expected_operation_digest is not None else None
        attested_dig: str | None = None

        if att is None:
            op_attested = False
            if require_operation_attestation or expected_operation_digest is not None:
                att_status = AttestationVerificationStatus.MISSING_REQUIRED_ATTESTATION
                op_match = False if expected_operation_digest is not None else None
                errs.append("HISTORICAL_UNATTESTED_ENVELOPE_REJECTED")
            else:
                att_status = AttestationVerificationStatus.UNATTESTED_HISTORICAL
                op_match = None
        else:
            att_valid = (
                att.operation_digest == att.compute_expected_operation_digest()
                and att.attestation_digest == att.compute_expected_attestation_digest()
                and all(p.policy_digest == p.compute_expected_digest() for p in att.effective_solver_policies)
                and att.operation_kind == envelope.result_kind.value
                and att.factory_id == envelope.factory_id
                and att.formulation_id == envelope.formulation_id
                and att.formulation_version == envelope.formulation_version
                and att.numerical_policy_id == envelope.numerical_policy_id
                and att.instance_digest == envelope.instance_digest
                and att.ordered_objectives == envelope.objective_specs
                and (
                    envelope.publication_status != ResultPublicationStatus.PUBLISHED
                    or att.effective_policy_consistent
                )
            )
            if not att_valid:
                att_status = AttestationVerificationStatus.ATTESTATION_INVALID
                op_attested = False
                op_match = False if expected_operation_digest is not None else None
                errs.append("INVALID_OPERATION_ATTESTATION")
            elif expected_operation_digest is not None and att.operation_digest != expected_operation_digest:
                att_status = AttestationVerificationStatus.OPERATION_MISMATCH
                op_attested = True
                op_match = False
                attested_dig = att.operation_digest
                errs.append("OPERATION_ATTESTATION_MISMATCH")
            else:
                att_status = AttestationVerificationStatus.VERIFIED_ATTESTED
                op_attested = True
                op_match = True if expected_operation_digest is not None else None
                attested_dig = att.operation_digest

        return ConsumerTrustVerification(
            trusted=(factory_ok and digest_ok and seal_ok and store_ok and len(errs) == 0),
            factory_scope_valid=factory_ok,
            digest_valid=digest_ok,
            seal_valid=seal_ok,
            store_registered=store_ok,
            operation_attested=op_attested,
            operation_match_valid=op_match,
            attestation_status=att_status,
            attested_operation_digest=attested_dig,
            errors=tuple(errs),
        )
