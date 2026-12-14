# BE-WP02-A assurance and deployment contract

This is a provisional Central Review candidate. The approved Database remains
the authority for credentials, tenant and factory permissions, jobs, and
scientific evidence. The Backend composition closes scientific submission
with HTTP 503 until Central Review accepts the DB-WP05 contract.

## Browser and authentication

Deploy the application on a private listener behind the HTTPS ingress. The
PostgreSQL factory accepts one browser origin and rejects additional CORS
origins. Route authorized public hosts explicitly at the ingress and forward
the normalized scheme only from trusted ingress hops. Apply ingress request
limits and timeouts in addition to the in-process body bounds. Login and
mutations require one matching Origin. Authenticated mutations also require a
session-bound CSRF value. Treat the Secure, HttpOnly host cookie and the CSRF
value as secrets. Keep the CSRF value in browser memory.

The interactive path uses the frozen authentication repository. It retrieves a
minimal credential, releases its connection before Argon2id verification,
then obtains the organization authorization-epoch lock and validates current
credential bytes, account and organization state, membership, and MFA policy
before issuing a session. The short auth profile projection rechecks session,
account, organization, and membership state. Password-only MFA denial remains
in effect. Logout revokes the issued session. Credential replacement must use
auth administration with session revocation, and existing-session revocation
must be verified for the eventual credential-change feature. This work package
contains no password-change or MFA-challenge endpoint.

Use the session's active organization for every factory-scoped request.
Tenant and factory authorization remains enforced by signed transaction context
and scoped Database queries. The HTTP contract distinguishes inaccessible
objects from malformed input without revealing other tenants' resources.
Cancellation uses the existing durable-job broker and its state machine.
Synthetic CSV intake is an explicitly enabled local verification mode.

## Opaque job references

UUID reference format v1 is unchanged. The HMAC tag authenticates tenant,
factory, and masked positive BIGINT job identity. A reference is a routing
identifier and every read or cancellation still requires independent session,
capability, and RLS enforcement. Treat it as opaque in browser code and retain
the exact scoped reference received. The v1 tag is 64 bits and the format
exposes deterministic equality within one key and scope. Preserve perimeter
throttling and never elevate the reference to an authorization credential.

The original implementation derives job identifiers, CSRF, upload
idempotency, and human review receipts from one stable request key, with
separate domains. Changing that key alone invalidates legacy references.
It also changes CSRF values, upload replay identifiers, and review receipt
signatures. The original request key therefore stays stable through the
job-reference migration. Independent rotation of the request key and
preservation of historical upload and review replay contracts require a
separate lifecycle decision.

Set TAQAMIND_BACKEND_JOB_REFERENCE_KEYS_FILE to the mounted path of a
private JSON secret. It contains active, keys, and accept_legacy_request_key.
The active value selects a deployment version. keys maps version names to
distinct base64-encoded random keys of at least 32 bytes. The ring accepts up
to eight total keys, including the legacy request key if enabled. The value
legacy_request is reserved as an active version for the preparatory rollout.
The UUID itself carries no visible key ID. Matching evaluates all bounded keys
and ambiguous or invalid references fail closed. Keep credentials in the
deployment secret manager and distribute the same configuration to all
replicas. The ring loads once when the application factory starts.

For the initial rollout, add the first dedicated key to the ring, keep
legacy_request active, and enable legacy acceptance. Deploy that read
configuration across all Backend instances before switching the active value.
For later rotation add the next key as accepted everywhere before switching
the active version. During rollout both versions can resolve existing
references. After the switch, newly encoded references can differ for the
same durable job, while historical aliases continue to resolve during their
retention period. Retain old keys while their references remain supported.
If compromised, remove the key from every replica and use an authorized
reference recovery workflow once available. Do not derive a replacement job
identity from client input. Deployment needs a key-retention decision matched
to durable job retention before any previous key is retired.

JobStatus.result_id stays null in this candidate. BE-WP03 must project an
authoritatively committed job-to-result association for the same organization,
factory, job, fence, operation and canonical request. Determine the primary
result by the accepted result kind. Map training to a model version, prediction
to its prediction execution, finance to its accepted financial result,
optimization to its optimizer result, and CEI to its workflow or decision
identifier only after Central Review confirms the exact endpoint key for each
kind. Child, lineage and ancillary records remain typed dependencies. Resolve
ambiguous transport through committed V2 receipt reconciliation. Never infer
an ID from a job UUID, a client field, an uncommitted broker response, or a
separate scientific result.

## Distributed perimeter throttling

The deployable boundary requires one logical limiter per environment shared
by all ingress replicas. Use independent network-source and pseudonymous
account-identifier buckets for login, plus a coarse total ingress limit.
Canonicalize the identifier consistently with the credential lookup and HMAC
it at the perimeter with a separate secret. Apply the account bucket whether
the identifier is known or not. The caller must pass both buckets. For
authenticated expensive operations, use trusted tenant/session signals only
after verification. Apply edge body size and connection deadlines before work
enters a process. Never use a client-supplied forwarded address as authority.
A limit returns a generic 429 and bounded Retry-After. On loss of the shared
limiter fail closed for login and costly mutations while keeping liveness
independent. Do not log raw identifiers, tokens, request data, or bucket keys.

Local per-process admission bounds protect Argon2 and CSV parsing even when
traffic reaches multiple handlers in the same process. They are a separate
protection from the distributed limiter. The edge deployment must demonstrate
shared counting across two replicas, independent account and network buckets,
trusted-proxy provenance, generic responses, outage behavior, and telemetry
redaction with synthetic traffic. No accepted distributed edge service is
present in the recovered repository or local Backend lab.

See the OWASP Authentication Cheat Sheet for credential response and
throttling rationale. [OWASP Authentication Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html)

## Concurrent synthetic intake

Replay binds the scoped actor, factory, idempotency key, filename, task,
purpose, and exact bytes. A matching committed replay returns the original
dataset and revision. A colliding request reauthorizes and checks for the
exact committed receipt after the conflicting artifact attempt rolls back.
An in-flight receipt or a different request still returns a generic conflict.
The client can retry the same key and body after the in-flight writer
finishes. The approved Database permits only one active content identity per
organization, digest, and media type. Its conflict response can expose a
tenant-level deduplication signal across factories for known bytes. This
path is restricted to disposable synthetic intake. Production custody must
provide a scoped, nondisclosing intake and conflict contract.
