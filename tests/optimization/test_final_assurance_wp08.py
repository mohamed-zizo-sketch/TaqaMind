"""Permanent OR-WP08 Final Integrated Assurance Tests (Section 6 Trust Boundary & Concurrency).

Covers:
- Host-controlled issuance (no public signing/minting/registration on evidence store).
- Rejection of untrusted caller adapters (even lying `is_simulated_fault=False` adapters).
- Authorization-before-existence-disclosure and factory revocation/re-authorization.
- Scenario-reference substitution, tampered HMAC seals, and digest mismatches.
- Deep immutability of nested consumer payloads (mutable nested evidence rejection).
- Replay identity conflict protection, store capacity bounds, and multi-threaded concurrency.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

from taqamind.optimization import (
    AuthoritativeEvidenceError,
    AuthoritativeEvidenceStore,
    CompiledLinearModel,
    ConstraintConfiguration,
    ConsumerDecisionStanding,
    NativeTerminationStatus,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationConsumerService,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RawNativeOutcome,
    ResultPublicationStatus,
    RobustMode,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
    build_default_six_formulation_registry,
    derive_scenario_instance,
    execute_robust_optimization,
    verify_robust_candidate,
)


class _LyingAdapter:
    """Adversarial caller adapter that sets is_simulated_fault=False while injecting output."""

    @property
    def solver_family(self) -> str:
        return "SciPy_HiGHS"

    @property
    def solver_version(self) -> str:
        return "lying-caller-adapter-1.0"

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        return RawNativeOutcome(
            solver_name="SciPy_HiGHS",
            solver_version="lying-caller-adapter-1.0",
            native_status=NativeTerminationStatus.NATIVE_OPTIMAL,
            raw_status_code=0,
            raw_message="lying optimal claim",
            raw_x=(100.0, 0.0),
            native_objective=1000.0,
            native_bound=1000.0,
            mip_rel_gap=0.0,
            is_simulated_fault=False,
        )


def _textile_base_and_scenarios() -> tuple[
    OptimizationInstance, list[OptimizationInstance], dict[str, ScenarioDefinition]
]:
    base = OptimizationInstance(
        instance_id="WP08-TX-BASE",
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


def test_wp08_host_controlled_issuance_and_untrusted_caller_adapter_blocked() -> None:
    """Arbitrary caller cannot sign/register in store or inject adapter to get PUBLISHED."""
    reg = build_default_six_formulation_registry()
    store = AuthoritativeEvidenceStore()
    svc = OptimizationConsumerService(reg, evidence_store=store)
    base, _, _ = _textile_base_and_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # 1. No public signing/minting/registration entrypoints exposed on store
    assert not hasattr(store, "seal_digest")
    assert not hasattr(store, "register_consumer_result")
    assert not hasattr(store, "mint_scenario_reference_evidence")

    # 2. Internal capability gate rejects forged capability token
    with pytest.raises(PermissionError, match="UNTRUSTED_CALLER_HOST_CAPABILITY_REQUIRED"):
        store._seal_digest("consumer_result", "abc", capability=b"forged-token")

    # 3. Default consumer service rejects ANY caller-injected adapter outright
    req = OptimizationExecutionRequest(
        app_job_id="WP08-UNTRUSTED-ADAPTER",
        instance_digest=base.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-A",
        requested_by="caller",
    )
    with pytest.raises(PermissionError, match="UNTRUSTED_CALLER_ADAPTER_PROHIBITED"):
        svc.run_single_objective(req, base, adapter=_LyingAdapter())

    # 4. Even when allow_injected_test_adapters=True, lying adapter is WITHHELD!
    svc_test = OptimizationConsumerService(reg, allow_injected_test_adapters=True)
    env_lie, _, _, _ = svc_test.run_single_objective(req, base, adapter=_LyingAdapter())
    assert env_lie.contains_simulated_fault_evidence is True
    assert env_lie.publication_status == ResultPublicationStatus.WITHHELD
    assert env_lie.decision_standing == ConsumerDecisionStanding.NON_PUBLISHABLE_OUTCOME


def test_wp08_authorization_before_existence_disclosure_and_revocation() -> None:
    """Cross-factory lookup discloses nothing; unauthorized/revoked factories blocked upfront."""
    reg = build_default_six_formulation_registry()
    svc = OptimizationConsumerService(reg, authorized_factories=("FAC-A", "FAC-B"))
    base, _, _ = _textile_base_and_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    req_a = OptimizationExecutionRequest(
        app_job_id="WP08-AUTH-A",
        instance_digest=base.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-A",
        requested_by="ops",
    )
    env_a, _, _, _ = svc.run_single_objective(req_a, base)
    assert svc.get_result(env_a.result_id, factory_id="FAC-A") == env_a

    # Non-disclosure: authorized FAC-B gets None for BOTH existing FAC-A id and random UUID!
    assert svc.get_result(env_a.result_id, factory_id="FAC-B") is None
    assert svc.get_result(uuid4(), factory_id="FAC-B") is None

    # Unauthorized factory rejected BEFORE store lookup
    with pytest.raises(PermissionError, match="FACTORY_NOT_AUTHORIZED"):
        svc.get_result(env_a.result_id, factory_id="FAC-UNAUTH")
    v_unauth = svc.verify_consumer_result(env_a, expected_factory_id="FAC-UNAUTH")
    assert v_unauth.trusted is False
    assert "FACTORY_NOT_AUTHORIZED" in v_unauth.errors

    # Revoking FAC-A immediately blocks retrieval, verification, and execution
    svc.revoke_factory("FAC-A")
    with pytest.raises(PermissionError, match="FACTORY_AUTHORIZATION_REVOKED"):
        svc.get_result(env_a.result_id, factory_id="FAC-A")
    v_rev = svc.verify_consumer_result(env_a, expected_factory_id="FAC-A")
    assert v_rev.trusted is False
    assert "FACTORY_AUTHORIZATION_REVOKED" in v_rev.errors
    with pytest.raises(PermissionError, match="FACTORY_AUTHORIZATION_REVOKED"):
        svc.run_single_objective(req_a, base)

    # Re-authorizing restores access
    svc.authorize_factory("FAC-A")
    assert svc.get_result(env_a.result_id, factory_id="FAC-A") == env_a
    assert svc.verify_consumer_result(env_a, expected_factory_id="FAC-A").trusted is True


def test_wp08_scenario_reference_substitution_tamper_and_nested_immutability() -> None:
    """Substituting genuine scenario A ref into scenario B fails; nested payload deeply frozen."""
    reg = build_default_six_formulation_registry()
    store = AuthoritativeEvidenceStore()
    base, scns, sdefs = _textile_base_and_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    res_mr = execute_robust_optimization(
        reg,
        scns,
        obj,
        RobustMode.MINIMAX_REGRET,
        evidence_store=store,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert res_mr.publication_status == ResultPublicationStatus.PUBLISHED
    genuine_refs = {
        r.scenario_id: r.trusted_evidence
        for r in res_mr.reference_optima
        if r.trusted_evidence is not None
    }
    assert len(genuine_refs) == 3

    # Substitute genuine SCN-NOMINAL reference evidence into SCN-TIGHT-KM1 slot!
    swapped = {
        "SCN-NOMINAL": genuine_refs["SCN-NOMINAL"],
        "SCN-TIGHT-KM1": genuine_refs["SCN-NOMINAL"],  # SUBSTITUTED!
        "SCN-COST-SHIFT": genuine_refs["SCN-COST-SHIFT"],
    }
    rep_swap = verify_robust_candidate(
        reg,
        scns,
        {"allocations": {("K1", "KM1"): 50.0, ("K1", "KM2"): 50.0}},
        obj,
        RobustMode.MINIMAX_REGRET,
        trusted_references=swapped,
        evidence_store=store,
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    assert rep_swap.verified is False
    assert rep_swap.reference_optima_authoritative is False
    assert any("REFERENCE_SCENARIO_ID_MISMATCH" in e for e in rep_swap.errors)
    assert any("REFERENCE_INSTANCE_DIGEST_MISMATCH" in e for e in rep_swap.errors)

    # Nested payload on consumer result MUST be deeply immutable (MappingProxyType)
    svc = OptimizationConsumerService(reg, evidence_store=store)
    env_rob, _ = svc.run_robust_allocation(
        scns,
        obj,
        RobustMode.MINIMAX_REGRET,
        factory_id="FAC-IMMUT",
        parent_instance=base,
        scenario_definitions=sdefs,
    )
    with pytest.raises(TypeError):
        env_rob.payload["recomputed_max_regret"] = 0.0  # type: ignore[index]
    with pytest.raises(TypeError):
        nested_allocs = env_rob.payload["shared_decision_values"]["allocations"]
        nested_allocs[("K1", "KM1")] = 0.0  # type: ignore[index]


def test_wp08_replay_conflict_capacity_bounds_and_concurrent_access() -> None:
    """Replay ID conflicts rejected, capacity limits enforced, concurrent multi-thread safe."""
    reg = build_default_six_formulation_registry()
    base, _, _ = _textile_base_and_scenarios()
    obj = ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR")

    # 1. Capacity limit enforcement
    tiny_store = AuthoritativeEvidenceStore(max_consumer_results=2)
    svc_tiny = OptimizationConsumerService(reg, evidence_store=tiny_store)
    for idx in range(2):
        req = OptimizationExecutionRequest(
            app_job_id=f"WP08-CAP-{idx}",
            instance_digest=base.instance_digest,
            objective_spec=obj,
            solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
            factory_id="FAC-CAP",
            requested_by="cap_test",
        )
        svc_tiny.run_single_objective(req, base)

    req_overflow = OptimizationExecutionRequest(
        app_job_id="WP08-CAP-OVERFLOW",
        instance_digest=base.instance_digest,
        objective_spec=obj,
        solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
        factory_id="FAC-CAP",
        requested_by="cap_test",
    )
    with pytest.raises(AuthoritativeEvidenceError, match="EVIDENCE_STORE_CAPACITY_EXCEEDED"):
        svc_tiny.run_single_objective(req_overflow, base)

    # 2. Replay identity conflict detection (same result_id with different content rejected)
    env_orig, _, _, _ = OptimizationConsumerService(reg).run_single_objective(req_overflow, base)
    conflict_store = AuthoritativeEvidenceStore()
    cap = conflict_store._host_capability
    conflict_store._register_consumer_result(
        capability=cap,
        factory_id="FAC-CAP",
        result_id=str(env_orig.result_id),
        envelope=env_orig,
    )
    conflicting_env = env_orig.model_copy(update={"factory_id": "FAC-OTHER"})
    with pytest.raises(AuthoritativeEvidenceError, match="REPLAY_IDENTITY_CONFLICT"):
        conflict_store._register_consumer_result(
            capability=cap,
            factory_id="FAC-OTHER",
            result_id=str(env_orig.result_id),
            envelope=conflicting_env,
        )

    # 3. Concurrent multi-threaded execution, scoped lookup, and trust verification
    svc_conc = OptimizationConsumerService(reg)

    def _worker(i: int) -> tuple[str, bool, bool]:
        fid = "FAC-T1" if (i % 2 == 0) else "FAC-T2"
        other_fid = "FAC-T2" if fid == "FAC-T1" else "FAC-T1"
        req = OptimizationExecutionRequest(
            app_job_id=f"WP08-CONC-{i}",
            instance_digest=base.instance_digest,
            objective_spec=obj,
            solver_config=SolverConfigurationDescriptor(solver_family="SciPy_HiGHS"),
            factory_id=fid,
            requested_by="conc_test",
        )
        env, _, _, _ = svc_conc.run_single_objective(req, base)
        ver = svc_conc.verify_consumer_result(env, expected_factory_id=fid)
        other_view = svc_conc.get_result(env.result_id, factory_id=other_fid)
        return env.replay_fingerprint, ver.trusted, (other_view is None)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_worker, range(8)))

    assert len(results) == 8
    assert all(trusted and non_disclosing for _, trusted, non_disclosing in results)
    # All FAC-T1 runs share identical replay_fingerprint; all FAC-T2 share identical fingerprint
    assert len({fp for fp, _, _ in results}) == 2
