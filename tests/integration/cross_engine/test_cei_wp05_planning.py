"""Permanent CEI tests using the public Optimization consumer boundary."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal, localcontext
from threading import Event
from time import perf_counter_ns
from uuid import UUID, uuid4

import pytest

from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.integration.contracts import Outcome, StageOutcome
from taqamind.integration.planning import (
    AllocationPrice,
    EpsilonConstraint,
    Lexicographic,
    OptimizationPlanningWorkflow,
    PlanningEvidence,
    PlanningOrigin,
    PlanningRequest,
    RobustAllocation,
    ScopedPlan,
    SingleObjective,
)
from taqamind.optimization import (
    AttestationVerificationStatus,
    CampaignResourceBudget,
    ConstraintConfiguration,
    ConsumerDecisionStanding,
    ConsumerResultKind,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationConsumerService,
    OptimizationInstance,
    ResultPublicationStatus,
    RobustMode,
    SolverConfigurationDescriptor,
    TrustedOptimizationConsumerResult,
    build_default_six_formulation_registry,
    is_cpsat_available,
)
from tests.optimization.test_final_assurance_wp08 import _textile_base_and_scenarios

AS_OF = datetime(2026, 1, 1, tzinfo=UTC)
FACTORY = UUID("90568289-1205-406e-a07d-9f9335108885")
FOOD = ModelScope(
    factory_id=FACTORY, domain="food_beverage", process="bakery", task_id="bakery_waste_regression"
)


def food_plan(scope=FOOD):
    instance = OptimizationInstance(
        instance_id="synthetic-food-allocation",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "fixed_charge")
        ),
        parameters={
            "demands": {"D": Decimal("10")},
            "lots_available": {"L": Decimal("15")},
            "eligible_arcs": {("D", "L")},
            "unit_costs": {("D", "L"): Decimal("3")},
            "fixed_cost": {("D", "L"): Decimal("0")},
        },
        provenance=(),
    )
    return ScopedPlan(
        scope=scope,
        contract_version="1.0.0",
        reference="food-plan",
        evidence=(
            PlanningEvidence(
                origin=PlanningOrigin.OWNER_AUTHORIZED_POLICY,
                reference="owner-policy-v1",
                sha256="a" * 64,
            ),
            PlanningEvidence(
                origin=PlanningOrigin.HYPOTHETICAL_PLANNING,
                reference="synthetic-supply-and-demand",
                sha256="b" * 64,
            ),
        ),
        operation=SingleObjective(
            instance,
            ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
            SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        ),
        prices=(
            AllocationPrice(arc=("D", "L"), material_code="material", accounting_scope="plan"),
        ),
    )


def price_book(
    amount="3",
    *,
    factory=FACTORY,
    currency="CUR",
    denominator="kg",
    source="synthetic-approved-price-source",
):
    return EffectivePriceBook(
        [
            EffectivePriceSpec(
                price_id="approved-synthetic-material",
                factory_id=factory,
                accounting_scope="plan",
                material_or_scrap_code="material",
                price_kind=PriceBasisKind.MATERIAL_UNIT,
                unit_price=Decimal(amount),
                currency=currency,
                denominator_unit=denominator,
                effective_start=AS_OF,
                effective_end=datetime(2027, 1, 1, tzinfo=UTC),
                source_identity=source,
                approval_ref="reference-approval",
                policy_version="1",
            )
        ]
    )


def request_for(plan, **kwargs):
    return PlanningRequest(
        scope=plan.scope,
        contract_version=plan.contract_version,
        plan_ref=plan.reference,
        request_id=uuid4(),
        as_of=AS_OF,
        **kwargs,
    )


def build_workflow(plan, *, prices=None, authorization=None, customer_decision=None, capacity=4):
    registry = build_default_six_formulation_registry()
    consumer = OptimizationConsumerService(
        registry, authorized_factories=[str(plan.scope.factory_id)]
    )
    workflow = OptimizationPlanningWorkflow(
        consumer=consumer,
        registry=registry,
        authorize=authorization
        or (lambda principal, scope: principal == "engineer" and scope == plan.scope),
        resolve_plan=lambda request: plan,
        prices_for=prices,
        customer_decision=customer_decision,
        max_entries=capacity,
    )
    return workflow, consumer


def test_food_approved_price_and_native_allocation_replay(monkeypatch, record_property):
    plan = food_plan()
    book = price_book()
    workflow, consumer = build_workflow(plan, prices=lambda _: book)
    request = request_for(plan)
    started = perf_counter_ns()
    result = workflow.execute("engineer", request)
    record_property(
        "first_native_allocation_including_verification_ns", perf_counter_ns() - started
    )
    assert result.stage.status == Outcome.COMPLETED
    assert result.candidate.decision_standing == ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM
    assert result.candidate.native_termination_statuses == (NativeTerminationStatus.NATIVE_OPTIMAL,)
    assert result.candidate.payload["recomputed_objective"] == Decimal("30")
    assert result.prices[0].approval_ref == "reference-approval"
    assert result.human_approval_required
    assert not result.candidate.is_approved_operational_decision

    def unexpected(*args, **kwargs):
        raise AssertionError("exact replay attempted to solve")

    monkeypatch.setattr(consumer, "run_single_objective", unexpected)
    started = perf_counter_ns()
    replay = workflow.execute("engineer", request)
    record_property("authorized_exact_replay_ns", perf_counter_ns() - started)
    assert replay.replayed and replay.candidate == result.candidate
    assert replay.dependency_sha256 == result.dependency_sha256

    book = price_book(source="changed-under-same-approval-and-price")
    assert workflow.execute("engineer", request).stage.reason == "CONFLICTING_PLANNING_DEPENDENCIES"
    book = price_book("4")
    changed = workflow.execute("engineer", request)
    assert changed.stage.status == Outcome.REJECTED
    assert changed.candidate is None
    consumer.revoke_factory(str(FACTORY))
    assert workflow.execute("engineer", request).stage.status == Outcome.REJECTED


def test_missing_price_release_and_factory_isolation():
    plan = food_plan()
    book = EffectivePriceBook([])
    workflow, _ = build_workflow(plan, prices=lambda _: book, capacity=1)
    request = request_for(plan)
    for foreign in (
        request.model_copy(update={"scope": plan.scope.model_copy(update={"factory_id": uuid4()})}),
        request,
    ):
        failure = workflow.execute("engineer", foreign)
        assert failure.candidate is None
    assert workflow.execute("engineer", request).stage.reason == "MISSING_EFFECTIVE_PRICE"
    book = price_book()
    assert workflow.execute("engineer", request_for(plan)).stage.status == Outcome.COMPLETED


def test_incompatible_factory_or_scope_plan_is_authoritatively_rejected():
    plan = food_plan()
    foreign = plan.scope.model_copy(update={"task_id": "not_this_task"})
    workflow, _ = build_workflow(
        replace(plan, scope=foreign), prices=lambda _: price_book(), authorization=lambda *_: True
    )
    result = workflow.execute("engineer", request_for(plan))
    assert result.stage.status == Outcome.REJECTED and result.candidate is None


def test_iron_lexicographic_then_independent_allocation():
    scope = ModelScope(
        factory_id=FACTORY,
        domain="iron_manufacturing",
        process="eaf_meltshop",
        task_id="eaf_metallic_waste_loss_prediction",
    )
    instance = OptimizationInstance(
        instance_id="synthetic-iron-lots",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "authorized_shortage"),
        ),
        parameters={
            "orders_demand": {"O": Decimal("10")},
            "lots_supply": {"L": Decimal("9")},
            "eligible_arcs": {("O", "L")},
            "unit_costs": {("O", "L"): Decimal("4")},
            "shortage_penalty": {"O": Decimal("6")},
            "max_shortage": {"O": Decimal("3")},
        },
        provenance=(),
    )
    plan = replace(
        food_plan(scope),
        prices=(),
        operation=Lexicographic(
            instance,
            (
                ObjectiveSpecification(
                    objective_id="OBJ-IRON-SHORTAGE", unit="kg", priority_rank=1
                ),
                ObjectiveSpecification(
                    objective_id="OBJ-IRON-TRANSFER-COST", unit="CUR", priority_rank=2
                ),
            ),
        ),
    )
    workflow, _ = build_workflow(plan)
    result = workflow.execute("engineer", request_for(plan))
    assert result.stage.status == Outcome.COMPLETED
    assert result.candidate.result_kind == ConsumerResultKind.LEXICOGRAPHIC
    assert result.candidate.payload["final_objective_vector"]["OBJ-IRON-SHORTAGE"] == Decimal("1")
    assert result.prices == ()
    assert result.evidence == plan.evidence
    assert result.customer is None


def test_food_epsilon_and_qualified_forecast_gate():
    base = food_plan()
    operation = base.operation
    plan = replace(
        base,
        operation=EpsilonConstraint(
            operation.instance,
            operation.objective,
            (ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),),
            ((("OBJ-FOOD-ACTIVE-ARCS", 1),),),
        ),
    )
    workflow, _ = build_workflow(plan, prices=lambda _: price_book())
    result = workflow.execute("engineer", request_for(plan))
    assert result.stage.status == Outcome.COMPLETED
    assert (
        result.candidate.decision_standing == ConsumerDecisionStanding.EVALUATED_SET_NON_DOMINATED
    )
    assert not result.candidate.is_globally_pareto_complete
    denied = replace(
        plan,
        evidence=(
            *plan.evidence,
            PlanningEvidence(
                origin=PlanningOrigin.QUALIFIED_PREDICTED,
                reference="unmapped-forecast",
                sha256="f" * 64,
            ),
        ),
    )
    workflow, _ = build_workflow(denied, prices=lambda _: price_book())
    assert workflow.execute("engineer", request_for(denied)).stage == StageOutcome(
        Outcome.UNSUPPORTED, "NO_APPROVED_PREDICTION_TO_PARAMETER_MAPPING"
    )


def test_textile_native_robust_regret():
    parent, scenarios, definitions = _textile_base_and_scenarios()
    scope = ModelScope(
        factory_id=FACTORY,
        domain="textile",
        process="knitting",
        task_id="knitting_waste_regression",
    )
    plan = replace(
        food_plan(scope),
        prices=(),
        operation=RobustAllocation(
            parent,
            tuple((definitions[scenario.scenario_id], scenario) for scenario in scenarios),
            ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
            RobustMode.MINIMAX_REGRET,
        ),
    )
    workflow, _ = build_workflow(plan)
    result = workflow.execute("engineer", request_for(plan))
    assert result.stage.status == Outcome.COMPLETED
    assert result.candidate.result_kind == ConsumerResultKind.ROBUST_ALLOCATION
    assert result.candidate.scenario_instance_digests == tuple(s.instance_digest for s in scenarios)
    assert result.candidate.payload["robust_mode"] == "minimax_regret"
    assert not result.candidate.is_approved_operational_decision


@pytest.mark.parametrize("feasible", [True, False])
def test_textile_native_cpsat_schedule_or_infeasibility(feasible):
    scope = ModelScope(
        factory_id=FACTORY,
        domain="textile",
        process="knitting",
        task_id="knitting_waste_regression",
    )
    sched = OptimizationInstance(
        instance_id="synthetic-textile-schedule",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("L1",),
            "eligible_machines": {"J1": ("L1",), "J2": ("L1",)},
            "proc_ticks": {("J1", "L1"): 3, ("J2", "L1"): 3},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 3, "J2": 7},
            "initial_setup_ticks": {("J1", "L1"): 0, ("J2", "L1"): 0},
            "seq_setup_ticks": {("J1", "J2", "L1"): 3, ("J2", "J1", "L1"): 1},
            "horizon_ticks": 20 if feasible else 6,
        },
        provenance=(),
    )
    plan = replace(
        food_plan(scope),
        prices=(),
        operation=SingleObjective(
            sched,
            ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks"),
            SolverConfigurationDescriptor(solver_family="OR_Tools_CP_SAT"),
        ),
    )
    workflow, _ = build_workflow(plan)
    result = workflow.execute("engineer", request_for(plan))
    if feasible:
        assert result.stage.status == Outcome.COMPLETED
        assert result.candidate.native_termination_statuses == (
            NativeTerminationStatus.NATIVE_OPTIMAL,
        )
        assert result.candidate.payload["recomputed_objective"] == 2
        assert result.human_approval_required
    else:
        assert result.stage == StageOutcome(
            Outcome.UNAVAILABLE, "MATHEMATICALLY_INFEASIBLE", "native_infeasible"
        )
        assert result.candidate is None


@pytest.mark.parametrize("same_plan", [True, False])
def test_incompatible_or_stale_issued_evidence_never_released(monkeypatch, same_plan):
    plan = food_plan()
    workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
    actual = consumer.run_single_objective

    def mismatched(command, instance):
        if same_plan:
            return actual(command.model_copy(update={"request_id": uuid4()}), instance)
        other = instance.model_copy(
            update={"parameters": {**instance.parameters, "demands": {"D": Decimal("8")}}}
        )
        return actual(command.model_copy(update={"instance_digest": other.instance_digest}), other)

    monkeypatch.setattr(consumer, "run_single_objective", mismatched)
    assert workflow.execute("engineer", request_for(plan)).stage.status == Outcome.REJECTED
    monkeypatch.setattr(consumer, "run_single_objective", actual)
    assert workflow.execute("engineer", request_for(plan)).stage.status == Outcome.COMPLETED


def test_concurrent_conflict_retry_and_revocation_before_release(monkeypatch):
    plan = food_plan()
    workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
    original = consumer.run_single_objective
    entered, release = Event(), Event()
    calls = []

    def gated(*args, **kwargs):
        calls.append(args)
        entered.set()
        if not release.wait(10):
            raise RuntimeError("test failed to release solver")
        return original(*args, **kwargs)

    monkeypatch.setattr(consumer, "run_single_objective", gated)
    request = request_for(plan)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(workflow.execute, "engineer", request)
        try:
            assert entered.wait(10)
            assert workflow.execute("engineer", request).stage.reason == "PLANNING_IN_FLIGHT"
            changed = request.model_copy(update={"plan_ref": "another-plan"})
            assert (
                workflow.execute("engineer", changed).stage.reason == "CONFLICTING_PLANNING_REQUEST"
            )
            consumer.revoke_factory(str(FACTORY))
        finally:
            release.set()
        assert pending.result(timeout=10).stage.status == Outcome.REJECTED
    consumer.authorize_factory(str(FACTORY))
    assert workflow.execute("engineer", request).stage.status == Outcome.COMPLETED
    assert len(calls) == 2


def test_host_failure_releases_reservation_and_mutated_command_is_rejected(monkeypatch):
    plan = food_plan()
    workflow, consumer = build_workflow(plan, prices=lambda _: price_book(), capacity=1)
    original = consumer.run_single_objective

    def fail(*args, **kwargs):
        raise OSError("controlled unavailable solver")

    monkeypatch.setattr(consumer, "run_single_objective", fail)
    assert workflow.execute("engineer", request_for(plan)).stage.status == Outcome.FAILED
    mutant = request_for(plan)
    object.__setattr__(mutant, "as_of", datetime(2026, 1, 1))
    assert workflow.execute("engineer", mutant).stage.reason == "INVALID_PLANNING_REQUEST"
    monkeypatch.setattr(consumer, "run_single_objective", original)
    assert workflow.execute("engineer", request_for(plan)).stage.status == Outcome.COMPLETED


def test_dependency_identity_is_decimal_context_independent():
    plan = food_plan()
    workflow, _ = build_workflow(plan, prices=lambda _: price_book())
    request = request_for(plan)
    result = workflow.execute("engineer", request)
    with localcontext() as context:
        context.prec = 2
        replay = workflow.execute("engineer", request)
    assert replay.replayed and replay.dependency_sha256 == result.dependency_sha256


@pytest.mark.parametrize("fields", [{"currency": "USD"}, {"denominator": "t"}])
def test_approved_price_requires_exact_dimension_and_currency(fields):
    plan = food_plan()
    workflow, _ = build_workflow(plan, prices=lambda _: price_book(**fields))
    result = workflow.execute("engineer", request_for(plan))
    assert result.stage.reason == "APPROVED_PRICE_AND_COEFFICIENT_MISMATCH"
    assert result.candidate is None


def test_identical_solver_evidence_from_another_store_is_rejected(monkeypatch):
    plan = food_plan()
    workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
    foreign = OptimizationConsumerService(build_default_six_formulation_registry())
    monkeypatch.setattr(consumer, "run_single_objective", foreign.run_single_objective)
    result = workflow.execute("engineer", request_for(plan))
    assert result.stage.reason == "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
    assert result.candidate is None


@pytest.mark.parametrize(
    "variant", ["single_solver_limit", "lexicographic_budget", "epsilon_grid", "robust_mode"]
)
def test_wp05c_rejects_verified_result_for_different_operation_setting(monkeypatch, variant):
    base = food_plan()
    single = base.operation
    count = ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count")
    plan = base
    if variant == "lexicographic_budget":
        plan = replace(
            base,
            operation=Lexicographic(
                single.instance,
                (single.objective, count),
                CampaignResourceBudget(per_solve_time_limit_s=1),
            ),
        )
    elif variant == "epsilon_grid":
        plan = replace(
            base,
            operation=EpsilonConstraint(
                single.instance,
                single.objective,
                (count,),
                (((count.objective_id, 1),),),
            ),
        )
    elif variant == "robust_mode":
        parent, scenarios, definitions = _textile_base_and_scenarios()
        scope = ModelScope(
            factory_id=FACTORY,
            domain="textile",
            process="knitting",
            task_id="knitting_waste_regression",
        )
        plan = replace(
            food_plan(scope),
            prices=(),
            operation=RobustAllocation(
                parent,
                tuple((definitions[s.scenario_id], s) for s in scenarios),
                ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
                RobustMode.MINIMAX_REGRET,
            ),
        )
    workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
    if variant == "single_solver_limit":
        name = "run_single_objective"
        native = consumer.run_single_objective

        def alternative(command, instance):
            solver = command.solver_config.model_copy(update={"requested_time_limit_s": 2.0})
            return native(command.model_copy(update={"solver_config": solver}), instance)
    elif variant == "lexicographic_budget":
        name = "run_lexicographic"
        native = consumer.run_lexicographic

        def alternative(*args, **kwargs):
            return native(
                *args, **(kwargs | {"budget": CampaignResourceBudget(per_solve_time_limit_s=9)})
            )
    elif variant == "epsilon_grid":
        name = "run_epsilon_constraint"
        native = consumer.run_epsilon_constraint

        def alternative(instance, primary, constrained, grid, **kwargs):
            return native(instance, primary, constrained, [{count.objective_id: 2}], **kwargs)
    else:
        name = "run_robust_allocation"
        native = consumer.run_robust_allocation

        def alternative(scenarios, objective, mode, **kwargs):
            return native(scenarios, objective, RobustMode.MINIMAX_COST, **kwargs)

    def verified_alternative(*args, **kwargs):
        response = alternative(*args, **kwargs)
        assert response[0].publication_status == ResultPublicationStatus.PUBLISHED
        assert consumer.verify_consumer_result(
            response[0], expected_factory_id=str(FACTORY)
        ).trusted
        return response

    with monkeypatch.context() as patch:
        patch.setattr(consumer, name, verified_alternative)
        request = request_for(plan)
        result = workflow.execute("engineer", request)
        assert result.stage.reason == "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
        assert result.candidate is None
    assert workflow.execute("engineer", request).stage.status == Outcome.COMPLETED


@pytest.mark.parametrize(
    "variant",
    [
        "robust_unused_max_subproblems",
        "lexicographic_unused_max_subproblems",
        "epsilon_unexecuted_grid_suffix",
        "highs_requested_seed_change",
        "cpsat_requested_seed_threads_change",
    ],
)
def test_cei_r02_rejects_same_store_operation_substitution_across_all_families(
    monkeypatch, variant
):
    if variant == "cpsat_requested_seed_threads_change" and not is_cpsat_available():
        pytest.skip("Optional ortools CP-SAT not installed in this environment.")

    base_plan = food_plan()
    cost = base_plan.operation.objective
    count = ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count")

    if variant == "robust_unused_max_subproblems":
        parent, scenarios, definitions = _textile_base_and_scenarios()
        scope = ModelScope(
            factory_id=FACTORY,
            domain="textile",
            process="knitting",
            task_id="knitting_waste_regression",
        )
        plan = replace(
            base_plan,
            scope=scope,
            prices=(),
            operation=RobustAllocation(
                parent,
                tuple((definitions[s.scenario_id], s) for s in scenarios),
                ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
                RobustMode.MINIMAX_COST,
                budget=CampaignResourceBudget(max_subproblems=1),
            ),
        )
        workflow, consumer = build_workflow(plan)
        method_name = "run_robust_allocation"
        native = consumer.run_robust_allocation

        def substitute(*args, **kwargs):
            return native(
                *args, **(kwargs | {"budget": CampaignResourceBudget(max_subproblems=2)})
            )

    elif variant == "lexicographic_unused_max_subproblems":
        plan = replace(
            base_plan,
            operation=Lexicographic(
                base_plan.operation.instance,
                (cost, count),
                budget=CampaignResourceBudget(max_subproblems=2),
            ),
        )
        workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
        method_name = "run_lexicographic"
        native = consumer.run_lexicographic

        def substitute(*args, **kwargs):
            return native(
                *args, **(kwargs | {"budget": CampaignResourceBudget(max_subproblems=5)})
            )

    elif variant == "epsilon_unexecuted_grid_suffix":
        plan = replace(
            base_plan,
            operation=EpsilonConstraint(
                base_plan.operation.instance,
                cost,
                (count,),
                ({count.objective_id: 2}, {count.objective_id: 4}),
                budget=CampaignResourceBudget(max_subproblems=1),
            ),
        )
        workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
        method_name = "run_epsilon_constraint"
        native = consumer.run_epsilon_constraint

        def substitute(instance, primary, constrained, grid, **kwargs):
            return native(
                instance,
                primary,
                constrained,
                [{count.objective_id: 2}, {count.objective_id: 99}],
                **kwargs,
            )

    elif variant == "highs_requested_seed_change":
        plan = replace(
            base_plan,
            operation=SingleObjective(
                base_plan.operation.instance,
                cost,
                SolverConfigurationDescriptor(solver_family="SciPy_HiGHS", requested_seed=11),
            ),
        )
        workflow, consumer = build_workflow(plan, prices=lambda _: price_book())
        method_name = "run_single_objective"
        native = consumer.run_single_objective

        def substitute(command, instance):
            solver = command.solver_config.model_copy(update={"requested_seed": 22})
            return native(command.model_copy(update={"solver_config": solver}), instance)

    else:
        scope = ModelScope(
            factory_id=FACTORY,
            domain="textile",
            process="knitting",
            task_id="knitting_waste_regression",
        )
        sched = OptimizationInstance(
            instance_id="r02-cei-textile-schedule",
            formulation_id="TX-OR-P02",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
            unit_declarations={"time": "ticks"},
            constraint_config=ConstraintConfiguration(
                enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
            ),
            parameters={
                "jobs": ("J1", "J2"),
                "machines": ("L1",),
                "eligible_machines": {"J1": ("L1",), "J2": ("L1",)},
                "proc_ticks": {("J1", "L1"): 3, ("J2", "L1"): 3},
                "release_ticks": {"J1": 0, "J2": 0},
                "due_ticks": {"J1": 3, "J2": 7},
                "initial_setup_ticks": {("J1", "L1"): 0, ("J2", "L1"): 0},
                "seq_setup_ticks": {("J1", "J2", "L1"): 3, ("J2", "J1", "L1"): 1},
                "horizon_ticks": 20,
            },
            provenance=(),
        )
        plan = replace(
            base_plan,
            scope=scope,
            prices=(),
            operation=SingleObjective(
                sched,
                ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks"),
                SolverConfigurationDescriptor(
                    solver_family="OR_Tools_CP_SAT", requested_threads=1, requested_seed=42
                ),
            ),
        )
        workflow, consumer = build_workflow(plan)
        method_name = "run_single_objective"
        native = consumer.run_single_objective

        def substitute(command, instance):
            solver = command.solver_config.model_copy(
                update={"requested_threads": 2, "requested_seed": 99}
            )
            return native(command.model_copy(update={"solver_config": solver}), instance)

    with monkeypatch.context() as patch:
        patch.setattr(consumer, method_name, substitute)
        request = request_for(plan)
        rejected = workflow.execute("engineer", request)
        assert rejected.stage.status == Outcome.REJECTED
        assert rejected.stage.reason == "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
        assert rejected.candidate is None

    accepted = workflow.execute("engineer", request_for(plan))
    if variant == "epsilon_unexecuted_grid_suffix":
        # Budget max_subproblems=1 legitimately withholds partial campaign; NOT rejected as mismatch
        assert accepted.stage.status == Outcome.FAILED
        assert accepted.stage.reason == "OPTIMIZATION_RESULT_WITHHELD"
        assert accepted.candidate is None
    else:
        assert accepted.stage.status == Outcome.COMPLETED
        assert accepted.candidate is not None
        assert accepted.candidate.operation_attestation is not None
        ver = consumer.verify_consumer_result(
            accepted.candidate,
            expected_factory_id=str(plan.scope.factory_id),
            expected_operation_digest=accepted.candidate.operation_attestation.operation_digest,
            require_operation_attestation=True,
        )
        assert ver.trusted is True
        assert ver.attestation_status == AttestationVerificationStatus.VERIFIED_ATTESTED


def test_cei_r02_rejects_historical_unattested_envelope_and_accepts_equivalent_replay(monkeypatch):
    plan = food_plan()
    book = price_book()
    workflow, consumer = build_workflow(plan, prices=lambda _: book)
    first = workflow.execute("engineer", request_for(plan))
    assert first.stage.status == Outcome.COMPLETED
    assert first.candidate is not None
    assert first.candidate.operation_attestation is not None

    # Construct a genuinely host-sealed historical unattested envelope (operation_attestation=None)
    store = consumer._store
    unsealed = first.candidate.model_copy(
        update={
            "result_id": uuid4(),
            "operation_attestation": None,
            "host_authority_seal": "x" * 64,
        }
    )
    seal = store._seal_digest(
        "consumer_result", unsealed.result_digest, capability=store._host_capability
    )
    legacy_env = unsealed.model_copy(update={"host_authority_seal": seal})
    store._register_consumer_result(
        capability=store._host_capability,
        factory_id=str(FACTORY),
        result_id=str(legacy_env.result_id),
        envelope=legacy_env,
    )

    native = consumer.run_single_objective
    with monkeypatch.context() as patch:
        def return_legacy(command, instance):
            _, rec, rep, cand = native(command, instance)
            return legacy_env, rec, rep, cand

        patch.setattr(consumer, "run_single_objective", return_legacy)
        rejected = workflow.execute("engineer", request_for(plan))
        assert rejected.stage.status == Outcome.REJECTED
        assert rejected.stage.reason == "UNVERIFIED_OR_INCOMPATIBLE_OPTIMIZATION_RESULT"
        assert rejected.candidate is None

    # Different request_id with identical semantic operation succeeds and preserves operation_digest
    equiv = workflow.execute("engineer", request_for(plan))
    assert equiv.stage.status == Outcome.COMPLETED
    assert equiv.candidate is not None
    assert equiv.candidate.operation_attestation is not None
    assert (
        equiv.candidate.operation_attestation.operation_digest
        == first.candidate.operation_attestation.operation_digest
    )
