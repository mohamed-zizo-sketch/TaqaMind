# DB-WP05 scientific worker integration

Central Review controls Database publication and Backend integration. The
migration is `0012_worker_execution_authority` after
`0011_active_bulk_quota_decoupling`. Apply the source candidate to an authorized
separate environment. The Backend worktree and provisional API remain separate.

## Authority and connection ownership

Build independent `Database` instances with the existing
`DatabaseRole.APPLICATION`, `DatabaseRole.WORKER`, `DatabaseRole.SCANNER` and,
where cleanup is delegated, `DatabaseRole.MAINTENANCE`. Use the existing role
configuration and existing observability hook. No extension, ORM, queue,
human context, or new login role is required. Restrict the worker login to
trusted execution hosts. Multiple processes sharing the login still receive
independent authority through a random capability issued atomically at claim.
Protect this capability in memory and never pass it to child processes, log
it, expose it through HTTP, or put it in an object storage URL.

Use `scientific_worker_payload(payload)` before
`OperationsRepository.submit_durable_job`. The admitted canonical payload
contains `worker_authority=lease_scoped_v1`. This chooses the scoped claim
path for dataset validation, training, prediction, indicative valuation,
optimization and integrated CEI. Historical compatibility jobs use the
existing claim, heartbeat and failure methods. Scoped attempts use the
capability-based heartbeat and failure methods on every call. Their legacy
entry points stay closed even inside an already authorized transaction.
Worker IDs passed to existing result brokers identify the attempt. The
private claim capability, login principal and persisted guard authenticate it.

## Repository

Import from `taqamind.core.persistence.scientific_worker_repository`.
Connections below are SQLAlchemy Core `Connection` values. The caller owns
each transaction.

```python
ScientificWorkerRepository.claim(conn, *, lease_seconds: int = 120) -> ScientificWorkerLease | None
ScientificWorkerRepository.resolve_inputs(conn, *, lease: ScientificWorkerLease) -> ScientificWorkerInputs
ScientificWorkerRepository.renew(conn, *, lease: ScientificWorkerLease, extend_seconds: int = 120) -> JobHeartbeatReceipt
ScientificWorkerRepository.fail(conn, *, lease: ScientificWorkerLease, retryable: bool, failure_code: str) -> JobFailureReceipt
ScientificWorkerRepository.stage_output(conn, *, lease: ScientificWorkerLease, kind: ScientificOutputKind,
                                        content_sha256: str, byte_size: int, media_type: str) -> ArtifactAdmissionHandle
ScientificWorkerRepository.begin_publication(conn, *, lease: ScientificWorkerLease,
                                              entries: Sequence[ScientificManifestEntry]) -> ScientificPublicationHandle
ScientificWorkerRepository.commit_publication(conn, *, lease: ScientificWorkerLease) -> JobCommitReceipt
ScientificWorkerRepository.reconcile_publication(conn, *, lease: ScientificWorkerLease,
                                                  manifest_sha256: str) -> ScientificPublicationHandle
ScientificWorkerRepository.committed_results(conn, *, organization_id: UUID, factory_id: UUID,
                                              job_id: int) -> tuple[CommittedScientificResult, ...]
ScientificWorkerRepository.mark_abandoned_outputs(conn, *, limit: int = 100) -> tuple[UUID, ...]
```

1. Use the signed normal API application transaction to submit exact
   domain request identities. Supply `mapping_approval_id` or
   `validation_id` as canonical payload fields when required by the domain
   adapter. The worker cannot choose a replacement mapping or readiness row.
2. Claim in a short worker `Database.transaction()` and commit before
   resolving inputs in a new short worker transaction. Resolve returns exact
   admitted database records, the verified lease and deadline, and the
   immutable blob locators. For training, a declared dataset's immutable
   parent is exposed as source input when present. Inputs for a different
   tenant, factory, job, use, or artifact are unavailable. Consume only
   the returned roles and validate bytes, size and generation with the
   controlled storage broker. Production object access must enforce the
   same scoped operation and expiry. The Database returns private coordinates,
   never a broad storage credential.
3. Release the connection before scientific computation, custody I/O or
   subprocess activity. Pass a minimal input allowlist to the subprocess.
   Keep the worker capability, database credentials, and scanner credentials
   in the trusted parent. Emit operation kinds, durations, and bounded
   outcomes in telemetry. Renew in separate short transactions and stop on
   lost authority. The lease return is the original time stamp. Use the
   authoritative expiry in a subsequent input resolution if the local
   scheduler needs the updated timestamp.
4. Stage a single declared content-addressed output per allowed result kind
   in a worker transaction. A repeat of the same descriptor returns the same
   location. Different bytes for the same attempt and kind conflict. This
   namespace has no tenant-wide digest probing or cross-factory deduplication.
   Upload outside SQL. Only the independent scanner inspects the exact
   object generation and calls
   `ArtifactLifecycleRepository.finalize_admission` with the observed
   digest, size, locator and scanner attestation. An expired or superseded
   attempt cannot be made publishable by a late scan.
5. Build the accepted V2 manifest with the existing canonical helpers.
   In one worker write transaction call `begin_publication`, the existing
   kind-specific repositories with `lease.publication_arguments()`, and
   `commit_publication`. Only outputs admitted and verified for this exact
   job, fence and result kind can enter the scoped result. Keep computation,
   uploads and scanner execution outside this transaction.
6. On ambiguous transport, use a new worker `Database.read_transaction()`
   and `reconcile_publication` against the previously computed manifest
   digest. A committed receipt indicates successful atomic publication.
   Result identifiers must come from `committed_results` in a verified API
   transaction. That query returns the authoritative result kind, result UUID
   and digest for every committed result. Preserve the returned collection
   across integrated workflows and map result identities by kind. Use the
   returned UUID from the intended kind for subsequent reads.
7. The maintenance role can mark abandoned outputs after the grace period
   once the attempt is terminal or superseded, with existing references,
   retention and legal holds checked. Continue the existing restricted
   deletion reservation, object deletion and completion flow. Staged bytes
   remain private throughout.

## Failure and compatibility

Input resolution and stage/scan operations take a short job row share lock,
then the accepted organization and account authorization locks. The published
completion linearization remains governed by V2's locked receipt and actor
checks. Cancellation, deadline, revocation and reclaim invalidate new work;
they cannot retract bytes already lawfully retrieved while the lease was valid.
Use bounded storage access and terminate cancelled compute. Reclaim uses the
existing durable queue and must obtain a fresh fence and capability. A human
session expiring by itself does not impersonate or revoke the durable worker;
current account, membership and factory authority follow the accepted
publication policy.

SQLSTATE `42501` means denied authority or out-of-scope artifact, `55000`
means inactive, superseded, rejected, or absent committed state, `23505` is
conflicting retry, `22023` is invalid input, and `25000` is invalid
transaction mode. Transport failures remain distinct from business conflicts.
Versioned repository errors preserve these states while hiding SQL details.
Legacy V1 remains intact for historical compatibility. Observed-ledger and
standalone monitoring gates are unchanged.

The local custody adapter is synthetic only. Production storage credentials,
independent scanner deployment and BE-WP03 HTTP integration remain separate.
The scanner must never accept a worker's assertion that bytes are clean.
All commercial SRE gates remain open pending their own qualification.
