# TaqaMind — Iron Manufacturing Shared Core Integration Requests (`CIR-IRON-001` – `CIR-IRON-005`)

**Document ID:** `IRON_Core_Integration_Requests`
**Originating Sector:** `iron_manufacturing` (`feature/iron_manufacturing/sector-readiness-wp10`)
**Pinned Shared Core Compatibility Baseline Tested:** `origin/feature/core/wp05-model-specific-preprocessing` @ `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
**Sector Parent:** `origin/develop` @ `5455cc8fd8114aaea7057f63ea1bfc708d91667a`
**Date:** 2026-12-01

> **Upstream Shared Core Status (Informational — Not Integrated Into This Branch):**
> - **WP06:** Published at `416e4b6b8b3286eaa18d87f160d619a2c9eb3787`.
> - **WP07:** Published and independently verified at `afaa4d3ab92504a522854ed7cb3df356c21c620d`.
> - **WP08:** Checkpoint A accepted; Checkpoint B authorized and in progress.
> - **Sector Pinning Boundary:** Neither WP07 nor WP08 has been integrated into `feature/iron_manufacturing/sector-readiness-wp10`. This sector branch remains strictly pinned to `WP05` (`27cce635d6d7cf371c9bbb86ebe37f8153c8c913`) for current compatibility verification, and **`CIR-IRON-005` remains a mandatory blocking requirement for coordinated WP10 authoritative lifecycle integration**.
>
> Per ownership boundaries, **zero files under `src/taqamind/core/` were modified**. Each Core dependency below is documented with exact source locations, minimal reproducers, severity, blocking status, and temporary workaround limitations.

---

## `CIR-IRON-001` — Optional Derived Features Blocked When Optional Input Columns Are Absent

- **Baseline Commit:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913` (also present in `5455cc8fd811`)
- **Source Location:** `src/taqamind/core/feature_engineering/feature_engineer.py:419-433`
- **Severity:** **High**
- **Blocking Status:** **Accepted in Core Backlog — Blocks Partial-Schema Factory CSVs (Non-blocking for full-schema fixtures)**
- **Affected Industrial Processes:**
  - `eaf_meltshop` (`planned_lime_flux_kg`, `planned_oxygen_nm3`, `expected_scrap_contaminant_pct` -> `planned_flux_kg_per_t_charge`, `planned_oxygen_nm3_per_t_charge`, `planned_expected_dirt_mass_t`)
  - `rebar_hot_rolling` (`planned_billet_count`, `slitting_strands_count` -> `planned_single_billet_mass_t`, `is_multi_slit_flag`)
  - Energy V2 (`planned_utilization_pct` -> `theoretical_nameplate_energy_kwh`)
- **Minimal Reproducer:**
  ```python
  df = generate_synthetic_eaf_dataset(n_rows=10, seed=1).drop(
      columns=["planned_lime_flux_kg", "planned_oxygen_nm3", "expected_scrap_contaminant_pct"]
  )
  # Run DeterministicFeatureEngineer on CLEANED artifact with declarative EAF specs ->
  # StageResult.status == ExecutionStatus.BLOCKED
  # Issues: 3x MISSING_DERIVED_DEPENDENCIES (severity=ERROR, impact=BLOCKING)
  ```
  Verified in `tests/domains/iron_manufacturing/test_sector_readiness_regressions.py::test_ir_r02_optional_dependencies_and_training_prediction_parity`.
- **Expected Behavior:** When a `FeatureOrigin.DERIVED` feature is declared `required=False, nullable=True, missing_policy=MissingValuePolicy.IMPUTE` AND all missing input columns in `derived_from` are themselves declared `required=False, nullable=True`, `DeterministicFeatureEngineer` should either emit an all-`pd.NA` derived column or skip the optional derived column with an `INFO`/`WARNING` validation issue rather than blocking the entire dataset.
- **Actual Behavior:** Emits blocking `MISSING_DERIVED_DEPENDENCIES` errors and aborts feature engineering even though both source and derived columns are explicitly optional.
- **Proposed Core Regression Test:** `tests/core/test_feature_engineering.py::test_optional_derived_feature_allows_absent_optional_dependency_while_blocking_missing_required_dependency`.
- **Temporary Workaround & Limitations:** None applied to contract semantics (optional columns are NOT converted into mandatory columns, and physical measurements are NOT fabricated). Factory CSVs must include the optional column headers (with empty/null cells permitted) until Core resolves `CIR-IRON-001`.

---

## `CIR-IRON-002` — Industrial Unit Aliases & Dimensions in Core `UnitConverter`

- **Baseline Commit:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
- **Source Location:** `src/taqamind/core/mapping/unit_conversion.py:38-124`
- **Severity:** **Medium**
- **Blocking Status:** **Non-blocking for WP10 (Iron retains `IronUnitAwareColumnMapper` until resolved); Blocks full retirement of `common/units.py`**
- **Affected Industrial Processes:** `eaf_meltshop`, `rebar_hot_rolling`, `scrap_yard_reception`, and Energy V2 (`planned_duration_hr` uses `"hr"`).
- **Minimal Reproducer:**
  ```python
  from taqamind.core.mapping.unit_conversion import UnitConverter
  uc = UnitConverter()
  uc.resolve(source_unit="hr", canonical_unit="min")        # Raises UnknownUnitError
  uc.resolve(source_unit="tons", canonical_unit="kg")       # Raises UnknownUnitError
  uc.resolve(source_unit="%", canonical_unit="ratio")       # Raises UnknownUnitError
  ```
- **Expected Behavior:** Support unambiguous SI time alias `"hr"` -> `"h"`, dimensionless `"%"` <-> `"ratio"` scaling (`0.01` / `100.0`), and documented passthrough/dimension recognition for `"Nm3"` (standard reference volume — never convertible to mass without gas composition & STP/NTP conditions) and `"m/s"`. Explicitly avoid conflating ambiguous `"ton"` (short/long/metric) without confirmed SI metric definition.
- **Actual Behavior:** Core `UnitConverter` v1.1.0 raises `UnknownUnitError` for `"hr"`, `"%"`, `"ratio"`, `"Nm3"`, `"m/s"`, and common metric-ton plural aliases (`"tonnes"`, `"metric_tons"`).
- **Proposed Core Regression Test:** `tests/core/test_unit_conversion.py::test_industrial_si_aliases_and_strict_dimensional_rejection`.
- **Temporary Workaround & Limitations:** Iron retains `IronUnitAwareColumnMapper` + hardened `common/units.py` (`IR-R06`) for sector-specific AUD-001 conversions and EN/AR header normalization.

---

## `CIR-IRON-003` — Windows `MAX_PATH` (>260 char) `WinError 3` Failure in `atomic_write_text`

- **Baseline Commit:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913` (also reproducible on `5455cc8fd811` in `lineage_registry/memberships`)
- **Source Location:** `src/taqamind/core/registry/_json_store.py:63-79` (`atomic_write_text` -> `os.replace`)
- **Severity:** **High (Windows Development & Windows CI Environments)**
- **Blocking Status:** **Blocking on default Windows `%TEMP%` paths for long domain/process/dataset scope paths**
- **Affected Industrial Processes:** `scrap_yard_reception` (`dataset_id="scrap_yard_delivery_contaminant"`), plus any future process whose nested scope path exceeds 260 characters under Windows without `LongPathsEnabled` or `\\?\` prefixing.
- **Exact Reproduction Evidence:**
  - **OS:** `Windows-11-10.0.26200-SP0` (Python `3.13.1`, process without Win32 long-path manifest / `MAX_PATH = 260`)
  - **Failing Operation:** `atomic_write_text(path, content, fsync=True)` -> `os.replace(tmp_path, path)` called via `LocalRecordUsageRegistry._record_usage_locked` (`core/splitting/split_registry.py:399`)
  - **Target Path (Length = 269 chars):**
    `C:\Users\PC\AppData\Local\Temp\tm_e_42ikti_e41z7rnd\usage_registry\record_usage\11111111-1111-4111-8111-111111111111\iron_manufacturing\scrap_yard_reception\scrap_yard_delivery_contaminant\production_record\1.0.0\.pending_usage_016c1042-aa44-4824-bcfa-4b78f2a4c189.json`
  - **Exact Error:** `FileNotFoundError: [WinError 3] The system cannot find the path specified`
- **Minimal Reproducer:**
  ```python
  import tempfile
  from pathlib import Path
  from taqamind.core.registry._json_store import atomic_write_text
  with tempfile.TemporaryDirectory(prefix="tm_e_42ikti_") as td:
      p = (Path(td) / "usage_registry/record_usage/11111111-1111-4111-8111-111111111111/"
           "iron_manufacturing/scrap_yard_reception/scrap_yard_delivery_contaminant/"
           "production_record/1.0.0/.pending_usage_016c1042-aa44-4824-bcfa-4b78f2a4c189.json")
      atomic_write_text(p, "{}", fsync=True)  # Raises FileNotFoundError [WinError 3] (len=269)
  ```
- **Expected Behavior:** `atomic_write_text` (and sibling JSON store helpers) should apply Windows extended-length path normalization (`\\?\`) when `os.name == "nt"` and `len(str(path)) >= 240`, matching the extended-path awareness already partially present in `_strip_long_prefix` (`_json_store.py:25`) and `_connect_readonly_sqlite` (`record_lineage.py:116`).
- **Actual Behavior:** `os.replace` fails with `FileNotFoundError [WinError 3]` whenever the journal/artifact filename pushes the total path past 260 characters.
- **Proposed Core Regression Test:** `tests/core/test_json_store.py::test_atomic_write_text_handles_long_windows_paths`.
- **Temporary Workaround & Limitations:** Test runs set short `TMP`/`TEMP` (`D:\tm_tmp_*`) and `--basetemp=D:\tm_pt_*` so test directories stay under ~190 characters. **This is strictly a test-environment workaround, NOT a production fix** — Windows deployments using standard user-profile or nested storage roots remain vulnerable until Core fixes `_json_store.py`.

---

## `CIR-IRON-004` — Advisory: `CoalesceExpr` and IANA Timezone Support in `RowLocalExpr`

- **Baseline Commit:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913`
- **Source Location:** `src/taqamind/core/feature_engineering/row_local.py:186-242`
- **Severity:** **Low / Advisory (Conditional on Scientific Decisions `SDR-IRON-01` & `SDR-IRON-02`)**
- **Blocking Status:** **Blocks WP05 declarative migration of V2 Energy `theoretical_nameplate_energy_kwh` ONLY IF `SDR-IRON-01` selects Alternative A (preserving 100% fallback); Non-blocking for all V1 Waste tasks**
- **Affected Industrial Processes:** Energy V2 (`theoretical_nameplate_energy_kwh` in all 3 processes); optional future `entry_local_hour_cairo` in `scrap_yard_reception`.
- **Minimal Reproducer:**
  ```python
  # WhereExpr masks NA condition values to pd.NA (row_local.py:212):
  # No RowLocalExpr node can express `planned_utilization_pct.fillna(100.0)`
  # without CoalesceExpr / IsNullExpr.
  ```
- **Expected Behavior (If Scientifically Approved):**
  1. Optional `CoalesceExpr(operand, fallback)` (strictly row-local scalar constant fallback, no cross-row statistics) if `SDR-IRON-01` approves Alternative A.
  2. Optional validated IANA `timezone: str = "UTC"` on `DatetimePartExpr` if `SDR-IRON-02` approves a versioned `Africa/Cairo` shift-hour feature.
- **Actual Behavior:** `RowLocalExpr` provides neither `CoalesceExpr` nor non-UTC timezone extraction.
- **Proposed Core Regression Test:** `tests/core/test_row_local.py::test_coalesce_and_timezone_extraction` (if approved).
- **Temporary Workaround & Limitations:** Energy V2 `theoretical_nameplate_energy_kwh` retains its exact existing `100%` fallback callback on `develop` and remains honestly blocked (`UNVERIFIED_CALLBACK_BLOCKED`) on WP05 until `SDR-IRON-01` is formally resolved (zero unauthorized semantic mutation, zero `allow_unverified_callbacks=True` bypass).

---

## `CIR-IRON-005` — Authorized Active-vs-Challenger Protected-Test Promotion Comparison Authority (`IR-R10`)

- **Baseline Commit:** `27cce635d6d7cf371c9bbb86ebe37f8153c8c913` (and `5455cc8fd811`)
- **Source Location:** `src/taqamind/core/interfaces/model_registry.py` (`PromotionComparison`), `src/taqamind/core/automl/evaluator.py` (`CoreFinalModelEvaluator`), `src/taqamind/core/automl/data_access.py` (`LocalProtectedTestDataProvider`)
- **Severity:** **High (Lifecycle Security & Governance)**
- **Blocking Status:** **Blocking for Automated Retraining Promotion Comparison (WP07/WP08/WP10 Lifecycle Dependency)**
- **Affected Industrial Processes:** All 3 V1 Waste processes (`eaf_meltshop`, `rebar_hot_rolling`, `scrap_yard_reception`) and Energy V2 during `TrainingMode.RETRAINING` -> `ModelTransitionAction.PROMOTION`.
- **Context & Minimal Reproducer:**
  - `LocalModelRegistry.transition(action=ModelTransitionAction.PROMOTION)` requires a `PromotionComparison(active_mae, challenger_mae, evaluation_record_ids, ...)` computed on the same independent protected test partition.
  - However, `CoreFinalModelEvaluator.evaluate(...)` evaluates ONLY the newly trained challenger against its baseline on the single-use `ProtectedTestDataProvider`, marking the test records as `PROTECTED_TEST` exposed.
  - Previously, Iron's `services/training_service.py:883-930` (`_compare_active_vs_challenger_on_test`) worked around this Core gap by slicing `eng_df.iloc[test_rows]` directly in memory and unpickling both model bundles outside `ProtectedTestDataProvider` and `bundle_prediction()`.
  - Under Checkpoint B (`IR-R10`), this unauthorized direct protected-test access path has been **permanently blocked** (`DataAccessDeniedError: DIRECT_PROTECTED_TEST_ACCESS_BLOCKED`).
- **Expected Behavior:** Shared Core (WP07/WP08) should expose an authoritative, audited `PromotionComparisonEvaluator` (or single-pass paired evaluation mode inside `FinalModelEvaluator` using `ProtectedTestDataProvider` + `bundle_prediction` with strict single-exposure provenance) that evaluates both the current `ACTIVE` model and the validated `CHALLENGER` model on the same protected test partition and returns a signed/verified `PromotionComparison`.
- **Actual Behavior:** No Core service currently produces an authorized active-vs-challenger `PromotionComparison` without either bypassing `ProtectedTestDataProvider` or violating single-use test exposure rules.
- **Proposed Core Regression Test:** `tests/core/test_final_evaluation.py::test_authorized_paired_active_vs_challenger_promotion_comparison_single_exposure`.
- **Temporary Workaround & Limitations:**
  - `IronTrainingService.run_training` (`services/training_service.py`) returns `promotion_comparison=None` during `RETRAINING`, preserving the `ACTIVE` model untouched and leaving replacement challengers as `ModelStatus.VALIDATED`.
  - Under Checkpoint C (`IR-C01`), BOTH `IronTrainingService.promote_model` (`pipeline.promote_model`) AND `IronEnergyPipelineService` (`energy_pipeline.py`) now strictly **block** unsupported replacement promotion: `energy_pipeline.py` no longer constructs a synthetic `PromotionComparison` from `evaluation.baseline_mae` during retraining, and explicit `promote_model(..., comparison=...)` rejects caller-supplied `PromotionComparison` instances lacking verified Core active-vs-challenger evaluation provenance with `DataAccessDeniedError("PROMOTION_AUTHORITY_UNAVAILABLE")`.
  - Valid `FIRST_ACTIVATION` and legitimate `ROLLBACK` transitions remain operational. `CIR-IRON-005` remains a **mandatory blocking requirement for WP10 authoritative lifecycle integration** (while upstream WP07 is published at `afaa4d3ab92504a522854ed7cb3df356c21c620d` and WP08 Checkpoint B is in progress, neither is integrated into this WP05-pinned sector branch).
