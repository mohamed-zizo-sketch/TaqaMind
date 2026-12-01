# TaqaMind — Iron Manufacturing Checkpoint B: Sector Readiness Implementation Report

**Document ID:** `IRON_Checkpoint_B_Implementation`
**Sector / Domain:** `iron_manufacturing`
**Readiness Branch:** `feature/iron_manufacturing/sector-readiness-wp10` (uncommitted working tree in isolated worktree `D:\tm_wt_iron_wp10`)
**Approved Sector Parent:** `origin/develop` @ `5455cc8fd8114aaea7057f63ea1bfc708d91667a`
**Published Shared Core Compatibility Baseline:** `origin/feature/core/wp05-model-specific-preprocessing` @ `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
**Date:** 2026-11-30
**Status:** **Complete — Ready for Independent Review (Zero Commits / Zero Pushes / Zero Core Edits)**

---

## 1. Executive Verification Summary

| Environment / Suite | Core Commit | Iron Source | Python / Package Path | Passed | Failed | Skipped | Warnings | Runtime | Exit Code | Raw Log |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| **Pre-Fix WP05 Overlay** | `27cce635d6d7` | `5455cc8fd811` (pre-fix) | `D:\TaqaMind\.venv\Scripts\python.exe` -> `D:\tm_wt_wp05_compat\src\taqamind\__init__.py` | **10** | **20** | 0 | 0 | 8.17s | `1` | `IRON_PreFix_Regression.log` |
| **Post-Fix `develop` Suite** | `5455cc8fd811` | `sector-readiness-wp10` (working tree) | `D:\TaqaMind\.venv\Scripts\python.exe` -> `D:\tm_wt_iron_wp10\src\taqamind\__init__.py` | **42** | **0** | 0 | 3 | 641.45s | `0` | `IRON_Develop_Regression.log` |
| **Post-Fix WP05 Overlay** | `27cce635d6d7` | `sector-readiness-wp10` (overlaid) | `D:\TaqaMind\.venv\Scripts\python.exe` -> `D:\tm_wt_wp05_compat\src\taqamind\__init__.py` | **35** | **7*** | 0 | **0** | 586.93s | `1` | `IRON_WP05_Compatibility.log` |
| **Ruff Lint / Format / Diff** | `5455cc8fd811` | `sector-readiness-wp10` (15 changed `.py` files) | `ruff 0.17.6` | All checks passed | 0 | — | 0 | <1s | `0` | Verified below |

> **\*Honest Explanation of the 7 Remaining WP05 Failures (Section 9 / `IR-R04` Compliance):**
> - **All 32/32 V1 Waste + new regression tests PASSED on WP05 (`27cce63`)**, including **100% recovery of all 4 named `IR-05` tests** in `test_persistence_prediction_and_retraining.py` (`test_mandatory_train_once_predict_many_zero_retraining`, `test_corrupted_model_artifact_and_incompatible_contract_rejected`, `test_explicit_retraining_reuse_preservation_promotion_and_rollback`, `test_end_to_end_rebar_rolling_and_cli_workflow`) and all 3 V2 Energy contract tests.
> - The **only 7 failures on WP05** are the 7 Energy V2 runtime tests in `test_energy_v2_pipeline.py`, each failing solely on `UNVERIFIED_CALLBACK_BLOCKED` for `theoretical_nameplate_energy_kwh`. Per mandatory condition **`IR-R04`**, we did **not** silently alter the `100%` utilization fallback to `pd.NA` propagation and did **not** toggle `allow_unverified_callbacks=True`. Resolution awaits scientific decision `SDR-IRON-01` (`IRON_Scientific_Decisions.md`) / `CIR-IRON-004`.

### Environment & Toolchain Versions
- **OS:** `Windows-11-10.0.26200-SP0`
- **Python:** `3.13.1` (`D:\TaqaMind\.venv\Scripts\python.exe`)
- **Packages:** `numpy 2.5.5`, `pandas 2.3.3`, `pydantic 2.14.4`, `scikit-learn 1.9.1`, `xgboost 3.4.1`, `scipy 1.18.1`, `joblib 1.6.0`, `PyYAML 6.0.4`, `pytest 9.2.0`, `ruff 0.17.6`.
- **Ownership Verification:** `git status --short` confirms **zero edits** under `src/taqamind/core/**`, `textile`, `food_beverage`, or `pyproject.toml`.

---

## 2. Finding Closure Matrix (`IR-R01` through `IR-R12`)

| Item | Original Behavior | Pre-Fix Reproducer | Implemented Correction | Post-Fix Evidence | Status |
|---|---|---|---|---|---|
| **`IR-R01`** Safe declarative feature migration (11 V1 features) | All 11 V1 derived features used Python `compute` callbacks (`eaf_meltshop.py:688`, `rebar_hot_rolling.py:499`, `scrap_yard_reception.py:385`); `is_multi_slit_flag` and `entry_hour_of_day` emitted `float64` despite `DataType.INTEGER`. | `IRON_PreFix_Regression.log`: 20/30 tests failed on WP05 with `UNVERIFIED_CALLBACK_BLOCKED`. | Built exact WP05 declarative `RowLocalExpr` specs (`BinaryExpr`, `UnitScaleExpr`, `WhereExpr`, `DatetimePartExpr`) activated explicitly via `_core_compat.core_requires_declarative_transforms()`; fixed `Int64` dtypes on both baselines; kept deprecated `engineer_*_features` exported with `DEPRECATED` docstrings. | `IRON_WP05_Compatibility.log`: 32/32 V1 + regression tests PASSED with `allow_unverified_callbacks=False`; `test_ir_r01_*` verified independent hand calculations. | **Closed (V1)** |
| **`IR-R02`** Optional feature dependencies | Omitting optional contract columns (`planned_lime_flux_kg`, `planned_oxygen_nm3`, `expected_scrap_contaminant_pct`) triggered `MISSING_DERIVED_DEPENDENCIES` on Core FE. | Live probe (`task-827`): 3 blocking `MISSING_DERIVED_DEPENDENCIES` errors. | Preserved optional column semantics (no mandatory conversion, no fabricated measurements). Added `test_ir_r02_optional_dependencies_and_training_prediction_parity` covering all 7 required cases (null cells pass in train/predict; missing required dep blocks; absent optional column reproduces `CIR-IRON-001`; no required V1 derived feature depends on optional input). | `test_ir_r02_*` PASSED on both `develop` and `WP05`; absent-column blockage formally tracked in `CIR-IRON-001`. | **Verified / Deferred to `CIR-IRON-001`** |
| **`IR-R03`** Scientific formula & unit preservation | Target semantics & sanity rules (115% EAF, 100% Rebar) lacked formal boundary documentation. | Checkpoint A metallurgical audit. | Preserved all V1 target definitions and `ConfirmationStatus.UNCONFIRMED` defaults untouched; documented full EAF, Rebar, and Scrap Yard mass-balance boundaries and limitations in `IRON_Scientific_Decisions.md`. | `test_domain_registration_and_default_unconfirmed_targets` PASSED; `IRON_Scientific_Decisions.md` Section 4. | **Closed** |
| **`IR-R04`** Energy feature migration scope | `theoretical_nameplate_energy_kwh` applies silent `planned_utilization_pct.fillna(100.0)`; WP05 `RowLocalExpr` has no `CoalesceExpr`. | `IRON_PreFix_Regression.log`: `UNVERIFIED_CALLBACK_BLOCKED`. | Strictly preserved existing `100%` utilization fallback (`energy_formulas.py` & `energy_contracts.py` untouched). Authored `SDR-IRON-01` in `IRON_Scientific_Decisions.md` analyzing Alternatives A, B, C, and D across all 7 criteria without enabling any alternative by default. | `test_ir_r04_energy_v2_utilization_fallback_preserved` PASSED on both baselines; 7 V2 runtime tests honestly remain blocked on WP05 pending `SDR-IRON-01` / `CIR-IRON-004`. | **Preserved / Pending `SDR-IRON-01`** |
| **`IR-R05`** UTC timestamp semantics | `entry_hour_of_day` used `float64`; `engineer_scrap_yard_features` omitted `utc=True` and silently coerced invalid timestamps. | Checkpoint A hand-calculation check showed `float64` & silent `NaN` coercion on `"not-a-timestamp"`. | Preserved UTC extraction on both baselines; aligned to nullable `Int64`; enforced strict invalid-timestamp rejection (`ValueError` on `develop`, `BLOCKED` on WP05); documented separate versioned `Africa/Cairo` proposal (`SDR-IRON-02`). | `test_ir_r05_scrap_yard_utc_timestamp_semantics` PASSED on both `develop` and `WP05` (UTC, `+02:00`, `-05:00`, naive, invalid, `Int64`). | **Closed** |
| **`IR-R06`** Strict unit conversion hardening | `common/units.py:convert_series_unit` used `pd.to_numeric(..., errors="coerce")`, silently converting booleans, non-numeric strings, `+/-inf`, and `1e308 * 1000` overflow. | Pre-fix reproducer: `['1000','bad_text',None] -> [1e6, nan, nan]`, `[True,False] -> [1000,0]`, `[inf,-inf] -> [inf,-inf]`, `[1e308] -> [inf]`. | Hardened `convert_series_unit` (`common/units.py:118-171`) to explicitly reject Python/NumPy bools, mixed object bools, non-numeric strings, `+/-inf`, and overflow while preserving numeric strings, missing values, index, and immutability; wired `UnitConversionError` catch in `IronUnitAwareColumnMapper.apply_mapping` returning `BLOCKED` (`INVALID_UNIT_CONVERSION`). | `test_ir_r06_strict_unit_conversion_*` & `test_ir_r06_unit_mapper_blocks_malformed_numeric_csv_during_conversion` PASSED on both baselines; `CIR-IRON-002` retained. | **Closed** |
| **`IR-R07`** Model parameter compatibility | `training_service.py:184-300` passed 5 parameters ignored by BOTH `develop` and `WP05` (`denominator_column`, `min_samples_leaf` x2, `subsample`, `max_depth`/`learning_rate` on Hurdle) that WP06 strict validation will reject. | Direct audit of `core/automl/trainer.py` on both `5455cc8` (`lines 212-269`) and `27cce63` (`lines 387-444`). | Removed the 5 unused parameters and explicitly set `HurdleRegression(max_iter=200)`. Confirmed zero effective estimator behavior change on `develop` and full WP05/WP06 allowlist compliance. | `test_ir_r07_candidate_parameters_strictly_supported` PASSED on both baselines. | **Closed** |
| **`IR-R08`** Canonical training identity & provenance | V1 used local `calculate_contract_sha256` & `calculate_implementation_sha256`; V2 used raw `model_dump_json()` & `b"core-automl-v1"`. | Layer-1 WP05 probe: 8 V1 tests failed `implementation_sha256` mismatch; 6 V2 tests failed `contract_sha256` mismatch. | Added `_core_compat.calculate_authoritative_contract_sha256` and `resolve_trainer_implementation_sha256` (no silent fallback when Core trainer declares `implementation_sha256`, no double-hashing); wired across V1 `training_service.py`, `prediction_service.py`, and V2 `energy_pipeline.py`. | `test_ir_r08_authoritative_provenance_no_silent_fallback` & all V1 training/retraining/reuse tests PASSED on both `develop` and `WP05`. | **Closed** |
| **`IR-R09`** REM-02 prediction observation separation | V1 `prediction_service.py:367` and V2 `energy_pipeline.py:295` wrote `PREDICTION` rows into historical `memberships/`. | Layer-2 WP05 probe: `DataAccessDeniedError: HISTORICAL_REVISION_CANNOT_BE_PREDICTION`. | On WP05+ (`core_uses_rem02_prediction_observations`), V1 training uses Core v3 `RecordMembershipBuilder.build_and_register`, and V1/V2 prediction never writes historical `memberships/`; V1 reads verified `PredictionObservationBatch` (`known_historical` / `new_observation_candidate`). Added `CandidatePreprocessor.fit` & `_fit_validated` spies. | `test_mandatory_train_once_predict_many_zero_retraining`, `test_end_to_end_rebar_rolling_and_cli_workflow`, and `test_ir_r09_and_r10_*` PASSED on WP05 with filesystem check confirming 0 new `memberships/*.json` and >=1 `prediction_observations/*.json`. | **Closed** |
| **`IR-R10`** Protected evaluation boundary | `IronTrainingService.run_training` (`RETRAINING` mode) called `_compare_active_vs_challenger_on_test`, slicing `eng_df.iloc[test_rows]` directly outside `ProtectedTestDataProvider` and unpickling bundles manually. | Pre-fix reproducer (`task-882`): `retrain()` invoked `_compare_active_vs_challenger_on_test` with raw `eng_df` and returned `promotion_comparison=True`. | Removed automatic direct-test slicing from `run_training` (`promotion_comparison = None`); hardened `_compare_active_vs_challenger_on_test` to raise `DataAccessDeniedError("DIRECT_PROTECTED_TEST_ACCESS_BLOCKED")`; submitted `CIR-IRON-005` for WP07/WP08 Core authorized paired evaluation. | `test_ir_r09_and_r10_*` PASSED on both baselines (proving 0 calls during `retrain()` and explicit `DataAccessDeniedError` on direct call). | **Closed (Domain) / Deferred to `CIR-IRON-005` (WP07/WP08)** |
| **`IR-R11`** Safe CSV & resource boundaries | 5 raw `Path.read_bytes()` sites without pre-read size bounds; 3 raw `pd.read_csv()` sites in `unit_mapper.py` and `lineage_service.py`. | Call-site scan (`pipeline.py:167,244`, `training_service.py:448`, `prediction_service.py:191`, `energy_pipeline.py:160`, `unit_mapper.py:405,530`, `lineage_service.py:55`). | Added `read_bounded_csv_bytes` (pre-read `stat().st_size` + chunked byte cap) across all 5 upload sites; replaced all 3 `pd.read_csv` artifact reads with `_core_compat.read_verified_artifact_dataframe` (`read_verified_csv` + `CsvResourcePolicy` on WP05; bounded `SafeCsvReader` on `develop`). | `test_ir_r11_bounded_csv_read_rejects_oversized_before_reading` & full suites PASSED on both baselines. | **Closed** |
| **`CIR-IRON-003`** Windows long-path registry failure | `atomic_write_text` (`core/registry/_json_store.py:74`) fails with `WinError 3` at 269 chars for `scrap_yard_delivery_contaminant/.pending_usage_<uuid>.json`. | Dedicated reproducer on `Windows-11-10.0.26200-SP0`: exact path len `269`, `FileNotFoundError [WinError 3]`. | Zero Core modifications; preserved reproducer in `IRON_Core_Integration_Requests.md`; used documented short `TMP`/`TEMP` & `--basetemp` strictly as test-env workaround (explicitly not a production fix). | Documented in `CIR-IRON-003` and all test log headers. | **Blocked on Core (`CIR-IRON-003`)** |
| **`IR-R12`** Stage-level performance & lineage efficiency | Checkpoint A lacked stage-level breakdown & Process RSS vs `tracemalloc` separation. | Matched synthetic workloads (`n_train=120`, `n_pred=30`). | Executed non-invasive stage-level instrumentation across all 3 processes on both `develop` and `WP05`, capturing per-stage wall-clock ms, `os.fsync`/`os.replace` counts & durations, `tracemalloc` peak MB, and Windows OS Process RSS MB separately. | `IRON_Runtime_Benchmark.csv` generated with 6 complete matched rows (Section 5 below). | **Closed** |

---

## 3. Dual-Baseline Compatibility Matrix (Section 5 Compliance)

All baseline mediation is centralized in `src/taqamind/domains/iron_manufacturing/_core_compat.py` with **zero broad `try/except ImportError` fallbacks** and **zero silent security downgrades**.

| Capability | Detection Mechanism (`_core_compat.py`) | Code Path Executed on `develop` (`5455cc8`) | Code Path Executed on `WP05` (`27cce63`) | Anti-Downgrade Guarantee |
|---|---|---|---|---|
| **V1 Derived Features (11)** | `"allow_unverified_callbacks" in inspect.signature(DeterministicFeatureEngineer.__init__).parameters` | Deterministic `compute` specs with `Int64` & strict UTC validation | Declarative `RowLocalExpr` (`BinaryExpr`, `UnitScaleExpr`, `WhereExpr`, `DatetimePartExpr`) | Direct import without catching `ImportError` when `allow_unverified_callbacks` is present; `allow_unverified_callbacks` is NEVER set to `True`. |
| **Contract Fingerprint** | `hasattr(training_registry_iface, "calculate_contract_fingerprint")` | Local `calculate_contract_sha256(contract)` (unified across V1 & V2) | Core `calculate_contract_fingerprint(contract)` | Validates 64-char digest; never falls back if Core function exists. |
| **Trainer Implementation Fingerprint** | `isinstance(getattr(type(trainer), "implementation_sha256", None), property)` or instance attr | Explicit legacy `calculate_implementation_sha256()` (V1) / `b"core-automl-v1"` (V2) | Authoritative `trainer.implementation_sha256` directly | Raises `ValueError` if Core trainer exposes invalid digest; zero silent fallback or double-hashing. |
| **Training & Prediction Lineage** | `register_prediction_observations` (with `verified_registration`) + `get_prediction_observations` on `lineage_registry` | `register_dataset_lineage` (required by `develop` `CorePredictionEngine.get_membership`) | Training: Core v3 `RecordMembershipBuilder.build_and_register`; Prediction: REM-02 `CorePredictionEngine` -> `PredictionObservationBatch` (`known_historical` / `new_observation_candidate`) | Prediction NEVER calls `register_dataset_lineage` or `build_and_register` when REM-02 is active. |
| **Verified CSV Artifact Reads** | `find_spec("taqamind.core.ingestion.artifact_csv")` + `resource_policy` | Pre-open `size_bytes <= max_bytes` + bounded stream read + Core `SafeCsvReader` | Core `resolve_internal_csv_policy` + `read_verified_csv` + `SafeCsvReader(resource_policy=policy)` | Direct `importlib.import_module` when present (zero silent downgrade). |

---

## 4. Protected Evaluation Exposure Findings (`IR-R10`)

1. **Pre-Fix Confirmed Security Defect:** In `services/training_service.py:818-833` (`origin/develop` `5455cc8`), whenever `IronTrainingService.run_training(..., mode=TrainingMode.RETRAINING)` produced a `VALIDATED` challenger, it automatically called `_compare_active_vs_challenger_on_test(...)`, which:
   - Sliced protected test rows directly from in-memory `eng_df.iloc[test_rows]`, **bypassing `LocalProtectedTestDataProvider`**;
   - Re-exposed single-use protected test labels a second time outside `CoreFinalModelEvaluator`;
   - Manually unpickled model bundles and invoked `bundle["preprocessor"].transform(test_df)` directly instead of Core `bundle_prediction()`.
   - Reproduced live pre-fix (`task-882`: `retrain()` invoked `_compare_active_vs_challenger_on_test` with raw `eng_df` and returned `promotion_comparison != None`).
2. **Checkpoint B Remediation:**
   - Removed automatic invocation from `run_training` (`promotion_comparison = None`).
   - Replaced `_compare_active_vs_challenger_on_test` body with an explicit `DataAccessDeniedError("DIRECT_PROTECTED_TEST_ACCESS_BLOCKED")`.
   - Added regression proof in `test_sector_readiness_regressions.py::test_ir_r09_and_r10_retrain_blocks_direct_test_access_and_prediction_preserves_memberships`.
3. **Remaining Core Dependency (`CIR-IRON-005`):** Automated active-vs-challenger `PromotionComparison` generation on protected test data requires Shared Core **WP07/WP08** authorized single-exposure paired evaluation. Iron did not independently implement WP07/WP08 lifecycle evaluation.

---

## 5. Stage-Level Performance Benchmark Results (`IR-R12` — `IRON_Runtime_Benchmark.csv`)

> **Disclaimer:** Measured on deterministic synthetic fixtures (`n_train=120`, `n_pred=30`, `seed=42`/`99`) using `scratch/run_ir_r12_benchmark.py`. Synthetic timings and model selections do NOT represent real Egyptian factory predictive accuracy.

### 5.1 Matched Training (`n=120`) & Prediction (`n=30`) Stage Breakdown

| Baseline | Process | Train E2E (ms) | Ingest+Map+Val+Clean+FE (ms) | Train Lineage (ms) | Train Lineage Share (%) | Train AutoML (ms) | Train `fsync` (cnt / ms) | Pred E2E (ms) | Pred Lineage (ms) | Pred Engine (ms) | Pred `fsync` / `replace` (cnt) | `tracemalloc` Peak Train / Pred (MB) | OS Process RSS Before / After Train / After Pred (MB) | Active Bundle (B) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `develop_5455cc8` | `eaf_meltshop` | 38,719.51 | 402.07 | 35,012.07 | **90.4%** | 1,727.73 | 0 / 0.0* | 10,278.55 | 9,858.53 | 63.08 | 0* / 71 | 50.35 / 50.31 | 163.02 / 285.20 / 285.23 | 2,518 |
| `develop_5455cc8` | `rebar_hot_rolling` | 48,943.89 | 297.04 | 45,729.78 | **93.4%** | 1,306.02 | 0 / 0.0* | 10,820.45 | 10,428.00 | 51.33 | 0* / 71 | 50.29 / 50.34 | 285.24 / 287.58 / 287.59 | 1,975 |
| `develop_5455cc8` | `scrap_yard_reception` | 48,770.43 | 231.35 | 44,761.51 | **91.8%** | 1,639.59 | 0 / 0.0* | 17,401.00 | 17,042.47 | 45.81 | 0* / 71 | 50.38 / 50.32 | 287.59 / 288.11 / 245.45 | 134,226 |
| `wp05_27cce63` | `eaf_meltshop` | **30,208.80** | 751.42 | **9,439.63** | 31.2% | 14,218.24 | 398 / 15,151.68 | **2,934.01** | **0.00** | 2,275.43 | 11 / 11 | **4.23 / 2.31** | 166.11 / 288.04 / 288.96 | 11,518 |
| `wp05_27cce63` | `rebar_hot_rolling` | **21,446.42** | 452.97 | **9,285.15** | 43.3% | 7,895.64 | 398 / 15,164.26 | **1,540.90** | **0.00** | 1,021.54 | 11 / 11 | **2.68 / 2.15** | 289.50 / 291.01 / 291.33 | 7,786 |
| `wp05_27cce63` | `scrap_yard_reception` | **21,368.39** | 370.36 | **9,281.81** | 43.4% | 8,105.37 | 399 / 15,070.83 | **1,595.73** | **0.00** | 1,093.53 | 11 / 11 | **2.51 / 2.08** | 291.33 / 291.69 / 291.70 | 137,418 |

> *\*Notes on Measured Evidence:*
> 1. On `develop_5455cc8`, Core `_json_store.py` did not call `os.fsync`, so `train_fsync_count = 0`; the **90.4%–93.4%** training lineage latency and **95.9%–97.9%** prediction lineage latency came directly from per-row JSON/SQLite registration inside `services/lineage_service.py` (390 atomic replaces in training, 71 in prediction).
> 2. On `wp05_27cce63`, using Core v3 batch `RecordMembershipBuilder` (training) and REM-02 `PredictionObservationBatch` (prediction) reduced **training lineage time by ~3.7–4.9×** (`35–45.7s -> 9.3–9.4s`) and **end-to-end prediction latency by 3.5×–10.9×** (`10.3–17.4s -> 1.54–2.93s`, reducing atomic replaces from `71` to `11`) **while preserving all 398/11 authoritative `os.fsync` durability guarantees**!
> 3. **Traced Python Allocation (`tracemalloc`) vs OS Process RSS:** On `develop_5455cc8`, `tracemalloc` peak is `~50.3 MB` because `read_verified_artifact_dataframe`'s `develop` fallback called `stream.read(MAX_UPLOAD_SIZE_BYTES + 1)` which pre-allocates a 50 MB Python read buffer; on `wp05_27cce63`, Core's chunked `read_verified_csv` keeps `tracemalloc` peak at **`2.08–4.23 MB`**. OS Process RSS (including NumPy/Pandas/scikit-learn/XGBoost shared libraries) sits at `~163–292 MB` across both baselines.
> 4. **Warnings Transparency:** On `develop_5455cc8`, `ElasticNet` (`rebar_hot_rolling`) and `HurdleRegressorEstimator` `LogisticRegression` (`scrap_yard_reception`) emitted 2 `ConvergenceWarning`s (unscaled `TabularPreprocessor`); on `wp05_27cce63`, WP05 `CandidatePreprocessor` produced **0 warnings** on these synthetic fixtures (which does NOT guarantee convergence on arbitrary real industrial datasets).

---

## 6. Changed & Added Files Inventory

### Modified Source Files (11)
- `src/taqamind/domains/iron_manufacturing/common/units.py` (`IR-R06` strict numerical conversion hardening)
- `src/taqamind/domains/iron_manufacturing/common/normalization.py` (`IR-R11` pre-read `read_bounded_csv_bytes`)
- `src/taqamind/domains/iron_manufacturing/processes/eaf_meltshop.py` (`IR-R01` WP05 declarative specs + deprecated helper notice)
- `src/taqamind/domains/iron_manufacturing/processes/rebar_hot_rolling.py` (`IR-R01` WP05 declarative specs + `Int64` flag alignment)
- `src/taqamind/domains/iron_manufacturing/processes/scrap_yard_reception.py` (`IR-R01`/`IR-R05` WP05 declarative specs + UTC `Int64` + strict invalid-timestamp rejection)
- `src/taqamind/domains/iron_manufacturing/adapters/unit_mapper.py` (`IR-R06`/`IR-R11` `read_verified_artifact_dataframe` + `UnitConversionError` blocking)
- `src/taqamind/domains/iron_manufacturing/services/lineage_service.py` (`IR-R11` `SafeCsvReader` verified artifact read + string boolean normalization)
- `src/taqamind/domains/iron_manufacturing/services/training_service.py` (`IR-R07` parameter cleanup, `IR-R08` canonical provenance, `IR-R09` Core v3 `RecordMembershipBuilder`, `IR-R10` direct protected-test access permanently blocked, `IR-R11` bounded CSV reads)
- `src/taqamind/domains/iron_manufacturing/services/prediction_service.py` (`IR-R08` canonical contract hash, `IR-R09` REM-02 prediction observation separation, `IR-R11` bounded CSV reads)
- `src/taqamind/domains/iron_manufacturing/pipeline.py` (`IR-R09` pass `membership_builder`, `IR-R11` bounded CSV reads)
- `src/taqamind/domains/iron_manufacturing/energy_pipeline.py` (`IR-R08` canonical contract/impl provenance, `IR-R09` REM-02 prediction separation, `IR-R11` bounded CSV reads; `energy_contracts.py` & `energy_formulas.py` untouched per `IR-R04`)

### Newly Created Source & Test Files (2)
- `src/taqamind/domains/iron_manufacturing/_core_compat.py` (explicit, anti-downgrade dual-baseline Core capability mediation)
- `tests/domains/iron_manufacturing/test_sector_readiness_regressions.py` (**12 new regression tests** covering `IR-R01`–`IR-R11`)

### Modified Existing Test Files (2)
- `tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py` (added `CandidatePreprocessor.fit` & `_fit_validated` zero-retraining spies)
- `tests/domains/iron_manufacturing/test_energy_v2_pipeline.py` (added `CandidatePreprocessor.fit` & `_fit_validated` zero-retraining spies)
- **Removed Tests:** `0`

### Checkpoint B Deliverables (`docs/domains/iron_manufacturing/`) (8)
1. `IRON_Checkpoint_B_Implementation.md` (this report)
2. `IRON_PreFix_Regression.log`
3. `IRON_Develop_Regression.log`
4. `IRON_WP05_Compatibility.log`
5. `IRON_Runtime_Benchmark.csv`
6. `IRON_Scientific_Decisions.md`
7. `IRON_Core_Integration_Requests.md`
8. `IRON_Review.patch`

---

## 7. Remaining Core Dependencies & Residual Risks

1. **Remaining Shared Core Dependencies (Full Details in `IRON_Core_Integration_Requests.md`):**
   - `CIR-IRON-001` (High): Optional derived dependencies absent from partial-schema factory CSVs (`MISSING_DERIVED_DEPENDENCIES`).
   - `CIR-IRON-002` (Medium): Industrial unit aliases/dimensions in Core `UnitConverter` (`hr`, `tonnes`, `%`/`ratio`, `Nm3`, `m/s`).
   - `CIR-IRON-003` (High on Windows): Windows `MAX_PATH` (>260 char) `WinError 3` in `core/registry/_json_store.py:74`.
   - `CIR-IRON-004` (Low / Advisory): `CoalesceExpr` / IANA timezone in `RowLocalExpr` (gated on `SDR-IRON-01` & `SDR-IRON-02`).
   - `CIR-IRON-005` (High): WP07/WP08 authorized active-vs-challenger paired protected-test promotion comparison.
2. **Residual Risks (Adversarial Self-Review):**
   - **Real Egyptian Factory Data Unverified (`ASM-IRON-01`..`ASM-IRON-10`):** All targets remain `UNCONFIRMED`; synthetic verification does not establish real plant accuracy or noise bounds.
   - **Energy V2 WP05 Compatibility:** 7 Energy V2 runtime tests remain blocked on WP05 by `theoretical_nameplate_energy_kwh` pending formal `SDR-IRON-01` approval.
   - **Develop 50 MB Read Buffer Allocation:** `_core_compat.read_verified_artifact_dataframe` on `develop` calls `stream.read(max_bytes + 1)` causing `~50 MB` temporary `tracemalloc` peak on `develop` (not on WP05, where Core `read_verified_csv` peaks at `2–4 MB`); trivial chunk-loop follow-up if `develop` stays unmerged for long.
   - **WP10 Full Integration Gate:** Full removal of `_core_compat.py` legacy `develop` branches and retirement of `services/lineage_service.py` will occur cleanly once WP06–WP09 merge into `develop` at the coordinated WP10 gate.
