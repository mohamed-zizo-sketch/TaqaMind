# BE-WP02 PostgreSQL Backend

## Runtime entry point

Use `taqamind.backend.postgres_app:create_postgres_app` with Uvicorn's
`--factory` option and a verified same-origin HTTPS reverse proxy. Configure
`TAQAMIND_BACKEND_BROWSER_ORIGIN`, `TAQAMIND_BACKEND_DATABASE_ENV_FILE`,
and a shared high-entropy `TAQAMIND_BACKEND_REQUEST_KEY`. Keep the key stable
across API processes. Rotation invalidates old request proofs and opaque job
references. Set PostgreSQL API and auth credentials separately. The runtime
accepts only `taqamind_api` and `taqamind_auth` for those roles. The catalog
and demo continue to use the original portable application factory.

The disposable local PostgreSQL 17.12 cluster listens on 127.0.0.1:55439,
with migration head `0011_active_bulk_quota_decoupling`. The ignored local
configuration contains independently generated lab credentials. Use the
published bootstrap and migrations to create another isolated instance.
Set `TAQAMIND_RUN_BE_WP02_DB_TESTS=1` for the explicitly guarded live HTTP tests
and set `TAQAMIND_MIGRATION_ENV_FILE` to the local environment file.

Optional intake requires `TAQAMIND_BACKEND_ENVIRONMENT=local_database_verification`,
`TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT`, and the independent loopback scanner
role. It accepts explicitly marked synthetic-reference CSVs using the frozen
private-admission and scanner interfaces. Validate structure before admission.
The registered raw SHA-256 covers the exact uploaded bytes. Dataset and mapping
records are neither readiness nor model approval. Failed or concurrently
superseded staging can leave an unreferenced artifact generation for the
existing maintenance lifecycle. Commercial deployment requires an accepted
production scanner, artifact custody and cleanup procedures.

## Browser and data contract

An authoritative login binds the organization at password verification.
Supply the organization's onboarding UUID in `organization_id`. A session
can list its active organization. Sign in explicitly for a different tenant.
Scope failures hide inaccessible resources. The server sets the Secure,
HttpOnly same-origin cookie. Send X-CSRF-Token on mutations using the value
from login or session retrieval. Keep the token in memory. The password-only
flow denies MFA-enforced accounts. Auth concurrency is bounded per API
process. A shared perimeter rate-limiting policy and MFA challenge flow are
required before external deployment.

Authorized upload, mapping approval, dataset history and readiness reads
use the scoped publication-backed records. A separate human review submits
the exact evidence digest, decision, rationale and Idempotency-Key. The
accepted optimization broker verifies the reviewer's capability. The
Backend prevents the original submitter from approving the same workflow.
The scientific evidence and approval are separate records. No review operation triggers
industrial actuation.

Public job identifiers are HMAC-authenticated UUIDs scoped to organization
and factory. The adapter translates them to the frozen bigint identity and
uses scoped RLS reads and authorized cancellation. Scientific submission is
unavailable in the current deployment. Records with an unavailable scientific
field expose a null or an explicit availability label. Preparation semantic
fingerprints remain distinct from feature specifications. The database
projects indicative values as exact decimals and preserves null on abstentions.

## Blocking worker authorization

The current worker can claim a durable job, read its canonical request
binding and invoke fenced publication for accepted results. With service
credentials alone it has no verified tenant context for the revision and
mapping read policies. The frozen deployment also denies worker execution of
artifact admission. Reproduction on the disposable cluster records SQLSTATE
42501 and zero visible revisions. Historical live integration tests admit
the artifacts with the signed API actor and publish afterward with the worker
role. That workflow validates V2 but cannot serve as unattended Backend
execution.

Central Review must supply or accept a lease-scoped input and output artifact
authority. It must bind organization, factory, canonical request, job,
fence and worker, return only declared immutable inputs, and permit
staging and scanner completion outside the publication transaction. It must
avoid retaining or exchanging a human session token. Once available, connect
the supervised child, verify deadline and cancellation, and publish exclusively
through Canonical Publication V2. Until then, HTTP scientific job submission
returns 503. The process supervisor independently enforces deadlines and
tests terminating a non-cooperative child without passing DB credentials.

## Measurements and acceptance

The local concurrency study uses TestClient with actual PostgreSQL. It
records latency, PostgreSQL cursor execution categories and bounded
pagination under mixed- and same-tenant workloads. Evidence records SQLAlchemy
event counts separately from network exchanges and server-internal work.
The latter remain unmeasured. Full rate limiting, worker-load API latency,
commercial SRE gates, the complete continuous browser-to-worker workflow and
API freeze remain open. Published PostgreSQL regression coverage and HTTP
reads of actual four-engine V2 results do not establish those gates.
