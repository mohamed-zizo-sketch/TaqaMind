# ADR008 — Prediction Observation Identity, Idempotency & Provenance

- **Status:** Accepted
- **Date:** 2026-11-29
- **Work Package:** REM-02 (Remediation of WP02-F04 and WP02-F05)
- **Builds Upon:**
  - [ADR006 — Record Identity and Fingerprint Semantics](ADR006-record-identity-and-fingerprint-semantics.md)
  - [ADR007 — Fingerprint Versioning (`3.0.0`) and Legacy Migration Safety](ADR007-fingerprint-versioning-and-migration-safety.md)

## Context

Following the independent WP02–WP04 audit and completion of REM-01 (commit `d20dcfa`), two
high-severity prediction observation integrity defects remained open:

1. **`WP02-F04` — Non-Idempotent Observation Retry & Unvalidated Observation Batches:**
   - `PredictionObservation.observation_id` defaulted to random `uuid4()`. Re-running
     `RecordMembershipBuilder.resolve_prediction_observations()` on the same immutable prediction
     dataset revision generated new random UUIDs and failed inside
     `LocalRecordLineageRegistry.register_prediction_observations()` with
     `RegistryConflictError: Conflicting prediction observation batch for existing dataset revision.`
   - `PredictionObservationBatch` had no `@model_validator`, allowing mixed scopes, mismatched
     dataset revisions, duplicate observation IDs, duplicate row positions, or non-contiguous row
     coverage.

2. **`WP02-F05` — Unverified Cached Observations, Incomplete Resolution Guards & Row Misalignment:**
   - `CorePredictionEngine.predict()` reused persisted `PredictionObservationBatch` entries
     solely by `(scope, dataset_revision_id)` without verifying artifact integrity, schema,
     business key fingerprints, prediction input fingerprints, fingerprint versions, or
     `DatasetRegistry` revision provenance.
   - `CorePredictionEngine.predict()` aligned estimator outputs `y_pred` and rate denominators by
     tuple index `enumerate(obs_batch.observations)` instead of physical `obs.row_position`,
     risking silent output-to-row corruption when observations were shuffled or when DataFrames
     had non-default indices.
   - `CorePredictionEngine` hardcoded `identity_version="1.0.0"` on `RecordScope` and omitted
     structured warnings when `UNVERIFIED`, `AMBIGUOUS`, or `MIGRATION_REQUIRED` observations were
     scored.

## Decision

### 1. Four-Layer Separation of Concerns

TaqaMind enforces strict separation among four distinct entities:

1. **Historical Record Identity (`RecordIdentity` / `RecordVersion`):**
   - Represents an actual historical production record and its observed ground-truth versions.
2. **Prediction Observation (`PredictionObservation` / `PredictionObservationBatch`):**
   - Represents one validated pre-production input row within a specific immutable prediction
     dataset revision and authoritative `RecordScope`. Independent of model selection.
3. **Prediction Execution (`PipelineContext` + active `ModelVersion`):**
   - Represents inference performed using a specific registered active model version and
     execution configuration. Never triggers model retraining.
4. **Prediction Result (`RecordPrediction` / `PredictionBatchResult`):**
   - Represents the estimator outputs and derived rates produced by one prediction execution.
   - Reusing verified prediction observations never implies reusing prediction results; a new
     active model may score the same observation batch and produce a distinct result bound to the
     new model version.

### 2. Deterministic Observation Identity (UUIDv5)

Every newly resolved prediction observation derives a deterministic RFC 4122 **UUIDv5** via
`calculate_prediction_observation_id(...)` in `taqamind.core.interfaces.lineage`:

- **Versioned Namespace UUID (`PREDICTION_OBSERVATION_NAMESPACE_UUID`):**
  ```python
  uuid5(NAMESPACE_URL, "https://taqamind.ai/namespaces/prediction-observation/v1")
  ```
- **Observation Identity Specification Version:** `PREDICTION_OBSERVATION_ID_VERSION = "1.0.0"`.
- **Canonical JSON Identity Payload** (serialized with `sort_keys=True`, `separators=(",", ":")`,
  `ensure_ascii=False`, `allow_nan=False` — never delimiter concatenation):
  ```json
  {
    "dataset_id": "<scope.dataset_id>",
    "domain": "<scope.domain>",
    "factory_id": "<str(scope.factory_id)>",
    "identity_namespace": "<scope.identity_namespace>",
    "identity_version": "<scope.identity_version>",
    "observation_id_version": "1.0.0",
    "prediction_dataset_revision_id": "<str(prediction_dataset_revision_id)>",
    "prediction_fingerprint_version": "<3.0.0>",
    "prediction_input_sha256": "<64-char-hex-sha256>",
    "process": "<scope.process>",
    "row_position": 0
  }
  ```
- **Explicitly Excluded:** `model_version_id`, estimator outputs, runtime timestamps, random
  `execution_id`s, mutable `resolution_status`, `known_record_id`, and `reason`.
- **Legacy Preservation:** Existing persisted historical observation IDs are never rewritten on
  load. Persisted observations whose `observation_id` or `prediction_fingerprint_version` cannot
  be verified against the deterministic V3 specification fail closed and require explicit review.

### 3. Batch Structural Invariants vs. Artifact-Level Provenance

- **Contract Boundary (`PredictionObservationBatch` `@model_validator`):**
  - Every observation matches `batch.scope` and `batch.prediction_dataset_revision_id`.
  - All `observation_id` values are unique.
  - All `row_position` values are non-negative, unique, and form a contiguous set `0..N-1`
    (independent of tuple ordering, so equivalent shuffled batches remain structurally valid).
- **Artifact Boundary (`PredictionObservationBatch.validate_artifact(artifact)`):**
  - Rejects `DatasetState.RAW` and empty prediction artifacts.
  - Rejects empty observation batches for non-empty artifacts.
  - Verifies factory ownership, scope `(factory_id, domain, process, dataset_id)`,
    `revision_id`, and exact `row_count` coverage `0..row_count - 1`.

### 4. Idempotent Registration, Verified Provenance Boundary & Immutable Resolution Snapshots

- `LocalRecordLineageRegistry.register_prediction_observations(scope=scope, batch=batch, verified_registration=...)`
  enforces a fail-closed persistence boundary:
  1. Requires an authoritative `DatasetRegistry` (fails closed with `DATASET_REGISTRY_REQUIRED`
     when missing).
  2. Verifies `batch.validate_artifact(registered_artifact)` against the authoritative registered
     dataset revision.
  3. Validates complete authoritative V3 metadata (`prediction_fingerprint_version == "3.0.0"`),
     deterministic UUIDv5 `observation_id`s, contiguous row coverage, and referential integrity of
     every `KNOWN_HISTORICAL` observation before writing any file.
  4. Requires a sealed `VerifiedObservationRegistration` proof issued by `RecordMembershipBuilder`
     bound to the exact `(scope, registered_artifact, batch, artifact_content_sha256)`. Direct
     registry callers cannot establish trusted prediction provenance using arbitrary or fabricated
     batches, even if those batches carry syntactically valid deterministic UUIDv5 identifiers.
- Deserialization (`get_prediction_observations`, `PredictionObservation`, and
  `PredictionObservationBatch`) remains distinct from authoritative registration: legacy persisted
  observation batches remain readable without silently rewriting their `observation_id`s, but
  cannot be silently reused as trusted V3 retry or cached inference results.
- When an observation batch already exists for `(scope, prediction_dataset_revision_id)`:
  - The existing persisted batch is validated against the registered artifact, V3 fingerprint
    metadata, deterministic UUIDv5 IDs, and `KNOWN_HISTORICAL` historical references before it can
    be returned as a trusted retry result. Incompatible legacy or tampered existing batches raise
    `RegistryConflictError`.
  - Authoritative provenance is compared per `row_position` (order-independent): `scope`,
    `prediction_dataset_revision_id`, `row_position`, `observation_id`, `business_key_sha256`,
    `prediction_input_sha256`, and `prediction_fingerprint_version`.
  - **Exact retry:** Returns the existing persisted batch without rewriting disk files and without
    increasing stored observation counts.
  - **Immutable resolution snapshot:** If historical lineage has evolved since the observation was
    first recorded (e.g., a record that was `NEW_OBSERVATION_CANDIDATE` later appeared in
    historical training lineage), an exact retry preserves the original persisted resolution
    snapshot rather than silently mutating historical observation records. Explicit re-resolution
    remains a separate future workflow.
  - **Conflicting inputs or legacy/unverifiable versions:** Raises `RegistryConflictError`
    fail-closed without modifying persisted observations or historical lineage.

### 5. Sealed Verified Frames, Dataset Registry Enforcement & Cached Provenance Verification

- **No Unverified DataFrame Bypass (`REM02-F01`):**
  - Public `RecordMembershipBuilder.resolve_prediction_observations(...)` and
    `RecordMembershipBuilder.verify_prediction_observations(...)` do **not** accept arbitrary
    caller-supplied `pd.DataFrame` objects. They always verify the registered dataset artifact and
    read bounded verified CSV bytes directly via `DatasetArtifactStorage.open_verified(...)`.
  - To preserve a single verified CSV read inside `CorePredictionEngine.predict()`,
    `RecordMembershipBuilder.load_verified_prediction_frame(...)` returns a sealed
    `VerifiedPredictionFrame` (guarded by a module-private sentinel token, bound to the exact
    `(storage, scope, registered_artifact, contract)` tuple, and capturing an isolated deep copy
    of the DataFrame). `VerifiedPredictionFrame.to_dataframe()` returns a fresh deep copy so
    downstream transformations or mutations cannot alter the verified snapshot or pair a frame
    from artifact A with metadata from artifact B.
- **Authoritative Dataset Registration Boundary (`REM02-F03`):**
  - `CorePredictionEngine`, `RecordMembershipBuilder.resolve_prediction_observations(...)`,
    `RecordMembershipBuilder.verify_prediction_observations(...)`, and
    `LocalRecordLineageRegistry.register_prediction_observations(...)` fail closed with
    `DATASET_REGISTRY_REQUIRED` when no authoritative `DatasetRegistry` is configured.
  - Artifact metadata (`factory_id`, `domain`, `process`, `dataset_id`, `task_id`,
    `contract_version`, `task_version`, `target_version`, `state`, `row_count`, `columns`) and
    `ArtifactReference` (`artifact_id`, `content_sha256`, `size_bytes`, `format`, `factory_id`)
    are verified against `DatasetRegistry.get(...)`.
  - **Known Limitation (`DatasetMetadata.purpose`):** `DatasetMetadata` does not currently persist
    a `DatasetPurpose` field. TaqaMind does not invent or silently infer persisted purpose
    metadata; instead, prediction paths enforce `PipelineContext.purpose == DatasetPurpose.PREDICTION`,
    reject target and prediction-unavailable columns against `DatasetContract`, and fail closed if
    the registered dataset revision already has a historical `DatasetMembershipManifest` in the
    authoritative lineage registry.
  - **Explicit Standalone Non-Persistent Mode:**
    `RecordMembershipBuilder.resolve_prediction_observations_standalone(...)` provides an explicitly
    selected non-persistent computation path when no `DatasetRegistry` is wired. It reads verified
    artifact bytes from storage, computes read-only V3 observations, never writes observation or
    historical files, never reuses cached observations, and never issues a
    `VerifiedObservationRegistration`.
- **Cached Observation Verification (`REM02-F02`):**
  - Before `CorePredictionEngine.predict()` reuses any persisted `PredictionObservationBatch`,
    `RecordMembershipBuilder._verify_prediction_observations_from_frame(...)` verifies:
    - Factory ownership, scope, `DatasetPurpose.PREDICTION`, registered revision provenance,
      contract/task/target versions, and bounded verified artifact bytes (one $O(N)$ pass, single
      CSV read).
    - Recomputed V3 `business_key_sha256`, `prediction_input_sha256`, deterministic UUIDv5
      `observation_id`, and `prediction_fingerprint_version == "3.0.0"`.
    - **Referential integrity of every `KNOWN_HISTORICAL` observation** via $O(1)$
      `get_identity(scope, known_record_id)` + indexed `get_versions(scope, known_record_id)`
      (no per-row full scope inventory scan): verifies identity existence, exact `RecordScope` and
      factory ownership, `CONFIRMED` / `eligible_for_automatic_matching`, exact
      `business_key_sha256` equality, V3 business key version/format (`3.0.0` / `CANONICAL_V3`),
      and non-empty V3 historical version provenance.
    - Non-`KNOWN_HISTORICAL` snapshots (such as `NEW_OBSERVATION_CANDIDATE`) are preserved
      immutably and are **not** automatically re-resolved when historical lineage later evolves.
  - **Security Boundary Clarification:** Referential integrity verification guarantees that every
    exposed `known_record_id` points to a real, confirmed, scope-bound V3 historical identity with
    matching verified business key digest. It is **not** cryptographic authentication (MAC/HMAC or
    digital signature) of all persisted snapshot fields on an untrusted filesystem; for example,
    re-writing a persisted `KNOWN_HISTORICAL` row to `NEW_OBSERVATION_CANDIDATE` with
    `known_record_id=None` on a compromised local disk remains outside local JSON storage's threat
    model until signed/DB-backed storage is introduced.

### 6. Historical Identity Resolution Mapping

- `KNOWN_HISTORICAL` is emitted **only** when a confirmed historical `RecordIdentity` matches in
  the exact `RecordScope` with exact `business_key_sha256` equality and verified `3.0.0` /
  `CANONICAL_V3` business key and content fingerprint metadata (and passes authoritative
  referential verification).
- Malformed or inconsistent match responses from custom registries (e.g., `matched_version=None`,
  mismatched `scope`, wrong factory, non-confirmed identity, or unequal `business_key_sha256`)
  fail closed with `MALFORMED_REGISTRY_MATCH` before persistence or scoring.
- `NEW_OBSERVATION_CANDIDATE` never creates historical `RecordIdentity`, `RecordVersion`, or
  `DatasetMembershipManifest` entries.
- `UNVERIFIED`, `AMBIGUOUS`, and `MIGRATION_REQUIRED` require an explicit `reason` and **never**
  expose `known_record_id`. `MIGRATION_REQUIRED` is never converted to `KNOWN_HISTORICAL`.

### 7. Physical Row Alignment in `CorePredictionEngine`

- `CorePredictionEngine.predict()` indexes observations strictly by `obs.row_position` in an
  $O(N)$ dictionary (`row_position -> PredictionObservation`), validates exact contiguous coverage
  `0..len(df)-1` with no duplicates, gaps, or out-of-range positions, and validates that estimator
  output `y_pred` is 1-D with `len(y_pred) == len(df)`.
- Predictions are emitted in physical row order `0..len(df)-1`, pairing each `obs_by_pos[row_pos]`
  with `y_pred[row_pos]` and positional NumPy `denom_series[row_pos]` (immune to shuffled
  observation collections and non-default DataFrame index labels).
- Reviewable observation identity statuses (`UNVERIFIED`, `AMBIGUOUS`, `MIGRATION_REQUIRED`)
  attach structured warnings to `RecordPrediction.warnings`.

### 8. Registry Concurrency Limitations, Domain Impact & Deferred Scope

- **Concurrency Limitations (REM-03):** `register_prediction_observations` uses the existing
  `locked_path(self._scope_lock(scope))` and `atomic_write_text` primitives. Full OS-managed
  multi-process file locking, crash-safe fsync/reconciliation, and PostgreSQL registry migrations
  remain explicitly scoped to **REM-03**.
- **Domain Integration Implications (WP10):** Textile, Iron Manufacturing, Food & Beverage, and
  future domain adapters that construct or persist prediction observations must migrate to
  deterministic UUIDv5 observation IDs, V3 fingerprints, cached provenance verification, and
  `row_position` alignment during WP10 (tracked via Team Integration Register entries `TI-042+`).
- **Deferred WP08 Responsibilities:** Prediction-result caching, complete prediction cache keys
  binding model version + execution configuration + observation digest, model bundle lifecycle
  hardening, and production serving deployment remain scoped to **WP08**.

## Consequences

- Re-running prediction observation resolution or inference on an immutable prediction revision is
  fully idempotent and preserves historical resolution snapshots.
- Tampered, stale, cross-scope, or legacy unversioned cached observation batches fail closed before
  scoring.
- Shuffled observation collections and non-default DataFrame indices can no longer silently
  misalign estimator predictions or derived rates.
