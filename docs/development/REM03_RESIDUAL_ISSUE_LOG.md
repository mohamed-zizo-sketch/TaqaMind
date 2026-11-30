# REM-03 Residual Remediation Issue Log (REM03-R01 through REM03-R04)

- **Baseline Commit:** `cbd0d107357201fcecbe01fc3f88bf192821510f` (`feature/core/v1-integration-audit`)
- **Date:** 2026-11-30
- **Scope:** Shared Core local registries (`src/taqamind/core/`), Core interfaces (`TrainingExecutionProvenance`, shared contract/implementation fingerprint helpers), Core tests, and `ADR009`. Domain implementations and PostgreSQL migrations remain excluded.

| ID | Title | Primary File(s) | Status | Verification Summary |
|---|---|---|---|---|
| `REM03-R01` | Preserve `.pending_mutation.json` until lineage SQLite index build, `os.replace`, `fsync`, and verification finish; reject partial `register_batch` clears & handle post-replace `fsync` errors | `src/taqamind/core/lineage/record_lineage.py` | **Closed** | Proven failing before fix; verified across failure injection before/during/after build, `INCOMPLETE_BATCH_OPERATION`, `INDEX_POST_REPLACE_FSYNC_FAILED`, cache invalidation, unrelated scope continuity, and spawned reader verification |
| `REM03-R02` | Atomic `RecordUsage` multi-record batch publication with durable `.pending_usage_<op>.json` descriptor and reader/writer reconciliation under `.usage.lock` | `src/taqamind/core/splitting/split_registry.py` | **Closed** | Proven failing with Windows `spawn` `os._exit` after 1st write; verified across crash after descriptor, midway, before completion, recovery failure retry, corrupt/mismatched descriptor, leakage validation, post-exposure eval failure, and multiprocess contention |
| `REM03-R03` | Atomic/recoverable training result publication across `results/`, `executions/`, and `reuse/` using `.pending_result_<op>.json` journal and read-path consistency checks | `src/taqamind/core/automl/training_registry.py` | **Closed** | Proven failing with `os._exit` after `results/` write (`get_result` ok vs `find_reusable_result` None); verified for crash after each write (`1, 2, 3`), missing/dangling/mismatched pointers, failed-run exclusion, legacy audit readability, and concurrent race conflicts |
| `REM03-R04` | Bind all 15 `TrainingReuseKey` fields to authoritative Core sources (`TrainingIntent`, `DatasetRegistry`, `SplitManifest` + `DatasetMembershipManifest`, `LeakageValidationResult` contract, `TrainingRunResult.configuration` + policy, implementation, `ModelArtifactStorage`) and fail closed on missing provenance | `src/taqamind/core/automl/training_registry.py`, `trainer.py`, `pipeline.py`, `interfaces/candidates.py`, `interfaces/training_registry.py` | **Closed** | Proven failing with tampered `training_configuration_sha256`; verified rejection across all 15 tampered fields, `DevelopmentSplit` hash rejection, artifact tampering, missing provenance/deps, legacy reuse denial, retraining mode, and textile workflow non-regression |

## Protocol & Contract Notes

- **Lock Ordering (unchanged from ADR009):**
  1. `LocalRecordLineageRegistry`: `.family.lock` -> `.scope.lock`.
  2. `LocalEvaluationRegistry` -> `LocalRecordUsageRegistry`: `.evaluation_registry.lock` -> `.usage.lock`.
  3. `LocalTrainingRegistry`: factory-scoped `.training_registry.lock`.
- **Legacy vs New Behaviour Contract Note:**
  `LocalTrainingRegistry` previously accepted unverified dummy reuse hashes when constructed without `dataset_registry`, `lineage_registry`, `split_registry`, or `TrainingIntent`/policy/implementation provenance. It now fails closed with `RegistryConsistencyError` (`MISSING_PROVENANCE_DEPENDENCY` / `MISSING_PROVENANCE_DATA`) while keeping existing `TrainingRegistry` protocol method signatures unchanged and wiring full dependencies in `CorePlatformServices.create_local`.
