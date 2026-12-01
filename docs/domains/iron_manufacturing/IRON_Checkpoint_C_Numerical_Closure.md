# TaqaMind — Iron Manufacturing Checkpoint C Numerical Closure & Final Evidence Addendum

**Document ID:** `IRON_Checkpoint_C_Numerical_Closure`
**Sector / Domain:** `iron_manufacturing`
**Worktree:** `D:/tm_wt_iron_wp10`
**Branch:** `feature/iron_manufacturing/sector-readiness-wp10`
**Approved Develop Parent:** `5455cc8fd8114aaea7057f63ea1bfc708d91667a`
**Pinned WP05 Compatibility Target:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
**Reviewed Baseline Patch:** `IRON_Final.patch` (`291391` bytes, SHA-256 `e636bd10d1eb7f667610733d08369db38c9a96818d32376b6fdba023fcd10afa`, preserved byte-for-byte)
**Date:** 2026-12-01

---

## 1. `IR-C05` Residual — Pre-Conversion Underflow Closure

### 1.1 Source Location & Reachability
- **File / Function:** `src/taqamind/domains/iron_manufacturing/common/units.py` (`convert_series_unit`, `_reject_unsupported_dtype`, `_verify_no_pre_conversion_underflow`)
- **Production Reachability:** Confirmed directly reachable on both `origin/develop` (`5455cc8`) and `WP05` (`27cce63`) through `SafeCsvReader` -> `IronUnitAwareColumnMapper.apply_mapping` -> `convert_series_unit`.

### 1.2 Pre-Fix Reproduction (`IRON_C_Numerical_PreFix.log`)
Observed identically on both `develop` (`5455cc8`) and `WP05` (`27cce63`):
- `convert_series_unit(pd.Series(["1e-400", "1000.0"]), "kg", "metric_ton")` -> silently returned `[0.0, 1.0]`.
- `convert_series_unit(pd.Series(["-1e-400", "1000.0"]), "kg", "metric_ton")` -> silently returned `[-0.0, 1.0]`.
- `convert_series_unit(pd.Series([Decimal("1e-400"), Decimal("1000.0")], dtype=object), "kg", "metric_ton")` -> silently returned `[0.0, 1.0]`.
- `convert_series_unit(pd.Series([Decimal("-1e-400"), Decimal("1000.0")], dtype=object), "kg", "metric_ton")` -> silently returned `[-0.0, 1.0]`.
- `convert_series_unit(pd.Series(pd.Categorical(["1e-400", "1000.0"])), "kg", "metric_ton")` -> silently returned `[0.0, 1.0]`.
- End-to-end CSV upload through `IronManufacturingPipeline.validate_dataset(..., unit_overrides={"planned_lime_flux_kg": "metric_ton"})` containing `"1e-400"` -> silently passed column mapping and semantic validation (`status=ready, stage=semantic_validation, issues=[]`).

### 1.3 Minimal Implemented Correction
- Added `_reject_unsupported_dtype(dtype)` applied to both `series.dtype` and `series.cat.categories.dtype` for `CategoricalDtype` (with unique-category object validation when `cat_dtype` is `object`).
- Added `_verify_no_pre_conversion_underflow(series, values, non_missing_np, ...)` running only on positions where parsed `float64 == 0.0` for `object`, `StringDtype`, and `CategoricalDtype` inputs:
  - Uses exact `Decimal(raw_val.strip()) != 0` for strings, exact `raw_val != 0` for `Decimal` and `Fraction`, and rejects `Decimal("sNaN")` / non-finite `Decimal`.
  - Preserves genuine positive and negative zero (`0`, `0.0`, `-0.0`, `"0"`, `"0.0"`, `"-0.0"`, `"+0.0"`, `"0e-400"`, `Decimal("0")`, `Decimal("-0.000")`), valid scientific notation (`"1.5e3"`, `"-2.5e2"`), representable subnormals (`"1e-320"` when scaling does not underflow), genuine missing values (`None`, `np.nan`, `pd.NA`, empty CSV cells), duplicate indexes, and input immutability.
  - Preserves fully vectorized execution for ordinary native numeric Series (`float64`/`int64`/`Float64`/`Int64`) and skips `_validate_object_elements` per-element loops for pure `StringDtype`.
- No scientific formulas, physical thresholds, or unit conversion factors were altered.

### 1.4 Post-Fix Verification & Matched Numerical Benchmark
- **Focused Dual-Baseline Tests (`IRON_C_Numerical_Focused.log`):**
  - `origin/develop` (`5455cc8`): **`4 passed` in `0.80s`** (`Exit Code: 0`)
  - `WP05` (`27cce63`): **`4 passed` in `1.38s`** (`Exit Code: 0`)
- **Final Full Iron Suite (`IRON_C_Final_Develop_Regression.log`):**
  - `origin/develop` (`5455cc8`): **`48 passed, 0 failed, 0 skipped, 3 warnings` in `597.62s`** (`Exit Code: 0`, `Ruff check = 0`, `Ruff format = 0`)
- **Final Isolated WP05 Suite (`IRON_C_Final_WP05_Compatibility.log`):**
  - `WP05` (`27cce63`): **`40 passed, 1 skipped, 7 failed` in `252.21s`** + **`4 passed` in `109.89s`** on the 4 named Iron V1 workflow tests (`test_persistence_prediction_and_retraining.py`).
- **Matched Numerical Conversion & Preprocessing Benchmark (`IRON_C_Numerical_Benchmark.csv`):**
  - `unit_convert_float64_100000`: `1.68 ms` (`develop`) / `3.40 ms` (`WP05`), `1.337 MB` traced peak, `201.69–203.36 MB` OS RSS.
  - `unit_convert_string_dtype_100000`: `613.26 ms` (`develop`) / `658.74 ms` (`WP05`), `4.865 MB` traced peak, `202.47–204.23 MB` OS RSS.
  - `preprocessing_csv_unit_fe_100000`: `4380.34 ms` (`develop`) / `5526.27 ms` (`WP05`), `214.702 MB` traced peak, `200.36–202.03 MB` OS RSS (vs `214.698 MB` prior to this fix).
  - *Boundary Note:* The 100k-row preprocessing benchmark covers CSV parsing, unit conversion, and feature engineering only; it does **not** establish full E2E training or per-record `fsync` registry persistence scalability.

---

## 2. Energy V2 WP05 Compatibility Boundary (Exact Verified Node IDs)

Full WP05 sector compatibility is **explicitly NOT claimed**. Both `IRON_C_WP05_Compatibility.log` and `IRON_C_Final_WP05_Compatibility.log` record the exact same 7 deferred Energy V2 callback failures and 1 skipped Energy V2 prediction test on `WP05` (`27cce63`):

- **7 Deferred Failures — All Identical Root Cause:** `ValidationIssue(code='UNVERIFIED_CALLBACK_BLOCKED', stage=FEATURE_ENGINEERING, columns=('theoretical_nameplate_energy_kwh',))` because `allow_unverified_callbacks=False` is preserved and Energy V2 `100%` utilization fallback semantics (`IR-R04` / `SDR-IRON-01` / `CIR-IRON-004`) were intentionally not mutated:
  1. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_unconfirmed_energy_target_blocks_training`
  2. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_leakage_columns_rejected_on_ingest_and_prediction`
  3. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_end_to_end_energy_lifecycle_zero_retraining_and_factory_isolation[eaf_meltshop]`
  4. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_end_to_end_energy_lifecycle_zero_retraining_and_factory_isolation[rebar_hot_rolling]`
  5. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_end_to_end_energy_lifecycle_zero_retraining_and_factory_isolation[scrap_yard_reception]`
  6. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_v2_energy_retraining_promotion_and_version_history`
  7. `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py::test_v2_energy_templates_and_cli_parity`
- **1 Skipped Test on WP05:**
  - `tests/domains/iron_manufacturing/test_sector_readiness_regressions.py::test_ir_c03_energy_v2_prediction_registry_state_and_zero_retraining` — executes and **passes** on `origin/develop` (`5455cc8`), and explicitly skips on `WP05` (`27cce63`) with reason: `"Energy V2 runtime blocked on WP05 by UNVERIFIED_CALLBACK_BLOCKED (IR-R04 / CIR-IRON-002)."`.

---

## 3. Upstream Shared Core Status & Patch Reconstruction

- **Upstream Status (Reflected in `IRON_Core_Integration_Requests.md`):**
  - `WP06`: Published at `416e4b6b8b3286eaa18d87f160d619a2c9eb3787`.
  - `WP07`: Published and independently verified at `afaa4d3ab92504a522854ed7cb3df356c21c620d`.
  - `WP08`: Checkpoint A accepted; Checkpoint B authorized and in progress.
  - Neither WP07 nor WP08 is integrated into this branch; compatibility verification remains pinned to `WP05` (`27cce635d6d7cf371c9bbb86ebe37f8153c8c913`), and `CIR-IRON-005` remains mandatory for coordinated WP10 authoritative lifecycle integration.
- **Patch Artifacts Included in `IRON_Final_Review_Evidence.zip`:**
  - `IRON_Final.patch` — Original reviewed Checkpoint C patch (`291,391` bytes, SHA-256 `e636bd10d1eb7f667610733d08369db38c9a96818d32376b6fdba023fcd10afa`), preserved byte-for-byte.
  - `IRON_Final_Delta.patch` — Exact incremental delta from the reviewed `IRON_Final.patch` tree to the final numerical-closure working tree.
  - `IRON_Final_Updated.patch` — Complete final patch against approved develop parent `5455cc8fd8114aaea7057f63ea1bfc708d91667a`.
