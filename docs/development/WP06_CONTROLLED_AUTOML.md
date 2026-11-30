# WP06 Controlled AutoML and resource-bounded training

WP06 applies to new Shared Core ControlledAutoMLTrainer executions. Domain-specific
legacy trainers keep their existing execution identities. The coordinator still owns
authorized train/validation access, storage and registry integration. Eight allowlisted
model families and one configured finite list remain the search space. Each configured
entry consumes one slot whether it succeeds, fails or is skipped.

## Execution parameter contract

Current execution rejects unknown and duplicate parameter names, invalid types and duplicate
effective family/role/settings. Resolve the complete plan before partition preparation.
Integers require actual integers other than bool. Finite reals accept int or float
other than bool and normalize to float. Historical stored requests still support their
original wire schema and old fingerprint algorithm.

| Family | Effective defaults | Current parameter constraints and fixed behavior |
|---|---|---|
| Dummy | strategy=median | Exact 'median' or 'mean'. Target-only WP05 profile. |
| Historical Rate | no parameters | WP05 measured-only positive denominator and compatible decision-time contract. |
| Ridge | alpha=1.0 | Finite positive alpha. LSQR and scaled CSR. |
| Elastic Net | alpha=0.1, l1_ratio=0.5, max_iter=2000 | Positive alpha, 0 < l1_ratio <= 1, max_iter 1–20,000. Ridge serves pure L2. |
| Random Forest | n_estimators=50, max_depth=8 | 1–1,000 trees, depth 1–16, n_jobs=1. |
| Hist Gradient Boosting | max_iter=80, learning_rate=0.1, max_depth=6 | 1–1,000 iterations, finite positive rate, depth 1–16. Keep established early stopping. |
| XGBoost | n_estimators=50, max_depth=4, learning_rate=0.1 | 1–1,000 trees, depth 1–16, finite positive rate, n_jobs=1. Optional package. |
| Hurdle | max_iter=200 | 1–2,000 iterations. Same probability and positive-amount components. Amount limit min(100, max_iter). |

Complexity ceilings are engineering limits for operation counts/tree expansion. Depth 16
bounds maximum fully expanded binary node count per tree and forbids the effectively
unbounded cases. Iteration/estimator ceilings bound user-requested rounds independent
of the fitted data. Approved defaults, tracked Shared Core uses and the representative
workloads remain inside these ceilings. They do not establish a memory or time bound.
Replace legacy unbounded depth with an explicit value within the range. Fix numeric strings
or fractions in the caller and explicitly rerun under current policy. Use a genuinely
distinct parameter setting if the desired plan contains multiple trials of the same family.

## Execution flow

1. The coordinator resolves configuration, capability and order. Mandatory Dummy seats
   go first, Historical Rate follows when present, then challengers in their relative
   request order. Result records remain in request order. The versioned tie-break for
   exact equal MAE uses schedule position. Historical reads retain UUID tie-break behavior.
2. The coordinator uses the existing DevelopmentDataProvider to verify authorization
   and open only train and validation. It converts the WP05 typed predictors and targets
   once per partition. Staged version-1 JSON Lines contains ordered names/types, role,
   row count, preprocessing version and separate target-aligned rows. A combined input
   byte cap and 8 MiB per record bound the staging formats. Files have exact length
   and SHA-256 descriptors. Encoded signed integers stay exact until WP05's controlled
   ML conversion. The worker verifies identity, length, framing, scalar types, digest,
   shape and contract conversion before using the reconstructed WP05 state. No test
   records, test provider, registry or authoritative storage handle crosses the boundary.
3. Spawn one disposable worker with an importable target. Worker environment limits apply
   before imports in the entry point when bootstrap permits. threadpoolctl applies limits
   after the relevant native libraries import, including XGBoost where available. WP05
   preprocessing, training-only fit, validation and bounded version-1 bundle serialization
   run inside the worker. The coordinator does not change its native pool limits.
4. Worker writes bounded outcome JSON and bundle into its run-owned trial directory.
   No queue contains model bytes. The coordinator waits for verified exit, validates the
   version/family/profile, identity, terminal status, finite metric schema, validation
   count, size and digest, and full `CandidateResult` semantic invariants *before* calling
   the existing atomic `ModelArtifactStorage.put`. No unvalidated completion triggers an
   authoritative `put`.
   Worker validates fitted WP05 schema before serialization. Coordinator keeps the pickle
   opaque and verifies its digest against the trusted worker's manifest. Trusted
   inference and evaluation continue to validate loaded WP05 bundles using the existing
   verified storage path and fitted-state checks.
5. Coordinator verifies cleanup before admitting another candidate. Successful model
   artifacts remain available through existing registry protocols. Late atomically saved
   bytes are not usable model references. Retain candidate-owned reconciliation evidence
   on the result or bounded artifact IDs on an infrastructure error. Any deletion of a
   durable orphan must go through ownership/reference verification by storage or registry
   authority. This implementation does not automatically delete durable orphan objects.

## Deadlines, resource guarantees and faults

The monotonic clock starts at trainer entry, before preflight and authorization. The
worker can use the full remaining budget minus a fixed 250 ms cleanup reserve. There is
no equal-share deadline, implicit per-family limit or minimum startup floor. Unstarted
candidates across an exhausted budget receive RUN_BUDGET_EXHAUSTED. Coordinator work
and storage use cooperative checks. A blocking operation may exceed the deadline and a
late successful put produces only unreferenced-artifact evidence. Caller registry time
is outside train and requires independent measurement. UTC timestamps are for audit.

max_parallel_jobs must be one for current execution. Memory is in MiB. The portable
mode samples the sum of worker and observed descendant RSS at a nominal 25 ms cadence;
OS scheduling and sampling calls can lengthen the interval. The worker's direct child
uses a supervisor-owned handle. Cleanup terminates, joins, escalates when necessary
and checks exit. Observed descendants are tracked separately with psutil process
identity safeguards. The supported estimator configuration uses one native pool thread
where controllable and n_jobs=1 where supported, with no nested candidate workers.
Processes that appear and leave between samples can escape descendant observation.
This is operational isolation with the same OS user, not a security sandbox.

Sampled RSS may miss short spikes, exceed its threshold transiently and double-count
shared pages. If required monitoring cannot initialize or loses access (`AccessDenied` or
disappearance while the worker remains alive), supervision fails closed with
`MONITORING_UNAVAILABLE` and verifies worker cleanup before admitting another candidate.
A normal fast exit before the first sample completes with `monitoring_samples=0` (distinct
from zero-memory proof). Coordinator RSS is recorded independently and is outside that limit.
WP05 estimate guards and the serialized write cap still apply independently. Declaring
hard_required fails before data access. No verified Job Object or cgroup hard limit is
implemented. Authorization, authoritative storage/journal errors and unconfirmed cleanup
are run-level faults. Candidate faults have structured reasons for deadline, memory,
monitoring unavailability, worker start/exit/protocol, deterministic optional absence,
budget skips and ordinary training failures. A broken optional import is not deterministic
package absence. Strict JSON parsing rejects duplicate object keys and non-finite constants,
and transport headers enforce exact non-boolean scalar types.

Worker-ready includes process bootstrap, dependency imports and thread configuration.
Worker-side transport decode, preprocessing, fit, validation and serialization are
separate stage samples. Candidate elapsed includes these stages, OS teardown and
publication. Parent RSS endpoint samples are distinct from worker peak sampled RSS.
Run elapsed includes staging cleanup and candidate envelopes. Do not sum overlapping
stage totals to infer wall-clock latency.

## Outcomes, evaluation and compatibility

Current Config SHA hashes policy version, materialized effective parameters, schedule,
family/role, seed, budget, metrics, acceptance policy and detected optional dependency
capability. UUIDs and diagnostics are excluded. Implementation identity adds policy,
WP05 preprocessing and dependency versions plus the original trusted override namespace.
Use ControlledAutoMLTrainer.configuration_fingerprint and .implementation_sha256 when
constructing a current Shared Core key. Legacy domain callers retain their own adapters
and fingerprints. Old records and old frozen selections stay readable.

A complete current experiment has successful mandatory baseline and challenger evidence
and all planned trials succeeded except a deterministic package-absent XGBoost skip.
A complete experiment with negative scientific results may be reused. The existing
protected evaluation improvement gate still applies, with a current completion check
before releasing the batch. Any partial trial batch or elapsed-budget truncation is
ineligible for current reuse and protected evaluation, while still readable. Versioned
run and candidate execution evidence is required for current results and validated
against plan and terminal outcomes. Current incomplete publications use an
execution-specific pointer in the existing REM-03 journal transaction. A partial record
therefore does not reserve the logical reuse slot or block a later complete attempt.

## Verification

Use Python 3.13.17 on Windows. Tested versions are NumPy 2.5.5, pandas 2.3.3, SciPy
1.18.1, scikit-learn 1.9.1, XGBoost 3.4.1, Pydantic 2.14.4, psutil 7.2.2,
threadpoolctl 3.8.0, pytest 9.2.0 and Ruff 0.17.6.

Use the existing Core suite and targeted regressions in tests/core/test_wp06_execution.py,
tests/core/test_automl_and_evaluation.py and tests/core/test_wp05_review_remediation.py.
The latter two exercise the existing authorized worker, protected evaluation, actual
storage, fitted bundle loading and registry path. The Checkpoint B closure report links
Windows logs and benchmark results.

Run scripts/benchmark_wp06_execution.py from the worktree with the repo root and src on
PYTHONPATH. Intermediate and generated measurements should go outside the repository.
The benchmark measures the production spawn/typed transport/put path on the same synthetic
tiers as Checkpoint A. Its scaled workload starts with synthetic partitions, so actual
authorization overhead is represented by the Core integration path, not that benchmark.
The benchmark reports guarded and equal-work cases separately. Startup measurements
are Windows and specific to this driver and host. Linux, hard OS limits, PostgreSQL,
full sector integration and industrial validity were outside the available evidence.

