"""Live migration and protected context checks in a marked disposable PostgreSQL cluster."""

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence import (
    Database,
    DatabaseConfig,
    DatabaseRole,
    SigningKeyLifecycleManager,
)

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires an explicitly marked disposable foundation database.",
)

ROOT = Path(__file__).resolve().parents[3]
WP01_HEAD = "0001_pg17_foundation"
WP02_HEAD = "0003_industrial_artifacts_audit"
WP03_HEAD = "0005_scientific_engines_and_atomic_jobs"
HEAD = "0011_active_bulk_quota_decoupling"


@pytest.fixture()
def deployment():
    config = Config(str(ROOT / "alembic.ini"))
    settings = DatabaseConfig.from_env(
        role=DatabaseRole.MIGRATOR, env_file=os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    )
    if settings.host != "127.0.0.1" or settings.database != "taqamind":
        pytest.fail("Migration tests require the local disposable database.")
    with Database(settings) as db:
        with db.engine.connect() as conn:
            identity = conn.exec_driver_sql(
                """SELECT session_user, pg_catalog.shobj_description(oid, 'pg_database'),
                          pg_catalog.inet_server_addr() = inet '127.0.0.1'
                     FROM pg_catalog.pg_database WHERE datname = current_database()"""
            ).one()
            if tuple(identity) != (
                "taqamind_migrator",
                "TaqaMind disposable DB-WP01 verification",
                True,
            ):
                pytest.fail("Migration tests refused an unmarked database.")
        command.upgrade(config, "head")
        yield config, db


def revision(db):
    with db.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        return conn.exec_driver_sql(
            "SELECT version_num FROM migrations.alembic_version"
        ).scalar_one_or_none()


def test_upgrade_downgrade_and_repeated_upgrade(deployment):
    config, db = deployment
    command.downgrade(config, "base")
    assert revision(db) is None
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    assert revision(db) == HEAD
    command.check(config)


def test_failed_upgrade_is_atomic_and_retryable(deployment):
    config, db = deployment
    command.downgrade(config, "base")
    with db.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        conn.exec_driver_sql("CREATE SCHEMA industrial")
    try:
        with pytest.raises(DBAPIError) as rejected:
            command.upgrade(config, "head")
        assert rejected.value.orig.sqlstate == "42P06"
        assert revision(db) is None
        with db.engine.connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT pg_catalog.to_regnamespace('identity')").scalar_one()
                is None
            )
    finally:
        with db.engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            conn.exec_driver_sql("DROP SCHEMA industrial RESTRICT")
        command.upgrade(config, "head")
    assert revision(db) == HEAD


def test_nonempty_schema_blocks_downgrade_atomically(deployment):
    config, db = deployment
    with db.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        conn.exec_driver_sql("CREATE TABLE industrial.downgrade_guard_fixture (n integer)")
    try:
        with pytest.raises(DBAPIError) as rejected:
            command.downgrade(config, "base")
        assert rejected.value.orig.sqlstate == "2BP01"
        assert revision(db) == HEAD
        with db.engine.connect() as conn:
            assert conn.exec_driver_sql(
                "SELECT relforcerowsecurity FROM pg_catalog.pg_class "
                "WHERE relname = 'context_signing_keys'"
            ).scalar_one()
    finally:
        with db.engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            conn.exec_driver_sql("DROP TABLE industrial.downgrade_guard_fixture")


def test_upgrade_from_exact_db_wp01_foundation_to_head(deployment):
    config, db = deployment
    command.downgrade(config, WP01_HEAD)
    assert revision(db) == WP01_HEAD
    command.upgrade(config, "head")
    assert revision(db) == HEAD
    command.check(config)


def test_upgrade_from_wp02_0003_through_0005(deployment):
    config, db = deployment
    command.downgrade(config, WP02_HEAD)
    assert revision(db) == WP02_HEAD
    command.upgrade(config, WP03_HEAD)
    assert revision(db) == WP03_HEAD
    command.upgrade(config, "head")
    assert revision(db) == HEAD
    command.check(config)


def test_nonempty_signing_keys_blocks_downgrade_55000(deployment):
    """DB-P04 closure: non-empty identity.context_signing_keys refuses downgrade with 55000."""
    config, db = deployment
    maint_cfg = DatabaseConfig.from_env(
        role=DatabaseRole.MAINTENANCE,
        env_file=os.environ["TAQAMIND_MIGRATION_ENV_FILE"],
    )
    with Database(maint_cfg) as maint_db, maint_db.engine.begin() as conn:
        key_id = SigningKeyLifecycleManager.initialize_key(conn)
        assert key_id >= 1
    try:
        with pytest.raises(DBAPIError) as rejected:
            command.downgrade(config, "base")
        assert rejected.value.orig.sqlstate == "55000"
        assert revision(db) == HEAD
        with db.engine.connect() as conn:
            assert conn.exec_driver_sql(
                "SELECT relforcerowsecurity FROM pg_catalog.pg_class "
                "WHERE relname = 'context_signing_keys'"
            ).scalar_one()
    finally:
        with db.engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY"
            )
            conn.exec_driver_sql("DELETE FROM identity.context_signing_keys")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY"
            )


def test_private_verifier_and_transaction_local_context(deployment):
    _, db = deployment
    with db.engine.connect() as conn:
        # The trusted deployment identity creates a rollback-only disposable key.
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        conn.exec_driver_sql(
            "ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY"
        )
        conn.exec_driver_sql(
            """INSERT INTO identity.context_signing_keys(key_id,hmac_secret)
               VALUES (32767, pg_catalog.sha256(pg_catalog.convert_to(
                   gen_random_uuid()::text || gen_random_uuid()::text, 'UTF8')))"""
        )
        conn.exec_driver_sql("ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY")
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_identity_broker")
        # Test-only producer emits no values to the client. There is no runtime signing endpoint.
        conn.exec_driver_sql("""
            DO $fixture$
            DECLARE
                payload text := pg_catalog.concat_ws('|', 'v1', gen_random_uuid(),
                    gen_random_uuid(), gen_random_uuid(), pg_catalog.pg_backend_pid(),
                    pg_catalog.to_char(transaction_timestamp() AT TIME ZONE 'UTC',
                    'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'), '32767');
                mac text;
            BEGIN
                SELECT encode(extensions.hmac(convert_to(payload, 'UTF8'), hmac_secret,
                       'sha256'), 'hex') INTO STRICT mac FROM identity.context_signing_keys
                       WHERE key_id = 32767;
                PERFORM pg_catalog.set_config('app.ctx_payload', payload, true);
                PERFORM pg_catalog.set_config('app.ctx_mac', mac, true);
            END $fixture$
        """)
        assert conn.exec_driver_sql("SELECT identity.context_mac_valid()").scalar_one()
        conn.rollback()
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_identity_broker")
        assert not conn.exec_driver_sql("SELECT identity.context_mac_valid()").scalar_one()
        conn.exec_driver_sql("SELECT pg_catalog.set_config('app.ctx_payload','invalid',true)")
        assert not conn.exec_driver_sql("SELECT identity.context_mac_valid()").scalar_one()


def test_context_verifier_rejects_tampering_and_unauthorized_role(deployment):
    _, db = deployment
    with db.engine.connect() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        conn.exec_driver_sql(
            "ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY"
        )
        conn.exec_driver_sql(
            """INSERT INTO identity.context_signing_keys(key_id, hmac_secret, is_active)
               VALUES
               (32767, pg_catalog.sha256(pg_catalog.convert_to(
                   gen_random_uuid()::text || gen_random_uuid()::text, 'UTF8')), true),
               (32766, pg_catalog.sha256(pg_catalog.convert_to(
                   gen_random_uuid()::text || gen_random_uuid()::text, 'UTF8')), false)"""
        )
        conn.exec_driver_sql("ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY")
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_identity_broker")
        ids_and_ts = conn.exec_driver_sql(
            """SELECT gen_random_uuid()::text, gen_random_uuid()::text, gen_random_uuid()::text,
                      pg_catalog.pg_backend_pid(),
                      pg_catalog.to_char(transaction_timestamp() AT TIME ZONE 'UTC',
                          'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')"""
        ).one()
        sid, oid, uid, pid, tx_ts = ids_and_ts
        valid_payload = f"v1|{sid}|{oid}|{uid}|{pid}|{tx_ts}|32767"
        valid_mac = conn.execute(
            text(
                """SELECT pg_catalog.encode(extensions.hmac(
                       pg_catalog.convert_to(:p, 'UTF8'), hmac_secret, 'sha256'), 'hex')
                   FROM identity.context_signing_keys WHERE key_id = 32767"""
            ),
            {"p": valid_payload},
        ).scalar_one()
        conn.execute(
            text(
                "SELECT pg_catalog.set_config('app.ctx_payload', :p, true),"
                " pg_catalog.set_config('app.ctx_mac', :m, true)"
            ),
            {"p": valid_payload, "m": valid_mac},
        )
        assert conn.exec_driver_sql("SELECT identity.context_mac_valid()").scalar_one()

        tampered_mac = ("0" if valid_mac[0] != "0" else "1") + valid_mac[1:]
        inactive_payload = f"v1|{sid}|{oid}|{uid}|{pid}|{tx_ts}|32766"
        inactive_mac = conn.execute(
            text(
                """SELECT pg_catalog.encode(extensions.hmac(
                       pg_catalog.convert_to(:p, 'UTF8'), hmac_secret, 'sha256'), 'hex')
                   FROM identity.context_signing_keys WHERE key_id = 32766"""
            ),
            {"p": inactive_payload},
        ).scalar_one()
        unknown_payload = f"v1|{sid}|{oid}|{uid}|{pid}|{tx_ts}|32765"
        wrong_pid_payload = f"v1|{sid}|{oid}|{uid}|{pid + 1}|{tx_ts}|32767"
        wrong_ts_payload = f"v1|{sid}|{oid}|{uid}|{pid}|2000-01-01T00:00:00.000000Z|32767"
        upper_uuid_payload = f"v1|{sid.upper()}|{oid}|{uid}|{pid}|{tx_ts}|32767"

        for bad_payload, bad_mac in (
            (valid_payload, tampered_mac),
            (inactive_payload, inactive_mac),
            (unknown_payload, valid_mac),
            (wrong_pid_payload, valid_mac),
            (wrong_ts_payload, valid_mac),
            (upper_uuid_payload, valid_mac),
        ):
            conn.execute(
                text(
                    "SELECT pg_catalog.set_config('app.ctx_payload', :p, true),"
                    " pg_catalog.set_config('app.ctx_mac', :m, true)"
                ),
                {"p": bad_payload, "m": bad_mac},
            )
            assert not conn.exec_driver_sql("SELECT identity.context_mac_valid()").scalar_one()
        conn.rollback()

    api_cfg = DatabaseConfig.from_env(
        role=DatabaseRole.APPLICATION,
        env_file=os.environ["TAQAMIND_MIGRATION_ENV_FILE"],
    )
    with Database(api_cfg) as api_db, api_db.engine.connect() as api_conn:
        for sql_stmt in (
            "SELECT identity.context_mac_valid()",
            "SELECT 1 FROM identity.context_signing_keys",
        ):
            with pytest.raises(DBAPIError) as denied:
                api_conn.exec_driver_sql(sql_stmt)
            assert denied.value.orig.sqlstate == "42501"
            api_conn.rollback()
