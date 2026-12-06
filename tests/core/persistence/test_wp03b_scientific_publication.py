"""Live PostgreSQL acceptance of the shared scientific publication protocol."""

from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from threading import Barrier
from time import monotonic, perf_counter, sleep
from uuid import uuid4

import pytest
from sqlalchemy import text

from taqamind.core.persistence import (
    DatabaseAuthorizationError,
    DatabaseIntegrityError,
    IndustrialDataRepository,
    OperationsRepository,
    SessionContextBinder,
    scientific_manifest_entry,
    scientific_manifest_sha256,
)
from taqamind.core.persistence.scientific_publication import canonical_value_v2
from tests.core.persistence.test_wp03_db_i01_i02_hardening import (
    live_hardening_env as live_hardening_env,
)
from tests.core.persistence.test_wp03a_publication_and_authentication import lineage as lineage
from tests.core.persistence.test_wp03a_publication_and_authentication import (
    pytestmark as pytestmark,
)


def test_scientific_v2_canonical_values(live_hardening_env):
    value = {
        "α": None,
        "decimal": Decimal("123456789012345678901234567890.12500"),
        "bool": True,
        "text": "é|رصد",
        "time": datetime(2026, 1, 2, 3, 4, 5, 120000, timezone(timedelta(hours=3))),
        "integer": 9007199254740993,
    }
    raw = """{"α":null,"decimal":123456789012345678901234567890.12500,"bool":true,
          "text":"é|رصد","time":"2026-01-02T00:04:05.12+00:00","integer":9007199254740993}"""
    with live_hardening_env["migrator"].transaction() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_job_broker")
        got = conn.execute(
            text("SELECT operations.canonical_publication_value_v2(CAST(:doc AS jsonb))"),
            {"doc": raw},
        ).scalar_one()
    assert got == canonical_value_v2(value)
    assert canonical_value_v2(datetime(2026, 1, 2, tzinfo=UTC)) == canonical_value_v2(
        "2026-01-02T00:00:00+00:00"
    )


@pytest.mark.parametrize(
    "lineage",
    [(3600, 150, n) for n in (2, 1000, 10000)],
    indirect=True,
    ids=["small", "1000", "10000"],
)
def test_scientific_v2_lineage_complete_and_replay(lineage):
    env, org, factory, token, args, rows = lineage
    attempt = {name: args[name] for name in ("job_id", "fencing_token", "worker_id")}
    binding = {
        **attempt,
        "organization_id": org,
        "factory_id": factory,
        "canonical_request_sha256": args["canonical_request_sha256"],
    }
    source = {name: args[name] for name in ("revision_id", "upload_id", "storage_generation")}
    expected = tuple(
        scientific_manifest_entry(
            "record_lineage_event",
            {
                **row.model_dump(),
                **source,
                "parent_revision_id": None,
            },
        )
        for row in rows
    )

    def open_manifest(conn, entries=expected, **override):
        return OperationsRepository.begin_scientific_publication_v2(
            conn, **{**binding, **override}, expected=entries
        )

    def publish(conn, batch):
        return OperationsRepository.publish_lineage_batch_v2(conn, **attempt, **source, rows=batch)

    if len(rows) == 2:
        with pytest.raises(DatabaseAuthorizationError):
            with env["worker"].transaction() as conn:
                open_manifest(conn, organization_id=uuid4())
        with pytest.raises(DatabaseIntegrityError):
            with env["worker"].transaction() as conn:
                open_manifest(conn, expected[:1])
        with pytest.raises(DatabaseIntegrityError):
            with env["worker"].transaction() as conn:
                open_manifest(conn)
                publish(conn, rows[0:1])
                OperationsRepository.commit_job_finalization(conn, **attempt)
        with pytest.raises(DatabaseIntegrityError):
            with env["worker"].transaction() as conn:
                open_manifest(conn)
                publish(conn, (rows[0].model_copy(update={"observation_id": "changed"}), rows[1]))
        with env["api"].read_transaction() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=token)
            assert not IndustrialDataRepository.list_record_lineage_events(
                conn, organization_id=org, factory_id=factory, revision_id=source["revision_id"]
            )

    started = perf_counter()
    with env["worker"].transaction() as conn:
        first = open_manifest(conn, tuple(reversed(expected)))
        assert first.finalization_state == "open"
        assert first.manifest_sha256 == scientific_manifest_sha256(
            organization_id=org,
            factory_id=factory,
            job_id=attempt["job_id"],
            canonical_request_sha256=binding["canonical_request_sha256"],
            entries=expected,
        )
        for start in range(0, len(rows), 500):
            chunk = rows[start : start + 500]
            assert publish(conn, chunk) == len(chunk)
        committed = OperationsRepository.commit_job_finalization(conn, **attempt)
    elapsed = perf_counter() - started
    calls = 2 + (len(rows) + 499) // 500
    print(f"WP03B lineage {len(rows)} rows, {calls} cursor calls, {elapsed:.6f} seconds")
    with env["worker"].transaction() as conn:
        replay = open_manifest(conn)
        assert replay.finalization_state == "replay_committed"
        assert replay.published_set_sha256 == committed.published_set_sha256
    if len(rows) == 2:
        with pytest.raises(DatabaseIntegrityError) as denied:
            with env["worker"].transaction() as conn:
                open_manifest(
                    conn, (expected[0].model_copy(update={"content_sha256": "a" * 64}), expected[1])
                )
        assert denied.value.sqlstate == "23505"


def _lineage_request(lineage):
    env, org, factory, token, args, rows = lineage
    attempt = {name: args[name] for name in ("job_id", "fencing_token", "worker_id")}
    binding = {
        **attempt,
        "organization_id": org,
        "factory_id": factory,
        "canonical_request_sha256": args["canonical_request_sha256"],
    }
    source = {name: args[name] for name in ("revision_id", "upload_id", "storage_generation")}
    expected = tuple(
        scientific_manifest_entry(
            "record_lineage_event",
            {
                **row.model_dump(),
                **source,
                "parent_revision_id": None,
            },
        )
        for row in rows
    )
    return env, token, attempt, binding, source, expected, rows


def test_scientific_v2_duplicate_and_revoked_replay(lineage):
    env, _, attempt, binding, source, expected, rows = _lineage_request(lineage)
    with env["worker"].transaction() as conn:
        actor = OperationsRepository.get_job_request_binding(conn, **attempt).requested_by_user_id
    barrier = Barrier(2)

    def compete():
        with env["worker"].transaction() as conn:
            barrier.wait(timeout=5)
            handle = OperationsRepository.begin_scientific_publication_v2(
                conn,
                **binding,
                expected=expected,
            )
            if handle.finalization_state == "replay_committed":
                return "replay", handle.published_set_sha256
            OperationsRepository.publish_lineage_batch_v2(conn, **attempt, **source, rows=rows)
            receipt = OperationsRepository.commit_job_finalization(conn, **attempt)
            return "commit", receipt.published_set_sha256

    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(lambda _: compete(), range(2)))
    assert sorted(state for state, _ in receipts) == ["commit", "replay"]
    assert receipts[0][1] == receipts[1][1]
    with env["auth"].transaction() as conn:
        conn.execute(
            text("UPDATE identity.users SET account_status='disabled' WHERE user_id=:id"),
            {"id": actor},
        )
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        OperationsRepository.begin_scientific_publication_v2(conn, **binding, expected=expected)


@pytest.mark.parametrize("lineage", [(3600, 4)], indirect=True, ids=["lease"])
def test_scientific_v2_rechecks_clock_after_epoch_wait(lineage):
    env, _, attempt, binding, _, expected, _ = _lineage_request(lineage)
    ready = Future()

    def contend():
        with env["worker"].transaction() as conn:
            conn.exec_driver_sql("SET LOCAL lock_timeout = '10s'")
            ready.set_result(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
            OperationsRepository.begin_scientific_publication_v2(conn, **binding, expected=expected)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with env["migrator"].transaction() as conn:
            conn.execute(
                text("""
                SELECT pg_advisory_xact_lock(hashtextextended(:epoch, 0))
            """),
                {"epoch": f"taqamind.authz_epoch:{binding['organization_id']}"},
            )
            waiting = pool.submit(contend)
            pid = ready.result(timeout=3)
            stop = monotonic() + 2
            while not conn.execute(
                text("""
                SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=:pid
                    AND locktype='advisory' AND NOT granted)
            """),
                {"pid": pid},
            ).scalar_one():
                assert monotonic() < stop and not waiting.done()
                sleep(0.025)
            sleep(4.1)
        with pytest.raises(DatabaseIntegrityError) as denied:
            waiting.result(timeout=5)
        assert denied.value.sqlstate == "55000"
