# BE-WP01 threat model and verification boundary

The deployment serves the browser and API from the same HTTPS origin. HTTP
receives untrusted credentials, identifiers, CSV input, and correlation headers.
The application forwards typed operations to accepted identity, permission and
persistence bindings. The worker obtains fenced leases and publishes through the
accepted Database authority. Scientific engines receive trusted host-resolved
inputs. Customers never supply authoritative financial coefficients or solver
results through API payloads.

| Threat | Current control | Pending evidence |
| --- | --- | --- |
| Credential guessing, replay, enumeration | Secure HttpOnly cookie contract, exact browser Origin, generic errors, bounded credential size | Canonical Argon2id flow, generic timing/error behavior, rate limiting, rotation, revocation and transactional audit |
| Cross-tenant or factory access, capability abuse | Scoped IDs and single typed operation passed to authority, fail-closed missing adapter | Membership, operation capability, factory constraints, HMAC transaction context, RLS and negative side effects |
| Session CSRF or fixation | Browser Origin and CSRF header required for authenticated mutations, host-only cookie, safe logout response | Database session-bound CSRF validation and login identifier rotation verified through real authority |
| Malicious CSV, traversal, resource exhaustion | Raw CSV media type, bounded streaming, filename allowlist, bounded JSON, projection page limits | Quarantine, trusted scanning, cleanup of abandoned staged objects, per-tenant quotas and deadline enforcement |
| Compromised runtime or administrator account | Production bootstrap does not provision credentials, private resource lookup hides existence, safe error envelope | DB least privilege, administrator audit and recovery, secrets rotation and direct role tests |
| Stale worker, duplicate admission, ambiguous commit | Idempotency header, fenced worker port, lease checks, explicit recovery boundary | Durable DB claim, expiry, cancellation, fencing and publication concurrency |
| Demo accidentally exposed to network or customer data | Explicit standalone command, process separation, loopback bind and client/Host checks, in-process synthetic snapshots, disabled mutations | Deployment verification of production packaging and proxy isolation |
| Confidential data in telemetry | Server correlation IDs, safe exception classes, no SQL text or bound values in scoped query metrics | Integrated log and telemetry review across driver, proxy and workers |

A read probe and database health indicators have distinct semantics. Real
readiness must cover the expected deployment role and required authority
bindings. Production authorization and performance gates require an isolated
PostgreSQL 17 integration run with the accepted Database source.
