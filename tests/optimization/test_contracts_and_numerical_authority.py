"""Permanent production tests for adopted contracts, registry & numerical authority.

Retains all 17 accepted OR-WP02-A/OR-WP03-A regression tests under the
production namespace `taqamind.optimization` plus bounded context hardening
verification under altered ambient Decimal exponent boundaries (Emin/Emax/clamp).
"""

from __future__ import annotations

import decimal
from decimal import Decimal

import pytest
from pydantic import ValidationError

from taqamind.optimization import (
    DEC_EXACT_MAX_OBJ,
    DEC_EXACT_MAX_QTY,
    IRON_INT64_QUARTER_CAP,
    RESERVED_TAG_KEY,
    CanonicalSerializationError,
    ConstraintConfiguration,
    InputProvenanceRecord,
    MathFamily,
    NumericalPolicyDescriptor,
    NumericalPolicyId,
    NumericalValidationError,
    ObjectiveSpecification,
    OperationalApprovalStatus,
    OperationalDecisionEvent,
    OptimizationExecutionRequest,
    OptimizationFormulationDefinition,
    OptimizationInstance,
    OptimizationProblemDefinition,
    ProvenanceOrigin,
    RegistryConflictError,
    RequestAdmissionStatus,
    ScenarioDefinition,
    SolverCapability,
    SolverConfigurationDescriptor,
    build_default_six_formulation_registry,
    canonical_sha256,
    canonicalize,
    check_mandatory_positive_demand,
    compare_feasibility_le,
    compute_physical_residual,
    decanonicalize,
    derive_scenario_instance,
    exact_decimal_add,
    exact_decimal_mul,
    exact_decimal_sub,
    extract_integer_candidate,
    format_exact_decimal_canonical,
    scale_exact_decimal,
    scale_iron_kl_exact,
    validate_exact_decimal,
    validate_finite_real,
    validate_instance_admission,
    validate_integer_tick,
    validate_objective_magnitude,
)


def _sample_p01_instance(params_override: dict | None = None) -> OptimizationInstance:
    params = {
        "orders_demand": {"W1": Decimal("100.0")},
        "machines_capacity_h": {"L1": Decimal("10.0")},
        "eligible_arcs": {("W1", "L1")},
        "proc_h_per_unit": {("W1", "L1"): Decimal("0.1")},
        "var_cost_per_unit": {("W1", "L1"): Decimal("10.0")},
    }
    if params_override:
        params.update(params_override)
    return OptimizationInstance(
        instance_id="INST-TX-P01-REF",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
        unit_declarations={"quantity": "m", "time": "hours", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("demand", "capacity", "compatibility")
        ),
        parameters=params,
        provenance=(
            InputProvenanceRecord(
                origin=ProvenanceOrigin.HYPOTHETICAL_PLANNING,
                external_authority_role="Production Planning",
                qualification_confirmed_externally=False,
            ),
        ),
    )


def _sample_p02_instance(params_override: dict | None = None) -> OptimizationInstance:
    params = {
        "jobs": ("J1", "J2"),
        "machines": ("M1",),
        "eligible_machines": {"J1": frozenset({"M1"}), "J2": frozenset({"M1"})},
        "proc_ticks": {("J1", "M1"): 4, ("J2", "M1"): 3},
        "release_ticks": {"J1": 0, "J2": 1},
        "due_ticks": {"J1": 8, "J2": 10},
        "initial_setup_ticks": {("J1", "M1"): 1, ("J2", "M1"): 1},
        "horizon_ticks": 20,
    }
    if params_override:
        params.update(params_override)
    return OptimizationInstance(
        instance_id="INST-TX-P02-REF",
        formulation_id="TX-OR-P02",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"time": "ticks", "cost": "CUR"},
        constraint_config=ConstraintConfiguration(
            enabled_constraints=("nonpreemptive", "release", "horizon")
        ),
        parameters=params,
        provenance=(),
    )


def test_six_formulation_registry_and_conflict_rejection() -> None:
    reg = build_default_six_formulation_registry()
    forms = reg.list_formulations()
    assert len(forms) == 6
    ids = {f.formulation_id for f in forms}
    assert ids == {"OR01.B1", "OR02.B1", "FB-OR01", "FB-OR02", "TX-OR-P01", "TX-OR-P02"}

    conflict_prob = OptimizationProblemDefinition(
        problem_id="TX-OR-P01",
        sector="textile",
        family=MathFamily.ALLOCATION,
        quantity_basis="conflict_basis",
        supported_objectives=("OBJ-P01-COST",),
        description="Conflicting overwrite attempt",
    )
    with pytest.raises(RegistryConflictError):
        reg.register_problem(conflict_prob)


def test_canonical_identity_deep_immutability_and_decimal_preservation() -> None:
    raw_params = {
        "orders_demand": {"W1": Decimal("0.3")},
        "machines_capacity_h": {"L1": Decimal("10")},
        "eligible_arcs": {("W1", "L1")},
        "proc_h_per_unit": {("W1", "L1"): Decimal("1")},
        "var_cost_per_unit": {("W1", "L1"): Decimal("10")},
    }
    inst1 = _sample_p01_instance(raw_params)
    digest_before = inst1.instance_digest

    raw_params["orders_demand"]["W1"] = Decimal("999.0")
    assert inst1.parameters["orders_demand"]["W1"] == Decimal("0.3")
    assert inst1.instance_digest == digest_before

    with pytest.raises(TypeError):
        inst1.parameters["orders_demand"]["W1"] = Decimal("5.0")

    rt = decanonicalize(canonicalize({"d": Decimal("0.3")}))
    assert isinstance(rt["d"], Decimal) and rt["d"] == Decimal("0.3")

    with pytest.raises(CanonicalSerializationError):
        canonicalize({RESERVED_TAG_KEY: "decimal", "value": "1.0"})

    with pytest.raises(CanonicalSerializationError):
        canonical_sha256({"bad": float("nan")})


def test_structural_validation_unknown_policy_boolean_and_infeasible_distinction() -> None:
    reg = build_default_six_formulation_registry()

    infeas_struct_ok = _sample_p01_instance({"machines_capacity_h": {"L1": Decimal("5.0")}})
    res_ok = validate_instance_admission(
        reg,
        infeas_struct_ok,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
    )
    assert res_ok.status == RequestAdmissionStatus.ADMITTED

    bad_ver = OptimizationInstance(
        instance_id="INST-BAD-VER",
        formulation_id="TX-OR-P01",
        formulation_version="v9.9",
        numerical_policy_id=NumericalPolicyId.DEC_LP_1E7_TOL,
        unit_declarations={"quantity": "m"},
        constraint_config=ConstraintConfiguration(enabled_constraints=("demand",)),
        parameters={"orders_demand": {"W1": 10.0}},
        provenance=(),
    )
    assert (
        validate_instance_admission(reg, bad_ver).status
        == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY
    )

    bad_pol = OptimizationInstance(
        instance_id="INST-BAD-POL",
        formulation_id="TX-OR-P01",
        formulation_version="v1.0",
        numerical_policy_id=NumericalPolicyId.INT_TICKS_V1,
        unit_declarations={"quantity": "m"},
        constraint_config=ConstraintConfiguration(enabled_constraints=("demand",)),
        parameters={
            "orders_demand": {"W1": 10},
            "machines_capacity_h": {"L1": 10},
            "eligible_arcs": {("W1", "L1")},
            "proc_h_per_unit": {("W1", "L1"): 1},
            "var_cost_per_unit": {("W1", "L1"): 1},
        },
        provenance=(),
    )
    res_pol = validate_instance_admission(reg, bad_pol)
    assert res_pol.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert any("INCOMPATIBLE_NUMERICAL_POLICY" in e for e in res_pol.errors)

    bad_bool = _sample_p01_instance({"orders_demand": {"W1": True}})
    res_bool = validate_instance_admission(reg, bad_bool)
    assert res_bool.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert any("BOOLEAN_IN_NUMERIC_FIELD" in e for e in res_bool.errors)

    res_obj = validate_instance_admission(
        reg,
        infeas_struct_ok,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-UNKNOWN", unit="CUR"),
    )
    assert res_obj.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert any("INVALID_OBJECTIVE_REFERENCE" in e for e in res_obj.errors)


def test_scenario_binding_request_identity_and_governance_events() -> None:
    reg = build_default_six_formulation_registry()
    inst = _sample_p01_instance()

    scn = ScenarioDefinition(
        scenario_id="SCN-TIGHT",
        parent_instance_digest=inst.instance_digest,
        parameter_deltas={"machines_capacity_h": {"L1": Decimal("6.0")}},
    )
    assert (
        validate_instance_admission(reg, inst, scenario=scn).status
        == RequestAdmissionStatus.ADMITTED
    )

    bad_scn = ScenarioDefinition(
        scenario_id="SCN-WRONG",
        parent_instance_digest="0" * 64,
        parameter_deltas={},
    )
    res_scn = validate_instance_admission(reg, inst, scenario=bad_scn)
    assert res_scn.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert "SCENARIO_PARENT_DIGEST_MISMATCH" in res_scn.errors

    req1 = OptimizationExecutionRequest(
        app_job_id="JOB-001",
        instance_digest=inst.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=SolverConfigurationDescriptor(solver_family="HiGHS_LP"),
        factory_id="FAC-01",
        requested_by="planner_a",
    )
    req2 = OptimizationExecutionRequest(
        app_job_id="JOB-002",
        instance_digest=inst.instance_digest,
        objective_spec=ObjectiveSpecification(objective_id="OBJ-P01-COST", unit="CUR"),
        solver_config=SolverConfigurationDescriptor(solver_family="HiGHS_LP"),
        factory_id="FAC-01",
        requested_by="planner_a",
    )
    assert req1.request_id != req2.request_id
    assert str(req1.request_id) != inst.instance_digest

    ev = OperationalDecisionEvent(
        receipt_id="RCPT-001",
        decision_status=OperationalApprovalStatus.APPROVED,
        actor_role="Operations Lead",
        reason="Reviewed verified candidate",
    )
    assert ev.decision_status == OperationalApprovalStatus.APPROVED


def test_r01_context_independent_decimal_and_strict_decode() -> None:
    val = Decimal("1.234567890123456789")
    with decimal.localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = decimal.ROUND_DOWN
        s_prec5 = format_exact_decimal_canonical(val)
        h_prec5 = canonical_sha256({"x": val})

    with decimal.localcontext() as ctx:
        ctx.prec = 28
        ctx.rounding = decimal.ROUND_HALF_UP
        s_prec28 = format_exact_decimal_canonical(val)
        h_prec28 = canonical_sha256({"x": val})

    assert s_prec5 == "1.234567890123456789"
    assert s_prec5 == s_prec28
    assert h_prec5 == h_prec28
    assert format_exact_decimal_canonical(Decimal("-0.000")) == "0"
    assert format_exact_decimal_canonical(Decimal("100.00")) == "100"
    assert format_exact_decimal_canonical(Decimal("0.3000")) == "0.3"

    with pytest.raises(CanonicalSerializationError):
        format_exact_decimal_canonical(Decimal("1E+100000"))
    with pytest.raises(CanonicalSerializationError):
        decanonicalize({RESERVED_TAG_KEY: "decimal", "value": "NaN"})
    with pytest.raises(CanonicalSerializationError):
        decanonicalize(
            {RESERVED_TAG_KEY: "tuple_map", "entries": [[["W1", "L1"], 1], [["W1", "L1"], 2]]}
        )


def test_r02_model_copy_revalidates_and_full_contract_roundtrip() -> None:
    inst = _sample_p01_instance()
    modified = inst.model_copy(update={"parameters": {"changed": True}})
    assert modified.instance_digest != inst.instance_digest
    assert modified.instance_digest == modified.compute_expected_digest()

    with pytest.raises(ValueError):
        inst.model_copy(update={"instance_digest": "0" * 64})

    assert "INST-TX-P01-REF" in inst.model_dump_json()

    restored = OptimizationInstance.from_canonical_json(inst.to_canonical_json())
    assert restored.instance_digest == inst.instance_digest
    assert restored.provenance_digest == inst.provenance_digest
    assert isinstance(restored.parameters["orders_demand"]["W1"], Decimal)
    assert restored.parameters["proc_h_per_unit"][("W1", "L1")] == Decimal("0.1")

    reg = build_default_six_formulation_registry()
    object.__setattr__(restored, "instance_digest", "f" * 64)
    res = validate_instance_admission(reg, restored)
    assert res.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert "INSTANCE_DIGEST_INTEGRITY_MISMATCH" in res.errors


def test_r03_meaningful_structural_admission_five_probes_and_scheduling() -> None:
    reg = build_default_six_formulation_registry()
    for bad in (None, "nonsense", {}, {"W1": "not numeric"}, {"W1": 0.3}):
        inst = _sample_p01_instance({"orders_demand": bad})
        res = validate_instance_admission(reg, inst)
        assert res.status == RequestAdmissionStatus.STRUCTURALLY_INVALID

    assert validate_instance_admission(reg, _sample_p02_instance()).status == (
        RequestAdmissionStatus.ADMITTED
    )
    assert (
        validate_instance_admission(reg, _sample_p02_instance({"jobs": ("J1", "J1")})).status
        == RequestAdmissionStatus.STRUCTURALLY_INVALID
    )
    res_elig = validate_instance_admission(
        reg, _sample_p02_instance({"eligible_machines": {"J1": frozenset({"UNKNOWN_M"})}})
    )
    assert res_elig.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    res_prec = validate_instance_admission(
        reg, _sample_p02_instance({"precedence_arcs": {("J1", "J1")}})
    )
    assert res_prec.status == RequestAdmissionStatus.STRUCTURALLY_INVALID


def test_r04_strict_finite_numerical_configuration() -> None:
    for bad_val in (float("nan"), float("inf"), float("-inf"), -1.0, 0.0, True):
        with pytest.raises(ValidationError):
            SolverConfigurationDescriptor(solver_family="HiGHS", requested_time_limit_s=bad_val)

    with pytest.raises(ValidationError):
        SolverConfigurationDescriptor(solver_family="HiGHS", requested_mip_rel_gap=float("nan"))
    with pytest.raises(ValidationError):
        SolverConfigurationDescriptor(solver_family="HiGHS", requested_threads=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        SolverConfigurationDescriptor(solver_family="HiGHS", requested_seed=False)  # type: ignore[arg-type]


def test_r05_scenario_unresolved_rejection_dag_and_registry_consistency() -> None:
    reg = build_default_six_formulation_registry()
    base = _sample_p01_instance()

    orphan = base.model_copy(update={"scenario_id": "MISSING"})
    res_orphan = validate_instance_admission(reg, orphan)
    assert res_orphan.status == RequestAdmissionStatus.STRUCTURALLY_INVALID
    assert "UNRESOLVED_SCENARIO_REFERENCE:MISSING" in res_orphan.errors

    scn = ScenarioDefinition(
        scenario_id="SCN-01",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={"machines_capacity_h": {"L1": Decimal("8.0")}},
    )
    derived = derive_scenario_instance(base, scn, derived_instance_id="INST-DERIVED-01")
    assert derived.instance_digest != base.instance_digest
    assert (
        validate_instance_admission(reg, derived, scenario=scn, parent_instance=base).status
        == RequestAdmissionStatus.ADMITTED
    )

    reprov = base.model_copy(update={"provenance": ()})
    assert reprov.instance_digest == base.instance_digest
    assert reprov.provenance_digest != base.provenance_digest

    with pytest.raises(RegistryConflictError):
        reg.register_formulation(
            OptimizationFormulationDefinition(
                formulation_id="BAD-FAM",
                problem_id="TX-OR-P01",
                formulation_version="v1.0",
                family=MathFamily.SCHEDULING,
                variant="TEST",
                supported_numerical_policies=(NumericalPolicyId.DEC_LP_1E7_TOL,),
                mandatory_capabilities=(SolverCapability.CONTINUOUS_LP,),
                required_payload_keys=("orders_demand",),
            )
        )


def test_wp03_a_exact_decimal_scaling_and_three_times_point_one() -> None:
    assert Decimal("0.1") + Decimal("0.1") + Decimal("0.1") == Decimal("0.3")
    assert validate_exact_decimal(Decimal("0.3")) == Decimal("0.3")
    with pytest.raises(NumericalValidationError):
        validate_exact_decimal(0.3)

    assert scale_exact_decimal(Decimal("1000000.000000"), 6) == 10**12
    assert scale_exact_decimal(Decimal("999999.999999"), 6) == 10**12 - 1
    with pytest.raises(NumericalValidationError):
        scale_exact_decimal(Decimal("1000000.000001"), 6)
    with pytest.raises(NumericalValidationError):
        scale_exact_decimal(Decimal("0.123"), 2)

    reg = build_default_six_formulation_registry()
    pol_dec = reg.get_policy(NumericalPolicyId.DEC_1E12_1E18_EXACT)
    assert pol_dec is not None
    assert validate_objective_magnitude(Decimal(DEC_EXACT_MAX_OBJ), policy=pol_dec) == Decimal(
        DEC_EXACT_MAX_OBJ
    )
    with pytest.raises(NumericalValidationError):
        validate_objective_magnitude(Decimal(DEC_EXACT_MAX_OBJ + 1), policy=pol_dec)


def test_wp03_a_iron_kl_lcm_separate_scaling_and_cap() -> None:
    lcm_mult, scaled = scale_iron_kl_exact([Decimal("0.25"), Decimal("0.5"), Decimal("1.5")])
    assert lcm_mult == 4 and scaled == (1, 2, 6)
    lcm_at, scaled_at = scale_iron_kl_exact([IRON_INT64_QUARTER_CAP])
    assert lcm_at == 1 and scaled_at == (IRON_INT64_QUARTER_CAP,)
    with pytest.raises(NumericalValidationError):
        scale_iron_kl_exact([IRON_INT64_QUARTER_CAP + 1])


def test_wp03_a_integer_ticks_and_near_integer_extraction_boundaries() -> None:
    assert validate_integer_tick(0) == 0 and validate_integer_tick(15) == 15
    for bad in (-1, 1.0, Decimal("2"), True, False):
        with pytest.raises(NumericalValidationError):
            validate_integer_tick(bad)

    ok_below = extract_integer_candidate(5.0 + 5e-7, int_tol=1e-6)
    assert ok_below.accepted and ok_below.extracted_int == 5
    ok_at = extract_integer_candidate(0.0 + 1e-6, int_tol=1e-6)
    assert ok_at.accepted and ok_at.extracted_int == 0 and ok_at.raw_residual == 1e-6
    assert not extract_integer_candidate(5.0 + 2e-6, int_tol=1e-6).accepted
    assert not extract_integer_candidate(0.5, int_tol=1e-6).accepted


def test_wp03_a_mandatory_positive_demand_and_residual_policies() -> None:
    reg = build_default_six_formulation_registry()
    pol_lp = reg.get_policy(NumericalPolicyId.DEC_LP_1E7_TOL)
    pol_dec = reg.get_policy(NumericalPolicyId.DEC_1E12_1E18_EXACT)
    assert pol_lp is not None and pol_dec is not None

    assert not check_mandatory_positive_demand(5e-7, 0.0, policy=pol_lp).admissible
    res_zero = check_mandatory_positive_demand(1e-6, 0.0, policy=pol_lp)
    assert res_zero.admissible and not res_zero.fulfilled
    assert compare_feasibility_le(Decimal("10.0"), Decimal("10.0"), policy=pol_dec).feasible
    assert not compare_feasibility_le(
        Decimal("10.00000001"), Decimal("10.0"), policy=pol_dec
    ).feasible
    assert compare_feasibility_le(10.0 + 5e-8, 10.0, policy=pol_lp).feasible
    assert not compare_feasibility_le(10.0 + 2e-7, 10.0, policy=pol_lp).feasible

    for bad_r in (True, float("nan"), float("inf")):
        with pytest.raises(NumericalValidationError):
            validate_finite_real(bad_r)
    assert DEC_EXACT_MAX_QTY == 10**12


def test_wp03_a_r01_context_independent_exact_arithmetic() -> None:
    reg = build_default_six_formulation_registry()
    pol_dec = reg.get_policy(NumericalPolicyId.DEC_1E12_1E18_EXACT)
    assert pol_dec is not None

    lhs = Decimal("1.23456789")
    rhs = Decimal("0.00000001")
    with decimal.localcontext() as ctx:
        ctx.prec = 5
        ctx.rounding = decimal.ROUND_HALF_UP
        res_p5 = compute_physical_residual(lhs, rhs, exact_mode=True)
        dem_p5 = check_mandatory_positive_demand(lhs, rhs, policy=pol_dec)
        cmp_p5 = compare_feasibility_le(lhs, rhs, policy=pol_dec)

    assert res_p5 == Decimal("1.23456788")
    assert dem_p5.raw_shortfall == Decimal("1.23456788")
    assert cmp_p5.raw_residual == Decimal("1.23456788")


def test_wp03_a_r02_exact_int_extraction_tol_cap_and_overflow_safety() -> None:
    res_big = extract_integer_candidate(2**53 + 1)
    assert res_big.accepted and res_big.extracted_int == 9007199254740993
    assert res_big.is_exact_int_input

    with pytest.raises(NumericalValidationError):
        extract_integer_candidate(0.5, int_tol=0.5)
    with pytest.raises(ValidationError):
        NumericalPolicyDescriptor(
            policy_id=NumericalPolicyId.DEC_1E12_1E18_EXACT,
            arithmetic_mode="exact",
            feasibility_tol=1e-7,
            int_extraction_tol=1e-6,
        )
    with pytest.raises(NumericalValidationError):
        compute_physical_residual(1e308, -1e308, exact_mode=False)
    with pytest.raises(NumericalValidationError):
        scale_exact_decimal(Decimal("1"), 1000000)

    reg = build_default_six_formulation_registry()
    pol_ticks = reg.get_policy(NumericalPolicyId.INT_TICKS_V1)
    assert pol_ticks is not None
    with pytest.raises(NumericalValidationError):
        compare_feasibility_le(Decimal("1.5"), 2, policy=pol_ticks)


def test_wp03_a_r03_scenario_derivation_authority_probes() -> None:
    reg = build_default_six_formulation_registry()
    base = _sample_p01_instance()
    scn = ScenarioDefinition(
        scenario_id="SCN-CAP-8",
        parent_instance_digest=base.instance_digest,
        parameter_deltas={"machines_capacity_h": {"L1": Decimal("8.0")}},
    )
    fake = base.model_copy(
        update={
            "scenario_id": scn.scenario_id,
            "parent_instance_digest": base.instance_digest,
            "scenario_digest": scn.scenario_digest,
        }
    )
    assert (
        validate_instance_admission(reg, fake, scenario=scn, parent_instance=base).status
        == RequestAdmissionStatus.STRUCTURALLY_INVALID
    )

    no_dig = base.model_copy(
        update={
            "scenario_id": scn.scenario_id,
            "parent_instance_digest": base.instance_digest,
            "parameters": {**dict(base.parameters), "machines_capacity_h": {"L1": Decimal("8.0")}},
        }
    )
    assert (
        validate_instance_admission(reg, no_dig, scenario=scn, parent_instance=base).status
        == RequestAdmissionStatus.STRUCTURALLY_INVALID
    )

    good = derive_scenario_instance(base, scn)
    assert (
        validate_instance_admission(reg, good, scenario=scn, parent_instance=base).status
        == RequestAdmissionStatus.ADMITTED
    )
    assert (
        validate_instance_admission(reg, good, scenario=scn).status
        == RequestAdmissionStatus.STRUCTURALLY_INVALID
    )


def test_wp03_a_r04_domain_validation_negative_demand_and_unknown_arcs() -> None:
    reg = build_default_six_formulation_registry()
    assert (
        validate_instance_admission(
            reg, _sample_p01_instance({"orders_demand": {"W1": Decimal("-1")}})
        ).status
        == RequestAdmissionStatus.STRUCTURALLY_INVALID
    )
    assert (
        validate_instance_admission(
            reg, _sample_p01_instance({"eligible_arcs": {("UNKNOWN", "UNKNOWN")}})
        ).status
        == RequestAdmissionStatus.STRUCTURALLY_INVALID
    )
    signed_ok = _sample_p01_instance(
        {"var_cost_per_unit": {("W1", "L1"): Decimal("-5.0")}}
    ).model_copy(
        update={
            "constraint_config": ConstraintConfiguration(
                enabled_constraints=("demand", "capacity"),
                allow_signed_costs=True,
            )
        }
    )
    assert validate_instance_admission(reg, signed_ok).status == RequestAdmissionStatus.ADMITTED


def test_wp02_b_altered_ambient_exponent_boundaries() -> None:
    """OR-WP02-B hardening: exact arithmetic immune to ambient Emin/Emax/clamp."""
    ambient_restrictive = decimal.Context(
        prec=3, rounding=decimal.ROUND_FLOOR, Emin=-2, Emax=2, clamp=1
    )
    with decimal.localcontext(ambient_restrictive):
        sub_res = exact_decimal_sub(Decimal("1000000.123456"), Decimal("0.000001"))
        add_res = exact_decimal_add(Decimal("1000000"), Decimal("0.000001"))
        mul_res = exact_decimal_mul(Decimal("12345.67"), Decimal("0.0001"))
        phys = compute_physical_residual(
            Decimal("1000000.123456"), Decimal("0.000001"), exact_mode=True
        )
    assert sub_res == Decimal("1000000.123455")
    assert add_res == Decimal("1000000.000001")
    assert mul_res == Decimal("1.234567")
    assert phys == Decimal("1000000.123455")
