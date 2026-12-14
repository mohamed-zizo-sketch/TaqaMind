# DB-WP05 handover requirements for BE-WP03

Central Review must accept the Database worker contract before this application
binds production-style dispatch. The existing DurableWorkerAuthority and
ScientificJobSupervisor protocols are Backend coordination ports. Their local
types describe scheduling and supervision and do not establish Database
repository method names or signatures.

- Resolve immutable declared inputs in the Database under the current live job
  lease. Enforce organization, factory, job, authenticated worker, fence,
  operation, canonical request, and exact dataset revision, mapping, model,
  evidence, and artifact bindings. The child gets staged paths or reference
  material for those inputs and no human or Database credentials.
- Grant only lease-scoped artifact staging and input retrieval. Preserve
  private content address, generation, digest, byte size, object custody and
  tenant/factory scope. An independent scanner verifies the exact stored
  generation. A worker must never assert its own scan outcome. Keep abandoned
  staged generations discoverable to the approved cleanup lifecycle.
- Keep HTTP validation, durable Database admission, resolution/staging,
  supervised execution, scanner admission, and finalization as explicit phases.
  Use short Database transactions around authoritative steps. No Database
  transaction or application pool lease spans compute, object transfer, or
  scanner wait.
- Check current authority on claim, renewal, artifact operations, and the
  lock-protected finalization boundary. Deadlines, cancellation, identity
  revocation and reclaim are authoritative in PostgreSQL. A stale worker must
  stop local compute when detected and must never publish, fail, or mutate a
  newer attempt. Local deadline enforcement and one in-flight compute slot
  are supplementary controls.
- Finalize through Canonical Publication V2. Bind the admitted canonical
  request to exact verified outputs and the complete result set, and commit
  lifecycle and result evidence atomically. Acknowledge only a committed
  receipt. For ambiguous transport, reconcile the exact request and fence
  before any retry. A retryable interruption may reacquire authority through
  PostgreSQL, while a fenced-out attempt must discard its local publication plan.
- Provide a scoped committed-result projection suitable for the API. Distinguish
  committed, rejected, retryable, cancelled, expired, superseded, and ambiguous
  cases with typed stable semantics. Human approval requires a separately
  verified user and exact evidence, has its own authorization and idempotency,
  and performs no industrial actuation.
- Verify genuine HTTP admission through a normal worker claim, scoped custody,
  separate scanning, V2 publication, and authorized retrieval. Include
  cancellation, reclaim, changed authority, cross-tenant denial, partial
  failure, ambiguous commit, replay, and result-link verification before
  BE-WP03 acceptance.

Production scanner integration, external shared perimeter deployment, real MFA,
and commercial qualification remain independent dependencies.
