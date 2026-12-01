# TaqaMind — Iron Manufacturing Checkpoint C Independent Review Remediation Closure Report

**Document ID:** `IRON_Checkpoint_C_Closure`
**Sector / Domain:** `iron_manufacturing`
**Worktree:** `D:\tm_wt_iron_wp10`
**Branch:** `feature/iron_manufacturing/sector-readiness-wp10`
**Approved Parent:** `origin/develop` @ `5455cc8fd8114aaea7057f63ea1bfc708d91667a`
**Published Core Compatibility Baseline:** `origin/feature/core/wp05-model-specific-preprocessing` @ `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
**Git State:** Uncommitted working tree (`0` commits, `0` pushes, `0` Shared Core / Textile / Food & Beverage / `pyproject.toml` edits)
**Date:** 2026-11-30

---

## 1. Executive Summary & Verification Ledger

All six targeted remediation findings (`IR-C01` through `IR-C06`), benchmark extensions (`1k`/`10k`/`100k` preprocessing scaling + post-`IR-C06` small-artifact read re-measurement), and audit package deliverables from Checkpoint C have been implemented and independently verified.

| Verification Check | Baseline | Result | Log / Artifact |
|---|---|---|---|
| **Pre-Fix C Probes & Baseline** | `develop` (`5455cc8`) | Reproduced `IR-C02` partial fallback (`False`), `IR-C05` coercions/crashes (`complex128`, `datetime64`, `timedelta64`, `10**400`, underflow, duplicate index `IndexError`), and `IR-C06` `50.011 MB` traced allocation | `docs/domains/iron_manufacturing/IRON_C_PreFix.log` |
| **Focused C Regression Suite** | `develop` (`5455cc8`) | **`28 passed, 2 warnings`** in `291.31s` (`Exit Code: 0`) | `docs/domains/iron_manufacturing/IRON_C_Focused.log` |
| **Full Iron Suite (`develop`)** | `develop` (`5455cc8`) | **`47 passed, 0 failed, 0 skipped, 3 warnings`** in `632.43s` (`Exit Code: 0`) | `docs/domains/iron_manufacturing/IRON_C_Develop_Regression.log` |
| **Isolated WP05 Overlay Suite** | `WP05` (`27cce63`) | **`39 passed, 1 skipped, 7 failed`** in `265.36s` — **100% of V1 Waste, Checkpoint B/C regressions, and Energy V2 contract tests passed**; the 7 failures are strictly the preserved Energy V2 `UNVERIFIED_CALLBACK_BLOCKED` (`IR-R04` / `CIR-IRON-002` / `CIR-IRON-004`) runtime tests | `docs/domains/iron_manufacturing/IRON_C_WP05_Compatibility.log` |
| **4 Named V1 Workflow Tests (WP05)** | `WP05` (`27cce63`) | **`4 passed, 0 failed`** in `121.16s` (`Exit Code: 0`) | `docs/domains/iron_manufacturing/IRON_C_WP05_Compatibility.log` |
| **Ruff Lint & Format** | `develop` (`5455cc8`) | **`0` lint errors**, **`0` format diffs** across all modified/created Iron Python files | `docs/domains/iron_manufacturing/IRON_C_Develop_Regression.log` |
| **Patch Cleanliness** | `5455cc8` | `git diff --check` exit code `0`; zero Core/other-domain changes | `docs/domains/iron_manufacturing/IRON_Final.patch` |

---

## 2. Finding-by-Finding Closure (`IR-C01` – `IR-C06`)

### 2.1 `IR-C01` — Manual & Automatic Replacement Promotion Authority

- **Source Locations:**
  - `src/taqamind/domains/iron_manufacturing/services/training_service.py` (`IronTrainingService.promote_model`)
  - `src/taqamind/domains/iron_manufacturing/pipeline.py` (`IronManufacturingPipeline.promote_model`)
  - `src/taqamind/domains/iron_manufacturing/energy_pipeline.py` (`IronEnergyPipelineService.train_and_evaluate`, `promote_model`, `rollback_model`)
  - `src/taqamind/domains/iron_manufacturing/cli.py` (`_run_energy_cli` rollback parity)
- **Reachability:**
  - Reachable via `IronManufacturingPipeline.promote_model(...)`, `IronTrainingService.promote_model(...)`, and previously automatically reachable on Energy V2 retraining whenever `auto_activate=True` and `current_active is not None`.
- **Pre-Fix Behavior:**
  - Waste V1 `IronTrainingService.promote_model` forwarded any structurally valid caller-created `PromotionComparison` (e.g., `active_mae=1.0, challenger_mae=0.5`) straight into `ModelRegistry.transition(action=PROMOTION)` without verified evaluation provenance.
  - Energy V2 `IronEnergyPipelineService.train_and_evaluate` constructed an inline `PromotionComparison` comparing the new challenger's `evaluation.selected_mae` against its *own* dataset baseline (`evaluation.baseline_mae`) while attributing `active_model_version_id=current_active.version.model_version_id`.
- **Implemented Correction:**
  - `IronTrainingService.promote_model` now validates missing (`None`), type-invalid, out-of-scope, mismatched version, failing metric, and `target.status != VALIDATED` inputs via `ModelTransitionRequest` + `validate_model_transition`, and unconditionally blocks caller-supplied replacement promotion with `DataAccessDeniedError("PROMOTION_AUTHORITY_UNAVAILABLE: ...")` until WP07/WP08 delivers authorized Core active-vs-challenger evaluation provenance (`CIR-IRON-005`).
  - `IronEnergyPipelineService.train_and_evaluate` preserves valid `FIRST_ACTIVATION` (`current_active is None`), removes the synthetic `PromotionComparison` replacement path so `current_active` stays `ACTIVE` and retrained challengers stay `ModelStatus.VALIDATED` (`activated=False`), and adds `promote_model` (blocked under the same `CIR-IRON-005` authority gate) and `rollback_model`.
  - Valid `FIRST_ACTIVATION` and legitimate `ROLLBACK` transitions remain completely operational.
- **Actual Test Evidence:**
  - `test_ir_c01_manual_promotion_blocks_unverified_and_mismatched_comparisons` (`PASSED` on both `develop` and `WP05`).
  - `test_explicit_retraining_reuse_preservation_promotion_and_rollback` (`PASSED` on both `develop` and `WP05`).
  - `test_v2_energy_retraining_promotion_and_version_history` (`PASSED` on `develop`).
- **Remaining Limitations:**
  - Replacement promotion remains blocked across Waste V1 and Energy V2 until Shared Core WP07/WP08 supplies verified active-vs-challenger evaluation provenance (`CIR-IRON-005`). Legitimate rollback test setup uses a test-fixture `model_registry.transition` step solely to place `v1` in `ARCHIVED` before exercising `pipeline.rollback_model`.

### 2.2 `IR-C02` — Explicit Compatibility Contract & Anti-Downgrade Boundaries

- **Source Location:**
  - `src/taqamind/domains/iron_manufacturing/_core_compat.py` (`CoreBaselineProfile`, `CoreCapabilityContract`, `CoreCapabilityError`, `resolve_core_capability_contract`, `validate_sha256_digest`, `calculate_authoritative_contract_sha256`, `resolve_trainer_implementation_sha256`, `core_uses_rem02_prediction_observations`, `core_supports_verified_csv_policy`, `core_requires_declarative_transforms`)
- **Reachability:**
  - Imported by `services/training_service.py`, `services/prediction_service.py`, `services/lineage_service.py`, `adapters/unit_mapper.py`, `energy_pipeline.py`, and all three V1 process modules.
- **Pre-Fix Behavior:**
  - Each capability helper probed its own single Core attribute independently (e.g., `core_uses_rem02_prediction_observations` returned `False` if either REM-02 method or its parameter was missing; `resolve_trainer_implementation_sha256` did not check overall Core profile consistency; SHA-256 checks checked only `len(digest) != 64`). In `IRON_C_PreFix.log`, `_BrokenRem02Registry` returned `False` instead of failing.
- **Implemented Correction:**
  - Added atomic `resolve_core_capability_contract(...)` requiring all five baseline indicators (`allow_unverified_callbacks`, `calculate_contract_fingerprint`, `ControlledAutoMLTrainer.implementation_sha256`, complete REM-02 `register_prediction_observations(verified_registration=...)` + `get_prediction_observations(dataset_revision_id=...)`, and paired `artifact_csv` + `resource_policy`) to agree unanimously as either `CoreBaselineProfile.HISTORICAL_DEVELOP` or `CoreBaselineProfile.CURRENT_WP05_PLUS`. Any mixed, partial, or malformed Core surface raises `CoreCapabilityError` with zero silent downgrade.
  - Replaced length-only digest checks with `validate_sha256_digest` backed by Core's `SHA256Digest` Pydantic `TypeAdapter` (`^[a-f0-9]{64}$`).
  - Removed any suppression around `calculate_contract_fingerprint(contract)` so internal Core errors propagate unchanged.
  - Explicitly documented that runtime capability contract checks are separate from Git commit provenance checks (`git rev-parse HEAD`).
- **Actual Test Evidence:**
  - `test_ir_c02_capability_contract_rejects_partial_and_malformed_core` (`PASSED` on both `develop` and `WP05`).
  - `test_ir_r08_authoritative_provenance_no_silent_fallback` (`PASSED` on both `develop` and `WP05`).
- **Remaining Limitations:**
  - Capability contract mediation remains temporary dual-baseline compatibility scaffolding until Iron targets exclusively post-WP05/WP10 Shared Core.

### 2.3 `IR-C03` — Authoritative REM-02 Registry-State & Immutability Verification

- **Source Locations:**
  - `tests/domains/iron_manufacturing/test_sector_readiness_regressions.py` (`test_ir_r09_and_r10_retrain_blocks_direct_test_access_and_prediction_preserves_memberships`, `test_ir_c03_energy_v2_prediction_registry_state_and_zero_retraining`)
- **Reachability:**
  - Exercises `IronManufacturingPipeline.predict` (V1 Waste) on both baselines and `IronEnergyPipelineService.predict` (V2 Energy) on `develop` (`5455cc8`).
- **Pre-Fix Behavior:**
  - Assertions checked only file counts (`len(memberships_after) == len(memberships_before)`, `len(obs_after) >= 1`) and did not verify historical content hashes, `identities/*.json`/`versions/*.json` immutability, actual `PredictionObservationBatch` revision bindings, repeated prediction ordering/value determinism, or Energy V2 reachable prediction behavior.
- **Implemented Correction:**
  - Replaced count-only checks with SHA-256 content snapshots across `lineage_registry` (`memberships/*.json`, `identities/*.json`, `versions/*.json`) and `usage_registry/*.json`, direct `lineage_registry.get_membership(...)` equality checks, and direct `lineage_registry.get_prediction_observations(...)` verification bound to each prediction run's `ENGINEERED` `dataset_revision_id` (verified via `dataset_registry.get(...)` and `metadata.transformation.execution_id`).
  - Verified repeated predictions preserve row order (`business_key`, `row_position`), predicted outputs, `known_historical`/`new_observation_candidate` classification, `known_record_id`, and `prediction_input_sha256` across runs while preserving `FACTORY_B_ID` isolation and asserting zero calls across all fit/train spies including `CandidatePreprocessor.fit` and `CandidatePreprocessor._fit_validated`.
  - Added `test_ir_c03_energy_v2_prediction_registry_state_and_zero_retraining` verifying Energy V2 prediction on `develop` (`5455cc8`) and cleanly skipping on WP05 where `IR-R04` blocks Energy V2 runtime.
- **Actual Test Evidence:**
  - Both `test_ir_r09_and_r10_retrain_blocks_direct_test_access_and_prediction_preserves_memberships` and `test_ir_c03_energy_v2_prediction_registry_state_and_zero_retraining` in `IRON_C_Develop_Regression.log` (`PASSED`) and `IRON_C_WP05_Compatibility.log` (`test_ir_r09_and_r10... PASSED`, Energy V2 runtime skipped with `IR-R04` reason).
- **Remaining Limitations:**
  - On pre-REM-02 `develop`, `IronEnergyPipelineService.predict` uses Core `membership_builder.build_and_register` and therefore tests unseen prediction batches (whereas WP05 REM-02 separates prediction observations natively once `IR-R04` is resolved).

### 2.4 `IR-C04` — Non-Executing Training Reuse Placeholder Removed

- **Source Location:**
  - `tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py` (`test_explicit_retraining_reuse_preservation_promotion_and_rollback`)
- **Reachability:**
  - Training reuse lookup in `IronTrainingService.run_training` -> `self._training_registry.find_reusable_result(key=reuse_key)`.
- **Pre-Fix Behavior:**
  - Test contained `reused = (... and None) if False else None; assert reused is None`, never calling `find_reusable_result`.
- **Implemented Correction:**
  - Reconstructed the full `TrainingReuseKey` using `calculate_authoritative_contract_sha256`, `calculate_split_fingerprint`, `calculate_training_configuration_fingerprint`, and `resolve_trainer_implementation_sha256` matching the active baseline (`develop` or `WP05`), verified exact fingerprint equality with `v3_out.reuse_key_fingerprint`, verified an actual `find_reusable_result(key=compatible_key)` hit returning matching `training_run_id` and `execution_id`, and verified misses across altered config/split/contract/implementation/mode keys.
  - Demonstrated that re-running `pipeline.retrain` on `v3`'s already-evaluated dataset blocks at Stage 9 leakage validation because protected test records were already exposed.
  - Added an end-to-end unexposed reuse scenario on `FACTORY_B_ID` (baseline-dominant skewed target so protected evaluation does not run on call 1, followed by call 2 hitting `status == "reused"`, `reused_training_run == True`, matching `training_run_id`, and `ControlledAutoMLTrainer.train` call count `== 0`).
- **Actual Test Evidence:**
  - `test_explicit_retraining_reuse_preservation_promotion_and_rollback` (`PASSED` on both `develop` and `WP05`).
- **Remaining Limitations:**
  - WP06/WP07/WP08 enhancements to training provenance/reuse are excluded as required (tested strictly against published `develop` and `WP05`).

### 2.5 `IR-C05` — Numerical Conversion Edge Cases

- **Source Locations:**
  - `src/taqamind/domains/iron_manufacturing/common/units.py` (`convert_series_unit`, `_validate_object_elements`)
  - `src/taqamind/domains/iron_manufacturing/adapters/unit_mapper.py` (`IronUnitAwareColumnMapper.apply_mapping`)
- **Reachability:**
  - Reachable directly via `convert_series_unit` and during CSV pipeline execution whenever `IronUnitAwareColumnMapper` converts a column whose declared `source_unit != canonical_unit`.
- **Pre-Fix Behavior (`IRON_C_PreFix.log`):**
  - `complex128` (`[1+2j, 3+0j]`) silently discarded imaginary components with a `ComplexWarning` (`-> [0.001, 0.003]`).
  - `datetime64` (`2026-01-01`) and `timedelta64` (`1 days`) were silently coerced by `pd.to_numeric` into epoch/duration nanoseconds scaled as physical quantities (`1767225600000000.0`, `86400000000.0`).
  - Python integer `10**400` raised uncaught `OverflowError`.
  - Material underflow (`1e-320` g -> metric_ton) silently became `0.0`.
  - Duplicate Series indexes raised `IndexError: indices are out-of-bounds` on `invalid_mask.loc[observed.index]` when rejecting bad values.
  - `IronUnitAwareColumnMapper` did not pre-reject non-numeric `DataType` features assigned unit conversions.
- **Implemented Correction:**
  - Explicitly rejected `bool`/`boolean`, `complex`/`complex128`, `datetime64`/`DatetimeTZDtype`/`timedelta64`/`PeriodDtype`/`IntervalDtype` dtypes, temporal Python scalars, nested containers, and unconvertible large Python integers (`10**400` caught via `OverflowError` -> `UnitConversionError`).
  - Switched all masking/bad-sample extraction to positional NumPy indexing + `.iloc` so duplicate DataFrame/Series indexes preserve exact row alignment cleanly and fail controlled when invalid.
  - Added material underflow detection (`non_missing_np & (values != 0.0) & (converted == 0.0)`) alongside finite/overflow checks.
  - Enforced numeric feature dtype check (`{DataType.INTEGER, DataType.FLOAT}`) in `IronUnitAwareColumnMapper.apply_mapping`.
  - Preserved Core `SafeCsvReader` missingness contract: genuine nulls (`None`, `np.nan`, `pd.NA`) and CSV empty cells (`""` parsed to `pd.NA` by `SafeCsvReader`) convert cleanly, whereas unapproved text tokens (`"NA"`, `"N/A"`, `"null"`, `""`) raise `UnitConversionError` / block at `column_mapping` with `INVALID_UNIT_CONVERSION`.
- **Actual Test Evidence:**
  - `test_ir_c05_numerical_edge_cases_and_unit_mapper_integration` and `test_ir_r06_strict_unit_conversion_rejects_booleans_strings_inf_and_overflow` (`PASSED` on both `develop` and `WP05`).
- **Remaining Limitations:**
  - `IronUnitAwareColumnMapper` and `common/units.py` remain necessary until Shared Core resolves `CIR-IRON-002` industrial unit aliases (`hr`, `%`, `ratio`, `tons`, `Nm3`, `m/s`).

### 2.6 `IR-C06` — Bounded Chunked Verified Artifact Reads

- **Source Location:**
  - `src/taqamind/domains/iron_manufacturing/_core_compat.py` (`_read_stream_bounded_chunks`, `read_verified_artifact_dataframe`)
- **Reachability:**
  - Used by `IronUnitAwareColumnMapper`, `IronSemanticValidator`, `lineage_service`, `training_service`, and `prediction_service` on both `develop` and `WP05`.
- **Pre-Fix Behavior (`IRON_C_PreFix.log`):**
  - On `develop` (`5455cc8`), `stream.read(max_bytes + 1)` passed `52,428,801` to CPython `BufferedReader.read`, causing **`50.011 MB` (`52,440,000` bytes)** of traced temporary allocation even for an 804-byte CSV.
  - On `WP05`, custom `max_bytes` tighter than `CsvResourcePolicy.max_bytes` was not forwarded into the policy passed to `read_verified_csv`.
- **Implemented Correction:**
  - Added `_read_stream_bounded_chunks(stream, max_bytes=..., chunk_size=65_536)` for the `develop` path, reading in 64 KiB bounded chunks while enforcing exact pre-read `size_bytes <= max_bytes`, exact in-stream `max_bytes` bounds, `storage.open_verified` integrity, and `SafeCsvReader` lexical parsing.
  - On `WP05+`, tightened both `SafeCsvReader(max_bytes=max_bytes).bounded_by(policy)` and `CsvResourcePolicy` when caller supplies a smaller `max_bytes`.
- **Actual Test Evidence:**
  - `test_ir_c06_bounded_chunked_verified_reads_and_memory_profile` (`PASSED` on both `develop` and `WP05`).
  - Benchmark `small_verified_csv_read_ir_c06` in `IRON_C_Runtime_Benchmark.csv`: traced peak heap dropped from **`50.011 MB`** (pre-fix) to **`1.0114 MB`** (`develop`, `5.086 ms`) and **`1.0137 MB`** (`WP05`, `5.311 ms`). E2E `develop` workload `traced_peak_mb` dropped from `~50.35 MB` to `2.157–3.277 MB`.
- **Remaining Limitations:**
  - Once Sector targets WP05+ Core exclusively, `_read_stream_bounded_chunks` can be retired in favor of Core `SafeCsvReader.read_stream` directly.

---

## 3. Energy V2, Optional Dependencies, and Windows Portability Status

- **Energy V2 (`IR-R04` / `SDR-IRON-01` / `CIR-IRON-004`):** Existing 100% `planned_utilization_pct` fallback semantics in `energy_contracts.py` and `common/energy_formulas.py` remain untouched. `allow_unverified_callbacks=False` is strictly enforced; the 7 Energy V2 runtime failures on WP05 (`UNVERIFIED_CALLBACK_BLOCKED`) remain documented external Core integration blockers and are NOT misrepresented as full WP05 compatibility.
- **Optional Dependencies (`CIR-IRON-001`):** Absent optional columns continue to block on Core `MISSING_DERIVED_DEPENDENCIES` (`test_ir_r02...`), while present optional columns with nulls succeed cleanly.
- **Windows Long Paths (`CIR-IRON-003`):** Short `TMP`/`TEMP` + `--basetemp` (and short `D:/tm_bm_c` for benchmarks) remain strictly test-environment workarounds; Core `atomic_write_text` still fails past 260 chars on Windows when nested storage paths exceed `MAX_PATH` (`reproduced at 269 chars in CIR-IRON-003` and observed during WP05 `usage_registry` benchmark prior to shortening the benchmark base directory).

---

## 4. Performance Evidence Summary (`IRON_C_Runtime_Benchmark.csv`)

Source: `docs/domains/iron_manufacturing/iron_checkpoint_c_benchmark.py` (Checkpoint C) and `docs/domains/iron_manufacturing/iron_runtime_benchmark.py` (preserved Checkpoint B E2E stage profiler). Note that `tracemalloc` measures Python heap allocations, whereas `process_rss_mb` reports Windows OS WorkingSetSize separately.

| Workload | Baseline | Rows | Total ms (Train / Pred ms) | `fsync` (calls / ms) | `replace` (calls / ms) | Traced Peak MB | OS RSS MB |
|---|---|---|---|---|---|---|---|
| `small_verified_csv_read_ir_c06` | `develop_5455cc8` | 200 | `5.09` | 0 / 0.0 | 0 / 0.0 | **1.011** *(down from 50.011)* | 162.77 |
| `small_verified_csv_read_ir_c06` | `wp05_27cce63` | 200 | `5.31` | 0 / 0.0 | 0 / 0.0 | **1.014** | 165.39 |
| `e2e_train_120_predict_30` (EAF) | `develop_5455cc8` | 150 | `44515.35` (`35691.5 / 8823.9`) | 0 / 0.0 | 461 / 269.17 | **3.277** | 285.52 |
| `e2e_train_120_predict_30` (EAF) | `wp05_27cce63` | 150 | `22976.91` (`21212.0 / 1764.9`) | 409 / 14876.08 | 409 / 244.55 | **4.206** | 290.22 |
| `e2e_train_120_predict_30` (Rebar) | `develop_5455cc8` | 150 | `49041.47` (`39754.9 / 9286.6`) | 0 / 0.0 | 461 / 284.98 | **2.720** | 287.11 |
| `e2e_train_120_predict_30` (Rebar) | `wp05_27cce63` | 150 | `22113.17` (`20463.4 / 1649.7`) | 409 / 14901.16 | 409 / 275.79 | **2.681** | 291.29 |
| `e2e_train_120_predict_30` (Scrap) | `develop_5455cc8` | 150 | `48241.92` (`36856.5 / 11385.4`) | 0 / 0.0 | 462 / 320.32 | **2.157** | 287.60 |
| `e2e_train_120_predict_30` (Scrap) | `wp05_27cce63` | 150 | `22538.90` (`21003.0 / 1535.9`) | 410 / 15425.72 | 410 / 287.48 | **2.506** | 292.26 |
| `preprocessing_csv_unit_fe_1000` | `develop_5455cc8` | 1,000 | `46.58` | 0 / 0.0 | 0 / 0.0 | 2.225 | 289.02 |
| `preprocessing_csv_unit_fe_10000` | `develop_5455cc8` | 10,000 | `369.56` | 0 / 0.0 | 0 / 0.0 | 21.544 | 304.22 |
| `preprocessing_csv_unit_fe_100000` | `develop_5455cc8` | 100,000 | `4160.09` | 0 / 0.0 | 0 / 0.0 | 214.698 | 476.83 |
| `preprocessing_csv_unit_fe_1000` | `wp05_27cce63` | 1,000 | `50.58` | 0 / 0.0 | 0 / 0.0 | 2.225 | 292.36 |
| `preprocessing_csv_unit_fe_10000` | `wp05_27cce63` | 10,000 | `368.48` | 0 / 0.0 | 0 / 0.0 | 21.544 | 308.71 |
| `preprocessing_csv_unit_fe_100000` | `wp05_27cce63` | 100,000 | `3913.66` | 0 / 0.0 | 0 / 0.0 | 214.698 | 478.06 |

- **Omitted Workload Note:** Full E2E registry persistence and AutoML training at `10k`/`100k` rows is omitted because Core's file-per-record JSON/fsync lineage persistence writes individual atomic `fsync`ed JSON manifests (~39–46 ms per `fsync` on Windows NTFS); scaling `100k` individual atomic `fsync` files would cost >1 hour strictly in OS filesystem sync calls and is therefore profiled cleanly at `120` E2E rows alongside `1k`/`10k`/`100k` preprocessing scaling with all durability checks remaining ON.
