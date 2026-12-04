"""Permanent OR-WP05-B tests: F01 physical units, CP-SAT scheduling & adversarial checks."""

from __future__ import annotations

import itertools
from decimal import Decimal
from typing import Any

import pytest

from taqamind.optimization import (
    CandidateSolution,
    ConstraintConfiguration,
    ExecutionDisposition,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    OptionalSolverUnavailableError,
    RawNativeOutcome,
    ResultPublicationStatus,
    SolverConfigurationDescriptor,
    VerificationDisposition,
    build_default_six_formulation_registry,
    compile_scheduling_cpsat_model,
    execute_optimization_request,
    is_cpsat_available,
    normalize_iron_tonnes_to_kg_instance,
    verify_scheduling_candidate,
)

requires_cpsat = pytest.mark.skipif(
    not is_cpsat_available(), reason="Optional ortools CP-SAT not installed in this environment."
)


def _req(
    inst: OptimizationInstance,
    oid: str,
    unit: str,
    *,
    solver_family: str = "OR_Tools_CP_SAT",
    sense: str = "minimize",
    time_limit_s: float = 10.0,
) -> OptimizationExecutionRequest:
    return OptimizationExecutionRequest(
        app_job_id=f"JOB-{inst.instance_id}",
        instance_digest=inst.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id=oid, unit=unit, sense=sense),
        solver_config=SolverConfigurationDescriptor(
            solver_family=solver_family,
            requested_time_limit_s=time_limit_s,
            requested_mip_rel_gap=0.0,
            requested_threads=1,
            requested_seed=42,
        ),
        factory_id="FAC-01",
        requested_by="or_wp05b_suite",
    )


class _ControlledCpSatDouble:
    """Deterministic test double for simulated CP-SAT faults and status paths."""

    def __init__(
        self,
        outcome: RawNativeOutcome | None = None,
        *,
        exc: Exception | None = None,
    ) -> None:
        self.calls = 0
        self._outcome = outcome
        self._exc = exc

    @property
    def solver_family(self) -> str:
        return "OR_Tools_CP_SAT"

    @property
    def solver_version(self) -> str:
        return "simulated-cpsat-double-1.0"

    def solve(self, compiled: Any, config: SolverConfigurationDescriptor) -> RawNativeOutcome:
        self.calls += 1
        if self._exc is not None:
            raise self._exc
        if self._outcome is None:
            raise AssertionError("Adapter should not have been invoked.")
        return self._outcome


# ===========================================================================
# 1. OR-WP05-F01: Physical Unit Integrity & Traceable Conversion Regressions
# ===========================================================================


def test_f01_iron_contradictory_tonne_rejected_and_explicit_conversion_exact() -> None:
    """Iron OR01.B1 rejects 't' vs 'kg' mismatch; explicit conversion yields 30000 kg & 2200 CUR."""
    reg = build_default_six_formulation_registry()
    tonne_inst = OptimizationInstance(
        instance_id="F01-IRON-TONNES",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={
            "quantity": "t",
            "cost": "CUR",
            "unit_rate": "CUR/t",
            "shortage_penalty_rate": "CUR/t",
        },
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

    # Contradictory tonne instance MUST be rejected before execution
    bad_rec, _, _ = execute_optimization_request(
        reg,
        _req(tonne_inst, "OBJ-IRON-SHORTAGE", "kg", solver_family="SciPy_HiGHS"),
        tonne_inst,
    )
    assert bad_rec.disposition == ExecutionDisposition.INVALID_REQUEST
    assert bad_rec.publication_status == ResultPublicationStatus.WITHHELD
    assert any(
        "INCOMPATIBLE_QUANTITY_UNIT:OR01.B1:expected=kg:got='t'" in e for e in bad_rec.errors
    )

    # Explicit, complete, traceable conversion: 100 t -> 100000 kg; 70 t -> 70000 kg; rates / 1000
    kg_inst = normalize_iron_tonnes_to_kg_instance(tonne_inst)
    assert kg_inst.unit_declarations["quantity"] == "kg"
    assert kg_inst.unit_declarations["unit_rate"] == "CUR/kg"
    assert kg_inst.unit_declarations["normalized_from_quantity"] == "t"
    assert len(kg_inst.provenance) == 1

    rec_short, _, _ = execute_optimization_request(
        reg, _req(kg_inst, "OBJ-IRON-SHORTAGE", "kg", solver_family="SciPy_HiGHS"), kg_inst
    )
    assert rec_short.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_short.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_short.recomputed_objective == Decimal("30000")

    rec_cost, _, _ = execute_optimization_request(
        reg, _req(kg_inst, "OBJ-IRON-TRANSFER-COST", "CUR", solver_family="SciPy_HiGHS"), kg_inst
    )
    assert rec_cost.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_cost.publication_status == ResultPublicationStatus.PUBLISHED
    # 70000 kg * 0.01 CUR/kg + 30000 kg * 0.05 CUR/kg = 700 + 1500 = 2200 CUR
    assert rec_cost.recomputed_objective == Decimal("2200")


def test_f01_textile_dimensional_consistency_length_and_mass() -> None:
    """Textile rejects kg/length_m mismatch and bad rates; accepts valid length and mass."""
    reg = build_default_six_formulation_registry()
    base_params: dict[str, Any] = {
        "orders_demand": {"K1": Decimal("100")},
        "machines_capacity_h": {"KM1": Decimal("120")},
        "proc_h_per_unit": {("K1", "KM1"): Decimal("1")},
        "var_cost_per_unit": {("K1", "KM1"): Decimal("10")},
        "eligible_arcs": {("K1", "KM1")},
        "beam_size_per_arc": {("K1", "KM1"): Decimal("25")},
        "max_beams_per_arc": {("K1", "KM1"): 4},
        "order_unit_class": {"K1": "length_m"},
        "machine_unit_class": {"KM1": "length_m"},
    }

    # 1. Contradictory kg vs length_m rejected
    bad_class = OptimizationInstance(
        instance_id="F01-TX-BAD-KG-LEN",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=(
                "demand",
                "capacity",
                "compatibility",
                "warp_beams",
                "length_mass_non_pooling",
            )
        ),
        parameters=base_params,
        provenance=(),
    )
    r_bad, _, _ = execute_optimization_request(
        reg, _req(bad_class, "OBJ-P01-COST", "CUR", solver_family="SciPy_HiGHS"), bad_class
    )
    assert r_bad.disposition == ExecutionDisposition.INVALID_REQUEST
    assert any("QUANTITY_UNIT_CLASS_MISMATCH" in e for e in r_bad.errors)

    # 2. Contradictory financial rate (CUR/kg with quantity=m) rejected
    bad_rate = OptimizationInstance(
        instance_id="F01-TX-BAD-RATE",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={
            "quantity": "m",
            "time": "h",
            "cost": "CUR",
            "unit_rate": "CUR/kg",
            "proc_rate": "h/m",
        },
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "length_mass_non_pooling")
        ),
        parameters=base_params,
        provenance=(),
    )
    r_rate, _, _ = execute_optimization_request(
        reg, _req(bad_rate, "OBJ-P01-COST", "CUR", solver_family="SciPy_HiGHS"), bad_rate
    )
    assert r_rate.disposition == ExecutionDisposition.INVALID_REQUEST
    assert any("DIMENSIONAL_COEFFICIENT_MISMATCH" in e for e in r_rate.errors)

    # 3. Valid length-based weaving allocation with compatible dimensional rates
    good_len = OptimizationInstance(
        instance_id="F01-TX-GOOD-LEN",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={
            "quantity": "m",
            "time": "h",
            "cost": "CUR",
            "unit_rate": "CUR/m",
            "proc_rate": "h/m",
            "beam_unit": "m/beam",
        },
        constraint_config=ConstraintConfiguration(
            enabled_constraints=(
                "demand",
                "capacity",
                "compatibility",
                "warp_beams",
                "length_mass_non_pooling",
            )
        ),
        parameters=base_params,
        provenance=(),
    )
    r_len, _, _ = execute_optimization_request(
        reg, _req(good_len, "OBJ-P01-COST", "CUR", solver_family="SciPy_HiGHS"), good_len
    )
    assert r_len.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert r_len.publication_status == ResultPublicationStatus.PUBLISHED
    assert r_len.recomputed_objective == Decimal("1000")

    # 4. Valid mass-based knitting allocation
    good_mass = OptimizationInstance(
        instance_id="F01-TX-GOOD-MASS",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={
            "quantity": "kg",
            "time": "h",
            "cost": "CUR",
            "unit_rate": "CUR/kg",
            "proc_rate": "h/kg",
        },
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "length_mass_non_pooling")
        ),
        parameters={
            "orders_demand": {"K1": Decimal("50")},
            "machines_capacity_h": {"KM1": Decimal("60")},
            "proc_h_per_unit": {("K1", "KM1"): Decimal("1")},
            "var_cost_per_unit": {("K1", "KM1"): Decimal("12")},
            "eligible_arcs": {("K1", "KM1")},
            "order_unit_class": {"K1": "mass_kg"},
            "machine_unit_class": {"KM1": "mass_kg"},
        },
        provenance=(),
    )
    r_mass, _, _ = execute_optimization_request(
        reg, _req(good_mass, "OBJ-P01-COST", "CUR", solver_family="SciPy_HiGHS"), good_mass
    )
    assert r_mass.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert r_mass.publication_status == ResultPublicationStatus.PUBLISHED
    assert r_mass.recomputed_objective == Decimal("600")


# ===========================================================================
# 2. Native CP-SAT Scheduling: Iron OR02.B1, Food FB-OR02, Textile TX-OR-P02
# ===========================================================================


@requires_cpsat
def test_cpsat_single_machine_sequence_setup_matches_exhaustive_oracle() -> None:
    """Single-machine 3-job sequence setup CP-SAT optimum matches brute-force permutation oracle."""
    reg = build_default_six_formulation_registry()
    jobs = ("J1", "J2", "J3")
    proc = {("J1", "M1"): 3, ("J2", "M1"): 4, ("J3", "M1"): 2}
    due = {"J1": 10, "J2": 9, "J3": 8}
    init_s = {("J1", "M1"): 2, ("J2", "M1"): 1, ("J3", "M1"): 3}
    seq_s = {
        ("J1", "J2", "M1"): 4,
        ("J1", "J3", "M1"): 1,
        ("J2", "J1", "M1"): 1,
        ("J2", "J3", "M1"): 2,
        ("J3", "J1", "M1"): 1,
        ("J3", "J2", "M1"): 1,
    }

    # Independent exhaustive enumeration over all 6 permutations
    best_tard = 10**9
    best_setup = 10**9
    for perm in itertools.permutations(jobs):
        t = 0
        tot_tard = 0
        tot_stp = 0
        for idx, j in enumerate(perm):
            stp = init_s[(j, "M1")] if idx == 0 else seq_s[(perm[idx - 1], j, "M1")]
            tot_stp += stp
            t = t + stp + proc[(j, "M1")]
            tot_tard += max(0, t - due[j])
        best_tard = min(best_tard, tot_tard)
        best_setup = min(best_setup, tot_stp)

    inst = OptimizationInstance(
        instance_id="WP05B-ORACLE-SEQ",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
        ),
        parameters={
            "jobs": jobs,
            "machines": ("M1",),
            "eligible_machines": {j: ("M1",) for j in jobs},
            "proc_ticks": proc,
            "release_ticks": {j: 0 for j in jobs},
            "due_ticks": due,
            "initial_setup_ticks": init_s,
            "seq_setup_ticks": seq_s,
            "horizon_ticks": 40,
        },
        provenance=(),
    )

    rec_t, _, rep_t = execute_optimization_request(
        reg, _req(inst, "OBJ-IRON-TARDINESS", "ticks"), inst
    )
    assert rec_t.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_t.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_t.solver_claimed_optimal is True
    assert rec_t.recomputed_objective == best_tard
    assert rep_t is not None and rep_t.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE

    rec_s, _, _ = execute_optimization_request(reg, _req(inst, "OBJ-IRON-SETUP", "ticks"), inst)
    assert rec_s.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_s.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_s.recomputed_objective == best_setup


@requires_cpsat
def test_cpsat_iron_or02_b1_multiline_outage_prohibited_frozen_and_deadlines() -> None:
    """Iron OR02.B1 multi-line rolling lots with outages, freeze, prohibited & deadline."""
    reg = build_default_six_formulation_registry()
    inst = OptimizationInstance(
        instance_id="WP05B-IRON-OR02-B1",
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
                "setup",
                "hard_deadlines",
                "outage_windows",
                "prohibited_transitions",
                "frozen_commitments",
            )
        ),
        parameters={
            "jobs": ("R1", "R2", "R3"),
            "machines": ("LINE1", "LINE2"),
            "eligible_machines": {
                "R1": ("LINE1", "LINE2"),
                "R2": ("LINE1", "LINE2"),
                "R3": ("LINE2",),
            },
            "proc_ticks": {
                ("R1", "LINE1"): 4,
                ("R1", "LINE2"): 5,
                ("R2", "LINE1"): 3,
                ("R2", "LINE2"): 4,
                ("R3", "LINE2"): 3,
            },
            "release_ticks": {"R1": 0, "R2": 1, "R3": 0},
            "due_ticks": {"R1": 6, "R2": 10, "R3": 12},
            "hard_deadlines": {"R1": 6, "R2": 14, "R3": 15},
            "initial_setup_ticks": {
                ("R1", "LINE1"): 1,
                ("R2", "LINE1"): 1,
                ("R1", "LINE2"): 1,
                ("R2", "LINE2"): 1,
                ("R3", "LINE2"): 1,
            },
            "seq_setup_ticks": {
                ("R1", "R2", "LINE1"): 2,
                ("R2", "R3", "LINE2"): 2,
                ("R3", "R2", "LINE2"): 1,
            },
            "outage_windows": {"LINE1": ((6, 9),), "LINE2": ()},
            "prohibited_transitions": (("R1", "R2", "LINE1"),),
            "frozen_commitments": {"R1": ("LINE1", 1)},
            "horizon_ticks": 20,
        },
        provenance=(),
    )

    rec, cand, rep = execute_optimization_request(
        reg, _req(inst, "OBJ-IRON-TARDINESS", "ticks"), inst
    )
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.solver_claimed_optimal is True
    assert rec.applied_solver_capability == "OR_Tools_CP_SAT"
    assert rec.timing is not None and rec.timing.num_intervals > 0
    assert cand is not None and rep is not None
    # R1 frozen at (LINE1, 1); R1->R2 prohibited on LINE1 so R2 must run on LINE2!
    assert cand.variable_values["assignments"]["R1"] == "LINE1"
    assert cand.variable_values["start_ticks"]["R1"] == 1
    assert cand.variable_values["assignments"]["R2"] == "LINE2"


@requires_cpsat
def test_cpsat_food_fb_or02_research_tradeoff_and_shared_cip_serialization() -> None:
    """Food FB-OR02 verifies research B1/B2 trade-off and shared CIP serialization."""
    reg = build_default_six_formulation_registry()

    # 1. Accepted Food research trade-off fixture (02_OR02_Mathematical_Specification.md)
    fb_trade = OptimizationInstance(
        instance_id="WP05B-FB-TRADE",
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
    # Minimize tardiness -> Plan B: B2 on M1 [0,4), B1 on M2 [0,10) -> Tard=0
    rec_tard, _, _ = execute_optimization_request(
        reg, _req(fb_trade, "OBJ-FOOD-TARDINESS", "ticks"), fb_trade
    )
    assert rec_tard.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_tard.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_tard.recomputed_objective == 0

    # Minimize makespan -> Plan A: B1 on M1 [0,4), B2 on M1 [4,8) -> Makespan=8
    rec_ms, _, _ = execute_optimization_request(
        reg, _req(fb_trade, "OBJ-FOOD-MAKESPAN", "ticks"), fb_trade
    )
    assert rec_ms.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_ms.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_ms.recomputed_objective == 8

    # 2. Shared CIP capacity = 1 across 2 parallel lines forces serialized cleaning intervals
    #    while STILL allowing parallel processing intervals!
    fb_cip = OptimizationInstance(
        instance_id="WP05B-FB-SHARED-CIP",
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
                "setup",
                "shared_cip_capacity",
            )
        ),
        parameters={
            "batches": ("B1", "B2"),
            "lines": ("L1", "L2"),
            "eligible_lines": {"B1": ("L1",), "B2": ("L2",)},
            "proc_ticks": {("B1", "L1"): 5, ("B2", "L2"): 5},
            "release_ticks": {"B1": 0, "B2": 0},
            "due_ticks": {"B1": 20, "B2": 20},
            "initial_setup_ticks": {("B1", "L1"): 4, ("B2", "L2"): 4},
            "shared_cip_capacity": 1,
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    # Without CIP serialization makespan would be 4+5=9; WITH shared_cip_capacity=1:
    # Line A CIP [0,4)->proc [4,9); Line B CIP [4,8)->proc [8,13) => Makespan=13.
    rec_cip, cand_cip, _ = execute_optimization_request(
        reg, _req(fb_cip, "OBJ-FOOD-MAKESPAN", "ticks"), fb_cip
    )
    assert rec_cip.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_cip.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_cip.recomputed_objective == 13
    assert cand_cip is not None
    # Verify OBJ-FOOD-SETUP recomputation (4 + 4 = 8)
    rec_fsetup, _, _ = execute_optimization_request(
        reg, _req(fb_cip, "OBJ-FOOD-SETUP", "ticks"), fb_cip
    )
    assert rec_fsetup.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_fsetup.recomputed_objective == 8

    # Confirm independent verifier catches concurrent CIP overlap (if a naive compiler forgot CIP)
    bad_cip_cand = CandidateSolution(
        candidate_id="CAND-NAIVE-CIP",
        instance_digest=fb_cip.instance_digest,
        formulation_id="FB-OR02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"B1": "L1", "B2": "L2"},
            "start_ticks": {"B1": 4, "B2": 4},
            "end_ticks": {"B1": 9, "B2": 9},
            "setup_start_ticks": {"B1": 0, "B2": 0},
        },
    )
    bad_rep = verify_scheduling_candidate(reg, fb_cip, bad_cip_cand)
    assert bad_rep.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("SHARED_CIP_CAPACITY_VIOLATION" in e for e in bad_rep.errors)


@requires_cpsat
def test_cpsat_textile_tx_p02_release_mode_precedence_and_outage_setup_disjoint() -> None:
    """Textile TX-OR-P02 verifies TX-OR-D-R02 release/precedence and setup-vs-outage."""
    reg = build_default_six_formulation_registry()

    # 1. TX-OR-D-R02 Case A: SETUP_AND_PROCESSING (release=5, init_setup=3, proc=2, due=7 -> tard=3)
    tx_a = OptimizationInstance(
        instance_id="WP05B-TX-R02-A",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup"),
            release_applies_to="SETUP_AND_PROCESSING",
        ),
        parameters={
            "jobs": ("J",),
            "machines": ("M",),
            "eligible_machines": {"J": ("M",)},
            "proc_ticks": {("J", "M"): 2},
            "release_ticks": {"J": 5},
            "due_ticks": {"J": 7},
            "initial_setup_ticks": {("J", "M"): 3},
            "horizon_ticks": 15,
        },
        provenance=(),
    )
    rec_a, cand_a, _ = execute_optimization_request(reg, _req(tx_a, "OBJ-P02-TARD", "ticks"), tx_a)
    assert rec_a.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_a.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_a.recomputed_objective == 3
    assert cand_a is not None and cand_a.variable_values["start_ticks"]["J"] == 8

    # 2. Multi-machine Textile TX-OR-P02 with precedence, seq_setup & outage blocking setup
    tx_multi = OptimizationInstance(
        instance_id="WP05B-TX-MULTI",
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
                "precedence",
                "outage_windows",
            ),
            release_applies_to="PROCESSING_ONLY",
        ),
        parameters={
            "jobs": ("A", "B"),
            "machines": ("L1", "L2"),
            "eligible_machines": {"A": ("L1",), "B": ("L1", "L2")},
            "proc_ticks": {("A", "L1"): 3, ("B", "L1"): 3, ("B", "L2"): 3},
            "release_ticks": {"A": 0, "B": 0},
            "due_ticks": {"A": 10, "B": 10},
            "initial_setup_ticks": {("A", "L1"): 0, ("B", "L1"): 0, ("B", "L2"): 2},
            "seq_setup_ticks": {("A", "B", "L1"): 4},
            "precedence_arcs": (("A", "B"),),
            "outage_windows": {"L1": ((3, 5),), "L2": ((0, 2),)},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    # On L2: outage [0,2), so init_setup [2,4) then B runs [4,7) (respects A ends at 3!) -> ms=7
    # On L1: outage [3,5), so seq_setup [5,9) then B runs [9,12) -> ms=12
    rec_m, cand_m, _ = execute_optimization_request(
        reg, _req(tx_multi, "OBJ-P02-MAKESPAN", "ticks"), tx_multi
    )
    assert rec_m.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec_m.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec_m.recomputed_objective == 7
    assert cand_m is not None and cand_m.variable_values["assignments"]["B"] == "L2"


# ===========================================================================
# 3. Adversarial, Infeasibility, Routing, Missing-Dep & Fault-Injection Tests
# ===========================================================================


@requires_cpsat
def test_cpsat_adversarial_infeasibility_outage_deadline_cycle_and_prohibited() -> None:
    """CP-SAT proves NATIVE_INFEASIBLE on impossible deadline, outage, cycle & prohibited trans."""
    reg = build_default_six_formulation_registry()

    # 1. Impossible hard deadline
    inst_dl = OptimizationInstance(
        instance_id="WP05B-INFEAS-DL",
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
            "jobs": ("J1",),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",)},
            "proc_ticks": {("J1", "M1"): 6},
            "release_ticks": {"J1": 2},
            "due_ticks": {"J1": 5},
            "hard_deadlines": {"J1": 7},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    r_dl, _, _ = execute_optimization_request(
        reg, _req(inst_dl, "OBJ-IRON-TARDINESS", "ticks"), inst_dl
    )
    assert r_dl.disposition == ExecutionDisposition.NATIVE_INFEASIBLE
    assert r_dl.publication_status == ResultPublicationStatus.WITHHELD

    # 2. Precedence cycle (A->B and B->A)
    inst_cyc = OptimizationInstance(
        instance_id="WP05B-INFEAS-CYCLE",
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
                "precedence",
            )
        ),
        parameters={
            "jobs": ("A", "B"),
            "machines": ("M1",),
            "eligible_machines": {"A": ("M1",), "B": ("M1",)},
            "proc_ticks": {("A", "M1"): 2, ("B", "M1"): 2},
            "release_ticks": {"A": 0, "B": 0},
            "due_ticks": {"A": 10, "B": 10},
            "initial_setup_ticks": {("A", "M1"): 0, ("B", "M1"): 0},
            "precedence_arcs": (("A", "B"), ("B", "A")),
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    r_cyc, _, _ = execute_optimization_request(
        reg, _req(inst_cyc, "OBJ-P02-MAKESPAN", "ticks"), inst_cyc
    )
    assert r_cyc.disposition == ExecutionDisposition.NATIVE_INFEASIBLE

    # 3. Both transition directions prohibited on single machine -> infeasible
    inst_proh = OptimizationInstance(
        instance_id="WP05B-INFEAS-PROH",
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
                "prohibited_transitions",
            )
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",), "J2": ("M1",)},
            "proc_ticks": {("J1", "M1"): 2, ("J2", "M1"): 2},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 10, "J2": 10},
            "prohibited_transitions": (("J1", "J2", "M1"), ("J2", "J1", "M1")),
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    r_proh, _, _ = execute_optimization_request(
        reg, _req(inst_proh, "OBJ-IRON-TARDINESS", "ticks"), inst_proh
    )
    assert r_proh.disposition == ExecutionDisposition.NATIVE_INFEASIBLE

    # 4. Outage leaves no feasible slot inside horizon
    inst_out = OptimizationInstance(
        instance_id="WP05B-INFEAS-OUTAGE",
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
                "outage_windows",
            )
        ),
        parameters={
            "jobs": ("J1",),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",)},
            "proc_ticks": {("J1", "M1"): 6},
            "release_ticks": {"J1": 0},
            "due_ticks": {"J1": 10},
            "outage_windows": {"M1": ((4, 8),)},
            "horizon_ticks": 10,
        },
        provenance=(),
    )
    r_out, _, _ = execute_optimization_request(
        reg, _req(inst_out, "OBJ-IRON-TARDINESS", "ticks"), inst_out
    )
    assert r_out.disposition == ExecutionDisposition.NATIVE_INFEASIBLE


def test_cpsat_routing_overflow_missing_dep_feasible_unknown_and_fault_doubles() -> None:
    """Tests in ALL envs (with/without ortools): routing, bounds, missing dep & faults."""
    reg = build_default_six_formulation_registry()

    # 1. CP-SAT rejected on continuous allocation BEFORE native invocation
    alloc_inst = OptimizationInstance(
        instance_id="WP05B-ALLOC-VS-CPSAT",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility")
        ),
        parameters={
            "orders_demand": {"K1": Decimal("10")},
            "machines_capacity_h": {"KM1": Decimal("20")},
            "proc_h_per_unit": {("K1", "KM1"): Decimal("1")},
            "var_cost_per_unit": {("K1", "KM1"): Decimal("5")},
            "eligible_arcs": {("K1", "KM1")},
        },
        provenance=(),
    )
    spy = _ControlledCpSatDouble()
    r_mis, _, _ = execute_optimization_request(
        reg,
        _req(alloc_inst, "OBJ-P01-COST", "CUR", solver_family="OR_Tools_CP_SAT"),
        alloc_inst,
        adapter=spy,
    )
    assert spy.calls == 0
    assert r_mis.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert r_mis.publication_status == ResultPublicationStatus.WITHHELD
    assert any("CP_SAT_NOT_AUTHORIZED_FOR_ALLOCATION" in e for e in r_mis.errors)

    # 2. Integer tick overflow rejected by CP-SAT compiler
    sched_overflow = OptimizationInstance(
        instance_id="WP05B-OVERFLOW",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon")
        ),
        parameters={
            "jobs": ("J1",),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",)},
            "proc_ticks": {("J1", "M1"): 2},
            "release_ticks": {"J1": 0},
            "due_ticks": {"J1": 10},
            "horizon_ticks": 10**10,
        },
        provenance=(),
    )
    r_ovf, _, _ = execute_optimization_request(
        reg, _req(sched_overflow, "OBJ-IRON-TARDINESS", "ticks"), sched_overflow, adapter=spy
    )
    assert spy.calls == 0
    assert r_ovf.disposition == ExecutionDisposition.INVALID_REQUEST

    # Base valid scheduling instance for deterministic double tests
    sched_ref = OptimizationInstance(
        instance_id="WP05B-SCHED-DOUBLE",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon")
        ),
        parameters={
            "jobs": ("J1",),
            "machines": ("M1", "M2"),
            "eligible_machines": {"J1": ("M1",)},
            "proc_ticks": {("J1", "M1"): 5, ("J1", "M2"): 5},
            "release_ticks": {"J1": 0},
            "due_ticks": {"J1": 3},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    c1 = compile_scheduling_cpsat_model(
        reg, sched_ref, ObjectiveSpecification(objective_id="OBJ-IRON-TARDINESS", unit="ticks")
    )
    c2 = compile_scheduling_cpsat_model(
        reg, sched_ref, ObjectiveSpecification(objective_id="OBJ-IRON-TARDINESS", unit="ticks")
    )
    assert c1.compiled_model_digest == c2.compiled_model_digest

    # 3. Missing optional dependency fails closed cleanly
    unavail = _ControlledCpSatDouble(
        exc=OptionalSolverUnavailableError(
            "OPTIONAL_SOLVER_UNAVAILABLE:ortools_cpsat_not_installed"
        )
    )
    r_unavail, _, _ = execute_optimization_request(
        reg, _req(sched_ref, "OBJ-IRON-TARDINESS", "ticks"), sched_ref, adapter=unavail
    )
    assert r_unavail.disposition == ExecutionDisposition.UNSUPPORTED_CAPABILITY
    assert r_unavail.publication_status == ResultPublicationStatus.WITHHELD
    assert r_unavail.applied_solver_capability == "NONE_OPTIONAL_DEPENDENCY_MISSING"

    # 4. Native FEASIBLE without optimality proof -> PUBLISHED with solver_claimed_optimal=False!
    feas_outcome = RawNativeOutcome(
        solver_name="OR_Tools_CP_SAT",
        solver_version="simulated-1.0",
        native_status=NativeTerminationStatus.NATIVE_FEASIBLE,
        raw_status_code=2,
        raw_message="CP_SAT_FEASIBLE",
        raw_solution_payload={
            "assignments": {"J1": "M1"},
            "start_ticks": {"J1": 0},
            "end_ticks": {"J1": 5},
            "setup_start_ticks": {"J1": 0},
            "predecessors": {"J1": None},
        },
        native_objective=2.0,
        native_bound=0.0,
        mip_rel_gap=1.0,
        is_simulated_fault=True,
    )
    r_feas, _, _ = execute_optimization_request(
        reg,
        _req(sched_ref, "OBJ-IRON-TARDINESS", "ticks"),
        sched_ref,
        adapter=_ControlledCpSatDouble(feas_outcome),
    )
    assert r_feas.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert r_feas.publication_status == ResultPublicationStatus.PUBLISHED
    assert r_feas.native_status == NativeTerminationStatus.NATIVE_FEASIBLE
    assert r_feas.solver_claimed_optimal is False
    assert r_feas.is_independently_verified_feasible is True

    # 5. Native UNKNOWN (TIMEOUT_WITHOUT_CANDIDATE) never equated with INFEASIBLE
    unk_outcome = RawNativeOutcome(
        solver_name="OR_Tools_CP_SAT",
        solver_version="simulated-1.0",
        native_status=NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE,
        raw_status_code=0,
        raw_message="CP_SAT_UNKNOWN",
        is_simulated_fault=True,
    )
    r_unk, _, _ = execute_optimization_request(
        reg,
        _req(sched_ref, "OBJ-IRON-TARDINESS", "ticks"),
        sched_ref,
        adapter=_ControlledCpSatDouble(unk_outcome),
    )
    assert r_unk.disposition == ExecutionDisposition.LIMIT_REACHED_WITHOUT_INCUMBENT
    assert r_unk.disposition != ExecutionDisposition.NATIVE_INFEASIBLE

    # 6. Native objective claim mismatch on feasible CP-SAT schedule -> WITHHELD
    bad_obj_outcome = RawNativeOutcome(
        solver_name="OR_Tools_CP_SAT",
        solver_version="simulated-1.0",
        native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
        raw_status_code=4,
        raw_message="CP_SAT_OPTIMAL",
        raw_solution_payload={
            "assignments": {"J1": "M1"},
            "start_ticks": {"J1": 0},
            "end_ticks": {"J1": 5},
            "setup_start_ticks": {"J1": 0},
            "predecessors": {"J1": None},
        },
        native_objective=0.0,  # True tardiness is 2!
        native_bound=0.0,
        mip_rel_gap=0.0,
        is_simulated_fault=True,
    )
    r_bobj, _, _ = execute_optimization_request(
        reg,
        _req(sched_ref, "OBJ-IRON-TARDINESS", "ticks"),
        sched_ref,
        adapter=_ControlledCpSatDouble(bad_obj_outcome),
    )
    assert r_bobj.disposition == ExecutionDisposition.NATIVE_OBJECTIVE_CLAIM_MISMATCH
    assert r_bobj.publication_status == ResultPublicationStatus.WITHHELD
    assert r_bobj.is_independently_verified_feasible is True
    assert r_bobj.solver_claimed_optimal is False
    assert r_bobj.recomputed_objective == 2

    # 7. Faulty compiler returning ineligible assignment -> caught by independent verifier!
    bad_assign_outcome = RawNativeOutcome(
        solver_name="OR_Tools_CP_SAT",
        solver_version="simulated-1.0",
        native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
        raw_status_code=4,
        raw_message="CP_SAT_OPTIMAL",
        raw_solution_payload={
            "assignments": {"J1": "M2"},  # M2 is INELIGIBLE for J1!
            "start_ticks": {"J1": 0},
            "end_ticks": {"J1": 5},
            "setup_start_ticks": {"J1": 0},
            "predecessors": {"J1": None},
        },
        native_objective=2.0,
        native_bound=2.0,
        mip_rel_gap=0.0,
        is_simulated_fault=True,
    )
    r_bad_a, _, _ = execute_optimization_request(
        reg,
        _req(sched_ref, "OBJ-IRON-TARDINESS", "ticks"),
        sched_ref,
        adapter=_ControlledCpSatDouble(bad_assign_outcome),
    )
    assert r_bad_a.disposition == ExecutionDisposition.CANDIDATE_REJECTED_BY_VERIFIER
    assert r_bad_a.publication_status == ResultPublicationStatus.WITHHELD
    assert any("INELIGIBLE_ASSIGNMENT" in e for e in r_bad_a.errors)
