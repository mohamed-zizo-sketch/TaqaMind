# WP09 Shared Core workflow

Use CorePlatformServices.create_local(root).workflow() to coordinate a factory-scoped Core stack.
Clients supply a stored RAW artifact, its exact PipelineContext and DatasetContract, and explicit
MappingApproval, including confirmed aliases and source units. Upload bytes through the existing
dataset artifact storage first. Sector adapters resolve factory, task, target, approved mapping,
policy and contract versions. The application authenticates the actor before submitting commands.

| Public operation | Input | Result |
| --- | --- | --- |
| train | TrainingCommand with TrainingIntent, raw artifact, contract, mapping, split configuration, candidate configuration, policy and optional active generation | TrainingWorkflowResult with authoritative run and trained, replayed or reused disposition |
| evaluate_candidate | Factory ID, published training run ID and contract | EvaluatedCandidate with authoritative final evaluation and registry entry |
| transition | Existing ModelTransitionRequest | Registry entry governed by first activation, promotion or rollback authority |
| predict | Prediction context, RAW artifact, contract, mapping and exact requested model identity | PredictionBatchResult from CorePredictionEngine |

## Training and recovery

The workflow registers the raw input and invokes ingestion, mapping, semantic validation, cleaning
and declarative feature engineering. It publishes lineage membership, checks readiness, and registers
the split. The training registry identifies compatible results using its existing TrainingReuseKey.
If no eligible result can be reused, the workflow publishes the leakage verdict, obtains authorization,
registers the intent and invokes the supervised trainer. The trainer receives development access
only. The training registry publishes and verifies the result, including incomplete execution evidence.

Factory and execution IDs scope a bounded OS-backed claim. An immutable request binding covers the
command, effective schedule, implementation and resource policies. Revisions and split IDs for the
operation are stable. Published results are verified before replay, with no new fit. Compatible reuse
retains the original eligible run and split. Reuse bindings identify the existing key and are checked
against the operation's registered artifact, split and membership. A conflicting request is rejected.
A contender can receive TimeoutError if the owning operation exceeds the 30-second wait.
The claim releases on exceptions and when the OS terminates the process. Abandoned work before
result publication can be recomputed. Different execution IDs can run independently. There is no
global lock and no registry lock held across fitting.

Explicit retraining requires the current active predecessor and generation on a new or unfinished
request. Completed operations can replay historically. Competing lifecycle changes are still
resolved by WP08 when the caller requests a promotion.

## Evaluation and lifecycle

The evaluator resolves registered training, policy and split, checks eligibility, freezes the
validation-ranked pair and owns protected exposure and scoring. A completed evaluation replays.
An exposed incomplete operation remains terminal under WP07. The workflow registers a stable
candidate derived from the authoritative evaluation identity. It requests version numbers under a
model-scope allocation lock; the registry independently enforces monotonic numbering and can report
a conflict with other direct registry callers. Registration and application can resume separately.
The registry acknowledges already-applied matching evidence without changing the current model
status, active generation or lifecycle history. Conflicting evidence fails.

First activation, promotion and rollback are explicit. Derive the comparison from the registered
evaluation with build_promotion_comparison_from_evaluation and pass it in ModelTransitionRequest.
WP08 checks the comparison, version, generation and history and owns transition receipts, journal
reconciliation and the active pointer. A validated candidate remains inactive until explicitly
activated or promoted. Storage and integrity failures propagate with their original error class.

## Prediction and failure classification

Prediction uses the same data preparation pipeline and verifies an explicit model and the registered
prediction artifact through CorePredictionEngine. Inference uses the pinned active snapshot and
fitted preprocessing only. A fresh scoring response receives a new prediction ID even when it
reuses the same verified observation. The observation records verified input evidence and can remain
durable after scoring fails.

DatasetPreparationBlocked carries the original StageResult for expected validation/processing
rejection. Readiness and leakage retain their engine eligibility errors. Candidate execution
results carry partial, failed and resource outcomes. Evaluation decisions remain separate from
WP07 exposure errors. Stale lifecycle operations and storage consistency errors retain the
underlying registry behavior. Independently committed evidence remains available to its owner
after downstream failure. Stage retries use registry-owned replay and reconciliation.

## WP10 handoff

Pass exact raw input, membership and task identities, keep scientific contracts and transforms
sector-owned, and provide authenticated actor context plus a stable execution/request ID for retry.
Migrate existing legacy result and storage readers explicitly. Keep callbacks deferred while
preserving strict pre-split protection. Verify each adapter's unit conversions, process-specific
features and prediction provenance against its own accepted contracts.

## Final Assurance

Exact completed training replay verifies the existing result, execution and reuse indexes,
candidate artifacts and authoritative provenance using the training registry's existing
validation. Incomplete runs retain their historical result interface and cannot be promoted to
reusable evidence. The reusable key is immutable under supported publication and reconciliation.
A valid reuse receipt returns the same registered run and its original intent, split and frozen
evaluation. Missing, corrupt or contradictory evidence fails closed without fitting. This model
assumes trusted local storage and is not a defense against arbitrary rewriting of every authority.

Workflow stage revisions require a published request binding, including after process interruption.
An intact binding permits normal resume after atomic publication. Missing binding with surviving
stage evidence requires reconciliation by the operator; the workflow refuses to adopt those
stages under a newly supplied payload. Recorded lineage must match parent, execution and original
source digest. Prediction binds both raw and internal CSV policies so prepared stages cannot
silently carry over to a differently provisioned request. Use a new execution identity for changed
policies. A prediction retry still returns a fresh score with stable verified observation identity.

An authoritative already-applied evaluation can be acknowledged after promotion or rollback.
Acknowledgment preserves archived and rejected states and cannot grant current promotion authority.
Protected replay continues to verify the exposure receipt. RecordUsage I/O optimization is deferred
pending a bounded snapshot that preserves usage scope, identity and validation across registry locks.
