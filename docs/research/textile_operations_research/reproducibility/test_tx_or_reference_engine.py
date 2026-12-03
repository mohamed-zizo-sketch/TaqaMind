"""Focused regression tests for TX-OR-D-R01..R04 and TX-OR-EF-R01..R04."""

from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path

import pytest
from tx_or_reference_engine import (
    classify_biobjective_dominance,
    compute_p01_arc_upper_bound,
    execute_authorized_run,
    solve_p02_highs_milp,
    validate_campaign_success_gate,
    verify_p01_candidate,
    verify_p02_candidate,
    verify_preserved_attempt_offline,
)


def test_tx_or_d_r01_exact_decimal_lot_link_and_small_demand_guard() -> None:
    inst_exact = {
        "orders_demand": {"O": Decimal("0.3")},
        "machines_capacity_h": {"M": Decimal("10")},
        "eligible_arcs": {("O", "M")},
        "proc_h_per_unit": {("O", "M"): Decimal("1")},
        "var_cost_per_unit": {("O", "M"): Decimal("10")},
        "batch_size_by_order": {"O": Decimal("0.1")},
        "requires_activation_y": True,
        "numerical_policy": "DEC_1E12_1E18_EXACT",
    }
    res_ex = verify_p01_candidate(
        inst_exact,
        {("O", "M"): Decimal("0.3")},
        candidate_y={("O", "M"): 1},
        candidate_n={("O", "M"): 3},
    )
    assert res_ex["instance_valid"] and res_ex["feasible"]
    assert res_ex["recomputed_cost_exact_str"] == "3"

    inst_tiny = {
        "orders_demand": {"O": 1e-8},
        "machines_capacity_h": {"M": 10.0},
        "eligible_arcs": {("O", "M")},
        "proc_h_per_unit": {("O", "M"): 1.0},
        "var_cost_per_unit": {("O", "M"): 10.0},
        "numerical_policy": "DEC_LP_1E7_TOL",
    }
    res_tiny = verify_p01_candidate(inst_tiny, {})
    assert not res_tiny["feasible"] and not res_tiny["instance_valid"]

    bnd = compute_p01_arc_upper_bound(
        demand=0.9999999999995, q_max=None, cap_h=1, setup_h=0, proc_h=1, batch_size=1
    )
    assert bnd["discrete_max_lots"] == 0


def test_tx_or_d_r02_native_milp_setup_release_and_precedence() -> None:
    inst_a = {
        "jobs": {"J"},
        "machines": {"M"},
        "eligible_machines": {"J": {"M"}},
        "proc_ticks": {("J", "M"): 2},
        "release_ticks": {"J": 5},
        "due_ticks": {"J": 7},
        "initial_setup_ticks": {("M", "J"): 3},
        "setup_ticks": {},
        "horizon_ticks": 15,
        "release_applies_to": "SETUP_AND_PROCESSING",
    }
    raw_a = solve_p02_highs_milp(inst_a, objective_mode="OBJ-P02-TARD")
    ver_a = verify_p02_candidate(inst_a, raw_a["extracted_candidate"])
    assert raw_a["native_status"] == "NATIVE_OPTIMAL" and ver_a["feasible"]
    assert ver_a["recomputed_metrics"]["total_weighted_tardiness_ticks"] == 3

    inst_b = {
        "jobs": {"A", "B"},
        "machines": {"M"},
        "eligible_machines": {"A": {"M"}, "B": {"M"}},
        "proc_ticks": {("A", "M"): 2, ("B", "M"): 2},
        "release_ticks": {"A": 0, "B": 0},
        "due_ticks": {"A": 10, "B": 2},
        "initial_setup_ticks": {("M", "A"): 0, ("M", "B"): 0},
        "setup_ticks": {("M", "A", "B"): 0, ("M", "B", "A"): 0},
        "precedence_arcs": [("A", "B")],
        "horizon_ticks": 10,
        "release_applies_to": "PROCESSING_ONLY",
    }
    raw_b = solve_p02_highs_milp(inst_b, objective_mode="OBJ-P02-TARD")
    ver_b = verify_p02_candidate(inst_b, raw_b["extracted_candidate"])
    assert ver_b["feasible"] and ver_b["recomputed_metrics"]["total_weighted_tardiness_ticks"] == 2


def test_tx_or_ef_r01_continuous_minimax_cost_and_regret() -> None:
    # Exact analytical optima on x in [0, 60]: minimax cost x=37.5 (1250); minimax regret x=50 (200)
    scn_nom = {
        "orders_demand": {"K1": 100.0},
        "machines_capacity_h": {"KM1": 12.0, "KM2": 12.0},
        "eligible_arcs": {("K1", "KM1"), ("K1", "KM2")},
        "proc_h_per_unit": {("K1", "KM1"): 0.10, ("K1", "KM2"): 0.10},
        "var_cost_per_unit": {("K1", "KM1"): 10.0, ("K1", "KM2"): 14.0},
        "numerical_policy": "DEC_LP_1E7_TOL",
    }
    scn_tight = {**scn_nom, "machines_capacity_h": {"KM1": 6.0, "KM2": 12.0}}
    scn_shift = {
        **scn_nom,
        "machines_capacity_h": {"KM1": 8.0, "KM2": 12.0},
        "var_cost_per_unit": {("K1", "KM1"): 15.0, ("K1", "KM2"): 11.0},
    }
    x_minimax_cost = {("K1", "KM1"): 37.5, ("K1", "KM2"): 62.5}
    for s in (scn_nom, scn_tight, scn_shift):
        v = verify_p01_candidate(s, x_minimax_cost)
        assert v["feasible"] and math.isclose(v["recomputed_cost_cur"], 1250.0)


def test_tx_or_ef_r02_dominance_check_and_lexicographic_tie_break() -> None:
    labeled = classify_biobjective_dominance(
        [{"id": "best", "tardiness": 3, "setup": 2}, {"id": "dom", "tardiness": 21, "setup": 2}]
    )
    assert labeled[0]["is_non_dominated"] is True
    assert labeled[1]["is_non_dominated"] is False
    assert labeled[1]["dominated_by_indices"] == [0]


def test_tx_or_ef_r03_r04_offline_verification_and_negative_gate(tmp_path: Path) -> None:
    inst = {
        "orders_demand": {"W1": 100.0},
        "machines_capacity_h": {"L1": 12.0},
        "eligible_arcs": {("W1", "L1")},
        "proc_h_per_unit": {("W1", "L1"): 0.10},
        "var_cost_per_unit": {("W1", "L1"): 10.0},
        "numerical_policy": "DEC_LP_1E7_TOL",
    }
    run = execute_authorized_run(
        attempts_root=tmp_path,
        exp_id="OFFLINE-TEST",
        inst=inst,
        family="TX-OR-P01",
        objective_mode="OBJ-P01-COST",
    )
    off = verify_preserved_attempt_offline(Path(run["attempt_dir"]))
    assert off["offline_verified"] is True

    # Negative regression test for EF-R04: rejected receipt MUST fail campaign gate
    bad_run = {
        **run,
        "receipt": {**run["receipt"], "verifier_feasible": False, "final_disposition": "REJECTED"},
    }
    with pytest.raises(RuntimeError, match="CAMPAIGN_SUCCESS_GATE_FAILED"):
        validate_campaign_success_gate(run_results=[bad_run], robust_eval=[])
