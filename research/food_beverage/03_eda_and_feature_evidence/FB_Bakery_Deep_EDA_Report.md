# Bakery Manufacturing — Deep EDA Report (FB-R-B)

## 1. Bakery Scheduling (`DS-03` — Mendeley `10.17632/7x5t3rxx5f.1`, `BK20`)
- **Structural Reconstruction (`FB-RA-F03`):** The 210-row `BK20` worksheet contained `1,881` blank cells because 4 logical tables shared one sheet:
  - `1,630` blanks from embedded master/metadata columns (`dataset` [1 non-null], `machine_*` [10 non-null], `employee_*` [6 non-null], `Fixed_position` [1 non-null]).
  - `251` blanks from optional routing assignments (`machines_ employees1_ME` [44 blanks], `machines_ employees2_ME` [207 blanks]).
- **Reconstructed Tables:** `bk20_machines_master.csv` (`10` machines), `bk20_employees_master.csv` (`6` employee shifts), `bk20_operations_routing.csv` (`210` stage operations across `20` product groups and `3` product IDs, preserving `source_row_idx`).
- **Relevance:** Confirms multi-machine stage routing (`Baking`: 25, `Preparation`: 20, `Kneading`: 20, `Dough rest`: 16, etc.) and changeover/cleaning constraints. **Not** direct waste or energy training data.

## 2. Jordan Commercial Bakery Oven (`DS-04` — Mendeley `10.17632/fpbsk3rn6k.1`)
- **Sample & Quality:** `n=35` rows (`1` missing row in `Actual Failure in Oven` and `Sensor Error`, `0` duplicates).
- **Group Comparison (`Actual Failure in Oven`):**
  - `Failure = 0` (`n=17`): `Overshoot (C)` mean `2.065°C` (median `1.93°C`); `Cycle Time (sec)` mean `24.697s` (median `24.85s`).
  - `Failure = 1` (`n=17`): `Overshoot (C)` mean `23.479°C` (median `22.89°C`); `Cycle Time (sec)` mean `59.382s` (median `58.88s`).
- **Limitations:** Realized post-start thermal control telemetry (`Overshoot`, `Cycle Time`, `Failure`) cannot be used as pre-production predictors and lacks measured waste `kg` or electrical `kWh`.
