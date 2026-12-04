"""Capability-based SciPy/HiGHS Native Solver Adapter (OR-WP04).

Uses scipy.optimize.linprog(method="highs") for continuous LP models and
scipy.optimize.milp (HiGHS) for MILP models. Preserves raw native status,
incumbent vector, objective, dual bound, and wall-clock solve duration without
passing arbitrary unchecked options through to the solver.
"""

from __future__ import annotations

import math
import time
from typing import Any, Protocol

import numpy as np
import scipy
from scipy import sparse
from scipy.optimize import Bounds, LinearConstraint, linprog, milp

from .contracts import NativeTerminationStatus, SolverConfigurationDescriptor
from .execution_contracts import CompiledLinearModel, RawNativeOutcome


class SolverAdapter(Protocol):
    """Protocol for native solver adapters and deterministic test doubles."""

    @property
    def solver_family(self) -> str: ...

    @property
    def solver_version(self) -> str: ...

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome: ...


def _map_highs_status(code: int, has_x: bool) -> NativeTerminationStatus:
    if code == 0:
        return NativeTerminationStatus.NATIVE_OPTIMAL
    if code == 1:
        return (
            NativeTerminationStatus.TIMEOUT_WITH_CANDIDATE
            if has_x
            else NativeTerminationStatus.TIMEOUT_WITHOUT_CANDIDATE
        )
    if code == 2:
        return NativeTerminationStatus.INFEASIBLE
    if code == 3:
        return NativeTerminationStatus.UNBOUNDED
    return NativeTerminationStatus.EXECUTION_FAILURE


class SciPyHiGHSAdapter:
    """Authoritative SciPy/HiGHS LP & MILP adapter."""

    def __init__(self) -> None:
        self._version = f"scipy-{scipy.__version__}-highs"

    @property
    def solver_family(self) -> str:
        return "SciPy_HiGHS"

    @property
    def solver_version(self) -> str:
        return self._version

    def solve(
        self, compiled: CompiledLinearModel, config: SolverConfigurationDescriptor
    ) -> RawNativeOutcome:
        n_v = len(compiled.variable_names)
        n_c = len(compiled.constraint_names)
        c_vec = np.array(compiled.obj_coeffs, dtype=np.float64)
        lb_v = np.array(compiled.var_lb, dtype=np.float64)
        ub_v = np.array(compiled.var_ub, dtype=np.float64)

        rows = [t[0] for t in compiled.a_triplets]
        cols = [t[1] for t in compiled.a_triplets]
        vals = [t[2] for t in compiled.a_triplets]
        a_csc = sparse.csc_matrix((vals, (rows, cols)), shape=(n_c, n_v), dtype=np.float64)
        clb = np.array(compiled.con_lb, dtype=np.float64)
        cub = np.array(compiled.con_ub, dtype=np.float64)

        applied_opts: dict[str, Any] = {
            "time_limit": float(config.requested_time_limit_s),
            "presolve": True,
        }
        t0 = time.perf_counter()
        try:
            if compiled.requires_milp:
                applied_opts["mip_rel_gap"] = float(config.requested_mip_rel_gap)
                integrality = np.array(
                    [0 if k == "continuous" else 1 for k in compiled.variable_kinds],
                    dtype=np.int8,
                )
                res = milp(
                    c=c_vec,
                    integrality=integrality,
                    bounds=Bounds(lb_v, ub_v),
                    constraints=LinearConstraint(a_csc, clb, cub),
                    options=applied_opts,
                )
                raw_x = tuple(float(v) for v in res.x) if res.x is not None else None
                native_obj = (
                    float(res.fun)
                    if res.fun is not None and math.isfinite(float(res.fun))
                    else None
                )
                dual_b = getattr(res, "mip_dual_bound", None)
                native_bound = (
                    float(dual_b) if dual_b is not None and math.isfinite(float(dual_b)) else None
                )
                gap_val = getattr(res, "mip_gap", None)
                mip_gap = (
                    float(gap_val)
                    if gap_val is not None and math.isfinite(float(gap_val))
                    else None
                )
                status_code = int(res.status)
                msg = str(res.message)
            else:
                # Split into equality (clb == cub) and <= (cub finite) / >= (clb finite)
                eq_rows: list[int] = []
                ub_rows: list[int] = []
                lb_rows: list[int] = []
                for idx in range(n_c):
                    if clb[idx] == cub[idx]:
                        eq_rows.append(idx)
                    else:
                        if math.isfinite(cub[idx]):
                            ub_rows.append(idx)
                        if math.isfinite(clb[idx]):
                            lb_rows.append(idx)
                a_eq = a_csc[eq_rows, :] if eq_rows else None
                b_eq = cub[eq_rows] if eq_rows else None
                a_ub_parts = []
                b_ub_parts = []
                if ub_rows:
                    a_ub_parts.append(a_csc[ub_rows, :])
                    b_ub_parts.append(cub[ub_rows])
                if lb_rows:
                    a_ub_parts.append(-a_csc[lb_rows, :])
                    b_ub_parts.append(-clb[lb_rows])
                a_ub = sparse.vstack(a_ub_parts, format="csc") if a_ub_parts else None
                b_ub = np.concatenate(b_ub_parts) if b_ub_parts else None
                bounds = list(zip(lb_v.tolist(), ub_v.tolist(), strict=True))
                res = linprog(
                    c=c_vec,
                    A_ub=a_ub,
                    b_ub=b_ub,
                    A_eq=a_eq,
                    b_eq=b_eq,
                    bounds=bounds,
                    method="highs",
                    options=applied_opts,
                )
                raw_x = tuple(float(v) for v in res.x) if res.x is not None else None
                native_obj = (
                    float(res.fun)
                    if res.fun is not None and math.isfinite(float(res.fun))
                    else None
                )
                native_bound = native_obj if int(res.status) == 0 else None
                mip_gap = 0.0 if int(res.status) == 0 else None
                status_code = int(res.status)
                msg = str(res.message)
        except Exception as exc:
            dt = time.perf_counter() - t0
            return RawNativeOutcome(
                solver_name=self.solver_family,
                solver_version=self.solver_version,
                native_status=NativeTerminationStatus.EXECUTION_FAILURE,
                raw_status_code=-1,
                raw_message=f"NATIVE_SOLVER_EXCEPTION:{exc}",
                solve_duration_s=dt,
                applied_options=applied_opts,
            )

        dt = time.perf_counter() - t0
        return RawNativeOutcome(
            solver_name=self.solver_family,
            solver_version=self.solver_version,
            native_status=_map_highs_status(status_code, raw_x is not None),
            raw_status_code=status_code,
            raw_message=msg,
            raw_x=raw_x,
            native_objective=native_obj,
            native_bound=native_bound,
            mip_rel_gap=mip_gap,
            solve_duration_s=dt,
            applied_options=applied_opts,
        )
