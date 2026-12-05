# TaqaMind — Textile Manufacturing Operations Research Foundation (`TX-OR-A` .. `TX-OR-F`)

- **Approved Publication Parent:** `dcb6fcb9a3b22aa4b130fe2ac076ee6cada30d17` (`research/textile/business-analytics-tx-ba`, tree `ed3c4e0be601cd0f6da80c81e84fd890d85c8e4c`)
- **Approved Dedicated Publication Branch:** `research/textile/operations-research-tx-or`
- **Approved Repository Directory:** `docs/research/textile_operations_research/`
- **Scope:** Curated, maintainable Textile Operations Research mathematical formulations (`TX-OR-P01`, `TX-OR-P02`), numerical policies, independent candidate verification, complete persisted attempt authority (`TX-OR-EF-R01..R04`), multi-objective tradeoffs & tie-breaking, continuous & sampled finite-scenario robustness, and Shared Optimization Core / `DB-R` / `BE-R` handover (`18` curated files). Zero production Shared Optimization, Shared BA, PostgreSQL, Backend, or contract code changes.

## Curated Publication Contents

### Consolidated Specifications
1. [01_formal_p01_allocation_specification.md](01_formal_p01_allocation_specification.md) — Formal `TX-OR-P01` Weaving length & Knitting mass production allocation (continuous LP, fixed-charge MILP, discrete beam/lot MILP).
2. [02_formal_p02_scheduling_specification.md](02_formal_p02_scheduling_specification.md) — Formal `TX-OR-P02` nonpreemptive integer-tick scheduling (`INT_TICKS_V1`) with initial states, directional setups, calendar outages, setup-release modes, and precedence.
3. [03_numerical_policy_verification_and_authority.md](03_numerical_policy_verification_and_authority.md) — Exact Decimal (`DEC_1E12_1E18_EXACT`), LP tolerance (`DEC_LP_1E7_TOL`), integer ticks (`INT_TICKS_V1`), canonical serialization, complete persisted candidate/protocol evidence, offline verification, and mandatory campaign success gate (`TX-OR-EF-R03`, `R04`).
4. [04_multi_objective_and_finite_scenario_robustness.md](04_multi_objective_and_finite_scenario_robustness.md) — Bounded `P01`/`P02` multi-objective tradeoffs, 3-job dominance/lexicographic tie-breaking (`TX-OR-EF-R02`), and exact analytical continuous minimax cost (`1,250 CUR`) vs minimax regret (`200 CUR`) (`TX-OR-EF-R01`).
5. [05_shared_core_and_db_backend_handover.md](05_shared_core_and_db_backend_handover.md) — Unified Shared Optimization Core ownership (reconciled with Iron OR `d0b5349e` & Food OR `b6318168`), `DB-R`/`BE-R` coordination, and preserved `TX-R`/`TX-BA` scientific & economic limitations.

### Machine-Readable Registers (`tables/`)
- [TX_OR_EF_Parameter_and_Variable_Register.csv](tables/TX_OR_EF_Parameter_and_Variable_Register.csv), [TX_OR_EF_Constraint_and_Objective_Register.csv](tables/TX_OR_EF_Constraint_and_Objective_Register.csv), [TX_OR_EF_Solver_Eligibility_and_Environment_Register.csv](tables/TX_OR_EF_Solver_Eligibility_and_Environment_Register.csv), [TX_OR_EF_Controlled_Reference_and_D_Results_Register.csv](tables/TX_OR_EF_Controlled_Reference_and_D_Results_Register.csv), [TX_OR_EF_MultiObjective_Tradeoff_Outcomes.csv](tables/TX_OR_EF_MultiObjective_Tradeoff_Outcomes.csv)
- [TX_OR_EF_Finite_Scenario_Robustness_and_Regret.csv](tables/TX_OR_EF_Finite_Scenario_Robustness_and_Regret.csv), [TX_OR_EF_Scientific_and_Economic_Limitations_Register.csv](tables/TX_OR_EF_Scientific_and_Economic_Limitations_Register.csv), [TX_OR_EF_Shared_Core_and_DB_Backend_Handover.csv](tables/TX_OR_EF_Shared_Core_and_DB_Backend_Handover.csv), [TX_OR_EF_Accepted_Source_Identity_Register.csv](tables/TX_OR_EF_Accepted_Source_Identity_Register.csv), [TX_OR_EF_Historical_Archive_Identity_Register.csv](tables/TX_OR_EF_Historical_Archive_Identity_Register.csv)

### Portable Research-Only Reference Engine & Tests (`reproducibility/`)
- [tx_or_reference_engine.py](reproducibility/tx_or_reference_engine.py) & [test_tx_or_reference_engine.py](reproducibility/test_tx_or_reference_engine.py)

## Portable Reproducibility Instructions

```bash
# 1. Focused regression tests (TX-OR-D-R01..R04 & TX-OR-EF-R01..R04)
PYTHONPATH=docs/research/textile_operations_research/reproducibility \
  pytest -p no:cacheprovider docs/research/textile_operations_research/reproducibility/test_tx_or_reference_engine.py -v

# 2. Successor verified campaign with offline re-verification & mandatory gate (normal and Python -O)
PYTHONPATH=docs/research/textile_operations_research/reproducibility \
  python docs/research/textile_operations_research/reproducibility/tx_or_reference_engine.py --out-dir /tmp/tx_or_pub_1
PYTHONPATH=docs/research/textile_operations_research/reproducibility \
  python -O docs/research/textile_operations_research/reproducibility/tx_or_reference_engine.py --out-dir /tmp/tx_or_pub_2
```
