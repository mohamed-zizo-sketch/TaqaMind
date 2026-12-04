"""Finite-Scenario Robust Optimization Authority & Independent Verifier (OR-WP07).

Closes OR-WP06 Mandatory Robust Integrity Entry Gate (F01, F02, F03, R04) and
bounded parity checks:
- F01: Preserves and validates extracted epigraph variable `z_val` against every
  independently recomputed scenario objective/regret AND against `native_objective`;
  requires tightness for `NATIVE_OPTIMAL` while distinguishing valid loose epigraph
  incumbent bounds (`FEASIBLE_INCUMBENT_ONLY`) without claiming optimality.
- F02: Enforces single-objective native claim, minimization lower bound,
  nonnegative finite `mip_rel_gap`, gap-vs-bound consistency, configured tolerance,
  and solver LP/MILP capability admission parity.
- F03: Separates host-controlled authoritative scenario reference optima
  (`AuthoritativeEvidenceStore` + `TrustedScenarioReferenceEvidence`) from raw
  caller-supplied diagnostic reference numbers; untrusted raw numbers never
  establish authoritative minimax regret verification or publication.
- R04: Admits ONLY `SOLVER_PROVEN_OPTIMAL` references as `usable_for_exact_regret`.
  Withholds approximate `OPTIMAL_WITHIN_TOLERANCE` references by default, or when
  explicitly opted-in with verified finite dual lower bounds `l_s <= u_s`, computes
  mathematically justified regret intervals `[f_s(x) - u_s, f_s(x) - l_s]` without
  inventing error bounds or claiming exact optimality.
- Section 8 Parity: Rechecks remaining campaign wall-clock time AFTER epigraph
  compilation and BEFORE native solver invocation; tracks simulated fault provenance.
"""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any
from uuid import uuid4

from .allocation_verifier import ALLOCATION_OBJECTIVE_UNITS, verify_allocation_candidate
from .attestation import build_effective_solver_policy
from .campaign_contracts import (
    CampaignResourceBudget,
    CampaignStatus,
    OptimalityQualification,
    ReferenceOptimumAuthorityMode,
    RobustMode,
    RobustOptimizationResult,
    RobustVerificationReport,
    ScenarioCompatibilityReport,
    ScenarioEvaluationRecord,
    ScenarioReferenceOptimumRecord,
    TrustedScenarioReferenceEvidence,
)
from .compiler import (
    MAX_COMPILED_CONSTRAINTS,
    MAX_COMPILED_NONZEROS,
    MAX_COMPILED_VARIABLES,
    CompilationError,
    _safe_float,
)
from .contracts import (
    CandidateExtractionStatus,
    IndependentVerificationStatus,
    MathFamily,
    NativeTerminationStatus,
    NumericalPolicyDescriptor,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationExecutionRequest,
    OptimizationInstance,
    RequestAdmissionStatus,
    ResultPublicationStatus,
    ScenarioDefinition,
    SolverConfigurationDescriptor,
)
from .evidence_authority import AuthoritativeEvidenceError, AuthoritativeEvidenceStore
from .execution import (
    CandidateExtractionError,
    _check_native_objective_and_bound,
    _float_to_exact_decimal,
    execute_optimization_request,
)
from .execution_contracts import (
    CompiledLinearModel,
    ExecutionDisposition,
    OptimizationExecutionReceipt,
    RawNativeOutcome,
)
from .highs_adapter import SciPyHiGHSAdapter, SolverAdapter
from .multi_objective import classify_optimality_qualification
from .numerical import (
    NumericalValidationError,
    exact_decimal_sub,
    extract_integer_candidate,
    validate_exact_decimal,
    validate_finite_real,
)
from .registry import OptimizationRegistry
from .validation import validate_instance_admission
from .verification_contracts import CandidateSolution, VerificationDisposition

_EXACT_ALLOC_POLICIES = {
    NumericalPolicyId.DEC_1E12_1E18_EXACT,
    NumericalPolicyId.IRON_KL_EXACT,
}
_ACTIVE_Y_OBJECTIVES = {"OBJ-P01-ACTIVE-Y", "OBJ-FOOD-ACTIVE-ARCS"}
_SHORTAGE_OBJECTIVES = {"OBJ-IRON-SHORTAGE"}
_SUPPORTED_ROBUST_ALLOC_OBJECTIVES = {
    "OBJ-P01-COST",
    "OBJ-IRON-TRANSFER-COST",
    "OBJ-IRON-SHORTAGE",
    "OBJ-FOOD-ALLOC-COST",
    "OBJ-P01-ACTIVE-Y",
    "OBJ-FOOD-ACTIVE-ARCS",
}
_SUPPORTED_LINEAR_SOLVERS = {"SciPy_HiGHS", "HiGHS_LP", "HiGHS_MILP"}


def _extract_scenario_id(inst: OptimizationInstance, idx: int) -> str:
    return inst.scenario_id if inst.scenario_id is not None else inst.instance_id


def validate_scenario_compatibility(
    registry: OptimizationRegistry,
    scenario_instances: Sequence[OptimizationInstance],
    objective_spec: ObjectiveSpecification,
    *,
    parent_instance: OptimizationInstance | None = None,
    scenario_definitions: Mapping[str, ScenarioDefinition] | None = None,
    max_scenarios: int | None = None,
) -> tuple[ScenarioCompatibilityReport, bool]:
    """Verify strict shared-decision & dimensional compatibility across scenarios."""
    errors: list[str] = []
    unsupported = False

    if not scenario_instances:
        return (
            ScenarioCompatibilityReport(compatible=False, errors=("EMPTY_SCENARIO_SET",)),
            False,
        )
    if max_scenarios is not None and len(scenario_instances) > max_scenarios:
        return (
            ScenarioCompatibilityReport(
                compatible=False,
                errors=(
                    f"SCENARIO_COUNT_EXCEEDS_BUDGET:{len(scenario_instances)}>{max_scenarios}",
                ),
            ),
            False,
        )

    scenario_ids: list[str] = []
    seen_sids: set[str] = set()
    first = scenario_instances[0]
    first_form = registry.get_formulation(first.formulation_id, first.formulation_version)
    if first_form is None:
        return (
            ScenarioCompatibilityReport(
                compatible=False,
                errors=(
                    f"UNREGISTERED_FORMULATION:{first.formulation_id}@{first.formulation_version}",
                ),
            ),
            True,
        )

    if first_form.family == MathFamily.SCHEDULING:
        sids = tuple(_extract_scenario_id(s, i) for i, s in enumerate(scenario_instances))
        return (
            ScenarioCompatibilityReport(
                compatible=False,
                formulation_id=first.formulation_id,
                formulation_version=first.formulation_version,
                scenario_ids=sids,
                errors=(
                    "ROBUST_SCHEDULING_UNSUPPORTED:"
                    "fixed_start_vs_adaptive_sequence_not_authorized_in_wp06",
                ),
            ),
            True,
        )

    if objective_spec.sense != "minimize":
        errors.append(f"ROBUST_OBJECTIVE_SENSE_UNSUPPORTED:{objective_spec.sense}")
        unsupported = True
    if objective_spec.objective_id not in _SUPPORTED_ROBUST_ALLOC_OBJECTIVES:
        errors.append(f"UNSUPPORTED_ROBUST_OBJECTIVE:{objective_spec.objective_id}")
        unsupported = True
    elif objective_spec.unit != ALLOCATION_OBJECTIVE_UNITS.get(objective_spec.objective_id):
        errors.append(
            f"ROBUST_OBJECTIVE_UNIT_MISMATCH:{objective_spec.objective_id}:"
            f"{objective_spec.unit}!={ALLOCATION_OBJECTIVE_UNITS.get(objective_spec.objective_id)}"
        )
        unsupported = True

    ref_arcs: tuple[tuple[str, str], ...] | None = None
    ref_orders: tuple[str, ...] | None = None

    for idx, s_inst in enumerate(scenario_instances):
        sid = _extract_scenario_id(s_inst, idx)
        if sid in seen_sids:
            errors.append(f"DUPLICATE_SCENARIO_ID:{sid}")
        seen_sids.add(sid)
        scenario_ids.append(sid)

        s_def = scenario_definitions.get(sid) if scenario_definitions is not None else None
        adm = validate_instance_admission(
            registry,
            s_inst,
            objective_spec=objective_spec,
            scenario=s_def,
            parent_instance=parent_instance,
        )
        if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY:
            unsupported = True
            errors.extend(f"{sid}:{e}" for e in adm.errors)
            continue
        if adm.status != RequestAdmissionStatus.ADMITTED:
            errors.extend(f"{sid}:{e}" for e in adm.errors)
            continue

        if (
            s_inst.formulation_id != first.formulation_id
            or s_inst.formulation_version != first.formulation_version
        ):
            errors.append(f"SCENARIO_FORMULATION_MISMATCH:{sid}")
        if s_inst.numerical_policy_id != first.numerical_policy_id:
            errors.append(f"SCENARIO_NUMERICAL_POLICY_MISMATCH:{sid}")
        if dict(s_inst.unit_declarations) != dict(first.unit_declarations):
            errors.append(f"SCENARIO_UNIT_DECLARATION_MISMATCH:{sid}")
        if s_inst.constraint_config != first.constraint_config:
            errors.append(f"SCENARIO_CONSTRAINT_CONFIG_MISMATCH:{sid}")

        params = s_inst.parameters
        arcs_s = tuple(sorted(params["eligible_arcs"]))
        demand_map_s = params.get("orders_demand", params.get("demands", {}))
        orders_s = tuple(sorted(demand_map_s.keys()))
        if ref_arcs is None:
            ref_arcs = arcs_s
            ref_orders = orders_s
        else:
            if arcs_s != ref_arcs:
                errors.append(f"SCENARIO_DECISION_DOMAIN_ARCS_MISMATCH:{sid}")
            if orders_s != ref_orders:
                errors.append(f"SCENARIO_DECISION_DOMAIN_ORDERS_MISMATCH:{sid}")

    report = ScenarioCompatibilityReport(
        compatible=(len(errors) == 0),
        formulation_id=first.formulation_id,
        formulation_version=first.formulation_version,
        scenario_ids=tuple(scenario_ids),
        shared_decision_arcs=ref_arcs or (),
        shared_orders=ref_orders or (),
        errors=tuple(errors),
    )
    return report, unsupported


def compile_robust_allocation_epigraph(
    registry: OptimizationRegistry,
    scenario_instances: Sequence[OptimizationInstance],
    objective_spec: ObjectiveSpecification,
    mode: RobustMode,
    *,
    reference_optima: Mapping[str, Decimal | int | float] | None = None,
    parent_instance: OptimizationInstance | None = None,
    scenario_definitions: Mapping[str, ScenarioDefinition] | None = None,
) -> CompiledLinearModel:
    """Compile a shared-decision finite-scenario minimax / minimax-regret LP/MILP."""
    compat, is_unsup = validate_scenario_compatibility(
        registry,
        scenario_instances,
        objective_spec,
        parent_instance=parent_instance,
        scenario_definitions=scenario_definitions,
    )
    if not compat.compatible:
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY" if is_unsup else "INVALID_REQUEST",
            ";".join(compat.errors),
        )

    if mode == RobustMode.MINIMAX_REGRET:
        if reference_optima is None:
            raise CompilationError("INVALID_REQUEST", "MINIMAX_REGRET requires reference_optima.")
        for sid in compat.scenario_ids:
            if sid not in reference_optima:
                raise CompilationError("INVALID_REQUEST", f"Missing reference optimum for {sid}.")

    first = scenario_instances[0]
    enabled = set(first.constraint_config.enabled_constraints)
    oid = objective_spec.objective_id
    arcs = list(compat.shared_decision_arcs)
    orders = list(compat.shared_orders)

    needs_activations = (
        ("fixed_charge" in enabled)
        or ("max_lots" in enabled)
        or ("fefo_hard_exhaustion" in enabled)
        or (oid in _ACTIVE_Y_OBJECTIVES)
    )
    has_shortage = "authorized_shortage" in enabled
    if oid in _SHORTAGE_OBJECTIVES and not has_shortage:
        raise CompilationError(
            "INVALID_REQUEST", "OBJ-IRON-SHORTAGE requires authorized_shortage enabled."
        )
    has_beams = "warp_beams" in enabled
    is_int_lots = "integer_lots" in enabled

    per_scn_ub: list[dict[tuple[str, str], float]] = []
    shared_ub: dict[tuple[str, str], float] = {a: math.inf for a in arcs}
    shared_short_ub: dict[str, float] = {o: math.inf for o in orders}
    shared_beam_ub: dict[tuple[str, str], float] = {a: math.inf for a in arcs}

    for s_inst in scenario_instances:
        params = s_inst.parameters
        demand_map = params.get("orders_demand", params.get("demands", {}))
        supply_map = params.get(
            "machines_capacity_h", params.get("lots_supply", params.get("lots_available", {}))
        )
        proc_h_map = params.get("proc_h_per_unit")
        blocked_lots: set[str] = set()
        if "qa_release" in enabled:
            blocked_lots |= set(params["unreleased_lots"])
        if "quarantine_expiry" in enabled:
            blocked_lots |= set(params["quarantined_lots"]) | set(params["expired_lots"])

        scn_ub: dict[tuple[str, str], float] = {}
        for i, j in arcs:
            dem_f = _safe_float(demand_map[i], f"demand[{i}]")
            cap_f = _safe_float(supply_map[j], f"supply[{j}]")
            if j in blocked_lots:
                ub = 0.0
            elif proc_h_map is not None:
                ph_f = _safe_float(proc_h_map[(i, j)], f"proc_h[{i},{j}]")
                ub = min(dem_f, cap_f / ph_f) if ph_f > 0.0 else dem_f
            else:
                ub = min(dem_f, cap_f)
            if is_int_lots:
                ub = float(math.floor(ub + 1e-12))
            scn_ub[(i, j)] = ub
            shared_ub[(i, j)] = min(shared_ub[(i, j)], ub)
        per_scn_ub.append(scn_ub)

        if has_shortage:
            for o in orders:
                shared_short_ub[o] = min(
                    shared_short_ub[o],
                    _safe_float(params["max_shortage"][o], f"max_short[{o}]"),
                )
        if has_beams:
            for a in arcs:
                shared_beam_ub[a] = min(
                    shared_beam_ub[a],
                    float(int(params["max_beams_per_arc"][a])),
                )

    var_names: list[str] = []
    var_kinds: list[str] = []
    var_lb: list[float] = []
    var_ub: list[float] = []
    obj_coeffs: list[float] = []

    arc_to_xidx: dict[tuple[str, str], int] = {}
    arc_to_yidx: dict[tuple[str, str], int] = {}
    arc_to_bidx: dict[tuple[str, str], int] = {}
    ord_to_sidx: dict[str, int] = {}

    for i, j in arcs:
        arc_to_xidx[(i, j)] = len(var_names)
        var_names.append(f"alloc:{i}:{j}")
        var_kinds.append("integer" if is_int_lots else "continuous")
        var_lb.append(0.0)
        var_ub.append(shared_ub[(i, j)])
        obj_coeffs.append(0.0)

    if needs_activations:
        for i, j in arcs:
            arc_to_yidx[(i, j)] = len(var_names)
            var_names.append(f"act:{i}:{j}")
            var_kinds.append("binary")
            var_lb.append(0.0)
            var_ub.append(1.0)
            obj_coeffs.append(0.0)

    if has_shortage:
        for o in orders:
            ord_to_sidx[o] = len(var_names)
            var_names.append(f"short:{o}")
            var_kinds.append("continuous")
            var_lb.append(0.0)
            var_ub.append(shared_short_ub[o])
            obj_coeffs.append(0.0)

    if has_beams:
        for i, j in arcs:
            arc_to_bidx[(i, j)] = len(var_names)
            var_names.append(f"beam:{i}:{j}")
            var_kinds.append("integer")
            var_lb.append(0.0)
            var_ub.append(shared_beam_ub[(i, j)])
            obj_coeffs.append(0.0)

    z_idx = len(var_names)
    var_names.append("z_robust")
    var_kinds.append("continuous")
    var_lb.append(-math.inf)
    var_ub.append(math.inf)
    obj_coeffs.append(1.0)

    con_names: list[str] = []
    triplets: list[tuple[int, int, float]] = []
    con_lb: list[float] = []
    con_ub: list[float] = []

    for s_idx, (sid, s_inst) in enumerate(
        zip(compat.scenario_ids, scenario_instances, strict=True)
    ):
        params = s_inst.parameters
        demand_map = params.get("orders_demand", params.get("demands", {}))
        supply_map = params.get(
            "machines_capacity_h", params.get("lots_supply", params.get("lots_available", {}))
        )
        proc_h_map = params.get("proc_h_per_unit")
        cost_map = params.get("var_cost_per_unit", params.get("unit_costs", {}))
        scn_ub = per_scn_ub[s_idx]

        blocked_lots = set()
        if "qa_release" in enabled:
            blocked_lots |= set(params["unreleased_lots"])
        if "quarantine_expiry" in enabled:
            blocked_lots |= set(params["quarantined_lots"]) | set(params["expired_lots"])

        for order_id in orders:
            row = len(con_names)
            con_names.append(f"{sid}:demand:{order_id}")
            dem_f = _safe_float(demand_map[order_id], f"{sid}.demand[{order_id}]")
            con_lb.append(dem_f)
            con_ub.append(dem_f)
            for i, j in arcs:
                if i == order_id:
                    triplets.append((row, arc_to_xidx[(i, j)], 1.0))
            if has_shortage:
                triplets.append((row, ord_to_sidx[order_id], 1.0))

        for res_id in sorted(supply_map):
            row = len(con_names)
            con_names.append(f"{sid}:capacity:{res_id}")
            cap_f = _safe_float(supply_map[res_id], f"{sid}.supply[{res_id}]")
            con_lb.append(-math.inf)
            con_ub.append(cap_f)
            for i, j in arcs:
                if j == res_id:
                    coeff = (
                        _safe_float(proc_h_map[(i, j)], f"{sid}.proc_h[{i},{j}]")
                        if proc_h_map is not None
                        else 1.0
                    )
                    triplets.append((row, arc_to_xidx[(i, j)], coeff))

        if needs_activations:
            for i, j in arcs:
                row = len(con_names)
                con_names.append(f"{sid}:link:{i}:{j}")
                con_lb.append(-math.inf)
                con_ub.append(0.0)
                triplets.append((row, arc_to_xidx[(i, j)], 1.0))
                triplets.append((row, arc_to_yidx[(i, j)], -scn_ub[(i, j)]))

        if "max_lots" in enabled:
            for order_id, max_k in sorted(params["max_lots_per_order"].items()):
                row = len(con_names)
                con_names.append(f"{sid}:max_lots:{order_id}")
                con_lb.append(-math.inf)
                con_ub.append(float(int(max_k)))
                for i, j in arcs:
                    if i == order_id:
                        triplets.append((row, arc_to_yidx[(i, j)], 1.0))

        if "yarn_bom" in enabled:
            yarn_avail = params["yarn_available"]
            yarn_bom = params["yarn_bom_per_unit"]
            for yid in sorted(yarn_avail):
                row = len(con_names)
                con_names.append(f"{sid}:yarn_bom:{yid}")
                con_lb.append(-math.inf)
                con_ub.append(_safe_float(yarn_avail[yid], f"{sid}.yarn_avail[{yid}]"))
                for i, j in arcs:
                    if (yid, i) in yarn_bom:
                        coeff = _safe_float(yarn_bom[(yid, i)], f"{sid}.yarn_bom[{yid},{i}]")
                        triplets.append((row, arc_to_xidx[(i, j)], coeff))

        if "weighted_blending" in enabled:
            lot_comp = params["lot_composition"]
            for (ord_id, elem_id), (qmin_r, qmax_r) in sorted(
                params["order_quality_bounds"].items()
            ):
                qmin = _safe_float(qmin_r, f"{sid}.qmin")
                qmax = _safe_float(qmax_r, f"{sid}.qmax")
                r_lo = len(con_names)
                con_names.append(f"{sid}:blend_min:{ord_id}:{elem_id}")
                con_lb.append(0.0)
                con_ub.append(math.inf)
                r_hi = len(con_names)
                con_names.append(f"{sid}:blend_max:{ord_id}:{elem_id}")
                con_lb.append(-math.inf)
                con_ub.append(0.0)
                for i, j in arcs:
                    if i == ord_id:
                        c_je = _safe_float(lot_comp[(j, elem_id)], f"{sid}.comp[{j},{elem_id}]")
                        triplets.append((r_lo, arc_to_xidx[(i, j)], c_je - qmin))
                        triplets.append((r_hi, arc_to_xidx[(i, j)], c_je - qmax))

        if "fefo_hard_exhaustion" in enabled:
            ranks = params["lot_expiry_rank"]
            for order_id in orders:
                ord_lots = sorted(
                    [j for (i, j) in arcs if i == order_id and j not in blocked_lots],
                    key=lambda lot: (int(ranks[lot]), lot),
                )
                for idx_a, j1 in enumerate(ord_lots):
                    for j2 in ord_lots[idx_a + 1 :]:
                        if int(ranks[j1]) >= int(ranks[j2]):
                            continue
                        row = len(con_names)
                        con_names.append(f"{sid}:fefo:{order_id}:{j1}:{j2}")
                        con_lb.append(-math.inf)
                        con_ub.append(0.0)
                        triplets.append(
                            (
                                row,
                                arc_to_yidx[(order_id, j2)],
                                _safe_float(supply_map[j1], f"{sid}.s[{j1}]"),
                            )
                        )
                        for k_ord, k_lot in arcs:
                            if k_lot == j1:
                                triplets.append((row, arc_to_xidx[(k_ord, k_lot)], -1.0))

        if has_beams:
            for i, j in arcs:
                row = len(con_names)
                con_names.append(f"{sid}:beam_link:{i}:{j}")
                con_lb.append(0.0)
                con_ub.append(0.0)
                bs_f = _safe_float(params["beam_size_per_arc"][(i, j)], f"{sid}.bs[{i},{j}]")
                triplets.append((row, arc_to_xidx[(i, j)], 1.0))
                triplets.append((row, arc_to_bidx[(i, j)], -bs_f))

        epi_row = len(con_names)
        con_names.append(f"{sid}:epigraph")
        con_lb.append(-math.inf)
        rhs = (
            _safe_float(reference_optima[sid], f"ref_opt[{sid}]")
            if (mode == RobustMode.MINIMAX_REGRET and reference_optima is not None)
            else 0.0
        )
        con_ub.append(rhs)
        triplets.append((epi_row, z_idx, -1.0))

        fixed_cost_map = params.get("fixed_cost", {})
        if oid in _ACTIVE_Y_OBJECTIVES:
            for arc in arcs:
                triplets.append((epi_row, arc_to_yidx[arc], 1.0))
        elif oid in _SHORTAGE_OBJECTIVES:
            for order_id in orders:
                triplets.append((epi_row, ord_to_sidx[order_id], 1.0))
        else:
            for arc in arcs:
                triplets.append(
                    (epi_row, arc_to_xidx[arc], _safe_float(cost_map[arc], f"{sid}.c[{arc}]"))
                )
                if "fixed_charge" in enabled and arc in fixed_cost_map:
                    triplets.append(
                        (
                            epi_row,
                            arc_to_yidx[arc],
                            _safe_float(fixed_cost_map[arc], f"{sid}.fc[{arc}]"),
                        )
                    )
            if has_shortage:
                for order_id in orders:
                    sp_f = _safe_float(
                        params["shortage_penalty"][order_id], f"{sid}.short_pen[{order_id}]"
                    )
                    triplets.append((epi_row, ord_to_sidx[order_id], sp_f))

    if (
        len(var_names) > MAX_COMPILED_VARIABLES
        or len(con_names) > MAX_COMPILED_CONSTRAINTS
        or len(triplets) > MAX_COMPILED_NONZEROS
    ):
        raise CompilationError(
            "MODEL_SIZE_LIMIT_EXCEEDED", "Compiled robust epigraph exceeds model size bounds."
        )

    return CompiledLinearModel(
        formulation_id=first.formulation_id,
        formulation_version=first.formulation_version,
        instance_digest=first.instance_digest,
        objective_id=f"ROBUST:{mode.value}:{oid}",
        numerical_policy_id=first.numerical_policy_id,
        variable_names=tuple(var_names),
        variable_kinds=tuple(var_kinds),
        var_lb=tuple(var_lb),
        var_ub=tuple(var_ub),
        obj_coeffs=tuple(obj_coeffs),
        constraint_names=tuple(con_names),
        a_triplets=tuple(triplets),
        con_lb=tuple(con_lb),
        con_ub=tuple(con_ub),
        requires_milp=(is_int_lots or needs_activations or has_beams),
        metadata={
            "family": "robust_allocation_epigraph",
            "mode": mode.value,
            "scenario_ids": list(compat.scenario_ids),
            "alloc_vars": [[arc_to_xidx[a], a[0], a[1]] for a in arcs],
            "act_vars": [[arc_to_yidx[a], a[0], a[1]] for a in arcs] if needs_activations else [],
            "shortage_vars": [[ord_to_sidx[o], o] for o in orders] if has_shortage else [],
            "beam_vars": [[arc_to_bidx[a], a[0], a[1]] for a in arcs] if has_beams else [],
            "epigraph_z_idx": z_idx,
            "has_activations": needs_activations,
            "has_shortage": has_shortage,
            "has_beams": has_beams,
        },
    )


def _extract_shared_decision_from_epigraph(
    compiled: CompiledLinearModel,
    raw_outcome: RawNativeOutcome,
    policy: NumericalPolicyDescriptor,
) -> tuple[dict[str, Any], float]:
    """Extract shared decision values and native epigraph scalar `z_val`."""
    if raw_outcome.raw_x is None:
        raise CandidateExtractionError("MISSING_NATIVE_INCUMBENT_VECTOR")
    raw_x = raw_outcome.raw_x
    if len(raw_x) != len(compiled.variable_names):
        raise CandidateExtractionError(
            f"NATIVE_VECTOR_LENGTH_MISMATCH:{len(raw_x)}!={len(compiled.variable_names)}"
        )
    for idx, v in enumerate(raw_x):
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise CandidateExtractionError(f"NONFINITE_NATIVE_VALUE:{compiled.variable_names[idx]}")

    meta = compiled.metadata
    exact = compiled.numerical_policy_id in _EXACT_ALLOC_POLICIES
    allocs: dict[tuple[str, str], Decimal | float] = {}

    for col_idx, order_id, res_id in meta["alloc_vars"]:
        idx = int(col_idx)
        arc = (str(order_id), str(res_id))
        val = float(raw_x[idx])
        if compiled.variable_kinds[idx] == "integer":
            try:
                ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
            except NumericalValidationError as exc:
                raise CandidateExtractionError(str(exc)) from exc
            if not ext.accepted or ext.extracted_int is None:
                raise CandidateExtractionError(
                    f"FRACTIONAL_INTEGER_VAR:{compiled.variable_names[idx]}:{val}"
                )
            allocs[arc] = Decimal(ext.extracted_int) if exact else float(ext.extracted_int)
        elif exact:
            allocs[arc] = _float_to_exact_decimal(val, policy.int_extraction_tol)
        else:
            allocs[arc] = 0.0 if abs(val) <= policy.feasibility_tol else val

    var_values: dict[str, Any] = {"allocations": allocs}
    if meta["has_activations"]:
        acts: dict[tuple[str, str], int] = {}
        for col_idx, order_id, res_id in meta["act_vars"]:
            idx = int(col_idx)
            val = float(raw_x[idx])
            try:
                ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
            except NumericalValidationError as exc:
                raise CandidateExtractionError(str(exc)) from exc
            if not ext.accepted or ext.extracted_int not in (0, 1):
                raise CandidateExtractionError(
                    f"FRACTIONAL_BINARY_VAR:{compiled.variable_names[idx]}:{val}"
                )
            acts[(str(order_id), str(res_id))] = ext.extracted_int
        var_values["activations"] = acts

    if meta["has_shortage"]:
        shorts: dict[str, Decimal | float] = {}
        for col_idx, ord_id in meta["shortage_vars"]:
            val = float(raw_x[int(col_idx)])
            if exact:
                shorts[str(ord_id)] = _float_to_exact_decimal(val, policy.int_extraction_tol)
            else:
                shorts[str(ord_id)] = 0.0 if abs(val) <= policy.feasibility_tol else val
        var_values["shortages"] = shorts

    if meta["has_beams"]:
        bms: dict[tuple[str, str], int] = {}
        for col_idx, order_id, res_id in meta["beam_vars"]:
            idx = int(col_idx)
            val = float(raw_x[idx])
            try:
                ext = extract_integer_candidate(val, int_tol=policy.int_extraction_tol)
            except NumericalValidationError as exc:
                raise CandidateExtractionError(str(exc)) from exc
            if not ext.accepted or ext.extracted_int is None or ext.extracted_int < 0:
                raise CandidateExtractionError(
                    f"FRACTIONAL_BEAM_VAR:{compiled.variable_names[idx]}:{val}"
                )
            bms[(str(order_id), str(res_id))] = ext.extracted_int
        var_values["beams"] = bms

    z_val = float(raw_x[int(meta["epigraph_z_idx"])])
    return var_values, z_val


def _validate_native_robust_claims(
    raw_outcome: RawNativeOutcome,
    z_val: float,
    target_metric: Any,
    policy: NumericalPolicyDescriptor,
    *,
    requires_milp: bool,
    requested_mip_rel_gap: float,
) -> tuple[bool, bool, list[str], list[str]]:
    """Validate F01 epigraph & F02 native objective/bound/gap authority.

    Returns `(native_claim_ok, epigraph_tight, errors, limitations)`.
    """
    errs: list[str] = []
    lims: list[str] = []

    if isinstance(z_val, bool) or not math.isfinite(float(z_val)):
        return False, False, ["NONFINITE_EPIGRAPH_Z_VALUE"], lims
    if target_metric is None:
        return False, False, ["MISSING_RECOMPUTED_ROBUST_METRIC"], lims

    target_f = float(target_metric)
    z_f = float(z_val)
    tol = max(1e-6, policy.feasibility_tol, 1e-7 * max(1.0, abs(target_f), abs(z_f)))

    # 1. Reuse established single-objective native claim & bound/gap authority against z_val
    norm_obj, norm_bnd, base_ok, base_errs = _check_native_objective_and_bound(
        raw_outcome,
        z_f,
        "minimize",
        policy,
        requires_milp=requires_milp,
        requested_mip_rel_gap=requested_mip_rel_gap,
        negate_on_maximize=False,
    )
    if not base_ok:
        errs.extend(base_errs)
        return False, False, errs, lims

    # 2. F01: Epigraph constraint must satisfy z_val >= max_s metric_s - tol
    if z_f < target_f - tol:
        errs.append(f"EPIGRAPH_CONSTRAINT_VIOLATED:z={z_f}:recomputed={target_f}")
        return False, False, errs, lims

    # 3. F02: Minimization dual lower bound cannot exceed achievable target_f either
    if norm_bnd is not None and norm_bnd > target_f + tol:
        errs.append(f"CONTRADICTORY_LOWER_BOUND:bound={norm_bnd}:recomputed={target_f}")
        return False, False, errs, lims

    # 4. F02: Check gap consistency for BOTH LP and MILP (including bound-vs-gap parity)
    raw_gap = raw_outcome.mip_rel_gap
    gap_tol = max(requested_mip_rel_gap, 1e-6) + 1e-6
    if norm_obj is not None and norm_bnd is not None and raw_gap is not None:
        implied_gap = abs(norm_obj - norm_bnd) / max(1.0, abs(norm_obj))
        if abs(float(raw_gap) - implied_gap) > max(1e-4, 1e-3 * max(1.0, implied_gap)):
            errs.append(
                f"CONTRADICTORY_GAP_VS_BOUND:mip_rel_gap={raw_gap}:implied={implied_gap:.6g}"
            )
            return False, False, errs, lims

    is_tight = abs(z_f - target_f) <= tol
    if raw_outcome.native_status == NativeTerminationStatus.NATIVE_OPTIMAL:
        if not is_tight:
            errs.append(f"OPTIMAL_EPIGRAPH_NOT_TIGHT:z={z_f}:recomputed={target_f}")
            return False, False, errs, lims
        if raw_gap is not None and float(raw_gap) > gap_tol:
            errs.append(f"OPTIMAL_STATUS_EXCEEDS_REQUESTED_GAP:{raw_gap}>{requested_mip_rel_gap}")
            return False, is_tight, errs, lims
        if (
            not requires_milp
            and norm_bnd is not None
            and abs(float(norm_obj or z_f) - norm_bnd) > tol
        ):
            errs.append(f"OPTIMAL_LP_BOUND_MISMATCH:obj={norm_obj}:bound={norm_bnd}")
            return False, is_tight, errs, lims
    elif raw_outcome.native_status in {
        NativeTerminationStatus.NATIVE_FEASIBLE,
        NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE,
    }:
        if not is_tight:
            lims.append(f"LOOSE_EPIGRAPH_INCUMBENT_BOUND:z={z_f}:recomputed={target_f}")
    else:
        errs.append(f"INCOMPATIBLE_NATIVE_STATUS_FOR_CANDIDATE:{raw_outcome.native_status.value}")
        return False, is_tight, errs, lims

    return True, is_tight, errs, lims


def verify_robust_candidate(
    registry: OptimizationRegistry,
    scenario_instances: Sequence[OptimizationInstance],
    shared_decision_values: Mapping[str, Any],
    objective_spec: ObjectiveSpecification,
    mode: RobustMode,
    *,
    reference_optima: Mapping[str, Decimal | int | float] | None = None,
    trusted_references: Mapping[str, TrustedScenarioReferenceEvidence] | None = None,
    evidence_store: AuthoritativeEvidenceStore | None = None,
    allow_tolerance_qualified_regret: bool = False,
    epigraph_z_value: float | None = None,
    require_epigraph_tight: bool = False,
    claimed_worst_case: Decimal | int | float | None = None,
    claimed_max_regret: Decimal | int | float | None = None,
    parent_instance: OptimizationInstance | None = None,
    scenario_definitions: Mapping[str, ScenarioDefinition] | None = None,
) -> RobustVerificationReport:
    """Independently verify ONE shared decision across EVERY scenario (F01/F03/R04)."""
    compat, _ = validate_scenario_compatibility(
        registry,
        scenario_instances,
        objective_spec,
        parent_instance=parent_instance,
        scenario_definitions=scenario_definitions,
    )
    if not compat.compatible:
        return RobustVerificationReport(
            verified=False,
            robustly_feasible_all_scenarios=False,
            mode=mode,
            objective_id=objective_spec.objective_id,
            objective_unit=objective_spec.unit,
            errors=compat.errors,
        )

    first = scenario_instances[0]
    policy = registry.get_policy(first.numerical_policy_id)
    if policy is None:
        return RobustVerificationReport(
            verified=False,
            robustly_feasible_all_scenarios=False,
            mode=mode,
            objective_id=objective_spec.objective_id,
            objective_unit=objective_spec.unit,
            errors=("UNREGISTERED_NUMERICAL_POLICY",),
        )

    exact = first.numerical_policy_id in _EXACT_ALLOC_POLICIES
    errors: list[str] = []
    evals: list[ScenarioEvaluationRecord] = []
    feas_all = True
    scn_objs: list[Any] = []
    scn_regs: list[Any] = []
    scn_reg_ubs: list[Any] = []

    # F03 & R04: Determine reference authority mode cleanly
    ref_auth_mode = ReferenceOptimumAuthorityMode.NOT_APPLICABLE
    ref_authoritative: bool | None = None
    ref_valid: bool | None = None
    regret_is_exact: bool | None = None
    effective_refs: dict[str, Any] | None = None
    effective_dual_lbs: dict[str, float] = {}

    if trusted_references is not None:
        ref_auth_mode = ReferenceOptimumAuthorityMode.TRUSTED_HOST_VERIFIED
        ref_authoritative = True
        ref_valid = True
        regret_is_exact = True
        effective_refs = {}
        if evidence_store is None:
            ref_authoritative = False
            ref_valid = False
            errors.append("MISSING_AUTHORITATIVE_EVIDENCE_STORE_FOR_TRUSTED_REFERENCES")
        else:
            for sid, s_inst in zip(compat.scenario_ids, scenario_instances, strict=True):
                if sid not in trusted_references:
                    ref_authoritative = False
                    ref_valid = False
                    errors.append(f"MISSING_TRUSTED_REFERENCE:{sid}")
                    continue
                tev = trusted_references[sid]
                s_def = scenario_definitions.get(sid) if scenario_definitions else None
                ok_ev, ev_errs = evidence_store.verify_scenario_reference_evidence(
                    tev,
                    expected_scenario_id=sid,
                    expected_instance=s_inst,
                    expected_objective_spec=objective_spec,
                    expected_scenario_definition=s_def,
                    expected_parent_instance=parent_instance,
                )
                if not ok_ev:
                    ref_authoritative = False
                    ref_valid = False
                    errors.extend(f"{sid}:{e}" for e in ev_errs)
                    continue
                effective_refs[sid] = tev.reference_primal_value
                if not tev.usable_for_exact_regret:
                    regret_is_exact = False
                    if (
                        tev.optimality_qualification
                        == OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
                        and allow_tolerance_qualified_regret
                        and tev.reference_dual_bound is not None
                        and math.isfinite(tev.reference_dual_bound)
                    ):
                        effective_dual_lbs[sid] = tev.reference_dual_bound
                    else:
                        ref_valid = False
                        errors.append(
                            f"REFERENCE_OPTIMUM_NOT_EXACT_FOR_MINIMAX_REGRET:{sid}:"
                            f"qual={tev.optimality_qualification.value}"
                        )
                elif tev.reference_dual_bound is not None and math.isfinite(
                    tev.reference_dual_bound
                ):
                    effective_dual_lbs[sid] = tev.reference_dual_bound
    elif reference_optima is not None:
        # F03: Raw caller-supplied numbers are diagnostic only, NEVER authoritative!
        ref_auth_mode = ReferenceOptimumAuthorityMode.CALLER_SUPPLIED_DIAGNOSTIC_ONLY
        ref_authoritative = False
        effective_refs = dict(reference_optima)
        if mode == RobustMode.MINIMAX_REGRET:
            ref_valid = False
            regret_is_exact = False
            errors.append(
                "UNTRUSTED_CALLER_SUPPLIED_REFERENCE_OPTIMA:"
                "authoritative_execution_evidence_required"
            )
        else:
            ref_valid = True
            regret_is_exact = False
    elif mode == RobustMode.MINIMAX_REGRET:
        return RobustVerificationReport(
            verified=False,
            robustly_feasible_all_scenarios=False,
            mode=mode,
            objective_id=objective_spec.objective_id,
            objective_unit=objective_spec.unit,
            reference_authority_mode=ReferenceOptimumAuthorityMode.NOT_APPLICABLE,
            reference_optima_authoritative=False,
            reference_optima_valid=False,
            errors=("MISSING_REFERENCE_OPTIMA_FOR_MINIMAX_REGRET",),
        )

    # Validate epigraph_z_value if supplied
    epigraph_ok: bool | None = None
    if epigraph_z_value is not None:
        if isinstance(epigraph_z_value, bool) or not math.isfinite(float(epigraph_z_value)):
            epigraph_ok = False
            errors.append("NONFINITE_EPIGRAPH_Z_VALUE")
        else:
            epigraph_ok = True

    for sid, s_inst in zip(compat.scenario_ids, scenario_instances, strict=True):
        s_def = scenario_definitions.get(sid) if scenario_definitions is not None else None
        cand_s = CandidateSolution(
            candidate_id=f"ROBUST-SHARED-{sid}",
            instance_digest=s_inst.instance_digest,
            formulation_id=s_inst.formulation_id,
            formulation_version=s_inst.formulation_version,
            variable_values=shared_decision_values,
        )
        rep_s = verify_allocation_candidate(
            registry,
            s_inst,
            cand_s,
            objective_spec=objective_spec,
            scenario=s_def,
            parent_instance=parent_instance,
        )
        if rep_s.disposition != VerificationDisposition.INDEPENDENTLY_FEASIBLE:
            feas_all = False
            errors.append(f"SCENARIO_INFEASIBLE:{sid}:{rep_s.disposition.value}")
            evals.append(
                ScenarioEvaluationRecord(
                    scenario_id=sid,
                    scenario_instance_digest=s_inst.instance_digest,
                    verification_report_digest=rep_s.report_digest,
                    verified_feasible=False,
                    epigraph_satisfied=False if epigraph_z_value is not None else None,
                    errors=rep_s.errors,
                )
            )
            continue

        recomp_val: Any = None
        for orec in rep_s.objective_recomputations:
            if orec.objective_id == objective_spec.objective_id:
                recomp_val = orec.recomputed_value
                break
        if recomp_val is None:
            feas_all = False
            errors.append(f"MISSING_SCENARIO_OBJECTIVE:{sid}")
            evals.append(
                ScenarioEvaluationRecord(
                    scenario_id=sid,
                    scenario_instance_digest=s_inst.instance_digest,
                    verification_report_digest=rep_s.report_digest,
                    verified_feasible=False,
                    errors=("MISSING_SCENARIO_OBJECTIVE",),
                )
            )
            continue

        scn_objs.append(recomp_val)
        ref_val: Any = None
        reg_val: Any = None
        reg_ub_val: Any = None
        scn_errs: list[str] = []

        if effective_refs is not None:
            if sid not in effective_refs:
                ref_valid = False
                scn_errs.append(f"MISSING_REFERENCE_OPTIMUM:{sid}")
                errors.append(f"MISSING_REFERENCE_OPTIMUM:{sid}")
            else:
                raw_ref = effective_refs[sid]
                try:
                    if isinstance(recomp_val, int) and not isinstance(recomp_val, bool):
                        if isinstance(raw_ref, bool) or not isinstance(raw_ref, int):
                            raise NumericalValidationError("Integer objective requires int ref.")
                        ref_val = raw_ref
                        reg_val = recomp_val - ref_val
                        if reg_val < 0:
                            ref_valid = False
                            msg = f"INVALID_SCENARIO_REFERENCE_OPTIMUM:{sid}:regret={reg_val}<0"
                            scn_errs.append(msg)
                            errors.append(msg)
                    elif exact:
                        ref_d = validate_exact_decimal(
                            raw_ref,
                            field_name=f"ref_opt[{sid}]",
                            allow_negative=s_inst.constraint_config.allow_signed_costs,
                        )
                        ref_val = ref_d
                        reg_d = exact_decimal_sub(recomp_val, ref_d)
                        if reg_d < Decimal(0):
                            ref_valid = False
                            msg = f"INVALID_SCENARIO_REFERENCE_OPTIMUM:{sid}:regret={reg_d}<0"
                            scn_errs.append(msg)
                            errors.append(msg)
                        reg_val = reg_d
                    else:
                        ref_f = validate_finite_real(
                            raw_ref,
                            field_name=f"ref_opt[{sid}]",
                            allow_negative=s_inst.constraint_config.allow_signed_costs,
                        )
                        ref_val = ref_f
                        diff_f = float(recomp_val) - ref_f
                        if diff_f < -policy.feasibility_tol:
                            ref_valid = False
                            msg = f"INVALID_SCENARIO_REFERENCE_OPTIMUM:{sid}:regret={diff_f}<0"
                            scn_errs.append(msg)
                            errors.append(msg)
                        reg_val = max(0.0, diff_f)
                except NumericalValidationError as exc:
                    ref_valid = False
                    scn_errs.append(f"INVALID_REFERENCE_OPTIMUM_VALUE:{sid}:{exc}")
                    errors.append(f"INVALID_REFERENCE_OPTIMUM_VALUE:{sid}:{exc}")
                if reg_val is not None:
                    scn_regs.append(reg_val)
                    if sid in effective_dual_lbs:
                        lb_s = effective_dual_lbs[sid]
                        if lb_s > float(ref_val) + max(1e-6, policy.feasibility_tol):
                            ref_valid = False
                            msg = f"CONTRADICTORY_REFERENCE_DUAL_BOUND:{sid}:{lb_s}>{ref_val}"
                            scn_errs.append(msg)
                            errors.append(msg)
                        else:
                            reg_ub_val = max(float(reg_val), float(recomp_val) - lb_s)
                            scn_reg_ubs.append(reg_ub_val)

        # F01: Verify per-scenario epigraph constraint if epigraph_z_value supplied
        scn_epi_ok: bool | None = None
        if epigraph_z_value is not None and epigraph_ok is not False:
            scn_metric = recomp_val if mode == RobustMode.MINIMAX_COST else reg_val
            if scn_metric is not None:
                sm_f = float(scn_metric)
                z_f = float(epigraph_z_value)
                tol_e = max(1e-6, policy.feasibility_tol, 1e-7 * max(1.0, abs(sm_f), abs(z_f)))
                scn_epi_ok = sm_f <= z_f + tol_e
                if not scn_epi_ok:
                    epigraph_ok = False
                    msg = f"SCENARIO_EPIGRAPH_VIOLATED:{sid}:metric={sm_f}>z={z_f}"
                    scn_errs.append(msg)
                    errors.append(msg)

        evals.append(
            ScenarioEvaluationRecord(
                scenario_id=sid,
                scenario_instance_digest=s_inst.instance_digest,
                verification_report_digest=rep_s.report_digest,
                verified_feasible=True,
                recomputed_objective=recomp_val,
                reference_optimal_value=ref_val,
                recomputed_regret=reg_val,
                recomputed_regret_upper_bound=reg_ub_val,
                epigraph_satisfied=scn_epi_ok,
                errors=tuple(scn_errs),
            )
        )

    recomp_worst: Any = max(scn_objs) if (feas_all and scn_objs) else None
    recomp_max_reg: Any = (
        max(scn_regs) if (feas_all and len(scn_regs) == len(scenario_instances)) else None
    )
    recomp_max_reg_ub: Any = (
        max(scn_reg_ubs)
        if (feas_all and len(scn_reg_ubs) == len(scenario_instances))
        else (recomp_max_reg if regret_is_exact is True else None)
    )

    # Check epigraph tightness if epigraph_z_value supplied
    epigraph_tight: bool | None = None
    if epigraph_z_value is not None and epigraph_ok is True and feas_all:
        target_m = recomp_worst if mode == RobustMode.MINIMAX_COST else recomp_max_reg
        if target_m is not None:
            tm_f = float(target_m)
            z_f = float(epigraph_z_value)
            tol_t = max(1e-6, policy.feasibility_tol, 1e-7 * max(1.0, abs(tm_f), abs(z_f)))
            epigraph_tight = abs(z_f - tm_f) <= tol_t
            if require_epigraph_tight and not epigraph_tight:
                epigraph_ok = False
                errors.append(f"OPTIMAL_EPIGRAPH_NOT_TIGHT:z={z_f}:recomputed={tm_f}")

    claim_valid: bool | None = None
    if feas_all and (claimed_worst_case is not None or claimed_max_regret is not None):
        claim_valid = True
        if claimed_worst_case is not None and recomp_worst is not None:
            if isinstance(claimed_worst_case, bool) or not math.isfinite(float(claimed_worst_case)):
                claim_valid = False
                errors.append("INVALID_CLAIMED_WORST_CASE")
            else:
                tol = max(1e-6, policy.feasibility_tol, 1e-7 * max(1.0, abs(float(recomp_worst))))
                if abs(float(claimed_worst_case) - float(recomp_worst)) > tol:
                    claim_valid = False
                    errors.append(
                        f"CLAIMED_WORST_CASE_MISMATCH:claimed={claimed_worst_case}:"
                        f"recomputed={recomp_worst}"
                    )
        if claimed_max_regret is not None:
            if recomp_max_reg is None:
                claim_valid = False
                errors.append("CLAIMED_MAX_REGRET_WITHOUT_VALID_REFERENCES")
            elif isinstance(claimed_max_regret, bool) or not math.isfinite(
                float(claimed_max_regret)
            ):
                claim_valid = False
                errors.append("INVALID_CLAIMED_MAX_REGRET")
            else:
                tol = max(1e-6, policy.feasibility_tol, 1e-7 * max(1.0, abs(float(recomp_max_reg))))
                if abs(float(claimed_max_regret) - float(recomp_max_reg)) > tol:
                    claim_valid = False
                    errors.append(
                        f"CLAIMED_MAX_REGRET_MISMATCH:claimed={claimed_max_regret}:"
                        f"recomputed={recomp_max_reg}"
                    )

    verified = (
        feas_all
        and (ref_valid is not False)
        and (claim_valid is not False)
        and (epigraph_ok is not False)
        and (len(errors) == 0)
    )
    return RobustVerificationReport(
        verified=verified,
        robustly_feasible_all_scenarios=feas_all,
        mode=mode,
        objective_id=objective_spec.objective_id,
        objective_unit=objective_spec.unit,
        scenario_evaluations=tuple(evals),
        recomputed_worst_case=recomp_worst,
        recomputed_max_regret=recomp_max_reg,
        recomputed_max_regret_upper_bound=recomp_max_reg_ub,
        regret_is_exact=regret_is_exact,
        native_metric_claim_valid=claim_valid,
        epigraph_z_value=epigraph_z_value,
        epigraph_constraints_satisfied=epigraph_ok,
        epigraph_tight=epigraph_tight,
        reference_authority_mode=ref_auth_mode,
        reference_optima_authoritative=ref_authoritative,
        reference_optima_valid=ref_valid,
        errors=tuple(errors),
    )


def execute_robust_optimization(
    registry: OptimizationRegistry,
    scenario_instances: Sequence[OptimizationInstance],
    objective_spec: ObjectiveSpecification,
    mode: RobustMode,
    *,
    budget: CampaignResourceBudget | None = None,
    compute_reference_optima: bool | None = None,
    allow_tolerance_qualified_regret: bool = False,
    evidence_store: AuthoritativeEvidenceStore | None = None,
    solver_family: str = "SciPy_HiGHS",
    factory_id: str = "FAC-01",
    requested_by: str = "robust_authority",
    app_job_prefix: str = "ROB",
    parent_instance: OptimizationInstance | None = None,
    scenario_definitions: Mapping[str, ScenarioDefinition] | None = None,
    reference_adapters: Mapping[str, SolverAdapter] | None = None,
    epigraph_adapter: SolverAdapter | None = None,
) -> RobustOptimizationResult:
    """Execute budgeted finite-scenario Minimax Cost or Minimax Regret optimization."""
    t_start = time.perf_counter()
    active_budget = budget or CampaignResourceBudget()
    host_store = evidence_store or AuthoritativeEvidenceStore()

    compat, is_unsup = validate_scenario_compatibility(
        registry,
        scenario_instances,
        objective_spec,
        parent_instance=parent_instance,
        scenario_definitions=scenario_definitions,
        max_scenarios=active_budget.max_scenarios,
    )
    if not compat.compatible:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=(
                CampaignStatus.UNSUPPORTED_CAPABILITY
                if is_unsup
                else CampaignStatus.INVALID_REQUEST
            ),
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            errors=compat.errors,
        )

    # Section 8 Parity: Validate solver_family admission upfront
    if solver_family not in _SUPPORTED_LINEAR_SOLVERS:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.UNSUPPORTED_CAPABILITY,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            errors=(f"UNSUPPORTED_ROBUST_SOLVER_FAMILY:{solver_family}",),
        )

    need_refs = True if mode == RobustMode.MINIMAX_REGRET else bool(compute_reference_optima)
    ref_records: list[ScenarioReferenceOptimumRecord] = []
    trusted_refs: dict[str, TrustedScenarioReferenceEvidence] = {}
    ref_opt_map: dict[str, Any] = {}
    used_sub = 0
    limitations: list[str] = []
    any_simulated = False

    if need_refs:
        for sid, s_inst in zip(compat.scenario_ids, scenario_instances, strict=True):
            elapsed = time.perf_counter() - t_start
            remaining = active_budget.total_campaign_time_limit_s - elapsed
            if used_sub >= active_budget.max_subproblems or remaining <= 1e-6:
                limitations.append(f"CAMPAIGN_BUDGET_EXHAUSTED_BEFORE_REFERENCE:{sid}")
                return RobustOptimizationResult(
                    mode=mode,
                    objective_spec=objective_spec,
                    status=CampaignStatus.PARTIAL_BUDGET_EXHAUSTED,
                    publication_status=ResultPublicationStatus.WITHHELD,
                    compatibility=compat,
                    reference_optima=tuple(ref_records),
                    contains_simulated_fault_evidence=any_simulated,
                    budget_used_subproblems=used_sub,
                    budget_elapsed_s=round(elapsed, 6),
                    limitations=tuple(limitations),
                )

            ref_tl = min(active_budget.per_solve_time_limit_s, remaining)
            req = OptimizationExecutionRequest(
                app_job_id=f"{app_job_prefix}-REF-{sid}",
                instance_digest=s_inst.instance_digest,
                objective_spec=objective_spec,
                solver_config=SolverConfigurationDescriptor(
                    solver_family=solver_family,
                    requested_time_limit_s=ref_tl,
                    requested_mip_rel_gap=active_budget.requested_mip_rel_gap,
                    requested_threads=active_budget.requested_threads,
                    requested_seed=active_budget.requested_seed,
                ),
                factory_id=factory_id,
                requested_by=requested_by,
            )
            s_def = scenario_definitions.get(sid) if scenario_definitions is not None else None
            r_adapter = reference_adapters.get(sid) if reference_adapters is not None else None
            rec, cand, rep = execute_optimization_request(
                registry,
                req,
                s_inst,
                scenario=s_def,
                parent_instance=parent_instance,
                adapter=r_adapter,
            )
            used_sub += 1
            if rec.is_simulated_fault:
                any_simulated = True

            qual = classify_optimality_qualification(rec, active_budget.requested_mip_rel_gap)
            # R04: ONLY SOLVER_PROVEN_OPTIMAL qualifies as exact regret reference!
            usable_exact = (
                rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
                and qual == OptimalityQualification.SOLVER_PROVEN_OPTIMAL
                and rec.recomputed_objective is not None
                and not rec.is_simulated_fault
            )
            usable_tol = (
                allow_tolerance_qualified_regret
                and rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE
                and qual == OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
                and rec.recomputed_objective is not None
                and rec.available_bound is not None
                and math.isfinite(rec.available_bound)
                and not rec.is_simulated_fault
            )
            r_errs = list(rec.errors)
            minted_ev: TrustedScenarioReferenceEvidence | None = None

            if usable_exact or usable_tol:
                try:
                    minted_ev = host_store._mint_scenario_reference_evidence(
                        capability=host_store._host_capability,
                        scenario_id=sid,
                        scenario_instance=s_inst,
                        objective_spec=objective_spec,
                        receipt=rec,
                        candidate=cand,
                        verification_report=rep,
                        optimality_qualification=qual,
                        scenario_definition=s_def,
                        parent_instance=parent_instance,
                    )
                except AuthoritativeEvidenceError as exc:
                    r_errs.append(f"REFERENCE_EVIDENCE_MINT_FAILED:{sid}:{exc}")
                    usable_exact = False
                    usable_tol = False
            elif rec.disposition == ExecutionDisposition.VERIFIED_FEASIBLE:
                if rec.is_simulated_fault:
                    r_errs.append(f"SIMULATED_FAULT_REFERENCE_REJECTED:{sid}")
                if qual == OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE:
                    r_errs.append(
                        f"REFERENCE_OPTIMUM_NOT_EXACT_FOR_MINIMAX_REGRET:{sid}:qual={qual.value}"
                    )
                elif qual != OptimalityQualification.SOLVER_PROVEN_OPTIMAL:
                    r_errs.append(f"REFERENCE_OPTIMUM_NOT_PROVEN_OPTIMAL:{sid}:{qual.value}")

            ref_records.append(
                ScenarioReferenceOptimumRecord(
                    scenario_id=sid,
                    scenario_instance_digest=s_inst.instance_digest,
                    reference_receipt=rec,
                    optimality_qualification=qual,
                    reference_optimal_value=rec.recomputed_objective,
                    reference_dual_bound=rec.available_bound,
                    available_mip_rel_gap=rec.available_mip_rel_gap,
                    usable_for_exact_regret=usable_exact,
                    is_simulated_fault=rec.is_simulated_fault,
                    trusted_evidence=minted_ev,
                    errors=tuple(r_errs),
                )
            )
            if minted_ev is not None and (usable_exact or usable_tol):
                trusted_refs[sid] = minted_ev
                ref_opt_map[sid] = rec.recomputed_objective
                if usable_tol and not usable_exact:
                    limitations.append(f"TOLERANCE_QUALIFIED_REGRET_REFERENCE_NOT_EXACT:{sid}")
            elif mode == RobustMode.MINIMAX_REGRET:
                fail_st = (
                    CampaignStatus.INFEASIBLE
                    if rec.disposition == ExecutionDisposition.NATIVE_INFEASIBLE
                    else CampaignStatus.FAILED
                )
                return RobustOptimizationResult(
                    mode=mode,
                    objective_spec=objective_spec,
                    status=fail_st,
                    publication_status=ResultPublicationStatus.WITHHELD,
                    compatibility=compat,
                    reference_optima=tuple(ref_records),
                    contains_simulated_fault_evidence=any_simulated,
                    budget_used_subproblems=used_sub,
                    budget_elapsed_s=round(time.perf_counter() - t_start, 6),
                    errors=tuple(r_errs or [f"SCENARIO_REFERENCE_FAILED:{sid}"]),
                    limitations=tuple(limitations),
                )
            else:
                limitations.append(f"OPTIONAL_REFERENCE_OPTIMUM_UNAVAILABLE:{sid}")

    # Check campaign budget BEFORE compiling epigraph
    elapsed = time.perf_counter() - t_start
    remaining = active_budget.total_campaign_time_limit_s - elapsed
    if used_sub >= active_budget.max_subproblems or remaining <= 1e-6:
        limitations.append("CAMPAIGN_BUDGET_EXHAUSTED_BEFORE_ROBUST_EPIGRAPH")
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.PARTIAL_BUDGET_EXHAUSTED,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(elapsed, 6),
            limitations=tuple(limitations),
        )

    try:
        compiled = compile_robust_allocation_epigraph(
            registry,
            scenario_instances,
            objective_spec,
            mode,
            reference_optima=ref_opt_map if mode == RobustMode.MINIMAX_REGRET else None,
            parent_instance=parent_instance,
            scenario_definitions=scenario_definitions,
        )
    except CompilationError as exc:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=(
                CampaignStatus.UNSUPPORTED_CAPABILITY
                if exc.code == "UNSUPPORTED_CAPABILITY"
                else CampaignStatus.INVALID_REQUEST
            ),
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=(str(exc),),
            limitations=tuple(limitations),
        )

    # Section 8 Parity: Enforce LP vs MILP solver capability admission BEFORE native solve
    if solver_family == "HiGHS_LP" and compiled.requires_milp:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.UNSUPPORTED_CAPABILITY,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=("SOLVER_CAPABILITY_MISMATCH:HiGHS_LP_CANNOT_SOLVE_MILP",),
            limitations=tuple(limitations),
        )
    if solver_family == "HiGHS_MILP" and not compiled.requires_milp:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.UNSUPPORTED_CAPABILITY,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=("SOLVER_CAPABILITY_MISMATCH:HiGHS_MILP_REQUESTED_FOR_CONTINUOUS_LP",),
            limitations=tuple(limitations),
        )

    active_adapter: SolverAdapter = epigraph_adapter or SciPyHiGHSAdapter()
    if epigraph_adapter is not None and active_adapter.solver_family not in {
        solver_family,
        "SciPy_HiGHS",
    }:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.UNSUPPORTED_CAPABILITY,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=(f"ADAPTER_FAMILY_MISMATCH:{active_adapter.solver_family}!={solver_family}",),
            limitations=tuple(limitations),
        )

    # Section 8 Parity: Recheck remaining wall-clock budget AFTER compilation & BEFORE solve!
    elapsed_after_compile = time.perf_counter() - t_start
    remaining_after_compile = active_budget.total_campaign_time_limit_s - elapsed_after_compile
    if remaining_after_compile <= 1e-6:
        limitations.append("CAMPAIGN_BUDGET_EXHAUSTED_AFTER_COMPILATION_BEFORE_SOLVE")
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.PARTIAL_BUDGET_EXHAUSTED,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(elapsed_after_compile, 6),
            limitations=tuple(limitations),
        )

    epi_tl = min(active_budget.per_solve_time_limit_s, remaining_after_compile)
    epi_cfg = SolverConfigurationDescriptor(
        solver_family=solver_family,
        requested_time_limit_s=epi_tl,
        requested_mip_rel_gap=active_budget.requested_mip_rel_gap,
        requested_threads=active_budget.requested_threads,
        requested_seed=active_budget.requested_seed,
    )
    applied_cap = (
        f"{active_adapter.solver_family}_MILP"
        if compiled.requires_milp
        else f"{active_adapter.solver_family}_LP"
    )
    epi_request_id = uuid4()
    try:
        raw_out = active_adapter.solve(compiled, epi_cfg)
    except Exception as exc:
        err_msg = f"EPIGRAPH_SOLVER_EXCEPTION:{type(exc).__name__}:{exc}"
        exc_eff_policy = build_effective_solver_policy(
            requested_config=epi_cfg,
            effective_solver_family=active_adapter.solver_family,
            applied_solver_capability=applied_cap,
            solver_version=active_adapter.solver_version,
            requires_milp=compiled.requires_milp,
            applied_options=None,
            is_simulated_fault=False,
        )
        exc_epi_rec = OptimizationExecutionReceipt(
            request_id=epi_request_id,
            instance_digest=scenario_instances[0].instance_digest,
            compiled_model_digest=compiled.compiled_model_digest,
            solver_family=active_adapter.solver_family,
            requested_solver_family=solver_family,
            applied_solver_capability=applied_cap,
            solver_version=active_adapter.solver_version,
            requested_solver_config=epi_cfg,
            effective_solver_policy=exc_eff_policy,
            native_status=NativeTerminationStatus.EXECUTION_FAILURE,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.SOLVER_EXECUTION_FAILURE,
            objective_id=compiled.objective_id,
            objective_unit=objective_spec.unit,
            numerical_policy_id=scenario_instances[0].numerical_policy_id,
            errors=(err_msg,),
            limitations=tuple(limitations),
        )
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.FAILED,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            epigraph_receipt=exc_epi_rec,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub + 1,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=(err_msg,),
            limitations=tuple(limitations),
        )
    used_sub += 1
    if raw_out.is_simulated_fault:
        any_simulated = True

    eff_policy = build_effective_solver_policy(
        requested_config=epi_cfg,
        effective_solver_family=raw_out.solver_name,
        applied_solver_capability=applied_cap,
        solver_version=raw_out.solver_version,
        requires_milp=compiled.requires_milp,
        applied_options=raw_out.applied_options,
        is_simulated_fault=raw_out.is_simulated_fault,
    )

    if raw_out.native_status in {
        NativeTerminationStatus.INFEASIBLE,
        NativeTerminationStatus.UNBOUNDED,
        NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE,
        NativeTerminationStatus.CANCELLED,
        NativeTerminationStatus.EXECUTION_FAILURE,
    }:
        st = (
            CampaignStatus.INFEASIBLE
            if raw_out.native_status == NativeTerminationStatus.INFEASIBLE
            else CampaignStatus.FAILED
        )
        disp_map = {
            NativeTerminationStatus.INFEASIBLE: ExecutionDisposition.NATIVE_INFEASIBLE,
            NativeTerminationStatus.UNBOUNDED: ExecutionDisposition.NATIVE_UNBOUNDED,
            NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE: (
                ExecutionDisposition.LIMIT_REACHED_WITHOUT_INCUMBENT
            ),
            NativeTerminationStatus.CANCELLED: ExecutionDisposition.SOLVER_EXECUTION_FAILURE,
            NativeTerminationStatus.EXECUTION_FAILURE: (
                ExecutionDisposition.SOLVER_EXECUTION_FAILURE
            ),
        }
        noncand_err = raw_out.raw_message or f"EPIGRAPH_{raw_out.native_status.value}"
        noncand_rec = OptimizationExecutionReceipt(
            request_id=epi_request_id,
            instance_digest=scenario_instances[0].instance_digest,
            compiled_model_digest=compiled.compiled_model_digest,
            solver_family=raw_out.solver_name,
            requested_solver_family=solver_family,
            applied_solver_capability=applied_cap,
            solver_version=raw_out.solver_version,
            requested_solver_config=epi_cfg,
            applied_solver_config=raw_out.applied_options,
            effective_solver_policy=eff_policy,
            native_status=raw_out.native_status,
            extraction_status=CandidateExtractionStatus.NOT_AVAILABLE,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=disp_map[raw_out.native_status],
            is_simulated_fault=raw_out.is_simulated_fault,
            objective_id=compiled.objective_id,
            objective_unit=objective_spec.unit,
            numerical_policy_id=scenario_instances[0].numerical_policy_id,
            errors=(noncand_err,),
            limitations=tuple(limitations),
        )
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=st,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            native_termination_status=raw_out.native_status,
            epigraph_receipt=noncand_rec,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=(noncand_err,),
            limitations=tuple(limitations),
        )

    policy = registry.get_policy(scenario_instances[0].numerical_policy_id)
    if policy is None:
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.FAILED,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            native_termination_status=raw_out.native_status,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=("UNREGISTERED_NUMERICAL_POLICY",),
        )

    try:
        shared_vals, z_val = _extract_shared_decision_from_epigraph(compiled, raw_out, policy)
    except CandidateExtractionError as exc:
        ext_rec = OptimizationExecutionReceipt(
            request_id=epi_request_id,
            instance_digest=scenario_instances[0].instance_digest,
            compiled_model_digest=compiled.compiled_model_digest,
            solver_family=raw_out.solver_name,
            requested_solver_family=solver_family,
            applied_solver_capability=applied_cap,
            solver_version=raw_out.solver_version,
            requested_solver_config=epi_cfg,
            applied_solver_config=raw_out.applied_options,
            effective_solver_policy=eff_policy,
            native_status=raw_out.native_status,
            extraction_status=CandidateExtractionStatus.NUMERICAL_REJECTION,
            verification_status=IndependentVerificationStatus.NOT_APPLICABLE,
            publication_status=ResultPublicationStatus.WITHHELD,
            disposition=ExecutionDisposition.NUMERICAL_EXTRACTION_FAILURE,
            native_objective=raw_out.native_objective,
            is_simulated_fault=raw_out.is_simulated_fault,
            objective_id=compiled.objective_id,
            objective_unit=objective_spec.unit,
            numerical_policy_id=scenario_instances[0].numerical_policy_id,
            errors=(str(exc),),
            limitations=tuple(limitations),
        )
        return RobustOptimizationResult(
            mode=mode,
            objective_spec=objective_spec,
            status=CampaignStatus.FAILED,
            publication_status=ResultPublicationStatus.WITHHELD,
            compatibility=compat,
            reference_optima=tuple(ref_records),
            compiled_epigraph_digest=compiled.compiled_model_digest,
            native_termination_status=raw_out.native_status,
            native_epigraph_objective=raw_out.native_objective,
            native_epigraph_bound=raw_out.native_bound,
            native_epigraph_mip_rel_gap=raw_out.mip_rel_gap,
            epigraph_receipt=ext_rec,
            contains_simulated_fault_evidence=any_simulated,
            budget_used_subproblems=used_sub,
            budget_elapsed_s=round(time.perf_counter() - t_start, 6),
            errors=(str(exc),),
            limitations=tuple(limitations),
        )

    has_all_trusted = len(trusted_refs) == len(scenario_instances)
    is_native_opt = raw_out.native_status == NativeTerminationStatus.NATIVE_OPTIMAL

    ver_rep = verify_robust_candidate(
        registry,
        scenario_instances,
        shared_vals,
        objective_spec,
        mode,
        trusted_references=trusted_refs if has_all_trusted else None,
        evidence_store=host_store if has_all_trusted else None,
        allow_tolerance_qualified_regret=allow_tolerance_qualified_regret,
        epigraph_z_value=z_val,
        require_epigraph_tight=is_native_opt,
        parent_instance=parent_instance,
        scenario_definitions=scenario_definitions,
    )

    target_metric = (
        ver_rep.recomputed_worst_case
        if mode == RobustMode.MINIMAX_COST
        else ver_rep.recomputed_max_regret
    )
    claim_ok, _epi_tight, claim_errs, claim_lims = _validate_native_robust_claims(
        raw_out,
        z_val,
        target_metric,
        policy,
        requires_milp=compiled.requires_milp,
        requested_mip_rel_gap=active_budget.requested_mip_rel_gap,
    )
    limitations.extend(claim_lims)

    policy_violation = (not eff_policy.policy_consistent) and (
        not raw_out.is_simulated_fault or raw_out.applied_options is not None
    )
    all_errors = list(ver_rep.errors) + claim_errs
    if policy_violation:
        all_errors.append(
            f"SOLVER_POLICY_SUBSTITUTION_DETECTED:{';'.join(eff_policy.policy_mismatch_reasons)}"
        )

    if not claim_ok or policy_violation:
        ver_rep = ver_rep.model_copy(
            update={
                "verified": False,
                "native_metric_claim_valid": False if not claim_ok else ver_rep.native_metric_claim_valid,
                "errors": tuple(all_errors),
                "report_digest": "",
            }
        )
    elif ver_rep.verified:
        ver_rep = ver_rep.model_copy(
            update={
                "native_metric_claim_valid": True,
                "report_digest": "",
            }
        )

    if not ver_rep.verified or not claim_ok or policy_violation:
        qual_final = OptimalityQualification.NOT_AVAILABLE
        pub = ResultPublicationStatus.WITHHELD
        st = CampaignStatus.FAILED
    elif is_native_opt:
        if (
            active_budget.requested_mip_rel_gap > 0.0
            or (raw_out.mip_rel_gap is not None and raw_out.mip_rel_gap > 1e-9)
            or (mode == RobustMode.MINIMAX_REGRET and ver_rep.regret_is_exact is False)
        ):
            qual_final = OptimalityQualification.OPTIMAL_WITHIN_TOLERANCE
        else:
            qual_final = OptimalityQualification.SOLVER_PROVEN_OPTIMAL
        pub = ResultPublicationStatus.PUBLISHED
        st = CampaignStatus.COMPLETE
    else:
        qual_final = OptimalityQualification.FEASIBLE_INCUMBENT_ONLY
        limitations.append("ROBUST_EPIGRAPH_FEASIBLE_INCUMBENT_ONLY")
        pub = ResultPublicationStatus.PUBLISHED
        st = CampaignStatus.COMPLETE

    if pub == ResultPublicationStatus.PUBLISHED:
        epi_disp = ExecutionDisposition.VERIFIED_FEASIBLE
    elif policy_violation:
        epi_disp = ExecutionDisposition.SOLVER_EXECUTION_FAILURE
    elif not claim_ok:
        epi_disp = ExecutionDisposition.NATIVE_OBJECTIVE_CLAIM_MISMATCH
    else:
        epi_disp = ExecutionDisposition.CANDIDATE_REJECTED_BY_VERIFIER

    epi_receipt = OptimizationExecutionReceipt(
        request_id=epi_request_id,
        instance_digest=scenario_instances[0].instance_digest,
        compiled_model_digest=compiled.compiled_model_digest,
        solver_family=raw_out.solver_name,
        requested_solver_family=solver_family,
        applied_solver_capability=applied_cap,
        solver_version=raw_out.solver_version,
        requested_solver_config=epi_cfg,
        applied_solver_config=raw_out.applied_options,
        effective_solver_policy=eff_policy,
        native_status=raw_out.native_status,
        extraction_status=CandidateExtractionStatus.EXTRACTED,
        verification_status=(
            IndependentVerificationStatus.VERIFIED_FEASIBLE
            if ver_rep.robustly_feasible_all_scenarios
            else IndependentVerificationStatus.CANDIDATE_REJECTED
        ),
        publication_status=pub,
        disposition=epi_disp,
        verification_report_digest=ver_rep.report_digest,
        native_objective=raw_out.native_objective,
        normalized_native_objective=raw_out.native_objective,
        recomputed_objective=target_metric,
        available_bound=raw_out.native_bound,
        normalized_native_bound=raw_out.native_bound,
        available_mip_rel_gap=raw_out.mip_rel_gap,
        native_objective_claim_valid=claim_ok,
        solver_claimed_optimal=(pub == ResultPublicationStatus.PUBLISHED and is_native_opt),
        is_independently_verified_feasible=ver_rep.robustly_feasible_all_scenarios,
        is_simulated_fault=raw_out.is_simulated_fault,
        objective_id=compiled.objective_id,
        objective_unit=objective_spec.unit,
        numerical_policy_id=scenario_instances[0].numerical_policy_id,
        errors=tuple(all_errors),
        limitations=tuple(limitations),
    )

    return RobustOptimizationResult(
        mode=mode,
        objective_spec=objective_spec,
        status=st,
        publication_status=pub,
        compatibility=compat,
        reference_optima=tuple(ref_records),
        shared_decision_values=shared_vals,
        compiled_epigraph_digest=compiled.compiled_model_digest,
        native_termination_status=raw_out.native_status,
        native_epigraph_z_value=z_val,
        native_epigraph_objective=raw_out.native_objective,
        native_epigraph_bound=raw_out.native_bound,
        native_epigraph_mip_rel_gap=raw_out.mip_rel_gap,
        epigraph_receipt=epi_receipt,
        optimality_qualification=qual_final,
        recomputed_worst_case=ver_rep.recomputed_worst_case,
        recomputed_max_regret=ver_rep.recomputed_max_regret,
        recomputed_max_regret_upper_bound=ver_rep.recomputed_max_regret_upper_bound,
        regret_is_exact=ver_rep.regret_is_exact,
        verification_report=ver_rep,
        contains_simulated_fault_evidence=any_simulated,
        budget_used_subproblems=used_sub,
        budget_elapsed_s=round(time.perf_counter() - t_start, 6),
        errors=tuple(all_errors),
        limitations=tuple(limitations),
    )
