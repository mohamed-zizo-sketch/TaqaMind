# REM-05 / WP04: Duplicate Detection, Leakage Classification, and Training Readiness

## Summary of Changes

### 1. REM05-R01 — Predictor-Only Duplicate & Leakage Classification
- Added `src/taqamind/core/splitting/_duplicate_detection.py` (`analyze_predictor_duplicates`, `build_predictor_duplicate_issues`) and integrated it into `CoreLeakageValidator.validate`.
- **Integrity / Copy Blocking (`DUPLICATE_CONTENT = FAILED`, `eligible_for_training = False`):**
  - Overlapping `record_id` across partitions (`RECORD_OVERLAP`).
  - Shared `record_version_id` across partitions (`LEAKAGE_DUPLICATE_CONTENT`).
  - Identical `RecordVersion.content_sha256` across partitions (`LEAKAGE_DUPLICATE_CONTENT`).
  - **Provenance Uncertainty Note:** `RecordVersion.content_sha256` hashes non-derived columns (`business_keys`, `IDENTIFIER`, `TIMESTAMP`, non-derived `PREDICTOR`s, and `TARGET`) without redefining V3 fingerprints. Distinct `business_keys` / `record_id`s with different `content_sha256` cannot prove physical independence when upstream provenance is incomplete; equal-predictor profiles across partitions therefore emit non-blocking review signals rather than silently passing or falsely blocking.
- **Predictor-Only Equivalence (`X_hash`, non-blocking `ValidationSeverity.WARNING` + `IssueImpact.NONE`):**
  - Requires all `contract.predictor_names` to be present and contract-valid; missing (`MISSING_PREDICTOR_COLUMNS`) or invalid (`INVALID_PREDICTOR_VALUES`) predictors produce blocking diagnostics and mark `DUPLICATE_CONTENT = NOT_VERIFIED` rather than emitting misleading partial-feature equivalence.
  - Canonicalizes `contract.predictor_names` in sorted column order using V3 typed canonicalization (`canonicalize_column` + `hash_canonical_v3_row`), excluding identifiers, timestamps, business keys, and targets.
  - Runs in $O(n)$ expected time via hash grouping and extracts at most 20 physical row positions via `heapq.nsmallest(20, ...)` without sorting full row-position sets, while preserving exact `affected_rows` counts.
  - Classifies each development row individually by target-signature membership in the opposite development partition (`DUPLICATE_PREDICTORS_EQUAL_TARGET`, `EQUAL_PREDICTORS_DIFFERENT_TARGET`, `CROSS_PARTITION_EQUAL_PREDICTORS`, `WITHIN_PARTITION_DUPLICATE_PREDICTORS`).
- **Protected-Test Isolation (F01):** Development rows (`train`/`val`) are sliced via `.iloc[dev_positions]` with an explicit physical-position mapping before `canonicalize_column` is ever called on the target column; `test` target values are never passed to target canonicalization or compared during leakage validation.

### 2. REM05-R02 — Accurate Physical Target Row Counting & Exact Numeric Precision
- Extracted `evaluate_target_readiness` in `src/taqamind/core/readiness/readiness_checker.py` with optional `physical_positions` mapping so partition-sliced diagnostics (`train`) emit original physical dataset row positions.
- Computes `affected_rows` as the exact set union of physical row positions across `conv.invalid_positions`, missing (`isna()`) positions, and non-finite (`inf`/`-inf`) positions, eliminating double counting.
- Preserves exact Python `int` precision for `DataType.INTEGER` targets (including adjacent integers $> 2^{53}$), avoids floating-point variance overflow on constant-target checks (`ZERO_TARGET_VARIANCE` via exact equality scan), and checks inclusive/exclusive range bounds (`TARGET_OUT_OF_RANGE`) in exact typed representation.
- Bounds `row_samples` to `tuple(affected_positions[:20])`.

### 3. REM05-R03 — Explicit Task-Aware Training Readiness Policy & Authority
- Added `TrainingReadinessPolicy` in `src/taqamind/core/interfaces/readiness.py` (re-exported in `taqamind.core.readiness`), preserving Waste V1 defaults (`min_rows=12`, `min_train_rows=1`, `min_positive_targets=2`, `require_positive_targets=True`).
- Validates contradictory policy configurations (`min_train_rows > min_rows`, `require_positive_targets=True` with `min_positive_targets == 0`, and `allow_negative_targets=True` against non-negative contract constraints).
- `CoreLeakageValidator.validate` enforces the authoritative policy owned by the validator/composition root (`self._readiness_policy` or default `TrainingReadinessPolicy()`) and rejects any mismatch with `readiness.policy` (`ValueError`), preventing callers from weakening checks via a modified `TrainingReadinessResult.policy`. Legacy `TrainingReadinessResult(policy=None)` instances still receive default `TrainingReadinessPolicy()` enforcement.
- `CorePlatformServices.create_local` accepts an optional `readiness_policy` and wires it consistently to both `CoreTrainingReadinessChecker` and `CoreLeakageValidator`.
- `CoreTrainingReadinessChecker(..., min_positive_targets=0)` preserves legacy behavior by setting `require_positive_targets=False` on the constructed policy, while direct `TrainingReadinessPolicy(require_positive_targets=True, min_positive_targets=0)` remains rejected.
- Invalid development targets encountered during duplicate-detection canonicalization emit a structured blocking `INVALID_TARGET_VALUES` diagnostic with physical row positions mapped from development-local indices, without touching protected-test target values.

### 4. Performance & Memory Closure (`analyze_predictor_duplicates`)
- **Supported operating envelope:** Verified up to **100,000 rows × 15 predictors** in-memory on Windows (Python 3.13) with linear $O(n \cdot p)$ scaling in both runtime and peak memory and `max_row_samples` strictly bounded at `20`.
- **Memory limitations:** Peak memory scales linearly with row count and predictor count because `canonicalize_column(...).v3_encoded` materializes per-column encoded dictionaries and `groups` indexes row tuples in memory (~1.2 KiB/row at 3 predictors; ~3.8 KiB/row at 15 predictors under `tracemalloc`, reaching **383.79 MiB** peak at 100,000 × 15). Datasets substantially larger than 100k × 15 in a single in-memory DataFrame should be chunked or bounded by `CsvResourcePolicy` limits.
- **Measurement note:** All timings and peak memory figures below were collected in a single run under Python `tracemalloc` (which adds CPU and memory tracking overhead); no before-and-after comparative claims are made.

| Rows (`n`) | Mode (`3` predictors, `wide=15`) | Elapsed (s) | Peak `tracemalloc` (MiB) |
|---:|---|---:|---:|
| 1,000 | `unique` | 0.3881 | 1.25 |
| 1,000 | `repeated_x` | 0.3576 | 1.04 |
| 1,000 | `high_dup` | 0.3712 | 1.12 |
| 1,000 | `wide` (15) | 1.3474 | 3.75 |
| 10,000 | `unique` | 3.9362 | 12.04 |
| 10,000 | `repeated_x` | 3.7107 | 11.73 |
| 10,000 | `high_dup` | 3.9408 | 12.86 |
| 10,000 | `wide` (15) | 13.6397 | 38.07 |
| 100,000 | `unique` | 39.0617 | 123.25 |
| 100,000 | `repeated_x` | 38.6954 | 117.20 |
| 100,000 | `high_dup` | 37.0596 | 125.72 |
| 100,000 | `wide` (15) | 136.3463 | 383.79 |
