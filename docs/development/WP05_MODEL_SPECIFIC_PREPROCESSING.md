# WP05 — Model-specific preprocessing

## Runtime design

WP05 changes the Shared Core controlled regression trainer. The development provider still authorizes and verifies train/validation reads. The trainer validates resolved predictors against the contract, passes only those predictors to preprocessing, and stores the exact state fitted on train with each candidate. Validation, protected evaluation, and active-model inference call transform on that state. The deterministic feature and lineage stages still run before model-specific fitting.

The trainer resolves one profile per ModelFamily. No global or cross-candidate cache is used. This keeps fitted state isolated and means profiles with the same policy can repeat fit work. Optional XGBoost is checked before its matrix is allocated. Dataset-wide input errors stop the run. Profile incompatibility, numerical failures, and budget errors mark the affected candidate FAILED. An unavailable XGBoost dependency yields SKIPPED. MemoryError and storage/registry failures propagate.

| Family | Representation | Numeric treatment |
| --- | --- | --- |
| Dummy | Dense float64 with zero columns | Input contract is validated. No predictor matrix or vocabulary is learned. |
| Historical Rate | One dense float64 denominator column | Original contract units. No scaling or filling missing measurements. |
| Ridge | CSR float64, LSQR | Continuous train-only unit-variance scaling without centering the sparse matrix. |
| ElasticNet | CSR float64 | Same numerical scaling policy as Ridge. |
| Random Forest | Dense float64 | Unscaled. Dense native NaN tested with the installed version. Values exceeding float32 range are rejected. |
| HistGradientBoosting | Dense float64 | Unscaled, preserves allowed numeric NaN. Uses bounded one-hot columns. |
| XGBoost | Dense float64 | Unscaled, preserves allowed numeric NaN and explicit zeros. Values exceeding float32 range are rejected. |
| Hurdle | Dense float64 | Finite input. The probability stage's continuous scales are fitted on all train rows. The amount stage uses the unscaled positive-target subset. |

Boolean flags and one-hot indicators are unscaled. Constant columns use the identity scale. Continuous scales are kept as two factors to calculate variance without squaring extremely large inputs. Exact integer-to-float64 conversion is checked before using a predictor as a model measurement. Float32 estimator narrowing can still round representable finite inputs. The guard does not claim exact model arithmetic or guarantee estimator convergence on extreme data.

## Contract, missingness, and schema

- A required predictor must be present after feature engineering, including derived predictors. An absent optional column becomes missing when the contract is nullable. Required absence, duplicates, prohibited missingness and invalid values fail before fitting. Reuse the existing type converter and text missing normalization.
- REJECT blocks missing cells. IMPUTE uses training medians for numeric fields and the training mode with lexical tie-breaking for categorical fields. An all-missing IMPUTE predictor fails the affected profile. ALLOW retains native numeric NaN in compatible dense profiles; finite-only profiles fail if a missing numeric value occurs. No features or rows are dropped.
- For a categorical predictor, fitted state holds a sorted tuple of observed values. Known values, missing observations, and unseen values occupy separate output positions. A category such as a literal `__MISSING__` stays a genuine value. For IMPUTE, missing observations activate both the fitted mode and their dedicated missing indicator. The unknown indicator is reserved and zero during training, with no learned category-specific effect.
- Output identifiers use source name plus a reserved type/position tag. Features are ordered by the contract, row order follows physical frame order, and the source of every transformed column is stored. Date and datetime predictors are outside the ordinary numeric and categorical profiles and fail clearly. The Dummy and rate profiles ignore unused values after input contract validation.
- The historical rate is the ratio of target and denominator sums over valid paired training targets and finite, measured positive denominators. It records counts of eligible, missing, zero, and negative denominators. Invalid targets, unsupported aggregates and empty eligible sets fail. Inference requires strictly positive measured denominators. The audited production contract has a positive minimum and there is no general approved zero-denominator prediction formula. Legacy estimator behavior remains available to legacy bundles.

## Memory and performance

The fitting limit comes from `TrainingBudget.max_memory_mb` in MiB. The saved fitted state carries the same limit and enforces it before test/prediction matrix allocation. Limits account for vocabulary growth, dense width, CSR data/indices/row pointers, type-conversion working buffers, train and validation retention, and major copies including Hurdle handoffs. CSR stores one value per source field per row, plus a reserved slot for each categorical imputation. No whole-matrix densification, rare category merging, or row truncation is used. The trainer releases its feature matrices before serializing the bundle to a bounded stream and avoids a second serialized-byte copy for hashing and storage.

These are preprocessing estimates and a serialized-buffer cap. Input artifact parsing is separately bounded by existing CSV policy, and interpreter, estimator, sparse library, and pickler internals can use additional memory. Whole-process RSS, execution time, and estimator training budgets belong to WP06.

Run the synthetic comparison from the repository root on Windows:

```powershell
$env:PYTHONPATH = "$PWD/src;$PWD"
$python = 'E:/TaqaMind/.venv/Scripts/python.exe'
& $python -B scripts/benchmark_wp05_preprocessing.py --repeats 2
```

The benchmark covers 1,000, 10,000, and 100,000 rows across numeric-only, low/high-cardinality and missing-heavy inputs. It passes identical synthetic contract/data to the legacy and new candidate paths. Each fit and transform measurement is the median of two untraced runs; a separate run records peak traced allocations. The script measures estimator fit independently and reports the serialized preprocessor/estimator pair. Rows beyond the benchmark's 64 MiB limit are explicitly skipped or rejected without unsafe allocation. Windows peak working set is sampled through optional psutil and is the cumulative process high-water mark. It includes imports and prior cases. The peak traced memory column is per case.

The benchmark completed all 60 cases, exit 0. Fifty-six fit and transform pairs completed, two legacy dense requests were skipped based on the pre-allocation forecast, and two new dense forest requests were rejected under the 64 MiB guard. The cumulative Windows process peak was 220,590,080 bytes.

| 100k-row case | Profile | Width / format | Output bytes | Peak traced bytes | Median fit / transform seconds |
| --- | --- | --- | ---: | ---: | --- |
| Low cardinality | Legacy | 17 dense | 13,600,000 | 28,806,406 | 0.012 / 0.038 |
| Low cardinality | Dummy | 0 dense | 0 | 5,004,704 | 0.520 / 0.512 |
| Low cardinality | Historical Rate | 1 dense | 800,000 | 6,503,648 | 0.986 / 0.900 |
| High cardinality | Ridge | 1,003 CSR | 2,800,004 | 9,137,158 | 0.918 / 0.909 |
| High cardinality | Random Forest | Guard rejected | — | — | Estimated 2,417,375,264 bytes |
| Missing-heavy | Ridge | 15 CSR | 3,925,004 | 10,607,512 | 0.771 / 0.771 |

Strict contract revalidation costs time relative to the legacy dense path for small widths. The comparison isolates preprocessing from estimator fit and demonstrates memory reduction for specialized baselines and controlled sparse expansion. Aggregate end-to-end speedup and industrial accuracy were not measured. The complete CSV records all profiles, repetition medians, estimator time, serialized pair size, and rejection reasons.

## Bundle compatibility and reuse

Bundle version 1 includes preprocessing version, resolved profile, source/output mapping, dtype/format and allocation limit alongside the existing bundle data. Evaluation and prediction load through the existing verified/scope-checked model storage, verify version and family association against the registered candidate, and validate fitted schema, input dimensions, estimator type and predictions. Versioned state or metadata identifies a new bundle even if its version field is absent. Unsupported or inconsistent new bundles are rejected. Historical verified bundle shapes continue to use their saved transform and estimator.

The original classes in `core.automl.trainer` and `core.preprocessing.tabular_preprocessor` were preserved. The test fixture `tests/core/fixtures/wp05_legacy_ridge.pickle.b64` contains the unchanged decoded protocol-4 pickle generated on parent `cd5ae5b741ca767de506fd39d7afd92efb8d1dd2` using its Core trainer preprocessor and scikit-learn 1.9.1 Ridge. The training inputs were masses [10, 20, 40], line codes [A, B, A], and targets [1, 4, 5]. Decoded SHA-256 is `4a0cf0bd3ed7e38ccbc4d525671205c893e5b01fdeb43b81c5d0778b39b30497`. Tests check legacy matrices exactly and predictions within floating-point tolerance for an unseen category.

Implementation version 2.0.0 binds the installed ML dependencies, including SciPy, and the deterministic WP05 profile map/version. The trainer namespaces a trusted override by this identity and exposes the effective hash through `trainer.implementation_sha256`. Callers creating Core intent/reuse metadata must use that effective value. `CorePlatformServices` enables current-preprocessing reuse enforcement. Its registry checks the version and recomputed effective identity before returning a reusable result. Older results remain readable by run ID; existing standalone registry callers can inspect historical reuse under their explicit policy. The result, execution and reuse publication/recovery protocol is preserved.

## Findings and regression evidence

| Finding | Pre-fix evidence | WP05 resolution and evidence | Remaining boundary |
| --- | --- | --- | --- |
| F01 shared representation | Trainer built one dense matrix pair before iterating candidates. | Eight-family integration verifies saved state/family metadata and mixed CSR/dense strategies; isolated allocation failure leaves other candidates successful. | Identical profiles can repeat fit work. |
| F02 policy handling | Converted nullable numeric cells silently became medians in the dense trainer path. | Contract policy tests cover REJECT, native ALLOW, finite-profile failure and IMPUTE. | Upstream reachability remains contract and artifact dependent. |
| F03 fabricated data | Direct all-null fit stored zero, and missing columns were filled with a median. | Required derived omission and all-null IMPUTE fail; optional nullable absence retains a fixed fitted schema. | No arbitrary fallback or feature-drop policy. |
| F04 coercion | Direct invalid/Inf values became medians and 2^53+1 rounded; ordinary partition converter already rejected malformed tokens. | Invalid tokens fail; Int64 representability and large finite median paths tested. | Model arithmetic is still floating-point. |
| F05 missing token | Parent synthetic regression failed because literal and missing observation encoded identically. | Tagged output tests prove distinct known/missing/unknown paths and immutable vocabulary. | Unknown column has no learned category-specific effect. |
| F06 names | Legacy concatenation aliased distinct source/category pairs. | Tagged feature identifiers and output-source mapping pass a numeric-versus-encoded collision regression. | Legacy bundles retain original labels. |
| F07 allocation | Parent 100k × 10,001 output would require over 8 GB before intermediate buffers. | Pre-allocation and vocabulary guards, CSR checks, bounded serialization and benchmark rejections. | Estimator RSS is outside this bound. |
| F08 rate denominator | Lower-level two-pair probe used an imputed denominator and returned 1.0; measured-only value was 0.2. | Dedicated unscaled feature, measured-pair count, finite sums and controlled invalid inference; regression expects 0.2. | No general zero-denominator policy. |
| F09 scaling | Ridge, ElasticNet and Hurdle probability used unscaled continuous predictors. | Analytical train-only standard deviation, sparse fit without densification, and zero/mixed/all-positive Hurdle paths tested. | No performance or accuracy claim on industrial data. |
| A01 reuse | Previous static implementation identifier did not roll automatically with code edits. | Effective identity includes profile map and bound overrides. Tests cover deterministic override identity, current compatible reuse and legacy-readable-but-not-reusable through the Core registry. | Historical standalone adapters retain their own reuse policy. |
| A02 model boundary | Legacy preprocessing lacked explicit output schemas and could handle malformed frames ambiguously. | Duplicate labels, resolved schema, new-bundle validation, row alignment, and no-fit evaluator/prediction instrumentation. | Verified historical bundles retain legacy behavior. |

## Verification scope

Windows Python 3.13.17; NumPy 2.5.5; pandas 2.3.3; SciPy 1.18.1; scikit-learn 1.9.1; XGBoost 3.4.1; pytest 9.2.0; Ruff 0.17.6. SciPy is now declared in the optional ML requirements; the pinned lock already contains the audited version. The complete supported dependency-version range was not exercised. PostgreSQL, Linux, full sector testing, and real industrial validation were outside this run.

Representative sector comparisons use the same three files before and after. Five Food & Beverage cases pass. Existing failures are one Textile case (legacy `UNVERIFIED_CALLBACK_BLOCKED` on `total_thread_density_per_inch`) and four Iron cases (blocked deterministic feature engineering before model fit, including rebar CLI). Exact node IDs and stack traces are retained in the audit logs. WP10 remains the integration point for those legacy paths.

### Results and commands

- Core + Integration on the final working tree, excluding persistence. **1,494 passed in 239.07 s**, exit 0. Delta from 1,462 is +32 cases (30 candidate preprocessing cases and two flow/reuse regressions). No deletions or skips.
- Final focused candidate, training, evaluation and registered prediction run. **34 passed in 20.21 s**, exit 0. The broader final suite also includes type conversion, model registry, training registry reuse, REM-01–06 and multiprocessing recovery coverage.
- Representative sector files at parent: **5 failed, 5 passed in 55.29 s**, exit 1. Same files on the implementation: **5 failed, 5 passed in 46.30 s**, exit 1. Exact failing node IDs match. A read-only pytest observer on the Iron feature engineer confirmed `UNVERIFIED_CALLBACK_BLOCKED` in all four cases both before and after.
- Ruff lint, Ruff formatting and `git diff --check` all returned 0. Worktree branch is `feature/core/wp05-model-specific-preprocessing`, with the changes left local and unstaged on `cd5ae5b`.

```powershell
$env:PYTHONPATH = "$PWD/src"
$python = 'E:/TaqaMind/.venv/Scripts/python.exe'
& $python -B -c "import taqamind; print(taqamind.__file__)"
& $python -B -m pytest tests/core --ignore=tests/core/persistence tests/integration -q --tb=short -p no:cacheprovider
& $python -B -m pytest tests/domains/textile/test_no_retraining.py tests/domains/food_beverage/test_persistence_prediction_retraining.py tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py -q --tb=short -p no:cacheprovider
$files = @(git diff --name-only -- '*.py') + @(git ls-files --others --exclude-standard -- '*.py')
& E:/TaqaMind/.venv/Scripts/ruff.exe check @files
& E:/TaqaMind/.venv/Scripts/ruff.exe format --check @files
git diff --check
```

Failing representative tests and issue code:

- `tests/domains/textile/test_no_retraining.py::test_repeated_predictions_never_retrain_or_fit` — `UNVERIFIED_CALLBACK_BLOCKED`.
- `tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py::test_mandatory_train_once_predict_many_zero_retraining` — `UNVERIFIED_CALLBACK_BLOCKED`.
- `tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py::test_corrupted_model_artifact_and_incompatible_contract_rejected` — `UNVERIFIED_CALLBACK_BLOCKED`.
- `tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py::test_explicit_retraining_reuse_preservation_promotion_and_rollback` — `UNVERIFIED_CALLBACK_BLOCKED`.
- `tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py::test_end_to_end_rebar_rolling_and_cli_workflow` — `UNVERIFIED_CALLBACK_BLOCKED`.

The adversarial review exercised version-marker removal, mismatched estimator/schema, stale reuse namespace, optional dependency failure, invisible-to-estimator candidate memory rejection, categorical imputation identity, missing-rate denominator measures, and no-fitting instrumentation at evaluation and registered prediction. The full supported dependency matrix and cross-platform portability of historical pickle files remain outside the evidence.

## File scope

- `pyproject.toml`
- `src/taqamind/core/automl/candidate_preprocessing.py`
- `src/taqamind/core/automl/candidate_bundle.py`
- `src/taqamind/core/automl/trainer.py`
- `src/taqamind/core/automl/training_registry.py`
- `src/taqamind/core/evaluation/evaluator.py`
- `src/taqamind/core/prediction/prediction_engine.py`
- `src/taqamind/core/interfaces/candidates.py`
- `src/taqamind/core/interfaces/training_registry.py`
- `src/taqamind/core/pipeline.py`
- `tests/core/test_wp05_candidate_preprocessing.py`
- `tests/core/test_automl_and_evaluation.py`
- `tests/core/test_model_registry_and_prediction.py`
- `tests/core/test_rem03_residual_remediation.py`
- `tests/core/fixtures/wp05_legacy_ridge.pickle.b64`
- `scripts/benchmark_wp05_preprocessing.py`
- `docs/development/WP05_MODEL_SPECIFIC_PREPROCESSING.md`

## Checkpoint C — Independent review remediation

The remediation keeps the approved per-family profiles and verified storage paths. Profile version 2 accounts for the numerical-scale correction. Version 1 WP05 bundles and the earlier trusted pre-WP05 bundle retain their serialized state when read. Current result reuse requires version 2 and its effective implementation identity.

| Finding | Before | Resolution and verification |
| --- | --- | --- |
| R01 — Optional omission | The omission branch appeared to allow nullable REJECT. A fully validated FeatureContract rejects that combination (feature.py:164–168). The pre-fix validation test passed. | No contract redesign. A missing optional nullable input contributes missing cells under ALLOW/IMPUTE. An optional non-nullable REJECT feature can be optional in the input schema, but WP05 cannot synthesize that feature as missing. Fit and transform cover omitted, partially missing, entirely missing, and required cases in Dummy, rate, linear and dense forest. Rate preserves missing denominators even where the broader predictor uses IMPUTE. |
| R02 — Failure boundary | Injected storage ValueError produced candidate failures instead of propagating. Actual artifact-integrity and MemoryError cases already propagated. An ImportError during XGBoost estimator construction after a successful import was incorrectly classified as a missing optional dependency. | Candidate preparation has its own expected failure boundary. Verification/reference creation and storage publication are outside it. Missing optional dependency is caught only during import and only when ModuleNotFoundError names xgboost. The existing data authorization runs before candidate execution. Tests exercise all four paths. |
| R03 — Lifetime | A weak reference to an estimator was still live when the next candidate began after a serialization rejection. | Trainer._fit_candidate owns model state and matrices. The caller owns and closes the bounded buffer. Weak references are dead at the next candidate after injected fit, prediction and serialization failures. Deliberately retained run-level typed inputs, runtime/allocator state, or references retained by third-party code are outside that assertion. |
| R04 — Fitted invariants | One-element scale tuple raised incidental unpacking failure. A numeric REJECT state accepted an imputation value. | Validate exact profile/family mapping, source/state sequence and types, finite scale pairs, identity scales for unscaled or boolean states, policy-appropriate imputation, original rate denominator, Dummy state, metadata types, and Hurdle probability/amount mapping. Adversarial versioned bundle tests exercise malformed numeric, rate, and Hurdle state. Historical verified bundles still use their recorded transforms. |
| R05 — Reuse ownership | Passing the already-effective default as implementation_sha256 rehashed it. CorePlatformServices enabled strict reuse, while direct LocalTrainingRegistry construction defaulted to legacy behavior. | ControlledAutoMLTrainer computes identity from the profile map, version, dependencies and optional raw namespace. implementation_override_sha256 explicitly supplies the raw namespace. implementation_sha256 is an equality guard for the effective identity; mismatches fail at construction. Use trainer.implementation_sha256 for intent and reuse-key metadata. Both service construction and direct registry construction require current preprocessing by default. Legacy conformance fixtures explicitly opt out. Default and trusted override paths publish and reuse real registry results. Historical result reads remain available. |
| R06 — Conversion | Authorized two-candidate run converted mass 13 times, category 10 times and target twice, for 25 calls on ML columns. | The trainer creates one private typed snapshot per authorized partition and converts the target separately once. The same regression requires 2 calls each for mass, category and target, for 6 total. Public fit and transform still validate and convert their own input. Estimators receive separate matrices, and candidate code takes a copy before numeric mutation. The budget includes retained shared typed columns and checks the shared estimate before building the snapshots. |

### Numerical edge evidence

The parent scale for the two greatest adjacent float64 values was 1.4112722170374583e292, versus the independently calculated 9.9792015476736e291. Same-sign ranges now retain measured differences before normalization. Tests also cover signed extreme finite values, zeros, constants, subnormal values and out-of-range transforms. Historical rate aggregate and prediction overflow fail with controlled errors. The prior sparse imputation tests still verify distinct missing indicator and fitted mode, including canonical CSR values after duplicate indices are consolidated.

### Reuse call-site audit

- Production Shared Core constructs ControlledAutoMLTrainer and LocalTrainingRegistry in core/pipeline.py. The default uses the current effective fingerprint. No production caller passes an old unbound hash to this Core trainer.
- The Core registry checks effective version/key on reusable lookup. A stale legacy result can be read by run ID. An explicit standalone compatibility opt-out is supported for legacy conformance, and is never used by CorePlatformServices. Publication and recovery behavior remains governed by REM-03.
- Textile and Food & Beverage instantiate their own trainer/registry adapters. Iron uses its own training service and adapter registry. Their explicit fingerprints are domain-local and were left untouched.
- Existing Core tests that intentionally supplied raw namespaces now use implementation_override_sha256. Their intent and key use the trainer's returned effective identity. Tests that intentionally model old standalone metadata opt into historical behavior.

### Reproduction commands

```powershell
$env:PYTHONPATH = "$PWD/src"
$python = 'E:/TaqaMind/.venv/Scripts/python.exe'
& $python -B -m pytest tests/core/test_wp05_review_remediation.py tests/core/test_wp05_candidate_preprocessing.py tests/core/test_automl_and_evaluation.py tests/core/test_model_registry_and_prediction.py -q --tb=short -p no:cacheprovider
& $python -B -m pytest tests/core --ignore=tests/core/persistence tests/integration -q --tb=short -p no:cacheprovider
& $python -B -m pytest tests/domains/textile/test_no_retraining.py tests/domains/food_beverage/test_persistence_prediction_retraining.py tests/domains/iron_manufacturing/test_persistence_prediction_and_retraining.py -q --tb=short -p no:cacheprovider
$env:PYTHONPATH = "$PWD/src;$PWD"
& $python -B scripts/benchmark_wp05_preprocessing.py --repeats 2
```

The run-level conversion regression counts only mass, category, and target. Rechecking split geometry separately converts grouping columns and is intentionally excluded, since it serves authorized access rather than preprocessing. The benchmark counts typed conversions in public fit and transform, separately from timed repetitions and estimator training. Its traced allocation and Windows peak working-set figures are estimates/evidence at the benchmark scale; whole-process resource enforcement remains WP06.

### Matched performance measurements

Both runs used the same Windows interpreter and 60 profile/workload pairs at 1k, 10k and 100k rows. New run exit 0. Fifty-six cases completed, two legacy dense cases were skipped based on the allocation forecast, and two dense forest cases were rejected by the 64 MiB guard. CSR Ridge retained 1,003 output columns with 2,800,004 output bytes in the 100k high-cardinality case. The requested forest allocation estimate was 2,422,175,264 bytes, with no matrix allocated.

| 100k-row workload / profile | Fit median, B → C (s) | Transform median, B → C (s) | C output / traced peak (bytes) | C conversion calls, fit / transform | C serialized pair (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Low / Dummy | 0.520 → 0.709 | 0.512 → 0.703 | 0 / 5,907,708 | 2 / 2 | 1,497 |
| Low / Historical Rate | 0.986 → 0.677 | 0.900 → 0.698 | 800,000 / 5,907,908 | 2 / 2 | 1,492 |
| Low / Ridge | 0.972 → 0.829 | 0.984 → 0.916 | 2,800,004 / 7,710,694 | 2 / 2 | 2,440 |
| Low / Random Forest | 0.967 → 0.909 | 0.967 → 0.840 | 15,200,000 / 19,409,994 | 2 / 2 | 12,594 |
| High / Ridge | 0.918 → 0.827 | 0.909 → 0.845 | 2,800,004 / 7,793,846 | 2 / 2 | 40,680 |
| Missing-heavy / Ridge | 0.771 → 0.655 | 0.771 → 0.736 | 3,925,004 / 9,710,270 | 2 / 2 | 2,308 |

Serialized pair sizes and matrix shapes for the rows above match Checkpoint B. The Windows process-wide peak working set was 221,380,608 bytes. The public Dummy benchmark got slower and used additional temporary memory with typed snapshot ownership. The authorized multi-candidate flow avoids repeating that public snapshot build. These are isolated preprocessing measurements under separate runs, with variation visible also in the legacy comparator; they do not establish end-to-end speedup. The CSV includes per-case allocation estimates, estimator time, artifact size and counters.

### Remediation file scope

Production changes within this checkpoint are `core/automl/candidate_preprocessing.py`, `core/automl/candidate_bundle.py`, `core/automl/trainer.py` and `core/automl/training_registry.py`. The benchmark runner records counters. Existing Core flow, prediction and registry fixtures were adapted for the explicit override API and strict default. The new focused file is `tests/core/test_wp05_review_remediation.py`. The remaining WP05 files from Checkpoint B stay in the local diff.

### Final verification and status

- Pre-fix focused regression run on the Checkpoint B source produced 8 failures and 3 passes in 27.81 s, exit 1. The three passes established the validated R01 invariant and existing propagation of ArtifactIntegrityError and MemoryError. The preserved log lists the exact failures and conversion counts.
- Final Windows Core/Integration run excluding persistence produced **1,521 passes in 322.09 s**, exit 0. Delta from 1,494 was +27 cases: 26 focused review regressions and one extra case for the full authorized training/publish/reuse workflow. No removed, skipped or failing cases in that run.
- The three representative sector files gave **5 passed and the same 5 failed in 49.03 s**, exit 1. Exact node IDs match the original baseline. The Iron observer again recorded UNVERIFIED_CALLBACK_BLOCKED for all four Iron failures. The remaining failure is the original Textile callback block.
- Lint and format passed for all 17 changed/new Python files in the full WP05 diff. Git diff --check returned 0. The target branch is at parent cd5ae5b with local changes available for review.
- Python, core dependency versions and the OS match the Checkpoint B environment above. PostgreSQL, Linux, other dependency versions, full sector integration and industrial accuracy remain unverified.

Checkpoint C changed the following symbols: CandidatePreprocessor.fit/transform and fitted-schema validation, the private validated predictor snapshot, stable_scale, ControlledAutoMLTrainer.__init__/train/_fit_candidate, CandidateHurdleEstimator.validate_fitted_state, bundle_prediction and LocalTrainingRegistry's default reuse policy. Review regressions are in test_wp05_review_remediation.py. Existing tests changed in test_automl_and_evaluation.py, test_model_registry_and_prediction.py, test_rem03_model_usage_training_and_protocols.py, test_rem03_residual_remediation.py, test_wp03_registry_integrity.py and test_wp05_candidate_preprocessing.py. The only benchmark script changed is scripts/benchmark_wp05_preprocessing.py.
