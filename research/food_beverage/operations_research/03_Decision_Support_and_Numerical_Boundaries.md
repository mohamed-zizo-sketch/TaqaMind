# Decision-Support Methodology, Numerical & Solver Boundaries

## 1. Numerical Policy & Solver Eligibility Matrix
| Solver | Problem Family | Eligible Numerical Policies | Notes |
|---|---|---|---|
| **OR-Tools MinCostFlow** | FB-OR01 | `DEC_1E12_1E18_EXACT` | Exact integer scaling (`qty_scale`, `cost_scale`); native `time_limit`/`seed` unsupported. |
| **HiGHS MIP** | FB-OR01 | `DEC_1E12_1E18_EXACT` | Supports `max_lots` binary linking; `threads=1`, `time_limit`, `random_seed` verified `kOk`. |
| **HiGHS LP / Google GLOP** | FB-OR01 | `DEC_LP_1E7_TOL` | Floating-point LP only (never claimed exact native arithmetic); `rel_tol <= 1e-7`. |
| **OR-Tools CP-SAT** | FB-OR02 | `INT_TICKS_V1` | Full multi-line shared-CIP & outage support; `num_search_workers=1`, `random_seed` applied. |
| **HiGHS Single-Line MIP** | FB-OR02 | `INT_TICKS_V1` | Restricted to `1` line, `0` outages; in historical bounded benchmarks, the Big-M formulation exhibited exponential solve-time growth beyond ~6-8 batches (historical benchmark observation, not a universal solver limit). |

## 2. Sensitivity & Dual Interpretation Boundaries
- Accepted `OR01` demand boundary: `139 kg -> 445.50 EGP`, `140 kg -> 450.00 EGP`, `141 kg -> recorded infeasible` (consistent with `+4.5 EGP/kg` local `D1` dual; valid only within current basis, subject to degeneracy).
- Increasing `cip_capacity` (`1 -> 2`) on the `4x2` fixture did not change optimal tardiness (`6 -> 6`); inconclusive perturbations are separated from established effects.

## 3. Multi-Objective & Uncertainty Semantics
- Distinguish **here-and-now** decisions (common plan), **adaptive** decisions (recourse), and **scenario-specific reoptimization**.
- Distinguish **robust feasibility**, **minimax cost**, and **minimax regret**; never invent scenario probabilities.
