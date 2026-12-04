"""Authoritative structural & domain admission validation (OR-WP03-B final closure).

Consolidates payload shape, entity-reference integrity, required coefficient
coverage, numeric policy compliance, and scenario derivation authority in one
shared validation boundary consumed by both admission and independent verifiers.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict

from .contracts import (
    InputProvenanceRecord,
    MathFamily,
    NumericalPolicyId,
    ObjectiveSpecification,
    OptimizationInstance,
    ProvenanceOrigin,
    RequestAdmissionStatus,
    ScenarioDefinition,
    derive_scenario_instance,
)
from .registry import OptimizationRegistry

_EXACT_DECIMAL_POLICIES = {
    NumericalPolicyId.DEC_1E12_1E18_EXACT,
    NumericalPolicyId.IRON_KL_EXACT,
}
_SCALAR_NUM_MAP_KEYS = {
    "orders_demand",
    "demands",
    "lots_supply",
    "lots_available",
    "machines_capacity_h",
    "release_ticks",
    "due_ticks",
}
_NONNEG_SCALAR_MAP_KEYS = {
    "orders_demand",
    "demands",
    "lots_supply",
    "lots_available",
    "machines_capacity_h",
    "release_ticks",
    "due_ticks",
}
_PAIR_NUM_MAP_KEYS = {
    "unit_costs",
    "proc_h_per_unit",
    "var_cost_per_unit",
    "proc_ticks",
    "initial_setup_ticks",
}
_NONNEG_PAIR_MAP_KEYS = {
    "proc_h_per_unit",
    "proc_ticks",
    "initial_setup_ticks",
}
_ALLOC_COEFF_PAIR_KEYS = {"proc_h_per_unit", "var_cost_per_unit", "unit_costs"}
_ID_LIST_KEYS = {"jobs", "machines", "batches", "lines"}
_ELIGIBLE_MAP_KEYS = {"eligible_machines", "eligible_lines"}


class StructuralAdmissionResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: RequestAdmissionStatus
    errors: tuple[str, ...] = ()
    note: str = ""


def _is_nonempty_id(val: Any) -> bool:
    return isinstance(val, str) and bool(val.strip())


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _check_numeric_leaf(
    val: Any,
    path: str,
    policy_id: NumericalPolicyId,
    errors: list[str],
    *,
    require_nonneg: bool = False,
) -> None:
    if isinstance(val, bool):
        errors.append(f"BOOLEAN_IN_NUMERIC_FIELD:{path}")
        return
    if val is None or isinstance(val, str):
        errors.append(f"NON_NUMERIC_VALUE:{path}")
        return
    if policy_id == NumericalPolicyId.INT_TICKS_V1:
        if not isinstance(val, int):
            errors.append(f"NON_INTEGER_UNDER_INT_TICKS:{path}")
            return
        if require_nonneg and val < 0:
            errors.append(f"NEGATIVE_PHYSICAL_QUANTITY:{path}")
        return
    if policy_id in _EXACT_DECIMAL_POLICIES:
        if isinstance(val, float):
            errors.append(f"FLOAT_PROHIBITED_UNDER_EXACT_POLICY:{path}")
            return
        if isinstance(val, Decimal):
            if not val.is_finite():
                errors.append(f"NONFINITE_DECIMAL:{path}")
                return
            if require_nonneg and val < 0:
                errors.append(f"NEGATIVE_PHYSICAL_QUANTITY:{path}")
            return
        if isinstance(val, int):
            if require_nonneg and val < 0:
                errors.append(f"NEGATIVE_PHYSICAL_QUANTITY:{path}")
            return
        errors.append(f"UNSUPPORTED_NUMERIC_TYPE:{path}")
        return
    if isinstance(val, float):
        if not math.isfinite(val):
            errors.append(f"NONFINITE_FLOAT:{path}")
            return
        if require_nonneg and val < 0.0:
            errors.append(f"NEGATIVE_PHYSICAL_QUANTITY:{path}")
        return
    if isinstance(val, Decimal):
        if not val.is_finite():
            errors.append(f"NONFINITE_DECIMAL:{path}")
            return
        if require_nonneg and val < 0:
            errors.append(f"NEGATIVE_PHYSICAL_QUANTITY:{path}")
        return
    if isinstance(val, int):
        if require_nonneg and val < 0:
            errors.append(f"NEGATIVE_PHYSICAL_QUANTITY:{path}")
        return
    errors.append(f"UNSUPPORTED_NUMERIC_TYPE:{path}")


def _validate_id_collection(val: Any, key: str, errors: list[str]) -> set[str]:
    if not isinstance(val, (tuple, list)):
        errors.append(f"INVALID_IDENTIFIER_COLLECTION:{key}")
        return set()
    if len(val) == 0:
        errors.append(f"EMPTY_IDENTIFIER_COLLECTION:{key}")
        return set()
    seen: set[str] = set()
    for idx, item in enumerate(val):
        if not _is_nonempty_id(item):
            errors.append(f"INVALID_IDENTIFIER_ITEM:{key}[{idx}]")
        elif item in seen:
            errors.append(f"DUPLICATE_IDENTIFIERS:{key}:{item}")
        else:
            seen.add(item)
    return seen


def _validate_scalar_num_map(
    val: Any, key: str, policy_id: NumericalPolicyId, errors: list[str]
) -> set[str]:
    if not isinstance(val, Mapping) or len(val) == 0:
        errors.append(f"NONEMPTY_MAPPING_REQUIRED:{key}")
        return set()
    req_nonneg = key in _NONNEG_SCALAR_MAP_KEYS
    keys_out: set[str] = set()
    for k, v in val.items():
        if not _is_nonempty_id(k):
            errors.append(f"INVALID_MAPPING_KEY:{key}")
            continue
        keys_out.add(k)
        _check_numeric_leaf(
            v, f"parameters.{key}.{k}", policy_id, errors, require_nonneg=req_nonneg
        )
    return keys_out


def _validate_pair_num_map(
    val: Any, key: str, policy_id: NumericalPolicyId, errors: list[str]
) -> set[tuple[str, str]]:
    if not isinstance(val, Mapping) or len(val) == 0:
        errors.append(f"NONEMPTY_PAIR_MAPPING_REQUIRED:{key}")
        return set()
    req_nonneg = key in _NONNEG_PAIR_MAP_KEYS
    pairs_out: set[tuple[str, str]] = set()
    for k, v in val.items():
        if not (isinstance(k, tuple) and len(k) == 2 and all(_is_nonempty_id(p) for p in k)):
            errors.append(f"INVALID_PAIR_KEY:{key}")
            continue
        pairs_out.add((k[0], k[1]))
        _check_numeric_leaf(
            v, f"parameters.{key}.{k[0]}:{k[1]}", policy_id, errors, require_nonneg=req_nonneg
        )
    return pairs_out


def _validate_arc_set(
    val: Any, key: str, errors: list[str], *, allow_empty: bool = False
) -> set[tuple[str, str]]:
    if not isinstance(val, (frozenset, set, tuple, list)):
        errors.append(f"INVALID_ARC_COLLECTION:{key}")
        return set()
    if not allow_empty and len(val) == 0:
        errors.append(f"EMPTY_ARC_COLLECTION:{key}")
        return set()
    arcs_out: set[tuple[str, str]] = set()
    for item in val:
        if not (
            isinstance(item, tuple) and len(item) == 2 and all(_is_nonempty_id(p) for p in item)
        ):
            errors.append(f"INVALID_ARC_ELEMENT:{key}")
        else:
            arcs_out.add((item[0], item[1]))
    return arcs_out


def _validate_eligible_resource_map(
    val: Any, key: str, valid_items: set[str], valid_res: set[str], errors: list[str]
) -> dict[str, set[str]]:
    if not isinstance(val, Mapping) or len(val) == 0:
        errors.append(f"NONEMPTY_ELIGIBLE_MAP_REQUIRED:{key}")
        return {}
    out: dict[str, set[str]] = {}
    for item_id, res_set in val.items():
        if not _is_nonempty_id(item_id):
            errors.append(f"INVALID_ELIGIBLE_KEY:{key}")
            continue
        if valid_items and item_id not in valid_items:
            errors.append(f"UNKNOWN_ITEM_IN_ELIGIBLE_MAP:{key}:{item_id}")
        if not isinstance(res_set, (frozenset, set, tuple, list)) or len(res_set) == 0:
            errors.append(f"EMPTY_OR_INVALID_ELIGIBLE_RESOURCES:{key}:{item_id}")
            continue
        clean_res: set[str] = set()
        for rid in res_set:
            if not _is_nonempty_id(rid):
                errors.append(f"INVALID_RESOURCE_ID:{key}:{item_id}")
            elif valid_res and rid not in valid_res:
                errors.append(f"UNKNOWN_RESOURCE_IN_ELIGIBLE_MAP:{key}:{item_id}:{rid}")
            else:
                clean_res.add(rid)
        out[item_id] = clean_res
    return out


def normalize_outage_windows(
    raw_windows: tuple[tuple[int, int], ...] | list[tuple[int, int]],
) -> tuple[tuple[tuple[int, int], ...], dict[str, Any]]:
    """Normalize half-open integer outage windows [start, end) into disjoint canonical union.

    Merges overlapping, nested, duplicate, and adjacent windows (next_start <= cur_end)
    so union unavailability semantics are preserved identically across CP-SAT AddNoOverlap
    and independent verification while preserving raw input evidence.
    """
    raw_tuple = tuple((int(s), int(e)) for s, e in raw_windows)
    if not raw_tuple:
        return (), {
            "raw_count": 0,
            "normalized_count": 0,
            "had_overlap_or_duplicate": False,
            "had_adjacent_merge": False,
            "raw_windows": (),
        }
    sorted_wins = sorted(raw_tuple)
    merged: list[tuple[int, int]] = [sorted_wins[0]]
    had_overlap_or_dup = False
    had_adjacent = False
    for ws, we in sorted_wins[1:]:
        cur_s, cur_e = merged[-1]
        if ws < cur_e:
            had_overlap_or_dup = True
            merged[-1] = (cur_s, max(cur_e, we))
        elif ws == cur_e:
            had_adjacent = True
            merged[-1] = (cur_s, max(cur_e, we))
        else:
            merged.append((ws, we))
    return tuple(merged), {
        "raw_count": len(raw_tuple),
        "normalized_count": len(merged),
        "had_overlap_or_duplicate": had_overlap_or_dup,
        "had_adjacent_merge": had_adjacent,
        "raw_windows": raw_tuple,
    }


def resolve_seq_setup_ticks(
    raw_seq: Mapping[Any, Any],
    eligible_pairs: set[tuple[str, str]],
    machines: tuple[str, ...],
) -> dict[tuple[str, str, str], int]:
    """Deterministically resolve sequence setup map with explicit two-pass precedence.

    Pass 1: Generic 2-tuple (i, j) entries apply to all machines m where both (i, m)
            and (j, m) are eligible and i != j.
    Pass 2: Machine-specific 3-tuple (i, j, m) entries strictly override generic entries.
    """
    resolved: dict[tuple[str, str, str], int] = {}
    # Pass 1: generic 2-tuples
    for k, sval in sorted(
        ((k, v) for k, v in raw_seq.items() if isinstance(k, tuple) and len(k) == 2),
        key=lambda item: (str(item[0][0]), str(item[0][1])),
    ):
        i_id, j_id = str(k[0]), str(k[1])
        if i_id == j_id:
            continue
        iv = int(sval)
        for m_id in machines:
            if (i_id, m_id) in eligible_pairs and (j_id, m_id) in eligible_pairs:
                resolved[(i_id, j_id, m_id)] = iv
    # Pass 2: machine-specific 3-tuples strictly override generic entries
    for k, sval in sorted(
        ((k, v) for k, v in raw_seq.items() if isinstance(k, tuple) and len(k) == 3),
        key=lambda item: (str(item[0][0]), str(item[0][1]), str(item[0][2])),
    ):
        i_id, j_id, m_id = str(k[0]), str(k[1]), str(k[2])
        if i_id == j_id:
            continue
        if (i_id, m_id) in eligible_pairs and (j_id, m_id) in eligible_pairs:
            resolved[(i_id, j_id, m_id)] = int(sval)
    return resolved


def _validate_extension_payloads(
    params: Mapping[str, Any],
    policy_id: NumericalPolicyId,
    allow_signed_costs: bool,
    enabled_constraints: set[str],
    known_demands: set[str],
    known_alloc_res: set[str],
    eligible_arcs: set[tuple[str, str]],
    known_items: set[str],
    known_sched_res: set[str],
    eligible_sched_pairs: set[tuple[str, str]],
    errors: list[str],
) -> None:
    """Validate entity references, shapes & domains of all supported extension payloads (R06)."""
    # 1. yarn_available & yarn_bom_per_unit
    known_yarns: set[str] = set()
    if "yarn_available" in params:
        ya = params["yarn_available"]
        if not isinstance(ya, Mapping) or len(ya) == 0:
            errors.append("NONEMPTY_MAPPING_REQUIRED:yarn_available")
        else:
            for yid, qty in ya.items():
                if not _is_nonempty_id(yid):
                    errors.append("INVALID_MAPPING_KEY:yarn_available")
                else:
                    known_yarns.add(yid)
                    _check_numeric_leaf(
                        qty,
                        f"parameters.yarn_available.{yid}",
                        policy_id,
                        errors,
                        require_nonneg=True,
                    )

    if "yarn_bom_per_unit" in params:
        yb = params["yarn_bom_per_unit"]
        if not isinstance(yb, Mapping) or len(yb) == 0:
            errors.append("NONEMPTY_PAIR_MAPPING_REQUIRED:yarn_bom_per_unit")
        else:
            bom_orders: set[str] = set()
            for k, coeff in yb.items():
                if not (
                    isinstance(k, tuple) and len(k) == 2 and all(_is_nonempty_id(p) for p in k)
                ):
                    errors.append("INVALID_PAIR_KEY:yarn_bom_per_unit")
                    continue
                yid, oid = k
                if known_yarns and yid not in known_yarns:
                    errors.append(f"UNKNOWN_YARN_IN_BOM:{yid}")
                if known_demands and oid not in known_demands:
                    errors.append(f"UNKNOWN_ORDER_IN_BOM:{oid}")
                else:
                    bom_orders.add(oid)
                _check_numeric_leaf(
                    coeff,
                    f"parameters.yarn_bom_per_unit.{yid}:{oid}",
                    policy_id,
                    errors,
                    require_nonneg=True,
                )
            for req_ord in sorted(known_demands):
                if req_ord not in bom_orders:
                    errors.append(f"MISSING_ORDER_COVERAGE_IN_BOM:{req_ord}")

    # 2. fixed_cost
    if "fixed_cost" in params:
        fc = params["fixed_cost"]
        if not isinstance(fc, Mapping):
            errors.append("INVALID_MAPPING:fixed_cost")
        else:
            for k, v in fc.items():
                if not (
                    isinstance(k, tuple) and len(k) == 2 and all(_is_nonempty_id(p) for p in k)
                ):
                    errors.append("INVALID_PAIR_KEY:fixed_cost")
                    continue
                if eligible_arcs and k not in eligible_arcs:
                    errors.append(f"UNKNOWN_FIXED_COST_ARC:{k[0]}:{k[1]}")
                _check_numeric_leaf(
                    v,
                    f"parameters.fixed_cost.{k[0]}:{k[1]}",
                    policy_id,
                    errors,
                    require_nonneg=not allow_signed_costs,
                )

    # 3. max_lots_per_order
    if "max_lots_per_order" in params:
        ml = params["max_lots_per_order"]
        if not isinstance(ml, Mapping) or len(ml) == 0:
            errors.append("NONEMPTY_MAPPING_REQUIRED:max_lots_per_order")
        else:
            for oid, cap in ml.items():
                if not _is_nonempty_id(oid):
                    errors.append("INVALID_MAPPING_KEY:max_lots_per_order")
                    continue
                if known_demands and oid not in known_demands:
                    errors.append(f"UNKNOWN_ORDER_IN_MAX_LOTS:{oid}")
                if not _is_strict_int(cap) or cap < 1:
                    errors.append(f"INVALID_MAX_LOTS_VALUE:{oid}:{cap!r}")

    # 4. Lot restriction sets (explicit empty collection valid; unknown lot ID rejected)
    for lot_key in ("unreleased_lots", "quarantined_lots", "expired_lots"):
        if lot_key in params:
            lset = params[lot_key]
            if not isinstance(lset, (frozenset, set, tuple, list)):
                errors.append(f"INVALID_LOT_COLLECTION:{lot_key}")
            else:
                for lid in lset:
                    if not _is_nonempty_id(lid):
                        errors.append(f"INVALID_LOT_ID:{lot_key}")
                    elif known_alloc_res and lid not in known_alloc_res:
                        errors.append(f"UNKNOWN_LOT_IN_{lot_key.upper()}:{lid}")

    # 5. hard_deadlines
    if "hard_deadlines" in params:
        hd = params["hard_deadlines"]
        if not isinstance(hd, Mapping) or len(hd) == 0:
            errors.append("NONEMPTY_MAPPING_REQUIRED:hard_deadlines")
        else:
            for jid, dl in hd.items():
                if not _is_nonempty_id(jid):
                    errors.append("INVALID_MAPPING_KEY:hard_deadlines")
                    continue
                if known_items and jid not in known_items:
                    errors.append(f"UNKNOWN_JOB_IN_HARD_DEADLINES:{jid}")
                if not _is_strict_int(dl) or dl < 0:
                    errors.append(f"INVALID_HARD_DEADLINE_TICK:{jid}:{dl!r}")

    # 6. outage_windows (empty mapping valid; unknown machine & out-of-horizon rejected)
    horizon_raw = params.get("horizon_ticks")
    horizon_limit = horizon_raw if (_is_strict_int(horizon_raw) and horizon_raw > 0) else None
    if "outage_windows" in params:
        ow = params["outage_windows"]
        if not isinstance(ow, Mapping):
            errors.append("INVALID_MAPPING:outage_windows")
        else:
            for mid, wins in ow.items():
                if not _is_nonempty_id(mid):
                    errors.append("INVALID_MAPPING_KEY:outage_windows")
                    continue
                if known_sched_res and mid not in known_sched_res:
                    errors.append(f"UNKNOWN_MACHINE_IN_OUTAGE_WINDOWS:{mid}")
                if not isinstance(wins, (tuple, list)):
                    errors.append(f"INVALID_OUTAGE_WINDOW_LIST:{mid}")
                    continue
                for w in wins:
                    if not (
                        isinstance(w, (tuple, list))
                        and len(w) == 2
                        and _is_strict_int(w[0])
                        and _is_strict_int(w[1])
                        and 0 <= w[0] < w[1]
                    ):
                        errors.append(f"INVALID_OUTAGE_WINDOW_BOUNDS:{mid}:{w!r}")
                    elif horizon_limit is not None and w[1] > horizon_limit:
                        errors.append(
                            f"OUTAGE_WINDOW_EXCEEDS_HORIZON:{mid}:[{w[0]},{w[1]})>{horizon_limit}"
                        )

    # 7. initial_setup_ticks entity, eligibility & mandatory coverage when setup is enabled (R02)
    if "setup" in enabled_constraints and "initial_setup_ticks" not in params:
        errors.append("MISSING_REQUIRED_INITIAL_SETUP_TICKS")
    if "initial_setup_ticks" in params and isinstance(params["initial_setup_ticks"], Mapping):
        ist = params["initial_setup_ticks"]
        for k in ist:
            if isinstance(k, tuple) and len(k) == 2:
                unknown_ent = False
                if known_items and k[0] not in known_items:
                    errors.append(f"UNKNOWN_JOB_IN_INITIAL_SETUP:{k[0]}")
                    unknown_ent = True
                if known_sched_res and k[1] not in known_sched_res:
                    errors.append(f"UNKNOWN_MACHINE_IN_INITIAL_SETUP:{k[1]}")
                    unknown_ent = True
                if not unknown_ent and eligible_sched_pairs and k not in eligible_sched_pairs:
                    errors.append(f"INELIGIBLE_PAIR_IN_INITIAL_SETUP:{k[0]}:{k[1]}")
        for ep in sorted(eligible_sched_pairs):
            if ep not in ist:
                errors.append(f"MISSING_INITIAL_SETUP_FOR_ELIGIBLE_PAIR:{ep[0]}:{ep[1]}")

    # 8. seq_setup_ticks entity, self-loop & domain checks (R02)
    if "seq_setup_ticks" in params:
        sst = params["seq_setup_ticks"]
        if not isinstance(sst, Mapping):
            errors.append("INVALID_MAPPING:seq_setup_ticks")
        else:
            for k, v in sst.items():
                if not (
                    isinstance(k, tuple) and len(k) in (2, 3) and all(_is_nonempty_id(p) for p in k)
                ):
                    errors.append("INVALID_SEQ_SETUP_KEY")
                    continue
                if k[0] == k[1]:
                    errors.append(f"SELF_LOOP_IN_SEQ_SETUP:{k[0]}")
                if known_items and (k[0] not in known_items or k[1] not in known_items):
                    errors.append(f"UNKNOWN_JOB_IN_SEQ_SETUP:{k[0]}:{k[1]}")
                if len(k) == 3 and known_sched_res and k[2] not in known_sched_res:
                    errors.append(f"UNKNOWN_MACHINE_IN_SEQ_SETUP:{k[2]}")
                if not _is_strict_int(v) or v < 0:
                    errors.append(f"INVALID_SEQ_SETUP_TICK:{k!r}:{v!r}")

    # 9. prohibited_transitions
    if "prohibited_transitions" in params:
        pt = params["prohibited_transitions"]
        if not isinstance(pt, (frozenset, set, tuple, list)):
            errors.append("INVALID_COLLECTION:prohibited_transitions")
        else:
            for tr in pt:
                if not (
                    isinstance(tr, tuple)
                    and len(tr) in (2, 3)
                    and all(_is_nonempty_id(p) for p in tr)
                ):
                    errors.append("INVALID_PROHIBITED_TRANSITION_ELEMENT")
                    continue
                if tr[0] == tr[1]:
                    errors.append(f"SELF_LOOP_IN_PROHIBITED_TRANSITION:{tr[0]}")
                if known_items and (tr[0] not in known_items or tr[1] not in known_items):
                    errors.append(f"UNKNOWN_JOB_IN_PROHIBITED_TRANSITION:{tr[0]}:{tr[1]}")
                if len(tr) == 3 and known_sched_res and tr[2] not in known_sched_res:
                    errors.append(f"UNKNOWN_MACHINE_IN_PROHIBITED_TRANSITION:{tr[2]}")

    # 10. shared_cip_capacity
    if "shared_cip_capacity" in params:
        cap_cip = params["shared_cip_capacity"]
        if not _is_strict_int(cap_cip) or cap_cip < 1:
            errors.append(f"INVALID_SHARED_CIP_CAPACITY:{cap_cip!r}")

    # 11. Iron weighted_blending (lot_composition & order_quality_bounds)
    if "lot_composition" in params:
        lc = params["lot_composition"]
        if not isinstance(lc, Mapping) or len(lc) == 0:
            errors.append("NONEMPTY_PAIR_MAPPING_REQUIRED:lot_composition")
        else:
            for k, v in lc.items():
                if not (
                    isinstance(k, tuple) and len(k) == 2 and all(_is_nonempty_id(p) for p in k)
                ):
                    errors.append("INVALID_PAIR_KEY:lot_composition")
                    continue
                if known_alloc_res and k[0] not in known_alloc_res:
                    errors.append(f"UNKNOWN_LOT_IN_COMPOSITION:{k[0]}")
                _check_numeric_leaf(
                    v,
                    f"parameters.lot_composition.{k[0]}:{k[1]}",
                    policy_id,
                    errors,
                    require_nonneg=True,
                )
    if "order_quality_bounds" in params:
        oqb = params["order_quality_bounds"]
        if not isinstance(oqb, Mapping) or len(oqb) == 0:
            errors.append("NONEMPTY_PAIR_MAPPING_REQUIRED:order_quality_bounds")
        else:
            for k, bounds in oqb.items():
                if not (
                    isinstance(k, tuple) and len(k) == 2 and all(_is_nonempty_id(p) for p in k)
                ):
                    errors.append("INVALID_PAIR_KEY:order_quality_bounds")
                    continue
                if known_demands and k[0] not in known_demands:
                    errors.append(f"UNKNOWN_ORDER_IN_QUALITY_BOUNDS:{k[0]}")
                if not (isinstance(bounds, (tuple, list)) and len(bounds) == 2):
                    errors.append(f"INVALID_QUALITY_BOUNDS_PAIR:{k[0]}:{k[1]}")
                    continue
                _check_numeric_leaf(
                    bounds[0], f"quality_min.{k[0]}:{k[1]}", policy_id, errors, require_nonneg=True
                )
                _check_numeric_leaf(
                    bounds[1], f"quality_max.{k[0]}:{k[1]}", policy_id, errors, require_nonneg=True
                )
                if (
                    isinstance(bounds[0], (int, float, Decimal))
                    and isinstance(bounds[1], (int, float, Decimal))
                    and not isinstance(bounds[0], bool)
                    and not isinstance(bounds[1], bool)
                    and bounds[0] > bounds[1]
                ):
                    errors.append(f"INVERTED_QUALITY_BOUNDS:{k[0]}:{k[1]}")

    # 12. Iron authorized_shortage (shortage_penalty & max_shortage)
    for skey in ("shortage_penalty", "max_shortage"):
        if skey in params:
            smap = params[skey]
            if not isinstance(smap, Mapping) or len(smap) == 0:
                errors.append(f"NONEMPTY_MAPPING_REQUIRED:{skey}")
            else:
                for oid, val in smap.items():
                    if not _is_nonempty_id(oid):
                        errors.append(f"INVALID_MAPPING_KEY:{skey}")
                        continue
                    if known_demands and oid not in known_demands:
                        errors.append(f"UNKNOWN_ORDER_IN_{skey.upper()}:{oid}")
                    _check_numeric_leaf(
                        val, f"parameters.{skey}.{oid}", policy_id, errors, require_nonneg=True
                    )

    # 13. Food fefo_hard_exhaustion (lot_expiry_rank)
    if "lot_expiry_rank" in params:
        ler = params["lot_expiry_rank"]
        if not isinstance(ler, Mapping) or len(ler) == 0:
            errors.append("NONEMPTY_MAPPING_REQUIRED:lot_expiry_rank")
        else:
            for lid, rank in ler.items():
                if not _is_nonempty_id(lid):
                    errors.append("INVALID_MAPPING_KEY:lot_expiry_rank")
                    continue
                if known_alloc_res and lid not in known_alloc_res:
                    errors.append(f"UNKNOWN_LOT_IN_EXPIRY_RANK:{lid}")
                if not _is_strict_int(rank) or rank < 1:
                    errors.append(f"INVALID_EXPIRY_RANK:{lid}:{rank!r}")
            for req_lot in sorted(known_alloc_res):
                if req_lot not in ler:
                    errors.append(f"MISSING_LOT_IN_EXPIRY_RANK:{req_lot}")

    # 14. Textile warp_beams (beam_size_per_arc & max_beams_per_arc)
    if "beam_size_per_arc" in params:
        bsm = params["beam_size_per_arc"]
        if not isinstance(bsm, Mapping) or len(bsm) == 0:
            errors.append("NONEMPTY_PAIR_MAPPING_REQUIRED:beam_size_per_arc")
        else:
            for k, val in bsm.items():
                if k not in eligible_arcs:
                    errors.append(f"UNKNOWN_ARC_IN_BEAM_SIZE:{k!r}")
                _check_numeric_leaf(
                    val,
                    f"parameters.beam_size_per_arc.{k!r}",
                    policy_id,
                    errors,
                    require_nonneg=True,
                )
                if (
                    isinstance(val, (int, float, Decimal))
                    and not isinstance(val, bool)
                    and val <= 0
                ):
                    errors.append(f"NON_POSITIVE_BEAM_SIZE:{k!r}")
            for arc in sorted(eligible_arcs):
                if arc not in bsm:
                    errors.append(f"MISSING_BEAM_SIZE_FOR_ARC:{arc[0]}:{arc[1]}")
    if "max_beams_per_arc" in params:
        mbm = params["max_beams_per_arc"]
        if not isinstance(mbm, Mapping) or len(mbm) == 0:
            errors.append("NONEMPTY_PAIR_MAPPING_REQUIRED:max_beams_per_arc")
        else:
            for k, val in mbm.items():
                if k not in eligible_arcs:
                    errors.append(f"UNKNOWN_ARC_IN_MAX_BEAMS:{k!r}")
                if not _is_strict_int(val) or val < 1:
                    errors.append(f"INVALID_MAX_BEAMS:{k!r}:{val!r}")
            for arc in sorted(eligible_arcs):
                if arc not in mbm:
                    errors.append(f"MISSING_MAX_BEAMS_FOR_ARC:{arc[0]}:{arc[1]}")

    # 15. Textile length_mass_non_pooling (order_unit_class & machine_unit_class)
    valid_uclasses = {"length_m", "length_yd", "mass_kg"}
    if "order_unit_class" in params and "machine_unit_class" in params:
        ouc = params["order_unit_class"]
        muc = params["machine_unit_class"]
        if not isinstance(ouc, Mapping) or not isinstance(muc, Mapping):
            errors.append("INVALID_UNIT_CLASS_MAPPING")
        else:
            for oid in sorted(known_demands):
                if oid not in ouc or ouc[oid] not in valid_uclasses:
                    errors.append(f"INVALID_OR_MISSING_ORDER_UNIT_CLASS:{oid}")
            for mid in sorted(known_alloc_res):
                if mid not in muc or muc[mid] not in valid_uclasses:
                    errors.append(f"INVALID_OR_MISSING_MACHINE_UNIT_CLASS:{mid}")
            for i, j in sorted(eligible_arcs):
                if i in ouc and j in muc and ouc[i] != muc[j]:
                    errors.append(f"UNIT_CLASS_POOLING_VIOLATION:{i}({ouc[i]})->{j}({muc[j]})")

    # 16. Scheduling frozen_commitments: Mapping[job_id, (machine_id, start_tick)]
    if "frozen_commitments" in params:
        fc = params["frozen_commitments"]
        if not isinstance(fc, Mapping):
            errors.append("INVALID_FROZEN_COMMITMENTS_MAPPING")
        else:
            for jid, pair in fc.items():
                if known_items and jid not in known_items:
                    errors.append(f"UNKNOWN_JOB_IN_FROZEN_COMMITMENTS:{jid}")
                if not isinstance(pair, (tuple, list)) or len(pair) != 2:
                    errors.append(f"INVALID_FROZEN_COMMITMENT_ENTRY:{jid}")
                    continue
                mid, stick = pair
                if known_sched_res and mid not in known_sched_res:
                    errors.append(f"UNKNOWN_MACHINE_IN_FROZEN_COMMITMENTS:{jid}:{mid}")
                if eligible_sched_pairs and (jid, mid) not in eligible_sched_pairs:
                    errors.append(f"INELIGIBLE_FROZEN_COMMITMENT:{jid}:{mid}")
                if not _is_strict_int(stick) or stick < 0:
                    errors.append(f"INVALID_FROZEN_START_TICK:{jid}:{stick!r}")


_TEXTILE_CLASS_TO_QTY_UNIT: dict[str, str] = {
    "length_m": "m",
    "length_yd": "yd",
    "mass_kg": "kg",
}


def _validate_physical_units(
    form_id: str,
    family: MathFamily,
    unit_declarations: Mapping[str, Any],
    params: Mapping[str, Any],
    errors: list[str],
) -> None:
    """Enforce authoritative physical unit and dimensional consistency (OR-WP05-F01)."""
    if family == MathFamily.SCHEDULING:
        t_unit = unit_declarations.get("time")
        if t_unit != "ticks":
            errors.append(f"INCOMPATIBLE_TIME_UNIT:{form_id}:expected=ticks:got={t_unit!r}")
        return

    q_unit = unit_declarations.get("quantity")
    c_unit = unit_declarations.get("cost")
    if form_id == "OR01.B1":
        # Accepted Iron OR01.B1 authoritative quantity basis is mass_kg ("kg").
        if q_unit != "kg":
            errors.append(f"INCOMPATIBLE_QUANTITY_UNIT:OR01.B1:expected=kg:got={q_unit!r}")
        if c_unit != "CUR":
            errors.append(f"INCOMPATIBLE_COST_UNIT:OR01.B1:expected=CUR:got={c_unit!r}")
        for rkey in ("unit_rate", "shortage_penalty_rate"):
            if rkey in unit_declarations and unit_declarations[rkey] != "CUR/kg":
                errors.append(
                    f"DIMENSIONAL_RATE_MISMATCH:OR01.B1:{rkey}={unit_declarations[rkey]!r}"
                )
    elif form_id == "FB-OR01":
        if q_unit not in {"kg", "L"}:
            errors.append(f"INCOMPATIBLE_QUANTITY_UNIT:FB-OR01:expected=kg|L:got={q_unit!r}")
        if c_unit != "CUR":
            errors.append(f"INCOMPATIBLE_COST_UNIT:FB-OR01:expected=CUR:got={c_unit!r}")
        if (
            q_unit in {"kg", "L"}
            and "unit_rate" in unit_declarations
            and unit_declarations["unit_rate"] != f"CUR/{q_unit}"
        ):
            errors.append(
                f"DIMENSIONAL_RATE_MISMATCH:FB-OR01:unit_rate={unit_declarations['unit_rate']!r}"
            )
    elif form_id == "TX-OR-P01":
        if q_unit not in {"kg", "m", "yd"}:
            errors.append(f"INCOMPATIBLE_QUANTITY_UNIT:TX-OR-P01:expected=kg|m|yd:got={q_unit!r}")
        if c_unit != "CUR":
            errors.append(f"INCOMPATIBLE_COST_UNIT:TX-OR-P01:expected=CUR:got={c_unit!r}")
        if "time" in unit_declarations and unit_declarations["time"] not in {"h", "hours"}:
            errors.append(
                f"INCOMPATIBLE_TIME_UNIT:TX-OR-P01:expected=h|hours:got={unit_declarations['time']!r}"
            )
        if q_unit in {"kg", "m", "yd"}:
            if (
                "unit_rate" in unit_declarations
                and unit_declarations["unit_rate"] != f"CUR/{q_unit}"
            ):
                errors.append(
                    f"DIMENSIONAL_COEFFICIENT_MISMATCH:unit_rate={unit_declarations['unit_rate']!r}"
                )
            if "proc_rate" in unit_declarations and unit_declarations["proc_rate"] != f"h/{q_unit}":
                errors.append(
                    f"DIMENSIONAL_COEFFICIENT_MISMATCH:proc_rate={unit_declarations['proc_rate']!r}"
                )
            if (
                "beam_unit" in unit_declarations
                and unit_declarations["beam_unit"] != f"{q_unit}/beam"
            ):
                errors.append(
                    f"DIMENSIONAL_COEFFICIENT_MISMATCH:beam_unit={unit_declarations['beam_unit']!r}"
                )
            ouc = params.get("order_unit_class")
            muc = params.get("machine_unit_class")
            if isinstance(ouc, Mapping):
                for oid, ucls in sorted(ouc.items()):
                    exp_q = _TEXTILE_CLASS_TO_QTY_UNIT.get(ucls)
                    if exp_q is not None and exp_q != q_unit:
                        errors.append(
                            f"QUANTITY_UNIT_CLASS_MISMATCH:order={oid}:declared={q_unit}:class={ucls}"
                        )
            if isinstance(muc, Mapping):
                for mid, ucls in sorted(muc.items()):
                    exp_q = _TEXTILE_CLASS_TO_QTY_UNIT.get(ucls)
                    if exp_q is not None and exp_q != q_unit:
                        errors.append(
                            f"QUANTITY_UNIT_CLASS_MISMATCH:machine={mid}:declared={q_unit}:class={ucls}"
                        )


def normalize_iron_tonnes_to_kg_instance(
    instance: OptimizationInstance,
    *,
    normalized_instance_id: str | None = None,
) -> OptimizationInstance:
    """Explicitly normalize an Iron OR01.B1 metric-tonne ('t') instance to canonical 'kg'.

    Uses the exact Iron OR01 specification conversion (1 metric tonne = 1000 kg):
    - Multiplies orders_demand, lots_supply, and max_shortage by Decimal('1000').
    - Divides unit_costs and shortage_penalty by Decimal('1000') using exact Decimal.
    - Preserves dimensionless mass-fraction blending assays (lot_composition,
      order_quality_bounds) and per-arc currency fixed_cost unchanged.
    - Appends explicit InputProvenanceRecord tying the normalized instance to the source.
    """
    if instance.formulation_id != "OR01.B1":
        raise ValueError(
            "normalize_iron_tonnes_to_kg_instance only supports OR01.B1 "
            f"(got {instance.formulation_id})."
        )
    udecl = dict(instance.unit_declarations)
    if udecl.get("quantity") != "t":
        raise ValueError(
            "Source instance must declare quantity='t' for tonne-to-kg conversion "
            f"(got {udecl.get('quantity')!r})."
        )
    for rkey in ("unit_rate", "shortage_penalty_rate"):
        if rkey in udecl and udecl[rkey] != "CUR/t":
            raise ValueError(
                f"Incompatible {rkey}={udecl[rkey]!r} for tonne-to-kg conversion "
                "(expected 'CUR/t')."
            )

    factor = Decimal("1000")

    def _to_dec(val: Any, name: str) -> Decimal:
        if isinstance(val, bool) or not isinstance(val, (Decimal, int)):
            raise ValueError(
                f"Exact Decimal or int required for traceable conversion of {name} (got {val!r})."
            )
        d = Decimal(val)
        if not d.is_finite():
            raise ValueError(f"Non-finite value in {name}: {val!r}")
        return d

    old_params = dict(instance.parameters)
    new_params: dict[str, Any] = dict(old_params)
    for qkey in ("orders_demand", "lots_supply", "max_shortage"):
        if qkey in old_params:
            new_params[qkey] = {
                k: _to_dec(v, f"{qkey}[{k}]") * factor for k, v in old_params[qkey].items()
            }
    for rkey in ("unit_costs", "shortage_penalty"):
        if rkey in old_params:
            new_params[rkey] = {
                k: _to_dec(v, f"{rkey}[{k}]") / factor for k, v in old_params[rkey].items()
            }

    new_udecl = dict(udecl)
    new_udecl["quantity"] = "kg"
    new_udecl["cost"] = "CUR"
    new_udecl["unit_rate"] = "CUR/kg"
    if "shortage_penalty" in new_params or "shortage_penalty_rate" in new_udecl:
        new_udecl["shortage_penalty_rate"] = "CUR/kg"
    new_udecl["normalized_from_quantity"] = "t"
    new_udecl["conversion_factor"] = "1000 kg/t"

    prov_rec = InputProvenanceRecord(
        origin=ProvenanceOrigin.OBSERVED_INDUSTRIAL,
        external_authority_role="exact_metric_tonne_to_kg_normalizer",
        qualification_confirmed_externally=False,
        reference_id=f"t_to_kg:{instance.instance_id}:{instance.instance_digest[:16]}",
    )
    return OptimizationInstance(
        instance_id=normalized_instance_id or f"{instance.instance_id}-KG",
        formulation_id=instance.formulation_id,
        formulation_version=instance.formulation_version,
        numerical_policy_id=instance.numerical_policy_id,
        unit_declarations=new_udecl,
        constraint_config=instance.constraint_config,
        parameters=new_params,
        provenance=tuple(instance.provenance) + (prov_rec,),
        scenario_id=instance.scenario_id,
        scenario_digest=instance.scenario_digest,
        parent_instance_digest=instance.parent_instance_digest,
    )


def validate_instance_admission(
    registry: OptimizationRegistry,
    instance: OptimizationInstance,
    *,
    objective_spec: ObjectiveSpecification | None = None,
    scenario: ScenarioDefinition | None = None,
    parent_instance: OptimizationInstance | None = None,
) -> StructuralAdmissionResult:
    """Validate structural admission of an OptimizationInstance against registry."""
    errors: list[str] = []

    if instance.instance_digest != instance.compute_expected_digest():
        errors.append("INSTANCE_DIGEST_INTEGRITY_MISMATCH")
    if instance.provenance_digest != instance.compute_expected_provenance_digest():
        errors.append("PROVENANCE_DIGEST_INTEGRITY_MISMATCH")

    form = registry.get_formulation(instance.formulation_id, instance.formulation_version)
    if form is None:
        fid_ver = f"{instance.formulation_id}@{instance.formulation_version}"
        return StructuralAdmissionResult(
            status=RequestAdmissionStatus.UNSUPPORTED_CAPABILITY,
            errors=(f"UNKNOWN_FORMULATION_OR_VERSION:{fid_ver}",),
            note="Formulation or version is not registered.",
        )

    problem = registry.get_problem(form.problem_id)
    if problem is None:
        return StructuralAdmissionResult(
            status=RequestAdmissionStatus.STRUCTURALLY_INVALID,
            errors=(f"MISSING_PARENT_PROBLEM:{form.problem_id}",),
        )

    policy = registry.get_policy(instance.numerical_policy_id)
    if policy is None:
        errors.append(f"UNKNOWN_NUMERICAL_POLICY:{instance.numerical_policy_id}")
    elif instance.numerical_policy_id not in form.supported_numerical_policies:
        pol_id = instance.numerical_policy_id
        errors.append(f"INCOMPATIBLE_NUMERICAL_POLICY:{pol_id} for {form.formulation_id}")

    if not instance.constraint_config.enabled_constraints:
        errors.append("EMPTY_ENABLED_CONSTRAINTS")

    if not isinstance(instance.unit_declarations, Mapping) or len(instance.unit_declarations) == 0:
        errors.append("MISSING_UNIT_DECLARATIONS")
    else:
        for uk, uv in instance.unit_declarations.items():
            if not _is_nonempty_id(uk) or not _is_nonempty_id(uv):
                errors.append(f"INVALID_UNIT_DECLARATION:{uk}={uv}")

    if (
        objective_spec is not None
        and objective_spec.objective_id not in problem.supported_objectives
    ):
        oid = objective_spec.objective_id
        errors.append(f"INVALID_OBJECTIVE_REFERENCE:{oid} not in {problem.problem_id}")

    if instance.scenario_id is not None:
        if scenario is None:
            errors.append(f"UNRESOLVED_SCENARIO_REFERENCE:{instance.scenario_id}")
        else:
            if scenario.scenario_digest != scenario.compute_expected_digest():
                errors.append("SCENARIO_DIGEST_INTEGRITY_MISMATCH")
            if instance.scenario_id != scenario.scenario_id:
                errors.append("SCENARIO_ID_MISMATCH")
            if instance.scenario_digest is None:
                errors.append("MISSING_SCENARIO_DIGEST_BINDING")
            elif instance.scenario_digest != scenario.scenario_digest:
                errors.append("SCENARIO_DIGEST_BINDING_MISMATCH")
            if instance.parent_instance_digest is None:
                errors.append("MISSING_PARENT_INSTANCE_DIGEST_FOR_SCENARIO_INSTANCE")
            elif instance.parent_instance_digest != scenario.parent_instance_digest:
                errors.append("SCENARIO_PARENT_DIGEST_MISMATCH")
            if parent_instance is None:
                errors.append("MISSING_PARENT_INSTANCE_FOR_SCENARIO_VERIFICATION")
            else:
                try:
                    expected = derive_scenario_instance(
                        parent_instance, scenario, derived_instance_id=instance.instance_id
                    )
                    if expected.instance_digest != instance.instance_digest:
                        errors.append("SCENARIO_DERIVED_PARAMETERS_MISMATCH")
                except ValueError as exc:
                    errors.append(f"SCENARIO_DERIVATION_INVALID:{exc}")
    elif scenario is not None:
        if scenario.scenario_digest != scenario.compute_expected_digest():
            errors.append("SCENARIO_DIGEST_INTEGRITY_MISMATCH")
        if scenario.parent_instance_digest != instance.instance_digest:
            errors.append("SCENARIO_PARENT_DIGEST_MISMATCH")

    params = instance.parameters
    if not isinstance(params, Mapping):
        errors.append("PARAMETERS_MUST_BE_MAPPING")
    else:
        for req_key in form.required_payload_keys:
            if req_key not in params:
                errors.append(f"MISSING_REQUIRED_PARAMETER:{req_key}")

        known_items: set[str] = set()
        known_sched_res: set[str] = set()
        for k in ("jobs", "batches"):
            if k in params:
                known_items |= _validate_id_collection(params[k], k, errors)
        for k in ("machines", "lines"):
            if k in params:
                known_sched_res |= _validate_id_collection(params[k], k, errors)

        known_demands: set[str] = set()
        known_alloc_res: set[str] = set()
        eligible_arcs: set[tuple[str, str]] = set()
        eligible_sched_pairs: set[tuple[str, str]] = set()
        pair_maps: dict[str, set[tuple[str, str]]] = {}

        for k, v in params.items():
            if k in _ID_LIST_KEYS:
                continue
            if k in _SCALAR_NUM_MAP_KEYS:
                keys_found = _validate_scalar_num_map(v, k, instance.numerical_policy_id, errors)
                if k in {"orders_demand", "demands"}:
                    known_demands |= keys_found
                elif k in {"machines_capacity_h", "lots_supply", "lots_available"}:
                    known_alloc_res |= keys_found
            elif k in _PAIR_NUM_MAP_KEYS:
                pair_maps[k] = _validate_pair_num_map(v, k, instance.numerical_policy_id, errors)
            elif k == "eligible_arcs":
                eligible_arcs = _validate_arc_set(v, k, errors, allow_empty=False)
            elif k == "precedence_arcs":
                prec = _validate_arc_set(v, k, errors, allow_empty=True)
                for a, b in prec:
                    if a == b:
                        errors.append(f"SELF_LOOP_PRECEDENCE:{a}")
                    if known_items and (a not in known_items or b not in known_items):
                        errors.append(f"UNKNOWN_JOB_IN_PRECEDENCE:{a}->{b}")
            elif k in _ELIGIBLE_MAP_KEYS:
                emap = _validate_eligible_resource_map(v, k, known_items, known_sched_res, errors)
                for jid, rset in emap.items():
                    for rid in rset:
                        eligible_sched_pairs.add((jid, rid))
            elif k == "horizon_ticks":
                _check_numeric_leaf(
                    v, "parameters.horizon_ticks", instance.numerical_policy_id, errors
                )
                if _is_strict_int(v) and v <= 0:
                    errors.append("NON_POSITIVE_HORIZON_TICKS")

        if eligible_arcs and (known_demands or known_alloc_res):
            for src_id, dst_id in sorted(eligible_arcs):
                if known_demands and src_id not in known_demands:
                    errors.append(f"UNKNOWN_ARC_DEMAND_ID:{src_id}")
                if known_alloc_res and dst_id not in known_alloc_res:
                    errors.append(f"UNKNOWN_ARC_RESOURCE_ID:{dst_id}")
            for ck in sorted(_ALLOC_COEFF_PAIR_KEYS & pair_maps.keys()):
                covered = pair_maps[ck]
                for arc in sorted(eligible_arcs):
                    if arc not in covered:
                        errors.append(f"MISSING_ARC_COEFFICIENT:{ck}:{arc[0]}:{arc[1]}")
                for src_id, dst_id in sorted(covered):
                    if known_demands and src_id not in known_demands:
                        errors.append(f"UNKNOWN_PAIR_KEY_DEMAND:{ck}:{src_id}")
                    if known_alloc_res and dst_id not in known_alloc_res:
                        errors.append(f"UNKNOWN_PAIR_KEY_RESOURCE:{ck}:{dst_id}")

        _validate_extension_payloads(
            params,
            instance.numerical_policy_id,
            instance.constraint_config.allow_signed_costs,
            set(instance.constraint_config.enabled_constraints),
            known_demands,
            known_alloc_res,
            eligible_arcs,
            known_items,
            known_sched_res,
            eligible_sched_pairs,
            errors,
        )
        if isinstance(instance.unit_declarations, Mapping) and len(instance.unit_declarations) > 0:
            _validate_physical_units(
                form.formulation_id,
                form.family,
                instance.unit_declarations,
                params,
                errors,
            )

    if errors:
        return StructuralAdmissionResult(
            status=RequestAdmissionStatus.STRUCTURALLY_INVALID,
            errors=tuple(errors),
            note="Structurally invalid instance rejected prior to mathematical solve.",
        )

    return StructuralAdmissionResult(
        status=RequestAdmissionStatus.ADMITTED,
        errors=(),
        note="Structurally valid; mathematical feasibility remains subject to solver & verifier.",
    )
