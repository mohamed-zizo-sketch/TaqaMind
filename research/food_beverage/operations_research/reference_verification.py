"""Portable Standalone Mathematical Reference Verification (No Native Solver Required)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any


def _allocation_cost(vars_map: dict[tuple[str, str], Decimal], c11: Decimal) -> Decimal:
    return (
        vars_map[("L1", "D1")] * c11
        + vars_map[("L2", "D1")] * Decimal("3.0")
        + vars_map[("L3", "D1")] * Decimal("5.0")
        + vars_map[("L1", "D2")] * Decimal("5.0")
        + vars_map[("L2", "D2")] * Decimal("3.0")
        + vars_map[("L3", "D2")] * Decimal("1.0")
    )


def enumerate_or01_conflict_grid() -> list[dict[str, Any]]:
    """Exact 5 kg grid enumeration of all 431 feasible allocations on the FB-OR01 fixture."""
    allocs: list[dict[str, Any]] = []
    for x11 in range(0, 26, 5):
        for x21 in range(0, 41 - x11, 5):
            x31 = 40 - x11 - x21
            if x31 > 25:
                continue
            for x12 in range(0, min(40, 25 - x11) + 1, 5):
                for x22 in range(0, min(40 - x12, 80 - x21) + 1, 5):
                    x32 = 40 - x12 - x22
                    if x32 < 0 or x31 + x32 > 25 or x11 + x12 > 25 or x21 + x22 > 80:
                        continue
                    vars_map = {
                        ("L1", "D1"): Decimal(x11),
                        ("L2", "D1"): Decimal(x21),
                        ("L3", "D1"): Decimal(x31),
                        ("L1", "D2"): Decimal(x12),
                        ("L2", "D2"): Decimal(x22),
                        ("L3", "D2"): Decimal(x32),
                    }
                    nz = {k: v for k, v in vars_map.items() if v > 0}
                    if sum(vars_map[(lot, "D1")] for lot in ("L1", "L2", "L3")) != Decimal("40"):
                        raise AssertionError("D1 balance violated")
                    if sum(vars_map[(lot, "D2")] for lot in ("L1", "L2", "L3")) != Decimal("40"):
                        raise AssertionError("D2 balance violated")
                    if vars_map[("L1", "D1")] + vars_map[("L1", "D2")] > Decimal("25"):
                        raise AssertionError("L1 supply violated")
                    if vars_map[("L2", "D1")] + vars_map[("L2", "D2")] > Decimal("80"):
                        raise AssertionError("L2 supply violated")
                    if vars_map[("L3", "D1")] + vars_map[("L3", "D2")] > Decimal("25"):
                        raise AssertionError("L3 supply violated")

                    allocs.append(
                        {
                            "vars": vars_map,
                            "active_arcs": len(nz),
                            "distinct_lots": len({lot for lot, _ in nz}),
                            "c_1_5": _allocation_cost(vars_map, Decimal("1.5")),
                            "c_2_0": _allocation_cost(vars_map, Decimal("2.0")),
                            "c_4_5": _allocation_cost(vars_map, Decimal("4.5")),
                            "c_1_0": _allocation_cost(vars_map, Decimal("1.0")),
                        }
                    )
    return allocs


@dataclass(frozen=True)
class ScheduleResult:
    plan_name: str
    b1_line: str
    b1_start: int
    b1_end: int
    b2_line: str
    b2_start: int
    b2_end: int
    tardiness: int
    makespan: int


def enumerate_or02_tradeoff_schedules() -> tuple[list[ScheduleResult], list[tuple[int, int]]]:
    """Bounded deterministic enumeration of feasible 2-batch, 2-line schedules (H=12)."""
    horizon = 12
    b1_elig = {"M1": 4, "M2": 10}
    b2_elig = {"M1": 4}
    due = {"B1": 10, "B2": 6}
    state = {"B1": "A", "B2": "B"}
    forbidden_m1 = {("B", "A")}
    permitted_m1 = {("A", "B")}

    feasible: list[ScheduleResult] = []
    for l1, d1 in b1_elig.items():
        for s1 in range(0, horizon - d1 + 1):
            e1 = s1 + d1
            for l2, d2 in b2_elig.items():
                for s2 in range(0, horizon - d2 + 1):
                    e2 = s2 + d2
                    if l1 == l2:
                        if not (e1 <= s2 or e2 <= s1):
                            continue
                        pair = (
                            (state["B1"], state["B2"]) if e1 <= s2 else (state["B2"], state["B1"])
                        )
                        if pair in forbidden_m1 or pair not in permitted_m1:
                            continue
                    tard = max(0, e1 - due["B1"]) + max(0, e2 - due["B2"])
                    mk = max(e1, e2)
                    feasible.append(
                        ScheduleResult(
                            plan_name=f"{l1}[{s1},{e1})_{l2}[{s2},{e2})",
                            b1_line=l1,
                            b1_start=s1,
                            b1_end=e1,
                            b2_line=l2,
                            b2_start=s2,
                            b2_end=e2,
                            tardiness=tard,
                            makespan=mk,
                        )
                    )

    pts = {(s.tardiness, s.makespan) for s in feasible}
    pareto = sorted(
        (t, m)
        for t, m in pts
        if not any(t2 <= t and m2 <= m and (t2 < t or m2 < m) for t2, m2 in pts)
    )
    return feasible, pareto


def main() -> int:
    grid = enumerate_or01_conflict_grid()
    if len(grid) != 431:
        raise AssertionError(f"Expected 431 feasible allocations, got {len(grid)}")

    pts = {(r["c_1_0"], r["active_arcs"]) for r in grid}
    pareto = sorted(
        (c, a)
        for c, a in pts
        if not any(c2 <= c and a2 <= a and (c2 < c or a2 < a) for c2, a2 in pts)
    )
    if pareto != [(Decimal("140.0"), 4), (Decimal("190.0"), 3), (Decimal("240.0"), 2)]:
        raise AssertionError(f"Unexpected Pareto: {pareto}")

    j_vals = [
        Decimal("0.5") * (c - Decimal("140")) / Decimal("100")
        + Decimal("0.5") * Decimal(a - 2) / Decimal("2")
        for c, a in pareto
    ]
    if not all(j == Decimal("0.5") for j in j_vals):
        raise AssertionError(f"Expected all J(0.5)==0.5, got {j_vals}")

    or02_all, or02_pareto = enumerate_or02_tradeoff_schedules()
    if not or02_all:
        raise AssertionError("No feasible OR02 schedules found")
    if or02_pareto != [(0, 10), (2, 8)]:
        raise AssertionError(f"Unexpected OR02 Pareto frontier: {or02_pareto}")

    opt_1_5 = min(r["c_1_5"] for r in grid)
    opt_2_0 = min(r["c_2_0"] for r in grid)
    opt_4_5 = min(r["c_4_5"] for r in grid)
    if opt_1_5 != Decimal("152.5") or opt_2_0 != Decimal("165.0") or opt_4_5 != Decimal("190.0"):
        raise AssertionError("Unexpected scenario optima")

    for r in grid:
        r["worst_cost"] = max(r["c_1_5"], r["c_2_0"], r["c_4_5"])
        r["max_regret"] = max(
            r["c_1_5"] - opt_1_5,
            r["c_2_0"] - opt_2_0,
            r["c_4_5"] - opt_4_5,
        )

    minimax_cost = min(r["worst_cost"] for r in grid)
    minimax_regret = min(r["max_regret"] for r in grid)
    if minimax_cost != Decimal("190.0"):
        raise AssertionError(f"Expected minimax_cost=190.0, got {minimax_cost}")
    if minimax_regret != Decimal("22.5"):
        raise AssertionError(f"Expected minimax_regret=22.5, got {minimax_regret}")

    mm_reg_plans = [r for r in grid if r["max_regret"] == minimax_regret]
    best_mm_reg = min(mm_reg_plans, key=lambda r: r["worst_cost"])
    if best_mm_reg["worst_cost"] != Decimal("205.0"):
        raise AssertionError(f"Expected worst_cost=205.0, got {best_mm_reg['worst_cost']}")
    if best_mm_reg["vars"][("L1", "D1")] != Decimal("10") or best_mm_reg["vars"][
        ("L2", "D1")
    ] != Decimal("30"):
        raise AssertionError("Unexpected preferred minimax-regret allocation")

    summary = {
        "feasible_grid_count": len(grid),
        "or01_pareto": [(str(c), a) for c, a in pareto],
        "weighted_tie_w05": [str(j) for j in j_vals],
        "or02_feasible_schedules_H12": len(or02_all),
        "or02_pareto": [{"tardiness": t, "makespan": m} for t, m in or02_pareto],
        "scenario_optima": {"c1_1.5": str(opt_1_5), "c1_2.0": str(opt_2_0), "c1_4.5": str(opt_4_5)},
        "minimax_cost_EGP": str(minimax_cost),
        "minimax_regret_EGP": str(minimax_regret),
        "minimax_regret_tie_count": len(mm_reg_plans),
        "preferred_minimax_regret_worst_cost_EGP": str(best_mm_reg["worst_cost"]),
    }
    print(json.dumps(summary, indent=2))
    print("PORTABLE_REFERENCE_VERIFICATION: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
