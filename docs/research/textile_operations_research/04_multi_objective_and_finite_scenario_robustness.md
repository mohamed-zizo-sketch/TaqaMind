# 04 — Multi-Objective Tradeoffs, Dominance & Continuous Robust Optima

## 1. Multi-Objective Tradeoffs & Dominance Classification (`TX-OR-EF-R02`)
Tabulated in [TX_OR_EF_MultiObjective_Tradeoff_Outcomes.csv](tables/TX_OR_EF_MultiObjective_Tradeoff_Outcomes.csv):
- **`TX-OR-P01` (Cost vs Active Setup Arcs):** Genuine non-dominated epsilon-constraint tradeoff: `sum y <= 2` -> `2,120.0 CUR` (`active_y=2`) vs `sum y <= 3` -> `2,060.0 CUR` (`active_y=3`).
- **`TX-OR-P02` (2-Job Genuine Tradeoff Preserved):** `(T=2, S=3)` vs `(T=4, S=1)`.
- **`TX-OR-P02` (3-Job Primary Ties, Dominance & Lexicographic Tie-Breaking):** On the 3-job fixture, `T=3` and `S=2` (`C_max=11`) are attained simultaneously, strictly dominating the alternative primary-setup-optimal candidate `(T=21, S=2, C_max=25)`. The 3-job case is therefore classified explicitly as **primary objective ties / dominated primary-optimal candidate / secondary objective variability**, resolved deterministically via lexicographic tie-breaking (`MO-P02-3J-LEX-TARD-AT-S2`: minimize tardiness s.t. `S <= 2` -> `T=3, S=2, C_max=11`).

## 2. Continuous Minimax Cost vs Minimax Regret (`TX-OR-EF-R01`)
Tabulated in [TX_OR_EF_Finite_Scenario_Robustness_and_Regret.csv](tables/TX_OR_EF_Finite_Scenario_Robustness_and_Regret.csv) (zero fabricated probability distributions):
- Let $x \in [0, 60]$ kg be common allocation to `KM1` (`KM2 = 100 - x`).
- Scenario costs: $C_{\text{nom}}(x) = C_{\text{tight}}(x) = 1400 - 4x$; $C_{\text{shift}}(x) = 1100 + 4x$; scenario optimal benchmarks: `1,000`, `1,160`, `1,100 CUR`.
- **Unique Continuous Minimax Cost Optimum (`PLAN-E-CONT-MINIMAX-COST`):** Solving $1400 - 4x = 1100 + 4x$ yields $x^* = 37.5$ kg (`KM2 = 62.5` kg) with **worst-case cost = `1,250.0 CUR`** across all three scenarios (regrets `250`, `90`, `150` -> max regret = `250.0 CUR`), independently verified across all 3 scenarios.
- **Unique Continuous Minimax Regret Optimum (`PLAN-C-ROBUST-50-50`):** Solving $\max(400 - 4x, 240 - 4x, 4x)$ via $400 - 4x = 4x$ yields $x^* = 50.0$ kg (`KM2 = 50.0` kg) with **max regret = `200.0 CUR`** and worst-case cost = `1,300.0 CUR`.
- **Sampled vs Global Distinction:** Evaluating discrete sampled plans does not establish continuous optimality; analytical proof establishes global continuous optima on $x \in [0, 60]$. Nominal deterministic `PLAN-A-NOMINAL` (`x=100`) is infeasible under `SCN-TIGHT-KM1`.
