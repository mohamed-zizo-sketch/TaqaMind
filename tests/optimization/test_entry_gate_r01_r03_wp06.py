"""Permanent entry-gate regressions for OR-WP05B-R01, R02, and R03.

Covers:
- R01: Overlapping, nested, duplicate, adjacent, and disjoint outage windows,
  plus processing & setup intervals touching valid outage boundaries, in BOTH
  the independent verifier and native CP-SAT (zero false infeasibility).
- R02: Required initial setup coefficients, explicit zero-duration transitions,
  default-deny unresolved transitions (never silently zero when setup enabled),
  prohibited transition precedence, unknown entity / self-loop rejection, and
  machine-specific (3-tuple) vs generic (2-tuple) precedence parity.
- R03: Preconstruction CP-SAT model-size estimation and admission limits
  rejecting quadratic O(M*J^2) blowups BEFORE native model allocation.
"""

from __future__ import annotations

from typing import Any

import pytest

from taqamind.optimization import (
    MAX_CPSAT_CIRCUIT_ARCS,
    CandidateSolution,
    CompilationError,
    ConstraintConfiguration,
    ExecutionDisposition,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RequestAdmissionStatus,
    ResultPublicationStatus,
    SolverConfigurationDescriptor,
    VerificationDisposition,
    build_default_six_formulation_registry,
    compile_scheduling_cpsat_model,
    execute_optimization_request,
    is_cpsat_available,
    normalize_outage_windows,
    resolve_seq_setup_ticks,
    validate_instance_admission,
    verify_scheduling_candidate,
)

requires_cpsat = pytest.mark.skipif(
    not is_cpsat_available(), reason="Optional ortools CP-SAT not installed in this environment."
)


def _req(
    inst: OptimizationInstance,
    oid: str,
    *,
    solver_family: str = "OR_Tools_CP_SAT",
) -> OptimizationExecutionRequest:
    return OptimizationExecutionRequest(
        app_job_id=f"GATE-{inst.instance_id}",
        instance_digest=inst.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id=oid, unit="ticks", sense="minimize"),
        solver_config=SolverConfigurationDescriptor(
            solver_family=solver_family,
            requested_time_limit_s=10.0,
            requested_mip_rel_gap=0.0,
            requested_threads=1,
            requested_seed=42,
        ),
        factory_id="FAC-01",
        requested_by="entry_gate_r01_r03",
    )


class _SpyCpSatAdapter:
    """Spy adapter confirming native CP-SAT is NEVER invoked when preconstruction fails."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def solver_family(self) -> str:
        return "OR_Tools_CP_SAT"

    @property
    def solver_version(self) -> str:
        return "spy-cpsat-1.0"

    def solve(self, compiled: Any, config: SolverConfigurationDescriptor) -> Any:
        self.calls += 1
        raise AssertionError("Native CP-SAT should not have been invoked.")


# ===========================================================================
# OR-WP05B-R01: Outage Window Union Normalization & Boundary Consistency
# ===========================================================================


@pytest.mark.parametrize(
    ("raw_wins", "expected_merged", "expect_overlap", "expect_adjacent"),
    [
        (((2, 4), (6, 8)), ((2, 4), (6, 8)), False, False),  # disjoint
        (((2, 4), (4, 8)), ((2, 8),), False, True),  # adjacent
        (((2, 6), (4, 8)), ((2, 8),), True, False),  # overlapping
        (((2, 10), (4, 6)), ((2, 10),), True, False),  # nested
        (((2, 6), (2, 6)), ((2, 6),), True, False),  # duplicate
        (((4, 8), (2, 6), (8, 10), (3, 5)), ((2, 10),), True, True),  # combined
    ],
)
def test_r01_outage_normalization_and_verifier_boundary_consistency(
    raw_wins: tuple[tuple[int, int], ...],
    expected_merged: tuple[tuple[int, int], ...],
    expect_overlap: bool,
    expect_adjacent: bool,
) -> None:
    """Disjoint, adjacent, overlapping, nested, and duplicate outages normalize identically."""
    merged, meta = normalize_outage_windows(raw_wins)
    assert merged == expected_merged
    assert meta["had_overlap_or_duplicate"] is expect_overlap
    assert meta["had_adjacent_merge"] is expect_adjacent
    assert meta["raw_windows"] == raw_wins

    # Verify processing & setup touching outage boundary [2, 8) (i.e. [0, 2) and [8, 12))
    reg = build_default_six_formulation_registry()
    inst = OptimizationInstance(
        instance_id="R01-VER-BOUNDARY",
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
                "outage_windows",
            )
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",), "J2": ("M1",)},
            "proc_ticks": {("J1", "M1"): 2, ("J2", "M1"): 3},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 2, "J2": 14},
            "initial_setup_ticks": {("J1", "M1"): 0, ("J2", "M1"): 0},
            "seq_setup_ticks": {("J1", "J2", "M1"): 2, ("J2", "J1", "M1"): 2},
            "outage_windows": {"M1": ((2, 6), (4, 8))},  # overlapping -> union [2, 8)
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    compiled = compile_scheduling_cpsat_model(
        reg, inst, ObjectiveSpecification(objective_id="OBJ-IRON-TARDINESS", unit="ticks")
    )
    assert compiled.outage_windows["M1"] == ((2, 8),)
    assert compiled.model_stats["raw_outage_evidence"]["M1"]["raw_windows"] == ((2, 6), (4, 8))

    # J1 runs [0, 2) touching left boundary 2; J1->J2 setup runs [8, 10) touching right boundary 8
    cand_ok = CandidateSolution(
        candidate_id="R01-TOUCH-OK",
        instance_digest=inst.instance_digest,
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 0, "J2": 10},
            "end_ticks": {"J1": 2, "J2": 13},
            "setup_start_ticks": {"J1": 0, "J2": 8},
        },
    )
    rep_ok = verify_scheduling_candidate(reg, inst, cand_ok)
    assert rep_ok.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE

    # Setup [7, 9) overlapping outage union [2, 8) MUST be rejected
    cand_bad = CandidateSolution(
        candidate_id="R01-SETUP-OVERLAP",
        instance_digest=inst.instance_digest,
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 0, "J2": 9},
            "end_ticks": {"J1": 2, "J2": 12},
            "setup_start_ticks": {"J1": 0, "J2": 7},
        },
    )
    rep_bad = verify_scheduling_candidate(reg, inst, cand_bad)
    assert rep_bad.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("OUTAGE_OVERLAP_VIOLATION" in e for e in rep_bad.errors)

    # Invalid calendar outage exceeding horizon rejected at admission (not math infeasible)
    bad_cal = inst.model_copy(
        update={"parameters": {**inst.parameters, "outage_windows": {"M1": ((2, 25),)}}}
    )
    spy = _SpyCpSatAdapter()
    rec_cal, _, _ = execute_optimization_request(
        reg, _req(bad_cal, "OBJ-IRON-TARDINESS"), bad_cal, adapter=spy
    )
    assert spy.calls == 0
    assert rec_cal.disposition == ExecutionDisposition.INVALID_REQUEST
    assert any("OUTAGE_WINDOW_EXCEEDS_HORIZON" in e for e in rec_cal.errors)


@requires_cpsat
@pytest.mark.parametrize(
    ("label", "windows", "expected_min_tard"),
    [
        ("overlapping", ((2, 6), (4, 8)), 0),
        ("nested", ((2, 8), (4, 6)), 0),
        ("duplicate", ((2, 8), (2, 8)), 0),
        ("adjacent", ((2, 5), (5, 8)), 0),
        ("disjoint", ((2, 4), (6, 8)), 0),
    ],
)
def test_r01_cpsat_overlapping_outages_never_false_infeasible(
    label: str, windows: tuple[tuple[int, int], ...], expected_min_tard: int
) -> None:
    """Native CP-SAT proves feasibility on overlapping/nested/duplicate/adjacent outages."""
    reg = build_default_six_formulation_registry()
    inst = OptimizationInstance(
        instance_id=f"R01-CPSAT-{label}",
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
                "outage_windows",
            )
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",), "J2": ("M1",)},
            "proc_ticks": {("J1", "M1"): 2, ("J2", "M1"): 3},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 2, "J2": 13},
            "initial_setup_ticks": {("J1", "M1"): 0, ("J2", "M1"): 0},
            "seq_setup_ticks": {("J1", "J2", "M1"): 2, ("J2", "J1", "M1"): 2},
            "outage_windows": {"M1": windows},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    rec, cand, rep = execute_optimization_request(reg, _req(inst, "OBJ-IRON-TARDINESS"), inst)
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.recomputed_objective == expected_min_tard
    assert cand is not None and rep is not None
    assert rep.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE


# ===========================================================================
# OR-WP05B-R02: Setup Completeness, Default-Deny & Precedence Parity
# ===========================================================================


def test_r02_setup_completeness_unknown_entities_and_precedence_parity() -> None:
    """Missing initial setups & unknown entities rejected; 3-tuple strictly overrides 2-tuple."""
    reg = build_default_six_formulation_registry()

    # 1. Missing initial_setup_ticks when 'setup' enabled rejected at admission
    inst_no_init = OptimizationInstance(
        instance_id="R02-NO-INIT",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",), "J2": ("M1",)},
            "proc_ticks": {("J1", "M1"): 2, ("J2", "M1"): 2},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 10, "J2": 10},
            "seq_setup_ticks": {("J1", "J2", "M1"): 1},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    adm = validate_instance_admission(reg, inst_no_init)
    assert adm.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert "MISSING_REQUIRED_INITIAL_SETUP_TICKS" in adm.errors

    # 2. Self-loop or unknown entity in seq_setup_ticks rejected at admission
    inst_bad_seq = inst_no_init.model_copy(
        update={
            "parameters": {
                **inst_no_init.parameters,
                "initial_setup_ticks": {("J1", "M1"): 0, ("J2", "M1"): 0},
                "seq_setup_ticks": {("J1", "J1", "M1"): 1, ("J1", "J99", "M1"): 2},
            }
        }
    )
    adm_bad = validate_instance_admission(reg, inst_bad_seq)
    assert adm_bad.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert any("SELF_LOOP_IN_SEQ_SETUP" in e for e in adm_bad.errors)
    assert any("UNKNOWN_JOB_IN_SEQ_SETUP" in e for e in adm_bad.errors)

    # 3. Two-pass precedence: machine-specific 3-tuple strictly overrides generic 2-tuple
    resolved = resolve_seq_setup_ticks(
        {("J1", "J2"): 5, ("J1", "J2", "M1"): 1},
        {("J1", "M1"), ("J2", "M1"), ("J1", "M2"), ("J2", "M2")},
        ("M1", "M2"),
    )
    assert resolved[("J1", "J2", "M1")] == 1
    assert resolved[("J1", "J2", "M2")] == 5

    # 4. Verifier rejects missing/unresolved sequence transition (never silently 0!)
    inst_sparse = OptimizationInstance(
        instance_id="R02-SPARSE-DENY",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("M1", "M2"),
            "eligible_machines": {"J1": ("M1", "M2"), "J2": ("M1", "M2")},
            "proc_ticks": {
                ("J1", "M1"): 2,
                ("J2", "M1"): 2,
                ("J1", "M2"): 2,
                ("J2", "M2"): 2,
            },
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 10, "J2": 10},
            "initial_setup_ticks": {
                ("J1", "M1"): 0,
                ("J2", "M1"): 0,
                ("J1", "M2"): 0,
                ("J2", "M2"): 0,
            },
            # Only J1->J2 defined (generic=5, M1-specific=0 explicit clean); J2->J1 OMITTED!
            "seq_setup_ticks": {("J1", "J2"): 5, ("J1", "J2", "M1"): 0},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    # Using omitted transition J2->J1 on M1 MUST fail independent verification
    cand_omitted = CandidateSolution(
        candidate_id="R02-OMITTED-TRANS",
        instance_digest=inst_sparse.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J2": 0, "J1": 2},
            "end_ticks": {"J2": 2, "J1": 4},
        },
    )
    rep_omitted = verify_scheduling_candidate(reg, inst_sparse, cand_omitted)
    assert rep_omitted.disposition == VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    assert any("MISSING_OR_UNRESOLVED_SETUP_TRANSITION:J2->J1:M1" in e for e in rep_omitted.errors)

    # Explicit zero-duration transition J1->J2 on M1 (overriding generic 5) IS valid!
    cand_zero = CandidateSolution(
        candidate_id="R02-EXPLICIT-ZERO",
        instance_digest=inst_sparse.instance_digest,
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        variable_values={
            "assignments": {"J1": "M1", "J2": "M1"},
            "start_ticks": {"J1": 0, "J2": 2},
            "end_ticks": {"J1": 2, "J2": 4},
        },
    )
    rep_zero = verify_scheduling_candidate(reg, inst_sparse, cand_zero)
    assert rep_zero.disposition == VerificationDisposition.INDEPENDENTLY_FEASIBLE
    by_id = {o.objective_id: o.recomputed_value for o in rep_zero.objective_recomputations}
    assert by_id["OBJ-P02-SETUP"] == 0


@requires_cpsat
def test_r02_cpsat_default_deny_omitted_transition_and_precedence() -> None:
    """CP-SAT refuses omitted transition (never treats as 0) & honors 3-tuple override."""
    reg = build_default_six_formulation_registry()
    # Single machine M1: J2 has earlier due=2, J1 due=10, but ONLY J1->J2 is defined (setup=1);
    # J2->J1 is OMITTED! Without default-deny, CP-SAT would pick J2->J1 with 0 setup -> tard=0!
    # With default-deny, CP-SAT MUST pick J1->J2 -> J1 [0,2), setup [2,3), J2 [3,5) -> tard=3!
    inst = OptimizationInstance(
        instance_id="R02-CPSAT-DENY",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon", "setup")
        ),
        parameters={
            "jobs": ("J1", "J2"),
            "machines": ("M1",),
            "eligible_machines": {"J1": ("M1",), "J2": ("M1",)},
            "proc_ticks": {("J1", "M1"): 2, ("J2", "M1"): 2},
            "release_ticks": {"J1": 0, "J2": 0},
            "due_ticks": {"J1": 10, "J2": 2},
            "initial_setup_ticks": {("J1", "M1"): 0, ("J2", "M1"): 0},
            "seq_setup_ticks": {("J1", "J2"): 5, ("J1", "J2", "M1"): 1},
            "horizon_ticks": 20,
        },
        provenance=(),
    )
    rec, cand, rep = execute_optimization_request(reg, _req(inst, "OBJ-IRON-TARDINESS"), inst)
    assert rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
    assert rec.publication_status == ResultPublicationStatus.PUBLISHED
    assert rec.recomputed_objective == 3  # J1->J2 with 3-tuple setup=1 -> J2 ends at 5, due=2
    assert cand is not None and rep is not None
    assert cand.variable_values["start_ticks"]["J1"] == 0
    assert cand.variable_values["start_ticks"]["J2"] == 3


# ===========================================================================
# OR-WP05B-R03: Preconstruction CP-SAT Model-Size & Resource Admission Gate
# ===========================================================================


def test_r03_cpsat_preconstruction_quadratic_size_guard_rejects_before_allocation() -> None:
    """Dense 100-job x 10-machine instance (99k arcs) rejected BEFORE native allocation."""
    reg = build_default_six_formulation_registry()
    jobs = tuple(f"J{i:03d}" for i in range(100))
    machines = tuple(f"M{m:02d}" for m in range(10))
    inst_dense = OptimizationInstance(
        instance_id="R03-DENSE-100X10",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon")
        ),
        parameters={
            "jobs": jobs,
            "machines": machines,
            "eligible_machines": {j: machines for j in jobs},
            "proc_ticks": {(j, m): 2 for j in jobs for m in machines},
            "release_ticks": {j: 0 for j in jobs},
            "due_ticks": {j: 500 for j in jobs},
            "horizon_ticks": 1000,
        },
        provenance=(),
    )
    # 100 <= MAX_CPSAT_JOBS (200) and 10 <= MAX_CPSAT_MACHINES (50), YET arcs = ~101,010 > 25,000!
    with pytest.raises(CompilationError, match="MODEL_SIZE_LIMIT_EXCEEDED"):
        compile_scheduling_cpsat_model(
            reg,
            inst_dense,
            ObjectiveSpecification(objective_id="OBJ-IRON-TARDINESS", unit="ticks"),
        )

    spy = _SpyCpSatAdapter()
    rec, cand, rep = execute_optimization_request(
        reg, _req(inst_dense, "OBJ-IRON-TARDINESS"), inst_dense, adapter=spy
    )
    assert spy.calls == 0
    assert cand is None and rep is None
    assert rec.disposition == ExecutionDisposition.INVALID_REQUEST
    assert rec.publication_status == ResultPublicationStatus.WITHHELD
    assert any("MODEL_SIZE_LIMIT_EXCEEDED" in e for e in rec.errors)

    # Confirm a bounded instance within MAX_CPSAT_CIRCUIT_ARCS reports exact preconstruction stats
    small_jobs = tuple(f"J{i}" for i in range(5))
    inst_ok = OptimizationInstance(
        instance_id="R03-SMALL-5X2",
        formulation_id="OR02.B1",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "eligibility", "release", "horizon")
        ),
        parameters={
            "jobs": small_jobs,
            "machines": ("M1", "M2"),
            "eligible_machines": {j: ("M1", "M2") for j in small_jobs},
            "proc_ticks": {(j, m): 2 for j in small_jobs for m in ("M1", "M2")},
            "release_ticks": {j: 0 for j in small_jobs},
            "due_ticks": {j: 20 for j in small_jobs},
            "horizon_ticks": 40,
        },
        provenance=(),
    )
    comp_ok = compile_scheduling_cpsat_model(
        reg, inst_ok, ObjectiveSpecification(objective_id="OBJ-IRON-TARDINESS", unit="ticks")
    )
    assert comp_ok.model_stats["estimated_circuit_arcs"] <= MAX_CPSAT_CIRCUIT_ARCS
    assert comp_ok.model_stats["estimated_total_vars"] > 0
    assert comp_ok.model_stats["estimated_intervals"] == 10
