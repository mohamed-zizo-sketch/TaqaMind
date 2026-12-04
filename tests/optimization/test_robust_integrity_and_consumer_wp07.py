"""Permanent OR-WP07 regressions: Robust Integrity (F01-F03, R04) & Trusted Consumer Interface.

Clearly separates genuine native executions (SciPy/HiGHS and OR-Tools CP-SAT)
from controlled fault-injection test doubles (`is_simulated_fault=True`).
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from pydantic import ValidationError

from taqamind.optimization import (
    AuthoritativeEvidenceStore,
    CampaignResourceBudget,
    CampaignStatus,
    CompiledLinearModel,
    ConstraintConfiguration,
    ConsumerDecisionStanding,
    ConsumerResultKind,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimalityQualification,
    OptimizationConsumerService,
    OptimizationExecutionRequest,
    OptimizationInstance,
    ParetoCoverageClaim,
    RawNativeOutcome,
    ReferenceOptimumAuthorityMode,
    ResultPublicationStatus,
    RobustMode,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
    TrustedOptimizationConsumerResult,
    TrustedScenarioReferenceEvidence,
    build_default_six_formulation_registry,
    derive_scenario_instance,
    execute_robust_optimization,
    is_cpsat_available,
    verify_robust_candidate,
)

requires_cpsat = pytest.mark.skipif(
    not is_cpsat_available(), reason="Optional ortools CP-SAT not installed in this environment."
)


class _FaultLinearAdapter:
    """Controlled deterministic test double for F01/F02 fault injection."""

    def __init__(self, outcome: RawNativeOutcome, *, family: str = "SciPy_HiGHS") -> None:
        self._outcome = outcome
        self._family = family
        self.calls = 0

    @property
    def solver_family(self) -> str:
        return self._family

    @property
    def solver_version(self) -> str:
        return "wp07-fault-double-1.0"

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        self.calls += 1
        return self._outcome


def _textile_three_scenarios() -> tuple[
    OptimizationInstance, list[OptimizationInstance], dict[str, ScenarioDefinition]
]:
    base = OptimizationInstance(
        instance_id="WP07-TX-ROB-BASE",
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
    d_nom = ScenarioDefinition(
        scenario_id="SCN-NOMINAL", parent_instance_digest=base.instance_digest, parameter_deltas={}
    )
    d_tight = ScenarioDefinition(
        scenario_id="SCN-TIGHT-KM1",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={"machines_capacity_h": {"KM1": 6.0}},
    )
    d_shift = ScenarioDefinition(
        scenario_id="SCN-COST-SHIFT",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={
            "machines_capacity_h": {"KM1": 8.0},
            "var_cost_per_unit": {("K1", "KM1"): 15.0, ("K1", "KM2"): 11.0},
        },
    )
    scns = [derive_scenario_instance(base, d) for d in (d_nom, d_tight, d_shift)]
    sdefs = {"SCN-NOMINAL": d_nom, "SCN-TIGHT-KM1": d_tight, "SCN-COST-SHIFT": d_shift}
    return base, scns, sdefs


# ===========================================================================
# 1. Exact Closure of the Five Centrally Reproduced Fault Probes (A, B, C, D, E)
# ===========================================================================


def test_f01_probe_a_missing_native_objective_and_probe_b_epigraph_z_zero_rejected() -> None:
    """F01 Probes A & B: missing native_objective and contradictory z=0 are WITHHELD."""
    reg = build_default_six_formulation_registry()
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # Probe A: KM1=50, KM2=50, z=1300, native_objective=None, NATIVE_OPTIMAL
    res_a = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="probe-a",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="probe A missing native_objective",
                raw_x=(50.0, 50.0, 1300.0),
                native_objective=None,
                native_bound=None,
                mip_rel_gap=None,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_a.status == CampaignStatus.FAILED
    assert res_a.publication_status == ResultPublicationStatus.WITHHELD
    assert res_a.optimality_qualification == OptimalityQualification.NOT_AVAILABLE
    assert res_a.contains_simulated_fault_evidence is True
    assert any("MISSING_OR_NONFINITE_NATIVE_OBJECTIVE" in e for e in res_a.errors)

    # Probe B: KM1=37.5, KM2=62.5, z=0, native_objective=1250, bound=1250, NATIVE_OPTIMAL
    res_b = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="probe-b",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="probe B z=0 violates epigraph",
                raw_x=(37.5, 62.5, 0.0),
                native_objective=1250.0,
                native_bound=1250.0,
                mip_rel_gap=0.0,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_b.status == CampaignStatus.FAILED
    assert res_b.publication_status == ResultPublicationStatus.WITHHELD
    assert res_b.optimality_qualification == OptimalityQualification.NOT_AVAILABLE
    assert res_b.native_epigraph_z_value == 0.0
    assert res_b.verification_report is not None
    assert res_b.verification_report.epigraph_constraints_satisfied is False
    assert any("SCENARIO_EPIGRAPH_VIOLATED" in e for e in res_b.errors)


def test_f01_loose_epigraph_rejected_for_optimal_but_qualified_for_incumbent() -> None:
    """Loose epigraph z=1400 > 1250 rejected on NATIVE_OPTIMAL, qualified on incumbent."""
    reg = build_default_six_formulation_registry()
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # On NATIVE_OPTIMAL: loose z=1400 contradicts optimality -> WITHHELD
    res_opt_loose = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="loose-opt",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="loose epigraph claiming optimal",
                raw_x=(37.5, 62.5, 1400.0),
                native_objective=1400.0,
                native_bound=1400.0,
                mip_rel_gap=0.0,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_opt_loose.status == CampaignStatus.FAILED
    assert res_opt_loose.publication_status == ResultPublicationStatus.WITHHELD
    assert any("OPTIMAL_EPIGRAPH_NOT_TIGHT" in e for e in res_opt_loose.errors)

    # On TIMEOUT_WITH_CANDIDATE (incumbent): loose z=1400 >= 1250 is feasible incumbent!
    res_inc_loose = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="loose-inc",
                native_status=NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
                raw_status_code=1,
                raw_message="timeout with feasible loose incumbent",
                raw_x=(37.5, 62.5, 1400.0),
                native_objective=1400.0,
                native_bound=1200.0,
                mip_rel_gap=None,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_inc_loose.status == CampaignStatus.COMPLETE
    assert res_inc_loose.optimality_qualification == OptimalityQualification.FEASIBLE_INCUMBENT_ONLY
    assert res_inc_loose.verification_report is not None
    assert res_inc_loose.verification_report.epigraph_constraints_satisfied is True
    assert res_inc_loose.verification_report.epigraph_tight is False
    assert any("LOOSE_EPIGRAPH_INCUMBENT_BOUND" in lim for lim in res_inc_loose.limitations)


def test_f02_probe_c_contradictory_bound_probe_d_negative_gap_and_capability_parity() -> None:
    """F02 Probes C & D + gap-vs-bound contradiction + solver LP/MILP capability parity."""
    reg = build_default_six_formulation_registry()
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # Probe C: native_bound=2000 > native_objective=1250
    res_c = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="probe-c",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="probe C contradictory lower bound",
                raw_x=(37.5, 62.5, 1250.0),
                native_objective=1250.0,
                native_bound=2000.0,
                mip_rel_gap=0.0,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_c.status == CampaignStatus.FAILED
    assert res_c.publication_status == ResultPublicationStatus.WITHHELD
    assert any("CONTRADICTORY_LOWER_BOUND" in e for e in res_c.errors)

    # Probe D: mip_rel_gap=-0.5
    res_d = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="probe-d",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="probe D negative mip gap",
                raw_x=(37.5, 62.5, 1250.0),
                native_objective=1250.0,
                native_bound=1250.0,
                mip_rel_gap=-0.5,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_d.status == CampaignStatus.FAILED
    assert res_d.publication_status == ResultPublicationStatus.WITHHELD
    assert any("INVALID_NEGATIVE_OR_NONFINITE_MIP_GAP" in e for e in res_d.errors)

    # Contradictory gap vs bound (gap=0.5 when obj=1250, bound=1250)
    res_gap_contradict = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="gap-vs-bound",
                native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
                raw_status_code=0,
                raw_message="contradictory gap vs bound",
                raw_x=(37.5, 62.5, 1250.0),
                native_objective=1250.0,
                native_bound=1250.0,
                mip_rel_gap=0.5,
                is_simulated_fault=True,
            )
        ),
    )
    assert res_gap_contradict.status == CampaignStatus.FAILED
    assert res_gap_contradict.publication_status == ResultPublicationStatus.WITHHELD
    assert any("CONTRADICTORY_GAP_VS_BOUND" in e for e in res_gap_contradict.errors)

    # Capability parity: HiGHS_MILP rejected on continuous LP robust epigraph
    res_cap = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_COST,
        solver_family="HiGHS_MILP",
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_cap.status == CampaignStatus.UNSUPPORTED_CAPABILITY
    assert res_cap.publication_status == ResultPublicationStatus.WITHHELD
    assert any("SOLVER_CAPABILITY_MISMATCH" in e for e in res_cap.errors)


def test_f03_probe_e_untrusted_raw_and_forged_references_rejected_vs_host_verified() -> None:
    """F03 Probe E: raw 0.0 refs & forged evidence rejected; host-verified refs accepted."""
    reg = build_default_six_formulation_registry()
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # Probe E: caller-supplied raw reference_optima={all: 0.0} MUST NOT verify!
    rep_e = verify_robust_candidate(
        reg,
        scns,
        {"allocations": {("K1", "KM1"): 50.0, ("K1", "KM2"): 50.0}},
        obj,
        RobustMode.MINIMAX_REGRET,
        reference_optima={"SCN-NOMINAL": 0.0, "SCN-TIGHT-KM1": 0.0, "SCN-COST-SHIFT": 0.0},
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert rep_e.verified is False
    assert rep_e.reference_optima_valid is False
    assert rep_e.reference_optima_authoritative is False
    assert (
        rep_e.reference_authority_mode
        == ReferenceOptimumAuthorityMode.CALLER_SUPPLIED_DIAGNOSTIC_ONLY
    )
    assert rep_e.recomputed_max_regret == pytest.approx(1300.0)  # diagnostic arithmetic only
    assert any("UNTRUSTED_CALLER_SUPPLIED_REFERENCE_OPTIMA" in e for e in rep_e.errors)

    # Forged TrustedScenarioReferenceEvidence (created outside host store) rejected!
    host_store = AuthoritativeEvidenceStore()
    forged_refs = {}
    for s_inst in scns:
        sid = s_inst.scenario_id or s_inst.instance_id
        forged_refs[sid] = TrustedScenarioReferenceEvidence(
            scenario_id=sid,
            scenario_instance_digest=s_inst.instance_digest,
            parent_instance_digest=base.instance_digest,
            scenario_definition_digest=sdefs[sid].scenario_digest,
            objective_id="OBJ-P01-COST",
            objective_sense="minimize",
            objective_unit="CUR",
            numerical_policy_id=NumericalPolicyId.DEC_LP_1E7_TOL,
            candidate_digest="forged-cand",
            execution_receipt_digest="forged-rec",
            verification_report_digest="forged-ver",
            native_termination_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            optimality_qualification=OptimalityQualification.SOLVER_PROVEN_OPTIMAL,
            reference_primal_value=0.0,
            reference_dual_bound=0.0,
            usable_for_exact_regret=True,
            authority_store_id=host_store.store_id,
            host_authority_seal="0" * 64,
        )
    rep_forged = verify_robust_candidate(
        reg,
        scns,
        {"allocations": {("K1", "KM1"): 50.0, ("K1", "KM2"): 50.0}},
        obj,
        RobustMode.MINIMAX_REGRET,
        trusted_references=forged_refs,
        evidence_store=host_store,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert rep_forged.verified is False
    assert rep_forged.reference_optima_authoritative is False
    assert any("UNTRUSTED_OR_FORGED_REFERENCE_EVIDENCE" in e for e in rep_forged.errors)

    # Genuine host-executed MINIMAX_REGRET mints trusted references & passes completely!
    res_real = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_REGRET,
        evidence_store=host_store,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_real.status == CampaignStatus.COMPLETE
    assert res_real.publication_status == ResultPublicationStatus.PUBLISHED
    assert res_real.optimality_qualification == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
    assert res_real.regret_is_exact is True
    assert res_real.recomputed_max_regret == pytest.approx(200.0)
    assert res_real.recomputed_worst_case == pytest.approx(1300.0)
    assert res_real.verification_report is not None
    assert res_real.verification_report.reference_authority_mode == (
        ReferenceOptimumAuthorityMode.TRUSTED_HOST_VERIFIED
    )
    assert res_real.verification_report.reference_optima_authoritative is True


# ===========================================================================
# 2. R04 Disposition: Approximate Tolerance-Qualified Reference Optima
# ===========================================================================


def test_r04_approximate_reference_withheld_by_default_and_interval_bounded_on_opt_in() -> None:
    """R04: OPTIMAL_WITHIN_TOLERANCE ref is NOT usable_for_exact_regret."""
    reg = build_default_six_formulation_registry()
    base, scns, sdefs = _textile_three_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")
    tol_budget = CampaignResourceBudget(requested_mip_rel_gap=0.05)

    # 1. Default (allow_tolerance_qualified_regret=False) MUST WITHHOLD!
    res_withheld = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_REGRET,
        budget=tol_budget,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_withheld.status == CampaignStatus.FAILED
    assert res_withheld.publication_status == ResultPublicationStatus.WITHHELD
    assert res_withheld.reference_optima[0].usable_for_exact_regret is False
    assert any("REFERENCE_OPTIMUM_NOT_EXACT_FOR_MINIMAX_REGRET" in e for e in res_withheld.errors)

    # 2. Explicit opt-in with verified dual bounds publishes tolerance-qualified interval
    res_tol = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_REGRET,
        budget=tol_budget,
        allow_tolerance_qualified_regret=True,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_tol.status == CampaignStatus.COMPLETE
    assert res_tol.publication_status == ResultPublicationStatus.PUBLISHED
    assert res_tol.regret_is_exact is False
    assert res_tol.optimality_qualification == OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
    assert res_tol.recomputed_max_regret == pytest.approx(200.0)
    assert res_tol.recomputed_max_regret_upper_bound == pytest.approx(200.0)
    assert any(
        "TOLERANCE_QUALIFIED_REGRET_REFERENCE_NOT_EXACT" in lim for lim in res_tol.limitations
    )


# ===========================================================================
# 3. OR-WP07 Trusted Consumer Interface, Factory Scope, Replay & Tamper Tests
# ===========================================================================


def test_wp07_trusted_consumer_all_modes_scope_replay_and_tamper_rejection() -> None:
    """Consumer facade covers single, lex, epsilon, robust + factory isolation & tamper checks."""
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    base, scns, sdefs = _textile_three_scenarios()
    obj_tx = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # 1. Single-objective consumer run + deterministic replay fingerprint
    req1 = OptimizationExecutionRequest(
        app_job_id="CONS-SINGLE-1",
        instance_digest=base.instance_digest,
        objective_spec=obj_tx,
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-ALPHA",
        requested_by="consumer_test",
    )
    req2 = req1.model_copy(update={"app_job_id": "CONS-SINGLE-2"})
    env1, _, _, _ = svc.run_single_objective(req1, base)
    env2, _, _, _ = svc.run_single_objective(req2, base)

    assert env1.result_kind == ConsumerResultKind.SINGLE_OBJECTIVE
    assert env1.publication_status == ResultPublicationStatus.PUBLISHED
    assert env1.decision_standing == ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM
    assert env1.is_economic_estimate_only is True
    assert env1.is_approved_operational_decision is False
    assert env1.is_automated_industrial_actuation is False
    assert env1.replay_fingerprint == env2.replay_fingerprint
    assert env1.result_id != env2.result_id

    # Verify trust & factory scope enforcement
    v_ok = svc.verify_consumer_result(env1, expected_factory_id="FAC-ALPHA")
    assert v_ok.trusted is True and v_ok.factory_scope_valid is True and v_ok.seal_valid is True
    assert svc.get_result(env1.result_id, factory_id="FAC-ALPHA") == env1

    v_cross = svc.verify_consumer_result(env1, expected_factory_id="FAC-BETA")
    assert v_cross.trusted is False and v_cross.factory_scope_valid is False
    # OR-WP08 Section 6: Non-disclosing cross-factory lookup returns None (no existence leak!)
    assert svc.get_result(env1.result_id, factory_id="FAC-BETA") is None

    # Tampered / caller-forged consumer envelope MUST fail trust verification
    forged = TrustedOptimizationConsumerResult(
        authority_store_id=svc.evidence_store.store_id,
        factory_id="FAC-ALPHA",
        result_kind=ConsumerResultKind.SINGLE_OBJECTIVE,
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        instance_digest=base.instance_digest,
        numerical_policy_id=NumericalPolicyId.DEC_LP_1E7_TOL,
        objective_specs=(obj_tx,),
        optimality_qualification=OptimalityQualification.SOLVER_PROVEN_OPTIMAL,
        decision_standing=ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM,
        publication_status=ResultPublicationStatus.PUBLISHED,
        outcome_status="verified_feasible",
        host_authority_seal="f" * 64,
    )
    v_forged = svc.verify_consumer_result(forged, expected_factory_id="FAC-ALPHA")
    assert v_forged.trusted is False
    assert v_forged.store_registered is False
    assert v_forged.seal_valid is False

    # Contract invariant forbids operational approval or automated actuation
    with pytest.raises(ValidationError):
        forged.model_copy(update={"is_approved_operational_decision": True})
    with pytest.raises(ValidationError):
        forged.model_copy(update={"is_automated_industrial_actuation": True})

    # 2. Lexicographic consumer run (Iron OR01.B1)
    iron = OptimizationInstance(
        instance_id="WP07-IRON-LEX",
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
            "shortage_penalty": {"O1": Decimal("6")},
            "max_shortage": {"O1": Decimal("40")},
        },
        provenance=(),
    )
    env_lex, _ = svc.run_lexicographic(
        iron,
        (
            ObjectiveSpecification(objective_id="OBJ-IRON-SHORTAGE", unit="kg", priority_rank=1),
            ObjectiveSpecification(
                objective_id="OBJ-IRON-TRANSFER-COST", unit="CUR", priority_rank=2
            ),
        ),
        factory_id="FAC-IRON",
    )
    assert env_lex.result_kind == ConsumerResultKind.LEXICOGRAPHIC
    assert env_lex.decision_standing == ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM
    assert env_lex.payload["final_objective_vector"]["OBJ-IRON-TRANSFER-COST"] == Decimal("700")

    # 3. Finite epsilon-constraint consumer run (Food FB-OR01)
    fb = OptimizationInstance(
        instance_id="WP07-FB-EPS",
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
    env_eps, _ = svc.run_epsilon_constraint(
        fb,
        primary_objective=ObjectiveSpecification(objective_id="OBJ-FOOD-ALLOC-COST", unit="CUR"),
        constrained_objectives=(
            ObjectiveSpecification(objective_id="OBJ-FOOD-ACTIVE-ARCS", unit="count"),
        ),
        epsilon_grid=[{"OBJ-FOOD-ACTIVE-ARCS": 2}, {"OBJ-FOOD-ACTIVE-ARCS": 4}],
        factory_id="FAC-FOOD",
    )
    assert env_eps.result_kind == ConsumerResultKind.EPSILON_CONSTRAINT
    assert env_eps.decision_standing == ConsumerDecisionStanding.EVALUATED_SET_NON_DOMINATED
    assert env_eps.coverage_claim == ParetoCoverageClaim.EVALUATED_SET_NON_DOMINATED_ONLY
    assert env_eps.is_globally_pareto_complete is False

    # 4. Robust allocation consumer run (Textile Minimax Regret) + simulated fault withheld!
    env_rob, _ = svc.run_robust_allocation(
        scns,
        obj_tx,
        RobustMode.MINIMAX_REGRET,
        factory_id="FAC-TEXTILE",
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert env_rob.result_kind == ConsumerResultKind.ROBUST_ALLOCATION
    assert env_rob.publication_status == ResultPublicationStatus.PUBLISHED
    assert env_rob.decision_standing == ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM
    assert env_rob.payload["recomputed_max_regret"] == pytest.approx(200.0)
    assert env_rob.payload["reference_authority_mode"] == "trusted_host_verified"

    # Simulated fault-injection incumbent MUST be WITHHELD by consumer service!
    svc_test_inj = OptimizationConsumerService(reg, allow_injected_test_adapters=True)
    env_sim, _ = svc_test_inj.run_robust_allocation(
        scns,
        obj_tx,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-TEXTILE",
        parent_instance=base,
        scenario_definitions=sdefs,
        epigraph_adapter=_FaultLinearAdapter(
            RawNativeOutcome(
                solver_name="SciPy_HiGHS",
                solver_version="sim-inc",
                native_status=NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
                raw_status_code=1,
                raw_message="simulated timeout incumbent",
                raw_x=(37.5, 62.5, 1400.0),
                native_objective=1400.0,
                native_bound=1200.0,
                is_simulated_fault=True,
            )
        ),
    )
    assert env_sim.contains_simulated_fault_evidence is True
    assert env_sim.publication_status == ResultPublicationStatus.WITHHELD
    assert env_sim.decision_standing == ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME
    assert env_sim.payload["shared_decision_values"] is None

    # Non-publishable unsupported outcome preserved cleanly
    env_unsup, _ = svc.run_robust_allocation(
        scns,
        obj_tx,
        RobustMode.MINIMAX_COST,
        factory_id="FAC-TEXTILE",
        solver_family="HiGHS_MILP",  # incompatible with LP!
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert env_unsup.publication_status == ResultPublicationStatus.WITHHELD
    assert env_unsup.decision_standing == ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME
    assert env_unsup.outcome_status == "unsupported_capability"


@requires_cpsat
def test_wp07_trusted_consumer_cpsat_scheduling_non_economic_standing() -> None:
    """Consumer service wraps genuine CP-SAT scheduling without mislabeling economic units."""
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg)
    sched = OptimizationInstance(
        instance_id="WP07-TX-P02-CONS",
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
    req = OptimizationExecutionRequest(
        app_job_id="WP07-CPSAT-1",
        instance_digest=sched.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P02-TARD", unit="ticks"),
        solver_config=SolverConfigurationDescriptor(solver_family="OR_Tools_CP_SAT"),
        factory_id="FAC-TX-SCHED",
        requested_by="consumer_cpsat_test",
    )
    env, _, _, _ = svc.run_single_objective(req, sched)
    assert env.publication_status == ResultPublicationStatus.PUBLISHED
    assert env.decision_standing == ConsumerDecisionStanding.SOLVER_PROVEN_OPTIMUM
    assert env.is_economic_estimate_only is False
    assert env.payload["recomputed_objective"] == 2
    assert svc.verify_consumer_result(env, expected_factory_id="FAC-TX-SCHED").trusted is True
