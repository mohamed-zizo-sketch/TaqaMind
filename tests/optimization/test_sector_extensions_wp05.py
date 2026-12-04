"""Permanent regression tests for OR-WP05 entry gate (F04/F05) and sector extensions."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from taqamind.optimization import (
    CandidateSolution,
    CompiledLinearModel,
    ConstraintConfiguration,
    ExecutionDisposition,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RawNativeOutcome,
    ResultPublicationStatus,
    SolverConfigurationDescriptor,
    VerificationDisposition,
    build_default_six_formulation_registry,
    execute_optimization_request,
    verify_allocation_candidate,
)


def _make_request(
    inst: OptimizationInstance,
    obj_id: str,
    unit: str = "CUR",
    *,
    solver_family: str = "SciPy_HiGHS",
    sense: str = "minimize",
) -> OptimizationExecutionRequest:
    return OptimizationExecutionRequest(
        app_job_id=f"JOB-{inst.instance_id}",
        instance_digest=inst.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id=obj_id, unit=unit, sense=sense),
        solver_config=SolverConfigurationDescriptor(
            solver_family=solver_family,
            requested_time_limit_s=10.0,
            requested_mip_rel_gap=1e-6,
        ),
        factory_id="FAC-01",
        requested_by="planner_or_wp05",
    )


class _GuardedSpyAdapter:
    """Native adapter test double that tracks invocation count and returns a preset outcome."""

    def __init__(self, outcome: RawNativeOutcome | None = None) -> None:
        self.call_count = 0
        self._outcome = outcome

    @property
    def solver_family(self) -> str:
        return "Guarded_Spy_Adapter"

    @property
    def solver_version(self) -> str:
        return "test-double-1.0"

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        self.call_count += 1
        if self._outcome is not None:
            return self._outcome
        raise AssertionError("Native solver should not have been invoked.")


def _tx_p01_instance(
    constraints: tuple[str, ...] = ("demand", "capacity", "compatibility"),
    extra_params: dict[str, Any] | None = None,
    instance_id: str = "ORWP05-TX-P01",
    quantity_unit: str = "kg",
) -> OptimizationInstance:
    params: dict[str, Any] = {
        "orders_demand": {"K1": Decimal("100")},
        "machines_capacity_h": {"KM1": Decimal("60"), "KM2": Decimal("60")},
        "proc_h_per_unit": {("K1", "KM1"): Decimal("1"), ("K1", "KM2"): Decimal("1")},
        "var_cost_per_unit": {("K1", "KM1"): Decimal("10"), ("K1", "KM2"): Decimal("14")},
        "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
    }
    if extra_params:
        params.update(extra_params)
    return OptimizationInstance(
        instance_id=instance_id,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": quantity_unit, "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(enabled_constraints=constraints),
        parameters=params,
        provenance=(),
    )


# ---------------------------------------------------------------------------
# Mandatory Entry Gate: OR-WP04-F04 (Explicit Solver Capability Mismatch)
# ---------------------------------------------------------------------------


def test_f04_highs_lp_rejects_milp_before_native_invocation() -> None:
    """Exact F04 reproduction: HiGHS_LP requested for integer_lots MILP must fail closed."""
    reg = build_default_six_formulation_registry()
    inst = _tx_p01_instance(constraints=("demand", "capacity", "compatibility", "integer_lots"))
    req = _make_request(inst, "OBJ-P01-COST", "CUR", solver_family="HiGHS_LP")
    spy = _GuardedSpyAdapter()
    rec, cand, rep = execute_optimization_request(reg, req, inst, adapter=spy)

    assert spy.call_count == 0
    assert cand is None
    assert rep is None
    assert rec.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert rec.publication_status == ResultPublicationStatus.WITHHELD
    assert rec.is_independently_verified_feasible is False
    assert rec.solver_claimed_optimal is False
    assert rec.requested_solver_family == "HiGHS_LP"
    assert rec.applied_solver_capability == "NONE_REJECTED_BEFORE_SOLVE"
    assert any("SOLVER_CAPABILITY_MISMATCH:HiGHS_LP_CANNOT_SOLVE_MILP" in e for e in rec.errors)


def test_f04_highs_milp_rejects_pure_lp_and_auto_family_records_capability() -> None:
    """HiGHS_MILP rejects pure LP; SciPy_HiGHS auto-selects and records applied capability."""
    reg = build_default_six_formulation_registry()
    lp_inst = _tx_p01_instance()
    spy = _GuardedSpyAdapter()
    bad_rec, _, _ = execute_optimization_request(
        reg,
        _make_request(lp_inst, "OBJ-P01-COST", "CUR", solver_family="HiGHS_MILP"),
        lp_inst,
        adapter=spy,
    )
    assert spy.call_count == 0
    assert bad_rec.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert bad_rec.publication_status == ResultPublicationStatus.WITHHELD

    good_rec, _, _ = execute_optimization_request(
        reg, _make_request(lp_inst, "OBJ-P01-COST", "CUR", solver_family="SciPy_HiGHS"), lp_inst
    )
    assert good_rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert good_rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert good_rec.requested_solver_family == "SciPy_HiGHS"
    assert good_rec.applied_solver_capability == "SciPy_HiGHS_LP"


# ---------------------------------------------------------------------------
# Mandatory Entry Gate: OR-WP04-F05 (Negative MIP Gap & Contradictory Bound)
# ---------------------------------------------------------------------------


def test_f05_negative_mip_gap_and_contradictory_bound_withheld() -> None:
    """Exact F05 reproduction: native_obj=1160, native_bound=0, mip_rel_gap=-1 must WITHHOLD."""
    reg = build_default_six_formulation_registry()
    inst = _tx_p01_instance(constraints=("demand", "capacity", "compatibility", "integer_lots"))
    req = _make_request(inst, "OBJ-P01-COST", "CUR", solver_family="HiGHS_MILP")
    fault_outcome = RawNativeOutcome(
        solver_name="Simulated_Fault_Double",
        solver_version="1",
        native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
        raw_status_code=0,
        raw_message="contradictory bound and negative gap",
        raw_x=(60.0, 40.0),
        native_objective=1160.0,
        native_bound=0.0,
        mip_rel_gap=-1.0,
        is_simulated_fault=True,
    )
    rec, _, _ = execute_optimization_request(
        reg, req, inst, adapter=_GuardedSpyAdapter(fault_outcome)
    )

    assert rec.disposition == ExecutionDisposition.NATIVE_OBJECTIVE_CLAIM_MISMATCH
    assert rec.publication_status == ResultPublicationStatus.WITHHELD
    assert rec.is_independently_verified_feasible is True
    assert rec.solver_claimed_optimal is False
    assert rec.recomputed_objective == Decimal("1160")
    assert any("INVALID_NEGATIVE_OR_NONFINITE_MIP_GAP" in e for e in rec.errors)


def test_f05_contradictory_bound_without_gap_field_still_withheld() -> None:
    """Even when mip_rel_gap is None, a MILP NATIVE_OPTIMAL with huge bound gap is WITHHELD."""
    reg = build_default_six_formulation_registry()
    inst = _tx_p01_instance(constraints=("demand", "capacity", "compatibility", "integer_lots"))
    req = _make_request(inst, "OBJ-P01-COST", "CUR", solver_family="HiGHS_MILP")
    fault_outcome = RawNativeOutcome(
        solver_name="Simulated_Fault_Double",
        solver_version="1",
        native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
        raw_status_code=0,
        raw_message="bound gap without mip_rel_gap",
        raw_x=(60.0, 40.0),
        native_objective=1160.0,
        native_bound=0.0,
        mip_rel_gap=None,
        is_simulated_fault=True,
    )
    rec, _, _ = execute_optimization_request(
        reg, req, inst, adapter=_GuardedSpyAdapter(fault_outcome)
    )
    assert rec.disposition == ExecutionDisposition.NATIVE_OBJECTIVE_CLAIM_MISMATCH
    assert rec.publication_status == ResultPublicationStatus.WITHHELD
    assert rec.solver_claimed_optimal is False


# ---------------------------------------------------------------------------
# Iron OR01.B1 Extensions: weighted_blending & authorized_shortage
# ---------------------------------------------------------------------------


def test_iron_or01_weighted_blending_native_solve_and_infeasible_rejection() -> None:
    """Iron OR01.B1 weighted_blending solves exact sulfur blend and rejects impossible bounds."""
    reg = build_default_six_formulation_registry()
    inst = OptimizationInstance(
        instance_id="ORWP05-IRON-BLEND",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "weighted_blending")
        ),
        parameters={
            "orders_demand": {"O1": Decimal("100")},
            "lots_supply": {"L1": Decimal("100"), "L2": Decimal("100")},
            "unit_costs": {("O1", "L1"): Decimal("10"), ("O1", "L2"): Decimal("5")},
            "eligible_arcs": {("O1", "L1"), ("O1", "L2")},
            "lot_composition": {("L1", "S"): Decimal("0.01"), ("L2", "S"): Decimal("0.05")},
            "order_quality_bounds": {("O1", "S"): (Decimal("0.00"), Decimal("0.02"))},
        },
        provenance=(),
    )
    rec, _, _ = execute_optimization_request(
        reg, _make_request(inst, "OBJ-IRON-TRANSFER-COST", "CUR"), inst
    )
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.is_independently_verified_feasible is True
    assert rec.solver_claimed_optimal is True
    # 75*0.01 + 25*0.05 = 2.00 = 100*0.02 -> cost = 75*10 + 25*5 = 875
    assert rec.recomputed_objective == Decimal("875")

    # Verify independent verifier rejects an unblended (pure L2) candidate
    bad_cand = CandidateSolution(
        candidate_id="CAND-IRON-BAD-BLEND",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        instance_digest=inst.instance_digest,
        variable_values={"allocations": {("O1", "L1"): Decimal("0"), ("O1", "L2"): Decimal("100")}},
    )
    rep = verify_allocation_candidate(reg, inst, bad_cand)
    assert rep.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("WEIGHTED_BLENDING_VIOLATION" in e for e in rep.errors)

    # Infeasible sulfur cap (max 0.005 when min lot sulfur is 0.01)
    infeas_inst = OptimizationInstance(
        instance_id="ORWP05-IRON-BLEND-INFEAS",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "weighted_blending")
        ),
        parameters={
            **inst.parameters,
            "order_quality_bounds": {("O1", "S"): (Decimal("0.00"), Decimal("0.005"))},
        },
        provenance=(),
    )
    infeas_rec, _, _ = execute_optimization_request(
        reg, _make_request(infeas_inst, "OBJ-IRON-TRANSFER-COST", "CUR"), infeas_inst
    )
    assert infeas_rec.disposition == ExecutionDisposition.NATIVE_INFEASIBLE
    assert infeas_rec.publication_status == ResultPublicationStatus.WITHHELD


def test_iron_or01_authorized_shortage_cost_and_shortage_objectives() -> None:
    """Iron OR01.B1 authorized_shortage supports cost+penalty and OBJ-IRON-SHORTAGE."""
    reg = build_default_six_formulation_registry()
    inst = OptimizationInstance(
        instance_id="ORWP05-IRON-SHORT",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "authorized_shortage")
        ),
        parameters={
            "orders_demand": {"O1": Decimal("100")},
            "lots_supply": {"L1": Decimal("70")},
            "unit_costs": {("O1", "L1"): Decimal("10")},
            "eligible_arcs": {("O1", "L1")},
            "shortage_penalty": {"O1": Decimal("50")},
            "max_shortage": {"O1": Decimal("40")},
        },
        provenance=(),
    )
    rec_cost, _, _ = execute_optimization_request(
        reg, _make_request(inst, "OBJ-IRON-TRANSFER-COST", "CUR"), inst
    )
    assert rec_cost.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_cost.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_cost.recomputed_objective == Decimal("2200")  # 70*10 + 30*50

    rec_short, _, _ = execute_optimization_request(
        reg, _make_request(inst, "OBJ-IRON-SHORTAGE", "kg"), inst
    )
    assert rec_short.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_short.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_short.recomputed_objective == Decimal("30")

    # Negative: candidate exceeding max_shortage rejected by verifier
    bad_cand = CandidateSolution(
        candidate_id="CAND-IRON-BAD-SHORT",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        instance_digest=inst.instance_digest,
        variable_values={
            "allocations": {("O1", "L1"): Decimal("50")},
            "shortages": {"O1": Decimal("50")},
        },
    )
    rep = verify_allocation_candidate(reg, inst, bad_cand)
    assert rep.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("AUTHORIZED_SHORTAGE_EXCEEDED" in e for e in rep.errors)


# ---------------------------------------------------------------------------
# Food FB-OR01 Extension: fefo_hard_exhaustion
# ---------------------------------------------------------------------------


def test_food_fb_or01_fefo_hard_exhaustion_enforces_expiry_order() -> None:
    """Food FB-OR01 fefo_hard_exhaustion forces earlier-expiring lot exhaustion first."""
    reg = build_default_six_formulation_registry()
    inst = OptimizationInstance(
        instance_id="ORWP05-FOOD-FEFO",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "fefo_hard_exhaustion")
        ),
        parameters={
            "demands": {"F1": Decimal("60")},
            "lots_available": {"L_EARLY": Decimal("40"), "L_LATE": Decimal("100")},
            "unit_costs": {("F1", "L_EARLY"): Decimal("20"), ("F1", "L_LATE"): Decimal("5")},
            "eligible_arcs": {("F1", "L_EARLY"), ("F1", "L_LATE")},
            "lot_expiry_rank": {"L_EARLY": 1, "L_LATE": 2},
        },
        provenance=(),
    )
    rec, _, _ = execute_optimization_request(
        reg, _make_request(inst, "OBJ-FOOD-ALLOC-COST", "CUR"), inst
    )
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.solver_claimed_optimal is True
    # Must exhaust L_EARLY=40 (cost 800) before taking L_LATE=20 (cost 100) -> 900
    assert rec.recomputed_objective == Decimal("900")
    assert rec.applied_solver_capability == "SciPy_HiGHS_MILP"

    # Negative: candidate skipping L_EARLY rejected by verifier
    bad_cand = CandidateSolution(
        candidate_id="CAND-FOOD-BAD-FEFO",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        instance_digest=inst.instance_digest,
        variable_values={
            "allocations": {("F1", "L_EARLY"): Decimal("0"), ("F1", "L_LATE"): Decimal("60")},
            "activations": {("F1", "L_EARLY"): 0, ("F1", "L_LATE"): 1},
        },
    )
    rep = verify_allocation_candidate(reg, inst, bad_cand)
    assert rep.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("FEFO_VIOLATION" in e for e in rep.errors)


# ---------------------------------------------------------------------------
# Textile TX-OR-P01 Extensions: warp_beams & length_mass_non_pooling
# ---------------------------------------------------------------------------


def test_textile_tx_p01_warp_beams_and_non_pooling() -> None:
    """Textile TX-OR-P01 enforces exact integer warp beams and rejects length/mass pooling."""
    reg = build_default_six_formulation_registry()
    inst = _tx_p01_instance(
        constraints=(
            "demand",
            "capacity",
            "compatibility",
            "warp_beams",
            "length_mass_non_pooling",
        ),
        extra_params={
            "machines_capacity_h": {"KM1": Decimal("120"), "KM2": Decimal("120")},
            "beam_size_per_arc": {("K1", "KM1"): Decimal("25"), ("K1", "KM2"): Decimal("50")},
            "max_beams_per_arc": {("K1", "KM1"): 4, ("K1", "KM2"): 2},
            "order_unit_class": {"K1": "length_m"},
            "machine_unit_class": {"KM1": "length_m", "KM2": "length_m"},
        },
        instance_id="ORWP05-TX-BEAMS",
        quantity_unit="m",
    )
    rec, _, _ = execute_optimization_request(reg, _make_request(inst, "OBJ-P01-COST", "CUR"), inst)
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.recomputed_objective == Decimal("1000")  # 4 beams * 25 = 100 on KM1 @ 10
    assert rec.applied_solver_capability == "SciPy_HiGHS_MILP"

    # Negative warp beam mismatch rejected by verifier
    bad_cand = CandidateSolution(
        candidate_id="CAND-TX-BAD-BEAMS",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        instance_digest=inst.instance_digest,
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
            "beams": {("K1", "KM1"): 2, ("K1", "KM2"): 1},
        },
    )
    rep = verify_allocation_candidate(reg, inst, bad_cand)
    assert rep.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("WARP_BEAMS_VIOLATION" in e for e in rep.errors)

    # Negative length_mass_non_pooling rejected at admission/execution
    pooled_inst = _tx_p01_instance(
        constraints=("demand", "capacity", "compatibility", "length_mass_non_pooling"),
        extra_params={
            "order_unit_class": {"K1": "length_m"},
            "machine_unit_class": {"KM1": "length_m", "KM2": "mass_kg"},
        },
        instance_id="ORWP05-TX-POOLED",
    )
    pooled_rec, _, _ = execute_optimization_request(
        reg, _make_request(pooled_inst, "OBJ-P01-COST", "CUR"), pooled_inst
    )
    assert pooled_rec.disposition == ExecutionDisposition.INVALID_REQUEST
    assert pooled_rec.publication_status == ResultPublicationStatus.WITHHELD


# ---------------------------------------------------------------------------
# Scheduling CP-SAT Blocker Fail-Closed Confirmation
# ---------------------------------------------------------------------------


def test_scheduling_cpsat_extensions_fail_closed_on_highs() -> None:
    """Food shared_cip_capacity and Textile outage_windows fail closed until CP-SAT."""
    reg = build_default_six_formulation_registry()
    fb_sched = OptimizationInstance(
        instance_id="ORWP05-FB-CIP",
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
            )
        ),
        parameters={
            "batches": ["B1"],
            "lines": ["L1"],
            "eligible_lines": {"B1": ["L1"]},
            "proc_ticks": {("B1", "L1"): 20},
            "release_ticks": {"B1": 0},
            "due_ticks": {"B1": 100},
            "horizon_ticks": 100,
        },
        provenance=(),
    )
    rec_fb, _, _ = execute_optimization_request(
        reg, _make_request(fb_sched, "OBJ-FOOD-MAKESPAN", "ticks"), fb_sched
    )
    assert rec_fb.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert rec_fb.publication_status == ResultPublicationStatus.WITHHELD

    tx_sched = OptimizationInstance(
        instance_id="ORWP05-TX-OUTAGE",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=(
                "nonpreemptive",
                "eligibility",
                "release",
                "horizon",
                "setup",
                "outage_windows",
            )
        ),
        parameters={
            "jobs": ["J1"],
            "machines": ["M1"],
            "eligible_machines": {"J1": ["M1"]},
            "proc_ticks": {("J1", "M1"): 20},
            "release_ticks": {"J1": 0},
            "due_ticks": {"J1": 100},
            "initial_setup_ticks": {("J1", "M1"): 0},
            "horizon_ticks": 100,
            "outage_windows": {"M1": [(10, 15)]},
        },
        provenance=(),
    )
    rec_tx, _, _ = execute_optimization_request(
        reg, _make_request(tx_sched, "OBJ-P02-MAKESPAN", "ticks"), tx_sched
    )
    assert rec_tx.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert rec_tx.publication_status == ResultPublicationStatus.WITHHELD
