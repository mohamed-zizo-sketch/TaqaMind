# Backend performance verification

The registry derives endpoint identifiers from OpenAPI. Its provisional maximum
business-SQL counts come from the performance supplement. Add approved targets
for the other routes after profiling the real accepted Database interfaces.
Liveness performs no dependency work. The scientific catalog reads the domain
contracts in process. The other counters start unmeasured.

The SQLAlchemy observer records cursor executions and latency, executemany calls,
transaction events, and pool events. The executable request fixture captures each
ASGI request from before dependency resolution through serialization. Attach it
once per SQLAlchemy Engine inside test composition. For an accepted asynchronous
engine, pass its public sync_engine event target. Collect statement classes using
the accepted Database instrumentation contract before applying a business SQL cap.
The fixture's controlled SQLite SELECT tests establish scoping and cursor event
capture. Production database counts require the accepted PostgreSQL binding.
DBAPI tracing accounts for implicit commands, health checks, and reset commands. Measure actual network exchanges independently.
Use isolated PostgreSQL 17 with the production role, RLS and representative
cardinality. Use pg_stat_statements with nested tracking if available, request
scoped correlation in the controlled benchmark, and JSON execution plans for hot
queries. Keep raw parameters and confidential rows outside the evidence archive.

Benchmark success, rejected requests, exact idempotent replays, and failed
transactions. Use prepared- and cold-connection cases where relevant. Capture
raw P50/P95/P99 samples alongside throughput, CPU/memory, payload sizes, lock
contention, returned rows, and pool time. Test page cardinalities 1, 10, 50 and
100, run serialization under instrumentation and validate query growth against
independent measurements. Test login for valid, invalid-password, unknown,
disabled and revoked-session cases. Preserve fixed-cost credential handling and
measure the agreed revalidation and atomic session/audit path. Use database
owner approval for changes to indexes, authorization rules and reset behavior.

Telemetry dispatch uses a per-application worker thread with a queue of 128
samples. A full queue drops the newest sample and increments the local drop
counter. Callback exceptions are isolated per sample. Shutdown waits up to
250 ms for queued samples. Use an observer with bounded I/O. The HTTP path records
the response and enqueues without awaiting the consumer.

Performance acceptance is pending the real PostgreSQL binding. Preserve SRE-G01
through SRE-G06 and the original commercial SLOs, including actual 1000- and
10000-concurrent-user tests before commercial release.
