# ADR009 — Registry Integrity, Concurrency & Transactional Readiness

- **Status:** Accepted
- **Date:** 2026-11-29
- **Work Package:** REM-03 (Remediation of WP03-F01 through WP03-F06; TI-059, TI-060, TI-061)
- **Builds Upon:**
  - [ADR006 — Record Identity and Fingerprint Semantics](ADR006-record-identity-and-fingerprint-semantics.md)
  - [ADR007 — Fingerprint Versioning (`3.0.0`) and Legacy Migration Safety](ADR007-fingerprint-versioning-and-migration-safety.md)
  - [ADR008 — Prediction Observation Identity, Idempotency & Provenance](ADR008-prediction-observation-identity-and-provenance.md)

## Context

The independent WP02–WP04 engineering audit identified six critical/high registry integrity and
concurrency defects across the local Shared Core registries (`WP03-F01` through `WP03-F06`):

1. **Permanent Stale-Lock Denial of Service (`WP03-F01` / `REV007`):** `locked_path` used
   `os.open(..., O_CREAT | O_EXCL)` and removed lock files only in Python `finally:`. Abrupt
   process termination left stale lock files permanently blocking the affected scope.
2. **Unbounded Thread Lock Leak & Thread-Only Tests (`WP03-F05` / `REV008`, `REV009`, `REV012`):**
   `_THREAD_LOCKS` retained per-path `threading.Lock` objects indefinitely while registries created
   per-UUID lock files, and no real OS multiprocessing tests existed.
3. **Partial SQLite Index Divergence (`WP03-F02` / `REV014`):** `_backfill_index_if_empty`
   backfilled only when SQLite tables were completely empty (`COUNT(*) == 0`). Partial JSON/SQLite
   divergence caused `match()` to misclassify existing confirmed records as `NEW_RECORD`, silently
   duplicating historical identities.
4. **Historical Batch Split-Brain, Preflight TOCTOU & Weak Constraints (`WP03-F03` / `REV010`,
   `REV013`, `REV015`, `REV021`):** `RecordMembershipBuilder.build_and_register()` executed
   preflight `match()` outside scope locks, `register_batch()` wrote JSON files before validating
   the complete batch, unlocked readers could observe dirty writes, `atomic_write_text` lacked
   `fsync`, and SQLite lacked partial unique confirmed business key and `(record_id, version_number)`
   uniqueness constraints.
5. **Model Lifecycle Double-Fault Rollback & Unlocked Active Reads (`WP03-F04` / `REV053`,
   `REV057`):** `LocalModelRegistry.get_active()` read unlocked during transitions (transient
   zero-active window), audit logs used non-atomic `open("a")`, and double write faults during
   rollback could leave zero active models.
6. **Usage, Evaluation, Training Reuse & Protocol Gaps (`WP03-F06` / `REV017`, `REV018`, `REV035`,
   `REV049`, `REV050`, `REV051`; `TI-059`–`TI-061`):** Same-batch conflicting `usage_id` silently
   overwrote; `LocalEvaluationRegistry` used three separate locks; `LocalTrainingRegistry`
   `find_reusable_result` read unlocked and did not verify full `TrainingReuseKey` provenance or
   exclude failed runs; and `RecordMembershipBuilder` / `CorePredictionEngine` retained unsafe
   compatibility fallbacks when registries lacked batch or verified observation capabilities.

## Decision

### 1. Approved Storage Architecture & Deferred PostgreSQL Migration

- **Approved Strategy:** Harden local registries for single-host development, testing, and
  controlled local operation while keeping domain-independent protocols ready for future
  PostgreSQL adapters (PostgreSQL + SQLAlchemy Core + Psycopg 3 + Alembic + Docker Compose).
- **Artifact Storage Separation:** Raw/processed CSV files and serialized model bundles remain in
  dedicated immutable `DatasetArtifactStorage` / `ModelArtifactStorage` (never stored as database
  BLOBs).
- **Deferred Scope:** Production PostgreSQL business tables and Alembic migrations remain
  intentionally deferred until requirements and cross-module relationships across Waste Management,
  Energy Efficiency, Business Analytics & Cost Optimization, and Operations Research are finalized.

### 2. OS-Managed Concurrency & Lock Policy (`REM03-A`)

`taqamind.core.registry._concurrency.locked_path(...)` enforces:

- **Cross-Process OS Kernel Locks:**
  - **Windows:** `msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)` on byte offset `0` (`os.lseek(fd, 0,
    SEEK_SET)` before both lock and unlock).
  - **Linux / POSIX:** `fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)` and `fcntl.LOCK_UN`.
  - Lock files are opened with `O_CREAT | O_RDWR` (never `O_EXCL`) and are **never unlinked** on
    release. A persistent lock file on disk after process death never indicates an active lock; the
    OS kernel automatically releases file locks when the owning process exits or is forcibly killed.
- **Reference-Counted Thread Lock Table:**
  - Canonical paths (`os.path.normcase(os.path.abspath(lock_path))`) map to reference-counted
    `_ThreadLockEntry(lock, refcount)` entries. Entries are never evicted while another thread
    holds or waits on the same path, and are removed once `refcount == 0`, preventing unbounded
    memory growth.
- **Explicit Non-Reentrancy Policy:**
  - `locked_path` is strictly **non-reentrant** per canonical path. Nested same-thread acquisition
    of the same path fails fast with `LockReentrancyError` (subclass of `RuntimeError`) rather than
    deadlocking.
- **Granularity & Strict Lock Ordering (Deadlock Prevention):**
  - No global repository lock exists; unrelated factories and scopes operate independently.
  - Per-UUID lock files in `LocalTrainingRegistry`, `LocalEvaluationRegistry`, and
    `_LocalArtifactStore` are replaced by factory/directory-level locks.
  - Documented outer-to-inner lock ordering:
    1. `LocalRecordLineageRegistry`: `_scope_family_lock(scope)` (`.family.lock` covering all
       sibling `identity_version` subdirectories under `(factory_id, domain, process, dataset_id,
       identity_namespace)`) **before** `_scope_lock(scope)` (`.scope.lock`).
    2. `LocalEvaluationRegistry` → `LocalRecordUsageRegistry`: `.evaluation_registry.lock`
       **before** `.usage.lock`.
- **Timeout & Error Classification:**
  - Monotonic deadlines (`time.monotonic()`) govern both in-process thread acquisition and OS lock
    contention polling. Expected contention (`BlockingIOError`, Windows lock violation winerror
    33/36 or `EACCES`/`EAGAIN`/`EDEADLK`, POSIX `EACCES`/`EAGAIN`/`EWOULDBLOCK`) retries until
    `TimeoutError`; unexpected I/O errors propagate immediately.
- **Supported Filesystem Assumptions:**
  - Local POSIX/NTFS filesystems supporting advisory file locks (`msvcrt.locking` / `fcntl.flock`),
    same-directory atomic `os.replace`, and `os.fsync`. Network filesystems with broken advisory
    locking (e.g., stateless NFSv3 without working `lockd`) are unsupported for multi-host locking.

### 3. Authoritative State & Reconciliation Model (`REM03-B`)

- **Authority Definition:**
  - `LocalRecordLineageRegistry`: JSON files under `identities/`, `versions/`, `memberships/`, and
    `prediction_observations/` are authoritative; `index.sqlite3` is a derived lookup index.
  - `LocalDatasetRegistry`, `LocalModelRegistry`, `LocalSplitRegistry`, `LocalRecordUsageRegistry`,
    `LocalTrainingRegistry`, `LocalEvaluationRegistry`: JSON files are authoritative.
- **Complete Reconciliation (`inspect_scope_inventory`):**
  - Read-only inspection verifies every identity, version, membership, and SQLite row (never
    relying on aggregate counts alone), detecting: missing JSON/SQLite entries, equal-count
    divergent IDs, metadata mismatches, corrupt JSON, filename/ID mismatches, scope mismatches,
    duplicate confirmed business keys, orphan versions, duplicate version numbers, broken
    `previous_version_id` chains, invalid membership references, unsupported fingerprint versions,
    and pending mutation markers.
  - Inconsistent scopes fail closed with `RegistryConsistencyError` (structured `.diagnostics`)
    without affecting unrelated factories or scopes. No silent deletion, re-keying, or partial
    backfill is performed.
  - Hot lookup paths (`match`, `get_*`) use a lightweight stat-signature cache per verified scope
    and avoid repeated DDL/full-scan overhead while immediately re-verifying on fresh registry
    instances or external disk modification.
- **Authorized Recovery Separation:**
  - Read-only `inspect_scope_inventory(...)` never mutates disk.
  - Explicitly authorized `rebuild_scope_index(scope=..., authorized_by=..., reason=...)` validates
    authoritative JSON first (refusing to rebuild if JSON itself is invalid) and atomically builds
    a replacement `index.sqlite3` via temp file + `os.replace`.

### 4. Safe Historical Registration & Failure Recovery (`REM03-C`)

- **End-to-End Locked Registration:**
  - `RecordMembershipBuilder.build_and_register()` performs pure CSV reading, canonicalization, and
    row digest computation outside locks, then acquires `scope_registration_lock(scope)`
    (`_scope_family_lock` → `_scope_lock`) across inventory/sibling-version migration checks,
    registered artifact validation, row matching, mutation planning, and `register_batch(...)`.
- **SQLite Constraints & Durable Writes:**
  - Enforces `PRIMARY KEY` on `record_id` / `record_version_id`, partial `UNIQUE INDEX` on
    confirmed `business_key_sha256`, and `UNIQUE (record_id, version_number)`. Removes
    `INSERT OR IGNORE` so constraint violations raise `RegistryConflictError`.
  - `atomic_write_text(...)` flushes and calls `os.fsync` on temp files before `os.replace`, plus
    `fsync_directory` where supported by the host OS.
  - Validates `RecordVersion.source_dataset_revision_id` against `DatasetRegistry` when configured.
- **Recovery Strategy & Explicit Non-ACID Honesty:**
  - Before writing any mutation in `register_batch` / `register_identity` / `register_version`, a
    durable `.pending_mutation.json` marker is written.
  - In-process exceptions trigger SQLite rollback and resilient reverse unlink of all created JSON
    files; if rollback completes cleanly, the marker is removed and the prior valid state is
    preserved.
  - If rollback itself fails or the process terminates abruptly mid-commit, `.pending_mutation.json`
    remains on disk and blocks all authoritative reads and writes in that scope with
    `RegistryConsistencyError("REGISTRY_RECOVERY_REQUIRED: ...")` until explicit authorized
    recovery.
  - **Honest Limitation:** JSON files + SQLite cannot provide true cross-resource crash-atomic
    ACID transactions; full multi-table ACID atomicity is deferred to PostgreSQL adapters.

### 5. Model Lifecycle, Record Usage & Training Reuse Integrity (`REM03-D`, `REM03-E`, `REM03-F`)

- **`LocalModelRegistry` (`REM03-D`):**
  - Locks `get`, `get_active`, `list_versions`, and `transition` under `ModelScope`'s
    `registry.lock` (eliminating transient zero-active-model reads).
  - Writes `transitions.jsonl` atomically via `atomic_write_text` (never raw append).
  - Writes `.pending_transition.json` before mutating files; on fault, restores the previous active
    model **first**, independently restores any other modified files, removes the marker on clean
    rollback, or retains `.pending_transition.json` to fail closed with
    `MODEL_REGISTRY_RECOVERY_REQUIRED` if recovery is incomplete.
- **`LocalRecordUsageRegistry` & `LocalEvaluationRegistry` (`REM03-E`):**
  - Detects conflicting duplicate `usage_id` entries within a single batch and across disk, locks
    `get_history(...)`, and raises `RegistryConsistencyError` on corrupt usage files rather than
    treating missing/corrupt history as unexposed.
  - `LocalEvaluationRegistry` consolidates to a single factory-level `.evaluation_registry.lock`,
    persists conservative `PROTECTED_TEST` usage **before** writing the exposed marker (so a failed
    marker write or failed evaluation never erases exposure evidence), and binds
    `FinalEvaluationResult` (`split_id`, `selection_id`, `execution_id`) to its reservation.
- **`LocalTrainingRegistry` (`REM03-F`):**
  - Serializes `register_intent`, `register_result`, `find_reusable_result`, and `get_result` under
    a factory-level `.training_registry.lock`.
  - Validates `TrainingReuseKey` against `TrainingRunResult` provenance and (when `model_storage`
    is wired) verifies candidate model artifact integrity.
  - Rejects conflicting `execution_id` bindings across runs, stores full `TrainingReuseKey`
    metadata in reuse pointers (failing closed on missing/corrupt metadata), and never returns
    incomplete or all-failed training runs from `find_reusable_result(...)`.

### 6. Unified Registry Trust Protocols & PostgreSQL Readiness (`REM03-G`)

- Added domain-independent protocols in `taqamind.core.interfaces.dataset_registry`:
  - `RegistryConsistencyError`
  - `AuthoritativeBatchLineageRegistry`
  - `PredictionObservationRegistry`
- Removed unsafe compatibility fallbacks in `RecordMembershipBuilder` (no per-record write loop
  fallback when `register_batch` is missing; no unverified `register_prediction_observations` call
  when `verified_registration` is missing) and `CorePredictionEngine` (fails closed on registries
  lacking verified observation persistence/retrieval).
- **Trust Boundary Honesty (`TI-059`):** `VerifiedPredictionFrame` and
  `VerifiedObservationRegistration` use module-private sentinel tokens to protect trusted
  application workflows against accidental misuse; they are **not** cryptographic authentication
  and do not defend against malicious code executing inside the same Python process.
- **Future PostgreSQL Adapter Obligations:** Any future PostgreSQL implementation must satisfy
  `DatasetRegistry`, `AuthoritativeBatchLineageRegistry`, `PredictionObservationRegistry`,
  `ModelRegistry`, `SplitRegistry`, `RecordUsageRegistry`, `TrainingRegistry`, and
  `EvaluationRegistry` using true SQL transactions (`SELECT ... FOR UPDATE` / serializable or
  row-level locking + DB unique constraints) for cross-entity atomicity across identities,
  versions, memberships, model transitions, exposure tracking, and training reuse.

## Consequences

- Stale lock DoS, unbounded thread lock leaks, partial JSON/SQLite silent duplication, historical
  preflight TOCTOU, unlocked model transition zero-active windows, same-batch usage overwrite, and
  unsafe registry fallbacks are closed fail-closed in the local Shared Core registries.
- Legacy fingerprint formats (`1.0.0`, `2.0.0`) and legacy persisted prediction observations remain
  readable and non-destructively preserved without silent migration.
- Domain modules (`textile`, `iron_manufacturing`, `food_beverage`) remain untouched in REM-03 and
  will adopt the unified Core registry protocols during WP10.

### 7. Residual REM-03 Remediation (`REM03-R01` through `REM03-R04`)

Implemented on top of commit `cbd0d10` (`2026-11-30`):

- **`REM03-R01` — Lineage Index Recovery (`src/taqamind/core/lineage/record_lineage.py`):**
  - `rebuild_scope_index(...)` invalidates `_verified_scopes` on entry, validates the pending
    marker payload BEFORE touching the index, retains `.pending_mutation.json` across index
    construction, `os.replace`, `fsync_directory`, and pre-clear SQLite/JSON verification, and
    unlinks `.pending_mutation.json` only after verification passes cleanly. If the directory
    flush or final verification fails after removal, it reinstates the original marker for retry.
  - `clear_pending_marker=True` rejects corrupt markers, `status="rollback_incomplete"`, and
    partial multi-file `register_batch` markers where some planned JSON files exist on disk while
    others are absent (`INCOMPLETE_BATCH_OPERATION`), because an SQLite rebuild cannot synthesize
    missing authoritative JSON files.
  - Post-`os.replace` `fsync_directory` `OSError` invalidates caches, retains/writes the pending
    marker (`reconciliation_required`), and raises `RegistryConsistencyError`.
  - **Windows Durability Limitation:** Windows NTFS does not support POSIX directory `fsync`
    (`fsync_directory` is a documented no-op on Windows), and SQLite index replacement + JSON file
    publication remain non-ACID across separate files; full cross-entity ACID durability awaits
    PostgreSQL adapters.
- **`REM03-R02` — Atomic `RecordUsage` Batch Publication (`src/taqamind/core/splitting/split_registry.py`):**
  - `LocalRecordUsageRegistry.record_usage(...)` validates the entire batch against scope, intra-batch
    conflicts, and existing disk records BEFORE any write, writes a validated
    `.pending_usage_<operation_id>.json` descriptor via `write_marker_text` before the first record
    write, writes individual `{usage_id}.json` files atomically, verifies completeness, and unlinks the
    descriptor only after verification succeeds (holding `.usage.lock`). If a write raises after
    the replacement is visible, the descriptor remains available for recovery.
  - Both `record_usage(...)` and `get_history(...)` reconcile any pending `.pending_usage_*.json`
    descriptor under `.usage.lock`, completing compatible batches idempotently or failing closed
    with `RegistryConsistencyError` (`USAGE_RECOVERY_FAILED` / `USAGE_RECOVERY_CONFLICT`) while
    retaining corrupt or conflicting descriptors. Evaluation (`mark_test_exposed`) and partition
    readers continue persisting usage before opening partition streams.
- **`REM03-R03` — Training Result Publication Consistency (`src/taqamind/core/automl/training_registry.py`):**
  - `LocalTrainingRegistry` writes a durable `.pending_result_<operation_id>.json` journal before
    publishing `results/{training_run_id}.json`, `executions/{execution_id}.json` (with
    `reuse_fingerprint`), and `reuse/{fingerprint}.json`, verifies all three artifacts mutually
    before unlinking the journal, and reconciles pending journals on `register_intent`,
    `register_result`, `get_result`, and `find_reusable_result` under `.training_registry.lock`.
    If a write raises after the replacement is visible, the journal remains available for recovery.
  - All read paths reject missing/dangling pointers (`INCOMPLETE_TRAINING_PUBLICATION`) and
    cross-file ID mismatches with `RegistryConsistencyError`. All-candidates-failed runs remain
    readable via `get_result(...)` and non-reusable (`None`) via `find_reusable_result(...)`.
  - Compatible historical pre-journal triples (`results/`, `executions/` without
    `reuse_fingerprint`, `reuse/`) remain readable for audit via `get_result(...)`, while
    `find_reusable_result(...)` requires full authoritative provenance and fails closed otherwise.
- **`REM03-R04` — Binding `TrainingReuseKey` to Authoritative Sources (`src/taqamind/core/automl/training_registry.py`, `trainer.py`, `pipeline.py`, `interfaces/`):**
  - Added shared canonical `calculate_contract_fingerprint` and
    `calculate_core_implementation_fingerprint` in `taqamind.core.interfaces.training_registry` and
    `TrainingExecutionProvenance` on `TrainingRunResult` (populated by `ControlledAutoMLTrainer`).
  - `LocalTrainingRegistry` accepts `dataset_registry`, `lineage_registry`, `split_registry`, and
    optional `model_registry` (wired automatically in `CorePlatformServices.create_local`) and
    validates all 15 `TrainingReuseKey` fields against `TrainingIntent` (+ optional
    `.provenance.json`), `DatasetArtifact`, `SplitManifest` + `DatasetMembershipManifest` (via
    `calculate_split_fingerprint(manifest, membership)` — never hashing `DevelopmentSplit`),
    `LeakageValidationResult.readiness.contract`, recomputed
    `calculate_training_configuration_fingerprint(result.configuration, policy)`,
    `implementation_sha256`, and `model_storage.open_verified(...)`. Missing dependencies or
    unprovable provenance fail closed with `RegistryConsistencyError`.
