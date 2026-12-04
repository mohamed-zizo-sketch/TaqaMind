"""Scoped, process-local composition with the published Optimization consumer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from threading import Lock
from uuid import UUID

from pydantic import model_validator

from taqamind.analytics.contracts import ResultAvailability
from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.analytics.numeric import parse_financial_decimal
from taqamind.core.contracts.target import ContractVersion
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.optimization import (
    AttestationVerificationStatus,
    CampaignResourceBudget,
    CampaignStatus,
    ConsumerResultKind,
    NativeTerminationStatus,
    ObjectiveSpecification,
    OptimizationConsumerService,
    OptimizationExecutionReceipt,
    OptimizationExecutionRequest,
    OptimizationInstance,
    OptimizationOperationSpec,
    OptimizationRegistry,
    ProvenanceOrigin,
    ResultPublicationStatus,
    RobustMode,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
    SubproblemExecutionRecord,
    TrustedOptimizationConsumerResult,
    build_epsilon_constraint_operation_spec,
    build_lexicographic_operation_spec,
    build_robust_allocation_operation_spec,
    build_single_objective_operation_spec,
    canonicalize,
)

from .contracts import Label, Outcome, StageOutcome, fingerprint
from .decision import CustomerDecisionRequest, CustomerDecisionResult, CustomerDecisionWorkflow
from .measurements import Digest, FrozenEvidence, ZonedTime


class PlanningOrigin(StrEnum):
    QUALIFIED_PREDICTED = "qualified_predicted"
    APPROVED_ECONOMIC = "approved_economic"
    OBSERVED_INDUSTRIAL = "observed_industrial"
    OWNER_AUTHORIZED_POLICY = "owner_authorized_policy"
    HYPOTHETICAL_PLANNING = "hypothetical_planning"


class PlanningRequest(FrozenEvidence):
    """Caller command with references only. The host resolves all mathematical inputs."""

    scope: ModelScope
    contract_version: ContractVersion
    request_id: UUID
    plan_ref: Label
    as_of: ZonedTime
    customer_decision: CustomerDecisionRequest | None = None

    @model_validator(mode="after")
    def _scope_customer_decision(self) -> PlanningRequest:
        if self.customer_decision is not None:
            valuation = self.customer_decision.valuation
            if (valuation.scope, valuation.contract_version) != (self.scope, self.contract_version):
                raise ValueError("CUSTOMER_DECISION_SCOPE_OR_CONTRACT_MISMATCH")
        return self


class PlanningEvidence(FrozenEvidence):
    """Immutable identity of source evidence independently admitted by the host."""

    origin: PlanningOrigin
    reference: Label
    sha256: Digest


class AllocationPrice(FrozenEvidence):
    """Material-unit BA coefficient binding for an exact Food allocation arc."""

    arc: tuple[Label, Label]
    material_code: Label
    accounting_scope: Label


@dataclass(frozen=True, slots=True)
class SingleObjective:
    instance: OptimizationInstance
    objective: ObjectiveSpecification
    solver: SolverConfigurationDescriptor


@dataclass(frozen=True, slots=True)
class Lexicographic:
    instance: OptimizationInstance
    objectives: tuple[ObjectiveSpecification, ...]
    budget: CampaignResourceBudget | None = None


@dataclass(frozen=True, slots=True)
class EpsilonConstraint:
    instance: OptimizationInstance
    primary: ObjectiveSpecification
    constrained: tuple[ObjectiveSpecification, ...]
    grid: tuple[tuple[tuple[str, int | Decimal], ...], ...]
    budget: CampaignResourceBudget | None = None


@dataclass(frozen=True, slots=True)
class RobustAllocation:
    parent: OptimizationInstance
    scenarios: tuple[tuple[ScenarioDefinition, OptimizationInstance], ...]
    objective: ObjectiveSpecification
    mode: RobustMode
    budget: CampaignResourceBudget | None = None


type PlanningOperation = SingleObjective | Lexicographic | EpsilonConstraint | RobustAllocation


@dataclass(frozen=True, slots=True)
class ScopedPlan:
    """Host-resolved versioned plan. Evidence references bind owner approval and input content."""

    scope: ModelScope
    contract_version: str
    reference: str
    evidence: tuple[PlanningEvidence, ...]
    operation: PlanningOperation
    prices: tuple[AllocationPrice, ...] = ()


@dataclass(frozen=True, slots=True)
class PlanningResult:
    stage: StageOutcome
    customer: CustomerDecisionResult | None = None
    candidate: TrustedOptimizationConsumerResult | None = None
    dependency_sha256: str | None = None
    prices: tuple[EffectivePriceSpec, ...] = ()
    evidence: tuple[PlanningEvidence, ...] = ()
    replayed: bool = False

    @property
    def human_approval_required(self) -> bool:
        return self.candidate is not None


@dataclass(slots=True)
class _Reservation:
    request_sha256: str
    result: PlanningResult | None = None
    in_flight: bool = True


class _AdmissionFailure(ValueError):
    def __init__(self, status: Outcome, reason: str) -> None:
        super().__init__(reason)
        self.stage = StageOutcome(status, reason)


def _operation_scope(
    operation: PlanningOperation,
) -> tuple[
    ConsumerResultKind,
    OptimizationInstance,
    tuple[OptimizationInstance, ...],
    tuple[ObjectiveSpecification, ...],
    object,
]:
    match operation:
        case SingleObjective(instance, objective, solver):
            return (
                ConsumerResultKind.SINGLE_OBJECTIVE,
                instance,
                (),
                (objective,),
                solver.model_dump(),
            )
        case Lexicographic(instance, objectives, budget):
            ordered = tuple(
                sorted(
                    objectives,
                    key=lambda spec: (spec.priority_rank is None, spec.priority_rank or 0),
                )
            )
            settings = budget.model_dump() if budget else None
            return ConsumerResultKind.LEXICOGRAPHIC, instance, (), ordered, settings
        case EpsilonConstraint(instance, primary, constrained, grid, budget):
            if any(len(dict(point)) != len(point) for point in grid):
                raise ValueError("DUPLICATE_EPSILON_OBJECTIVE")
            settings = (
                canonicalize([dict(point) for point in grid]),
                budget and budget.model_dump(),
            )
            return (
                ConsumerResultKind.EPSILON_CONSTRAINT,
                instance,
                (),
                (primary, *constrained),
                settings,
            )
        case RobustAllocation(parent, scenarios, objective, mode, budget):
            definitions = {spec.scenario_id: spec for spec, _ in scenarios}
            if not definitions or len(definitions) != len(scenarios):
                raise ValueError("UNIQUE_ROBUST_SCENARIOS_REQUIRED")
            settings = (
                mode,
                tuple(definition.model_dump() for definition, _ in scenarios),
                budget and budget.model_dump(),
            )
            return (
                ConsumerResultKind.ROBUST_ALLOCATION,
                parent,
                tuple(instance for _, instance in scenarios),
                (objective,),
                settings,
            )
    raise ValueError("UNSUPPORTED_PLANNING_OPERATION")


def _expected_operation_spec(
    request: PlanningRequest, operation: PlanningOperation
) -> OptimizationOperationSpec:
    """Delegate canonical operation identity directly to Shared Optimization authority."""
    factory = str(request.scope.factory_id)
    match operation:
        case SingleObjective(instance, objective, solver):
            command = OptimizationExecutionRequest(
                request_id=request.request_id,
                app_job_id=str(request.request_id),
                instance_digest=instance.instance_digest,
                objective_spec=objective,
                solver_config=solver,
                factory_id=factory,
                requested_by="cei_planning",
                created_at_utc=request.as_of,
            )
            return build_single_objective_operation_spec(command, instance)
        case Lexicographic(instance, objectives, budget):
            return build_lexicographic_operation_spec(
                instance, objectives, factory_id=factory, budget=budget
            )
        case EpsilonConstraint(instance, primary, constrained, grid, budget):
            points = tuple(dict(point) for point in grid)
            return build_epsilon_constraint_operation_spec(
                instance, primary, constrained, points, factory_id=factory, budget=budget
            )
        case RobustAllocation(parent, scenarios, objective, mode, budget):
            return build_robust_allocation_operation_spec(
                [instance for _, instance in scenarios],
                objective,
                mode,
                factory_id=factory,
                budget=budget,
                parent_instance=parent,
                scenario_definitions={
                    definition.scenario_id: definition for definition, _ in scenarios
                },
            )
    raise ValueError("UNSUPPORTED_PLANNING_OPERATION")


_ORIGIN_MAP = {
    ProvenanceOrigin.OBSERVED_INDUSTRIAL: PlanningOrigin.OBSERVED_INDUSTRIAL,
    ProvenanceOrigin.HYPOTHETICAL_PLANNING: PlanningOrigin.HYPOTHETICAL_PLANNING,
    ProvenanceOrigin.EXPLICIT_SCENARIO: PlanningOrigin.HYPOTHETICAL_PLANNING,
}
_PHYSICAL_ORIGINS = {PlanningOrigin.OBSERVED_INDUSTRIAL, PlanningOrigin.HYPOTHETICAL_PLANNING}


class OptimizationPlanningWorkflow:
    """Explicit planning command. The application host owns entitlements and plan resolution."""

    def __init__(
        self,
        *,
        consumer: OptimizationConsumerService,
        registry: OptimizationRegistry,
        authorize: Callable[[str, ModelScope], bool],
        resolve_plan: Callable[[PlanningRequest], ScopedPlan | None],
        prices_for: Callable[[PlanningRequest], EffectivePriceBook | None] | None = None,
        customer_decision: CustomerDecisionWorkflow | None = None,
        max_entries: int = 64,
    ) -> None:
        if type(max_entries) is not int or max_entries < 1:
            raise ValueError("POSITIVE_PLANNING_CAPACITY_REQUIRED")
        self._consumer = consumer
        self._registry = registry
        self._authorize = authorize
        self._resolve_plan = resolve_plan
        self._prices_for = prices_for
        self._customer_decision = customer_decision
        self._max_entries = max_entries
        self._lock = Lock()
        self._entries: dict[tuple[UUID, UUID], _Reservation] = {}

    def _allowed(self, principal: str, scope: ModelScope) -> bool:
        return (
            self._authorize(principal, scope) is True
            and self._consumer.is_factory_authorized(str(scope.factory_id))[0]
        )

    def execute(self, principal: str, request: PlanningRequest) -> PlanningResult:
        """Recheck authorization and dependencies on every call, including exact replay."""
        try:
            if type(request) is not PlanningRequest:
                raise ValueError("INVALID_PLANNING_REQUEST")
            request = request.validated()
            request_sha256 = fingerprint("planning-request", request.model_dump())
        except (AttributeError, ValueError, TypeError):
            return PlanningResult(StageOutcome(Outcome.REJECTED, "INVALID_PLANNING_REQUEST"))

        try:
            if not self._allowed(principal, request.scope):
                return PlanningResult(StageOutcome(Outcome.REJECTED, "PLANNING_NOT_AUTHORIZED"))
        except Exception:
            return PlanningResult(
                StageOutcome(Outcome.UNAVAILABLE, "PLANNING_AUTHORIZATION_UNAVAILABLE")
            )

        key = (request.scope.factory_id, request.request_id)
        with self._lock:
            reservation = self._entries.get(key)
            if reservation is not None:
                if reservation.request_sha256 != request_sha256:
                    return PlanningResult(
                        StageOutcome(Outcome.REJECTED, "CONFLICTING_PLANNING_REQUEST")
                    )
                if reservation.in_flight:
                    return PlanningResult(StageOutcome(Outcome.UNAVAILABLE, "PLANNING_IN_FLIGHT"))
                reservation.in_flight = True
            else:
                if len(self._entries) >= self._max_entries:
                    reservation = None
                else:
                    reservation = _Reservation(request_sha256)
                    self._entries[key] = reservation

        customer = None
        try:
            if request.customer_decision is not None and self._customer_decision is not None:
                try:
                    customer = self._customer_decision.execute(principal, request.customer_decision)
                except Exception:
                    customer = CustomerDecisionResult(
                        status=Outcome.FAILED,
                        valuation=None,
                        monitoring_stage=StageOutcome(Outcome.NOT_RUN, "CUSTOMER_DECISION_FAILED"),
                        economics_stage=StageOutcome(Outcome.NOT_RUN, "CUSTOMER_DECISION_FAILED"),
                    )
            elif request.customer_decision is not None:
                unavailable = StageOutcome(Outcome.NOT_RUN, "CUSTOMER_DECISION_UNAVAILABLE")
                customer = CustomerDecisionResult(
                    Outcome.UNAVAILABLE, None, unavailable, unavailable
                )
            if reservation is None:
                result = PlanningResult(
                    StageOutcome(Outcome.UNAVAILABLE, "PLANNING_CAPACITY_EXHAUSTED")
                )
            else:
                result = self._run(principal, request, reservation)
                if result.candidate is not None and reservation.result is None:
                    reservation.result = result
        except _AdmissionFailure as exc:
            result = PlanningResult(exc.stage)
        except Exception:
            result = PlanningResult(StageOutcome(Outcome.FAILED, "OPTIMIZATION_DEPENDENCY_FAILED"))
        finally:
            if reservation is not None:
                with self._lock:
                    if reservation.result is None:
                        del self._entries[key]
                    else:
                        reservation.in_flight = False

        try:
            if not self._allowed(principal, request.scope):
                return PlanningResult(StageOutcome(Outcome.REJECTED, "PLANNING_NOT_AUTHORIZED"))
        except Exception:
            return PlanningResult(
                StageOutcome(Outcome.UNAVAILABLE, "PLANNING_AUTHORIZATION_UNAVAILABLE")
            )
        return replace(result, customer=customer)

    def _run(
        self, principal: str, request: PlanningRequest, reservation: _Reservation
    ) -> PlanningResult:
        plan = self._resolve_plan(request)
        if plan is None:
            raise _AdmissionFailure(Outcome.UNAVAILABLE, "SCOPED_PLAN_UNAVAILABLE")
        if (plan.scope, plan.contract_version, plan.reference) != (
            request.scope,
            request.contract_version,
            request.plan_ref,
        ):
            raise _AdmissionFailure(Outcome.REJECTED, "SCOPED_PLAN_UNAVAILABLE")

        kind, base, scenarios, objectives, settings = _operation_scope(plan.operation)
        expected_op = _expected_operation_spec(request, plan.operation)
        evidence = self._evidence(plan, base, scenarios)
        prices = self._prices(request, plan, base, scenarios)
        if (
            not prices
            and not any(item.origin == PlanningOrigin.HYPOTHETICAL_PLANNING for item in evidence)
            and any(spec.unit == base.unit_declarations.get("cost") for spec in objectives)
        ):
            raise _AdmissionFailure(Outcome.UNAVAILABLE, "ECONOMIC_COEFFICIENT_AUTHORITY_REQUIRED")
        price_by_id = {price.price_id: price for price in prices}
        evidence += tuple(
            PlanningEvidence(
                origin=PlanningOrigin.APPROVED_ECONOMIC,
                reference=price.price_id,
                sha256=fingerprint("planning-approved-price", price.model_dump()),
            )
            for price in price_by_id.values()
        )
        dependencies = fingerprint(
            "planning-dependencies",
            {
                "request": reservation.request_sha256,
                "kind": kind,
                "optimization_operation_digest": expected_op.operation_digest,
                "instances": [
                    (item.instance_id, item.instance_digest, item.provenance_digest)
                    for item in (base, *scenarios)
                ],
                "objectives": [spec.model_dump() for spec in objectives],
                "settings": settings,
                "evidence": [item.model_dump() for item in evidence],
                "price_bindings": [item.model_dump() for item in plan.prices],
                "prices": [price.model_dump() for price in prices],
            },
        )
        previous = reservation.result
        if previous is not None and previous.dependency_sha256 != dependencies:
            raise _AdmissionFailure(Outcome.REJECTED, "CONFLICTING_PLANNING_DEPENDENCIES")
        if not self._allowed(principal, request.scope):
            raise _AdmissionFailure(Outcome.REJECTED, "PLANNING_NOT_AUTHORIZED")
        factory = str(request.scope.factory_id)
        envelope = (
            previous.candidate if previous is not None else self._dispatch(request, plan.operation)
        )
        expected_ids = tuple(
            (item.scenario_id or "") for item in scenarios or ((base,) if base.scenario_id else ())
        )
        expected_digests = tuple(
            item.instance_digest for item in scenarios or ((base,) if base.scenario_id else ())
        )
        trust = (
            self._consumer.verify_consumer_result(
                envelope,
                expected_factory_id=factory,
                expected_operation_digest=expected_op.operation_digest,
                require_operation_attestation=True,
            )
            if isinstance(envelope, TrustedOptimizationConsumerResult)
            else None
        )
        if (
            not isinstance(envelope, TrustedOptimizationConsumerResult)
            or trust is None
            or not trust.trusted
            or not trust.operation_attested
            or trust.operation_match_valid is not True
            or trust.attestation_status != AttestationVerificationStatus.VERIFIED_ATTESTED
            or trust.attested_operation_digest != expected_op.operation_digest
            or (
                envelope.result_kind,
                envelope.formulation_id,
                envelope.formulation_version,
                envelope.numerical_policy_id,
                envelope.instance_digest,
                envelope.scenario_ids,
                envelope.scenario_instance_digests,
                envelope.objective_specs,
            )
            != (
                kind,
                base.formulation_id,
                base.formulation_version,
                base.numerical_policy_id,
                base.instance_digest,
                expected_ids,
                expected_digests,
                objectives,
            )
            or envelope.is_approved_operational_decision
            or envelope.is_automated_industrial_actuation
        ):
            raise _AdmissionFailure(
                Outcome.REJECTED, "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
            )

        if envelope.publication_status != ResultPublicationStatus.PUBLISHED:
            return PlanningResult(
                _withheld_stage(envelope),
                dependency_sha256=dependencies,
                prices=prices,
                evidence=evidence,
            )
        if envelope.contains_simulated_fault_evidence:
            raise _AdmissionFailure(
                Outcome.REJECTED, "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
            )

        return PlanningResult(
            StageOutcome(
                Outcome.PARTIAL
                if envelope.outcome_status == "partial_budget_exhausted"
                else Outcome.COMPLETED,
                envelope.decision_standing.value,
                envelope.outcome_status,
            ),
            candidate=envelope,
            dependency_sha256=dependencies,
            prices=prices,
            evidence=evidence,
            replayed=previous is not None,
        )

    def _evidence(
        self,
        plan: ScopedPlan,
        base: OptimizationInstance,
        scenarios: tuple[OptimizationInstance, ...],
    ) -> tuple[PlanningEvidence, ...]:
        evidence = tuple(item.validated() for item in plan.evidence)
        keys = {(item.origin, item.reference) for item in evidence}
        origins = {origin for origin, _ in keys}
        if len(keys) != len(evidence) or PlanningOrigin.APPROVED_ECONOMIC in origins:
            raise _AdmissionFailure(Outcome.REJECTED, "INVALID_PLANNING_EVIDENCE")
        if PlanningOrigin.QUALIFIED_PREDICTED in origins:
            raise _AdmissionFailure(
                Outcome.UNSUPPORTED, "NO_APPROVED_PREDICTION_TO_PARAMETER_MAPPING"
            )
        if PlanningOrigin.OWNER_AUTHORIZED_POLICY not in origins or not origins & _PHYSICAL_ORIGINS:
            raise _AdmissionFailure(Outcome.UNAVAILABLE, "OWNER_AND_PHYSICAL_EVIDENCE_REQUIRED")

        for item in (base, *scenarios):
            formulation = self._registry.get_formulation(
                item.formulation_id, item.formulation_version
            )
            problem = self._registry.get_problem(formulation.problem_id) if formulation else None
            if (
                problem is None
                or problem.sector != plan.scope.domain
                or item.compute_expected_digest() != item.instance_digest
                or item.compute_expected_provenance_digest() != item.provenance_digest
            ):
                raise _AdmissionFailure(Outcome.REJECTED, "INVALID_SCOPED_OPTIMIZATION_INSTANCE")
            for provenance in item.provenance:
                if provenance.origin == ProvenanceOrigin.QUALIFIED_PREDICTED:
                    raise _AdmissionFailure(
                        Outcome.UNSUPPORTED, "NO_APPROVED_PREDICTION_TO_PARAMETER_MAPPING"
                    )
                if provenance.origin == ProvenanceOrigin.APPROVED_ECONOMIC and plan.prices:
                    continue
                if (_ORIGIN_MAP.get(provenance.origin), provenance.reference_id) not in keys:
                    raise _AdmissionFailure(Outcome.REJECTED, "UNSUPPORTED_OPTIMIZATION_PROVENANCE")
        return evidence

    def _prices(
        self,
        request: PlanningRequest,
        plan: ScopedPlan,
        base: OptimizationInstance,
        scenarios: tuple[OptimizationInstance, ...],
    ) -> tuple[EffectivePriceSpec, ...]:
        if not plan.prices:
            return ()
        if base.formulation_id != "FB-OR01" or scenarios or base.scenario_id is not None:
            raise _AdmissionFailure(Outcome.UNSUPPORTED, "NO_APPROVED_PRICE_TO_PARAMETER_MAPPING")
        coefficients = base.parameters.get("unit_costs", {})
        arcs = base.parameters.get("eligible_arcs", ())
        bindings = tuple(binding.validated() for binding in plan.prices)
        if (
            len({binding.arc for binding in bindings}) != len(bindings)
            or {binding.arc for binding in bindings} != set(arcs)
            or set(coefficients) != set(arcs)
            or any(value != 0 for value in base.parameters.get("fixed_cost", {}).values())
        ):
            raise _AdmissionFailure(Outcome.REJECTED, "INCOMPLETE_OR_UNSUPPORTED_PRICE_BINDING")
        book = self._prices_for(request) if self._prices_for is not None else None
        if book is None:
            raise _AdmissionFailure(Outcome.UNAVAILABLE, "PRICE_AUTHORITY_UNAVAILABLE")

        selected = []
        for binding in bindings:
            resolved = book.resolve(
                factory_id=request.scope.factory_id,
                accounting_scope=binding.accounting_scope,
                material_or_scrap_code=binding.material_code,
                price_kind=PriceBasisKind.MATERIAL_UNIT,
                at=request.as_of,
            )
            if resolved.spec is None or resolved.availability != ResultAvailability.AVAILABLE:
                raise _AdmissionFailure(Outcome.UNAVAILABLE, resolved.reason_code)
            price = EffectivePriceSpec.model_validate(resolved.spec.model_dump())
            if (
                price.factory_id != request.scope.factory_id
                or price.accounting_scope != binding.accounting_scope
                or price.material_or_scrap_code != binding.material_code
                or price.price_kind != PriceBasisKind.MATERIAL_UNIT
                or not price.effective_start <= request.as_of < price.effective_end
                or price.currency != base.unit_declarations.get("cost")
                or price.denominator_unit != base.unit_declarations.get("quantity")
                or price.unit_price != parse_financial_decimal(coefficients[binding.arc])
            ):
                raise _AdmissionFailure(Outcome.REJECTED, "APPROVED_PRICE_AND_COEFFICIENT_MISMATCH")
            selected.append(price)
        selected_ids = {price.price_id for price in selected}
        if any(
            item.origin == ProvenanceOrigin.APPROVED_ECONOMIC
            and item.reference_id not in selected_ids
            for item in base.provenance
        ):
            raise _AdmissionFailure(Outcome.REJECTED, "APPROVED_PRICE_PROVENANCE_MISMATCH")
        return tuple(selected)

    def _dispatch(
        self, request: PlanningRequest, operation: PlanningOperation
    ) -> TrustedOptimizationConsumerResult:
        factory = str(request.scope.factory_id)
        match operation:
            case SingleObjective(instance, objective, solver):
                command = OptimizationExecutionRequest(
                    request_id=request.request_id,
                    app_job_id=str(request.request_id),
                    instance_digest=instance.instance_digest,
                    objective_spec=objective,
                    solver_config=solver,
                    factory_id=factory,
                    requested_by="cei_planning",
                    created_at_utc=request.as_of,
                )
                envelope, receipt, candidate, report = self._consumer.run_single_objective(
                    command, instance
                )
                if (
                    receipt.request_id != command.request_id
                    or receipt.instance_digest != command.instance_digest
                    or not _applied_solver_matches(receipt, solver)
                    or receipt.compute_expected_digest() != receipt.receipt_digest
                    or envelope.execution_receipt_digests != (receipt.receipt_digest,)
                    or envelope.candidate_digests
                    != ((candidate.candidate_digest,) if candidate else ())
                    or envelope.verification_report_digests
                    != ((report.report_digest,) if report else ())
                ):
                    raise _AdmissionFailure(
                        Outcome.REJECTED, "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
                    )
                return envelope
            case Lexicographic(instance, objectives, budget):
                envelope, result = self._consumer.run_lexicographic(
                    instance, objectives, factory_id=factory, budget=budget
                )
                active_budget = budget or CampaignResourceBudget()
                _require_result_binding(
                    result.instance_digest == instance.instance_digest
                    and result.ordered_objectives == envelope.objective_specs
                    and _bounded_subproblems(envelope, result.subproblems, active_budget)
                    and envelope.verification_report_digests
                    == (
                        (result.verification_report.report_digest,)
                        if result.verification_report
                        else ()
                    )
                    and result.budget_used_subproblems == len(result.subproblems)
                    and tuple(stage.objective_id for stage in result.subproblems)
                    == tuple(
                        spec.objective_id
                        for spec in result.ordered_objectives[: len(result.subproblems)]
                    )
                )
                return envelope
            case EpsilonConstraint(instance, primary, constrained, grid, budget):
                points = tuple(dict(point) for point in grid)
                envelope, result = self._consumer.run_epsilon_constraint(
                    instance,
                    primary,
                    constrained,
                    points,
                    factory_id=factory,
                    budget=budget,
                )
                active_budget = budget or CampaignResourceBudget()
                count = len(result.subproblems)
                _require_result_binding(
                    result.instance_digest == instance.instance_digest
                    and (result.primary_objective, result.constrained_objectives)
                    == (primary, constrained)
                    and _bounded_subproblems(envelope, result.subproblems, active_budget)
                    and envelope.verification_report_digests
                    == (
                        (result.verification_report.report_digest,)
                        if result.verification_report
                        else ()
                    )
                    and result.budget_used_subproblems == count <= len(points)
                    and (result.status != CampaignStatus.COMPLETE or count == len(points))
                    and all(
                        (stage.applied_objective_caps or {})
                        == {
                            spec.objective_id: point[spec.objective_id]
                            for spec in constrained
                            if spec.sense == "minimize"
                        }
                        and (stage.applied_objective_floors or {})
                        == {
                            spec.objective_id: point[spec.objective_id]
                            for spec in constrained
                            if spec.sense == "maximize"
                        }
                        for stage, point in zip(result.subproblems, points, strict=False)
                    )
                )
                return envelope
            case RobustAllocation(parent, scenarios, objective, mode, budget):
                envelope, result = self._consumer.run_robust_allocation(
                    [instance for _, instance in scenarios],
                    objective,
                    mode,
                    factory_id=factory,
                    budget=budget,
                    parent_instance=parent,
                    scenario_definitions={
                        definition.scenario_id: definition for definition, _ in scenarios
                    },
                )
                active_budget = budget or CampaignResourceBudget()
                receipts = tuple(
                    reference.reference_receipt for reference in result.reference_optima
                ) + ((result.epigraph_receipt,) if result.epigraph_receipt is not None else ())
                _require_result_binding(
                    result.mode == mode
                    and envelope.payload["robust_mode"] == mode.value
                    and result.objective_spec == objective
                    and result.compatibility.scenario_ids == envelope.scenario_ids
                    and result.budget_used_subproblems <= active_budget.max_subproblems
                    and _linked_receipts(envelope, receipts)
                    and (
                        envelope.publication_status != ResultPublicationStatus.PUBLISHED
                        or (
                            result.epigraph_receipt is not None
                            and result.epigraph_receipt.effective_solver_policy is not None
                            and result.epigraph_receipt.effective_solver_policy.policy_consistent
                        )
                    )
                    and envelope.verification_report_digests
                    == (
                        (result.verification_report.report_digest,)
                        if result.verification_report
                        else ()
                    )
                )
                return envelope
        raise _AdmissionFailure(Outcome.UNSUPPORTED, "UNSUPPORTED_PLANNING_OPERATION")


def _require_result_binding(compatible: bool) -> None:
    if not compatible:
        raise _AdmissionFailure(Outcome.REJECTED, "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT")


def _applied_solver_matches(
    receipt: OptimizationExecutionReceipt, solver: SolverConfigurationDescriptor
) -> bool:
    """Check the options emitted by the accepted native adapter for its actual solve."""
    if receipt.requested_solver_family != solver.solver_family:
        return False
    options = receipt.applied_solver_config
    if not options:
        return receipt.publication_status != ResultPublicationStatus.PUBLISHED
    if receipt.solver_family == "OR_Tools_CP_SAT":
        return (
            options.get("max_time_in_seconds") == solver.requested_time_limit_s
            and options.get("relative_gap_limit") == solver.requested_mip_rel_gap
            and options.get("num_search_workers") == (solver.requested_threads or 1)
            and options.get("random_seed")
            == (42 if solver.requested_seed is None else solver.requested_seed)
        )
    return options.get("time_limit") == solver.requested_time_limit_s and (
        "mip_rel_gap" not in options or options["mip_rel_gap"] == solver.requested_mip_rel_gap
    )


def _linked_receipts(
    envelope: TrustedOptimizationConsumerResult,
    receipts: tuple[OptimizationExecutionReceipt, ...],
) -> bool:
    return envelope.execution_receipt_digests == tuple(
        receipt.receipt_digest for receipt in receipts
    ) and all(receipt.compute_expected_digest() == receipt.receipt_digest for receipt in receipts)


def _bounded_subproblems(
    envelope: TrustedOptimizationConsumerResult,
    subproblems: tuple[SubproblemExecutionRecord, ...],
    budget: CampaignResourceBudget,
) -> bool:
    time_ceiling = min(budget.total_campaign_time_limit_s, budget.per_solve_time_limit_s)
    return (
        len(subproblems) <= budget.max_subproblems
        and _linked_receipts(envelope, tuple(stage.receipt for stage in subproblems))
        and all(
            0 < stage.applied_time_limit_s <= time_ceiling
            and _applied_solver_matches(
                stage.receipt,
                SolverConfigurationDescriptor(
                    solver_family="SciPy_HiGHS",
                    requested_time_limit_s=stage.applied_time_limit_s,
                    requested_mip_rel_gap=budget.requested_mip_rel_gap,
                    requested_threads=budget.requested_threads,
                    requested_seed=budget.requested_seed,
                ),
            )
            for stage in subproblems
        )
    )


def _withheld_stage(envelope: TrustedOptimizationConsumerResult) -> StageOutcome:
    engine_status = envelope.outcome_status
    statuses = envelope.native_termination_statuses
    if engine_status in ("infeasible", "native_infeasible") or (
        statuses and all(status == NativeTerminationStatus.INFEASIBLE for status in statuses)
    ):
        return StageOutcome(Outcome.UNAVAILABLE, "MATHEMATICALLY_INFEASIBLE", engine_status)
    if engine_status == "unsupported_capability":
        return StageOutcome(
            Outcome.UNSUPPORTED, "OPTIMIZATION_CAPABILITY_UNAVAILABLE", engine_status
        )
    if engine_status in (
        "invalid_request",
        "candidate_rejected_by_verifier",
        "numerical_extraction_failure",
        "native_objective_claim_mismatch",
    ):
        return StageOutcome(Outcome.REJECTED, "OPTIMIZATION_RESULT_REJECTED", engine_status)
    return StageOutcome(Outcome.FAILED, "OPTIMIZATION_RESULT_WITHHELD", engine_status)
