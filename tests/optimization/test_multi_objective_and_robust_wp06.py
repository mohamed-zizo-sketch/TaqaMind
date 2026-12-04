"""Permanent OR-WP06 reference & adversarial tests: Multi-Objective & Robust Optimization.

Clearly distinguishes REAL native executions (SciPy/HiGHS LP/MILP and OR-Tools
CP-SAT) from controlled fault-injection test doubles (`is_simulated_fault=True`).
Covers accepted mathematical benchmarks across Iron, Food, and Textile plus
every required adversarial check.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from taqamind.optimization import (
    CampaignResourceBudget,
    CampaignStatus,
    CompiledLinearModel,
    ConstraintConfiguration,
    EpsilonConstraintResult,
    LexicographicOptimizationResult,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimalityQualification,
    OptimizationInstance,
    ParetoCoverageClaim,
    RawNativeOutcome,
    ResultPublicationStatus,
    RobustMode,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
    build_default_six_formulation_registry,
    classify_pareto_dominance,
    derive_scenario_instance,
    execute_epsilon_constraint_optimization,
    execute_lexicographic_optimization,
    execute_robust_optimization,
    is_cpsat_available,
    validate_scenario_compatibility,
    verify_multi_objective_result,
    verify_robust_candidate,
)

requires_cpsat = pytest.mark.skipif(
    not is_cpsat_available(), reason="Optional ortools CP-SAT not installed in this environment."
)


class _ControlledFaultLinearAdapter:
    """Deterministic test double for simulated solver fault & incumbent-only paths."""

    def __init__(self, outcome: RawNativeOutcome) -> None:
        self._outcome = outcome
        self.calls = 0

    @property
    def solver_family(self) -> str:
        return "SciPy_HiGHS"

    @property
    def solver_version(self) -> str:
        return "simulated-linear-double-1.0"

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        self.calls += 1
        return self._outcome


# ===========================================================================
# Helper Fixtures Grounded in Accepted Iron, Food & Textile Research
# ===========================================================================


def _textile_robust_scenarios() -> tuple[
    OptimizationInstance,
    list[OptimizationInstance],
    dict[str, ScenarioDefinition],
]:
    """Accepted Textile TX-OR-P01 3-scenario reference (x in [0, 60])."""
    base = OptimizationInstance(
        instance_id="TX-ROB-BASE",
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
    s_nom = derive_scenario_instance(base, scn_nom_def)
    s_tight = derive_scenario_instance(base, scn_tight_def)
    s_shift = derive_scenario_instance(base, scn_shift_def)
    sdefs = {
        "SCN-NOMINAL": scn_nom_def,
        "SCN-TIGHT-KM1": scn_tight_def,
        "SCN-COST-SHIFT": scn_shift_def,
    }
    return base, [s_nom, s_tight, s_shift], sdefs


def _food_mo_and_robust_base() -> OptimizationInstance:
    """Accepted Food FB-OR01 synthetic 3-lot, 2-demand reference (01_OR01_Mathematical_Spec)."""
    return OptimizationInstance(
        instance_id="FB-OR01-MO-REF",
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
            "eligible_arcs": {
                ("D1", "L1"),
                ("D1", "L2"),
                ("D2", "L2"),
                ("D2", "L3"),
            },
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


def _textile_p02_3job_instance() -> OptimizationInstance:
    """Accepted Textile TX-OR-P02 3-job tie-breaking reference (EF-R02: T=3, S=2, Cmax=11)."""
    return OptimizationInstance(
        instance_id="TX-MO-P02-3J",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup"),
            release_applies_to="PROCESSING_ONLY",
        ),
        parameters={
            "jobs": ("J1", "J2", "J3"),
            "machines": ("L1",),
            "eligible_machines": {"J1": ("L1",), "J2": ("L1",), "J3": ("L1",)},
            "proc_ticks": {("J1", "L1"): 3, ("J2", "L1"): 3, ("J3", "L1"): 3},
            "release_ticks": {"J1": 0, "J2": 0, "J3": 0},
            "due_ticks": {"J1": 4, "J2": 8, "J3": 12},
            "initial_setup_ticks": {("J1", "L1"): 0, ("J2", "L1"): 0, ("J3", "L1"): 0},
            "seq_setup_ticks": {
                ("J1", "J2", "L1"): 3,
                ("J1", "J3", "L1"): 1,
                ("J2", "J1", "L1"): 1,
                ("J2", "J3", "L1"): 3,
                ("J3", "J1", "L1"): 2,
                ("J3", "J2", "L1"): 1,
            },
            "horizon_ticks": 25,
        },
        provenance=(),
    )


def _textile_p02_2job_tradeoff_instance() -> OptimizationInstance:
    """Accepted Textile TX-OR-P02 2-job genuine trade-off: (T=2, S=3) vs (T=4, S=1)."""
    return OptimizationInstance(
        instance_id="TX-MO-P02-2J",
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


# ===========================================================================
# 1. Pareto Dominance Authority (Mixed Directions, Duplicates, Units, Bounds)
# ===========================================================================


def test_pareto_dominance_mixed_directions_duplicates_dominated_and_units() -> None:
    """Mixed minimize/maximize dominance, duplicate deduplication, and unit enforcement."""
    # 1. Accepted Textile 2-job (2,3) vs (4,1) and 3-job (3,2) dominating (21,2)
    specs_min_min = (
        ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks", sense="minimize"),
        ObjectiveSpecification(objective_id="OBJ-P02-SETUP", unit="ticks", sense="minimize"),
    )
    labeled_2j, front_2j = classify_pareto_dominance(
        [
            {
                "candidate_label": "SEQ-J1-J2",
                "objective_vector": {"OBJ-P02-TARD": 2, "OBJ-P02-SETUP": 3},
            },
            {
                "candidate_label": "SEQ-J2-J1",
                "objective_vector": {"OBJ-P02-TARD": 4, "OBJ-P02-SETUP": 1},
            },
        ],
        specs_min_min,
    )
    assert len(front_2j) == 2
    assert all(r.is_non_dominated for r in labeled_2j)

    labeled_3j, front_3j = classify_pareto_dominance(
        [
            {
                "candidate_label": "LEX-BEST",
                "objective_vector": {"OBJ-P02-TARD": 3, "OBJ-P02-SETUP": 2},
            },
            {
                "candidate_label": "DOM-TIE",
                "objective_vector": {"OBJ-P02-TARD": 21, "OBJ-P02-SETUP": 2},
            },
            {
                "candidate_label": "DUP-BEST",
                "objective_vector": {"OBJ-P02-TARD": 3, "OBJ-P02-SETUP": 2},
            },
        ],
        specs_min_min,
    )
    by_lbl = {r.candidate_label: r for r in labeled_3j}
    assert by_lbl["LEX-BEST"].is_non_dominated is True
    assert by_lbl["DOM-TIE"].is_non_dominated is False
    assert "LEX-BEST" in by_lbl["DOM-TIE"].dominated_by
    assert by_lbl["DUP-BEST"].is_non_dominated is True  # equal vectors NEVER dominate each other
    assert by_lbl["DUP-BEST"].duplicate_of == "LEX-BEST"
    assert [r.candidate_label for r in front_3j] == ["LEX-BEST"]

    # 2. Mixed directions: minimize cost (CUR), maximize service/output (kg)
    specs_mixed = (
        ObjectiveSpecification(objective_id="COST", unit="CUR", sense="minimize"),
        ObjectiveSpecification(objective_id="OUTPUT", unit="kg", sense="maximize"),
    )
    _, front_mix = classify_pareto_dominance(
        [
            {
                "candidate_label": "A",
                "objective_vector": {"COST": Decimal("100"), "OUTPUT": Decimal("50")},
                "objective_units": {"COST": "CUR", "OUTPUT": "kg"},
            },
            {
                "candidate_label": "B-DOMINATES-A",
                "objective_vector": {"COST": Decimal("100"), "OUTPUT": Decimal("60")},
                "objective_units": {"COST": "CUR", "OUTPUT": "kg"},
            },
            {
                "candidate_label": "C-TRADEOFF",
                "objective_vector": {"COST": Decimal("120"), "OUTPUT": Decimal("80")},
                "objective_units": {"COST": "CUR", "OUTPUT": "kg"},
            },
        ],
        specs_mixed,
    )
    assert [r.candidate_label for r in front_mix] == ["B-DOMINATES-A", "C-TRADEOFF"]

    # 3. Mismatched units rejected explicitly
    with pytest.raises(ValueError, match="Unit mismatch"):
        classify_pareto_dominance(
            [
                {
                    "candidate_label": "BAD-UNIT",
                    "objective_vector": {"COST": Decimal("100"), "OUTPUT": Decimal("50")},
                    "objective_units": {"COST": "CUR", "OUTPUT": "m"},
                }
            ],
            specs_mixed,
        )


# ===========================================================================
# 2. Real Native Multi-Objective Allocation (HiGHS — Runs in ALL Envs)
# ===========================================================================


def test_native_highs_food_epsilon_constraint_and_iron_lexicographic() -> None:
    """Food FB-OR01 exact Pareto (140,4)/(190,3)/(240,2) & Iron hierarchical shortage->cost."""
    reg = build_default_six_formulation_registry()

    # 1. Food FB-OR01 epsilon-constraint: Cost vs Active Arcs (includes infeasible eps=1!)
    fb_inst = _food_mo_and_robust_base()
    obj_cost = ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR")
    obj_arcs = ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count")
    eps_res = execute_epsilon_constraint_optimization(
        reg,
        fb_inst,
        primary_objective=obj_cost,
        constrained_objectives=(obj_arcs,),
        epsilon_grid=[
            {"OBJ-FOOD-ACTIVE-ARCS": 1},  # infeasible (2 orders need >= 2 active arcs)
            {"OBJ-FOOD-ACTIVE-ARCS": 2},  # (240 CUR, 2)
            {"OBJ-FOOD-ACTIVE-ARCS": 3},  # (190 CUR, 3)
            {"OBJ-FOOD-ACTIVE-ARCS": 4},  # (140 CUR, 4)
            {"OBJ-FOOD-ACTIVE-ARCS": 4},  # duplicate sample -> deduplicated in frontier
        ],
        budget=CampaignResourceBudget(max_subproblems=10, max_epsilon_samples=10),
    )
    assert eps_res.status == CampaignStatus.COMPLETE
    assert eps_res.publication_status == ResultPublicationStatus.PUBLISHED
    assert eps_res.coverage_claim == ParetoCoverageClaim.EVALUATED_SET_NON_DOMINATED_ONLY
    assert eps_res.is_globally_pareto_complete is False
    assert eps_res.is_approved_for_execution is False
    assert len(eps_res.subproblems) == 5  # infeasible sample PRESERVED, never silently skipped
    assert eps_res.subproblems[0].receipt.disposition.value == "native_infeasible"
    assert eps_res.verification_report is not None and eps_res.verification_report.verified is True

    frontier_vecs = sorted(
        (c.objective_vector["OBJ-FOOD-ALLOC-COST"], c.objective_vector["OBJ-FOOD-ACTIVE-ARCS"])
        for c in eps_res.non_dominated_frontier
    )
    assert frontier_vecs == [
        (Decimal("140"), 4),
        (Decimal("190"), 3),
        (Decimal("240"), 2),
    ]

    # 2. Iron OR01.B1 lexicographic hierarchy: Stage 1 min shortage (kg), Stage 2 min cost (CUR)
    iron_inst = OptimizationInstance(
        instance_id="IRON-LEX-SHORT-COST",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "authorized_shortage")
        ),
        parameters={
            "orders_demand": {"O1": Decimal("100")},
            "lots_supply": {"L1": Decimal("50"), "L2": Decimal("50")},
            "eligible_arcs": {("O1", "L1"), ("O1", "L2")},
            "unit_costs": {("O1", "L1"): Decimal("4"), ("O1", "L2"): Decimal("10")},
            "shortage_penalty": {"O1": Decimal("6")},  # cheaper than L2 (10), so cost alone shorts!
            "max_shortage": {"O1": Decimal("40")},
        },
        provenance=(),
    )
    # Stage 1 min shortage -> shortage = 0 kg (uses L1=50 + L2=50)
    # Stage 2 min transfer cost s.t. shortage <= 0 -> 50*4 + 50*10 = 700 CUR
    lex_res = execute_lexicographic_optimization(
        reg,
        iron_inst,
        (
            ObjectiveSpecification(objective_id="OBJ-IRON-SHORTAGE", unit="kg", priority_rank=1),
            ObjectiveSpecification(
                objective_id="OBJ-IRON-TRANSFER-COST", unit="CUR", priority_rank=2
            ),
        ),
    )
    assert lex_res.status == CampaignStatus.COMPLETE
    assert lex_res.publication_status == ResultPublicationStatus.PUBLISHED
    assert lex_res.lexicographic_optimality_proven is True
    assert lex_res.optimality_qualification == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
    assert lex_res.final_objective_vector["OBJ-IRON-SHORTAGE"] == Decimal("0")
    assert lex_res.final_objective_vector["OBJ-IRON-TRANSFER-COST"] == Decimal("700")
    assert lex_res.verification_report is not None and lex_res.verification_report.verified is True


# ===========================================================================
# 3. Real Native Multi-Objective Scheduling (CP-SAT — Textile & Food)
# ===========================================================================


@requires_cpsat
def test_native_cpsat_textile_2j_3j_and_food_fb_or02_multi_objective() -> None:
    """Textile 2-job (2,3)/(4,1), 3-job lexicographic (3,2,Cmax=11), Food FB-OR02 (2,8)/(0,10)."""
    reg = build_default_six_formulation_registry()

    # 1. Textile 2-job genuine trade-off via epsilon-constraint: (T=2, S=3) vs (T=4, S=1)
    tx_2j = _textile_p02_2job_tradeoff_instance()
    res_2j = execute_epsilon_constraint_optimization(
        reg,
        tx_2j,
        primary_objective=ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks"),
        constrained_objectives=(
            ObjectiveSpecification(objective_id="OBJ-P02-SETUP", unit="ticks"),
        ),
        epsilon_grid=[{"OBJ-P02-SETUP": 1}, {"OBJ-P02-SETUP": 3}],
        solver_family="OR_Tools_CP_SAT",
    )
    assert res_2j.status == CampaignStatus.COMPLETE
    assert res_2j.publication_status == ResultPublicationStatus.PUBLISHED
    assert res_2j.verification_report is not None and res_2j.verification_report.verified is True
    vecs_2j = sorted(
        (c.objective_vector["OBJ-P02-TARD"], c.objective_vector["OBJ-P02-SETUP"])
        for c in res_2j.non_dominated_frontier
    )
    assert vecs_2j == [(2, 3), (4, 1)]

    # 2. Textile 3-job lexicographic tie-breaking (min setup -> min tardiness -> min makespan=11)
    tx_3j = _textile_p02_3job_instance()
    lex_3j = execute_lexicographic_optimization(
        reg,
        tx_3j,
        (
            ObjectiveSpecification(objective_id="OBJ-P02-SETUP", unit="ticks", priority_rank=1),
            ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks", priority_rank=2),
            ObjectiveSpecification(objective_id="OBJ-P02-MAKESPAN", unit="ticks", priority_rank=3),
        ),
        solver_family="OR_Tools_CP_SAT",
    )
    assert lex_3j.status == CampaignStatus.COMPLETE
    assert lex_3j.publication_status == ResultPublicationStatus.PUBLISHED
    assert lex_3j.lexicographic_optimality_proven is True
    assert lex_3j.final_objective_vector["OBJ-P02-SETUP"] == 2
    assert lex_3j.final_objective_vector["OBJ-P02-TARD"] == 3
    assert lex_3j.final_objective_vector["OBJ-P02-MAKESPAN"] == 11

    # 3. Food FB-OR02 genuine trade-off: Plan A (T=2, Cmax=8) vs Plan B (T=0, Cmax=10)
    fb_trade = OptimizationInstance(
        instance_id="WP06-FB-OR02-MO",
        formulation_id="FB-OR02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=(
                "nonpreemptive",
                "eligibility",
                "release",
                "horizon",
                "shared_cip_capacity",
                "prohibited_transitions",
            )
        ),
        parameters={
            "batches": ("B1", "B2"),
            "lines": ("M1", "M2"),
            "eligible_lines": {"B1": ("M1", "M2"), "B2": ("M1",)},
            "proc_ticks": {("B1", "M1"): 4, ("B1", "M2"): 10, ("B2", "M1"): 4},
            "release_ticks": {"B1": 0, "B2": 0},
            "due_ticks": {"B1": 10, "B2": 6},
            "prohibited_transitions": (("B2", "B1", "M1"),),
            "shared_cip_capacity": 1,
            "horizon_ticks": 15,
        },
        provenance=(),
    )
    res_fb = execute_epsilon_constraint_optimization(
        reg,
        fb_trade,
        primary_objective=ObjectiveSpecification(objective_id="OBJ-FOOD-TARDINESS", unit="ticks"),
        constrained_objectives=(
            ObjectiveSpecification(objective_id="OBJ-FOOD-MAKESPAN", unit="ticks"),
        ),
        epsilon_grid=[{"OBJ-FOOD-MAKESPAN": 8}, {"OBJ-FOOD-MAKESPAN": 10}],
        solver_family="OR_Tools_CP_SAT",
    )
    assert res_fb.status == CampaignStatus.COMPLETE
    assert res_fb.publication_status == ResultPublicationStatus.PUBLISHED
    vecs_fb = sorted(
        (c.objective_vector["OBJ-FOOD-TARDINESS"], c.objective_vector["OBJ-FOOD-MAKESPAN"])
        for c in res_fb.non_dominated_frontier
    )
    assert vecs_fb == [(0, 10), (2, 8)]


# ===========================================================================
# 4. Real Native Finite-Scenario Robust Optimization (Textile & Food)
# ===========================================================================


def test_native_highs_textile_minimax_cost_and_minimax_regret_reference() -> None:
    """Exact Textile TX-OR-P01 continuous minimax cost (37.5->1250) & minimax regret (50->200)."""
    reg = build_default_six_formulation_registry()
    base, scenarios, sdefs = _textile_robust_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # 1. Nominal optimum (x=100, KM2=0) FAILS robust feasibility in SCN-TIGHT-KM1 (cap 60)!
    nom_ver = verify_robust_candidate(
        reg,
        scenarios,
        {"allocations": {("K1", "KM1"): 100.0, ("K1", "KM2"): 0.0}},
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert nom_ver.verified is False
    assert nom_ver.robustly_feasible_all_scenarios is False
    assert any("SCENARIO_INFEASIBLE:SCN-TIGHT-KM1" in e for e in nom_ver.errors)

    # 2. Minimax Cost (with reference optima computed for regret transparency):
    #    Exact analytical optimum: KM1=37.5, KM2=62.5 -> worst-case 1250 CUR, max regret 250 CUR
    res_mc = execute_robust_optimization(
        reg,
        scenarios,
        obj,
        RobustMode.MINIMAX_COST,
        compute_reference_optima=True,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_mc.status == CampaignStatus.COMPLETE
    assert res_mc.publication_status == ResultPublicationStatus.PUBLISHED
    assert res_mc.optimality_qualification == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
    assert res_mc.is_approved_for_execution is False
    assert res_mc.verification_report is not None and res_mc.verification_report.verified is True
    assert res_mc.shared_decision_values["allocations"][("K1", "KM1")] == pytest.approx(37.5)
    assert res_mc.shared_decision_values["allocations"][("K1", "KM2")] == pytest.approx(62.5)
    assert res_mc.recomputed_worst_case == pytest.approx(1250.0)
    assert res_mc.recomputed_max_regret == pytest.approx(250.0)

    # Verify exact per-scenario reference optima: 1000, 1160, 1100
    ref_map = {r.scenario_id: r.reference_optimal_value for r in res_mc.reference_optima}
    assert ref_map["SCN-NOMINAL"] == pytest.approx(1000.0)
    assert ref_map["SCN-TIGHT-KM1"] == pytest.approx(1160.0)
    assert ref_map["SCN-COST-SHIFT"] == pytest.approx(1100.0)

    # 3. Minimax Regret:
    #    Exact analytical optimum: KM1=50.0, KM2=50.0 -> worst-case 1300 CUR, max regret 200 CUR
    res_mr = execute_robust_optimization(
        reg,
        scenarios,
        obj,
        RobustMode.MINIMAX_REGRET,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_mr.status == CampaignStatus.COMPLETE
    assert res_mr.publication_status == ResultPublicationStatus.PUBLISHED
    assert res_mr.optimality_qualification == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
    assert res_mr.verification_report is not None and res_mr.verification_report.verified is True
    assert res_mr.shared_decision_values["allocations"][("K1", "KM1")] == pytest.approx(50.0)
    assert res_mr.shared_decision_values["allocations"][("K1", "KM2")] == pytest.approx(50.0)
    assert res_mr.recomputed_worst_case == pytest.approx(1300.0)
    assert res_mr.recomputed_max_regret == pytest.approx(200.0)


def test_native_highs_food_fb_or01_robust_minimax_cost_and_regret() -> None:
    """Food FB-OR01 3-scenario (c1 in {1.5, 2.0, 4.5}): minimax cost 190, minimax regret <= 22.5."""
    reg = build_default_six_formulation_registry()
    base = OptimizationInstance(
        instance_id="FB-ROB-BASE",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_LP_1E7_TOL,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility")
        ),
        parameters={
            "demands": {"D1": 40.0, "D2": 40.0},
            "lots_available": {"L1": 25.0, "L2": 80.0, "L3": 25.0},
            "eligible_arcs": {("D1", "L1"), ("D1", "L2"), ("D2", "L2"), ("D2", "L3")},
            "unit_costs": {
                ("D1", "L1"): 1.5,
                ("D1", "L2"): 3.0,
                ("D2", "L2"): 3.0,
                ("D2", "L3"): 1.0,
            },
        },
        provenance=(),
    )
    d1 = ScenarioDefinition(
        scenario_id="C1-1.5", parent_instance_digest=base.instance_digest, parameter_deltas={}
    )
    d2 = ScenarioDefinition(
        scenario_id="C1-2.0",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={"unit_costs": {("D1", "L1"): 2.0}},
    )
    d3 = ScenarioDefinition(
        scenario_id="C1-4.5",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={"unit_costs": {("D1", "L1"): 4.5}},
    )
    scns = [derive_scenario_instance(base, d) for d in (d1, d2, d3)]
    sdefs = {"C1-1.5": d1, "C1-2.0": d2, "C1-4.5": d3}
    obj = ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR")

    r_cost = execute_robust_optimization(
        reg, scns, obj, RobustMode.MINIMAX_COST, parent_instance=base, scenario_definitions=sdefs
    )
    assert r_cost.status == CampaignStatus.COMPLETE
    assert r_cost.recomputed_worst_case == pytest.approx(190.0)

    r_reg = execute_robust_optimization(
        reg, scns, obj, RobustMode.MINIMAX_REGRET, parent_instance=base, scenario_definitions=sdefs
    )
    assert r_reg.status == CampaignStatus.COMPLETE
    ref_map = {r.scenario_id: r.reference_optimal_value for r in r_reg.reference_optima}
    assert ref_map["C1-1.5"] == pytest.approx(152.5)
    assert ref_map["C1-2.0"] == pytest.approx(165.0)
    assert ref_map["C1-4.5"] == pytest.approx(190.0)
    # Continuous optimum (x1=12.5) achieves 18.75 <= 22.5 (discrete 5-kg grid optimum)!
    assert r_reg.recomputed_max_regret == pytest.approx(18.75)


# ===========================================================================
# 5. Adversarial Regressions (Fault Doubles, Invalid Refs, Budget & Contracts)
# ===========================================================================


def test_adversarial_lexicographic_incumbent_only_epsilon_cap_and_pareto_claims() -> None:
    """Feasible-incumbent stage never claims lex optimality; bad caps & global claims rejected."""
    reg = build_default_six_formulation_registry()
    fb = _food_mo_and_robust_base()

    # 1. Stage 1 returns TIMEOUT_WITH_CANDIDATE (feasible incumbent only, NOT proven optimal)
    #    Variables order: alloc (4) + act (4) = 8 vars
    #    arcs sorted: (D1,L1), (D1,L2), (D2,L2), (D2,L3)
    inc_adapter = _ControlledFaultLinearAdapter(
        RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="simulated-double",
            native_status=NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
            raw_status_code=1,
            raw_message="simulated timeout with incumbent",
            raw_x=(0.0, 40.0, 40.0, 0.0, 0.0, 1.0, 1.0, 0.0),
            native_objective=240.0,
            is_simulated_fault=True,
        )
    )
    lex_inc = execute_lexicographic_optimization(
        reg,
        fb,
        (
            ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR", priority_rank=1),
            ObjectiveSpecification(
                objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count", priority_rank=2
            ),
        ),
        stage_adapters={0: inc_adapter},
    )
    assert lex_inc.status == CampaignStatus.COMPLETE
    assert lex_inc.lexicographic_optimality_proven is False
    assert lex_inc.optimality_qualification == OptimalityQualification.FEASIBLE_INCUMBENT_ONLY
    assert any("PREDECESSOR_STAGE_NOT_PROVEN_OPTIMAL" in lim for lim in lex_inc.limitations)

    # Independent MO verifier rejects forging claimed_lexicographic_optimal=True on that chain!
    forged_rep = verify_multi_objective_result(
        reg,
        fb,
        objective_specs=lex_inc.ordered_objectives,
        evaluated_records=(),
        claimed_frontier=(),
        candidates_by_label={},
        subproblems=lex_inc.subproblems,
        claimed_lexicographic_optimal=True,
    )
    assert forged_rep.verified is False
    assert forged_rep.optimality_claims_consistent is False

    # 2. Epsilon cap violation caught by independent verifier (fault double returns 4 arcs > cap 2)
    bad_cap_adapter = _ControlledFaultLinearAdapter(
        RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="simulated-double",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="simulated cap violation",
            raw_x=(25.0, 15.0, 15.0, 25.0, 1.0, 1.0, 1.0, 1.0),
            native_objective=140.0,
            native_bound=140.0,
            mip_rel_gap=0.0,
            is_simulated_fault=True,
        )
    )
    eps_bad = execute_epsilon_constraint_optimization(
        reg,
        fb,
        primary_objective=ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
        constrained_objectives=(
            ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),
        ),
        epsilon_grid=[{"OBJ-FOOD-ACTIVE-ARCS": 2}],
        sample_adapters={0: bad_cap_adapter},
    )
    assert eps_bad.status == CampaignStatus.FAILED
    assert eps_bad.publication_status == ResultPublicationStatus.WITHHELD
    assert eps_bad.subproblems[0].receipt.disposition.value == "candidate_rejected_by_verifier"
    assert any("OBJECTIVE_CAP_VIOLATION" in e for e in eps_bad.subproblems[0].errors)

    # 3. Contract & verifier reject claiming global Pareto completeness or operational approval
    with pytest.raises(ValidationError):
        EpsilonConstraintResult(
            instance_digest=fb.instance_digest,
            primary_objective=ObjectiveSpecification(
                objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"
            ),
            constrained_objectives=(
                ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),
            ),
            status=CampaignStatus.COMPLETE,
            publication_status=ResultPublicationStatus.WITHHELD,
            is_globally_pareto_complete=True,
        )
    with pytest.raises(ValidationError):
        LexicographicOptimizationResult(
            instance_digest=fb.instance_digest,
            ordered_objectives=(
                ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
                ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),
            ),
            status=CampaignStatus.COMPLETE,
            publication_status=ResultPublicationStatus.WITHHELD,
            is_approved_for_execution=True,
        )


def test_adversarial_robust_invalid_refs_wrong_regret_units_scheduling_and_budget() -> None:
    """Adversarial robust checks: bad refs, wrong regret, bad units, scheduling & budget."""
    reg = build_default_six_formulation_registry()
    base, scenarios, sdefs = _textile_robust_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # 1. Invalid scenario reference optimum (claimed optimum 1500 > feasible 1250 -> regret < 0)
    bad_ref_ver = verify_robust_candidate(
        reg,
        scenarios,
        {"allocations": {("K1", "KM1"): 37.5, ("K1", "KM2"): 62.5}},
        obj,
        RobustMode.MINIMAX_REGRET,
        reference_optima={"SCN-NOMINAL": 1500.0, "SCN-TIGHT-KM1": 1160.0, "SCN-COST-SHIFT": 1100.0},
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert bad_ref_ver.verified is False
    assert bad_ref_ver.reference_optima_valid is False
    assert any("INVALID_SCENARIO_REFERENCE_OPTIMUM:SCN-NOMINAL" in e for e in bad_ref_ver.errors)

    # 2. Wrong regret claim rejected by independent robust verifier
    bad_reg_claim = verify_robust_candidate(
        reg,
        scenarios,
        {"allocations": {("K1", "KM1"): 50.0, ("K1", "KM2"): 50.0}},
        obj,
        RobustMode.MINIMAX_REGRET,
        reference_optima={"SCN-NOMINAL": 1000.0, "SCN-TIGHT-KM1": 1160.0, "SCN-COST-SHIFT": 1100.0},
        claimed_max_regret=50.0,  # actual max regret is 200.0!
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert bad_reg_claim.verified is False
    assert bad_reg_claim.native_metric_claim_valid is False
    assert any("CLAIMED_MAX_REGRET_MISMATCH" in e for e in bad_reg_claim.errors)

    # 3. Unproven scenario reference optimum (timeout incumbent) blocks MINIMAX_REGRET
    unproven_ref_adapter = _ControlledFaultLinearAdapter(
        RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="simulated-double",
            native_status=NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
            raw_status_code=1,
            raw_message="timeout incumbent on ref",
            raw_x=(50.0, 50.0),
            native_objective=1200.0,
            is_simulated_fault=True,
        )
    )
    res_unproven = execute_robust_optimization(
        reg,
        scenarios,
        obj,
        RobustMode.MINIMAX_REGRET,
        parent_instance=base,
        scenario_definitions=sdefs,
        reference_adapters={"SCN-NOMINAL": unproven_ref_adapter},
    )
    assert res_unproven.status == CampaignStatus.FAILED
    assert res_unproven.publication_status == ResultPublicationStatus.WITHHELD
    assert any("REFERENCE_OPTIMUM_NOT_PROVEN_OPTIMAL" in e for e in res_unproven.errors)

    # 4. Incompatible scenario units (kg vs m) rejected BEFORE solve
    bad_unit_inst = base.model_copy(
        update={
            "instance_id": "TX-ROB-METERS",
            "unit_declarations": {"quantity": "m", "time": "h", "cost": "CUR"},
        }
    )
    compat_u, _ = validate_scenario_compatibility(reg, [base, bad_unit_inst], obj)
    assert compat_u.compatible is False
    assert any("SCENARIO_UNIT_DECLARATION_MISMATCH" in e for e in compat_u.errors)

    # 5. Unsupported robust scheduling fails closed with UNSUPPORTED_CAPABILITY
    sched_s1 = _textile_p02_2job_tradeoff_instance()
    sched_s2 = sched_s1.model_copy(
        update={
            "instance_id": "TX-MO-P02-2J-S2",
            "parameters": {**sched_s1.parameters, "due_ticks": {"J1": 4, "J2": 8}},
        }
    )
    rob_sched = execute_robust_optimization(
        reg,
        [sched_s1, sched_s2],
        ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks"),
        RobustMode.MINIMAX_COST,
    )
    assert rob_sched.status == CampaignStatus.UNSUPPORTED_CAPABILITY
    assert rob_sched.publication_status == ResultPublicationStatus.WITHHELD
    assert any("ROBUST_SCHEDULING_UNSUPPORTED" in e for e in rob_sched.errors)

    # 6. Campaign resource-budget exhaustion preserves partial results cleanly
    budget_tight = CampaignResourceBudget(max_subproblems=2, total_campaign_time_limit_s=10.0)
    res_budget = execute_robust_optimization(
        reg,
        scenarios,
        obj,
        RobustMode.MINIMAX_REGRET,  # needs 3 ref solves + 1 epigraph = 4 > 2!
        budget=budget_tight,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_budget.status == CampaignStatus.PARTIAL_BUDGET_EXHAUSTED
    assert res_budget.publication_status == ResultPublicationStatus.WITHHELD
    assert res_budget.budget_used_subproblems == 2
    assert len(res_budget.reference_optima) == 2

    # Multi-objective epsilon-constraint budget exhaustion also preserves partial results
    fb = _food_mo_and_robust_base()
    eps_budget = execute_epsilon_constraint_optimization(
        reg,
        fb,
        primary_objective=ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
        constrained_objectives=(
            ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),
        ),
        epsilon_grid=[
            {"OBJ-FOOD-ACTIVE-ARCS": 2},
            {"OBJ-FOOD-ACTIVE-ARCS": 3},
            {"OBJ-FOOD-ACTIVE-ARCS": 4},
        ],
        budget=CampaignResourceBudget(max_subproblems=1, max_epsilon_samples=5),
    )
    assert eps_budget.status == CampaignStatus.PARTIAL_BUDGET_EXHAUSTED
    assert eps_budget.budget_used_subproblems == 1
    assert len(eps_budget.subproblems) == 1
    assert len(eps_budget.non_dominated_frontier) == 1
