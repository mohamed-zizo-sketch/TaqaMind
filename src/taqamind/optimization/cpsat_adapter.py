"""Controlled Google OR-Tools CP-SAT native scheduling adapter (OR-WP05-B).

Imports `ortools` lazily so the base Shared Optimization package remains 100%
importable when the optional CP-SAT dependency is not installed. Uses exact
integer-tick `AddCircuit` immediate-predecessor routing, optional processing and
setup intervals, per-machine `AddNoOverlap` (including fixed outages), and
`AddCumulative` on actual cleaning/setup intervals for shared CIP capacity.
"""

from __future__ import annotations

import importlib.metadata
import math
import time
from typing import Any

from .contracts import NativeTerminationStatus, SolverConfigurationDescriptor
from .execution_contracts import CompiledSchedulingIntervalModel, RawNativeOutcome


class OptionalSolverUnavailableError(RuntimeError):
    """Raised when an optional native solver backend is not installed."""


def is_cpsat_available() -> bool:
    """Return True iff `ortools.sat.python.cp_model` can be imported."""
    try:
        from ortools.sat.python import cp_model  # noqa: F401
    except ImportError:
        return False
    return True


def get_cpsat_version() -> str | None:
    """Return installed `ortools` package version, or None if unavailable."""
    if not is_cpsat_available():
        return None
    try:
        return importlib.metadata.version("ortools")
    except importlib.metadata.PackageNotFoundError:
        return "unknown"


class CpSatSchedulingAdapter:
    """Native Google OR-Tools CP-SAT adapter for integer-tick scheduling."""

    @property
    def solver_family(self) -> str:
        return "OR_Tools_CP_SAT"

    @property
    def solver_version(self) -> str:
        ver = get_cpsat_version()
        return f"ortools-{ver}" if ver is not None else "unavailable"

    def solve(
        self,
        compiled: CompiledSchedulingIntervalModel,
        config: SolverConfigurationDescriptor,
    ) -> RawNativeOutcome:
        """Build and solve the compiled interval scheduling model via CP-SAT."""
        try:
            from ortools.sat.python import cp_model
        except ImportError as exc:
            raise OptionalSolverUnavailableError(
                "OPTIONAL_SOLVER_UNAVAILABLE:ortools_cpsat_not_installed"
            ) from exc

        ver = get_cpsat_version() or "unknown"
        model = cp_model.CpModel()
        h = compiled.horizon_ticks
        jobs = compiled.jobs
        machines = compiled.machines
        elig_set = set(compiled.eligible_pairs)
        prohibited = set(compiled.prohibited_transitions)
        enabled = set(compiled.enabled_constraints)

        num_int_vars = 0
        num_bool_vars = 0
        num_intervals = 0
        num_constraints = 0

        # 1. Per-job start/end variables and per-(job, machine) optional intervals
        starts: dict[str, Any] = {}
        ends: dict[str, Any] = {}
        assign_bool: dict[tuple[str, str], Any] = {}
        machine_intervals: dict[str, list[Any]] = {m: [] for m in machines}
        cip_intervals: list[Any] = []

        for j in jobs:
            rel_j = int(compiled.release_ticks[j])
            lb_s = rel_j if compiled.release_applies_to == "PROCESSING_ONLY" else rel_j
            starts[j] = model.NewIntVar(lb_s, h, f"start:{j}")
            ends[j] = model.NewIntVar(0, h, f"end:{j}")
            num_int_vars += 2

            if "hard_deadlines" in enabled and j in compiled.hard_deadlines:
                model.Add(ends[j] <= int(compiled.hard_deadlines[j]))
                num_constraints += 1

            eligs_j = [m for (jj, m) in compiled.eligible_pairs if jj == j]
            y_list: list[Any] = []
            for m in eligs_j:
                y_jm = model.NewBoolVar(f"assign:{j}:{m}")
                num_bool_vars += 1
                assign_bool[(j, m)] = y_jm
                y_list.append(y_jm)
                p_jm = int(compiled.proc_ticks[(j, m)])
                iv = model.NewOptionalIntervalVar(starts[j], p_jm, ends[j], y_jm, f"proc:{j}:{m}")
                num_intervals += 1
                machine_intervals[m].append(iv)
            model.AddExactlyOne(y_list)
            num_constraints += 1

        # 2. Precedence arcs
        if "precedence" in enabled:
            for a, b in compiled.precedence_arcs:
                model.Add(ends[a] <= starts[b])
                num_constraints += 1

        # 3. Frozen commitments
        if "frozen_commitments" in enabled:
            for f_job, (f_mach, f_start) in sorted(compiled.frozen_commitments.items()):
                model.Add(assign_bool[(f_job, f_mach)] == 1)
                model.Add(starts[f_job] == int(f_start))
                num_constraints += 2

        # 4. Per-machine immediate-predecessor circuit + setup intervals + outages
        setup_terms: list[Any] = []
        # Track incoming arcs per (job, machine): list of (pred_job_or_None, stp, arc_var)
        incoming_arcs: dict[tuple[str, str], list[tuple[str | None, int, Any]]] = {
            pair: [] for pair in compiled.eligible_pairs
        }

        for m in machines:
            m_jobs = [j for j in jobs if (j, m) in elig_set]
            if not m_jobs:
                continue
            arcs: list[tuple[int, int, Any]] = []
            empty_m = model.NewBoolVar(f"empty:{m}")
            num_bool_vars += 1
            arcs.append((0, 0, empty_m))

            for idx_j, j in enumerate(m_jobs, start=1):
                y_jm = assign_bool[(j, m)]
                arcs.append((idx_j, idx_j, y_jm.Not()))

                # Opening arc (0 -> j)
                arc_0j = model.NewBoolVar(f"arc:{m}:INIT->{j}")
                num_bool_vars += 1
                arcs.append((0, idx_j, arc_0j))
                if "setup" in enabled:
                    if (j, m) not in compiled.initial_setup_ticks:
                        raise ValueError(f"MISSING_REQUIRED_INITIAL_SETUP_COEFFICIENT:({j},{m})")
                    stp0 = int(compiled.initial_setup_ticks[(j, m)])
                else:
                    stp0 = int(compiled.initial_setup_ticks.get((j, m), 0))
                incoming_arcs[(j, m)].append((None, stp0, arc_0j))

                model.Add(starts[j] >= stp0).OnlyEnforceIf(arc_0j)
                num_constraints += 1
                if compiled.release_applies_to == "SETUP_AND_PROCESSING":
                    model.Add(starts[j] - stp0 >= int(compiled.release_ticks[j])).OnlyEnforceIf(
                        arc_0j
                    )
                    num_constraints += 1
                if stp0 > 0:
                    s_st = model.NewIntVar(0, h, f"stp_start:{m}:INIT->{j}")
                    num_int_vars += 1
                    model.Add(s_st + stp0 == starts[j]).OnlyEnforceIf(arc_0j)
                    num_constraints += 1
                    s_iv = model.NewOptionalIntervalVar(
                        s_st, stp0, starts[j], arc_0j, f"stp_iv:{m}:INIT->{j}"
                    )
                    num_intervals += 1
                    machine_intervals[m].append(s_iv)
                    if "shared_cip_capacity" in enabled:
                        cip_intervals.append(s_iv)
                    setup_terms.append(stp0 * arc_0j)

                # Closing arc (j -> 0)
                arc_j0 = model.NewBoolVar(f"arc:{m}:{j}->END")
                num_bool_vars += 1
                arcs.append((idx_j, 0, arc_j0))

                # Sequence transitions (i -> j): OR-WP05B-R02 default-deny when setup enabled
                for idx_i, i in enumerate(m_jobs, start=1):
                    if i == j or (i, j, m) in prohibited:
                        continue
                    if "setup" in enabled:
                        if (i, j, m) not in compiled.seq_setup_ticks:
                            # Omitted transition is UNRESOLVED/default-deny, NEVER silently zero!
                            continue
                        stp = int(compiled.seq_setup_ticks[(i, j, m)])
                    else:
                        stp = int(compiled.seq_setup_ticks.get((i, j, m), 0))
                    arc_ij = model.NewBoolVar(f"arc:{m}:{i}->{j}")
                    num_bool_vars += 1
                    arcs.append((idx_i, idx_j, arc_ij))
                    incoming_arcs[(j, m)].append((i, stp, arc_ij))

                    model.Add(ends[i] + stp <= starts[j]).OnlyEnforceIf(arc_ij)
                    num_constraints += 1
                    if compiled.release_applies_to == "SETUP_AND_PROCESSING":
                        model.Add(starts[j] - stp >= int(compiled.release_ticks[j])).OnlyEnforceIf(
                            arc_ij
                        )
                        num_constraints += 1
                    if stp > 0:
                        s_st = model.NewIntVar(0, h, f"stp_start:{m}:{i}->{j}")
                        num_int_vars += 1
                        model.Add(s_st + stp == starts[j]).OnlyEnforceIf(arc_ij)
                        num_constraints += 1
                        s_iv = model.NewOptionalIntervalVar(
                            s_st, stp, starts[j], arc_ij, f"stp_iv:{m}:{i}->{j}"
                        )
                        num_intervals += 1
                        machine_intervals[m].append(s_iv)
                        if "shared_cip_capacity" in enabled:
                            cip_intervals.append(s_iv)
                        setup_terms.append(stp * arc_ij)

            model.AddCircuit(arcs)
            num_constraints += 1

            # Fixed outage intervals on machine m (disjoint from BOTH processing and setup!)
            if "outage_windows" in enabled:
                for out_idx, (os_t, oe_t) in enumerate(compiled.outage_windows.get(m, ())):
                    out_iv = model.NewFixedSizeIntervalVar(
                        int(os_t), int(oe_t) - int(os_t), f"outage:{m}:{out_idx}"
                    )
                    num_intervals += 1
                    machine_intervals[m].append(out_iv)

            model.AddNoOverlap(machine_intervals[m])
            num_constraints += 1

        # 5. Shared CIP cumulative capacity evaluated ONLY on actual cleaning/setup intervals
        if (
            "shared_cip_capacity" in enabled
            and compiled.shared_cip_capacity is not None
            and cip_intervals
        ):
            model.AddCumulative(
                cip_intervals, [1] * len(cip_intervals), int(compiled.shared_cip_capacity)
            )
            num_constraints += 1

        # 6. Objective expressions & caps
        zero_const = model.NewConstant(0)
        makespan_var = model.NewIntVar(0, h, "makespan")
        num_int_vars += 1
        model.AddMaxEquality(makespan_var, [ends[j] for j in jobs])
        num_constraints += 1

        tard_vars: list[Any] = []
        for j in jobs:
            due_j = int(compiled.due_ticks[j])
            lateness_j = model.NewIntVar(-due_j, h, f"lateness:{j}")
            model.Add(lateness_j == ends[j] - due_j)
            t_j = model.NewIntVar(0, h, f"tard:{j}")
            num_int_vars += 2
            model.AddMaxEquality(t_j, [zero_const, lateness_j])
            num_constraints += 2
            tard_vars.append(t_j)
        total_tard_expr = sum(tard_vars)
        total_setup_expr = sum(setup_terms) if setup_terms else 0

        obj_expr_map: dict[str, Any] = {
            "OBJ-P02-MAKESPAN": makespan_var,
            "OBJ-FOOD-MAKESPAN": makespan_var,
            "OBJ-P02-TARD": total_tard_expr,
            "OBJ-IRON-TARDINESS": total_tard_expr,
            "OBJ-FOOD-TARDINESS": total_tard_expr,
            "OBJ-P02-SETUP": total_setup_expr,
            "OBJ-IRON-SETUP": total_setup_expr,
            "OBJ-FOOD-SETUP": total_setup_expr,
        }

        if compiled.objective_caps:
            for coid, cap_val in sorted(compiled.objective_caps.items()):
                model.Add(obj_expr_map[coid] <= int(cap_val))
                num_constraints += 1

        if compiled.objective_floors:
            for foid, floor_val in sorted(compiled.objective_floors.items()):
                model.Add(obj_expr_map[foid] >= int(floor_val))
                num_constraints += 1

        target_expr = obj_expr_map[compiled.objective_id]
        if compiled.objective_sense == "minimize":
            model.Minimize(target_expr)
        else:
            model.Maximize(target_expr)

        # 7. Deterministic CP-SAT solver execution
        solver = cp_model.CpSolver()
        workers = int(config.requested_threads) if config.requested_threads is not None else 1
        seed = int(config.requested_seed) if config.requested_seed is not None else 42
        solver.parameters.max_time_in_seconds = float(config.requested_time_limit_s)
        solver.parameters.num_search_workers = workers
        solver.parameters.random_seed = seed
        solver.parameters.relative_gap_limit = float(config.requested_mip_rel_gap)

        t0 = time.perf_counter()
        raw_status = solver.Solve(model)
        solve_dt = time.perf_counter() - t0
        raw_status_code = int(raw_status)
        status_name = str(solver.StatusName(raw_status))

        applied_opts = {
            "max_time_in_seconds": float(config.requested_time_limit_s),
            "num_search_workers": workers,
            "random_seed": seed,
            "relative_gap_limit": float(config.requested_mip_rel_gap),
        }
        stats = {
            "num_variables": num_int_vars + num_bool_vars,
            "num_binary_vars": num_bool_vars,
            "num_integer_vars": num_int_vars,
            "num_intervals": num_intervals,
            "num_constraints": num_constraints,
            "num_nonzeros": 0,
        }

        if raw_status == cp_model.OPTIMAL:
            native_status = NativeTerminationStatus.NATIVE_OPTIMAL
        elif raw_status == cp_model.FEASIBLE:
            native_status = NativeTerminationStatus.NATIVE_FEASIBLE
        elif raw_status == cp_model.INFEASIBLE:
            native_status = NativeTerminationStatus.INFEASIBLE
        elif raw_status == cp_model.MODEL_INVALID:
            native_status = NativeTerminationStatus.EXECUTION_FAILURE
        else:
            # cp_model.UNKNOWN -> never equate UNKNOWN with mathematical infeasibility
            native_status = NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE

        if raw_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return RawNativeOutcome(
                solver_name="OR_Tools_CP_SAT",
                solver_version=f"ortools-{ver}",
                native_status=native_status,
                raw_status_code=raw_status_code,
                raw_message=f"CP_SAT_{status_name}",
                raw_solution_payload=None,
                native_objective=None,
                native_bound=None,
                mip_rel_gap=None,
                solve_duration_s=solve_dt,
                applied_options=applied_opts,
                model_stats=stats,
            )

        # Extract actual integer assignments, starts, ends, setup_starts & predecessors
        out_assign: dict[str, str] = {}
        out_starts: dict[str, int] = {}
        out_ends: dict[str, int] = {}
        out_setup_starts: dict[str, int] = {}
        out_preds: dict[str, str | None] = {}

        for j in jobs:
            s_val = int(solver.Value(starts[j]))
            e_val = int(solver.Value(ends[j]))
            out_starts[j] = s_val
            out_ends[j] = e_val
            chosen_m: str | None = None
            for m in machines:
                if (j, m) in assign_bool and int(solver.Value(assign_bool[(j, m)])) == 1:
                    chosen_m = m
                    break
            if chosen_m is not None:
                out_assign[j] = chosen_m
                for pred_j, stp, arc_var in incoming_arcs[(j, chosen_m)]:
                    if int(solver.Value(arc_var)) == 1:
                        out_preds[j] = pred_j
                        out_setup_starts[j] = s_val - stp
                        break

        nat_obj = float(solver.ObjectiveValue())
        nat_bnd = float(solver.BestObjectiveBound())
        mip_gap: float | None = None
        if math.isfinite(nat_obj) and math.isfinite(nat_bnd):
            mip_gap = max(0.0, abs(nat_obj - nat_bnd) / max(1.0, abs(nat_obj)))

        return RawNativeOutcome(
            solver_name="OR_Tools_CP_SAT",
            solver_version=f"ortools-{ver}",
            native_status=native_status,
            raw_status_code=raw_status_code,
            raw_message=f"CP_SAT_{status_name}",
            raw_solution_payload={
                "assignments": out_assign,
                "start_ticks": out_starts,
                "end_ticks": out_ends,
                "setup_start_ticks": out_setup_starts,
                "predecessors": out_preds,
            },
            native_objective=nat_obj,
            native_bound=nat_bnd,
            mip_rel_gap=mip_gap,
            solve_duration_s=solve_dt,
            applied_options=applied_opts,
            model_stats=stats,
        )
