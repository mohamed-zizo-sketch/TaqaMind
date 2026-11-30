# Protected evaluation and frozen selection

WP07 implements Shared Core evidence authority. It uses the existing training, split,
lineage, usage and artifact stores. It leaves activation, promotion, archiving and
rollback to WP08 and sector adoption to WP10.

## Entry and identity

1. Register the TrainingIntent with the exact DatasetContract, AcceptancePolicy and
   effective implementation fingerprint before training. The trainer records the
   canonical acceptance-policy digest and metric protocol in execution provenance.
2. Publish TrainingRunResult to the training registry using the effective reuse key.
   Complete, suitable WP06-run execution evidence and the existing validation improvement
   gate are required to freeze for protected evaluation. A complete negative experiment
   can still be reusable. Readability of an older run does not grant new evaluation
   authority. An old intent without complete policy evidence needs an independently
   authorized new operation.
3. Use FrozenModelSelection.from_training_run to request an evaluation. The protected
   evaluator resolves the training run and intent from authoritative registry storage,
   checks exact policy content and artifact associations, and issues the canonical freeze.
   The freeze key is UUID5 of the versioned WP07 namespace, factory UUID and training-run
   UUID. The stored version-1 selection binds canonical hashes for the run, intent,
   policy, contract, dataset artifact, split, membership and ordered record/version
   cohort. The complete stored run provides execution/configuration/implementation
   identities, candidate decisions, schedule, fitted preprocessing identity and exact
   candidate references. The frozen selection returned by FinalEvaluationResult is the
   selection downstream consumers refer to. A request's generated ID is inconsequential.
4. Model ranking stays on authorized validation MAE, with the original WP06 schedule tie
   policy and strongest successful baseline. Historical UUID ordering is preserved.
   Altered policy content, role substitutions, stale/sibling scope and stripped current
   execution evidence fail before protected materialization.

## Preflight, custody and publication

The evaluator preloads the exact verified fitted candidate artifacts out of registry locks.
It verifies byte count and digest on the retained bytes, validates the current fitted
schema and budget, and carries the loaded state through scoring. This avoids reopening
model files between preflight and scoring. There is no evaluation refit. Same-user
application code and direct trusted-storage writes remain outside the threat model.

The protected provider requires a live registry operation and preflight phase before
reading the registered source. It binds the exact canonical partition in one request-owned
bounded byte buffer and revalidates the split, membership, grouped/temporal geometry and
protected history before opening. Read access consumes exposure only after the projected
bytes match the authorized reference. The bounded projection lives in memory for the
request. Discard only releases the exact owned projection, with no filesystem orphan.
No raw protected values or per-record outcomes are written as diagnostics.

A per-operation OS-managed lease excludes concurrent owners for the complete request and
is released by process exit. The factory registry lock covers only state transitions and
overlap checks, not expensive scoring, artifact loading or source dataframe parsing.
Before materialization, a different live operation reserving overlapping records is
rejected. An unlocked reservation can be superseded only with no conflicting history in
the durable usage ledger. This rule does not depend on wall-clock expiry.

The atomic version-1 operation record has reserved, preflight, exposed, complete,
failed-unexposed and exposed-incomplete phases. A completed record stores the original
result and its exposure receipt as one atomic file. The record binds the canonical
selection, reservation, verified projection digest, exposure time, exact ordered cohort,
metric protocol and defined coverage fields. Its durable result ID is the canonical
selection ID. Generic caller-created reservation and evaluation writes are refused.
Only the request-scoped trusted evaluator can publish current evidence after exposure.

Usage is recorded first through the REM03 guarded usage ledger. If the write of the
exposure receipt is interrupted, usage remains authoritative evidence of exposure.
An unfinished exposed attempt cannot automatically rescore. A new request returns the
exact completed result if it was durably written. A process-dead, provably unexposed
attempt can release its lease and retry the same canonical freeze. Legacy selections and
evaluations stay readable through the historical APIs and old fitted artifact decoding.

Before publication, authoritative lookup or replay, the registry verifies the
exposure receipt against the canonical ordered cohort and exact protected usage
events. Execution, split, record versions and time window must agree. Inconsistent
completed state fails closed without rescoring. A secondary projection cleanup
or reconciliation exception is recorded as a note on the primary error. A cleanup
error after durable publication leaves the result intact and replayable.

## Active comparison and lifecycle boundary

Pin the registry's current active entry before any protected access. Confirm matching
factory, task, target version, contract digest, physical unit and required feature
specification. Require a verified source evaluation, re-resolve its original durable
training run and intent, then check its registered historic
membership for overlapping record or record-version identities. Load the exact active
artifact and retain its own fitted state. A comparable active model is scored on the
same canonical ordered cohort and target vector as the frozen baseline and challenger.

Current evidence includes the active model version, verified artifact and source
evaluation identities. Missing active state, unknown historic authority, incompatibility,
prior exposure, resource/verification failure and stale active have explicit outcomes.
Known unavailable comparisons leave valid baseline/challenger evidence available.
Unexpected infrastructure failures abort the operation and preserve exposure state.
Callers should use AuthoritativeEvaluationReader.get_authoritative_evaluation to
resolve a factory-scoped current proof. The legacy read API can also return archived
objects and does not grant current authority.

WP08 must re-resolve the current proof, compare actual active/version/artifact and
policy at lifecycle time, enforce compare-and-swap under the lifecycle lock and decide
whether to activate, replace or roll back. Existing lifecycle functions still accept
older object forms. WP07 does not extend those authorization rules. WP10 sector adapters
should consume the shared comparison as part of CIR-TEXTILE-004, CIR-IRON-005 and
CIR-FB-002. An existing active metric is never inferred from baseline MAE.

## Numerical policy and coverage

Current training and evaluation use stable_regression_v3. Input vectors must align
exactly, be nonempty and finite. Ordinary metric reductions are retained where safe.
Scaled reductions handle finite extreme values without creating favorable WAPE or R²
values from NaN. Zero actual sum yields undefined WAPE. Constant or single-row targets
yield undefined R². Finite metric results that round to zero are reported as zero.
Unrepresentable required MAE fails, and out-of-range optional
results carry a reason. Exact zero baseline preserves undefined relative improvement.
The existing operational acceptance gate is unchanged. The effective implementation
identity incorporates this metric protocol so pre-change training is not reused through
the current identity. Historical fingerprints and persisted metrics remain readable.

Coverage records evaluated rows, distinct record and version counts, available grouped
coverage and UTC-day range, and counts of positive, zero and negative targets. It records
unavailable temporal/group coverage, missing declared strata and insufficiency notes
where applicable. No thresholds for general scientific sufficiency are introduced.
Policy acceptance, statistical evidence sufficiency and deployment approval remain
separate decisions.

The existing independent_groups field counts distinct observed, typed composite
group keys using the split contract’s grouping rules. It does not demonstrate
statistical independence or a representative experimental sample. Counts of
record IDs, record versions and groups describe different properties of coverage.

## Bounds and performance

Existing CSV byte, row and cell policies still apply. Default fitted serialized byte
limit is 64 MiB per model and 128 MiB for the retained group. Estimated request snapshot
and per-model matrix limit is 128 MiB, additionally constrained by the fitted WP05
preprocessor budget. Prediction vectors must match the bounded row count and are
processed sequentially. The request holds a single typed predictor validation snapshot
shared by compatible fitted bundles, with independent transform state for each model.
These bounds apply to declared/estimated resources and do not constitute a process RSS
cap. No worker processes or cross-request caches are added.

From the Core worktree, set PYTHONPATH to src plus the repo root and run
scripts/benchmark_wp07_evaluation.py with --output and --faults pointing outside
the repository. The driver has separate authorized and scorer-only measurements,
two- and three-model scoring, raw wall time with sampled RSS and separate tracemalloc
passes. It measures fault ordering and owned-projection release. The benchmark uses
synthetic fixtures. Its results are host-specific and do not validate industrial models.
