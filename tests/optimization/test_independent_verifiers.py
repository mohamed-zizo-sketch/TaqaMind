"""Permanent reference & adversarial tests for OR-WP03-B independent verifiers.

Covers all 6 accepted sector formulations (Iron OR01.B1 / OR02.B1, Food
FB-OR01 / FB-OR02, Textile TX-OR-P01 / TX-OR-P02) with positive feasible
reference cases and adversarial failure cases.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from taqamind.optimization import (
    CandidateSolution,
    ConstraintConfiguration,
    IndependentVerificationReport,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationInstance,
    ScenarioDefinition,
    VerificationDisposition,
    build_default_six_formulation_registry,
    derive_scenario_instance,
    verify_allocation_candidate,
    verify_scheduling_candidate,
)


def _textile_p01_ref(
    constraints: tuple[str, ...] = ("demand", "capacity", "compatibility"),
    extra_params: dict | None = None,
) -> OptimizationInstance:
    params = {
        "orders_demand": {"K1": Decimal("100")},
        "machines_capacity_h": {"KM1": Decimal("60"), "KM2": Decimal("100")},
        "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
        "proc_h_per_unit": {("K1", "KM1"): Decimal("1"), ("K1", "KM2"): Decimal("1")},
        "var_cost_per_unit": {("K1", "KM1"): Decimal("10"), ("K1", "KM2"): Decimal("14")},
    }
    if extra_params:
        params.update(extra_params)
    return OptimizationInstance(
        instance_id="TX-P01-VER-REF",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "kg", "time": "h", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(enabled_constraints=constraints),
        parameters=params,
        provenance=(),
    )


def _iron_or01_ref() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="IRON-OR01-REF",
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.IRON_KL_EXACT,
        unit_declarations={"quantity": "kg", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility", "qa_release")
        ),
        parameters={
            "orders_demand": {"ORD1": Decimal("50")},
            "lots_supply": {"LOT_OK": Decimal("60"), "LOT_HOLD": Decimal("40")},
            "eligible_arcs": {("ORD1", "LOT_OK"), ("ORD1", "LOT_HOLD")},
            "unit_costs": {("ORD1", "LOT_OK"): Decimal("5"), ("ORD1", "LOT_HOLD"): Decimal("2")},
            "unreleased_lots": frozenset({"LOT_HOLD"}),
        },
        provenance=(),
    )


def _food_or01_ref() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="FOOD-OR01-REF",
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
            "lots_available": {"L1": Decimal("40"), "L2": Decimal("40")},
            "eligible_arcs": {("B1", "L1"), ("B1", "L2")},
            "unit_costs": {("B1", "L1"): Decimal("3"), ("B1", "L2"): Decimal("4")},
            "quarantined_lots": frozenset({"L2"}),
            "expired_lots": frozenset(),
            "max_lots_per_order": {"B1": 1},
        },
        provenance=(),
    )


def _textile_p02_ref(
    constraints: tuple[str, ...] = (
        "nonpreemptive",
        "eligibility",
        "release",
        "horizon",
        "precedence",
        "setup",
    ),
    release_mode: str = "PROCESSING_ONLY",
    extra_params: dict | None = None,
) -> OptimizationInstance:
    params = {
        "jobs": ("J1", "J2"),
        "machines": ("M1",),
        "eligible_machines": {"J1": frozenset({"M1"}), "J2": frozenset({"M1"})},
        "proc_ticks": {("J1", "M1"): 4, ("J2", "M1"): 3},
        "release_ticks": {"J1": 0, "J2": 2},
        "due_ticks": {"J1": 6, "J2": 10},
        "initial_setup_ticks": {("J1", "M1"): 1, ("J2", "M1"): 1},
        "seq_setup_ticks": {("J1", "J2", "M1"): 2},
        "precedence_arcs": frozenset({("J1", "J2")}),
        "horizon_ticks": 15,
    }
    if extra_params:
        params.update(extra_params)
    return OptimizationInstance(
        instance_id="TX-P02-VER-REF",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=constraints, release_applies_to=release_mode
        ),
        parameters=params,
        provenance=(),
    )


def _iron_or02_ref() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="IRON-OR02-REF",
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
            "jobs": ("H1",),
            "machines": ("RM1",),
            "eligible_machines": {"H1": frozenset({"RM1"})},
            "proc_ticks": {("H1", "RM1"): 5},
            "release_ticks": {"H1": 1},
            "due_ticks": {"H1": 6},
            "hard_deadlines": {"H1": 7},
            "horizon_ticks": 10,
        },
        provenance=(),
    )


def _food_or02_ref() -> OptimizationInstance:
    return OptimizationInstance(
        instance_id="FOOD-OR02-REF",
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
            "batches": ("B1", "B2"),
            "lines": ("L1", "L2"),
            "eligible_lines": {"B1": frozenset({"L1"}), "B2": frozenset({"L2"})},
            "proc_ticks": {("B1", "L1"): 3, ("B2", "L2"): 3},
            "release_ticks": {"B1": 0, "B2": 0},
            "due_ticks": {"B1": 6, "B2": 8},
            "initial_setup_ticks": {("B1", "L1"): 2, ("B2", "L2"): 2},
            "shared_cip_capacity": 1,
            "horizon_ticks": 12,
        },
        provenance=(),
    )


# ---------------------------------------------------------------------------
# Positive reference tests across all 6 accepted sector formulations
# ---------------------------------------------------------------------------


def test_six_formulation_positive_independent_verification() -> None:
    reg = build_default_six_formulation_registry()

    # 1. Textile TX-OR-P01 (60 kg on KM1 + 40 kg on KM2 -> exact cost = 1160 CUR)
    p01 = _textile_p01_ref()
    cand_p01 = CandidateSolution(
        candidate_id="CAND-TX-P01",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")}
        },
        raw_candidate_evidence={"source": "ref_benchmark"},
        claimed_objectives={"OBJ-P01-COST": Decimal("1160")},
    )
    rep_p01 = verify_allocation_candidate(
        reg,
        p01,
        cand_p01,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        objective_caps={"OBJ-P01-COST": Decimal("1200")},
    )
    assert rep_p01.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    assert rep_p01.objective_recomputations[0].recomputed_value == Decimal("1160")
    assert not rep_p01.is_globally_optimal and not rep_p01.is_approved_for_execution

    # 2. Iron OR01.B1 (uses released LOT_OK only)
    iron1 = _iron_or01_ref()
    cand_i1 = CandidateSolution(
        candidate_id="CAND-IRON-1",
        instance_digest=iron1.instance_digest,
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("ORD1", "LOT_OK"): Decimal("50"), ("ORD1", "LOT_HOLD"): Decimal("0")}
        },
        claimed_objectives={"OBJ-IRON-TRANSFER-COST": Decimal("250")},
    )
    assert (
        verify_allocation_candidate(reg, iron1, cand_i1).disposition
        == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    )

    # 3. Food FB-OR01 (uses non-quarantined L1 only, respects max_lots=1)
    food1 = _food_or01_ref()
    cand_f1 = CandidateSolution(
        candidate_id="CAND-FOOD-1",
        instance_digest=food1.instance_digest,
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        variable_values={"allocations": {("B1", "L1"): Decimal("40"), ("B1", "L2"): Decimal("0")}},
        claimed_objectives={"OBJ-FOOD-ALLOC-COST": Decimal("120")},
    )
    assert (
        verify_allocation_candidate(reg, food1, cand_f1).disposition
        == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    )

    # 4. Textile TX-OR-P02 (J1 [1,5], seq setup 2 -> J2 [7,10]; makespan=10, tard=0, setup=3)
    p02 = _textile_p02_ref()
    cand_p02 = CandidateSolution(
        candidate_id="CAND-TX-P02",
        instance_digest=p02.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 5, "J2": 10},
        },
        claimed_objectives={"OBJ-P02-TARD": 0, "OBJ-P02-SETUP": 3, "OBJ-P02-MAKESPAN": 10},
    )
    rep_p02 = verify_scheduling_candidate(
        reg, p02, cand_p02, objective_caps={"OBJ-P02-MAKESPAN": 12}
    )
    assert rep_p02.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE

    # 5. Iron OR02.B1 (respects hard deadline 7)
    iron2 = _iron_or02_ref()
    cand_i2 = CandidateSolution(
        candidate_id="CAND-IRON-2",
        instance_digest=iron2.instance_digest,
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"H1": "RM1"},
            "start_ticks": {"H1": 1},
            "end_ticks": {"H1": 6},
        },
    )
    assert (
        verify_scheduling_candidate(reg, iron2, cand_i2).disposition
        == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    )

    # 6. Food FB-OR02 (staggered CIP [0,2) and [2,4) -> peak CIP = 1 <= 1)
    food2 = _food_or02_ref()
    cand_f2 = CandidateSolution(
        candidate_id="CAND-FOOD-2",
        instance_digest=food2.instance_digest,
        formulation_id="FB-OR02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"B1": "L1", "B2": "L2"},
            "start_ticks": {"B1": 2, "B2": 4},
            "end_ticks": {"B1": 5, "B2": 7},
        },
    )
    assert (
        verify_scheduling_candidate(reg, food2, cand_f2).disposition
        == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    )


# ---------------------------------------------------------------------------
# Adversarial Allocation Tests
# ---------------------------------------------------------------------------


def test_allocation_adversarial_failures() -> None:
    reg = build_default_six_formulation_registry()
    p01 = _textile_p01_ref()

    # Missing variable
    c_miss = CandidateSolution(
        candidate_id="C-MISS",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={"allocations": {("K1", "KM1"): Decimal("100")}},
    )
    assert (
        verify_allocation_candidate(reg, p01, c_miss).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )

    # Unknown arc
    c_unk = CandidateSolution(
        candidate_id="C-UNK",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {
                ("K1", "KM1"): Decimal("60"),
                ("K1", "KM2"): Decimal("40"),
                ("K1", "BAD"): Decimal("0"),
            }
        },
    )
    assert (
        verify_allocation_candidate(reg, p01, c_unk).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )

    # Negative allocation
    c_neg = CandidateSolution(
        candidate_id="C-NEG",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("-1"), ("K1", "KM2"): Decimal("101")}
        },
    )
    assert (
        verify_allocation_candidate(reg, p01, c_neg).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )

    # Demand shortfall & capacity violation
    c_short = CandidateSolution(
        candidate_id="C-SHORT",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("50"), ("K1", "KM2"): Decimal("40")}
        },
    )
    assert (
        verify_allocation_candidate(reg, p01, c_short).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    c_cap = CandidateSolution(
        candidate_id="C-CAP",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("70"), ("K1", "KM2"): Decimal("30")}
        },
    )
    assert (
        verify_allocation_candidate(reg, p01, c_cap).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Fractional integer lot rejected numerically
    p01_int = _textile_p01_ref(constraints=("demand", "capacity", "compatibility", "integer_lots"))
    c_frac = CandidateSolution(
        candidate_id="C-FRAC",
        instance_digest=p01_int.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("59.5"), ("K1", "KM2"): Decimal("40.5")}
        },
    )
    assert (
        verify_allocation_candidate(reg, p01_int, c_frac).disposition
        == VerificationDisposition.NUMERICAL_REJECTION
    )

    # Invalid fixed-charge activation (x>0 with y=0)
    p01_fc = _textile_p01_ref(constraints=("demand", "capacity", "compatibility", "fixed_charge"))
    c_fc = CandidateSolution(
        candidate_id="C-FC",
        instance_digest=p01_fc.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
            "activations": {("K1", "KM1"): 1, ("K1", "KM2"): 0},
        },
    )
    assert (
        verify_allocation_candidate(reg, p01_fc, c_fc).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Invalid solver objective claim & objective cap violation
    c_bad_obj = CandidateSolution(
        candidate_id="C-BAD-OBJ",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")}
        },
        claimed_objectives={"OBJ-P01-COST": Decimal("999")},
    )
    assert (
        verify_allocation_candidate(reg, p01, c_bad_obj).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )
    c_cap_obj = c_bad_obj.model_copy(
        update={"claimed_objectives": {"OBJ-P01-COST": Decimal("1160")}}
    )
    assert (
        verify_allocation_candidate(
            reg, p01, c_cap_obj, objective_caps={"OBJ-P01-COST": Decimal("1100")}
        ).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Unsupported constraint variant rejected explicitly
    p01_unsup = _textile_p01_ref(
        constraints=("demand", "capacity", "compatibility", "unsupported_magic_constraint")
    )
    c_unsup = c_cap_obj.model_copy(update={"instance_digest": p01_unsup.instance_digest})
    assert (
        verify_allocation_candidate(reg, p01_unsup, c_unsup).disposition
        == VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY
    )

    # Iron unreleased lot & Food quarantine violations
    iron1 = _iron_or01_ref()
    c_unrel = CandidateSolution(
        candidate_id="C-UNREL",
        instance_digest=iron1.instance_digest,
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("ORD1", "LOT_OK"): Decimal("10"), ("ORD1", "LOT_HOLD"): Decimal("40")}
        },
    )
    assert (
        verify_allocation_candidate(reg, iron1, c_unrel).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Scenario derivation mismatch caught by verifier
    scn = ScenarioDefinition(
        scenario_id="SCN-TIGHT",
        parent_instance_digest=p01.instance_digest,
        parameter_deltas={"machines_capacity_h": {"KM1": Decimal("50")}},
    )
    derived = derive_scenario_instance(p01, scn)
    c_scn = CandidateSolution(
        candidate_id="C-SCN",
        instance_digest=derived.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("50"), ("K1", "KM2"): Decimal("50")}
        },
    )
    assert (
        verify_allocation_candidate(
            reg, derived, c_scn, scenario=scn, parent_instance=p01
        ).disposition
        == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    )
    assert (
        verify_allocation_candidate(reg, derived, c_scn, scenario=scn).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )


# ---------------------------------------------------------------------------
# Adversarial Scheduling Tests & Report Invariants
# ---------------------------------------------------------------------------


def test_scheduling_adversarial_failures_and_invariants() -> None:
    reg = build_default_six_formulation_registry()
    p02 = _textile_p02_ref()

    # Duration mismatch
    c_dur = CandidateSolution(
        candidate_id="C-DUR",
        instance_digest=p02.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 6, "J2": 10},  # J1 dur 5 != 4
        },
    )
    assert (
        verify_scheduling_candidate(reg, p02, c_dur).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Insufficient setup duration (J1 ends 5, setup 2 -> J2 starts 6 < 7)
    c_stp = CandidateSolution(
        candidate_id="C-STP",
        instance_digest=p02.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 6},
            "end_ticks": {"J1": 5, "J2": 9},
        },
    )
    assert (
        verify_scheduling_candidate(reg, p02, c_stp).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Precedence violation (J2 before J1)
    c_prec = CandidateSolution(
        candidate_id="C-PREC",
        instance_digest=p02.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 6, "J2": 2},
            "end_ticks": {"J1": 10, "J2": 5},
        },
    )
    assert (
        verify_scheduling_candidate(reg, p02, c_prec).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Shared CIP capacity violation (Food FB-OR02: simultaneous CIP [0,2) on L1 & L2 -> peak=2 > 1)
    food2 = _food_or02_ref()
    c_cip = CandidateSolution(
        candidate_id="C-CIP-VIOL",
        instance_digest=food2.instance_digest,
        formulation_id="FB-OR02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"B1": "L1", "B2": "L2"},
            "start_ticks": {"B1": 2, "B2": 2},
            "end_ticks": {"B1": 5, "B2": 5},
        },
    )
    assert (
        verify_scheduling_candidate(reg, food2, c_cip).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )

    # Report contract prohibits claiming global optimality or execution approval
    with pytest.raises(ValidationError):
        IndependentVerificationReport(
            disposition=VerificationDisposition.INDEPENDENTLY_FEASIBLE,
            instance_digest=p02.instance_digest,
            candidate_digest=c_dur.candidate_digest,
            formulation_id="TX-OR-P02",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
            variable_domain_ok=True,
            is_globally_optimal=True,
        )
    with pytest.raises(ValidationError):
        IndependentVerificationReport(
            disposition=VerificationDisposition.INDEPENDENTLY_FEASIBLE,
            instance_digest=p02.instance_digest,
            candidate_digest=c_dur.candidate_digest,
            formulation_id="TX-OR-P02",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
            variable_domain_ok=True,
            is_approved_for_execution=True,
        )


# ---------------------------------------------------------------------------
# OR-WP03-B-R01 through R04 & Source-Review Follow-Up Regressions
# ---------------------------------------------------------------------------


def test_or_wp03_b_r01_mandatory_constraint_omission_rejected() -> None:
    """Exact central reproduction: caller cannot disable demand/capacity via enabled_constraints."""
    reg = build_default_six_formulation_registry()
    p01_omit = _textile_p01_ref(constraints=("compatibility",))
    c_zero = CandidateSolution(
        candidate_id="C-R01-ZERO",
        instance_digest=p01_omit.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={"allocations": {("K1", "KM1"): Decimal("0"), ("K1", "KM2"): Decimal("0")}},
    )
    rep = verify_allocation_candidate(reg, p01_omit, c_zero)
    assert rep.disposition == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    assert "MISSING_MANDATORY_CONSTRAINT:demand" in rep.errors
    assert "MISSING_MANDATORY_CONSTRAINT:capacity" in rep.errors

    # Equivalent scheduling mandatory omission (omitting horizon & eligibility)
    p02_omit = _textile_p02_ref(constraints=("nonpreemptive", "release", "setup"))
    c_p02 = CandidateSolution(
        candidate_id="C-R01-P02",
        instance_digest=p02_omit.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 5, "J2": 10},
        },
    )
    rep2 = verify_scheduling_candidate(reg, p02_omit, c_p02)
    assert rep2.disposition == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    assert "MISSING_MANDATORY_CONSTRAINT:horizon" in rep2.errors


def test_or_wp03_b_r02_missing_enabled_extension_parameters_rejected() -> None:
    """Exact central reproduction: enabled yarn_bom without BOM parameters MUST NOT pass."""
    reg = build_default_six_formulation_registry()
    p01_bom = _textile_p01_ref(constraints=("demand", "capacity", "compatibility", "yarn_bom"))
    c_ok = CandidateSolution(
        candidate_id="C-R02-BOM",
        instance_digest=p01_bom.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")}
        },
    )
    rep = verify_allocation_candidate(reg, p01_bom, c_ok)
    assert rep.disposition == VerificationDisposition.INCOMPLETE_VERIFICATION
    assert any("yarn_available" in e for e in rep.errors)
    assert any("yarn_bom_per_unit" in e for e in rep.errors)

    # Scheduling missing hard_deadlines payload rejected
    p02_dl = _textile_p02_ref(
        constraints=(
            "nonpreemptive",
            "eligibility",
            "release",
            "horizon",
            "setup",
            "outage_windows",
        )
    )
    c_p02 = CandidateSolution(
        candidate_id="C-R02-OUT",
        instance_digest=p02_dl.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 5, "J2": 10},
        },
    )
    rep_out = verify_scheduling_candidate(reg, p02_dl, c_p02)
    assert rep_out.disposition == VerificationDisposition.INCOMPLETE_VERIFICATION
    assert any("outage_windows" in e for e in rep_out.errors)


def test_or_wp03_b_r03_objective_recomputation_dispatch_and_no_relabeling() -> None:
    """Exact central reproduction: OBJ-P01-ACTIVE-Y never returns monetary cost 1160."""
    reg = build_default_six_formulation_registry()
    p01 = _textile_p01_ref()
    c_no_act = CandidateSolution(
        candidate_id="C-R03-NOACT",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")}
        },
    )
    # Without binary activations, OBJ-P01-ACTIVE-Y is rejected (never relabels cost 1160!)
    rep_no = verify_allocation_candidate(
        reg,
        p01,
        c_no_act,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-ACTIVE-Y", unit="count"),
    )
    assert rep_no.disposition == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    assert "MISSING_REQUIRED_ACTIVATION_VARIABLES" in rep_no.errors

    # With explicit binary activations, OBJ-P01-ACTIVE-Y computes exact count = 2 (NOT 1160!)
    p01_fc = _textile_p01_ref(constraints=("demand", "capacity", "compatibility", "fixed_charge"))
    c_act = CandidateSolution(
        candidate_id="C-R03-ACT",
        instance_digest=p01_fc.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
            "activations": {("K1", "KM1"): 1, ("K1", "KM2"): 1},
        },
        claimed_objectives={"OBJ-P01-ACTIVE-Y": 2, "OBJ-P01-COST": Decimal("1160")},
    )
    rep_act = verify_allocation_candidate(
        reg,
        p01_fc,
        c_act,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-ACTIVE-Y", unit="count"),
    )
    assert rep_act.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    by_id = {o.objective_id: o for o in rep_act.objective_recomputations}
    assert by_id["OBJ-P01-ACTIVE-Y"].recomputed_value == 2
    assert by_id["OBJ-P01-COST"].recomputed_value == Decimal("1160")

    # Wrong unit rejected
    rep_unit = verify_allocation_candidate(
        reg,
        p01_fc,
        c_act,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-ACTIVE-Y", unit="CUR"),
    )
    assert rep_unit.disposition == VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY


def test_or_wp03_b_r04_mandatory_objective_cap_and_claim_coverage() -> None:
    """Exact central reproduction: secondary cap OBJ-P01-ACTIVE-Y <= 0 MUST NOT be ignored."""
    reg = build_default_six_formulation_registry()
    p01_fc = _textile_p01_ref(constraints=("demand", "capacity", "compatibility", "fixed_charge"))
    c_act = CandidateSolution(
        candidate_id="C-R04-ACT",
        instance_digest=p01_fc.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
            "activations": {("K1", "KM1"): 1, ("K1", "KM2"): 1},
        },
    )
    rep_viol = verify_allocation_candidate(
        reg, p01_fc, c_act, objective_caps={"OBJ-P01-ACTIVE-Y": 0}
    )
    assert rep_viol.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert "OBJECTIVE_CAP_VIOLATION:OBJ-P01-ACTIVE-Y" in rep_viol.errors

    # Unknown objective cap & unknown claimed objective rejected
    rep_unk_cap = verify_allocation_candidate(reg, p01_fc, c_act, objective_caps={"OBJ-FAKE": 10})
    assert rep_unk_cap.disposition == VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY

    c_unk_claim = c_act.model_copy(update={"claimed_objectives": {"OBJ-FAKE": 1}})
    assert (
        verify_allocation_candidate(reg, p01_fc, c_unk_claim).disposition
        == VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY
    )

    # Equivalent candidate under different caps yields distinct report digests
    rep_c1 = verify_allocation_candidate(reg, p01_fc, c_act, objective_caps={"OBJ-P01-ACTIVE-Y": 2})
    rep_c2 = verify_allocation_candidate(reg, p01_fc, c_act, objective_caps={"OBJ-P01-ACTIVE-Y": 3})
    assert rep_c1.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    assert rep_c2.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    assert rep_c1.report_digest != rep_c2.report_digest


def test_or_wp03_b_unified_setup_interval_and_report_integrity() -> None:
    """Unified setup interval [setup_start, setup_end) & IndependentVerificationReport integrity."""
    reg = build_default_six_formulation_registry()
    # Outage window [0, 1) overlaps J1's initial setup [0, 1) even though processing starts at 1
    p02_out = _textile_p02_ref(
        constraints=(
            "nonpreemptive",
            "eligibility",
            "release",
            "horizon",
            "setup",
            "outage_windows",
        ),
        extra_params={"outage_windows": {"M1": ((0, 1),)}},
    )
    c_p02 = CandidateSolution(
        candidate_id="C-SETUP-OUT",
        instance_digest=p02_out.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 5, "J2": 10},
        },
    )
    rep_ov = verify_scheduling_candidate(reg, p02_out, c_p02)
    assert rep_ov.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("OUTAGE_OVERLAP_VIOLATION" in e for e in rep_ov.errors)

    # Report integrity: cannot construct INDEPENDENTLY_FEASIBLE with empty outcomes or bad digest
    with pytest.raises(ValidationError):
        IndependentVerificationReport(
            disposition=VerificationDisposition.INDEPENDENTLY_FEASIBLE,
            instance_digest=p02_out.instance_digest,
            candidate_digest=c_p02.candidate_digest,
            formulation_id="TX-OR-P02",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
            variable_domain_ok=True,
        )
    with pytest.raises(ValidationError):
        IndependentVerificationReport(
            disposition=VerificationDisposition.INDEPENDENTLY_INFEASIBLE,
            instance_digest=p02_out.instance_digest,
            candidate_digest=c_p02.candidate_digest,
            formulation_id="TX-OR-P02",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
            variable_domain_ok=True,
            errors=("ERR",),
            report_digest="0" * 64,
        )
    with pytest.raises(ValueError):
        rep_ov.model_copy(update={"report_digest": "f" * 64})


# ---------------------------------------------------------------------------
# OR-WP03-B-R05 through R07 Final Residual Closure Regressions
# ---------------------------------------------------------------------------


def test_or_wp03_b_r05_activation_consistency_independent_of_fixed_charge() -> None:
    """Exact central reproduction: positive flow with y=0 rejected even without fixed_charge."""
    reg = build_default_six_formulation_registry()
    p01 = _textile_p01_ref()  # default mandatory constraints only (no fixed_charge)
    c_zero_y = CandidateSolution(
        candidate_id="C-R05-ZERO-Y",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
            "activations": {("K1", "KM1"): 0, ("K1", "KM2"): 0},
        },
    )
    rep_bad = verify_allocation_candidate(
        reg,
        p01,
        c_zero_y,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-ACTIVE-Y", unit="count"),
        objective_caps={"OBJ-P01-ACTIVE-Y": 0},
    )
    assert rep_bad.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("ACTIVATION_VIOLATION" in e for e in rep_bad.errors)

    # Valid positive flow with active y=1 without fixed_charge -> FEASIBLE, count=2
    c_ok_y = c_zero_y.model_copy(
        update={
            "variable_values": {
                "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
                "activations": {("K1", "KM1"): 1, ("K1", "KM2"): 1},
            }
        }
    )
    rep_ok = verify_allocation_candidate(
        reg,
        p01,
        c_ok_y,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-ACTIVE-Y", unit="count"),
        objective_caps={"OBJ-P01-ACTIVE-Y": 2},
    )
    assert rep_ok.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    assert rep_ok.objective_recomputations[0].recomputed_value == 2

    # Unknown activation arc rejected
    c_unk_y = c_zero_y.model_copy(
        update={
            "variable_values": {
                "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")},
                "activations": {("K1", "KM1"): 1, ("K1", "KM2"): 1, ("K1", "BAD"): 0},
            }
        }
    )
    assert (
        verify_allocation_candidate(
            reg,
            p01,
            c_unk_y,
            objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-ACTIVE-Y", unit="count"),
        ).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )

    # Food FB-OR01 active-arcs objective without fixed_charge enforces linking & allows x=0, y=1
    food1 = _food_or01_ref()
    c_f_bad = CandidateSolution(
        candidate_id="C-R05-FOOD-BAD",
        instance_digest=food1.instance_digest,
        formulation_id="FB-OR01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("B1", "L1"): Decimal("40"), ("B1", "L2"): Decimal("0")},
            "activations": {("B1", "L1"): 0, ("B1", "L2"): 0},
        },
    )
    assert (
        verify_allocation_candidate(
            reg,
            food1,
            c_f_bad,
            objective_spec=ObjectiveSpecification(
                objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"
            ),
        ).disposition
        == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )


def test_or_wp03_b_r06_complete_entity_and_coefficient_authority() -> None:
    """Exact central reproduction: unknown BOM product ID & invalid extension entities rejected."""
    reg = build_default_six_formulation_registry()
    p01_bad_bom = _textile_p01_ref(
        constraints=("demand", "capacity", "compatibility", "yarn_bom"),
        extra_params={
            "yarn_available": {"Y1": Decimal("0")},
            "yarn_bom_per_unit": {("Y1", "UNKNOWN"): Decimal("1")},
        },
    )
    c_p01 = CandidateSolution(
        candidate_id="C-R06-BOM",
        instance_digest=p01_bad_bom.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")}
        },
    )
    rep_bom = verify_allocation_candidate(reg, p01_bad_bom, c_p01)
    assert rep_bom.disposition == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    assert "UNKNOWN_ORDER_IN_BOM:UNKNOWN" in rep_bom.errors
    assert "MISSING_ORDER_COVERAGE_IN_BOM:K1" in rep_bom.errors

    # Unknown lot in Iron unreleased_lots rejected
    iron_bad = _iron_or01_ref().model_copy(
        update={
            "parameters": {
                **dict(_iron_or01_ref().parameters),
                "unreleased_lots": frozenset({"UNKNOWN_LOT"}),
            }
        }
    )
    c_i1 = CandidateSolution(
        candidate_id="C-R06-IRON",
        instance_digest=iron_bad.instance_digest,
        formulation_id="OR01.B1",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("ORD1", "LOT_OK"): Decimal("50"), ("ORD1", "LOT_HOLD"): Decimal("0")}
        },
    )
    assert (
        verify_allocation_candidate(reg, iron_bad, c_i1).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )

    # Scheduling unknown machine in outage_windows & invalid bounds (5, 3) rejected
    p02_bad_out = _textile_p02_ref(
        constraints=(
            "nonpreemptive",
            "eligibility",
            "release",
            "horizon",
            "setup",
            "outage_windows",
        ),
        extra_params={"outage_windows": {"UNKNOWN_M": ((0, 1),), "M1": ((5, 3),)}},
    )
    c_p02 = CandidateSolution(
        candidate_id="C-R06-P02",
        instance_digest=p02_bad_out.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 5, "J2": 10},
        },
    )
    rep_p02 = verify_scheduling_candidate(reg, p02_bad_out, c_p02)
    assert rep_p02.disposition == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    assert "UNKNOWN_MACHINE_IN_OUTAGE_WINDOWS:UNKNOWN_M" in rep_p02.errors

    # Explicit permitted empty outage_windows={} admitted & feasible
    p02_empty_out = _textile_p02_ref(
        constraints=(
            "nonpreemptive",
            "eligibility",
            "release",
            "horizon",
            "setup",
            "outage_windows",
        ),
        extra_params={"outage_windows": {}},
    )
    c_p02_ok = c_p02.model_copy(update={"instance_digest": p02_empty_out.instance_digest})
    assert (
        verify_scheduling_candidate(reg, p02_empty_out, c_p02_ok).disposition
        == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    )


def test_or_wp03_b_r07_invalid_objective_caps_and_claims() -> None:
    """Exact central reproduction: objective_caps={'OBJ-P01-COST': None} MUST be rejected."""
    reg = build_default_six_formulation_registry()
    p01 = _textile_p01_ref()
    c_p01 = CandidateSolution(
        candidate_id="C-R07-P01",
        instance_digest=p01.instance_digest,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        variable_values={
            "allocations": {("K1", "KM1"): Decimal("60"), ("K1", "KM2"): Decimal("40")}
        },
    )
    rep_none = verify_allocation_candidate(
        reg,
        p01,
        c_p01,
        objective_caps={"OBJ-P01-COST": None},  # type: ignore[dict-item]
    )
    assert rep_none.disposition == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    assert "INVALID_OBJECTIVE_CAP_NONE:OBJ-P01-COST" in rep_none.errors

    # Boolean cap & None claim rejected
    assert (
        verify_allocation_candidate(
            reg, p01, c_p01, objective_caps={"OBJ-P01-COST": True}
        ).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )
    c_none_claim = c_p01.model_copy(update={"claimed_objectives": {"OBJ-P01-COST": None}})
    assert (
        verify_allocation_candidate(reg, p01, c_none_claim).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )

    # Scheduling None & bool caps rejected
    p02 = _textile_p02_ref()
    c_p02 = CandidateSolution(
        candidate_id="C-R07-P02",
        instance_digest=p02.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 1, "J2": 7},
            "end_ticks": {"J1": 5, "J2": 10},
        },
    )
    assert (
        verify_scheduling_candidate(
            reg,
            p02,
            c_p02,
            objective_caps={"OBJ-P02-MAKESPAN": None},  # type: ignore[dict-item]
        ).disposition
        == VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE
    )


def test_or_wp03_b_report_integrity_complete_invariants() -> None:
    """Verify report invariants reject unresolved unverified_extensions & missing requested caps."""
    p01 = _textile_p01_ref()
    with pytest.raises(ValidationError):
        IndependentVerificationReport(
            disposition=VerificationDisposition.INDEPENDENTLY_FEASIBLE,
            instance_digest=p01.instance_digest,
            candidate_digest="a" * 64,
            formulation_id="TX-OR-P01",
            formulation_version="v1.0",
            numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
            variable_domain_ok=True,
            constraint_coverage_ledger=("demand",),
            unverified_extensions=("deferred_ext",),
        )
