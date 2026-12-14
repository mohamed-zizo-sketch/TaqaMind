# PostgreSQL and scientific integration

The app exports the provisional contract from the same FastAPI routes that serve
requests. Set `TAQAMIND_BACKEND_BROWSER_ORIGIN` to the exact public HTTPS origin
used by React and the API. Browser login and mutations check the Origin header.
The session is an opaque host-only Secure HttpOnly cookie named
`__Host-taqamind_session`. The session endpoint returns a CSRF token to send as
`X-CSRF-Token` on mutations. The persistence authority checks that the CSRF
token belongs to the current valid session. Keep the token in application memory.
Production credentials and cookies come from the accepted identity authority.

Organization and factory selection use scoped URLs and the organization/factory
discovery endpoints. The accepted DB operation checks membership, factory
scope, capability, object scope, and lifecycle. Return an indistinguishable 404
for missing and inaccessible private objects. Session validation, revocation,
audit writes, and transaction context binding remain in the accepted authority.
The application does one adapter invocation per database-dependent request.
This is an application boundary, and its SQL cost is pending integration.

## Database binding handover

| Binding | Required evidence |
| --- | --- |
| DB-WP02 identity and permissions | Accepted login, credential revalidation, session creation/audit, revocation, and transaction-scoped organization/factory capability interface |
| Industrial datasets and private storage | Trusted staging, scanning, manifest digest, atomic admission, idempotency replay, scope and bounded keyset pagination |
| DB-WP03 operations | Authoritative submission and reconciliation interface, exact lifecycle vocabulary, lease/cancellation, fencing and atomic publication |
| DB-WP04 assurance | Actual PostgreSQL 17 RLS, plan, locking, pool/reset and endpoint-performance evidence |

Wire the accepted implementation into `PersistenceAuthority` and the
application lifespan readiness provider. Each adapter owns its accepted
transaction scope and transfers only bounded DTOs to serialization. Field
projections, external public identifiers, business query counts and actual
capability identifiers are resolved with the Project Lead. The current
`x-authority-operation` values identify use cases for that mapping.

Job submissions require `Idempotency-Key` and return 202 after durable admission.
A replay is subject to authorized scope and exact input equivalence. A reused key
with different input yields 409. On ambiguous commit, reconcile through the
accepted idempotency authority before reattempting. Job reads return the canonical
state supplied by the database. The accepted lifecycle and polling cadence require
confirmation with DB-WP03. Human approval and operational actuation have no route
in this candidate. The isolated local demo uses the same read routes for engine
results and has no durable-job authorization.

The worker entry point `execute_next` separates authoritative claim, cooperative
lease/deadline checks, supervised execution and authoritative publication.
Bind the worker from a separate process with its own bounded pool. The DB adapter
must enforce lease generation, cancellation checks, fence validation, at-least-once
execution and atomic publication. Resolve an ambiguous publish or fail outcome by
re-reading authoritative job state with the original identity. Avoid a second
publication attempt or a failed-state overwrite while the outcome is unknown.

The existing AutoML candidate supervisor performs spawn, monotonic polling,
process-tree memory monitoring, termination and verified reap for its candidate
transport. It is internal to candidate training and has no general durable-job
or parent lease-check interface. The Backend supervisor port takes an absolute
monotonic deadline and a bounded parent checkpoint and returns a staged reference
after verified cleanup. Connect public engine supervision where applicable. Whole-job
production execution still requires an accepted supervisor adapter that owns the
process tree, bounded engine budgets and hard deadline, with no database connections
inherited by the child. A cooperative checkpoint can signal cancellation and loses
authority at the deadline. Only the supervising parent can stop a non-cooperative
child. Keep production worker execution disabled until that binding and atomic
publication can be verified together.

## Human review contract draft

CEI's PlanningResult requests human review when a candidate is present. The
verified optimization envelope enforces an unapproved operational decision and
the absence of automated actuation. Measurement approvals apply to evidence
admission and have a distinct purpose from approval of an integrated decision.
Accepted Database review capabilities, state names and persistence signatures
are pending the explicit handover.

Candidate routes are GET /organizations/{organization_id}/factories/{factory_id}/
integrated-decisions/{decision_id}/review and POST to the same scoped review
resource under /api/v1. GET would project the current review state, evidence
digest, revision and permitted actions. POST would accept a decision, the review
revision and evidence digest, an idempotency key and the normal CSRF proof. The
Database must validate the reviewer capability and exact immutable evidence,
record one authorized decision and audit it atomically, and reject a stale or
superseded revision with 409. Keep resource visibility and replay scoped to the
verified reviewer. Treat awaiting review, approved, rejected and superseded as
design distinctions pending the accepted state vocabulary. Approval records a
review outcome and does not actuate equipment. The current deployed contract
exposes only approval_required on verified decision results.
