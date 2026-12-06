"""Runtime foundation checks against the isolated PostgreSQL verification database."""

import os
from dataclasses import asdict
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import text

from taqamind.core.persistence import (
    Database,
    DatabaseConfig,
    DatabaseObservation,
    DatabaseRole,
    DatabaseTransactionError,
    Metric,
    Observer,
)


@pytest.fixture
def config():
    if os.environ.get("TAQAMIND_RUN_DB_TESTS") != "1":
        pytest.skip("PostgreSQL integration tests require explicit opt-in.")
    settings = DatabaseConfig.from_env(env_file=".env.test")
    assert (settings.database, settings.username, settings.host) == (
        "taqamind_test",
        "taqamind_test_app",
        "127.0.0.1",
    )
    return settings


def configured(config, **changes):
    return DatabaseConfig.model_validate({**dict(config), **changes})


@pytest.mark.parametrize(
    "key", ["statement_timeout_ms", "lock_timeout_ms", "idle_transaction_timeout_ms"]
)
def test_unbounded_client_timeout_rejected(key):
    with pytest.raises(ValidationError):
        DatabaseConfig(
            host="localhost", database="example", username="app", password="x", **{key: 0}
        )


def test_statement_timeout_and_recovery(config):
    with Database(configured(config, statement_timeout_ms=100)) as db:
        with pytest.raises(DatabaseTransactionError), db.read_transaction() as conn:
            conn.execute(text("SELECT pg_catalog.pg_sleep(2)"))
        with db.read_transaction() as conn:
            assert conn.scalar(text("SELECT 1")) == 1


def test_contended_lock_times_out(config):
    # The UUID-derived key isolates concurrent test runs. Transaction end releases the lock.
    key = uuid4().int % (2**63)
    with Database(configured(config, pool_size=2, lock_timeout_ms=100)) as db:
        with db.transaction() as holder:
            holder.execute(text("SELECT pg_catalog.pg_advisory_xact_lock(:k)"), {"k": key})
            with pytest.raises(DatabaseTransactionError), db.transaction() as contender:
                contender.execute(text("SELECT pg_catalog.pg_advisory_xact_lock(:k)"), {"k": key})
        with db.transaction() as conn:
            assert conn.scalar(text("SELECT pg_catalog.pg_try_advisory_xact_lock(:k)"), {"k": key})


def test_bounded_pool_reports_exhaustion(config):
    samples = []
    settings = configured(config, pool_size=1, max_overflow=0, pool_timeout=1)
    with Database(settings, observer=samples.append) as db:
        with db.transaction():
            with pytest.raises(DatabaseTransactionError), db.transaction():
                pytest.fail("Second simultaneous checkout exceeded hard capacity")
        with db.transaction() as conn:
            assert conn.scalar(text("SELECT 1")) == 1
    assert [s.success for s in samples if s.metric == "acquisition"] == [True, False, True]
    assert all(s.checked_out == s.capacity == 1 for s in samples if s.metric == "pool_busy")


def test_session_settings_cleared_on_reuse(config):
    settings = configured(config, pool_size=1, max_overflow=0, idle_transaction_timeout_ms=25000)
    with Database(settings) as db:
        with db.transaction() as conn:
            pid = conn.scalar(text("SELECT pg_catalog.pg_backend_pid()"))
            conn.execute(text("SET application_name = 'wp01-reuse-probe'"))
        with db.read_transaction() as conn:
            assert conn.scalar(text("SELECT pg_catalog.pg_backend_pid()")) == pid
            assert conn.scalar(text("SHOW application_name")) == "taqamind-application"
            assert conn.scalar(text("SHOW idle_in_transaction_session_timeout")) == "25s"
            assert conn.scalar(text("SHOW transaction_read_only")) == "on"


def test_exact_statement_counts_and_secret_safe_samples(config):
    samples = []
    marker = "private-synthetic-marker"
    with Database(config, observer=samples.append) as db:
        with db.read_transaction() as conn:
            assert (
                conn.scalar(text("SELECT CAST(:private_value AS text)"), {"private_value": marker})
                == marker
            )
        with pytest.raises(DatabaseTransactionError), db.transaction() as conn:
            conn.execute(text("SELECT 1 / 0"))
        db.record_retry(succeeded=False)
        db.record_retry(succeeded=True)
    # SET TRANSACTION READ ONLY, the projection, and the failed arithmetic statement.
    assert [s.success for s in samples if s.metric == "statement"] == [True, True, False]
    assert [s.success for s in samples if s.metric == "transaction"] == [True, False]
    assert [s.success for s in samples if s.metric == "retry"] == [False, True]
    assert sum(s.metric == "rollback" for s in samples) == 1
    assert all(s.elapsed_ms >= 0 for s in samples if s.elapsed_ms is not None)
    for sample in samples:
        values = asdict(sample)
        assert all(
            v is None or isinstance(v, (bool, float, int))
            for k, v in values.items()
            if k != "metric"
        )
        assert marker not in repr(sample)


def test_observer_failure_cannot_abort_transaction(config):
    def broken_sink(sample):
        raise RuntimeError("observer unavailable")

    with Database(config, observer=broken_sink) as db, db.read_transaction() as conn:
        assert conn.scalar(text("SELECT 1")) == 1


def test_additional_roles_and_timeouts_from_env(tmp_path, monkeypatch):
    env_file = tmp_path / ".env.roles"
    env_file.write_text(
        "\n".join(
            [
                "POSTGRES_HOST=127.0.0.1",
                "POSTGRES_PORT=5433",
                "POSTGRES_DB=taqamind",
                "DB_WORKER_USER=taqamind_worker",
                "DB_WORKER_PASSWORD=worker-secret-test-value",
                "DB_MONITOR_USER=taqamind_monitor",
                "DB_MONITOR_PASSWORD=monitor-secret-test-value",
                "DB_SCHEMA=pg_catalog",
                "DB_POOL_SIZE=2",
                "DB_MAX_OVERFLOW=0",
                "DB_STATEMENT_TIMEOUT_MS=5000",
                "DB_LOCK_TIMEOUT_MS=2000",
                "DB_IDLE_TRANSACTION_TIMEOUT_MS=15000",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    for key in (
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "DB_WORKER_USER",
        "DB_WORKER_PASSWORD",
        "DB_MONITOR_USER",
        "DB_MONITOR_PASSWORD",
        "DB_SCHEMA",
        "DB_STATEMENT_TIMEOUT_MS",
        "DB_LOCK_TIMEOUT_MS",
        "DB_IDLE_TRANSACTION_TIMEOUT_MS",
    ):
        monkeypatch.delenv(key, raising=False)

    worker_cfg = DatabaseConfig.from_env(role=DatabaseRole.WORKER, env_file=env_file)
    monitor_cfg = DatabaseConfig.from_env(role=DatabaseRole.MONITOR, env_file=env_file)
    assert worker_cfg.username == "taqamind_worker"
    assert monitor_cfg.username == "taqamind_monitor"
    assert worker_cfg.statement_timeout_ms == 5000
    assert worker_cfg.lock_timeout_ms == 2000
    assert worker_cfg.idle_transaction_timeout_ms == 15000

    with Database(worker_cfg) as db:
        with pytest.raises(TypeError):
            db.record_retry(succeeded=1)  # type: ignore[arg-type]


def test_public_telemetry_contract_exports():
    sample = DatabaseObservation(metric="statement", success=True, elapsed_ms=1.25)
    assert sample.metric == "statement"
    assert sample.success is True
    assert Metric is not None
    assert Observer is not None
