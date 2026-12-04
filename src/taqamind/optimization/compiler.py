"""Deterministic mathematical compilation boundary for SciPy/HiGHS (OR-WP04).

Compiles authorized Allocation and bounded Scheduling instances into canonical
LP/MILP representations with sorted variable/constraint ordering, tight
source-derived upper bounds (no arbitrary invented big-M constants), and
fail-closed rejection of unsupported capabilities or non-finite magnitudes.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from .allocation_verifier import ALLOCATION_OBJECTIVE_UNITS
from .contracts import (
    MathFamily,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationInstance,
    RequestAdmissionStatus,
    ScenarioDefinition,
)
from .execution_contracts import CompiledLinearModel
from .numerical import NumericalValidationError, validate_finite_real
from .registry import OptimizationRegistry
from .scheduling_verifier import SCHEDULING_OBJECTIVE_UNITS
from .validation import validate_instance_admission

MAX_COMPILED_VARIABLES = 5000
MAX_COMPILED_CONSTRAINTS = 5000
MAX_COMPILED_NONZEROS = 100_000
MAX_SOLVER_COEFF_MAG = 1e12

_SUPPORTED_ALLOC_OBJECTIVES = {
    "OBJ-P01-COST",
    "OBJ-IRON-TRANSFER-COST",
    "OBJ-IRON-SHORTAGE",
    "OBJ-FOOD-ALLOC-COST",
    "OBJ-P01-ACTIVE-Y",
    "OBJ-FOOD-ACTIVE-ARCS",
}
_ACTIVE_Y_OBJECTIVES = {"OBJ-P01-ACTIVE-Y", "OBJ-FOOD-ACTIVE-ARCS"}
_SHORTAGE_OBJECTIVES = {"OBJ-IRON-SHORTAGE"}
_SUPPORTED_SCHED_COMPILE_CONSTRAINTS = frozenset(
    {"nonpreemptive", "eligibility", "release", "horizon", "setup", "precedence", "hard_deadlines"}
)
_SUPPORTED_SCHED_OBJECTIVES = {
    "OBJ-P02-MAKESPAN",
    "OBJ-FOOD-MAKESPAN",
    "OBJ-P02-TARD",
    "OBJ-IRON-TARDINESS",
    "OBJ-FOOD-TARDINESS",
}


class CompilationError(ValueError):
    """Raised when an instance cannot be deterministically compiled."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}:{message}")
        self.code = code


def _safe_float(val: Any, name: str) -> float:
    if isinstance(val, Decimal):
        f = float(val)
    else:
        try:
            f = validate_finite_real(val, field_name=name)
        except NumericalValidationError as exc:
            raise CompilationError("NUMERICAL_REJECTION", str(exc)) from exc
    if not math.isfinite(f) or abs(f) > MAX_SOLVER_COEFF_MAG:
        raise CompilationError(
            "NUMERICAL_MAGNITUDE_EXCEEDED", f"{name}={val!r} exceeds solver bound."
        )
    return f


def compile_allocation_instance(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    objective_spec: ObjectiveSpecification,
    *,
    objective_caps: Mapping[str, Decimal | int | float] | None = None,
    objective_floors: Mapping[str, Decimal | int | float] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> CompiledLinearModel:
    """Deterministically compile an Allocation instance into LP/MILP form."""
    adm = validate_instance_admission(
        registry,
        instance,
        objective_spec=objective_spec,
        scenario=scenario,
        parent_instance=parent_instance,
    )
    if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY:
        raise CompilationError("UNSUPPORTED_CAPABILITY", ";".join(adm.errors))
    if adm.status != RequestAdmissionStatus.ADMITTED:
        raise CompilationError("INVALID_REQUEST", ";".join(adm.errors))

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    if form is None or form.family != MathFamily.ALLOCATION:
        raise CompilationError("UNSUPPORTED_CAPABILITY", "Not an allocation formulation.")

    enabled = set(instance.constraint_config.enabled_constraints)
    mandatory = set(form.mandatory_constraints)
    allowed = mandatory | set(form.optional_supported_constraints)
    if mandatory - enabled:
        raise CompilationError(
            "INVALID_REQUEST", f"Missing mandatory: {sorted(mandatory - enabled)}"
        )
    if enabled - allowed:
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY", f"Unsupported: {sorted(enabled - allowed)}"
        )

    oid = objective_spec.objective_id
    if oid not in _SUPPORTED_ALLOC_OBJECTIVES:
        raise CompilationError("UNSUPPORTED_CAPABILITY", f"Unsupported allocation objective: {oid}")
    exp_unit = ALLOCATION_OBJECTIVE_UNITS.get(oid)
    if objective_spec.unit != exp_unit:
        raise CompilationError("UNSUPPORTED_CAPABILITY", f"Unit mismatch: {objective_spec.unit}")

    params = instance.parameters
    demand_map = params.get("orders_demand", params.get("demands", {}))
    supply_map = params.get(
        "machines_capacity_h", params.get("lots_supply", params.get("lots_available", {}))
    )
    proc_h_map = params.get("proc_h_per_unit")
    cost_map = params.get("var_cost_per_unit", params.get("unit_costs", {}))
    arcs = sorted(params["eligible_arcs"])

    # Verify enabled optional constraint payloads present before compiling
    if "yarn_bom" in enabled and (
        "yarn_available" not in params or "yarn_bom_per_unit" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing yarn_bom parameters.")
    if "qa_release" in enabled and "unreleased_lots" not in params:
        raise CompilationError("INVALID_REQUEST", "Missing unreleased_lots.")
    if "quarantine_expiry" in enabled and (
        "quarantined_lots" not in params or "expired_lots" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing quarantined_lots/expired_lots.")
    if "max_lots" in enabled and "max_lots_per_order" not in params:
        raise CompilationError("INVALID_REQUEST", "Missing max_lots_per_order.")
    if "weighted_blending" in enabled and (
        "lot_composition" not in params or "order_quality_bounds" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing weighted_blending parameters.")
    if "authorized_shortage" in enabled and (
        "shortage_penalty" not in params or "max_shortage" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing authorized_shortage parameters.")
    if "fefo_hard_exhaustion" in enabled and "lot_expiry_rank" not in params:
        raise CompilationError("INVALID_REQUEST", "Missing lot_expiry_rank.")
    if "warp_beams" in enabled and (
        "beam_size_per_arc" not in params or "max_beams_per_arc" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing warp_beams parameters.")
    if "length_mass_non_pooling" in enabled and (
        "order_unit_class" not in params or "machine_unit_class" not in params
    ):
        raise CompilationError("INVALID_REQUEST", "Missing length_mass_non_pooling parameters.")

    blocked_lots: set[str] = set()
    if "qa_release" in enabled:
        blocked_lots |= set(params["unreleased_lots"])
    if "quarantine_expiry" in enabled:
        blocked_lots |= set(params["quarantined_lots"]) | set(params["expired_lots"])

    cap_oids = set(objective_caps.keys()) if objective_caps else set()
    floor_oids = set(objective_floors.keys()) if objective_floors else set()
    bound_oids = cap_oids | floor_oids
    for coid in sorted(cap_oids):
        if coid not in _SUPPORTED_ALLOC_OBJECTIVES:
            raise CompilationError("UNSUPPORTED_CAPABILITY", f"Unsupported cap objective: {coid}")
        if objective_caps is not None and (
            objective_caps[coid] is None or isinstance(objective_caps[coid], bool)
        ):
            raise CompilationError("INVALID_REQUEST", f"Invalid cap value for {coid}")
    for foid in sorted(floor_oids):
        if foid not in _SUPPORTED_ALLOC_OBJECTIVES:
            raise CompilationError("UNSUPPORTED_CAPABILITY", f"Unsupported floor objective: {foid}")
        if objective_floors is not None and (
            objective_floors[foid] is None or isinstance(objective_floors[foid], bool)
        ):
            raise CompilationError("INVALID_REQUEST", f"Invalid floor value for {foid}")

    needs_activations = (
        ("fixed_charge" in enabled)
        or ("max_lots" in enabled)
        or ("fefo_hard_exhaustion" in enabled)
        or (oid in _ACTIVE_Y_OBJECTIVES)
        or bool(bound_oids & _ACTIVE_Y_OBJECTIVES)
    )
    has_shortage = "authorized_shortage" in enabled
    if (
        oid in _SHORTAGE_OBJECTIVES or bool(bound_oids & _SHORTAGE_OBJECTIVES)
    ) and not has_shortage:
        raise CompilationError(
            "INVALID_REQUEST", "OBJ-IRON-SHORTAGE requires authorized_shortage enabled."
        )
    has_beams = "warp_beams" in enabled
    is_int_lots = "integer_lots" in enabled
    sense_sign = 1.0 if objective_spec.sense == "minimize" else -1.0

    var_names: list[str] = []
    var_kinds: list[str] = []
    var_lb: list[float] = []
    var_ub: list[float] = []
    obj_coeffs: list[float] = []

    arc_to_xidx: dict[tuple[str, str], int] = {}
    arc_to_yidx: dict[tuple[str, str], int] = {}
    arc_to_bidx: dict[tuple[str, str], int] = {}
    ord_to_sidx: dict[str, int] = {}
    arc_tight_ub: dict[tuple[str, str], float] = {}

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
        arc_tight_ub[(i, j)] = ub

        arc_to_xidx[(i, j)] = len(var_names)
        var_names.append(f"alloc:{i}:{j}")
        var_kinds.append("integer" if is_int_lots else "continuous")
        var_lb.append(0.0)
        var_ub.append(ub)
        if oid in _ACTIVE_Y_OBJECTIVES or oid in _SHORTAGE_OBJECTIVES:
            obj_coeffs.append(0.0)
        else:
            c_f = _safe_float(cost_map[(i, j)], f"cost[{i},{j}]")
            obj_coeffs.append(sense_sign * c_f)

    if needs_activations:
        fixed_cost_map = params.get("fixed_cost", {})
        for i, j in arcs:
            arc_to_yidx[(i, j)] = len(var_names)
            var_names.append(f"act:{i}:{j}")
            var_kinds.append("binary")
            var_lb.append(0.0)
            var_ub.append(1.0)
            if oid in _ACTIVE_Y_OBJECTIVES:
                obj_coeffs.append(sense_sign * 1.0)
            elif oid in _SHORTAGE_OBJECTIVES:
                obj_coeffs.append(0.0)
            elif "fixed_charge" in enabled and (i, j) in fixed_cost_map:
                fc_f = _safe_float(fixed_cost_map[(i, j)], f"fixed_cost[{i},{j}]")
                obj_coeffs.append(sense_sign * fc_f)
            else:
                obj_coeffs.append(0.0)

    if has_shortage:
        for order_id in sorted(demand_map):
            ord_to_sidx[order_id] = len(var_names)
            var_names.append(f"short:{order_id}")
            var_kinds.append("continuous")
            var_lb.append(0.0)
            var_ub.append(_safe_float(params["max_shortage"][order_id], f"max_short[{order_id}]"))
            if oid in _SHORTAGE_OBJECTIVES:
                obj_coeffs.append(sense_sign * 1.0)
            elif oid in _ACTIVE_Y_OBJECTIVES:
                obj_coeffs.append(0.0)
            else:
                sp_f = _safe_float(params["shortage_penalty"][order_id], f"short_pen[{order_id}]")
                obj_coeffs.append(sense_sign * sp_f)

    if has_beams:
        for i, j in arcs:
            arc_to_bidx[(i, j)] = len(var_names)
            var_names.append(f"beam:{i}:{j}")
            var_kinds.append("integer")
            var_lb.append(0.0)
            var_ub.append(float(int(params["max_beams_per_arc"][(i, j)])))
            obj_coeffs.append(0.0)

    con_names: list[str] = []
    triplets: list[tuple[int, int, float]] = []
    con_lb: list[float] = []
    con_ub: list[float] = []

    # 1. Demand equality rows (plus optional shortage variable)
    for order_id in sorted(demand_map):
        row = len(con_names)
        con_names.append(f"demand:{order_id}")
        dem_f = _safe_float(demand_map[order_id], f"demand[{order_id}]")
        con_lb.append(dem_f)
        con_ub.append(dem_f)
        for i, j in arcs:
            if i == order_id:
                triplets.append((row, arc_to_xidx[(i, j)], 1.0))
        if has_shortage:
            triplets.append((row, ord_to_sidx[order_id], 1.0))

    # 2. Capacity <= rows
    for res_id in sorted(supply_map):
        row = len(con_names)
        con_names.append(f"capacity:{res_id}")
        cap_f = _safe_float(supply_map[res_id], f"supply[{res_id}]")
        con_lb.append(-math.inf)
        con_ub.append(cap_f)
        for i, j in arcs:
            if j == res_id:
                coeff = (
                    _safe_float(proc_h_map[(i, j)], f"proc_h[{i},{j}]")
                    if proc_h_map is not None
                    else 1.0
                )
                triplets.append((row, arc_to_xidx[(i, j)], coeff))

    # 3. Activation linking: x[i,j] - U[i,j] * y[i,j] <= 0
    if needs_activations:
        for i, j in arcs:
            row = len(con_names)
            con_names.append(f"link:{i}:{j}")
            con_lb.append(-math.inf)
            con_ub.append(0.0)
            triplets.append((row, arc_to_xidx[(i, j)], 1.0))
            triplets.append((row, arc_to_yidx[(i, j)], -arc_tight_ub[(i, j)]))

    # 4. Max lots per order
    if "max_lots" in enabled:
        for order_id, max_k in sorted(params["max_lots_per_order"].items()):
            row = len(con_names)
            con_names.append(f"max_lots:{order_id}")
            con_lb.append(-math.inf)
            con_ub.append(float(int(max_k)))
            for i, j in arcs:
                if i == order_id:
                    triplets.append((row, arc_to_yidx[(i, j)], 1.0))

    # 5. Yarn BOM
    if "yarn_bom" in enabled:
        yarn_avail = params["yarn_available"]
        yarn_bom = params["yarn_bom_per_unit"]
        for yid in sorted(yarn_avail):
            row = len(con_names)
            con_names.append(f"yarn_bom:{yid}")
            con_lb.append(-math.inf)
            con_ub.append(_safe_float(yarn_avail[yid], f"yarn_avail[{yid}]"))
            for i, j in arcs:
                if (yid, i) in yarn_bom:
                    coeff = _safe_float(yarn_bom[(yid, i)], f"yarn_bom[{yid},{i}]")
                    triplets.append((row, arc_to_xidx[(i, j)], coeff))

    # 5b. Iron weighted_blending rows
    if "weighted_blending" in enabled:
        lot_comp = params["lot_composition"]
        for (ord_id, elem_id), (qmin_r, qmax_r) in sorted(params["order_quality_bounds"].items()):
            qmin = _safe_float(qmin_r, "qmin")
            qmax = _safe_float(qmax_r, "qmax")
            r_lo = len(con_names)
            con_names.append(f"blend_min:{ord_id}:{elem_id}")
            con_lb.append(0.0)
            con_ub.append(math.inf)
            r_hi = len(con_names)
            con_names.append(f"blend_max:{ord_id}:{elem_id}")
            con_lb.append(-math.inf)
            con_ub.append(0.0)
            for i, j in arcs:
                if i == ord_id:
                    c_je = _safe_float(lot_comp[(j, elem_id)], f"comp[{j},{elem_id}]")
                    triplets.append((r_lo, arc_to_xidx[(i, j)], c_je - qmin))
                    triplets.append((r_hi, arc_to_xidx[(i, j)], c_je - qmax))

    # 5c. Food fefo_hard_exhaustion rows: supply[j1] * y[i, j2] - sum_k x[k, j1] <= 0
    if "fefo_hard_exhaustion" in enabled:
        ranks = params["lot_expiry_rank"]
        for order_id in sorted(demand_map):
            ord_lots = sorted(
                [j for (i, j) in arcs if i == order_id and j not in blocked_lots],
                key=lambda lot: (int(ranks[lot]), lot),
            )
            for idx_a, j1 in enumerate(ord_lots):
                for j2 in ord_lots[idx_a + 1 :]:
                    if int(ranks[j1]) >= int(ranks[j2]):
                        continue
                    row = len(con_names)
                    con_names.append(f"fefo:{order_id}:{j1}:{j2}")
                    con_lb.append(-math.inf)
                    con_ub.append(0.0)
                    triplets.append(
                        (row, arc_to_yidx[(order_id, j2)], _safe_float(supply_map[j1], f"s[{j1}]"))
                    )
                    for k_ord, k_lot in arcs:
                        if k_lot == j1:
                            triplets.append((row, arc_to_xidx[(k_ord, k_lot)], -1.0))

    # 5d. Textile warp_beams rows: x[i,j] - beam_size[i,j] * b[i,j] == 0
    if has_beams:
        for i, j in arcs:
            row = len(con_names)
            con_names.append(f"beam_link:{i}:{j}")
            con_lb.append(0.0)
            con_ub.append(0.0)
            bs_f = _safe_float(params["beam_size_per_arc"][(i, j)], f"bs[{i},{j}]")
            triplets.append((row, arc_to_xidx[(i, j)], 1.0))
            triplets.append((row, arc_to_bidx[(i, j)], -bs_f))

    # 6. Linear objective caps (<=) and floors (>=)
    if objective_caps or objective_floors:
        fixed_cost_map = params.get("fixed_cost", {})

        def _append_obj_row(row_idx: int, bound_oid: str) -> None:
            if bound_oid in _ACTIVE_Y_OBJECTIVES:
                for arc in arcs:
                    triplets.append((row_idx, arc_to_yidx[arc], 1.0))
            elif bound_oid in _SHORTAGE_OBJECTIVES:
                for order_id in sorted(demand_map):
                    triplets.append((row_idx, ord_to_sidx[order_id], 1.0))
            else:
                for arc in arcs:
                    triplets.append(
                        (row_idx, arc_to_xidx[arc], _safe_float(cost_map[arc], f"c[{arc}]"))
                    )
                    if "fixed_charge" in enabled and arc in fixed_cost_map:
                        triplets.append(
                            (
                                row_idx,
                                arc_to_yidx[arc],
                                _safe_float(fixed_cost_map[arc], f"fc[{arc}]"),
                            )
                        )
                if has_shortage:
                    for order_id in sorted(demand_map):
                        sp_f = _safe_float(
                            params["shortage_penalty"][order_id], f"short_pen[{order_id}]"
                        )
                        triplets.append((row_idx, ord_to_sidx[order_id], sp_f))

        if objective_caps:
            for coid in sorted(objective_caps):
                cap_f = _safe_float(objective_caps[coid], f"cap[{coid}]")
                row = len(con_names)
                con_names.append(f"obj_cap:{coid}")
                con_lb.append(-math.inf)
                con_ub.append(cap_f)
                _append_obj_row(row, coid)

        if objective_floors:
            for foid in sorted(objective_floors):
                floor_f = _safe_float(objective_floors[foid], f"floor[{foid}]")
                row = len(con_names)
                con_names.append(f"obj_floor:{foid}")
                con_lb.append(floor_f)
                con_ub.append(math.inf)
                _append_obj_row(row, foid)

    if (
        len(var_names) > MAX_COMPILED_VARIABLES
        or len(con_names) > MAX_COMPILED_CONSTRAINTS
        or len(triplets) > MAX_COMPILED_NONZEROS
    ):
        raise CompilationError("MODEL_SIZE_LIMIT_EXCEEDED", "Compiled allocation exceeds bounds.")

    return CompiledLinearModel(
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        instance_digest=instance.instance_digest,
        objective_id=oid,
        numerical_policy_id=instance.numerical_policy_id,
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
            "family": "allocation",
            "arcs": [list(a) for a in arcs],
            "alloc_vars": [[arc_to_xidx[a], a[0], a[1]] for a in arcs],
            "act_vars": [[arc_to_yidx[a], a[0], a[1]] for a in arcs] if needs_activations else [],
            "shortage_vars": (
                [[ord_to_sidx[o], o] for o in sorted(demand_map)] if has_shortage else []
            ),
            "beam_vars": [[arc_to_bidx[a], a[0], a[1]] for a in arcs] if has_beams else [],
            "has_activations": needs_activations,
            "has_shortage": has_shortage,
            "has_beams": has_beams,
            "sense": objective_spec.sense,
        },
    )


def compile_scheduling_instance(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    objective_spec: ObjectiveSpecification,
    *,
    objective_caps: Mapping[str, int] | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> CompiledLinearModel:
    """Bounded MILP compilation for single-machine integer-tick scheduling.

    Explicitly fails closed (UNSUPPORTED_CAPABILITY) for multi-machine or
    cumulative/outage/prohibited-transition variants requiring CP-SAT.
    """
    adm = validate_instance_admission(
        registry,
        instance,
        objective_spec=objective_spec,
        scenario=scenario,
        parent_instance=parent_instance,
    )
    if adm.status == RequestAdmissionStatus.UNSUPPORTED_CAPABILITY:
        raise CompilationError("UNSUPPORTED_CAPABILITY", ";".join(adm.errors))
    if adm.status != RequestAdmissionStatus.ADMITTED:
        raise CompilationError("INVALID_REQUEST", ";".join(adm.errors))

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    if (
        form is None
        or form.family != MathFamily.SCHEDULING
        or instance.numerical_policy_id != NumericalPolicyId.INT_TICKS_V1
    ):
        raise CompilationError("UNSUPPORTED_CAPABILITY", "Not an INT_TICKS_V1 scheduling model.")

    enabled = set(instance.constraint_config.enabled_constraints)
    if set(form.mandatory_constraints) - enabled:
        raise CompilationError("INVALID_REQUEST", "Missing mandatory scheduling constraint.")
    if enabled - _SUPPORTED_SCHED_COMPILE_CONSTRAINTS:
        unsupported = sorted(enabled - _SUPPORTED_SCHED_COMPILE_CONSTRAINTS)
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY",
            f"Scheduling constraints require future CP-SAT backend: {unsupported}",
        )

    oid = objective_spec.objective_id
    if (
        oid not in _SUPPORTED_SCHED_OBJECTIVES
        or objective_spec.unit != SCHEDULING_OBJECTIVE_UNITS.get(oid)
    ):
        raise CompilationError("UNSUPPORTED_CAPABILITY", f"Unsupported scheduling objective: {oid}")
    if objective_spec.sense != "minimize":
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY",
            "Scheduling epigraph MILP only supports minimize sense.",
        )
    if objective_caps:
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY", "Secondary scheduling objective caps deferred to OR-WP06."
        )

    params = instance.parameters
    jobs = tuple(params.get("jobs", params.get("batches", ())))
    machines = tuple(params.get("machines", params.get("lines", ())))
    if len(machines) != 1:
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY",
            "Multi-machine scheduling MILP deferred; single-machine supported in OR-WP04.",
        )
    m = machines[0]
    horizon = int(params["horizon_ticks"])
    proc_ticks = params["proc_ticks"]
    rel_ticks = params["release_ticks"]
    due_ticks = params["due_ticks"]
    init_setup = params.get("initial_setup_ticks", {})
    seq_setup = params.get("seq_setup_ticks", {})
    if seq_setup:
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY",
            "Sequence-dependent setup MILP deferred to CP-SAT / OR-WP05.",
        )
    if len(jobs) > 1 and any(int(init_setup.get((j, m), 0)) > 0 for j in jobs):
        raise CompilationError(
            "UNSUPPORTED_CAPABILITY",
            "Multi-job non-zero initial_setup_ticks requires first-job indicator (OR-WP05).",
        )
    if len(jobs) > 25:
        raise CompilationError(
            "MODEL_SIZE_LIMIT_EXCEEDED", "Bounded scheduling MILP limit is 25 jobs."
        )

    var_names: list[str] = []
    var_kinds: list[str] = []
    var_lb: list[float] = []
    var_ub: list[float] = []
    obj_coeffs: list[float] = []

    s_idx: dict[str, int] = {}
    t_idx: dict[str, int] = {}
    is_makespan = oid in {"OBJ-P02-MAKESPAN", "OBJ-FOOD-MAKESPAN"}
    sense_sign = 1.0 if objective_spec.sense == "minimize" else -1.0

    for j in jobs:
        stp = int(init_setup.get((j, m), 0))
        dur = int(proc_ticks[(j, m)])
        rel = int(rel_ticks[j])
        lb = max(
            rel + stp
            if instance.constraint_config.release_applies_to == "SETUP_AND_PROCESSING"
            else rel,
            stp,
        )
        s_idx[j] = len(var_names)
        var_names.append(f"start:{j}")
        var_kinds.append("integer")
        var_lb.append(float(lb))
        var_ub.append(float(horizon))
        obj_coeffs.append(0.0)

    cmax_idx = len(var_names)
    var_names.append("makespan")
    var_kinds.append("integer")
    var_lb.append(0.0)
    var_ub.append(float(horizon))
    obj_coeffs.append(sense_sign * 1.0 if is_makespan else 0.0)

    for j in jobs:
        t_idx[j] = len(var_names)
        var_names.append(f"tard:{j}")
        var_kinds.append("integer")
        var_lb.append(0.0)
        var_ub.append(float(horizon))
        obj_coeffs.append(0.0 if is_makespan else sense_sign * 1.0)

    # Disjunctive binary ordering variables z[a,b] = 1 iff a precedes b on machine m
    z_idx: dict[tuple[str, str], int] = {}
    for i_a, a in enumerate(jobs):
        for b in jobs[i_a + 1 :]:
            z_idx[(a, b)] = len(var_names)
            var_names.append(f"ord:{a}:{b}")
            var_kinds.append("binary")
            var_lb.append(0.0)
            var_ub.append(1.0)
            obj_coeffs.append(0.0)

    con_names: list[str] = []
    triplets: list[tuple[int, int, float]] = []
    con_lb: list[float] = []
    con_ub: list[float] = []

    # Tight big-M derived strictly from horizon
    big_m = float(horizon + 1)

    for j in jobs:
        dur = float(int(proc_ticks[(j, m)]))
        due = float(int(due_ticks[j]))
        # makespan >= start[j] + dur  =>  start[j] - makespan <= -dur
        r1 = len(con_names)
        con_names.append(f"makespan:{j}")
        con_lb.append(-math.inf)
        con_ub.append(-dur)
        triplets.extend([(r1, s_idx[j], 1.0), (r1, cmax_idx, -1.0)])
        # tard[j] >= start[j] + dur - due  =>  start[j] - tard[j] <= due - dur
        r2 = len(con_names)
        con_names.append(f"tard:{j}")
        con_lb.append(-math.inf)
        con_ub.append(due - dur)
        triplets.extend([(r2, s_idx[j], 1.0), (r2, t_idx[j], -1.0)])
        # Horizon & hard deadline upper bound on start[j] + dur
        max_end = float(horizon)
        if "hard_deadlines" in enabled and j in params.get("hard_deadlines", {}):
            max_end = min(max_end, float(int(params["hard_deadlines"][j])))
        r3 = len(con_names)
        con_names.append(f"end_bound:{j}")
        con_lb.append(-math.inf)
        con_ub.append(max_end - dur)
        triplets.append((r3, s_idx[j], 1.0))

    for (a, b), zi in z_idx.items():
        dur_a = float(int(proc_ticks[(a, m)]))
        dur_b = float(int(proc_ticks[(b, m)]))
        # If z=1 (a before b): s_a + dur_a <= s_b  =>  s_a - s_b + M*z <= M - dur_a
        r1 = len(con_names)
        con_names.append(f"disj_ab:{a}:{b}")
        con_lb.append(-math.inf)
        con_ub.append(big_m - dur_a)
        triplets.extend([(r1, s_idx[a], 1.0), (r1, s_idx[b], -1.0), (r1, zi, big_m)])
        # If z=0 (b before a): s_b + dur_b <= s_a  =>  s_b - s_a - M*z <= -dur_b
        r2 = len(con_names)
        con_names.append(f"disj_ba:{a}:{b}")
        con_lb.append(-math.inf)
        con_ub.append(-dur_b)
        triplets.extend([(r2, s_idx[b], 1.0), (r2, s_idx[a], -1.0), (r2, zi, -big_m)])

    if "precedence" in enabled:
        for a, b in sorted(params["precedence_arcs"]):
            dur_a = float(int(proc_ticks[(a, m)]))
            r = len(con_names)
            con_names.append(f"prec:{a}:{b}")
            con_lb.append(-math.inf)
            con_ub.append(-dur_a)
            triplets.extend([(r, s_idx[a], 1.0), (r, s_idx[b], -1.0)])

    return CompiledLinearModel(
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        instance_digest=instance.instance_digest,
        objective_id=oid,
        numerical_policy_id=instance.numerical_policy_id,
        variable_names=tuple(var_names),
        variable_kinds=tuple(var_kinds),
        var_lb=tuple(var_lb),
        var_ub=tuple(var_ub),
        obj_coeffs=tuple(obj_coeffs),
        constraint_names=tuple(con_names),
        a_triplets=tuple(triplets),
        con_lb=tuple(con_lb),
        con_ub=tuple(con_ub),
        requires_milp=True,
        metadata={
            "family": "scheduling",
            "jobs": list(jobs),
            "machine": m,
            "start_vars": [[s_idx[j], j] for j in jobs],
            "proc_ticks": {j: int(proc_ticks[(j, m)]) for j in jobs},
            "sense": objective_spec.sense,
        },
    )
