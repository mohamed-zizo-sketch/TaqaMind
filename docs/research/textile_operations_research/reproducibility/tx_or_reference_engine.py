"""Consolidated research-only Textile Operations Research engine (Final Publication).

Closes TX-OR-EF-R01 through TX-OR-EF-R04 on top of all prior TX-OR gates:
- EF-R01: Exact analytical continuous minimax cost (KM1=37.5, KM2=62.5 -> 1250 CUR)
  and continuous minimax regret (KM1=50, KM2=50 -> max regret 200 CUR),
  independently verified across all 3 scenarios alongside original 4 sampled plans.
- EF-R02: Explicit bi-objective dominance classification & lexicographic
  tie-breaking (MO-P02-3J-LEX-TARD-AT-S2 -> T=3, S=2, Cmax=11), distinguishing
  primary-objective ties / dominated candidates from genuine 2-job tradeoffs.
- EF-R03: Complete persisted attempt evidence (instance.json, protocol.json,
  solver_config.json, authorization.json BEFORE solve, capture.json with raw_x
  & extracted_candidate, receipt.json) + verify_preserved_attempt_offline().
- EF-R04: Mandatory campaign success gate (validate_campaign_success_gate)
  active under Python -O (zero assert reliance); preserves evidence on failure.

Strictly research-only. Safe under Python -O.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import math
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import numpy as np
import scipy
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

MAX_SCALED_QTY = 10**12
MAX_SCALED_OBJ = 10**18
MIN_SUPPORTED_LP_DEMAND = 1e-6
INT_EXTRACTION_TOL = 1e-6


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_finite_real(val: Any) -> bool:
    if isinstance(val, bool):
        return False
    if isinstance(val, Decimal):
        return val.is_finite()
    if isinstance(val, (int, float)):
        return math.isfinite(float(val))
    return False


def _to_decimal(val: Any) -> Decimal:
    if isinstance(val, bool):
        raise ValueError("Boolean is not numeric.")
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError("Non-finite Decimal.")
        return val
    if isinstance(val, int):
        return Decimal(val)
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError("Non-finite float.")
        return Decimal(str(val))
    raise ValueError(f"Unsupported numeric type: {type(val).__name__}")


def canonicalize_value(val: Any) -> Any:
    if val is None or isinstance(val, (bool, int, str)):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError(f"Non-finite float: {val}")
        return val
    if isinstance(val, Decimal):
        if not val.is_finite():
            raise ValueError(f"Non-finite Decimal: {val}")
        return {"__decimal__": format(val.normalize(), "f")}
    if isinstance(val, set):
        items = [canonicalize_value(x) for x in val]
        items.sort(key=lambda x: json.dumps(x, sort_keys=True, separators=(",", ":")))
        return {"__set__": items}
    if isinstance(val, tuple):
        return {"__tuple__": [canonicalize_value(x) for x in val]}
    if isinstance(val, list):
        return [canonicalize_value(x) for x in val]
    if isinstance(val, dict):
        if all(isinstance(k, str) for k in val):
            if any(k in {"__set__", "__tuple__", "__tuple_map__", "__decimal__"} for k in val):
                raise ValueError("Reserved canonical tag key in user dict.")
            return {k: canonicalize_value(val[k]) for k in sorted(val)}
        if all(isinstance(k, tuple) and all(isinstance(p, str) for p in k) for k in val):
            entries = [[list(k), canonicalize_value(v)] for k, v in val.items()]
            entries.sort(key=lambda e: e[0])
            return {"__tuple_map__": entries}
        raise TypeError("Unsupported dict key types for canonical serialization.")
    raise TypeError(f"Unsupported object type: {type(val).__name__}")


def decanonicalize_value(val: Any) -> Any:
    if isinstance(val, dict):
        if set(val.keys()) == {"__decimal__"}:
            return Decimal(val["__decimal__"])
        if set(val.keys()) == {"__set__"}:
            return {decanonicalize_value(x) for x in val["__set__"]}
        if set(val.keys()) == {"__tuple__"}:
            return tuple(decanonicalize_value(x) for x in val["__tuple__"])
        if set(val.keys()) == {"__tuple_map__"}:
            return {tuple(k): decanonicalize_value(v) for k, v in val["__tuple_map__"]}
        return {k: decanonicalize_value(v) for k, v in val.items()}
    if isinstance(val, list):
        return [decanonicalize_value(x) for x in val]
    return val


def canonical_instance_digest(inst: dict[str, Any]) -> str:
    canon = canonicalize_value(inst)
    encoded = json.dumps(canon, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_exact_decimal_value(
    val: Any,
    *,
    scale: int,
    max_abs_scaled: int = MAX_SCALED_QTY,
) -> tuple[Decimal | None, str | None]:
    try:
        d = _to_decimal(val)
    except (ValueError, InvalidOperation) as exc:
        return None, f"NON_DECIMAL:{exc}"
    prod = d * Decimal(scale)
    if prod != prod.to_integral_value():
        return None, f"UNREPRESENTABLE_AT_SCALE:{d}(scale={scale})"
    iv = int(prod)
    if d != 0 and iv == 0:
        return None, f"TINY_VALUE_ERASURE:{d}"
    if abs(iv) > max_abs_scaled:
        return None, f"SCALED_OVERFLOW:{iv}(limit={max_abs_scaled})"
    return d, None


def compute_p01_arc_upper_bound(
    *,
    demand: Any,
    q_max: Any | None,
    cap_h: Any,
    setup_h: Any,
    proc_h: Any,
    batch_size: Any | None = None,
) -> dict[str, Any]:
    d_dec = _to_decimal(demand)
    c_dec = _to_decimal(cap_h)
    s_dec = _to_decimal(setup_h)
    p_dec = _to_decimal(proc_h)
    if s_dec > c_dec:
        return {
            "arc_usable": False,
            "reason": "SETUP_EXCEEDS_MACHINE_CAPACITY",
            "continuous_upper_bound": Decimal("0"),
            "discrete_max_lots": 0 if batch_size is not None else None,
        }
    cap_qty = (c_dec - s_dec) / p_dec
    upper = min(d_dec, cap_qty)
    if q_max is not None:
        upper = min(upper, _to_decimal(q_max))
    if batch_size is not None:
        b_dec = _to_decimal(batch_size)
        max_lots = int(upper // b_dec) if upper >= 0 else 0
        return {
            "arc_usable": max_lots > 0,
            "reason": "OK" if max_lots > 0 else "ZERO_DISCRETE_LOTS_FIT",
            "continuous_upper_bound": upper,
            "discrete_max_lots": max_lots,
            "discrete_max_qty": b_dec * max_lots,
        }
    return {
        "arc_usable": upper > 0,
        "reason": "OK" if upper > 0 else "SETUP_CONSUMES_ALL_CAPACITY",
        "continuous_upper_bound": upper,
        "discrete_max_lots": None,
    }


def validate_p01_instance(inst: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    orders: dict[str, Any] = inst.get("orders_demand", {})
    machines: dict[str, Any] = inst.get("machines_capacity_h", {})
    eligible: set[tuple[str, str]] = set(inst.get("eligible_arcs", set()))
    proc_h: dict[tuple[str, str], Any] = inst.get("proc_h_per_unit", {})
    var_cost: dict[tuple[str, str], Any] = inst.get("var_cost_per_unit", {})
    setup_h: dict[tuple[str, str], Any] = inst.get("setup_h_per_arc", {})
    fixed_cost: dict[tuple[str, str], Any] = inst.get("fixed_cost_per_arc", {})
    q_min: dict[tuple[str, str], Any] = inst.get("q_min_per_arc", {})
    q_max: dict[tuple[str, str], Any] = inst.get("q_max_per_arc", {})
    batch_size: dict[str, Any] = inst.get("batch_size_by_order", {})
    yarn_bom: dict[tuple[str, str], Any] = inst.get("yarn_bom_kg_per_unit", {})
    released_yarn: dict[str, Any] = inst.get("released_yarn_kg", {})
    policy = inst.get("numerical_policy", "DEC_LP_1E7_TOL")
    qty_scale = int(inst.get("qty_scale", 10**6))

    if policy not in {"DEC_LP_1E7_TOL", "DEC_1E12_1E18_EXACT"}:
        errors.append(f"INVALID_NUMERICAL_POLICY:{policy}")
    if not orders:
        errors.append("EMPTY_ORDER_POPULATION")
    if not machines:
        errors.append("EMPTY_MACHINE_POPULATION")
    if not eligible:
        errors.append("EMPTY_ELIGIBLE_ARCS")

    for o, d in orders.items():
        if not _is_finite_real(d) or _to_decimal(d) <= 0:
            errors.append(f"INVALID_ORDER_DEMAND:{o}")
            continue
        d_dec = _to_decimal(d)
        if policy == "DEC_LP_1E7_TOL" and float(d_dec) < MIN_SUPPORTED_LP_DEMAND:
            errors.append(f"UNSUPPORTED_SMALL_DEMAND_SCALE:{o}={d_dec}")
        if policy == "DEC_1E12_1E18_EXACT":
            _, err = validate_exact_decimal_value(d_dec, scale=qty_scale)
            if err:
                errors.append(f"DEMAND_SCALE_REJECTED:{o}:{err}")
        if o in batch_size:
            bs = batch_size[o]
            if not _is_finite_real(bs) or _to_decimal(bs) <= 0:
                errors.append(f"INVALID_BATCH_SIZE:{o}")
            elif d_dec % _to_decimal(bs) != 0:
                errors.append(f"DEMAND_INCOMPATIBLE_WITH_LOT_SIZE:{o}")

    for m, c in machines.items():
        if not _is_finite_real(c) or _to_decimal(c) < 0:
            errors.append(f"INVALID_MACHINE_CAPACITY:{m}")

    for r, avail in released_yarn.items():
        if not _is_finite_real(avail) or _to_decimal(avail) < 0:
            errors.append(f"INVALID_RELEASED_MATERIAL:{r}")

    for (r, o), coeff in yarn_bom.items():
        if r not in released_yarn:
            errors.append(f"BOM_REFERENCES_UNAVAILABLE_RESOURCE:{r}")
        if o not in orders:
            errors.append(f"BOM_REFERENCES_UNKNOWN_ORDER:{o}")
        if not _is_finite_real(coeff) or _to_decimal(coeff) < 0:
            errors.append(f"INVALID_MATERIAL_COEFFICIENT:({r},{o})")

    for o, m in sorted(eligible):
        if o not in orders:
            errors.append(f"ARC_REFERENCES_UNKNOWN_ORDER:({o},{m})")
        if m not in machines:
            errors.append(f"ARC_REFERENCES_UNKNOWN_MACHINE:({o},{m})")
        if (o, m) not in proc_h:
            errors.append(f"MISSING_PROC_COEFFICIENT:({o},{m})")
        elif not _is_finite_real(proc_h[(o, m)]) or _to_decimal(proc_h[(o, m)]) <= 0:
            errors.append(f"INVALID_PROC_COEFFICIENT:({o},{m})")
        if (o, m) not in var_cost:
            errors.append(f"MISSING_COST_COEFFICIENT:({o},{m})")
        elif not _is_finite_real(var_cost[(o, m)]):
            errors.append(f"INVALID_COST_COEFFICIENT:({o},{m})")
        if (o, m) in setup_h and (
            not _is_finite_real(setup_h[(o, m)]) or _to_decimal(setup_h[(o, m)]) < 0
        ):
            errors.append(f"INVALID_SETUP_TIME:({o},{m})")
        if (o, m) in fixed_cost and not _is_finite_real(fixed_cost[(o, m)]):
            errors.append(f"INVALID_FIXED_COST:({o},{m})")
        if (o, m) in q_min and (
            not _is_finite_real(q_min[(o, m)]) or _to_decimal(q_min[(o, m)]) < 0
        ):
            errors.append(f"INVALID_Q_MIN:({o},{m})")
        if (o, m) in q_max and (
            not _is_finite_real(q_max[(o, m)]) or _to_decimal(q_max[(o, m)]) < 0
        ):
            errors.append(f"INVALID_Q_MAX:({o},{m})")

    return {"instance_valid": len(errors) == 0, "errors": errors}


def verify_p01_candidate(
    inst: dict[str, Any],
    candidate_x: dict[tuple[str, str], Any],
    *,
    candidate_y: dict[tuple[str, str], Any] | None = None,
    candidate_n: dict[tuple[str, str], Any] | None = None,
    tol: float = 1e-7,
) -> dict[str, Any]:
    val = validate_p01_instance(inst)
    if not val["instance_valid"]:
        return {
            "instance_valid": False,
            "feasible": False,
            "errors": [f"INSTANCE_INVALID:{e}" for e in val["errors"]],
            "recomputed_cost_cur": None,
            "residuals": {},
        }

    policy = inst.get("numerical_policy", "DEC_LP_1E7_TOL")
    is_exact = policy == "DEC_1E12_1E18_EXACT"
    qty_scale = int(inst.get("qty_scale", 10**6))
    eff_tol = Decimal("0") if is_exact else Decimal(str(tol))

    orders = {k: _to_decimal(v) for k, v in inst["orders_demand"].items()}
    machines = {k: _to_decimal(v) for k, v in inst["machines_capacity_h"].items()}
    eligible: set[tuple[str, str]] = set(inst["eligible_arcs"])
    proc_h = {k: _to_decimal(v) for k, v in inst["proc_h_per_unit"].items()}
    var_cost = {k: _to_decimal(v) for k, v in inst["var_cost_per_unit"].items()}
    setup_h = {k: _to_decimal(v) for k, v in inst.get("setup_h_per_arc", {}).items()}
    fixed_cost = {k: _to_decimal(v) for k, v in inst.get("fixed_cost_per_arc", {}).items()}
    q_min = {k: _to_decimal(v) for k, v in inst.get("q_min_per_arc", {}).items()}
    q_max = {k: _to_decimal(v) for k, v in inst.get("q_max_per_arc", {}).items()}
    batch_size = {k: _to_decimal(v) for k, v in inst.get("batch_size_by_order", {}).items()}
    yarn_bom = {k: _to_decimal(v) for k, v in inst.get("yarn_bom_kg_per_unit", {}).items()}
    released_yarn = {k: _to_decimal(v) for k, v in inst.get("released_yarn_kg", {}).items()}

    requires_y = bool(setup_h or fixed_cost or q_min or inst.get("requires_activation_y", False))
    requires_n = bool(batch_size)

    errors: list[str] = []
    if requires_y and candidate_y is None:
        errors.append("MISSING_MANDATORY_ACTIVATION_Y")
    if requires_n and candidate_n is None:
        errors.append("MISSING_MANDATORY_DISCRETE_LOT_N")

    clean_x: dict[tuple[str, str], Decimal] = {arc: Decimal("0") for arc in eligible}
    for arc, raw_q in candidate_x.items():
        if arc not in eligible:
            errors.append(f"UNKNOWN_OR_INCOMPATIBLE_ARC:{arc}")
            continue
        if not _is_finite_real(raw_q):
            errors.append(f"INVALID_ALLOCATION_VALUE:{arc}={raw_q}")
            continue
        q_dec = _to_decimal(raw_q)
        if q_dec < -eff_tol:
            errors.append(f"NEGATIVE_ALLOCATION:{arc}={q_dec}")
            continue
        if is_exact:
            _, s_err = validate_exact_decimal_value(q_dec, scale=qty_scale)
            if s_err:
                errors.append(f"CANDIDATE_SCALE_REJECTED:{arc}:{s_err}")
                continue
        clean_x[arc] = max(Decimal("0"), q_dec)

    clean_y: dict[tuple[str, str], int] | None = None
    if candidate_y is not None:
        clean_y = {arc: 0 for arc in eligible}
        for arc, raw_y in candidate_y.items():
            if arc not in eligible:
                errors.append(f"UNKNOWN_Y_ARC:{arc}")
                continue
            if not _is_strict_int(raw_y) or raw_y not in (0, 1):
                errors.append(f"NON_BINARY_ACTIVATION:{arc}={raw_y}")
                continue
            clean_y[arc] = raw_y

    clean_n: dict[tuple[str, str], int] | None = None
    if candidate_n is not None:
        clean_n = {arc: 0 for arc in eligible}
        for arc, raw_n in candidate_n.items():
            if arc not in eligible:
                errors.append(f"UNKNOWN_N_ARC:{arc}")
                continue
            if not _is_strict_int(raw_n) or raw_n < 0:
                errors.append(f"INVALID_LOT_COUNT:{arc}={raw_n}")
                continue
            clean_n[arc] = raw_n

    demand_residuals: dict[str, float] = {}
    for o, req_d in orders.items():
        alloc_o = sum((clean_x[(oo, m)] for (oo, m) in eligible if oo == o), Decimal("0"))
        res = alloc_o - req_d
        demand_residuals[o] = float(res)
        if req_d > 0 and alloc_o == 0:
            errors.append(f"UNFULFILLED_MANDATORY_DEMAND:{o}")
        elif abs(res) > eff_tol:
            errors.append(f"DEMAND_CONSERVATION_VIOLATED:{o}(alloc={alloc_o},req={req_d})")

    for arc in sorted(eligible):
        o, m = arc
        xv = clean_x[arc]
        yv = clean_y[arc] if clean_y is not None else None
        s_arc = setup_h.get(arc, Decimal("0"))
        bnd = compute_p01_arc_upper_bound(
            demand=orders[o],
            q_max=q_max.get(arc),
            cap_h=machines[m],
            setup_h=s_arc,
            proc_h=proc_h[arc],
            batch_size=batch_size.get(o),
        )
        if xv > 0 and not bnd["arc_usable"]:
            errors.append(f"ARC_UNUSABLE:{arc}:{bnd['reason']}")
        if xv > bnd["continuous_upper_bound"] + eff_tol:
            errors.append(f"UPPER_BOUND_VIOLATED:{arc}(x={xv},U={bnd['continuous_upper_bound']})")
        if yv is not None:
            if yv == 0 and xv > eff_tol:
                errors.append(f"ALLOCATION_WITH_INACTIVE_Y:{arc}(x={xv},y=0)")
            if yv == 1 and arc in q_min and xv < q_min[arc] - eff_tol:
                errors.append(f"Q_MIN_VIOLATED:{arc}(x={xv},q_min={q_min[arc]})")
        if o in batch_size and clean_n is not None:
            nv = clean_n[arc]
            bs = batch_size[o]
            if abs(xv - bs * Decimal(nv)) > eff_tol:
                errors.append(f"DISCRETE_LOT_LINK_VIOLATED:{arc}(x={xv},b*n={bs * Decimal(nv)})")
            if bnd["discrete_max_lots"] is not None and nv > bnd["discrete_max_lots"]:
                errors.append(f"DISCRETE_MAX_LOTS_EXCEEDED:{arc}")

    machine_used_h: dict[str, Decimal] = {m: Decimal("0") for m in machines}
    for arc in eligible:
        _, m = arc
        xv = clean_x[arc]
        y_active = clean_y[arc] if clean_y is not None else 0
        machine_used_h[m] += xv * proc_h[arc] + setup_h.get(arc, Decimal("0")) * Decimal(y_active)
    cap_residuals: dict[str, float] = {}
    for m, cap_h in machines.items():
        used = machine_used_h[m]
        cap_residuals[m] = float(cap_h - used)
        if used > cap_h + eff_tol:
            errors.append(f"CAPACITY_VIOLATED:{m}(required={used},available={cap_h})")

    yarn_used: dict[str, Decimal] = {r: Decimal("0") for r in released_yarn}
    for o, m in eligible:
        xv = clean_x[(o, m)]
        if xv > 0:
            for (r, oo), coeff in yarn_bom.items():
                if oo == o:
                    yarn_used[r] += xv * coeff
    yarn_residuals: dict[str, float] = {}
    for r, avail in released_yarn.items():
        used = yarn_used[r]
        yarn_residuals[r] = float(avail - used)
        if used > avail + eff_tol:
            errors.append(f"MATERIAL_CONSERVATION_VIOLATED:{r}(required={used},released={avail})")

    total_cost = Decimal("0")
    for arc in eligible:
        xv = clean_x[arc]
        y_active = clean_y[arc] if clean_y is not None else 0
        total_cost += xv * var_cost[arc] + fixed_cost.get(arc, Decimal("0")) * Decimal(y_active)

    return {
        "instance_valid": True,
        "feasible": len(errors) == 0,
        "errors": errors,
        "recomputed_cost_cur": float(total_cost),
        "recomputed_cost_exact_str": format(total_cost.normalize(), "f"),
        "active_y_arc_count": sum(clean_y.values()) if clean_y is not None else 0,
        "positive_production_arc_count": sum(1 for v in clean_x.values() if v > 0),
        "total_physical_lots": sum(clean_n.values()) if clean_n is not None else None,
        "residuals": {
            "demand_residuals": demand_residuals,
            "machine_slack_h": cap_residuals,
            "material_slack_kg": yarn_residuals,
        },
    }


def validate_p02_instance(inst: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    jobs: set[str] = set(inst.get("jobs", set()))
    machines: set[str] = set(inst.get("machines", set()))
    eligible_m: dict[str, set[str]] = inst.get("eligible_machines", {})
    proc_ticks: dict[tuple[str, str], Any] = inst.get("proc_ticks", {})
    release_ticks: dict[str, Any] = inst.get("release_ticks", {})
    due_ticks: dict[str, Any] = inst.get("due_ticks", {})
    init_setup: dict[tuple[str, str], Any] = inst.get("initial_setup_ticks", {})
    setup_ticks: dict[tuple[str, str, str], Any] = inst.get("setup_ticks", {})
    outages: dict[str, list[tuple[Any, Any]]] = inst.get("machine_outages", {})
    precedence: list[tuple[str, str]] = inst.get("precedence_arcs", [])
    weights: dict[str, Any] | None = inst.get("tardiness_weights")
    horizon = inst.get("horizon_ticks")
    rel_mode = inst.get("release_applies_to", "PROCESSING_ONLY")

    if rel_mode not in {"PROCESSING_ONLY", "SETUP_AND_PROCESSING"}:
        errors.append(f"INVALID_RELEASE_MODE:{rel_mode}")
    if not jobs:
        errors.append("EMPTY_JOB_POPULATION")
    if not machines:
        errors.append("EMPTY_MACHINE_POPULATION")
    if not _is_strict_int(horizon) or horizon <= 0:
        errors.append("INVALID_HORIZON_TICKS")

    for j in sorted(jobs):
        if j not in eligible_m or not eligible_m[j]:
            errors.append(f"JOB_HAS_NO_ELIGIBLE_MACHINES:{j}")
        else:
            for m in sorted(eligible_m[j]):
                if m not in machines:
                    errors.append(f"ELIGIBLE_UNKNOWN_MACHINE:({j},{m})")
                if (j, m) not in proc_ticks:
                    errors.append(f"MISSING_PROC_TICKS:({j},{m})")
                elif not _is_strict_int(proc_ticks[(j, m)]) or proc_ticks[(j, m)] <= 0:
                    errors.append(f"INVALID_PROC_TICKS:({j},{m})={proc_ticks[(j, m)]}")
                if (m, j) in init_setup and (
                    not _is_strict_int(init_setup[(m, j)]) or init_setup[(m, j)] < 0
                ):
                    errors.append(f"INVALID_INITIAL_SETUP:({m},{j})")
        if j not in release_ticks or not _is_strict_int(release_ticks[j]) or release_ticks[j] < 0:
            errors.append(f"INVALID_OR_MISSING_RELEASE_TICK:{j}")
        if j not in due_ticks or not _is_strict_int(due_ticks[j]) or due_ticks[j] < 0:
            errors.append(f"INVALID_OR_MISSING_DUE_TICK:{j}")

    for pred, succ in precedence:
        if pred not in jobs or succ not in jobs:
            errors.append(f"PRECEDENCE_UNKNOWN_JOB:({pred}->{succ})")
        elif pred == succ:
            errors.append(f"PRECEDENCE_SELF_LOOP:{pred}")

    if weights is not None:
        for j, w in weights.items():
            if j not in jobs:
                errors.append(f"TARDINESS_WEIGHT_UNKNOWN_JOB:{j}")
            elif not _is_strict_int(w) or w < 0:
                errors.append(f"INVALID_TARDINESS_WEIGHT:{j}={w}")

    for (m, i, j), st in setup_ticks.items():
        if m not in machines or i not in jobs or j not in jobs:
            errors.append(f"SETUP_UNKNOWN_ENTITY:({m},{i},{j})")
        elif not _is_strict_int(st) or st < 0:
            errors.append(f"INVALID_SETUP_TICK:({m},{i},{j})={st}")

    for m, intervals in outages.items():
        if m not in machines:
            errors.append(f"OUTAGE_UNKNOWN_MACHINE:{m}")
        for a, b in intervals:
            if not (_is_strict_int(a) and _is_strict_int(b)) or a < 0 or b <= a:
                errors.append(f"INVALID_OUTAGE_INTERVAL:{m}:({a},{b})")

    return {"instance_valid": len(errors) == 0, "errors": errors}


def _intervals_overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
    return a0 < b1 and b0 < a1


def verify_p02_candidate(
    inst: dict[str, Any],
    candidate_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    val = validate_p02_instance(inst)
    if not val["instance_valid"]:
        return {
            "instance_valid": False,
            "feasible": False,
            "errors": [f"INSTANCE_INVALID:{e}" for e in val["errors"]],
            "recomputed_metrics": None,
        }

    jobs: set[str] = set(inst["jobs"])
    eligible_m: dict[str, set[str]] = inst["eligible_machines"]
    proc_ticks: dict[tuple[str, str], int] = inst["proc_ticks"]
    release_ticks: dict[str, int] = inst["release_ticks"]
    due_ticks: dict[str, int] = inst["due_ticks"]
    weights: dict[str, int] = inst.get("tardiness_weights") or {j: 1 for j in jobs}
    init_setup: dict[tuple[str, str], int] = inst["initial_setup_ticks"]
    setup_ticks: dict[tuple[str, str, str], int] = inst["setup_ticks"]
    outages: dict[str, list[tuple[int, int]]] = inst.get("machine_outages", {})
    precedence: list[tuple[str, str]] = inst.get("precedence_arcs", [])
    horizon: int = inst["horizon_ticks"]
    rel_mode: str = inst.get("release_applies_to", "PROCESSING_ONLY")

    errors: list[str] = []
    seen_jobs: set[str] = set()
    by_machine: dict[str, list[dict[str, Any]]] = {}
    job_times: dict[str, tuple[int, int]] = {}

    for row in candidate_rows:
        j = row.get("job")
        m = row.get("machine")
        s_t = row.get("start_tick")
        e_t = row.get("end_tick")

        if j not in jobs:
            errors.append(f"UNKNOWN_JOB:{j}")
            continue
        if j in seen_jobs:
            errors.append(f"DUPLICATE_JOB:{j}")
            continue
        seen_jobs.add(j)

        if m not in eligible_m[j]:
            errors.append(f"INELIGIBLE_MACHINE:({j},{m})")
            continue
        if not (_is_strict_int(s_t) and _is_strict_int(e_t)):
            errors.append(f"NON_INTEGER_TICKS:{j}")
            continue
        expected_end = s_t + proc_ticks[(j, m)]
        if e_t != expected_end:
            errors.append(f"DURATION_MISMATCH:{j}(end={e_t},expected={expected_end})")
        if s_t < release_ticks[j]:
            errors.append(f"RELEASE_VIOLATED:{j}(start={s_t},release={release_ticks[j]})")
        if e_t > horizon:
            errors.append(f"HORIZON_EXCEEDED:{j}(end={e_t},horizon={horizon})")

        for oa, ob in outages.get(m, []):
            if _intervals_overlap(s_t, e_t, oa, ob):
                errors.append(f"PROCESSING_OVERLAPS_OUTAGE:{j}@{m}")

        job_times[j] = (s_t, e_t)
        by_machine.setdefault(m, []).append({"job": j, "start_tick": s_t, "end_tick": e_t})

    missing_jobs = sorted(jobs - seen_jobs)
    if missing_jobs:
        errors.append(f"MISSING_MANDATORY_JOBS:{missing_jobs}")

    for pred, succ in precedence:
        if pred in job_times and succ in job_times:
            if job_times[succ][0] < job_times[pred][1]:
                errors.append(f"PRECEDENCE_VIOLATED:({pred}->{succ})")

    total_setup = 0
    for m, m_rows in sorted(by_machine.items()):
        m_rows.sort(key=lambda r: (r["start_tick"], r["end_tick"]))
        for idx, cur in enumerate(m_rows):
            j = cur["job"]
            s_t = cur["start_tick"]
            if idx == 0:
                if (m, j) not in init_setup:
                    errors.append(f"MISSING_OR_PROHIBITED_INITIAL_SETUP:({m},{j})")
                    continue
                st = init_setup[(m, j)]
                setup_start, setup_end = s_t - st, s_t
                if setup_start < 0:
                    errors.append(f"INITIAL_SETUP_BEFORE_ZERO:({m},{j})")
            else:
                prev = m_rows[idx - 1]
                i = prev["job"]
                prev_end = prev["end_tick"]
                if (m, i, j) not in setup_ticks:
                    errors.append(f"MISSING_OR_PROHIBITED_TRANSITION:({m},{i}->{j})")
                    continue
                st = setup_ticks[(m, i, j)]
                if s_t < prev_end + st:
                    errors.append(f"OVERLAP_OR_INSUFFICIENT_SETUP:({m},{i}->{j})")
                setup_start, setup_end = s_t - st, s_t

            if rel_mode == "SETUP_AND_PROCESSING" and setup_start < release_ticks[j]:
                errors.append(f"SETUP_BEFORE_RELEASE:{j}(setup_start={setup_start})")

            if st > 0:
                for oa, ob in outages.get(m, []):
                    if _intervals_overlap(setup_start, setup_end, oa, ob):
                        errors.append(f"SETUP_OVERLAPS_OUTAGE:{j}@{m}")
            total_setup += st

    total_weighted_tardiness = 0
    makespan = 0
    job_metrics: dict[str, dict[str, int]] = {}
    for j in sorted(job_times):
        s_t, e_t = job_times[j]
        lateness = e_t - due_ticks[j]
        tardiness = max(0, lateness)
        total_weighted_tardiness += weights.get(j, 1) * tardiness
        makespan = max(makespan, e_t)
        job_metrics[j] = {
            "start_tick": s_t,
            "end_tick": e_t,
            "lateness_ticks": lateness,
            "tardiness_ticks": tardiness,
        }

    return {
        "instance_valid": True,
        "feasible": len(errors) == 0,
        "errors": errors,
        "recomputed_metrics": {
            "total_weighted_tardiness_ticks": total_weighted_tardiness,
            "total_setup_ticks": total_setup,
            "makespan_ticks": makespan,
            "job_metrics": job_metrics,
        },
    }


def classify_biobjective_dominance(
    points: list[dict[str, Any]],
    *,
    key_1: str = "tardiness",
    key_2: str = "setup",
) -> list[dict[str, Any]]:
    """Explicit Pareto dominance classifier for minimization pairs (EF-R02)."""
    labeled: list[dict[str, Any]] = []
    for idx, p in enumerate(points):
        v1, v2 = p[key_1], p[key_2]
        dominated_by: list[int] = []
        for j_idx, q in enumerate(points):
            if j_idx == idx:
                continue
            q1, q2 = q[key_1], q[key_2]
            if (q1 <= v1 and q2 <= v2) and (q1 < v1 or q2 < v2):
                dominated_by.append(j_idx)
        labeled.append(
            {
                **p,
                "is_non_dominated": len(dominated_by) == 0,
                "dominated_by_indices": dominated_by,
            }
        )
    return labeled


def _extract_strict_int(raw_val: float, name: str) -> tuple[int | None, str | None]:
    if not math.isfinite(raw_val):
        return None, f"NONFINITE_INT_VAR:{name}={raw_val}"
    nearest = int(round(raw_val))
    if abs(raw_val - nearest) > INT_EXTRACTION_TOL:
        return None, f"FRACTIONAL_INT_VAR:{name}={raw_val}"
    return nearest, None


def solve_p01_highs(
    inst: dict[str, Any],
    *,
    time_limit_s: float = 10.0,
    max_active_y_cap: int | None = None,
    objective_mode: str = "OBJ-P01-COST",
) -> dict[str, Any]:
    orders = sorted(inst["orders_demand"].keys())
    machines = sorted(inst["machines_capacity_h"].keys())
    arcs = sorted(inst["eligible_arcs"])
    proc_h = inst["proc_h_per_unit"]
    var_cost = inst["var_cost_per_unit"]
    setup_h = inst.get("setup_h_per_arc", {})
    fixed_cost = inst.get("fixed_cost_per_arc", {})
    q_min = inst.get("q_min_per_arc", {})
    q_max = inst.get("q_max_per_arc", {})
    batch_size = inst.get("batch_size_by_order", {})
    yarn_bom = inst.get("yarn_bom_kg_per_unit", {})
    released_yarn = inst.get("released_yarn_kg", {})

    has_y = bool(
        setup_h
        or fixed_cost
        or q_min
        or inst.get("requires_activation_y", False)
        or max_active_y_cap is not None
        or objective_mode == "OBJ-P01-ACTIVE-Y"
    )
    has_n = bool(batch_size)
    is_mip = has_y or has_n

    n_arcs = len(arcs)
    x_idx = {a: i for i, a in enumerate(arcs)}
    y_idx = {a: n_arcs + i for i, a in enumerate(arcs)} if has_y else {}
    n_offset = n_arcs + (n_arcs if has_y else 0)
    n_idx = {a: n_offset + i for i, a in enumerate(arcs)} if has_n else {}
    n_vars = n_offset + (n_arcs if has_n else 0)

    c = np.zeros(n_vars, dtype=float)
    lb = np.zeros(n_vars, dtype=float)
    ub = np.full(n_vars, np.inf, dtype=float)
    integrality = np.zeros(n_vars, dtype=int)

    upper_map: dict[tuple[str, str], float] = {}
    for a in arcs:
        o, m = a
        bnd = compute_p01_arc_upper_bound(
            demand=inst["orders_demand"][o],
            q_max=q_max.get(a),
            cap_h=inst["machines_capacity_h"][m],
            setup_h=setup_h.get(a, 0),
            proc_h=proc_h[a],
            batch_size=batch_size.get(o),
        )
        u_val = float(bnd["continuous_upper_bound"])
        upper_map[a] = u_val
        ub[x_idx[a]] = u_val
        if objective_mode == "OBJ-P01-COST":
            c[x_idx[a]] = float(var_cost[a])
        if has_y:
            c[y_idx[a]] = (
                1.0 if objective_mode == "OBJ-P01-ACTIVE-Y" else float(fixed_cost.get(a, 0))
            )
            ub[y_idx[a]] = 1.0
            integrality[y_idx[a]] = 1
        if has_n:
            ub[n_idx[a]] = float(bnd["discrete_max_lots"] or 0)
            integrality[n_idx[a]] = 1

    rows: list[np.ndarray] = []
    cl: list[float] = []
    cu: list[float] = []

    for o in orders:
        r = np.zeros(n_vars)
        for a in arcs:
            if a[0] == o:
                r[x_idx[a]] = 1.0
        rows.append(r)
        cl.append(float(inst["orders_demand"][o]))
        cu.append(float(inst["orders_demand"][o]))

    for m in machines:
        r = np.zeros(n_vars)
        for a in arcs:
            if a[1] == m:
                r[x_idx[a]] = float(proc_h[a])
                if has_y and a in setup_h:
                    r[y_idx[a]] = float(setup_h[a])
        rows.append(r)
        cl.append(-np.inf)
        cu.append(float(inst["machines_capacity_h"][m]))

    for res_id in sorted(released_yarn):
        r = np.zeros(n_vars)
        for a in arcs:
            if (res_id, a[0]) in yarn_bom:
                r[x_idx[a]] = float(yarn_bom[(res_id, a[0])])
        rows.append(r)
        cl.append(-np.inf)
        cu.append(float(released_yarn[res_id]))

    if has_y:
        for a in arcs:
            r_u = np.zeros(n_vars)
            r_u[x_idx[a]] = 1.0
            r_u[y_idx[a]] = -upper_map[a]
            rows.append(r_u)
            cl.append(-np.inf)
            cu.append(0.0)
            if a in q_min and float(q_min[a]) > 0.0:
                r_l = np.zeros(n_vars)
                r_l[x_idx[a]] = -1.0
                r_l[y_idx[a]] = float(q_min[a])
                rows.append(r_l)
                cl.append(-np.inf)
                cu.append(0.0)
        if max_active_y_cap is not None:
            r_cap = np.zeros(n_vars)
            for a in arcs:
                r_cap[y_idx[a]] = 1.0
            rows.append(r_cap)
            cl.append(-np.inf)
            cu.append(float(max_active_y_cap))

    if has_n:
        for a in arcs:
            if a[0] in batch_size:
                r_d = np.zeros(n_vars)
                r_d[x_idx[a]] = 1.0
                r_d[n_idx[a]] = -float(batch_size[a[0]])
                rows.append(r_d)
                cl.append(0.0)
                cu.append(0.0)

    passed_opts = (
        {"time_limit": time_limit_s, "mip_rel_gap": 0.0} if is_mip else {"time_limit": time_limit_s}
    )
    unsupported_opts = ["threads (not exposed in scipy.optimize)", "seed (not exposed in scipy)"]

    t0 = time.perf_counter()
    if is_mip:
        res = milp(
            c=c,
            integrality=integrality,
            bounds=Bounds(lb, ub),
            constraints=LinearConstraint(np.vstack(rows), cl, cu),
            options=passed_opts,
        )
    else:
        a_ub_r, b_ub_v, a_eq_r, b_eq_v = [], [], [], []
        for row, lo, hi in zip(rows, cl, cu, strict=True):
            if lo == hi:
                a_eq_r.append(row)
                b_eq_v.append(lo)
            else:
                if np.isfinite(hi):
                    a_ub_r.append(row)
                    b_ub_v.append(hi)
                if np.isfinite(lo):
                    a_ub_r.append(-row)
                    b_ub_v.append(-lo)
        res = linprog(
            c=c,
            A_ub=np.vstack(a_ub_r) if a_ub_r else None,
            b_ub=np.array(b_ub_v) if b_ub_v else None,
            A_eq=np.vstack(a_eq_r) if a_eq_r else None,
            b_eq=np.array(b_eq_v) if b_eq_v else None,
            bounds=list(zip(lb, ub, strict=True)),
            method="highs",
            options=passed_opts,
        )
    wall = time.perf_counter() - t0
    status_map = {0: "NATIVE_OPTIMAL", 2: "INFEASIBLE", 1: "TIMEOUT_OR_LIMIT"}
    nat_status = status_map.get(int(res.status), f"STATUS_{res.status}")

    extraction_errors: list[str] = []
    cand = None
    raw_x = [float(v) for v in res.x] if res.x is not None else None
    if res.x is not None:
        cx = {a: float(res.x[x_idx[a]]) for a in arcs}
        cy = None
        cn = None
        if has_y:
            cy = {}
            for a in arcs:
                iv, err = _extract_strict_int(float(res.x[y_idx[a]]), f"y:{a}")
                if err:
                    extraction_errors.append(err)
                else:
                    cy[a] = iv
        if has_n:
            cn = {}
            for a in arcs:
                iv, err = _extract_strict_int(float(res.x[n_idx[a]]), f"n:{a}")
                if err:
                    extraction_errors.append(err)
                else:
                    cn[a] = iv
        cand = {"x": cx, "y": cy, "n": cn}

    direct_bound = getattr(res, "mip_dual_bound", None)
    if direct_bound is not None:
        best_bound, b_src = float(direct_bound), "DIRECT_NATIVE_BOUND"
    elif (not is_mip) and int(res.status) == 0 and res.fun is not None:
        best_bound, b_src = float(res.fun), "DERIVED_FROM_LP_OPTIMAL"
    else:
        best_bound, b_src = None, "UNAVAILABLE_BOUND"

    direct_gap = getattr(res, "mip_gap", None)
    if direct_gap is not None:
        gap_val, g_src = float(direct_gap), "DIRECT_NATIVE_GAP"
    elif (not is_mip) and int(res.status) == 0:
        gap_val, g_src = 0.0, "DERIVED_LP_ZERO_GAP"
    else:
        gap_val, g_src = None, "NOT_APPLICABLE"

    return {
        "native_status": nat_status,
        "raw_status_code": int(res.status),
        "raw_message": str(getattr(res, "message", "")),
        "passed_options": passed_opts,
        "unsupported_options": unsupported_opts,
        "candidate_available": cand is not None and not extraction_errors,
        "extraction_errors": extraction_errors,
        "raw_x_values": raw_x,
        "native_objective": float(res.fun) if res.fun is not None else None,
        "native_best_bound": best_bound,
        "bound_source": b_src,
        "native_gap": gap_val,
        "gap_source": g_src,
        "wall_time_s": round(wall, 6),
        "extracted_candidate": cand,
    }


def solve_p02_highs_milp(
    inst: dict[str, Any],
    *,
    objective_mode: str = "OBJ-P02-TARD",
    tardiness_cap: int | None = None,
    setup_cap: int | None = None,
    time_limit_s: float = 10.0,
) -> dict[str, Any]:
    jobs = sorted(inst["jobs"])
    machines = sorted(inst["machines"])
    elig = inst["eligible_machines"]
    proc = inst["proc_ticks"]
    rel = inst["release_ticks"]
    due = inst["due_ticks"]
    weights = inst.get("tardiness_weights") or {j: 1 for j in jobs}
    init_setup = inst["initial_setup_ticks"]
    setup_ticks = inst["setup_ticks"]
    outages = inst.get("machine_outages", {})
    precedence = inst.get("precedence_arcs", [])
    horizon = int(inst["horizon_ticks"])
    rel_mode = inst.get("release_applies_to", "PROCESSING_ONLY")

    var_names: list[str] = []
    idx: dict[str, int] = {}
    lbs: list[float] = []
    ubs: list[float] = []
    ints: list[int] = []
    costs: list[float] = []

    def _add_var(name: str, lo: float, hi: float, is_int: int, cost: float = 0.0) -> int:
        i = len(var_names)
        var_names.append(name)
        idx[name] = i
        lbs.append(lo)
        ubs.append(hi)
        ints.append(is_int)
        costs.append(cost)
        return i

    for j in jobs:
        _add_var(f"s:{j}", float(rel[j]), float(horizon), 1, 0.0)
        t_cost = float(weights.get(j, 1)) if objective_mode == "OBJ-P02-TARD" else 0.0
        _add_var(f"T:{j}", 0.0, float(horizon), 1, t_cost)
        for m in sorted(elig[j]):
            _add_var(f"z:{j}:{m}", 0.0, 1.0, 1, 0.0)
            if (m, j) in init_setup:
                st = init_setup[(m, j)]
                u_cost = float(st) if objective_mode == "OBJ-P02-SETUP" else 0.0
                _add_var(f"u0:{m}:{j}", 0.0, 1.0, 1, u_cost)
            for k, _ in enumerate(outages.get(m, [])):
                _add_var(f"oa:{j}:{m}:{k}", 0.0, 1.0, 1, 0.0)

    for m in machines:
        m_jobs = [j for j in jobs if m in elig[j]]
        for i in m_jobs:
            for j in m_jobs:
                if i != j and (m, i, j) in setup_ticks:
                    st = setup_ticks[(m, i, j)]
                    u_cost = float(st) if objective_mode == "OBJ-P02-SETUP" else 0.0
                    _add_var(f"u:{m}:{i}:{j}", 0.0, 1.0, 1, u_cost)
        for j in m_jobs:
            _add_var(f"uend:{m}:{j}", 0.0, 1.0, 1, 0.0)

    n_vars = len(var_names)
    rows: list[np.ndarray] = []
    cl: list[float] = []
    cu: list[float] = []

    def _con(coeffs: dict[str, float], lo: float, hi: float) -> None:
        r = np.zeros(n_vars)
        for k, v in coeffs.items():
            r[idx[k]] += v
        rows.append(r)
        cl.append(lo)
        cu.append(hi)

    for j in jobs:
        _con({f"z:{j}:{m}": 1.0 for m in elig[j]}, 1.0, 1.0)
        h_c = {f"s:{j}": 1.0}
        t_c = {f"T:{j}": 1.0, f"s:{j}": -1.0}
        for m in elig[j]:
            h_c[f"z:{j}:{m}"] = float(proc[(j, m)])
            t_c[f"z:{j}:{m}"] = -float(proc[(j, m)])
        _con(h_c, -np.inf, float(horizon))
        _con(t_c, -float(due[j]), np.inf)

        if rel_mode == "SETUP_AND_PROCESSING":
            sr_c: dict[str, float] = {f"s:{j}": 1.0}
            for m in elig[j]:
                if f"u0:{m}:{j}" in idx:
                    sr_c[f"u0:{m}:{j}"] = -float(init_setup[(m, j)])
                for i in jobs:
                    if f"u:{m}:{i}:{j}" in idx:
                        sr_c[f"u:{m}:{i}:{j}"] = -float(setup_ticks[(m, i, j)])
            _con(sr_c, float(rel[j]), np.inf)

    for pred, succ in precedence:
        p_c: dict[str, float] = {f"s:{succ}": 1.0, f"s:{pred}": -1.0}
        for m in elig[pred]:
            p_c[f"z:{pred}:{m}"] = -float(proc[(pred, m)])
        _con(p_c, 0.0, np.inf)

    if tardiness_cap is not None:
        _con({f"T:{j}": float(weights.get(j, 1)) for j in jobs}, -np.inf, float(tardiness_cap))
    if setup_cap is not None:
        s_c: dict[str, float] = {}
        for k in idx:
            if k.startswith("u0:"):
                _, m, j = k.split(":")
                s_c[k] = float(init_setup[(m, j)])
            elif k.startswith("u:"):
                _, m, i, j = k.split(":")
                s_c[k] = float(setup_ticks[(m, i, j)])
        _con(s_c, -np.inf, float(setup_cap))

    for m in machines:
        m_jobs = [j for j in jobs if m in elig[j]]
        u0_vars = [f"u0:{m}:{j}" for j in m_jobs if f"u0:{m}:{j}" in idx]
        if u0_vars:
            _con({k: 1.0 for k in u0_vars}, -np.inf, 1.0)
        for j in m_jobs:
            in_c: dict[str, float] = {f"z:{j}:{m}": -1.0}
            if f"u0:{m}:{j}" in idx:
                in_c[f"u0:{m}:{j}"] = 1.0
            for i in m_jobs:
                if f"u:{m}:{i}:{j}" in idx:
                    in_c[f"u:{m}:{i}:{j}"] = 1.0
            _con(in_c, 0.0, 0.0)

            out_c: dict[str, float] = {f"z:{j}:{m}": -1.0, f"uend:{m}:{j}": 1.0}
            for k in m_jobs:
                if f"u:{m}:{j}:{k}" in idx:
                    out_c[f"u:{m}:{j}:{k}"] = 1.0
            _con(out_c, 0.0, 0.0)

            if f"u0:{m}:{j}" in idx:
                _con({f"s:{j}": 1.0, f"u0:{m}:{j}": -float(init_setup[(m, j)])}, 0.0, np.inf)

            for k_idx, (oa, ob) in enumerate(outages.get(m, [])):
                pt = float(proc[(j, m)])
                st_in = max(
                    [init_setup.get((m, j), 0)]
                    + [setup_ticks[(m, i, j)] for i in m_jobs if (m, i, j) in setup_ticks]
                )
                big_m = float(horizon + st_in + pt)
                _con(
                    {f"s:{j}": 1.0, f"oa:{j}:{m}:{k_idx}": -big_m, f"z:{j}:{m}": big_m},
                    -np.inf,
                    float(oa) - pt + big_m,
                )
                c_after: dict[str, float] = {
                    f"s:{j}": 1.0,
                    f"oa:{j}:{m}:{k_idx}": -big_m,
                    f"z:{j}:{m}": -big_m,
                }
                if f"u0:{m}:{j}" in idx and init_setup[(m, j)] > 0:
                    c_after[f"u0:{m}:{j}"] = -float(init_setup[(m, j)])
                for i in m_jobs:
                    if f"u:{m}:{i}:{j}" in idx and setup_ticks[(m, i, j)] > 0:
                        c_after[f"u:{m}:{i}:{j}"] = -float(setup_ticks[(m, i, j)])
                _con(c_after, float(ob) - 2.0 * big_m, np.inf)

        for i in m_jobs:
            for j in m_jobs:
                if f"u:{m}:{i}:{j}" in idx:
                    st = float(setup_ticks[(m, i, j)])
                    pt_i = float(proc[(i, m)])
                    big_m = float(horizon + st - rel[j])
                    _con(
                        {f"s:{j}": 1.0, f"s:{i}": -1.0, f"u:{m}:{i}:{j}": -big_m},
                        pt_i + st - big_m,
                        np.inf,
                    )

    passed_opts = {"time_limit": time_limit_s, "mip_rel_gap": 0.0}
    unsupported_opts = ["threads (not exposed in scipy.optimize)", "seed (not exposed in scipy)"]

    t0 = time.perf_counter()
    res = milp(
        c=np.array(costs),
        integrality=np.array(ints),
        bounds=Bounds(np.array(lbs), np.array(ubs)),
        constraints=LinearConstraint(np.vstack(rows), np.array(cl), np.array(cu)),
        options=passed_opts,
    )
    wall = time.perf_counter() - t0
    status_map = {0: "NATIVE_OPTIMAL", 2: "INFEASIBLE", 1: "TIMEOUT_OR_LIMIT"}
    nat_status = status_map.get(int(res.status), f"STATUS_{res.status}")

    extraction_errors: list[str] = []
    cand = None
    raw_x = [float(v) for v in res.x] if res.x is not None else None
    if res.x is not None:
        cand = []
        for j in jobs:
            assigned_m = max(elig[j], key=lambda mm: res.x[idx[f"z:{j}:{mm}"]])
            z_val, z_err = _extract_strict_int(float(res.x[idx[f"z:{j}:{assigned_m}"]]), f"z:{j}")
            s_val, s_err = _extract_strict_int(float(res.x[idx[f"s:{j}"]]), f"s:{j}")
            if z_err:
                extraction_errors.append(z_err)
            if s_err:
                extraction_errors.append(s_err)
            if z_val == 1 and s_val is not None:
                cand.append(
                    {
                        "job": j,
                        "machine": assigned_m,
                        "start_tick": s_val,
                        "end_tick": s_val + int(proc[(j, assigned_m)]),
                    }
                )

    direct_bound = getattr(res, "mip_dual_bound", None)
    best_bound = float(direct_bound) if direct_bound is not None else None
    b_src = "DIRECT_NATIVE_BOUND" if direct_bound is not None else "UNAVAILABLE_BOUND"
    direct_gap = getattr(res, "mip_gap", None)
    gap_val = float(direct_gap) if direct_gap is not None else None
    g_src = "DIRECT_NATIVE_GAP" if direct_gap is not None else "NOT_APPLICABLE"

    return {
        "native_status": nat_status,
        "raw_status_code": int(res.status),
        "raw_message": str(getattr(res, "message", "")),
        "passed_options": passed_opts,
        "unsupported_options": unsupported_opts,
        "candidate_available": cand is not None and not extraction_errors,
        "extraction_errors": extraction_errors,
        "raw_x_values": raw_x,
        "native_objective": float(res.fun) if res.fun is not None else None,
        "native_best_bound": best_bound,
        "bound_source": b_src,
        "native_gap": gap_val,
        "gap_source": g_src,
        "wall_time_s": round(wall, 6),
        "extracted_candidate": cand,
    }


# ---------------------------------------------------------------------------
# EF-R03: Complete Persisted Attempt Evidence & Offline Re-Verification
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AttemptAuthorityBundle:
    authorization_id: str
    execution_attempt_id: str
    exp_id: str
    problem_family: str
    objective_mode: str
    caps: dict[str, int | None]
    protocol_digest: str
    instance_digest: str
    solver_config_digest: str
    created_at_utc: str
    solver_version: str


def execute_authorized_run(
    *,
    attempts_root: Path,
    exp_id: str,
    inst: dict[str, Any],
    family: str,
    objective_mode: str,
    max_active_y_cap: int | None = None,
    tardiness_cap: int | None = None,
    setup_cap: int | None = None,
) -> dict[str, Any]:
    """Persist complete canonical payloads + auth BEFORE solve & full capture (EF-R03)."""
    canon_inst = canonicalize_value(inst)
    inst_digest = canonical_instance_digest(inst)
    attempt_uid = uuid.uuid4().hex[:12]
    utc_now = datetime.now(UTC).isoformat()
    exec_attempt_id = f"ATTEMPT-{exp_id}-{attempt_uid}"
    caps = {
        "max_active_y_cap": max_active_y_cap,
        "tardiness_cap": tardiness_cap,
        "setup_cap": setup_cap,
    }
    proto_payload = {
        "protocol_id": "TX-OR-FINAL-PUB-PROTO-V3",
        "scipy_version": scipy.__version__,
        "problem_family": family,
        "objective_mode": objective_mode,
        "caps": caps,
    }
    proto_digest = canonical_instance_digest(proto_payload)
    cfg_payload = {"time_limit_s": 10.0, "objective_mode": objective_mode, "caps": caps}
    cfg_digest = canonical_instance_digest(cfg_payload)
    auth_id = f"AUTH-{exp_id}-{attempt_uid}"

    attempt_dir = attempts_root / exec_attempt_id
    attempt_dir.mkdir(parents=True, exist_ok=False)

    # Persist complete payloads + authorization BEFORE calling solver (EF-R03)
    (attempt_dir / "instance.json").write_text(
        json.dumps({"instance_digest": inst_digest, "canonical_payload": canon_inst}, indent=2)
        + "\n",
        encoding="utf-8",
    )
    (attempt_dir / "protocol.json").write_text(
        json.dumps({"protocol_digest": proto_digest, "payload": proto_payload}, indent=2) + "\n",
        encoding="utf-8",
    )
    (attempt_dir / "solver_config.json").write_text(
        json.dumps({"solver_config_digest": cfg_digest, "payload": cfg_payload}, indent=2) + "\n",
        encoding="utf-8",
    )

    auth = AttemptAuthorityBundle(
        authorization_id=auth_id,
        execution_attempt_id=exec_attempt_id,
        exp_id=exp_id,
        problem_family=family,
        objective_mode=objective_mode,
        caps=caps,
        protocol_digest=proto_digest,
        instance_digest=inst_digest,
        solver_config_digest=cfg_digest,
        created_at_utc=utc_now,
        solver_version=f"scipy=={scipy.__version__}",
    )
    (attempt_dir / "authorization.json").write_text(
        json.dumps(asdict(auth), indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )

    if family == "TX-OR-P01":
        raw = solve_p01_highs(
            inst,
            time_limit_s=10.0,
            max_active_y_cap=max_active_y_cap,
            objective_mode=objective_mode,
        )
    else:
        raw = solve_p02_highs_milp(
            inst,
            objective_mode=objective_mode,
            tardiness_cap=tardiness_cap,
            setup_cap=setup_cap,
            time_limit_s=10.0,
        )

    persisted_cand = (
        canonicalize_value(raw["extracted_candidate"])
        if raw["extracted_candidate"] is not None
        else None
    )
    capture_id = f"CAP-{exp_id}-{attempt_uid}"
    cap_body = {
        "capture_id": capture_id,
        "execution_attempt_id": exec_attempt_id,
        "authorization_id": auth_id,
        "native_status": raw["native_status"],
        "raw_status_code": raw["raw_status_code"],
        "raw_message": raw["raw_message"],
        "passed_options": raw["passed_options"],
        "unsupported_options": raw["unsupported_options"],
        "candidate_available": raw["candidate_available"],
        "extraction_errors": raw["extraction_errors"],
        "raw_x_values": raw["raw_x_values"],
        "extracted_candidate": persisted_cand,
        "native_objective": raw["native_objective"],
        "native_best_bound": raw["native_best_bound"],
        "bound_source": raw["bound_source"],
        "native_gap": raw["native_gap"],
        "gap_source": raw["gap_source"],
        "wall_time_s": raw["wall_time_s"],
    }
    cap_digest = hashlib.sha256(
        json.dumps(cap_body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()
    cap_record = {**cap_body, "capture_digest": cap_digest}
    (attempt_dir / "capture.json").write_text(
        json.dumps(cap_record, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )

    # Independent verification
    if raw["native_status"] == "INFEASIBLE":
        ver_summary: dict[str, Any] = {
            "final_disposition": "INFEASIBLE",
            "verifier_feasible": False,
            "recomputed_objective": None,
            "native_vs_recomputed_match": "NOT_APPLICABLE",
            "residuals": {},
            "errors": [],
        }
    elif not raw["candidate_available"]:
        ver_summary = {
            "final_disposition": "NUMERICAL_REJECTION",
            "verifier_feasible": False,
            "recomputed_objective": None,
            "native_vs_recomputed_match": "NOT_APPLICABLE",
            "residuals": {},
            "errors": raw["extraction_errors"],
        }
    elif family == "TX-OR-P01":
        c = raw["extracted_candidate"]
        ver = verify_p01_candidate(inst, c["x"], candidate_y=c["y"], candidate_n=c["n"])
        cap_ok = max_active_y_cap is None or ver["active_y_arc_count"] <= max_active_y_cap
        recomp = (
            ver["active_y_arc_count"]
            if objective_mode == "OBJ-P01-ACTIVE-Y"
            else ver["recomputed_cost_cur"]
        )
        match = (
            ver["feasible"]
            and cap_ok
            and raw["native_objective"] is not None
            and math.isclose(float(recomp), raw["native_objective"], rel_tol=1e-7, abs_tol=1e-7)
        )
        ver_summary = {
            "final_disposition": "VERIFIED_FEASIBLE" if match else "CANDIDATE_REJECTED",
            "verifier_feasible": ver["feasible"] and cap_ok,
            "recomputed_objective": recomp,
            "recomputed_cost_cur": ver["recomputed_cost_cur"],
            "active_y_arc_count": ver["active_y_arc_count"],
            "positive_production_arc_count": ver["positive_production_arc_count"],
            "native_vs_recomputed_match": "MATCH" if match else "MISMATCH",
            "residuals": ver["residuals"],
            "errors": ver["errors"],
        }
    else:
        ver = verify_p02_candidate(inst, raw["extracted_candidate"])
        m = ver["recomputed_metrics"]
        t_val = m["total_weighted_tardiness_ticks"]
        s_val = m["total_setup_ticks"]
        cmax_val = m["makespan_ticks"]
        cap_ok = (tardiness_cap is None or t_val <= tardiness_cap) and (
            setup_cap is None or s_val <= setup_cap
        )
        recomp = t_val if objective_mode == "OBJ-P02-TARD" else s_val
        match = (
            ver["feasible"]
            and cap_ok
            and raw["native_objective"] is not None
            and math.isclose(float(recomp), raw["native_objective"], abs_tol=1e-6)
        )
        ver_summary = {
            "final_disposition": "VERIFIED_FEASIBLE" if match else "CANDIDATE_REJECTED",
            "verifier_feasible": ver["feasible"] and cap_ok,
            "recomputed_objective": recomp,
            "tardiness_ticks": t_val,
            "setup_ticks": s_val,
            "makespan_ticks": cmax_val,
            "native_vs_recomputed_match": "MATCH" if match else "MISMATCH",
            "residuals": {},
            "errors": ver["errors"],
        }

    receipt_basis = {
        "authorization_id": auth_id,
        "execution_attempt_id": exec_attempt_id,
        "capture_id": capture_id,
        "capture_digest": cap_digest,
        "instance_digest": inst_digest,
        "ver_summary": ver_summary,
    }
    receipt_id = f"RCPT-{exp_id}-{canonical_instance_digest(receipt_basis)[:10]}"
    receipt = {
        "receipt_id": receipt_id,
        "exp_id": exp_id,
        "authorization_id": auth_id,
        "execution_attempt_id": exec_attempt_id,
        "capture_id": capture_id,
        "capture_digest": cap_digest,
        "instance_digest": inst_digest,
        "protocol_digest": proto_digest,
        "native_status": raw["native_status"],
        **ver_summary,
    }
    (attempt_dir / "receipt.json").write_text(
        json.dumps(receipt, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    return {
        "attempt_dir": str(attempt_dir),
        "authorization": asdict(auth),
        "capture": cap_record,
        "receipt": receipt,
    }


def verify_preserved_attempt_offline(attempt_dir: Path) -> dict[str, Any]:
    """Independently re-verify a persisted attempt from disk WITHOUT rerunning solver (EF-R03)."""
    required_files = [
        "instance.json",
        "protocol.json",
        "solver_config.json",
        "authorization.json",
        "capture.json",
        "receipt.json",
    ]
    missing = [f for f in required_files if not (attempt_dir / f).exists()]
    if missing:
        return {"offline_verified": False, "errors": [f"MISSING_FILES:{missing}"]}

    inst_doc = json.loads((attempt_dir / "instance.json").read_text(encoding="utf-8"))
    proto_doc = json.loads((attempt_dir / "protocol.json").read_text(encoding="utf-8"))
    cfg_doc = json.loads((attempt_dir / "solver_config.json").read_text(encoding="utf-8"))
    auth = json.loads((attempt_dir / "authorization.json").read_text(encoding="utf-8"))
    cap = json.loads((attempt_dir / "capture.json").read_text(encoding="utf-8"))
    rcpt = json.loads((attempt_dir / "receipt.json").read_text(encoding="utf-8"))

    errors: list[str] = []
    inst = decanonicalize_value(inst_doc["canonical_payload"])
    if canonical_instance_digest(inst) != auth["instance_digest"]:
        errors.append("INSTANCE_DIGEST_MISMATCH")
    if canonical_instance_digest(proto_doc["payload"]) != auth["protocol_digest"]:
        errors.append("PROTOCOL_DIGEST_MISMATCH")
    if canonical_instance_digest(cfg_doc["payload"]) != auth["solver_config_digest"]:
        errors.append("SOLVER_CONFIG_DIGEST_MISMATCH")

    cap_without_digest = {k: v for k, v in cap.items() if k != "capture_digest"}
    recomputed_cap_digest = hashlib.sha256(
        json.dumps(
            cap_without_digest, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    ).hexdigest()
    if recomputed_cap_digest != cap["capture_digest"]:
        errors.append("CAPTURE_DIGEST_MISMATCH")
    if rcpt["capture_digest"] != cap["capture_digest"]:
        errors.append("RECEIPT_CAPTURE_DIGEST_MISMATCH")

    if cap["candidate_available"] and cap["extracted_candidate"] is not None:
        cand = decanonicalize_value(cap["extracted_candidate"])
        fam = auth["problem_family"]
        caps = auth["caps"]
        if fam == "TX-OR-P01":
            ver = verify_p01_candidate(
                inst, cand["x"], candidate_y=cand["y"], candidate_n=cand["n"]
            )
            if not ver["feasible"]:
                errors.append(f"OFFLINE_P01_INFEASIBLE:{ver['errors']}")
            if (
                caps.get("max_active_y_cap") is not None
                and ver["active_y_arc_count"] > caps["max_active_y_cap"]
            ):
                errors.append("OFFLINE_Y_CAP_VIOLATED")
        else:
            ver = verify_p02_candidate(inst, cand)
            if not ver["feasible"]:
                errors.append(f"OFFLINE_P02_INFEASIBLE:{ver['errors']}")
            m = ver["recomputed_metrics"]
            if caps.get("setup_cap") is not None and m["total_setup_ticks"] > caps["setup_cap"]:
                errors.append("OFFLINE_SETUP_CAP_VIOLATED")
            if (
                caps.get("tardiness_cap") is not None
                and m["total_weighted_tardiness_ticks"] > caps["tardiness_cap"]
            ):
                errors.append("OFFLINE_TARDINESS_CAP_VIOLATED")

    return {
        "offline_verified": len(errors) == 0,
        "errors": errors,
        "receipt_id": rcpt["receipt_id"],
    }


# ---------------------------------------------------------------------------
# EF-R04: Mandatory Campaign Success Gate (Active under Python -O)
# ---------------------------------------------------------------------------


def validate_campaign_success_gate(
    *,
    run_results: list[dict[str, Any]],
    robust_eval: list[dict[str, Any]],
) -> dict[str, Any]:
    """Explicit fail-closed campaign verification gate (zero assert reliance)."""
    errors: list[str] = []
    if not run_results:
        errors.append("NO_REPORTING_RUNS")

    offline_checks: list[dict[str, Any]] = []
    for run in run_results:
        rcpt = run["receipt"]
        exp_id = rcpt["exp_id"]
        if rcpt["native_status"] != "NATIVE_OPTIMAL":
            errors.append(f"UNEXPECTED_NATIVE_STATUS:{exp_id}:{rcpt['native_status']}")
        if not rcpt["verifier_feasible"]:
            errors.append(f"VERIFIER_REJECTED:{exp_id}:{rcpt['errors']}")
        if rcpt["native_vs_recomputed_match"] != "MATCH":
            errors.append(f"OBJECTIVE_MISMATCH:{exp_id}")
        recomp = rcpt["recomputed_objective"]
        if recomp is None or not _is_finite_real(recomp):
            errors.append(f"NONFINITE_OBJECTIVE:{exp_id}")
        off = verify_preserved_attempt_offline(Path(run["attempt_dir"]))
        offline_checks.append({"exp_id": exp_id, **off})
        if not off["offline_verified"]:
            errors.append(f"OFFLINE_VERIFICATION_FAILED:{exp_id}:{off['errors']}")

    by_plan = {r["plan_id"]: r for r in robust_eval}
    p_cost = by_plan.get("PLAN-E-CONT-MINIMAX-COST")
    p_reg = by_plan.get("PLAN-C-ROBUST-50-50")
    if (
        p_cost is None
        or not p_cost["robustly_feasible_all_scenarios"]
        or not math.isclose(float(p_cost["worst_case_cost_cur"]), 1250.0)
        or not math.isclose(float(p_cost["max_regret_cur"]), 250.0)
    ):
        errors.append("CONTINUOUS_MINIMAX_COST_VERIFICATION_FAILED")
    if (
        p_reg is None
        or not p_reg["robustly_feasible_all_scenarios"]
        or not math.isclose(float(p_reg["worst_case_cost_cur"]), 1300.0)
        or not math.isclose(float(p_reg["max_regret_cur"]), 200.0)
    ):
        errors.append("CONTINUOUS_MINIMAX_REGRET_VERIFICATION_FAILED")

    if errors:
        raise RuntimeError(f"CAMPAIGN_SUCCESS_GATE_FAILED: {errors}")

    return {
        "gate_passed": True,
        "verified_runs": len(run_results),
        "offline_checks": offline_checks,
    }


def run_tx_or_ef_campaign(out_dir: Path) -> dict[str, Any]:
    """Execute successor TX-OR-E/F campaign with R01..R04 closures & success gate."""
    out_dir.mkdir(parents=True, exist_ok=True)
    attempts_root = out_dir / "attempts"
    attempts_root.mkdir(parents=True, exist_ok=True)

    # 1. MO-P01: Cost vs Active Setup Arcs
    mo_p01_inst = {
        "orders_demand": {"W1": 100.0, "W2": 100.0},
        "machines_capacity_h": {"L1": 16.0, "L2": 24.0},
        "eligible_arcs": {("W1", "L1"), ("W1", "L2"), ("W2", "L1"), ("W2", "L2")},
        "proc_h_per_unit": {
            ("W1", "L1"): 0.10,
            ("W1", "L2"): 0.10,
            ("W2", "L1"): 0.10,
            ("W2", "L2"): 0.10,
        },
        "setup_h_per_arc": {
            ("W1", "L1"): 1.0,
            ("W1", "L2"): 1.0,
            ("W2", "L1"): 1.0,
            ("W2", "L2"): 1.0,
        },
        "var_cost_per_unit": {
            ("W1", "L1"): 8.0,
            ("W1", "L2"): 13.0,
            ("W2", "L1"): 9.0,
            ("W2", "L2"): 12.0,
        },
        "fixed_cost_per_arc": {
            ("W1", "L1"): 60.0,
            ("W1", "L2"): 60.0,
            ("W2", "L1"): 60.0,
            ("W2", "L2"): 60.0,
        },
        "q_min_per_arc": {
            ("W1", "L1"): 20.0,
            ("W1", "L2"): 20.0,
            ("W2", "L1"): 20.0,
            ("W2", "L2"): 20.0,
        },
        "numerical_policy": "DEC_LP_1E7_TOL",
    }
    r_p01_y2 = execute_authorized_run(
        attempts_root=attempts_root,
        exp_id="MO-P01-EPS-Y2",
        inst=mo_p01_inst,
        family="TX-OR-P01",
        objective_mode="OBJ-P01-COST",
        max_active_y_cap=2,
    )
    r_p01_y3 = execute_authorized_run(
        attempts_root=attempts_root,
        exp_id="MO-P01-EPS-Y3",
        inst=mo_p01_inst,
        family="TX-OR-P01",
        objective_mode="OBJ-P01-COST",
        max_active_y_cap=3,
    )

    # 2. MO-P02: 3-job dominance, primary ties & lexicographic tie-breaking (EF-R02)
    mo_p02_3j = {
        "jobs": {"J1", "J2", "J3"},
        "machines": {"L1"},
        "eligible_machines": {"J1": {"L1"}, "J2": {"L1"}, "J3": {"L1"}},
        "proc_ticks": {("J1", "L1"): 3, ("J2", "L1"): 3, ("J3", "L1"): 3},
        "release_ticks": {"J1": 0, "J2": 0, "J3": 0},
        "due_ticks": {"J1": 4, "J2": 8, "J3": 12},
        "initial_setup_ticks": {("L1", "J1"): 0, ("L1", "J2"): 0, ("L1", "J3"): 0},
        "setup_ticks": {
            ("L1", "J1", "J2"): 3,
            ("L1", "J1", "J3"): 1,
            ("L1", "J2", "J1"): 1,
            ("L1", "J2", "J3"): 3,
            ("L1", "J3", "J1"): 2,
            ("L1", "J3", "J2"): 1,
        },
        "horizon_ticks": 25,
        "release_applies_to": "PROCESSING_ONLY",
    }
    r_p02_t = execute_authorized_run(
        attempts_root=attempts_root,
        exp_id="MO-P02-3J-TARD",
        inst=mo_p02_3j,
        family="TX-OR-P02",
        objective_mode="OBJ-P02-TARD",
    )
    r_p02_s = execute_authorized_run(
        attempts_root=attempts_root,
        exp_id="MO-P02-3J-SETUP",
        inst=mo_p02_3j,
        family="TX-OR-P02",
        objective_mode="OBJ-P02-SETUP",
    )
    r_p02_lex = execute_authorized_run(
        attempts_root=attempts_root,
        exp_id="MO-P02-3J-LEX-TARD-AT-S2",
        inst=mo_p02_3j,
        family="TX-OR-P02",
        objective_mode="OBJ-P02-TARD",
        setup_cap=2,
    )

    p02_enum_raw: list[dict[str, Any]] = []
    for perm in itertools.permutations(["J1", "J2", "J3"]):
        cur_t = 0
        rows = []
        for idx_p, j in enumerate(perm):
            st = 0 if idx_p == 0 else mo_p02_3j["setup_ticks"][("L1", perm[idx_p - 1], j)]
            s_t = cur_t + st
            e_t = s_t + 3
            cur_t = e_t
            rows.append({"job": j, "machine": "L1", "start_tick": s_t, "end_tick": e_t})
        m = verify_p02_candidate(mo_p02_3j, rows)["recomputed_metrics"]
        p02_enum_raw.append(
            {
                "sequence": list(perm),
                "tardiness": m["total_weighted_tardiness_ticks"],
                "setup": m["total_setup_ticks"],
                "makespan": m["makespan_ticks"],
            }
        )
    p02_enum_labeled = classify_biobjective_dominance(p02_enum_raw)

    # 3. ROB-P01: 3-Scenario Benchmarks + 4 Sampled Plans + Continuous Minimax Cost (EF-R01)
    rob_scenarios: dict[str, dict[str, Any]] = {
        "SCN-NOMINAL": {
            "orders_demand": {"K1": 100.0},
            "machines_capacity_h": {"KM1": 12.0, "KM2": 12.0},
            "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
            "proc_h_per_unit": {("K1", "KM1"): 0.10, ("K1", "KM2"): 0.10},
            "var_cost_per_unit": {("K1", "KM1"): 10.0, ("K1", "KM2"): 14.0},
            "yarn_bom_kg_per_unit": {("Y1", "K1"): 1.0},
            "released_yarn_kg": {"Y1": 120.0},
            "numerical_policy": "DEC_LP_1E7_TOL",
        },
        "SCN-TIGHT-KM1": {
            "orders_demand": {"K1": 100.0},
            "machines_capacity_h": {"KM1": 6.0, "KM2": 12.0},
            "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
            "proc_h_per_unit": {("K1", "KM1"): 0.10, ("K1", "KM2"): 0.10},
            "var_cost_per_unit": {("K1", "KM1"): 10.0, ("K1", "KM2"): 14.0},
            "yarn_bom_kg_per_unit": {("Y1", "K1"): 1.0},
            "released_yarn_kg": {"Y1": 120.0},
            "numerical_policy": "DEC_LP_1E7_TOL",
        },
        "SCN-COST-SHIFT": {
            "orders_demand": {"K1": 100.0},
            "machines_capacity_h": {"KM1": 8.0, "KM2": 12.0},
            "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
            "proc_h_per_unit": {("K1", "KM1"): 0.10, ("K1", "KM2"): 0.10},
            "var_cost_per_unit": {("K1", "KM1"): 15.0, ("K1", "KM2"): 11.0},
            "yarn_bom_kg_per_unit": {("Y1", "K1"): 1.0},
            "released_yarn_kg": {"Y1": 120.0},
            "numerical_policy": "DEC_LP_1E7_TOL",
        },
    }

    scn_benchmarks: dict[str, float] = {}
    rob_runs: list[dict[str, Any]] = []
    for s_id, s_inst in rob_scenarios.items():
        run = execute_authorized_run(
            attempts_root=attempts_root,
            exp_id=f"ROB-BENCH-{s_id}",
            inst=s_inst,
            family="TX-OR-P01",
            objective_mode="OBJ-P01-COST",
        )
        rob_runs.append(run)
        scn_benchmarks[s_id] = float(run["receipt"]["recomputed_objective"])

    candidate_common_plans = {
        "PLAN-A-NOMINAL": {("K1", "KM1"): 100.0, ("K1", "KM2"): 0.0},
        "PLAN-B-ROBUST-60-40": {("K1", "KM1"): 60.0, ("K1", "KM2"): 40.0},
        "PLAN-C-ROBUST-50-50": {("K1", "KM1"): 50.0, ("K1", "KM2"): 50.0},
        "PLAN-D-KM2-ONLY": {("K1", "KM1"): 0.0, ("K1", "KM2"): 100.0},
        "PLAN-E-CONT-MINIMAX-COST": {("K1", "KM1"): 37.5, ("K1", "KM2"): 62.5},
    }

    robust_eval: list[dict[str, Any]] = []
    for p_name, cand_x in candidate_common_plans.items():
        feas_all = True
        scn_costs: dict[str, float | None] = {}
        scn_regrets: dict[str, float | None] = {}
        for s_id, s_inst in rob_scenarios.items():
            v = verify_p01_candidate(s_inst, cand_x)
            if not v["feasible"]:
                feas_all = False
                scn_costs[s_id] = None
                scn_regrets[s_id] = None
            else:
                cost = float(v["recomputed_cost_cur"])
                scn_costs[s_id] = cost
                scn_regrets[s_id] = round(cost - scn_benchmarks[s_id], 6)
        worst_cost = max(c for c in scn_costs.values() if c is not None) if feas_all else None
        max_regret = max(r for r in scn_regrets.values() if r is not None) if feas_all else None
        robust_eval.append(
            {
                "plan_id": p_name,
                "km1_kg": cand_x[("K1", "KM1")],
                "km2_kg": cand_x[("K1", "KM2")],
                "robustly_feasible_all_scenarios": feas_all,
                "scenario_costs": scn_costs,
                "scenario_regrets": scn_regrets,
                "worst_case_cost_cur": worst_cost,
                "max_regret_cur": max_regret,
            }
        )

    all_runs = [r_p01_y2, r_p01_y3, r_p02_t, r_p02_s, r_p02_lex, *rob_runs]

    # Persist summary BEFORE evaluating success gate so evidence is always preserved (EF-R04)
    summary = {
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "scipy_version": scipy.__version__,
        "native_reporting_runs_count": len(all_runs),
        "mo_p01_receipts": [r_p01_y2["receipt"], r_p01_y3["receipt"]],
        "mo_p02_receipts": [r_p02_t["receipt"], r_p02_s["receipt"], r_p02_lex["receipt"]],
        "mo_p02_offline_enumeration_6_perms": p02_enum_labeled,
        "rob_p01_scenario_benchmarks": scn_benchmarks,
        "rob_p01_common_plan_evaluation": robust_eval,
    }
    (out_dir / "TX_OR_Pub_Campaign_Summary.json").write_text(
        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )

    gate_outcome = validate_campaign_success_gate(run_results=all_runs, robust_eval=robust_eval)
    (out_dir / "TX_OR_Pub_Offline_and_Gate_Verification.json").write_text(
        json.dumps(gate_outcome, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )

    print(
        f"TX_OR_FINAL_CAMPAIGN_VERIFIED_OK (native_runs={len(all_runs)}, "
        f"offline_verified={len(gate_outcome['offline_checks'])}, plans={len(robust_eval)})"
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Textile OR final verified campaign.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(r"D:\Textile_OR_Research\Final_Publication\Evidence"),
    )
    args = parser.parse_args()
    run_tx_or_ef_campaign(args.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
