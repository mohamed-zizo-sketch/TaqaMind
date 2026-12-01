# Persistent Model Lifecycle Management

WP08 implements Shared Core persistent model lifecycle management on top of the WP06 training registry and WP07 protected evaluation authority. Sector adapters (`CIR-TEXTILE-004`, `CIR-IRON-005`, `CIR-FB-002`) remain out of scope for WP08 and are deferred to WP10.

## 1. Authority Boundaries

- **Training authority (`LocalTrainingRegistry`)**: Owns `TrainingIntent`, `AcceptancePolicy`, and `TrainingRunResult`. Exposes `get_authoritative_training_source(factory_id=..., training_run_id=...)` so downstream lifecycle validation resolves the stored run, intent, and policy strictly from authoritative storage rather than caller claims.
- **Evaluation authority (`LocalEvaluationRegistry`)**: Owns completed protected evaluation records, exposure receipts, and active-comparison metrics (`AuthoritativeEvaluationReader.get_authoritative_evaluation`). Legacy `get_evaluation` remains readable for historical compatibility only and never grants promotion authority.
- **Artifact custody (`LocalModelArtifactStorage`)**: Owns immutable fitted model payloads and verifies byte length and SHA-256 digests via `open_verified`.
- **Lifecycle authority (`LocalModelRegistry`)**: Owns candidate registration, validation state attachment (`apply_evaluation`), atomic transitions (`FIRST_ACTIVATION`, `PROMOTION`, `ROLLBACK`, `ARCHIVE`, `REJECT`), generation counters, immutable event logs, idempotency receipts, scope index state, and explicit recovery (`reconcile_scope`).

## 2. Registration Invariants and Monotonic Version Numbering

1. Every registration runs under the scope lock and requires a unique `model_version_id` within the scope.
2. `scope_index.json` tracks authoritative per-scope metadata (`scope`, `highest_version_number`, `last_event_sequence`, `activated_version_ids`, and `updated_at`).
3. New registrations enforce strictly monotonically increasing `version_number` (`version.version_number > highest_version_number`). Version numbers are never reused, even after interrupted registrations or rejections.
4. `register_candidate` writes a durable pending journal (`.pending_registration.json`), atomically writes the version entry file (`versions/<model_version_id>.json`), updates `scope_index.json` (and `active_pointer.json` on first initialization), and removes the pending journal.
5. If a crash interrupts registration, the scope enters a recoverable pending state; `reconcile_scope` completes or rolls back the registration according to whether the version entry was durably written, preserving monotonic version numbers across restarts.

## 3. Active Generation and Compare-and-Swap Transitions

- Each `FIRST_ACTIVATION`, `PROMOTION`, or `ROLLBACK` increments the scope `active_generation` counter monotonically (starting at generation `1` on first activation).
- Transition callers must supply `expected_active_model_version_id` matching the current active state (`None` strictly for `FIRST_ACTIVATION`).
- `PROMOTION` transitions additionally bind the source `FinalEvaluationResult` and `PromotionComparison` to the exact live `active_generation` at evaluation time. Any intermediate activation, promotion, or rollback invalidates stale evaluations with `RegistryConflictError` (`Stale active generation`).
- `ARCHIVE` and `REJECT` transitions target non-active entries without mutating the active pointer unless rejecting/archiving rules forbid active demotion.

## 4. Protected Evaluation Binding (`apply_evaluation`)

`apply_evaluation` enforces end-to-end provenance binding before transitioning an entry to `VALIDATED`:

1. **Candidate model artifact verification**: Verifies the candidate artifact via `open_verified` on `LocalModelArtifactStorage` so corrupted or missing artifact payloads fail before validation is recorded.
2. **Authoritative evaluation resolution**: Re-fetches the completed proof from `AuthoritativeEvaluationReader.get_authoritative_evaluation` and rejects unverified, incomplete, or mismatched scope/target evaluations.
3. **Training and selection provenance verification**: Resolves `(TrainingRunResult, TrainingIntent, AcceptancePolicy)` via `get_authoritative_training_source`, checks `eligible_for_promotion` / `best_challenger`, exact candidate configuration (`candidate_id`, role, model family, artifact SHA-256), matching provenance digests (`intent`, `policy`, `contract`, `training_run`), and matching `training_run_id`.
4. **Canonical promotion comparison verification**: When promoting over an active model, `_comparisons_match` enforces exact canonical equality across `PromotionComparison` fields (`scope`, `active_model_version_id`, `challenger_model_version_id`, `evaluation_dataset_revision_id`, `evaluation_record_ids`, `metric`, `active_mae`, `challenger_mae`, and `minimum_improvement_pct`) with zero tolerance epsilon drift. Exact zero `active_mae` leaves `improvement_pct` as `None` (`passes is False`) and cannot authorize `PROMOTION`.

## 5. Single Transition Commit Point (`target_path`)

1. All preflight checks, provenance checks, and artifact verification happen **before** writing `.pending_transition.json`; previous-active archival (`versions/<prev_id>.json`) executes before writing the new target version entry (`target_path`).
2. Writing the updated active status to `target_path` is the **single irreversible commit point** for an active-state transition:
   - Faults occurring before `target_path` is durably written leave the pending transaction eligible for clean **rollback** during `reconcile_scope`.
   - Once `target_path` is durably written, `LocalModelRegistry` never silently restores old in-memory metadata on subsequent `active_pointer.json`, `events/`, `requests/`, `scope_index.json`, or journal cleanup failures; `reconcile_scope` deterministically **rolls forward** all remaining pointer, archive, index, event, and request receipt artifacts to match the committed `target_path`.
3. Contradictory on-disk state (such as `active_pointer.json` pointing to a retired entry without a matching recoverable transaction, or corrupt/mismatched journal records) fails closed with `RegistryConsistencyError` without overwriting authoritative history.

## 6. Recovery State Machine (`reconcile_scope`)

`reconcile_scope` inspects disk state under the scope lock and classifies each scope into one of five explicit states:

1. **Legacy uninitialized**: No versions, pointer, events, or legacy log exist; reports clean zero state (`legacy_initialized=False`, `active_generation=0`).
2. **Pending registration or pending transition**: Recovers `.pending_registration.json` or `.pending_transition.json` deterministically (`rolled_forward` vs `rolled_back`), updating `ScopeReconciliationReport` (`recovered_pending_transition`, `pending_outcome`, `recovered_pending_registration`, `registration_outcome`).
3. **Legacy initialized (missing pointer or index)**: Reconstructs `active_pointer.json` and/or `scope_index.json` when historical version entries, `events/*.json`, or validated legacy `transitions.jsonl` records prove consistent history, preserving `active_generation` and setting `pointer_repaired` / `index_repaired`.
4. **Valid steady state**: Verifies active pointer consistency with `scope_index.json` and version status in `O(1)` without scanning all historical event files on ordinary transitions or reads.
5. **Corrupt or contradictory state**: Fails closed (`RegistryConsistencyError`) without repairing conflicting facts or inferring `active_generation` from raw legacy line counts.

Read/mutation paths (`get_active`, `get_active_snapshot`, `transition`) fail closed with `MODEL_REGISTRY_RECOVERY_REQUIRED` whenever unresolved recovery markers (`.pending_transition.json`, `.pending_registration.json`) or missing pointer/index on an initialized scope are detected.

## 7. Idempotency and Event-Bound Receipts

- Every transition writes an immutable sequence-numbered event record (`events/<seq>_<transition_id>.json`) and a keyed idempotency receipt (`requests/<request_id>.json` binding the scope, `request_id`, action, and canonical `request_sha256`) before clearing the pending journal.
- Replay requests validate the receipt against the referenced immutable event (`sequence_number`, `transition_id`, `request_sha256`, target version, and bound evaluation/artifact identities). Missing, altered, or mismatched event records cause replay to fail closed with `RegistryConsistencyError`.

## 8. Historical Migration and Rollback Rules

- Pre-WP08 scopes with legacy `transitions.jsonl` logs remain readable through `_read_legacy_transitions_unlocked`, which continues to inspect legacy records alongside modern `events/*.json` even after post-WP08 transitions have occurred.
- Malformed or truncated lines in `transitions.jsonl` fail closed rather than being skipped or treated as uninitialized.
- Historical rollback (`ROLLBACK` targeting a previously active legacy-era model):
  - Succeeds only if consistent transition history establishes prior activation, its persisted historical evaluation is readable via legacy `get_evaluation`, is marked `ACCEPTED`, and its target model artifact passes `open_verified`.
  - Fails closed if historical evaluation evidence is missing, rejected, unverified, or contradicts transition logs.
- Legacy `get_evaluation` records may authorize restoring a previously validated historical version via `ROLLBACK`, but **never** authorize new forward `PROMOTION`.

## 9. Lock Ordering and Zero-Refit Prediction Snapshots

- Scope mutations acquire the scope file lock (`<scope>.lock`), verify storage/evaluation authorities using point reads under the lock without holding nested training/evaluation write locks, and execute atomic temp-file writes followed by OS replace and parent directory flush.
- `get_active_snapshot` reads `active_pointer.json`, resolves the active `ModelRegistryEntry`, builds `ActiveModelSnapshot` (`entry`, `active_generation`, and `activation_id`), and requires **zero** model `fit()` or protected-evaluation calls across registration, validation, transition, recovery, and prediction snapshot resolution.

## 10. File-Operation Scaling and Complexity Bounds

Steady-state lifecycle operations eliminate full-directory scans (`versions/*.json` and `events/*.json`, `iter_json = 0`), performing a constant number of direct file reads and writes. However, because `scope_index.json` stores `activated_version_ids` (`K` distinct historically activated model UUIDs in the scope), index serialization/parsing cost and index byte size scale linearly with `K` (`O(K)`), and artifact verification (`open_verified`) scales linearly with model artifact byte size:

| Operation | Directory Scans | File Ops & Scaling Profile |
| --- | --- | --- |
| `get_active_state` / `get_active_snapshot` | `0` | Constant direct file reads (`active_pointer.json`, `scope_index.json`, active entry); `scope_index.json` parse/memory scales as `O(K)`. |
| `register_candidate` | `0` | Constant direct reads/writes (`.pending_registration.json`, entry file, `scope_index.json`) plus `open_verified` on target artifact bytes; `scope_index.json` JSON I/O scales as `O(K)`. |
| `transition` (activation / promotion / rollback) | `0` | Constant direct reads/writes via `active_pointer.json`, `scope_index.json`, `requests/<request_id>.json`, and `open_verified` on target/active artifact bytes; `scope_index.json` JSON I/O scales as `O(K)`. |
| `reconcile_scope` (explicit audit / missing pointer or index repair) | `O(V + E)` | Intentionally scans `versions/`, `events/`, and `transitions.jsonl` when explicit full recovery is requested; fails closed without overwriting corrupt/contradictory `scope_index.json` or coexisting pending markers. |
| `list_versions` / `list_transitions` | `O(V)` / `O(E)` | Full audit enumeration endpoints. |

## 11. Scope Boundaries and Remaining Limitations

- **Single-host development storage**: Persistence and locking rely on local Windows NTFS filesystem semantics exercised during WP08 verification. Linux POSIX advisory locking (`fcntl`) and durability behavior have not been executed on this workstation.
- **Not multi-node or database-backed**: `LocalModelRegistry` does not provide cross-host consensus, network replication, or SQL/PostgreSQL ACID storage. Production multi-worker deployment remains gated on dedicated database-backed infrastructure hardening.
- **Threat model boundaries**: Protects against application-level staleness, tampered comparisons, unverified artifacts, and crash-interrupted atomic write sequences. Direct local OS/administrator tampering with trusted storage directories remains out of scope.
- **WP10 adoption pending**: Sector adapters (`CIR-TEXTILE-004`, `CIR-IRON-005`, `CIR-FB-002`) continue to use their existing flows until WP10 integrates WP07/WP08 contracts.
