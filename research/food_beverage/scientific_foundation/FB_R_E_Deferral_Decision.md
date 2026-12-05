# Formal Decision Record: Deferral of Checkpoint E (`FB-R-E`)

**Decision:** **DEFER `FB-R-E` (Conditional Experimental Validation)**
**Date:** 2026-12-01
**Scope:** All six Food & Beverage batch-level prediction tasks (`bakery_waste_v1`, `dairy_waste_v1`, `beverage_waste_v1`, `bakery_energy_v2`, `dairy_energy_v2`, `beverage_energy_v2`).

## Rationale
1. **Zero Qualified Measured Datasets:** Across 13 discovered public dataset entries (`DS-01`–`DS-13`), **0** `DIRECT_TRAINING_CANDIDATE` datasets exist with batch-level measured `waste_quantity_kg`/`L` or `total_electrical_energy_kwh` paired with pre-production planned inputs.
2. **Auxiliary Datasets Cannot Substitute:** `DS-01`–`DS-07` are auxiliary/facility-level/pilot proxies (`AUXILIARY_EVIDENCE`).
3. **Synthetic Data Prohibition:** Synthetic engineering scenarios (`FB_Engineering_Scenario_Results.csv`) and synthetic template fixtures (`FB_Final_Template_Verification_Results.csv`) verify mathematics and software schemas only; they cannot establish industrial predictive accuracy.

## Reopening Conditions
`FB-R-E` may be reopened for a specific `(factory_id, task_key)` **only** after real factory data are collected using the Checkpoint F collection package, `TargetConfirmation == CONFIRMED`, and all items in `FB_Final_Six_Task_Readiness_Assessment.xlsx` are satisfied.
