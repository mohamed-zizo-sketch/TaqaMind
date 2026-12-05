# FB-OR01 Mathematical Specification: Ingredient Lot Allocation

## 1. Decision Variables & Mandatory Food-Safety Constraints
For released ingredient lots $i \in L$ and mandatory demands $d \in D$ over eligible same-ingredient, dimensionally consistent (`kg/mass` vs `L/volume`), non-quarantined, non-expired (`expiry_tick >= use_tick`) arcs $(i, d) \in E$:
- Continuous allocation $x_{i,d} \ge 0$ (`kg` or `L`), bounded by $x_{i,d} \le U_{i,d}$
- Binary activation indicator $z_{i,d} \in \{0, 1\}$ with linking inequality $x_{i,d} \le U_{i,d} z_{i,d}$ (noting that $x_{i,d} \le U_{i,d} z_{i,d}$ alone does not establish equivalence between $z_{i,d} = 1$ and positive flow $x_{i,d} > 0$; actual positive allocation arcs $\{ (i,d) : x_{i,d} > 0 \}$ are strictly distinguished from binary activation indicators $z_{i,d}$)
- **Supply**: $\sum_{d:(i,d)\in E} x_{i,d} \le \text{available\_qty}_i - \text{reserved\_qty}_i$
- **Mandatory Demand**: $\sum_{i:(i,d)\in E} x_{i,d} = \text{required\_qty}_d$
- **Lot Cardinality** (when specified): $\sum_{i:(i,d)\in E} z_{i,d} \le \text{max\_lots}_d$

## 2. Multi-Objective Pareto Specification (Synthetic `5 kg` Grid Fixture)
- Fixture: `L1` (`25 kg`), `L2` (`80 kg`), `L3` (`25 kg`); `D1 = 40 kg`, `D2 = 40 kg`; `431` feasible allocations on the `5 kg` grid.
- **Distinct Non-Dominated Vectors** (`Cost_EGP`, `ActiveArcs`):
  1. `(140 EGP, 4 active arcs)` — `3` distinct activated lots (`L1->D1=25, L2->D1=15, L2->D2=15, L3->D2=25`)
  2. `(190 EGP, 3 active arcs)` — `2` distinct activated lots (`L2->D1=40, L2->D2=15, L3->D2=25`)
  3. `(240 EGP, 2 active arcs)` — `1` distinct activated lot (`L2->D1=40, L2->D2=40`)
- **Weighted-Sum Tie Semantics**: Under $J(w) = w \frac{C - 140}{100} + (1 - w)\frac{A - 2}{2}$, at $w = 0.5$ all three vectors attain $J(0.5) = 0.5$. Thus `(190, 3)` is a **supported tied optimum**, not an unsupported Pareto point. Active allocation arcs ($A$) and distinct activated lots remain strictly distinguished.

## 3. Robust Optimization: Minimax Cost vs Minimax Regret (`c1 in {1.5, 2.0, 4.5}`)
- **Scenario Optima**: `152.5 EGP` (`c1=1.5`), `165.0 EGP` (`c1=2.0`), `190.0 EGP` (`c1=4.5`).
- **Original Common Plan** (`L2->D1=40, L2->D2=40`): `240.0 EGP` across all scenarios; max regret `87.5 EGP` (robust feasible, not robust optimal).
- **Global Minimax-Cost Optimum** (`L2->D1=40, L2->D2=15, L3->D2=25`): `190.0 EGP` across all scenarios; max regret `37.5 EGP` (minimax-regret optimal only within the `x(L1,D1)=0` invariant-plan subset).
- **Global Minimax-Regret Optima** (over all `431` grid allocations):
  1. **Preferred (lower worst-case cost)**: `L1->D1=10, L2->D1=30, L2->D2=15, L3->D2=25` -> scenario costs `(175.0, 180.0, 205.0 EGP)`, regrets `(22.5, 15.0, 15.0 EGP)`, worst-case `205.0 EGP`, **max regret `22.5 EGP`**.
  2. **Tied Regret Alternative**: `L1->D1=15, L2->D1=25, L2->D2=15, L3->D2=25` -> scenario costs `(167.5, 175.0, 212.5 EGP)`, worst-case `212.5 EGP`, **max regret `22.5 EGP`**.
