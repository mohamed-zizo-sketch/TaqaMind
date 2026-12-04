"""Permanent OR R02 Regressions: Operation Attestation, Effective Policy & Historical Compat."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.optimization import (
    AttestationVerificationStatus,
    AuthoritativeEvidenceStore,
    CampaignResourceBudget,
    CampaignStatus,
    CompiledLinearModel,
    ConstraintConfiguration,
    ConsumerDecisionStanding,
    ConsumerResultKind,
    ExecutionDisposition,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimalityQualification,
    OptimizationConsumerService,
    OptimizationExecutionReceipt,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RawNativeOutcome,
    ResultPublicationStatus,
    RobustMode,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
    TrustedOptimizationConsumerResult,
    build_default_six_formulation_registry,
    build_effective_solver_policy,
    build_epsilon_constraint_operation_spec,
    build_lexicographic_operation_spec,
    build_robust_allocation_operation_spec,
    build_single_objective_operation_spec,
    derive_scenario_instance,
    execute_optimization_request,
    execute_robust_optimization,
    is_cpsat_available,
)

requires_cpsat = pytest.mark.skipif(
    not is_cpsat_available(), reason="Optional ortools CP-SAT not installed in this environment."
)


class _FaultPolicyLinearAdapter:
    """Controlled test double for effective-policy substitution & capability checks."""

    def __init__(self, outcome: RawNativeOutcome, *, family: str = "SciPy_HiGHS") -> None:
        self._outcome = outcome
        self._family = family
        self.calls = 0

    @property
    def solver_family(self) -> str:
        return self._family

    @property
    def solver_version(self) -> str:
        return self._outcome.solver_version

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        self.calls += 1
        return self._outcome


def _food_milp_instance() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="R02-FB-OR01",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "fixed_charge")
        ),
        parameters={
            "demands": {"D1": Decimal("40"), "D2": Decimal("40")},
            "lots_available": {"L1": Decimal("25"), "L2": Decimal("80"), "L3": Decimal("25")},
            "eligible_arcs": {("D1", "L1"), ("D1", "L2"), ("D2", "L2"), ("D2", "L3")},
            "unit_costs": {
                ("D1", "L1"): Decimal("1"),
                ("D1", "L2"): Decimal("3"),
                ("D2", "L2"): Decimal("3"),
                ("D2", "L3"): Decimal("1"),
            },
            "fixed_cost": {
                ("D1", "L1"): Decimal("0"),
                ("D1", "L2"): Decimal("0"),
                ("D2", "L2"): Decimal("0"),
                ("D2", "L3"): Decimal("0"),
            },
        },
        provenance=(),
    )


def _textile_lp_instance() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="R02-TX-P01-LP",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_LP_1E7_TOL,
        unit_declarations={"quantity": "kg", "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "yarn_bom")
        ),
        parameters={
            "orders_demand": {"K1": 100.0},
            "machines_capacity_h": {"KM1": 12.0, "KM2": 12.0},
            "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
            "proc_h_per_unit": {("K1", "KM1"): 0.10, ("K1", "KM2"): 0.10},
            "var_cost_per_unit": {("K1", "KM1"): 10.0, ("K1", "KM2"): 14.0},
            "yarn_bom_per_unit": {("Y1", "K1"): 1.0},
            "yarn_available": {"Y1": 120.0},
        },
        provenance=(),
    )


def _textile_three_scenarios() -> tuple[
    OptimizationInstance, list[OptimizationInstance], dict[str, ScenarioDefinition]
]:
    base = _textile_lp_instance()
    scn_nom_def = ScenarioDefinition(
        scenario_id="SCN-NOMINAL",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={},
    )
    scn_tight_def = ScenarioDefinition(
        scenario_id="SCN-TIGHT-KM1",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={"machines_capacity_h": {"KM1": 6.0}},
    )
    scn_shift_def = ScenarioDefinition(
        scenario_id="SCN-COST-SHIFT",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={
            "machines_capacity_h": {"KM1": 8.0},
            "var_cost_per_unit": {("K1", "KM1"): 15.0, ("K1", "KM2"): 11.0},
        },
    )
    sdefs = {
        "SCN-NOMINAL": scn_nom_def,
        "SCN-TIGHT-KM1": scn_tight_def,
        "SCN-COST-SHIFT": scn_shift_def,
    }
    scns = [
        derive_scenario_instance(base, scn_nom_def),
        derive_scenario_instance(base, scn_tight_def),
        derive_scenario_instance(base, scn_shift_def),
    ]
    return base, scns, sdefs


def _textile_scheduling_instance() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="R02-TX-P02-SCHED",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup"),
            release_applies_to="PROCESSING_ONLY",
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


def test_r02_robust_unused_budget_and_metadata_change_operation_digest() -> None:
    """Scenario 1: Robust MINIMAX_COST unused max_subproblems=1 vs 2 keeps replay_fingerprint
    identical, distinguishes operation_digest, and rejects cross-operation substitution.
    """
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    b1 = CampaignResourceBudget(max_subproblems=1)
    b2 = CampaignResourceBudget(max_subproblems=2)

    env1, res1 = svc.run_robust_allocation(
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-R02",
        budget=b1,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    env2, res2 = svc.run_robust_allocation(
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-R02",
        budget=b2,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res1.publication_status == ResultPublicationStatus.PUBLISHED
    assert res2.publication_status == ResultPublicationStatus.PUBLISHED
    assert env1.replay_fingerprint == env2.replay_fingerprint
    assert env1.operation_attestation is not None
    assert env2.operation_attestation is not None
    assert env1.operation_attestation.operation_digest != env2.operation_attestation.operation_digest
    assert env1.result_digest != env2.result_digest

    spec2 = build_robust_allocation_operation_spec(
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-R02",
        budget=b2,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    ver_swap = svc.verify_consumer_result(
        env1,
        expected_factory_id="FAC-R02",
        expected_operation_digest=spec2.operation_digest,
        require_operation_attestation=True,
    )
    assert ver_swap.trusted is False
    assert ver_swap.attestation_status == AttestationVerificationStatus.OPERATION_MISMATCH
    assert "OPERATION_ATTESTATION_MISMATCH" in ver_swap.errors

    # compute_reference_optima flag & scenario ordering also bind into operation_digest
    spec_ref_true = build_robust_allocation_operation_spec(
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-R02",
        budget=b1,
        compute_reference_optima=True,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert spec_ref_true.operation_digest != env1.operation_attestation.operation_digest

    spec_reordered = build_robust_allocation_operation_spec(
        [scns[1], scns[0], scns[2]],
        obj,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-R02",
        budget=b1,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert spec_reordered.operation_digest != env1.operation_attestation.operation_digest


def test_r02_lexicographic_unused_budget_and_time_limit_binding() -> None:
    """Scenario 2: Lexicographic unused max_subproblems=2 vs 5 and per_solve_time_limit_s."""
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    fb = _food_milp_instance()
    specs = (
        ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR", priority_rank=1),
        ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count", priority_rank=2),
    )

    b2 = CampaignResourceBudget(max_subproblems=2)
    b5 = CampaignResourceBudget(max_subproblems=5)
    b_t = CampaignResourceBudget(max_subproblems=2, per_solve_time_limit_s=5.0)

    env_a, res_a = svc.run_lexicographic(fb, specs, factory_id="FAC-R02", budget=b2)
    env_b, res_b = svc.run_lexicographic(fb, specs, factory_id="FAC-R02", budget=b5)
    env_t, _ = svc.run_lexicographic(fb, specs, factory_id="FAC-R02", budget=b_t)

    assert res_a.budget_used_subproblems == res_b.budget_used_subproblems == 2
    assert env_a.replay_fingerprint == env_b.replay_fingerprint == env_t.replay_fingerprint
    assert env_a.operation_attestation is not None
    assert env_b.operation_attestation is not None
    assert env_t.operation_attestation is not None

    digests = {
        env_a.operation_attestation.operation_digest,
        env_b.operation_attestation.operation_digest,
        env_t.operation_attestation.operation_digest,
    }
    assert len(digests) == 3

    spec_b = build_lexicographic_operation_spec(fb, specs, factory_id="FAC-R02", budget=b5)
    ver_swap = svc.verify_consumer_result(
        env_a,
        expected_factory_id="FAC-R02",
        expected_operation_digest=spec_b.operation_digest,
        require_operation_attestation=True,
    )
    assert ver_swap.trusted is False
    assert ver_swap.attestation_status == AttestationVerificationStatus.OPERATION_MISMATCH


def test_r02_epsilon_constraint_unexecuted_grid_suffix_sealed() -> None:
    """Scenario 3: Epsilon-constraint full grid (including unexecuted suffix) sealed."""
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    fb = _food_milp_instance()
    primary = ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR")
    constrained = (ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),)
    budget = CampaignResourceBudget(max_subproblems=1)

    grid_1 = [{"OBJ-FOOD-ACTIVE-ARCS": 2}, {"OBJ-FOOD-ACTIVE-ARCS": 4}]
    grid_2 = [{"OBJ-FOOD-ACTIVE-ARCS": 2}, {"OBJ-FOOD-ACTIVE-ARCS": 99}]

    env1, res1 = svc.run_epsilon_constraint(
        fb, primary, constrained, grid_1, factory_id="FAC-R02", budget=budget
    )
    env2, res2 = svc.run_epsilon_constraint(
        fb, primary, constrained, grid_2, factory_id="FAC-R02", budget=budget
    )

    assert res1.status == CampaignStatus.PARTIAL_BUDGET_EXHAUSTED
    assert res2.status == CampaignStatus.PARTIAL_BUDGET_EXHAUSTED
    assert env1.replay_fingerprint == env2.replay_fingerprint
    assert env1.operation_attestation is not None
    assert env2.operation_attestation is not None
    assert env1.operation_attestation.operation_digest != env2.operation_attestation.operation_digest

    spec2 = build_epsilon_constraint_operation_spec(
        fb, primary, constrained, grid_2, factory_id="FAC-R02", budget=budget
    )
    ver_swap = svc.verify_consumer_result(
        env1,
        expected_factory_id="FAC-R02",
        expected_operation_digest=spec2.operation_digest,
        require_operation_attestation=True,
    )
    assert ver_swap.trusted is False
    assert ver_swap.attestation_status == AttestationVerificationStatus.OPERATION_MISMATCH


def test_r02_single_objective_native_highs_config_binding_and_replay() -> None:
    """Scenario 4a: Native HiGHS requested_seed/threads/time_limit/gap alter operation_digest,
    while ephemeral app_job_id/request_id does not; valid equivalent replay verifies cleanly.
    """
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    fb = _food_milp_instance()
    obj = ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR")

    base_req = OptimizationExecutionRequest(
        app_job_id="R02-JOB-1",
        instance_digest=fb.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(
            solver_family="SciPy_HiGHS",
            requested_time_limit_s=10.0,
            requested_mip_rel_gap=0.0,
            requested_threads=1,
            requested_seed=11,
        ),
        factory_id="FAC-R02",
        requested_by="analyst",
    )
    env_base, _, _, _ = svc.run_single_objective(base_req, fb)
    assert env_base.operation_attestation is not None

    # Different ephemeral job/request IDs with identical semantic operation must preserve operation_digest
    replay_req = OptimizationExecutionRequest(
        app_job_id="R02-JOB-REPLAY-DIFFERENT",
        instance_digest=fb.instance_digest,
        objective_spec=obj,
        solver_config=base_req.solver_config,
        factory_id="FAC-R02",
        requested_by="other_user",
    )
    replay_spec = build_single_objective_operation_spec(replay_req, fb)
    ver_ok = svc.verify_consumer_result(
        env_base,
        expected_factory_id="FAC-R02",
        expected_operation_digest=replay_spec.operation_digest,
        require_operation_attestation=True,
    )
    assert ver_ok.trusted is True
    assert ver_ok.attestation_status == AttestationVerificationStatus.VERIFIED_ATTESTED
    assert ver_ok.operation_match_valid is True

    # Mutating seed, threads, time_limit, or mip_rel_gap MUST each yield a distinct operation_digest
    variants = [
        {"requested_seed": 22},
        {"requested_threads": 4},
        {"requested_time_limit_s": 25.0},
        {"requested_mip_rel_gap": 0.05},
    ]
    for upd in variants:
        alt_req = base_req.model_copy(
            update={"solver_config": base_req.solver_config.model_copy(update=upd)}
        )
        alt_spec = build_single_objective_operation_spec(alt_req, fb)
        assert alt_spec.operation_digest != env_base.operation_attestation.operation_digest
        ver_bad = svc.verify_consumer_result(
            env_base,
            expected_factory_id="FAC-R02",
            expected_operation_digest=alt_spec.operation_digest,
            require_operation_attestation=True,
        )
        assert ver_bad.trusted is False
        assert ver_bad.attestation_status == AttestationVerificationStatus.OPERATION_MISMATCH


@requires_cpsat
def test_r02_single_objective_native_cpsat_config_and_effective_policy() -> None:
    """Scenarios 4b & 5b: Native CP-SAT applies all 4 requested options faithfully & rejects swaps."""
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    sched = _textile_scheduling_instance()
    obj = ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks")

    req_1 = OptimizationExecutionRequest(
        app_job_id="R02-CPSAT-1",
        instance_digest=sched.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(
            solver_family="OR_Tools_CP_SAT",
            requested_time_limit_s=10.0,
            requested_threads=1,
            requested_seed=42,
            requested_mip_rel_gap=0.0,
        ),
        factory_id="FAC-R02",
        requested_by="scheduler",
    )
    req_2 = OptimizationExecutionRequest(
        app_job_id="R02-CPSAT-2",
        instance_digest=sched.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(
            solver_family="OR_Tools_CP_SAT",
            requested_time_limit_s=10.0,
            requested_threads=2,
            requested_seed=99,
            requested_mip_rel_gap=0.0,
        ),
        factory_id="FAC-R02",
        requested_by="scheduler",
    )

    env1, rec1, _, _ = svc.run_single_objective(req_1, sched)
    env2, rec2, _, _ = svc.run_single_objective(req_2, sched)

    assert rec1.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec1.effective_solver_policy is not None
    assert rec1.effective_solver_policy.policy_consistent is True
    assert rec1.effective_solver_policy.unsupported_requested_options == ()
    assert dict(rec1.effective_solver_policy.applied_options) == {
        "max_time_in_seconds": 10.0,
        "num_search_workers": 1,
        "random_seed": 42,
        "relative_gap_limit": 0.0,
    }
    assert dict(rec2.effective_solver_policy.applied_options) == {
        "max_time_in_seconds": 10.0,
        "num_search_workers": 2,
        "random_seed": 99,
        "relative_gap_limit": 0.0,
    }

    assert env1.operation_attestation is not None and env2.operation_attestation is not None
    assert env1.operation_attestation.operation_digest != env2.operation_attestation.operation_digest

    spec2 = build_single_objective_operation_spec(req_2, sched)
    ver_swap = svc.verify_consumer_result(
        env1,
        expected_factory_id="FAC-R02",
        expected_operation_digest=spec2.operation_digest,
        require_operation_attestation=True,
    )
    assert ver_swap.trusted is False
    assert ver_swap.attestation_status == AttestationVerificationStatus.OPERATION_MISMATCH


def test_r02_effective_solver_policy_honesty_highs_lp_and_milp() -> None:
    """Scenario 5a: HiGHS honestly reports unsupported options without inventing applied values."""
    reg = build_default_six_formulation_registry()

    lp = _textile_lp_instance()
    req_lp = OptimizationExecutionRequest(
        app_job_id="R02-HIGHS-LP",
        instance_digest=lp.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=SolverConfigurationDescriptor(
            solver_family="SciPy_HiGHS",
            requested_time_limit_s=12.0,
            requested_threads=3,
            requested_seed=17,
            requested_mip_rel_gap=0.0,
        ),
        factory_id="FAC-R02",
        requested_by="analyst",
    )
    rec_lp, _, _ = execute_optimization_request(reg, req_lp, lp)
    assert rec_lp.publication_status == ResultPublicationStatus.PUBLISHED
    pol_lp = rec_lp.effective_solver_policy
    assert pol_lp is not None
    assert pol_lp.policy_consistent is True
    assert pol_lp.unsupported_requested_options == ("requested_threads", "requested_seed")
    assert pol_lp.not_applicable_options == ("requested_mip_rel_gap",)
    assert dict(pol_lp.applied_options) == {"time_limit": 12.0, "presolve": True}
    assert "seed" not in pol_lp.applied_options and "threads" not in pol_lp.applied_options

    fb = _food_milp_instance()
    req_milp = OptimizationExecutionRequest(
        app_job_id="R02-HIGHS-MILP",
        instance_digest=fb.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
        solver_config=SolverConfigurationDescriptor(
            solver_family="SciPy_HiGHS",
            requested_time_limit_s=8.0,
            requested_mip_rel_gap=0.02,
            requested_threads=2,
            requested_seed=5,
        ),
        factory_id="FAC-R02",
        requested_by="analyst",
    )
    rec_milp, _, _ = execute_optimization_request(reg, req_milp, fb)
    assert rec_milp.publication_status == ResultPublicationStatus.PUBLISHED
    pol_milp = rec_milp.effective_solver_policy
    assert pol_milp is not None
    assert pol_milp.policy_consistent is True
    assert pol_milp.unsupported_requested_options == ("requested_threads", "requested_seed")
    assert pol_milp.not_applicable_options == ()
    assert dict(pol_milp.applied_options) == {
        "time_limit": 8.0,
        "presolve": True,
        "mip_rel_gap": 0.02,
    }


def test_r02_policy_substitution_fault_injection_rejected_fail_closed() -> None:
    """Scenario 6: Claiming mismatched solver family, wrong applied options, or unsupported option
    as applied fails closed (SOLVER_EXECUTION_FAILURE + WITHHELD); default service blocks doubles.
    """
    reg = build_default_six_formulation_registry()
    lp = _textile_lp_instance()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")
    req = OptimizationExecutionRequest(
        app_job_id="R02-SUB-TEST",
        instance_digest=lp.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(
            solver_family="SciPy_HiGHS",
            requested_time_limit_s=10.0,
            requested_seed=17,
        ),
        factory_id="FAC-R02",
        requested_by="analyst",
    )

    # Known optimal LP primal for TX-OR-P01 (K1->KM1=100, K1->KM2=0 -> obj=1000)
    bad_adapters = [
        _FaultPolicyLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="test-double-1.0",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="optimal",
                raw_x=(100.0, 0.0),
                native_objective=1000.0,
                applied_options={"time_limit": 1.0, "presolve": True},  # time_limit mismatch!
            )
        ),
        _FaultPolicyLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="test-double-1.0",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="optimal",
                raw_x=(100.0, 0.0),
                native_objective=1000.0,
                applied_options={"time_limit": 10.0, "presolve": True, "random_seed": 17},
            )
        ),
        _FaultPolicyLinearAdapter(
            RawNativeOutcome(
                solver_name="Other_LP_Solver",
                solver_version="test-double-1.0",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="optimal",
                raw_x=(100.0, 0.0),
                native_objective=1000.0,
                applied_options={"time_limit": 10.0, "presolve": True},
            ),
            family="Other_LP_Solver",
        ),
    ]

    svc_default = OptimizationConsumerService(reg)
    with pytest.raises(PermissionError, match="UNTRUSTED_CALLER_ADAPTER_PROHIBITED"):
        svc_default.run_single_objective(req, lp, adapter=bad_adapters[0])

    svc_inj = OptimizationConsumerService(reg, allow_injected_test_adapters=True)
    for bad in bad_adapters:
        env, rec, _, _ = svc_inj.run_single_objective(req, lp, adapter=bad)
        assert rec.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
        assert rec.publication_status == ResultPublicationStatus.WITHHELD
        assert rec.effective_solver_policy is not None
        assert rec.effective_solver_policy.policy_consistent is False
        assert any(e.startswith("SOLVER_POLICY_SUBSTITUTION_DETECTED:") for e in rec.errors)
        assert env.publication_status == ResultPublicationStatus.WITHHELD
        assert env.decision_standing == ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME
        assert env.operation_attestation is not None
        assert env.operation_attestation.effective_policy_consistent is False


def test_r02_robust_epigraph_receipt_sealing_and_substitution_rejection() -> None:
    """Scenario 7: Both MINIMAX_COST & MINIMAX_REGRET emit sealed epigraph_receipt linked in
    execution_receipt_digests; epigraph policy substitution fails closed (WITHHELD).
    """
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    for mode in (RobustMode.MINIMAX_COST, RobustMode.MINIMAX_REGRET):
        env, res = svc.run_robust_allocation(
            scns,
            obj,
            mode,
            factory_id="FAC-R02",
            parent_instance=base,
            scenario_definitions=sdefs,
        )
        assert res.epigraph_receipt is not None
        assert res.epigraph_receipt.receipt_digest == res.epigraph_receipt.compute_expected_digest()
        assert res.epigraph_receipt.effective_solver_policy is not None
        assert res.epigraph_receipt.effective_solver_policy.policy_consistent is True
        assert res.epigraph_receipt.receipt_digest in env.execution_receipt_digests

    # Epigraph policy substitution via injected adapter fails closed
    svc_inj = OptimizationConsumerService(reg, allow_injected_test_adapters=True)
    # Epigraph vector has shared_allocs (2 vars: KM1=50, KM2=50) + z = 1300
    bad_epi = _FaultPolicyLinearAdapter(
        RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="epi-bad-1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="optimal",
            raw_x=(50.0, 50.0, 1300.0),
            native_objective=1300.0,
            applied_options={"time_limit": 999.0, "presolve": True},
        )
    )
    env_bad, res_bad = svc_inj.run_robust_allocation(
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-R02",
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=bad_epi,
    )
    assert res_bad.status == CampaignStatus.FAILED
    assert res_bad.publication_status == ResultPublicationStatus.WITHHELD
    assert res_bad.epigraph_receipt is not None
    assert res_bad.epigraph_receipt.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
    assert res_bad.epigraph_receipt.effective_solver_policy is not None
    assert res_bad.epigraph_receipt.effective_solver_policy.policy_consistent is False
    assert any(e.startswith("SOLVER_POLICY_SUBSTITUTION_DETECTED:") for e in res_bad.errors)
    assert env_bad.publication_status == ResultPublicationStatus.WITHHELD


def test_r02_receipt_digest_seals_applied_config_and_effective_policy() -> None:
    """Scenario 8: receipt_digest seals applied_solver_config, requested_solver_config, and
    effective_solver_policy; tampering raises ValidationError.
    """
    reg = build_default_six_formulation_registry()
    lp = _textile_lp_instance()
    req = OptimizationExecutionRequest(
        app_job_id="R02-REC-SEAL",
        instance_digest=lp.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-R02",
        requested_by="analyst",
    )
    rec, _, _ = execute_optimization_request(reg, req, lp)
    assert rec.applied_solver_config is not None
    assert rec.effective_solver_policy is not None

    # Tampering applied_solver_config changes digest & stale receipt_digest raises ValidationError
    tampered_dict: dict[str, Any] = rec.model_dump()
    tampered_dict["applied_solver_config"] = {"time_limit": 999.0, "presolve": False}
    with pytest.raises(ValidationError, match="receipt_digest"):
        OptimizationExecutionReceipt.model_validate(tampered_dict)

    resealed_modified = OptimizationExecutionReceipt.model_validate(
        {
            **rec.model_dump(),
            "applied_solver_config": {"time_limit": 999.0, "presolve": False},
            "receipt_digest": "",
        }
    )
    assert resealed_modified.receipt_digest != rec.receipt_digest

    # PUBLISHED receipt cannot carry policy_consistent=False (non-simulated)
    bad_pol = rec.effective_solver_policy.model_copy(
        update={"policy_consistent": False, "policy_mismatch_reasons": ("TAMPERED",)}
    )
    with pytest.raises(ValidationError, match="consistent effective solver policy"):
        OptimizationExecutionReceipt.model_validate(
            {**rec.model_dump(), "effective_solver_policy": bad_pol.model_dump(), "receipt_digest": ""}
        )


def test_r02_attestation_tampering_and_historical_compatibility() -> None:
    """Scenarios 9 & 10: Attestation tampering rejected; legacy unattested envelopes are classified
    UNATTESTED_HISTORICAL under non-strict compatibility (never promoted to VERIFIED_ATTESTED) and
    rejected under require_operation_attestation=True or expected_operation_digest.
    """
    reg = build_default_six_formulation_registry()
    store = AuthoritativeEvidenceStore()
    svc = OptimizationConsumerService(reg, evidence_store=store)
    lp = _textile_lp_instance()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")
    req = OptimizationExecutionRequest(
        app_job_id="R02-TAMPER-LEG",
        instance_digest=lp.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-R02",
        requested_by="analyst",
    )
    env, _, _, _ = svc.run_single_objective(req, lp)
    assert env.operation_attestation is not None

    # 9a. Tamper denormalized metadata & payload -> ATTESTATION_INVALID, seal/store failures
    tampered_att = env.operation_attestation.model_copy(update={"factory_id": "FAC-EVIL"})
    tampered_fac_env = env.model_copy(update={"operation_attestation": tampered_att})
    ver_fac = svc.verify_consumer_result(tampered_fac_env, expected_factory_id="FAC-R02")
    assert ver_fac.trusted is False
    assert ver_fac.store_registered is False
    assert ver_fac.attestation_status == AttestationVerificationStatus.ATTESTATION_INVALID
    assert "INVALID_OPERATION_ATTESTATION" in ver_fac.errors
    assert "UNREGISTERED_OR_FORGED_CONSUMER_RESULT" in ver_fac.errors

    tampered_budget_env = env.model_copy(
        update={
            "operation_attestation": env.operation_attestation.model_copy(
                update={
                    "canonical_operation_payload": {
                        **dict(env.operation_attestation.canonical_operation_payload),
                        "extra_tamper": 1,
                    }
                }
            )
        }
    )
    ver_tamper = svc.verify_consumer_result(tampered_budget_env, expected_factory_id="FAC-R02")
    assert ver_tamper.trusted is False
    assert ver_tamper.seal_valid is False
    assert "INVALID_HOST_AUTHORITY_SEAL" in ver_tamper.errors
    assert "UNREGISTERED_OR_FORGED_CONSUMER_RESULT" in ver_tamper.errors

    # 10. Historical unattested envelope (operation_attestation=None) legitimately sealed by host
    unsealed = env.model_copy(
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
        factory_id="FAC-R02",
        result_id=str(legacy_env.result_id),
        envelope=legacy_env,
    )

    ver_compat = svc.verify_consumer_result(legacy_env, expected_factory_id="FAC-R02")
    assert ver_compat.trusted is True
    assert ver_compat.operation_attested is False
    assert ver_compat.attestation_status == AttestationVerificationStatus.UNATTESTED_HISTORICAL
    assert ver_compat.attestation_status != AttestationVerificationStatus.VERIFIED_ATTESTED

    ver_strict = svc.verify_consumer_result(
        legacy_env, expected_factory_id="FAC-R02", require_operation_attestation=True
    )
    assert ver_strict.trusted is False
    assert ver_strict.operation_attested is False
    assert ver_strict.attestation_status == AttestationVerificationStatus.MISSING_REQUIRED_ATTESTATION
    assert "HISTORICAL_UNATTESTED_ENVELOPE_REJECTED" in ver_strict.errors

    expected_op = build_single_objective_operation_spec(req, lp)
    ver_expected = svc.verify_consumer_result(
        legacy_env,
        expected_factory_id="FAC-R02",
        expected_operation_digest=expected_op.operation_digest,
    )
    assert ver_expected.trusted is False
    assert ver_expected.operation_match_valid is False
    assert ver_expected.attestation_status == AttestationVerificationStatus.MISSING_REQUIRED_ATTESTATION


def test_r02_fa_highs_presolve_missing_false_or_wrong_type_rejected() -> None:
    """F-FA01: HiGHS applied_options must carry exact bool presolve=True across direct,
    single-objective, and robust epigraph paths (LP & MILP).
    """
    reg = build_default_six_formulation_registry()
    lp = _textile_lp_instance()
    base, scns, sdefs = _textile_three_scenarios()
    cfg_lp = SolverConfigurationDescriptor(solver_family="SciPy_HiGHS", requested_time_limit_s=10.0)
    cfg_milp = SolverConfigurationDescriptor(
        solver_family="SciPy_HiGHS", requested_time_limit_s=10.0, requested_mip_rel_gap=0.0
    )

    bad_presolve_cases: list[tuple[str, dict[str, Any]]] = [
        ("MISSING_APPLIED_PRESOLVE_OPTION", {"time_limit": 10.0}),
        ("APPLIED_PRESOLVE_MISMATCH", {"time_limit": 10.0, "presolve": False}),
        ("APPLIED_PRESOLVE_MISMATCH", {"time_limit": 10.0, "presolve": 1}),
        ("APPLIED_PRESOLVE_MISMATCH", {"time_limit": 10.0, "presolve": "True"}),
        ("APPLIED_PRESOLVE_MISMATCH", {"time_limit": 10.0, "presolve": None}),
    ]
    req = OptimizationExecutionRequest(
        app_job_id="R02-FA-PRESOLVE",
        instance_digest=lp.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=cfg_lp,
        factory_id="FAC-R02",
        requested_by="assurance",
    )

    for expected_prefix, bad_opts in bad_presolve_cases:
        pol_lp = build_effective_solver_policy(
            requested_config=cfg_lp,
            effective_solver_family="SciPy_HiGHS",
            applied_solver_capability="SciPy_HiGHS_LP",
            solver_version="probe-1.0",
            requires_milp=False,
            applied_options=bad_opts,
        )
        assert pol_lp.policy_consistent is False
        assert any(r.startswith(expected_prefix) for r in pol_lp.policy_mismatch_reasons)

        pol_milp = build_effective_solver_policy(
            requested_config=cfg_milp,
            effective_solver_family="SciPy_HiGHS",
            applied_solver_capability="SciPy_HiGHS_MILP",
            solver_version="probe-1.0",
            requires_milp=True,
            applied_options={**bad_opts, "mip_rel_gap": 0.0},
        )
        assert pol_milp.policy_consistent is False
        assert any(r.startswith(expected_prefix) for r in pol_milp.policy_mismatch_reasons)

        bad_ad = _FaultPolicyLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="probe-1.0",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="optimal",
                raw_x=(100.0, 0.0),
                native_objective=1000.0,
                applied_options=bad_opts,
            )
        )
        rec, _, _ = execute_optimization_request(reg, req, lp, adapter=bad_ad)
        assert rec.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
        assert rec.publication_status == ResultPublicationStatus.WITHHELD
        assert any(e.startswith("SOLVER_POLICY_SUBSTITUTION_DETECTED:") for e in rec.errors)

        bad_epi = _FaultPolicyLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="probe-1.0",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="optimal",
                raw_x=(50.0, 50.0, 1300.0),
                native_objective=1300.0,
                applied_options=bad_opts,
            )
        )
        rob = execute_robust_optimization(
            reg,
            scns,
            ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
            RobustMode.MINIMAX_COST,
            parent_instance=base,
            scenario_definitions=sdefs,
            epigraph_adapter=bad_epi,
        )
        assert rob.status == CampaignStatus.FAILED
        assert rob.publication_status == ResultPublicationStatus.WITHHELD
        assert rob.epigraph_receipt is not None
        assert rob.epigraph_receipt.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
        assert any(e.startswith("SOLVER_POLICY_SUBSTITUTION_DETECTED:") for e in rob.errors)


def test_r02_fa_capability_family_and_lp_milp_consistency() -> None:
    """F-FA02: applied_solver_capability and requested capability must match solver family
    and LP vs MILP classification; CP-SAT rejects non-CP-SAT capabilities or mismatched adapters.
    """
    reg = build_default_six_formulation_registry()
    cfg_highs = SolverConfigurationDescriptor(solver_family="SciPy_HiGHS", requested_time_limit_s=10.0)
    cfg_cpsat = SolverConfigurationDescriptor(
        solver_family="OR_Tools_CP_SAT",
        requested_time_limit_s=10.0,
        requested_threads=1,
        requested_seed=42,
        requested_mip_rel_gap=0.0,
    )
    highs_lp_opts = {"time_limit": 10.0, "presolve": True}
    highs_milp_opts = {"time_limit": 10.0, "presolve": True, "mip_rel_gap": 0.0}
    cpsat_opts = {
        "max_time_in_seconds": 10.0,
        "num_search_workers": 1,
        "random_seed": 42,
        "relative_gap_limit": 0.0,
    }

    bad_cap_cases = [
        (cfg_highs, "SciPy_HiGHS", "SciPy_HiGHS_LP", True, highs_milp_opts, "APPLIED_CAPABILITY_MISMATCH:"),
        (cfg_highs, "SciPy_HiGHS", "SciPy_HiGHS_MILP", False, highs_lp_opts, "APPLIED_CAPABILITY_MISMATCH:"),
        (
            SolverConfigurationDescriptor(solver_family="HiGHS_LP"),
            "SciPy_HiGHS",
            "SciPy_HiGHS_LP",
            True,
            highs_milp_opts,
            "REQUESTED_CAPABILITY_MISMATCH:",
        ),
        (
            SolverConfigurationDescriptor(solver_family="HiGHS_MILP"),
            "SciPy_HiGHS",
            "SciPy_HiGHS_MILP",
            False,
            highs_lp_opts,
            "REQUESTED_CAPABILITY_MISMATCH:",
        ),
        (cfg_highs, "SciPy_HiGHS", "OR_Tools_CP_SAT", False, highs_lp_opts, "APPLIED_CAPABILITY_MISMATCH:"),
        (cfg_cpsat, "OR_Tools_CP_SAT", "SciPy_HiGHS_MILP", True, cpsat_opts, "APPLIED_CAPABILITY_MISMATCH:"),
        (cfg_cpsat, "OR_Tools_CP_SAT", "UNKNOWN_CPSAT_CAP", True, cpsat_opts, "APPLIED_CAPABILITY_MISMATCH:"),
    ]
    for cfg, eff_fam, cap, req_milp, opts, err_prefix in bad_cap_cases:
        pol = build_effective_solver_policy(
            requested_config=cfg,
            effective_solver_family=eff_fam,
            applied_solver_capability=cap,
            solver_version="probe-1.0",
            requires_milp=req_milp,
            applied_options=opts,
        )
        assert pol.policy_consistent is False
        assert any(r.startswith(err_prefix) for r in pol.policy_mismatch_reasons)

    # CP-SAT scheduling request with mismatched non-CP-SAT custom adapter fails closed (WITHHELD)
    sched = _textile_scheduling_instance()
    req_cp = OptimizationExecutionRequest(
        app_job_id="R02-FA-CP-MISMATCH",
        instance_digest=sched.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks"),
        solver_config=cfg_cpsat,
        factory_id="FAC-R02",
        requested_by="assurance",
    )
    bogus_cp_adapter = _FaultPolicyLinearAdapter(
        RawNativeOutcome(
            solver_name="Custom_Scheduling_Double",
            solver_version="probe-1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="optimal",
            raw_solution_payload={
                "assignments": {"J1": "L1", "J2": "L1"},
                "start_ticks": {"J1": 0, "J2": 6},
                "end_ticks": {"J1": 3, "J2": 9},
                "setup_start_ticks": {"J1": 0, "J2": 3},
                "predecessors": {"J1": None, "J2": "J1"},
            },
            native_objective=2.0,
            applied_options=cpsat_opts,
        ),
        family="Custom_Scheduling_Double",
    )
    rec_cp, _, _ = execute_optimization_request(reg, req_cp, sched, adapter=bogus_cp_adapter)
    assert rec_cp.publication_status == ResultPublicationStatus.WITHHELD
    assert rec_cp.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
    assert rec_cp.applied_solver_capability == "Custom_Scheduling_Double"
    assert rec_cp.effective_solver_policy is not None
    assert rec_cp.effective_solver_policy.policy_consistent is False


def test_r02_fa_unknown_unsupported_solver_family_and_capability_fail_closed() -> None:
    """F-FA03: Unknown/unsupported solver families or capabilities NEVER pass policy_consistent=True."""
    reg = build_default_six_formulation_registry()
    lp = _textile_lp_instance()
    cfg_unk = SolverConfigurationDescriptor(solver_family="Unknown_Solver_X", requested_time_limit_s=10.0)

    pol_unk = build_effective_solver_policy(
        requested_config=cfg_unk,
        effective_solver_family="Unknown_Solver_X",
        applied_solver_capability="Unknown_Solver_X_LP",
        solver_version="1.0",
        requires_milp=False,
        applied_options={"time_limit": 10.0},
    )
    assert pol_unk.policy_consistent is False
    assert any(
        r.startswith("UNSUPPORTED_SOLVER_FAMILY_OR_CAPABILITY:")
        for r in pol_unk.policy_mismatch_reasons
    )

    req_unk = OptimizationExecutionRequest(
        app_job_id="R02-FA-UNK-E2E",
        instance_digest=lp.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=cfg_unk,
        factory_id="FAC-R02",
        requested_by="assurance",
    )
    # Default execution without custom adapter rejects pre-solve
    rec_pre, _, _ = execute_optimization_request(reg, req_unk, lp)
    assert rec_pre.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert rec_pre.publication_status == ResultPublicationStatus.WITHHELD

    # Custom adapter matching unknown family is STILL rejected by effective policy verification
    ad_unk = _FaultPolicyLinearAdapter(
        RawNativeOutcome(
            solver_name="Unknown_Solver_X",
            solver_version="1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="optimal",
            raw_x=(100.0, 0.0),
            native_objective=1000.0,
            applied_options={"time_limit": 10.0},
        ),
        family="Unknown_Solver_X",
    )
    rec_e2e, _, _ = execute_optimization_request(reg, req_unk, lp, adapter=ad_unk)
    assert rec_e2e.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
    assert rec_e2e.publication_status == ResultPublicationStatus.WITHHELD
    assert any(e.startswith("SOLVER_POLICY_SUBSTITUTION_DETECTED:") for e in rec_e2e.errors)


def test_r02_fa_simulated_fault_compatibility_boundaries_preserved() -> None:
    """Preserves simulated-fault semantics: omitted applied_options withholds at consumer level
    only, while explicit tampered applied_options (e.g., presolve=False) fails closed at execution.
    """
    reg = build_default_six_formulation_registry()
    svc_inj = OptimizationConsumerService(reg, allow_injected_test_adapters=True)
    lp = _textile_lp_instance()
    req = OptimizationExecutionRequest(
        app_job_id="R02-FA-SIM-BOUNDARY",
        instance_digest=lp.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-R02",
        requested_by="assurance",
    )

    sim_omitted = _FaultPolicyLinearAdapter(
        RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="sim-1.0",
            native_status=NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
            raw_status_code=1,
            raw_message="timeout with feasible incumbent",
            raw_x=(100.0, 0.0),
            native_objective=1000.0,
            applied_options=None,
            is_simulated_fault=True,
        )
    )
    rec_omit, _, _ = execute_optimization_request(reg, req, lp, adapter=sim_omitted)
    assert rec_omit.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_omit.effective_solver_policy is not None
    assert rec_omit.effective_solver_policy.policy_consistent is False
    assert "SIMULATED_FAULT_OMITTED_APPLIED_OPTIONS" in rec_omit.effective_solver_policy.policy_mismatch_reasons

    env_omit, _, _, _ = svc_inj.run_single_objective(req, lp, adapter=sim_omitted)
    assert env_omit.publication_status == ResultPublicationStatus.WITHHELD
    assert env_omit.contains_simulated_fault_evidence is True

    sim_bad_presolve = _FaultPolicyLinearAdapter(
        RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="sim-1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="optimal",
            raw_x=(100.0, 0.0),
            native_objective=1000.0,
            applied_options={"time_limit": 10.0, "presolve": False},
            is_simulated_fault=True,
        )
    )
    rec_bad, _, _ = execute_optimization_request(reg, req, lp, adapter=sim_bad_presolve)
    assert rec_bad.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
    assert rec_bad.publication_status == ResultPublicationStatus.WITHHELD
    assert any(e.startswith("SOLVER_POLICY_SUBSTITUTION_DETECTED:") for e in rec_bad.errors)
