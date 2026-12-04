"""Permanent native SciPy/HiGHS reference & controlled fault-injection tests (OR-WP04).

Clearly distinguishes real native HiGHS executions from controlled test-double
fault-injection tests (marked is_simulated_fault=True).
"""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.optimization import (
    CandidateExtractionStatus,
    CompiledLinearModel,
    ConstraintConfiguration,
    ExecutionDisposition,
    IndependentVerificationStatus,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionReceipt,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RawNativeOutcome,
    ResultPublicationStatus,
    SolverConfigurationDescriptor,
    VerificationDisposition,
    build_default_six_formulation_registry,
    compile_allocation_instance,
    execute_optimization_request,
)


class _FaultAdapter:
    """Controlled deterministic test double for adversarial native fault paths."""

    def __init__(self, outcome: RawNativeOutcome) -> None:
        self._outcome = outcome

    @property
    def solver_family(self) -> str:
        return "Simulated_Fault_Double"

    @property
    def solver_version(self) -> str:
        return "test-double-1.0"

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        return self._outcome


def _make_request(
    inst: OptimizationInstance, obj_id: str, unit: str = "CUR", sense: str = "minimize"
) -> OptimizationExecutionRequest:
    return OptimizationExecutionRequest(
        app_job_id=f"JOB-{inst.instance_id}",
        instance_digest=inst.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id=obj_id, unit=unit, sense=sense),
        solver_config=SolverConfigurationDescriptor(
            solver_family="SciPy_HiGHS", requested_time_limit_s=5.0, requested_mip_rel_gap=0.0
        ),
        factory_id="FAC-01",
        requested_by="planner_or_wp04",
    )


def _tx_p01_instance(
    constraints: tuple[str, ...] = ("demand", "capacity", "compatibility"),
    extra: dict | None = None,
) -> OptimizationInstance:
    params = {
        "orders_demand": {"K1": Decimal("100")},
        "machines_capacity_h": {"KM1": Decimal("60"), "KM2": Decimal("100")},
        "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
        "proc_h_per_unit": {("K1", "KM1"): Decimal("1"), ("K1", "KM2"): Decimal("1")},
        "var_cost_per_unit": {("K1", "KM1"): Decimal("10"), ("K1", "KM2"): Decimal("14")},
    }
    if extra:
        params.update(extra)
    return OptimizationInstance(
        instance_id="ORWP04-TX-P01",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(enabled_constraints=constraints),
        parameters=params,
        provenance=(),
    )


def test_native_highs_continuous_lp_integer_milp_and_fixed_charge() -> None:
    """Real native SciPy/HiGHS executions verified directly by allocation verifier."""
    reg = build_default_six_formulation_registry()

    # 1. Continuous allocation LP (60*10 + 40*14 = 1160 CUR)
    p01_lp = _tx_p01_instance()
    req_lp = _make_request(p01_lp, "OBJ-P01-COST", "CUR")
    c1 = compile_allocation_instance(reg, p01_lp, req_lp.objective_spec)
    c2 = compile_allocation_instance(reg, p01_lp, req_lp.objective_spec)
    assert c1.compiled_model_digest == c2.compiled_model_digest and not c1.requires_milp

    rec, cand, rep = execute_optimization_request(reg, req_lp, p01_lp)
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.recomputed_objective == Decimal("1160")
    assert rec.solver_claimed_optimal and rec.is_independently_verified_feasible
    assert not rec.is_approved_for_execution
    assert cand is not None and rep is not None
    assert rep.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE

    # 2. Integer allocation MILP
    p01_int = _tx_p01_instance(constraints=("demand", "capacity", "compatibility", "integer_lots"))
    rec_i, _, _ = execute_optimization_request(
        reg, _make_request(p01_int, "OBJ-P01-COST", "CUR"), p01_int
    )
    assert rec_i.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_i.recomputed_objective == Decimal("1160")

    # 3. Fixed-charge MILP (KM1 fixed=100, KM2 fixed=50 -> 1160 + 150 = 1310)
    p01_fc = _tx_p01_instance(
        constraints=("demand", "capacity", "compatibility", "fixed_charge"),
        extra={"fixed_cost": {("K1", "KM1"): Decimal("100"), ("K1", "KM2"): Decimal("50")}},
    )
    rec_fc, _, _ = execute_optimization_request(
        reg, _make_request(p01_fc, "OBJ-P01-COST", "CUR"), p01_fc
    )
    assert rec_fc.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_fc.recomputed_objective == Decimal("1310")

    # 4. Active-count objective (KM2 alone can fulfill 100 kg -> min active_y = 1)
    rec_act, _, _ = execute_optimization_request(
        reg, _make_request(p01_lp, "OBJ-P01-ACTIVE-Y", "count"), p01_lp
    )
    assert rec_act.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_act.recomputed_objective == 1


def test_native_highs_iron_food_infeasible_and_bounded_scheduling() -> None:
    """Real native HiGHS for Iron OR01, Food FB-OR01, Infeasible, and bounded Iron OR02."""
    reg = build_default_six_formulation_registry()

    # Iron OR01.B1 with qa_release (LOT_HOLD unreleased -> must use LOT_OK @ 5 CUR * 50 = 250)
    iron1 = OptimizationInstance(
        instance_id="ORWP04-IRON-1",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "qa_release")
        ),
        parameters={
            "orders_demand": {"O1": Decimal("50")},
            "lots_supply": {"LOT_OK": Decimal("60"), "LOT_HOLD": Decimal("50")},
            "eligible_arcs": {("O1", "LOT_OK"), ("O1", "LOT_HOLD")},
            "unit_costs": {("O1", "LOT_OK"): Decimal("5"), ("O1", "LOT_HOLD"): Decimal("1")},
            "unreleased_lots": frozenset({"LOT_HOLD"}),
        },
        provenance=(),
    )
    rec_i1, _, _ = execute_optimization_request(
        reg, _make_request(iron1, "OBJ-IRON-TRANSFER-COST", "CUR"), iron1
    )
    assert rec_i1.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_i1.recomputed_objective == Decimal("250")

    # Infeasible mandatory demand (total capacity 80 < demand 100)
    p01_inf = _tx_p01_instance(
        extra={"machines_capacity_h": {"KM1": Decimal("40"), "KM2": Decimal("40")}}
    )
    rec_inf, cand_inf, rep_inf = execute_optimization_request(
        reg, _make_request(p01_inf, "OBJ-P01-COST", "CUR"), p01_inf
    )
    assert rec_inf.disposition == ExecutionDisposition.NATIVE_INFEASIBLE
    assert rec_inf.publication_status == ResultPublicationStatus.WITHHELD
    assert cand_inf is None and rep_inf is None

    # Bounded single-machine Iron OR02.B1 scheduling MILP (J1 dur 4 due 5, J2 dur 3 due 9 -> tard=0)
    iron2 = OptimizationInstance(
        instance_id="ORWP04-IRON-2",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=(
                "nonpreemptive",
                "eligibility",
                "release",
                "horizon",
                "hard_deadlines",
            )
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("RM1",),
            "eligible_machines": {"J1": frozenset({"RM1"}), "J2": frozenset({"RM1"})},
            "proc_ticks": {("J1", "RM1"): 4, ("J2", "RM1"): 3},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 5, "J2": 9},
            "hard_deadlines": {"J1": 6, "J2": 10},
            "horizon_ticks": 12,
        },
        provenance=(),
    )
    rec_s, _, rep_s = execute_optimization_request(
        reg, _make_request(iron2, "OBJ-IRON-TARDINESS", "ticks"), iron2
    )
    assert rec_s.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_s.recomputed_objective == 0
    assert rep_s is not None and rep_s.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE

    # Food FB-OR02 multi-line shared CIP explicitly fails closed as UNSUPPORTED_CAPABILITY (CP-SAT)
    food2 = OptimizationInstance(
        instance_id="ORWP04-FOOD-2",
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
            "batches": ("B1",),
            "lines": ("L1", "L2"),
            "eligible_lines": {"B1": frozenset({"L1", "L2"})},
            "proc_ticks": {("B1", "L1"): 3, ("B1", "L2"): 3},
            "release_ticks": {"B1": 0},
            "due_ticks": {"B1": 6},
            "shared_cip_capacity": 1,
            "horizon_ticks": 10,
        },
        provenance=(),
    )
    rec_f2, _, _ = execute_optimization_request(
        reg, _make_request(food2, "OBJ-FOOD-MAKESPAN", "ticks"), food2
    )
    assert rec_f2.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert rec_f2.publication_status == ResultPublicationStatus.WITHHELD


def test_controlled_fault_injection_and_receipt_invariants() -> None:
    """Simulated adapter faults prove fail-closed extraction, verification & status semantics."""
    reg = build_default_six_formulation_registry()
    p01_int = _tx_p01_instance(constraints=("demand", "capacity", "compatibility", "integer_lots"))
    req = _make_request(p01_int, "OBJ-P01-COST", "CUR")

    # 1. Fractional integer candidate rejected at extraction (never silently rounded)
    fault_frac = _FaultAdapter(
        RawNativeOutcome(
            solver_name="Simulated_Fault_Double",
            solver_version="1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="simulated fractional",
            raw_x=(59.5, 40.5),
            native_objective=1162.0,
            is_simulated_fault=True,
        )
    )
    rec_frac, _, _ = execute_optimization_request(reg, req, p01_int, adapter=fault_frac)
    assert rec_frac.disposition == ExecutionDisposition.NUMERICAL_EXTRACTION_FAILURE
    assert rec_frac.publication_status == ResultPublicationStatus.WITHHELD

    # 2. Native solver claims OPTIMAL with infeasible vector -> caught by independent verifier
    fault_infeas = _FaultAdapter(
        RawNativeOutcome(
            solver_name="Simulated_Fault_Double",
            solver_version="1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="simulated bad incumbent",
            raw_x=(10.0, 10.0),  # total 20 != 100 demand
            native_objective=240.0,
            is_simulated_fault=True,
        )
    )
    rec_bad, _, rep_bad = execute_optimization_request(reg, req, p01_int, adapter=fault_infeas)
    assert rec_bad.disposition == ExecutionDisposition.CANDIDATE_REJECTED_BY_VERIFIER
    assert rec_bad.publication_status == ResultPublicationStatus.WITHHELD
    assert (
        rep_bad is not None
        and rep_bad.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # 3. Timeout without candidate -> LIMIT_REACHED_WITHOUT_INCUMBENT (never NATIVE_INFEASIBLE)
    fault_to = _FaultAdapter(
        RawNativeOutcome(
            solver_name="Simulated_Fault_Double",
            solver_version="1.0",
            native_status=NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE,
            raw_status_code=1,
            raw_message="simulated timeout",
            is_simulated_fault=True,
        )
    )
    rec_to, _, _ = execute_optimization_request(reg, req, p01_int, adapter=fault_to)
    assert rec_to.disposition == ExecutionDisposition.LIMIT_REACHED_WITHOUT_INCUMBENT
    assert rec_to.publication_status == ResultPublicationStatus.WITHHELD

    # 4. Timeout WITH feasible incumbent -> VERIFIED_FEASIBLE, solver_claimed_optimal=False
    fault_inc = _FaultAdapter(
        RawNativeOutcome(
            solver_name="Simulated_Fault_Double",
            solver_version="1.0",
            native_status=NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
            raw_status_code=1,
            raw_message="simulated timeout with incumbent",
            raw_x=(50.0, 50.0),
            native_objective=1200.0,
            is_simulated_fault=True,
        )
    )
    rec_inc, _, _ = execute_optimization_request(reg, req, p01_int, adapter=fault_inc)
    assert rec_inc.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_inc.is_independently_verified_feasible and not rec_inc.solver_claimed_optimal
    assert rec_inc.recomputed_objective == Decimal("1200")

    # 5. Receipt invariant prohibits forging PUBLISHED without independent verification
    with pytest.raises(ValidationError):
        OptimizationExecutionReceipt(
            request_id=uuid4(),
            instance_digest=p01_int.instance_digest,
            solver_family="SciPy_HiGHS",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            extraction_status=CandidateExtractionStatus.EXTRACTED,
            verification_status=IndependentVerificationStatus.CANDIDATE_REJECTED,
            publication_status=ResultPublicationStatus.PUBLISHED,
            disposition=ExecutionDisposition.CANDIDATE_REJECTED_BY_VERIFIER,
        )


# ---------------------------------------------------------------------------
# OR-WP04-F01 through F03 & Compiler Integrity Closure Regressions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_obj", "raw_bnd", "expected_err_substr"),
    [
        (1.0, None, "NATIVE_OBJECTIVE_CLAIM_MISMATCH"),
        (None, None, "MISSING_OR_NONFINITE_NATIVE_OBJECTIVE"),
        (1160.0, 2000.0, "CONTRADICTORY_LOWER_BOUND"),
    ],
)
def test_or_wp04_f01_native_objective_claim_integrity(
    raw_obj: float | None, raw_bnd: float | None, expected_err_substr: str
) -> None:
    """Exact central reproduction: feasible candidate with wrong/missing/bad-bound native obj."""
    reg = build_default_six_formulation_registry()
    p01 = _tx_p01_instance()
    req = _make_request(p01, "OBJ-P01-COST", "CUR")
    fault = _FaultAdapter(
        RawNativeOutcome(
            solver_name="Simulated_Fault_Double",
            solver_version="1",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="wrong objective",
            raw_x=(60.0, 40.0),
            native_objective=raw_obj,
            native_bound=raw_bnd,
            is_simulated_fault=True,
        )
    )
    rec, _, rep = execute_optimization_request(reg, req, p01, adapter=fault)
    assert rec.disposition == ExecutionDisposition.NATIVE_OBJECTIVE_CLAIM_MISMATCH
    assert rec.publication_status == ResultPublicationStatus.WITHHELD
    assert rec.is_independently_verified_feasible and not rec.solver_claimed_optimal
    assert rec.native_objective_claim_valid is False
    assert rec.recomputed_objective == Decimal("1160")
    assert rep is not None and rep.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    assert any(expected_err_substr in e for e in rec.errors)


def test_or_wp04_f01_native_highs_maximization_sign_normalization() -> None:
    """Real native HiGHS maximization normalizes negated native objective back to +1400."""
    reg = build_default_six_formulation_registry()
    p01 = _tx_p01_instance()
    req_max = _make_request(p01, "OBJ-P01-COST", "CUR", sense="maximize")
    rec, _, _ = execute_optimization_request(reg, req_max, p01)
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.recomputed_objective == Decimal("1400")
    assert rec.native_objective == pytest.approx(-1400.0)
    assert rec.normalized_native_objective == pytest.approx(1400.0)
    assert rec.native_objective_claim_valid is True


def test_or_wp04_f02_controlled_adapter_failure_containment() -> None:
    """Exact central reproduction: adapter RuntimeError contained into withheld receipt."""

    class _CrashingAdapter(_FaultAdapter):
        def solve(
            self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
        ) -> RawNativeOutcome:
            raise RuntimeError("adapter failure")

    reg = build_default_six_formulation_registry()
    p01 = _tx_p01_instance()
    req = _make_request(p01, "OBJ-P01-COST", "CUR")
    dummy_out = RawNativeOutcome(
        solver_name="x",
        solver_version="1",
        native_status=NativeTerminationStatus.EXECUTION_FAILURE,
        raw_status_code=-1,
        raw_message="unused",
    )
    rec, cand, rep = execute_optimization_request(
        reg, req, p01, adapter=_CrashingAdapter(dummy_out)
    )
    assert rec.disposition == ExecutionDisposition.SOLVER_EXECUTION_FAILURE
    assert rec.publication_status == ResultPublicationStatus.WITHHELD
    assert cand is None and rep is None
    assert any("adapter failure" in e for e in rec.errors)


def test_or_wp04_f03_request_and_solver_capability_authority() -> None:
    """Exact central reproduction: UNKNOWN solver family & NaN time limit bypass rejected."""
    reg = build_default_six_formulation_registry()
    p01 = _tx_p01_instance()
    req = _make_request(p01, "OBJ-P01-COST", "CUR")

    req_unknown = req.model_copy(
        update={"solver_config": req.solver_config.model_copy(update={"solver_family": "UNKNOWN"})}
    )
    rec_u, _, _ = execute_optimization_request(reg, req_unknown, p01)
    assert rec_u.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert rec_u.publication_status == ResultPublicationStatus.WITHHELD
    assert "UNSUPPORTED_SOLVER_FAMILY:UNKNOWN" in rec_u.errors

    req_nan = req.model_copy(
        update={
            "solver_config": req.solver_config.model_copy(
                update={"requested_time_limit_s": float("nan")}
            )
        }
    )
    rec_n, _, _ = execute_optimization_request(reg, req_nan, p01)
    assert rec_n.disposition == ExecutionDisposition.INVALID_REQUEST
    assert rec_n.publication_status == ResultPublicationStatus.WITHHELD


def test_or_wp04_colon_identifiers_scheduling_guards_and_food_native() -> None:
    """Structured variable IDs with colons, scheduling epigraph/setup guards, & Food HiGHS."""
    reg = build_default_six_formulation_registry()

    # 1. Colon-containing IDs ("ORDER:1", "M:1") solved natively via HiGHS without split collision
    p01_colon = OptimizationInstance(
        instance_id="ORWP04-COLON",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility")
        ),
        parameters={
            "orders_demand": {"ORDER:1": Decimal("50")},
            "machines_capacity_h": {"M:1": Decimal("60")},
            "eligible_arcs": {("ORDER:1", "M:1")},
            "proc_h_per_unit": {("ORDER:1", "M:1"): Decimal("1")},
            "var_cost_per_unit": {("ORDER:1", "M:1"): Decimal("8")},
        },
        provenance=(),
    )
    rec_c, cand_c, _ = execute_optimization_request(
        reg, _make_request(p01_colon, "OBJ-P01-COST", "CUR"), p01_colon
    )
    assert rec_c.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_c.recomputed_objective == Decimal("400")
    assert cand_c is not None and cand_c.variable_values["allocations"][
        ("ORDER:1", "M:1")
    ] == Decimal("50")

    # 2. Food FB-OR01 native HiGHS with quarantine_expiry + max_lots + secondary cap
    food1 = OptimizationInstance(
        instance_id="ORWP04-FOOD-1",
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=(
                "demand",
                "capacity",
                "compatibility",
                "quarantine_expiry",
                "max_lots",
            )
        ),
        parameters={
            "demands": {"B1": Decimal("40")},
            "lots_available": {"L1": Decimal("50"), "L2": Decimal("50")},
            "eligible_arcs": {("B1", "L1"), ("B1", "L2")},
            "unit_costs": {("B1", "L1"): Decimal("3"), ("B1", "L2"): Decimal("1")},
            "quarantined_lots": frozenset({"L2"}),
            "expired_lots": frozenset(),
            "max_lots_per_order": {"B1": 1},
        },
        provenance=(),
    )
    rec_f, _, _ = execute_optimization_request(
        reg,
        _make_request(food1, "OBJ-FOOD-ALLOC-COST", "CUR"),
        food1,
        objective_caps={"OBJ-FOOD-ACTIVE-ARCS": 1},
    )
    assert rec_f.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_f.recomputed_objective == Decimal("120")

    # 3. Scheduling maximize & multi-job non-zero init setup rejected
    iron2_base = OptimizationInstance(
        instance_id="ORWP04-SCHED-GUARD",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("RM1",),
            "eligible_machines": {"J1": frozenset({"RM1"}), "J2": frozenset({"RM1"})},
            "proc_ticks": {("J1", "RM1"): 4, ("J2", "RM1"): 3},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 5, "J2": 9},
            "initial_setup_ticks": {("J1", "RM1"): 2, ("J2", "RM1"): 1},
            "horizon_ticks": 15,
        },
        provenance=(),
    )
    rec_smax, _, _ = execute_optimization_request(
        reg, _make_request(iron2_base, "OBJ-IRON-TARDINESS", "ticks", sense="maximize"), iron2_base
    )
    assert rec_smax.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    rec_sset, _, _ = execute_optimization_request(
        reg, _make_request(iron2_base, "OBJ-IRON-TARDINESS", "ticks", sense="minimize"), iron2_base
    )
    assert rec_sset.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
