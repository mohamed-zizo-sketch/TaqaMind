# Food & Beverage — Shared Core Integration Requests (CIR)

**Reporting Sector:** `food_beverage`
**Sector Readiness Branch:** `feature/food_beverage/sector-readiness-wp10` (parent `5455cc8fd8114aaea7057f63ea1bfc708d91667a`)
**Published Shared Core Compatibility Baseline:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913` (`feature/core/wp05-model-specific-preprocessing`)
**Upstream Core Status Note:** `WP06` is published at `416e4b6b8b3286eaa18d87f160d619a2c9eb3787`, `WP07` is published and accepted at `afaa4d3ab92504a522854ed7cb3df356c21c620d`, and `WP08` Checkpoint B implementation is currently authorized and in progress. This Food & Beverage readiness branch remains pinned to `WP05` (`27cce635d6d7cf371c9bbb86ebe37f8153c8c913`) compatibility; `WP07`/`WP08` have not yet been integrated into this sector branch.

---

## CIR-FB-001 — Null-Fallback (`CoalesceExpr` / `IsNullExpr`) for Declarative `RowLocalExpr`

- **Request ID:** `CIR-FB-001`
- **Classification:** Non-blocking for V1 Waste; **Blocking for exact semantic parity of Energy V2 `theoretical_nameplate_energy_kwh` on WP05+** (coordinates with `CIR-IRON-004` and Textile `RowLocalExpr` findings)
- **Affected Industrial Process:** `bakery`, `dairy`, `beverage` (`ENERGY_EFFICIENCY`)
- **Source File & Symbol:** `src/taqamind/core/feature_engineering/row_local.py` (`RowLocalExpr`, `WhereExpr`) vs `src/taqamind/domains/food_beverage/energy_contracts.py` (`compute_theoretical_nameplate_energy_kwh`, `build_energy_derived_specs`)
- **Confirmed Problem:**
  - The approved `develop` (`5455cc8`) implementation of `theoretical_nameplate_energy_kwh` computes `machine_rated_power_kw * planned_operating_duration_hr * (planned_utilization_pct.fillna(100.0) / 100.0)`, substituting `100.0`% when `planned_utilization_pct` is missing (`NaN` / `pd.NA`).
  - Under `WP05` (`27cce63`), `RowLocalExpr` provides `BinaryExpr`, `UnitScaleExpr`, `WhereExpr`, `DatetimePartExpr`, and `SqrtExpr`, but **no** `CoalesceExpr` or `IsNullExpr`. Moreover, `WhereExpr.evaluate` (`row_local.py:212`) masks `cond_bool.isna()` to `pd.NA`, so `WhereExpr` cannot express a missing-value fallback.
- **Minimal Reproducible Example:**
  ```python
  df = pd.DataFrame({
      "machine_rated_power_kw": [50.0],
      "planned_operating_duration_hr": [2.0],
      "planned_utilization_pct": [pd.NA],
  })
  # Legacy callback returns 100.0 kWh; BinaryExpr + UnitScaleExpr returns <NA>.
  ```
- **Expected Behavior:** Exact declarative `RowLocalExpr` equivalent returning `100.0` kWh when `planned_utilization_pct` is `pd.NA` (matching `compute_theoretical_nameplate_energy_kwh`), without bypassing `UNVERIFIED_CALLBACK_BLOCKED`.
- **Required Core Capability:** Add a restricted row-local `CoalesceExpr` (or `IsNullExpr`) node to `taqamind.core.feature_engineering.row_local`.
- **Temporary Compatibility Strategy:** Preserve `compute_theoretical_nameplate_energy_kwh` (`100.0`% fallback) on `develop` (`5455cc8`), and on `WP05` (`27cce63`) explicitly block missing `planned_utilization_pct` cells or absent `planned_utilization_pct` columns in both `TRAINING` and `PREDICTION` via `WP05_NULL_UTILIZATION_BLOCKED` (using Core's bounded `read_verified_csv`), never bypassing `UNVERIFIED_CALLBACK_BLOCKED` or silently imputing a physical denominator.

---

## CIR-FB-002 — Protected Active-Model Evaluation for Replacement Promotion (`WP07` / `WP08` / `WP10`)

- **Request ID:** `CIR-FB-002`
- **Classification:** Outstanding sector integration requirement (`WP07` / `WP08` / `WP10`)
- **Affected Industrial Process:** `bakery`, `dairy`, `beverage` (both Waste V1 and Energy V2)
- **Source File & Symbol:** `src/taqamind/core/evaluation/evaluator.py` (`ProtectedFinalEvaluator`) vs `src/taqamind/domains/food_beverage/pipeline.py` (`promote_model`) and `energy_pipeline.py` (`train_and_evaluate`)
- **Confirmed Distinction & Integration Status:**
  - **Training-run baseline (`evaluation.baseline_mae`):** Evaluated during a single training run and may be `DummyRegressor` or `HistoricalRate`; it is **not** equivalent to the currently `ACTIVE` production model.
  - **Actual currently active production model (`ACTIVE`):** Must be evaluated on the challenger's protected test partition (`manifest.test.record_ids`) to authorize `ModelTransitionAction.PROMOTION` via `PromotionComparison`.
  - **WP07 authoritative protected active-model evaluation capability:** Now delivered upstream at `afaa4d3ab92504a522854ed7cb3df356c21c620d`.
  - **WP08 authoritative lifecycle consumption:** Currently in progress upstream.
  - **WP10 sector integration:** Pending — `WP07`/`WP08` have not yet been integrated into this `food_beverage` readiness branch.
- **Temporary Compatibility Strategy:** Until WP10 integrates the authoritative WP07/WP08 lifecycle contract, replacement promotion is unconditionally blocked with `PROMOTION_COMPARISON_UNAVAILABLE` even when a caller supplies an arbitrary `active_model_mae` scalar (rejected before training, evaluation, or model registration in `energy_pipeline.py` and in `promote_model` in `pipeline.py`). Legitimate initial `FIRST_ACTIVATION` proceeds normally, and retrained `v2` remains `VALIDATED` while `v1` is preserved `ACTIVE`.

---

## WP10 Verification & Integration Limitations (Recorded for Sector Integration)

1. Assert the specific rejection reason when attempting promotion of a `REJECTED` model.
2. Independently exercise accepted replacement with automatic activation requested and unavailable authoritative comparison.
3. Verify exact prediction observation and request identity bindings.
4. Replace temporary sector lifecycle governance (`core_compat.py` / temporary promotion blocks) with the accepted Shared Core lifecycle contract.
5. Reverify current Core compatibility (`WP06`–`WP09`) rather than relying on `WP05` capability detection.
