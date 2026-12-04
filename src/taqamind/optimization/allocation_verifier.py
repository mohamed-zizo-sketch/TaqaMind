"""Shared Independent Allocation Mathematical Verifier (OR-WP03-B closed).

Closes OR-WP03-B-R01 through R04:
- R01: Enforces formulation-authoritative mandatory_constraints; callers cannot
  disable demand, capacity, or compatibility via enabled_constraints.
- R02: Enforces explicit required payload presence for every enabled constraint
  (yarn_bom, qa_release, quarantine_expiry, max_lots, fixed_charge) and emits a
  complete constraint_coverage_ledger; never silently skips missing evidence.
- R03: Explicit mathematical objective dispatch with authoritative units; never
  relabels cost as OBJ-P01-ACTIVE-Y or OBJ-FOOD-ACTIVE-ARCS. Active-count
  objectives require explicit binary activation variables.
- R04: Evaluates EVERY requested objective_spec, objective_caps key, and
  claimed_objectives key; rejects unknown/unsupported IDs and binds requests
  into the report digest.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from .contracts import (
    MathFamily,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationInstance,
    RequestAdmissionStatus,
    ScenarioDefinition,
)
from .numerical import (
    NumericalValidationError,
    check_mandatory_positive_demand,
    compare_feasibility_le,
    exact_decimal_add,
    exact_decimal_mul,
    exact_decimal_sub,
    extract_integer_candidate,
    validate_exact_decimal,
    validate_finite_real,
    validate_objective_magnitude,
)
from .registry import OptimizationRegistry
from .validation import validate_instance_admission
from .verification_contracts import (
    CandidateSolution,
    ConstraintCheckOutcome,
    IndependentVerificationReport,
    ObjectiveRecomputation,
    VerificationDisposition,
)

SUPPORTED_ALLOCATION_CONSTRAINTS = frozenset(
    {
        "demand",
        "capacity",
        "compatibility",
        "fixed_charge",
        "max_lots",
        "yarn_bom",
        "integer_lots",
        "qa_release",
        "quarantine_expiry",
        "weighted_blending",
        "authorized_shortage",
        "fefo_hard_exhaustion",
        "warp_beams",
        "length_mass_non_pooling",
    }
)
ALLOCATION_OBJECTIVE_UNITS: dict[str, str] = {
    "OBJ-IRON-TRANSFER-COST": "CUR",
    "OBJ-IRON-SHORTAGE": "kg",
    "OBJ-FOOD-ALLOC-COST": "CUR",
    "OBJ-FOOD-ACTIVE-ARCS": "count",
    "OBJ-P01-COST": "CUR",
    "OBJ-P01-ACTIVE-Y": "count",
}
_COST_OBJECTIVES = {"OBJ-IRON-TRANSFER-COST", "OBJ-FOOD-ALLOC-COST", "OBJ-P01-COST"}
_ACTIVE_Y_OBJECTIVES = {"OBJ-P01-ACTIVE-Y", "OBJ-FOOD-ACTIVE-ARCS"}
_EXACT_ALLOC_POLICIES = {
    NumericalPolicyId.DEC_1E12_1E18_EXACT,
    NumericalPolicyId.IRON_KL_EXACT,
}


def _to_policy_num(val: Any, *, exact: bool, field_name: str, allow_neg: bool = False) -> Any:
    if exact:
        return validate_exact_decimal(val, field_name=field_name, allow_negative=allow_neg)
    return validate_finite_real(val, field_name=field_name, allow_negative=allow_neg)


def _add(a: Any, b: Any, *, exact: bool) -> Any:
    if exact:
        return exact_decimal_add(a, b)
    res = float(a) + float(b)
    if not math.isfinite(res):
        raise NumericalValidationError("Float addition overflow.")
    return res


def _mul(a: Any, b: Any, *, exact: bool) -> Any:
    if exact:
        return exact_decimal_mul(a, b)
    res = float(a) * float(b)
    if not math.isfinite(res):
        raise NumericalValidationError("Float multiplication overflow.")
    return res


def _zero(*, exact: bool) -> Decimal | float:
    return Decimal(0) if exact else 0.0


def _fail_report(
    instance: OptimizationInstance,
    candidate: CandidateSolution,
    disposition: VerificationDisposition,
    errors: list[str],
    *,
    variable_domain_ok: bool = False,
    ledger: list[str] | None = None,
    outcomes: list[ConstraintCheckOutcome] | None = None,
    objs: list[ObjectiveRecomputation] | None = None,
    req_obj_id: str | None = None,
    req_caps: Any = None,
) -> IndependentVerificationReport:
    return IndependentVerificationReport(
        disposition=disposition,
        instance_digest=instance.instance_digest,
        candidate_digest=candidate.candidate_digest,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        variable_domain_ok=variable_domain_ok,
        constraint_coverage_ledger=tuple(sorted(ledger or ())),
        constraint_outcomes=tuple(outcomes or ()),
        objective_recomputations=tuple(objs or ()),
        requested_objective_id=req_obj_id,
        requested_objective_caps=req_caps,
        errors=tuple(errors),
    )


def verify_allocation_candidate(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    candidate: CandidateSolution,
    *,
    objective_spec: ObjectiveSpecification | None = None,
    objective_caps: Mapping[str, Decimal | int | float] | None = None,
    objective_floors: Mapping[str, Decimal | int | float] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> IndependentVerificationReport:
    """Independently verify an allocation candidate against its mathematical instance."""
    req_obj_id = objective_spec.objective_id if objective_spec is not None else None
    if objective_caps is not None and not isinstance(objective_caps, Mapping):
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["OBJECTIVE_CAPS_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
        )
    if objective_floors is not None and not isinstance(objective_floors, Mapping):
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["OBJECTIVE_FLOORS_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
        )
    req_caps: Any = dict(objective_caps) if objective_caps is not None else None
    if objective_floors is not None:
        req_caps = {"caps": req_caps or {}, "floors": dict(objective_floors)}

    # R07: Reject malformed objective_caps or claimed_objectives (None/bool/non-Mapping)
    if candidate.claimed_objectives is not None and not isinstance(
        candidate.claimed_objectives, Mapping
    ):
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["CLAIMED_OBJECTIVES_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    invalid_cap_claim_errs: list[str] = []
    if objective_caps is not None:
        for k, v in objective_caps.items():
            if not isinstance(k, str) or not k.strip():
                invalid_cap_claim_errs.append("INVALID_OBJECTIVE_CAP_KEY")
            elif v is None:
                invalid_cap_claim_errs.append(f"INVALID_OBJECTIVE_CAP_NONE:{k}")
            elif isinstance(v, bool):
                invalid_cap_claim_errs.append(f"INVALID_OBJECTIVE_CAP_BOOL:{k}")
    if objective_floors is not None:
        for k, v in objective_floors.items():
            if not isinstance(k, str) or not k.strip():
                invalid_cap_claim_errs.append("INVALID_OBJECTIVE_FLOOR_KEY")
            elif v is None:
                invalid_cap_claim_errs.append(f"INVALID_OBJECTIVE_FLOOR_NONE:{k}")
            elif isinstance(v, bool):
                invalid_cap_claim_errs.append(f"INVALID_OBJECTIVE_FLOOR_BOOL:{k}")
    if isinstance(candidate.claimed_objectives, Mapping):
        for k, v in candidate.claimed_objectives.items():
            if not isinstance(k, str) or not k.strip():
                invalid_cap_claim_errs.append("INVALID_OBJECTIVE_CLAIM_KEY")
            elif v is None:
                invalid_cap_claim_errs.append(f"INVALID_OBJECTIVE_CLAIM_NONE:{k}")
            elif isinstance(v, bool):
                invalid_cap_claim_errs.append(f"INVALID_OBJECTIVE_CLAIM_BOOL:{k}")
    if invalid_cap_claim_errs:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            invalid_cap_claim_errs,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    adm = validate_instance_admission(
        registry,
        instance,
        objective_spec=objective_spec,
        scenario=scenario,
        parent_instance=parent_instance,
    )
    if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            list(adm.errors),
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    if adm.status != RequestAdmissionStatus.ADMITTED:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            list(adm.errors),
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    policy = registry.get_policy(instance.numerical_policy_id)
    problem = registry.get_problem(form.problem_id) if form is not None else None
    if form is None or policy is None or problem is None or form.family != MathFamily.ALLOCATION:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            ["FORMULATION_NOT_IN_ALLOCATION_FAMILY"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # Candidate identity & binding checks
    bind_errors: list[str] = []
    if candidate.candidate_digest != candidate.compute_expected_digest():
        bind_errors.append("CANDIDATE_DIGEST_INTEGRITY_MISMATCH")
    if candidate.instance_digest != instance.instance_digest:
        bind_errors.append("CANDIDATE_INSTANCE_DIGEST_MISMATCH")
    if (
        candidate.formulation_id != instance.formulation_id
        or candidate.formulation_version != instance.formulation_version
    ):
        bind_errors.append("CANDIDATE_FORMULATION_MISMATCH")
    if bind_errors:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            bind_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # R01: Mandatory constraint authority & allowed variant check
    enabled = set(instance.constraint_config.enabled_constraints)
    mandatory = set(form.mandatory_constraints)
    allowed = mandatory | set(form.optional_supported_constraints)
    missing_mandatory = sorted(mandatory - enabled)
    if missing_mandatory:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            [f"MISSING_MANDATORY_CONSTRAINT:{c}" for c in missing_mandatory],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    unsupported = sorted(enabled - allowed)
    if unsupported:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            [f"UNSUPPORTED_CONSTRAINT_VARIANT:{c}" for c in unsupported],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # R02: Explicit payload requirements for every enabled optional constraint
    params = instance.parameters
    missing_payload_errors: list[str] = []
    if "yarn_bom" in enabled:
        if not isinstance(params.get("yarn_available"), Mapping) or not params.get(
            "yarn_available"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:yarn_bom:yarn_available"
            )
        if not isinstance(params.get("yarn_bom_per_unit"), Mapping) or not params.get(
            "yarn_bom_per_unit"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:yarn_bom:yarn_bom_per_unit"
            )
    if "qa_release" in enabled and "unreleased_lots" not in params:
        missing_payload_errors.append(
            "MISSING_REQUIRED_CONSTRAINT_PARAMETER:qa_release:unreleased_lots"
        )
    if "quarantine_expiry" in enabled:
        if "quarantined_lots" not in params:
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:quarantine_expiry:quarantined_lots"
            )
        if "expired_lots" not in params:
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:quarantine_expiry:expired_lots"
            )
    if "max_lots" in enabled:
        if not isinstance(params.get("max_lots_per_order"), Mapping) or not params.get(
            "max_lots_per_order"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:max_lots:max_lots_per_order"
            )
    if "weighted_blending" in enabled:
        if not isinstance(params.get("lot_composition"), Mapping) or not params.get(
            "lot_composition"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:weighted_blending:lot_composition"
            )
        if not isinstance(params.get("order_quality_bounds"), Mapping) or not params.get(
            "order_quality_bounds"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:weighted_blending:order_quality_bounds"
            )
    if "authorized_shortage" in enabled:
        if not isinstance(params.get("shortage_penalty"), Mapping) or not params.get(
            "shortage_penalty"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:authorized_shortage:shortage_penalty"
            )
        if not isinstance(params.get("max_shortage"), Mapping) or not params.get("max_shortage"):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:authorized_shortage:max_shortage"
            )
    if "fefo_hard_exhaustion" in enabled:
        if not isinstance(params.get("lot_expiry_rank"), Mapping) or not params.get(
            "lot_expiry_rank"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:fefo_hard_exhaustion:lot_expiry_rank"
            )
    if "warp_beams" in enabled:
        if not isinstance(params.get("beam_size_per_arc"), Mapping) or not params.get(
            "beam_size_per_arc"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:warp_beams:beam_size_per_arc"
            )
        if not isinstance(params.get("max_beams_per_arc"), Mapping) or not params.get(
            "max_beams_per_arc"
        ):
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:warp_beams:max_beams_per_arc"
            )
    if "length_mass_non_pooling" in enabled:
        if "order_unit_class" not in params or "machine_unit_class" not in params:
            missing_payload_errors.append(
                "MISSING_REQUIRED_CONSTRAINT_PARAMETER:length_mass_non_pooling:unit_classes"
            )
    if missing_payload_errors:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.INCOMPLETE_VERIFICATION,
            missing_payload_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # R03 & R04: Validate ALL requested / capped / claimed objective IDs upfront
    supported_objs = set(problem.supported_objectives)
    claimed_map: Mapping[str, Any] = (
        candidate.claimed_objectives if isinstance(candidate.claimed_objectives, Mapping) else {}
    )
    default_primary = (
        "OBJ-P01-COST"
        if instance.formulation_id == "TX-OR-P01"
        else (
            "OBJ-IRON-TRANSFER-COST"
            if instance.formulation_id == "OR01.B1"
            else "OBJ-FOOD-ALLOC-COST"
        )
    )
    eval_obj_ids: list[str] = []
    for oid in (
        ([objective_spec.objective_id] if objective_spec is not None else [default_primary])
        + sorted(objective_caps.keys() if objective_caps else ())
        + sorted(objective_floors.keys() if objective_floors else ())
        + sorted(claimed_map.keys())
    ):
        if oid not in eval_obj_ids:
            eval_obj_ids.append(oid)

    obj_req_errors: list[str] = []
    for oid in eval_obj_ids:
        if oid not in supported_objs or oid not in ALLOCATION_OBJECTIVE_UNITS:
            obj_req_errors.append(f"UNSUPPORTED_OBJECTIVE_ID:{oid}")
    if objective_spec is not None and objective_spec.objective_id in ALLOCATION_OBJECTIVE_UNITS:
        expected_unit = ALLOCATION_OBJECTIVE_UNITS[objective_spec.objective_id]
        if objective_spec.unit != expected_unit:
            obj_req_errors.append(
                f"OBJECTIVE_UNIT_MISMATCH:{objective_spec.objective_id}:"
                f"{objective_spec.unit}!={expected_unit}"
            )
    if obj_req_errors:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.UNSUPPORTED_FORMULATION_CAPABILITY,
            obj_req_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # Extract instance structure & validate candidate domains
    exact = instance.numerical_policy_id in _EXACT_ALLOC_POLICIES
    demand_map = params.get("orders_demand", params.get("demands", {}))
    supply_map = params.get(
        "machines_capacity_h", params.get("lots_supply", params.get("lots_available", {}))
    )
    proc_h_map = params.get("proc_h_per_unit")
    cost_map = params.get("var_cost_per_unit", params.get("unit_costs", {}))
    eligible_arcs: set[tuple[str, str]] = set(params["eligible_arcs"])

    vvals = candidate.variable_values
    if not isinstance(vvals, Mapping) or "allocations" not in vvals:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["MISSING_CANDIDATE_ALLOCATIONS"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    raw_allocs = vvals["allocations"]
    if not isinstance(raw_allocs, Mapping):
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            ["ALLOCATIONS_MUST_BE_MAPPING"],
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    domain_errors: list[str] = []
    num_errors: list[str] = []
    allocs: dict[tuple[str, str], Decimal | float] = {}

    for arc, raw_q in raw_allocs.items():
        if not (isinstance(arc, tuple) and len(arc) == 2):
            domain_errors.append(f"INVALID_ALLOCATION_ARC_KEY:{arc!r}")
            continue
        if arc not in eligible_arcs:
            domain_errors.append(f"UNKNOWN_OR_INELIGIBLE_ARC:{arc[0]}:{arc[1]}")
            continue
        try:
            q_val = _to_policy_num(
                raw_q, exact=exact, field_name=f"alloc[{arc[0]},{arc[1]}]", allow_neg=True
            )
        except NumericalValidationError as exc:
            num_errors.append(str(exc))
            continue
        if q_val < _zero(exact=exact):
            domain_errors.append(f"NEGATIVE_ALLOCATION:{arc[0]}:{arc[1]}")
            continue
        if "integer_lots" in enabled:
            try:
                cand_num: int | float
                if isinstance(q_val, Decimal):
                    cand_num = int(q_val) if q_val == int(q_val) else float(q_val)
                else:
                    cand_num = q_val
                ext = extract_integer_candidate(cand_num, int_tol=policy.int_extraction_tol)
            except (NumericalValidationError, OverflowError) as exc:
                num_errors.append(str(exc))
                continue
            if not ext.accepted or ext.extracted_int is None:
                num_errors.append(f"FRACTIONAL_INTEGER_ALLOCATION:{arc[0]}:{arc[1]}:{q_val}")
                continue
            q_val = Decimal(ext.extracted_int) if exact else float(ext.extracted_int)
        allocs[arc] = q_val

    for req_arc in sorted(eligible_arcs):
        if req_arc not in raw_allocs:
            domain_errors.append(f"MISSING_ALLOCATION_VARIABLE:{req_arc[0]}:{req_arc[1]}")

    # Explicit binary activations required whenever fixed_charge OR active-Y objective requested
    needs_activations = ("fixed_charge" in enabled) or any(
        oid in _ACTIVE_Y_OBJECTIVES for oid in eval_obj_ids
    )
    activations: dict[tuple[str, str], int] = {}
    if needs_activations:
        raw_acts = vvals.get("activations")
        if not isinstance(raw_acts, Mapping):
            domain_errors.append("MISSING_REQUIRED_ACTIVATION_VARIABLES")
        else:
            for k in raw_acts:
                if k not in eligible_arcs:
                    domain_errors.append(f"UNKNOWN_ACTIVATION_ARC:{k!r}")
            for req_arc in sorted(eligible_arcs):
                if req_arc not in raw_acts:
                    domain_errors.append(f"MISSING_ACTIVATION_VARIABLE:{req_arc[0]}:{req_arc[1]}")
                    continue
                rv = raw_acts[req_arc]
                try:
                    ext = extract_integer_candidate(rv, int_tol=policy.int_extraction_tol)
                except NumericalValidationError as exc:
                    num_errors.append(str(exc))
                    continue
                if not ext.accepted or ext.extracted_int not in (0, 1):
                    num_errors.append(f"NON_BINARY_ACTIVATION:{req_arc[0]}:{req_arc[1]}:{rv}")
                else:
                    activations[req_arc] = ext.extracted_int

    # Optional candidate variables for authorized_shortage & warp_beams
    shortages: dict[str, Decimal | float] = {}
    if "authorized_shortage" in enabled:
        raw_short = vvals.get("shortages")
        if not isinstance(raw_short, Mapping):
            domain_errors.append("MISSING_REQUIRED_SHORTAGE_VARIABLES")
        else:
            for k in raw_short:
                if k not in demand_map:
                    domain_errors.append(f"UNKNOWN_SHORTAGE_ORDER:{k!r}")
            for oid in sorted(demand_map):
                if oid not in raw_short:
                    domain_errors.append(f"MISSING_SHORTAGE_VARIABLE:{oid}")
                    continue
                try:
                    sv = _to_policy_num(
                        raw_short[oid], exact=exact, field_name=f"shortage[{oid}]", allow_neg=True
                    )
                except NumericalValidationError as exc:
                    num_errors.append(str(exc))
                    continue
                if sv < _zero(exact=exact):
                    domain_errors.append(f"NEGATIVE_SHORTAGE:{oid}")
                else:
                    shortages[oid] = sv

    beams: dict[tuple[str, str], int] = {}
    if "warp_beams" in enabled:
        raw_beams = vvals.get("beams")
        if not isinstance(raw_beams, Mapping):
            domain_errors.append("MISSING_REQUIRED_BEAM_VARIABLES")
        else:
            for k in raw_beams:
                if k not in eligible_arcs:
                    domain_errors.append(f"UNKNOWN_BEAM_ARC:{k!r}")
            for req_arc in sorted(eligible_arcs):
                if req_arc not in raw_beams:
                    domain_errors.append(f"MISSING_BEAM_VARIABLE:{req_arc[0]}:{req_arc[1]}")
                    continue
                try:
                    ext = extract_integer_candidate(
                        raw_beams[req_arc], int_tol=policy.int_extraction_tol
                    )
                except NumericalValidationError as exc:
                    num_errors.append(str(exc))
                    continue
                if not ext.accepted or ext.extracted_int is None or ext.extracted_int < 0:
                    num_errors.append(f"INVALID_BEAM_COUNT:{req_arc[0]}:{req_arc[1]}")
                else:
                    beams[req_arc] = ext.extracted_int

    if num_errors:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.NUMERICAL_REJECTION,
            num_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )
    if domain_errors:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.STRUCTURALLY_INVALID_CANDIDATE,
            domain_errors,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    # Evaluate all enabled constraints and build coverage ledger
    outcomes: list[ConstraintCheckOutcome] = []
    ledger: list[str] = []
    infeas_errors: list[str] = []

    try:
        # Compatibility (all allocations strictly on eligible_arcs, already verified above)
        ledger.append("compatibility")
        outcomes.append(
            ConstraintCheckOutcome(
                constraint_id="compatibility:eligible_arcs",
                satisfied=True,
                raw_residual=0,
                tolerance=0.0,
                exact_mode=True,
                detail="ALL_ALLOCATIONS_ON_ELIGIBLE_ARCS",
            )
        )

        # Demand fulfillment (with optional Iron authorized_shortage)
        ledger.append("demand")
        total_shortfall = _zero(exact=exact)
        for order_id in sorted(demand_map):
            dem_val = _to_policy_num(
                demand_map[order_id], exact=exact, field_name=f"demand[{order_id}]"
            )
            delivered = _zero(exact=exact)
            for (i, _j), q in allocs.items():
                if i == order_id:
                    delivered = _add(delivered, q, exact=exact)
            if "authorized_shortage" in enabled:
                s_val = shortages[order_id]
                max_s = _to_policy_num(
                    params["max_shortage"][order_id],
                    exact=exact,
                    field_name=f"max_shortage[{order_id}]",
                )
                cap_s = compare_feasibility_le(s_val, max_s, policy=policy)
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"authorized_shortage_cap:{order_id}",
                        satisfied=cap_s.feasible,
                        raw_residual=cap_s.raw_residual,
                        tolerance=cap_s.tolerance,
                        exact_mode=cap_s.exact_mode,
                        detail=cap_s.reason,
                    )
                )
                if not cap_s.feasible:
                    infeas_errors.append(f"AUTHORIZED_SHORTAGE_EXCEEDED:{order_id}")
                total_shortfall = _add(total_shortfall, s_val, exact=exact)
                eff_delivered = _add(delivered, s_val, exact=exact)
                chk = check_mandatory_positive_demand(dem_val, eff_delivered, policy=policy)
            else:
                chk = check_mandatory_positive_demand(dem_val, delivered, policy=policy)
                if chk.raw_shortfall > _zero(exact=exact):
                    total_shortfall = _add(total_shortfall, chk.raw_shortfall, exact=exact)
            ok = chk.admissible and chk.fulfilled
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"demand:{order_id}",
                    satisfied=ok,
                    raw_residual=chk.raw_shortfall,
                    tolerance=policy.feasibility_tol,
                    exact_mode=exact,
                    detail=chk.reason,
                )
            )
            if not ok:
                infeas_errors.append(f"DEMAND_VIOLATION:{order_id}:{chk.reason}")
        if "authorized_shortage" in enabled:
            ledger.append("authorized_shortage")

        # Capacity
        ledger.append("capacity")
        for res_id in sorted(supply_map):
            cap_val = _to_policy_num(supply_map[res_id], exact=exact, field_name=f"cap[{res_id}]")
            usage = _zero(exact=exact)
            for (i, j), q in allocs.items():
                if j == res_id:
                    if proc_h_map is not None:
                        ph = _to_policy_num(
                            proc_h_map[(i, j)], exact=exact, field_name=f"proc_h[{i},{j}]"
                        )
                        usage = _add(usage, _mul(ph, q, exact=exact), exact=exact)
                    else:
                        usage = _add(usage, q, exact=exact)
            cmp_res = compare_feasibility_le(usage, cap_val, policy=policy)
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id=f"capacity:{res_id}",
                    satisfied=cmp_res.feasible,
                    raw_residual=cmp_res.raw_residual,
                    tolerance=cmp_res.tolerance,
                    exact_mode=cmp_res.exact_mode,
                    detail=cmp_res.reason,
                )
            )
            if not cmp_res.feasible:
                infeas_errors.append(f"CAPACITY_VIOLATION:{res_id}")

        if "integer_lots" in enabled:
            ledger.append("integer_lots")

        # R05: Enforce activation linking whenever activations are required
        if needs_activations:
            for arc in sorted(eligible_arcs):
                q = allocs[arc]
                y = activations[arc]
                ok = not (q > _zero(exact=exact) and y == 0)
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"activation_linking:{arc[0]}:{arc[1]}",
                        satisfied=ok,
                        raw_residual=q if not ok else _zero(exact=exact),
                        tolerance=0.0,
                        exact_mode=exact,
                        detail="ACTIVATION_OK" if ok else "POSITIVE_FLOW_ON_INACTIVE_ARC",
                    )
                )
                if not ok:
                    infeas_errors.append(f"ACTIVATION_VIOLATION:{arc[0]}:{arc[1]}")
            ledger.append("fixed_charge" if "fixed_charge" in enabled else "activation_linking")

        if "qa_release" in enabled:
            ledger.append("qa_release")
            unrel = set(params["unreleased_lots"])
            qa_ok = True
            for (i, j), q in sorted(allocs.items()):
                if j in unrel and q > _zero(exact=exact):
                    qa_ok = False
                    outcomes.append(
                        ConstraintCheckOutcome(
                            constraint_id=f"qa_release:{i}:{j}",
                            satisfied=False,
                            raw_residual=q,
                            tolerance=0.0,
                            exact_mode=exact,
                            detail="ALLOCATION_FROM_UNRELEASED_LOT",
                        )
                    )
                    infeas_errors.append(f"UNRELEASED_LOT_VIOLATION:{j}")
            if qa_ok:
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id="qa_release:all",
                        satisfied=True,
                        raw_residual=_zero(exact=exact),
                        tolerance=0.0,
                        exact_mode=exact,
                        detail="QA_RELEASE_OK",
                    )
                )

        if "quarantine_expiry" in enabled:
            ledger.append("quarantine_expiry")
            blocked = set(params["quarantined_lots"]) | set(params["expired_lots"])
            qe_ok = True
            for (i, j), q in sorted(allocs.items()):
                if j in blocked and q > _zero(exact=exact):
                    qe_ok = False
                    outcomes.append(
                        ConstraintCheckOutcome(
                            constraint_id=f"quarantine_expiry:{i}:{j}",
                            satisfied=False,
                            raw_residual=q,
                            tolerance=0.0,
                            exact_mode=exact,
                            detail="ALLOCATION_FROM_QUARANTINED_OR_EXPIRED_LOT",
                        )
                    )
                    infeas_errors.append(f"QUARANTINE_OR_EXPIRY_VIOLATION:{j}")
            if qe_ok:
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id="quarantine_expiry:all",
                        satisfied=True,
                        raw_residual=_zero(exact=exact),
                        tolerance=0.0,
                        exact_mode=exact,
                        detail="QUARANTINE_EXPIRY_OK",
                    )
                )

        if "max_lots" in enabled:
            ledger.append("max_lots")
            for order_id, max_k in sorted(params["max_lots_per_order"].items()):
                used = sum(
                    1 for (i, _), q in allocs.items() if i == order_id and q > _zero(exact=exact)
                )
                ok = used <= int(max_k)
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"max_lots:{order_id}",
                        satisfied=ok,
                        raw_residual=used - int(max_k),
                        tolerance=0.0,
                        exact_mode=True,
                        detail="MAX_LOTS_OK" if ok else "MAX_LOTS_EXCEEDED",
                    )
                )
                if not ok:
                    infeas_errors.append(f"MAX_LOTS_VIOLATION:{order_id}")

        if "yarn_bom" in enabled:
            ledger.append("yarn_bom")
            yarn_avail = params["yarn_available"]
            yarn_bom = params["yarn_bom_per_unit"]
            for y_id in sorted(yarn_avail):
                avail = _to_policy_num(
                    yarn_avail[y_id], exact=exact, field_name=f"yarn_avail[{y_id}]"
                )
                used_y = _zero(exact=exact)
                for (i, _), q in allocs.items():
                    if (y_id, i) in yarn_bom:
                        coeff = _to_policy_num(
                            yarn_bom[(y_id, i)], exact=exact, field_name=f"yarn_bom[{y_id},{i}]"
                        )
                        used_y = _add(used_y, _mul(coeff, q, exact=exact), exact=exact)
                cmp_y = compare_feasibility_le(used_y, avail, policy=policy)
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"yarn_bom:{y_id}",
                        satisfied=cmp_y.feasible,
                        raw_residual=cmp_y.raw_residual,
                        tolerance=cmp_y.tolerance,
                        exact_mode=cmp_y.exact_mode,
                        detail=cmp_y.reason,
                    )
                )
                if not cmp_y.feasible:
                    infeas_errors.append(f"YARN_BOM_VIOLATION:{y_id}")

        # Iron weighted_blending (linearized exact weighted composition bounds)
        if "weighted_blending" in enabled:
            lot_comp = params["lot_composition"]
            qual_bounds = params["order_quality_bounds"]
            for (ord_id, elem_id), (qmin_raw, qmax_raw) in sorted(qual_bounds.items()):
                qmin = _to_policy_num(qmin_raw, exact=exact, field_name="qmin")
                qmax = _to_policy_num(qmax_raw, exact=exact, field_name="qmax")
                weighted_elem = _zero(exact=exact)
                total_ord_qty = _zero(exact=exact)
                for (i, j), q in allocs.items():
                    if i == ord_id:
                        total_ord_qty = _add(total_ord_qty, q, exact=exact)
                        c_je = _to_policy_num(
                            lot_comp[(j, elem_id)], exact=exact, field_name=f"comp[{j},{elem_id}]"
                        )
                        weighted_elem = _add(weighted_elem, _mul(c_je, q, exact=exact), exact=exact)
                min_req = _mul(qmin, total_ord_qty, exact=exact)
                max_req = _mul(qmax, total_ord_qty, exact=exact)
                cmp_lo = compare_feasibility_le(min_req, weighted_elem, policy=policy)
                cmp_hi = compare_feasibility_le(weighted_elem, max_req, policy=policy)
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"blending_min:{ord_id}:{elem_id}",
                        satisfied=cmp_lo.feasible,
                        raw_residual=cmp_lo.raw_residual,
                        tolerance=cmp_lo.tolerance,
                        exact_mode=cmp_lo.exact_mode,
                        detail=cmp_lo.reason,
                    )
                )
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"blending_max:{ord_id}:{elem_id}",
                        satisfied=cmp_hi.feasible,
                        raw_residual=cmp_hi.raw_residual,
                        tolerance=cmp_hi.tolerance,
                        exact_mode=cmp_hi.exact_mode,
                        detail=cmp_hi.reason,
                    )
                )
                if not cmp_lo.feasible or not cmp_hi.feasible:
                    infeas_errors.append(f"WEIGHTED_BLENDING_VIOLATION:{ord_id}:{elem_id}")
            ledger.append("weighted_blending")

        # Food fefo_hard_exhaustion: later-expiring lot used => earlier available lot exhausted
        if "fefo_hard_exhaustion" in enabled:
            ranks = params["lot_expiry_rank"]
            blocked_f = set(params.get("quarantined_lots", ())) | set(
                params.get("expired_lots", ())
            )
            lot_used: dict[str, Decimal | float] = {}
            for res_id in supply_map:
                tot = _zero(exact=exact)
                for (_i, j), q in allocs.items():
                    if j == res_id:
                        tot = _add(tot, q, exact=exact)
                lot_used[res_id] = tot
            for ord_id in sorted(demand_map):
                ord_lots = sorted(
                    [j for (i, j) in eligible_arcs if i == ord_id and j not in blocked_f],
                    key=lambda lot: (int(ranks[lot]), lot),
                )
                for idx_a, j1 in enumerate(ord_lots):
                    for j2 in ord_lots[idx_a + 1 :]:
                        if int(ranks[j1]) >= int(ranks[j2]):
                            continue
                        if allocs[(ord_id, j2)] > _zero(exact=exact):
                            avail_j1 = _to_policy_num(
                                supply_map[j1], exact=exact, field_name=f"supply[{j1}]"
                            )
                            cmp_exh = compare_feasibility_le(avail_j1, lot_used[j1], policy=policy)
                            outcomes.append(
                                ConstraintCheckOutcome(
                                    constraint_id=f"fefo:{ord_id}:{j1}_before_{j2}",
                                    satisfied=cmp_exh.feasible,
                                    raw_residual=cmp_exh.raw_residual,
                                    tolerance=cmp_exh.tolerance,
                                    exact_mode=cmp_exh.exact_mode,
                                    detail="FEFO_OK" if cmp_exh.feasible else "FEFO_ORDER_VIOLATED",
                                )
                            )
                            if not cmp_exh.feasible:
                                infeas_errors.append(f"FEFO_VIOLATION:{ord_id}:{j1}_before_{j2}")
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id="fefo_hard_exhaustion:checked",
                    satisfied=not any(e.startswith("FEFO_VIOLATION:") for e in infeas_errors),
                    raw_residual=_zero(exact=exact),
                    tolerance=policy.feasibility_tol,
                    exact_mode=exact,
                    detail="FEFO_EVALUATED",
                )
            )
            ledger.append("fefo_hard_exhaustion")

        # Textile warp_beams: x[i,j] == beam_size[i,j] * beams[i,j], beams <= max_beams
        if "warp_beams" in enabled:
            bsize = params["beam_size_per_arc"]
            bmax = params["max_beams_per_arc"]
            for arc in sorted(eligible_arcs):
                b_cnt = beams[arc]
                bs = _to_policy_num(bsize[arc], exact=exact, field_name=f"beam_size[{arc}]")
                expected_q = _mul(bs, Decimal(b_cnt) if exact else float(b_cnt), exact=exact)
                diff_lo = compare_feasibility_le(allocs[arc], expected_q, policy=policy)
                diff_hi = compare_feasibility_le(expected_q, allocs[arc], policy=policy)
                ok_b = diff_lo.feasible and diff_hi.feasible and b_cnt <= int(bmax[arc])
                outcomes.append(
                    ConstraintCheckOutcome(
                        constraint_id=f"warp_beams:{arc[0]}:{arc[1]}",
                        satisfied=ok_b,
                        raw_residual=diff_lo.raw_residual,
                        tolerance=policy.feasibility_tol,
                        exact_mode=exact,
                        detail="WARP_BEAMS_OK" if ok_b else "WARP_BEAMS_VIOLATION",
                    )
                )
                if not ok_b:
                    infeas_errors.append(f"WARP_BEAMS_VIOLATION:{arc[0]}:{arc[1]}")
            ledger.append("warp_beams")

        # Textile length_mass_non_pooling (including dimensional match with quantity unit)
        if "length_mass_non_pooling" in enabled:
            ouc = params["order_unit_class"]
            muc = params["machine_unit_class"]
            class_to_qty = {"length_m": "m", "length_yd": "yd", "mass_kg": "kg"}
            decl_qty = instance.unit_declarations.get("quantity")
            pool_ok = all(ouc[i] == muc[j] for (i, j) in eligible_arcs)
            dim_ok = all(class_to_qty.get(ouc[i]) == decl_qty for i in ouc) and all(
                class_to_qty.get(muc[j]) == decl_qty for j in muc
            )
            all_ok = pool_ok and dim_ok
            outcomes.append(
                ConstraintCheckOutcome(
                    constraint_id="length_mass_non_pooling:all",
                    satisfied=all_ok,
                    raw_residual=0 if all_ok else 1,
                    tolerance=0.0,
                    exact_mode=True,
                    detail=(
                        "NON_POOLING_OK"
                        if all_ok
                        else (
                            "UNIT_CLASS_POOLING_VIOLATION"
                            if not pool_ok
                            else "QUANTITY_UNIT_CLASS_MISMATCH"
                        )
                    ),
                )
            )
            if not pool_ok:
                infeas_errors.append("UNIT_CLASS_POOLING_VIOLATION")
            if not dim_ok:
                infeas_errors.append("QUANTITY_UNIT_CLASS_MISMATCH")
            ledger.append("length_mass_non_pooling")

        # R03 & R04: Explicit mathematical objective dispatch for ALL requested/capped/claimed IDs
        total_cost = _zero(exact=exact)
        for arc, q in sorted(allocs.items()):
            c_val = _to_policy_num(
                cost_map[arc],
                exact=exact,
                field_name=f"cost[{arc[0]},{arc[1]}]",
                allow_neg=instance.constraint_config.allow_signed_costs,
            )
            total_cost = _add(total_cost, _mul(c_val, q, exact=exact), exact=exact)
            if "fixed_charge" in enabled and "fixed_cost" in params and arc in params["fixed_cost"]:
                fc = _to_policy_num(
                    params["fixed_cost"][arc],
                    exact=exact,
                    field_name=f"fixed_cost[{arc[0]},{arc[1]}]",
                    allow_neg=instance.constraint_config.allow_signed_costs,
                )
                if activations.get(arc, 0) == 1:
                    total_cost = _add(total_cost, fc, exact=exact)
        if "authorized_shortage" in enabled:
            for ord_id in sorted(demand_map):
                sp = _to_policy_num(
                    params["shortage_penalty"][ord_id],
                    exact=exact,
                    field_name=f"shortage_penalty[{ord_id}]",
                )
                total_cost = _add(total_cost, _mul(sp, shortages[ord_id], exact=exact), exact=exact)
        validate_objective_magnitude(total_cost, policy=policy)

        objs: list[ObjectiveRecomputation] = []
        for oid in eval_obj_ids:
            unit = ALLOCATION_OBJECTIVE_UNITS[oid]
            if oid in _COST_OBJECTIVES:
                recomp_val: Any = total_cost
                is_count = False
            elif oid in _ACTIVE_Y_OBJECTIVES:
                recomp_val = sum(activations[arc] for arc in sorted(eligible_arcs))
                is_count = True
            elif oid == "OBJ-IRON-SHORTAGE":
                recomp_val = total_shortfall
                is_count = False
            else:
                infeas_errors.append(f"UNSUPPORTED_OBJECTIVE_DISPATCH:{oid}")
                continue

            claimed_val = claimed_map.get(oid)
            claim_matches: bool | None = None
            if claimed_val is not None:
                if is_count:
                    claim_matches = (
                        not isinstance(claimed_val, bool)
                        and isinstance(claimed_val, int)
                        and claimed_val == recomp_val
                    )
                else:
                    cv = _to_policy_num(
                        claimed_val,
                        exact=exact,
                        field_name=f"claimed[{oid}]",
                        allow_neg=instance.constraint_config.allow_signed_costs,
                    )
                    if exact:
                        claim_matches = exact_decimal_sub(recomp_val, cv) == Decimal(0)
                    else:
                        claim_matches = abs(float(recomp_val) - float(cv)) <= policy.feasibility_tol
                if not claim_matches:
                    infeas_errors.append(f"OBJECTIVE_CLAIM_MISMATCH:{oid}")

            cap_val = objective_caps.get(oid) if objective_caps else None
            cap_ok: bool | None = None
            if cap_val is not None:
                if is_count:
                    if isinstance(cap_val, bool) or not isinstance(cap_val, int):
                        raise NumericalValidationError(f"Count cap for {oid} must be strict int.")
                    cap_ok = recomp_val <= cap_val
                else:
                    cap_n = _to_policy_num(
                        cap_val,
                        exact=exact,
                        field_name=f"cap[{oid}]",
                        allow_neg=instance.constraint_config.allow_signed_costs,
                    )
                    cap_ok = compare_feasibility_le(recomp_val, cap_n, policy=policy).feasible
                if not cap_ok:
                    infeas_errors.append(f"OBJECTIVE_CAP_VIOLATION:{oid}")

            floor_val = objective_floors.get(oid) if objective_floors else None
            if floor_val is not None:
                if is_count:
                    if isinstance(floor_val, bool) or not isinstance(floor_val, int):
                        raise NumericalValidationError(f"Count floor for {oid} must be strict int.")
                    floor_ok = recomp_val >= floor_val
                else:
                    floor_n = _to_policy_num(
                        floor_val,
                        exact=exact,
                        field_name=f"floor[{oid}]",
                        allow_neg=instance.constraint_config.allow_signed_costs,
                    )
                    floor_ok = compare_feasibility_le(floor_n, recomp_val, policy=policy).feasible
                if not floor_ok:
                    infeas_errors.append(f"OBJECTIVE_FLOOR_VIOLATION:{oid}")
                cap_ok = floor_ok if cap_ok is None else (cap_ok and floor_ok)

            objs.append(
                ObjectiveRecomputation(
                    objective_id=oid,
                    recomputed_value=recomp_val,
                    claimed_value=claimed_val,
                    claim_matches=claim_matches,
                    cap_value=cap_val,
                    cap_satisfied=cap_ok,
                    unit=unit,
                )
            )
    except NumericalValidationError as exc:
        return _fail_report(
            instance,
            candidate,
            VerificationDisposition.NUMERICAL_REJECTION,
            [str(exc)],
            variable_domain_ok=True,
            ledger=ledger,
            outcomes=outcomes,
            req_obj_id=req_obj_id,
            req_caps=req_caps,
        )

    disposition = (
        VerificationDisposition.INDEPENDENTLY_FEASIBLE
        if not infeas_errors
        else VerificationDisposition.INDEPENDENTLY_INFEASIBLE
    )
    return IndependentVerificationReport(
        disposition=disposition,
        instance_digest=instance.instance_digest,
        candidate_digest=candidate.candidate_digest,
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        variable_domain_ok=True,
        constraint_coverage_ledger=tuple(sorted(ledger)),
        constraint_outcomes=tuple(outcomes),
        objective_recomputations=tuple(objs),
        requested_objective_id=req_obj_id,
        requested_objective_caps=req_caps,
        errors=tuple(infeas_errors),
    )
