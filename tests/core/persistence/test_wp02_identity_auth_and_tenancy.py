"""Live PG17 tests for identity, auth, signing keys, RLS isolation, and last-admin races."""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from taqamind.core.persistence import (
    AuthPersistenceRepository,
    Database,
    DatabaseAuthorizationError,
    DatabaseConfig,
    DatabaseIntegrityError,
    DatabaseRole,
    PersistenceError,
    ScientificCatalogReconciler,
    SessionContextBinder,
    SigningKeyLifecycleManager,
    TenancyRepository,
)

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires an explicitly marked disposable foundation database.",
)

ROOT = Path(__file__).resolve().parents[3]


def _make_role_db(role: DatabaseRole) -> Database:
    env_file = os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    cfg = DatabaseConfig.from_env(role=role, env_file=env_file)
    if cfg.host != "127.0.0.1" or cfg.database != "taqamind":
        pytest.fail("Live identity/tenancy tests require local disposable taqamind DB.")
    return Database(cfg)


@pytest.fixture()
def live_identity_env():
    config = Config(str(ROOT / "alembic.ini"))
    migrator = _make_role_db(DatabaseRole.MIGRATOR)
    with migrator.engine.connect() as conn:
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
            pytest.fail("Refused to run live WP02 tests against unmarked database.")
    command.upgrade(config, "head")

    maint = _make_role_db(DatabaseRole.MAINTENANCE)
    auth_db = _make_role_db(DatabaseRole.AUTH)
    api_db = _make_role_db(DatabaseRole.APPLICATION)
    worker_db = _make_role_db(DatabaseRole.WORKER)

    with maint.engine.begin() as conn:
        SigningKeyLifecycleManager.initialize_key(conn)
    with migrator.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        ScientificCatalogReconciler.sync_to_database(conn)

    try:
        yield {
            "migrator": migrator,
            "maint": maint,
            "auth": auth_db,
            "api": api_db,
            "worker": worker_db,
        }
    finally:
        # Leave context_signing_keys empty after teardown so DB-WP01 base downgrade tests work.
        with migrator.engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY"
            )
            conn.exec_driver_sql("DELETE FROM identity.context_signing_keys")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY"
            )
        for db in (worker_db, api_db, auth_db, maint, migrator):
            db.dispose()


def _create_user(auth_repo: AuthPersistenceRepository, auth_db: Database, email: str):
    with auth_db.engine.begin() as conn:
        return auth_repo.create_user_with_password(
            conn,
            email=email,
            display_name="Operator User",
            raw_password="Correct-Horse-Battery-99!",
        )


def test_identity_auth_tokens_and_signing_key_lifecycle(live_identity_env) -> None:
    auth_db = live_identity_env["auth"]
    api_db = live_identity_env["api"]
    worker_db = live_identity_env["worker"]
    maint = live_identity_env["maint"]
    auth_repo = AuthPersistenceRepository()

    email = f"Alice.WP02+{uuid4().hex[:8]}@Example.COM"
    user = _create_user(auth_repo, auth_db, email)
    assert user.email_normalized == email.lower()

    # Case-insensitive email uniqueness enforced.
    with pytest.raises(DatabaseIntegrityError) as dup_exc:
        _create_user(auth_repo, auth_db, email.upper())
    assert dup_exc.value.sqlstate == "23505"

    # Argon2id password verification + wrong-password denial + disabled denial.
    with auth_db.engine.begin() as conn:
        ok = auth_repo.verify_user_password(
            conn, email=email.lower(), raw_password="Correct-Horse-Battery-99!"
        )
        assert ok is not None and ok.user_id == user.user_id
        assert (
            auth_repo.verify_user_password(conn, email=email.lower(), raw_password="wrong") is None
        )

    with live_identity_env["migrator"].engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_identity_broker")
        conn.execute(
            text("UPDATE identity.users SET account_status = 'disabled' WHERE user_id = :uid"),
            {"uid": user.user_id},
        )
    with auth_db.engine.begin() as conn:
        assert (
            auth_repo.verify_user_password(
                conn, email=email, raw_password="Correct-Horse-Battery-99!"
            )
            is None
        )

    # Single-use auth token issuance & replay rejection.
    with auth_db.engine.begin() as conn:
        issued_tok = auth_repo.issue_auth_token(
            conn,
            user_id=user.user_id,
            token_purpose="email_verify",
            expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        consumed = auth_repo.consume_auth_token(
            conn, raw_token=issued_tok.raw_token, expected_purpose="email_verify"
        )
        assert consumed is not None and consumed.user_id == user.user_id
        replay = auth_repo.consume_auth_token(
            conn, raw_token=issued_tok.raw_token, expected_purpose="email_verify"
        )
        assert replay is None

    # Signing key lifecycle (taqamind_maintenance only).
    with maint.engine.begin() as conn:
        new_kid = SigningKeyLifecycleManager.rotate_key(conn, deactivate_previous=False)
        assert new_kid >= 2
        assert SigningKeyLifecycleManager.deactivate_key(conn, key_id=new_kid) is True

    # Runtime roles must receive 42501 on context_signing_keys & signing-key RPCs.
    for role_db in (api_db, auth_db, worker_db):
        with role_db.engine.connect() as conn:
            for stmt in (
                "SELECT 1 FROM identity.context_signing_keys",
                "SELECT identity.initialize_context_signing_key()",
                "SELECT identity.rotate_context_signing_key(false)",
                "SELECT identity.deactivate_context_signing_key(1::smallint)",
            ):
                with pytest.raises(DBAPIError) as denied:
                    conn.exec_driver_sql(stmt)
                assert denied.value.orig.sqlstate == "42501"
                conn.rollback()


def test_session_binding_suspension_forgery_readonly_and_pool_hygiene(
    live_identity_env,
) -> None:
    auth_db = live_identity_env["auth"]
    api_db = live_identity_env["api"]
    auth_repo = AuthPersistenceRepository()

    u1 = _create_user(auth_repo, auth_db, f"ctx1+{uuid4().hex[:8]}@example.com")
    with auth_db.engine.begin() as conn:
        org_a, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"org-a-{uuid4().hex[:6]}",
            display_name="Org A",
            kms_key_alias="kms/org-a",
            initial_admin_user_id=u1.user_id,
        )
        issued = auth_repo.create_session(
            conn,
            user_id=u1.user_id,
            organization_id=org_a,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            ip_address="127.0.0.1",
            user_agent="pytest-agent",
        )

    # Read-only transaction binds verified context and reads cleanly.
    with api_db.engine.connect() as conn:
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        claims = SessionContextBinder.bind_verified_session(
            conn, raw_session_token=issued.raw_token
        )
        assert claims.active_organization_id == org_a
        assert claims.user_id == u1.user_id
        assert conn.exec_driver_sql("SELECT identity.safe_current_org_id()").scalar_one() == org_a
        conn.rollback()

    # DISCARD ALL / fresh connection must NOT inherit any bound tenant context.
    with api_db.engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT identity.safe_current_org_id()").scalar_one() is None

    # Forged payload/MAC rejected by RLS / verified queries.
    with api_db.engine.connect() as conn:
        conn.execute(
            text(
                "SELECT pg_catalog.set_config('app.ctx_payload', :p, true), "
                "pg_catalog.set_config('app.ctx_mac', :m, true)"
            ),
            {
                "p": f"v1|{uuid4()}|{org_a}|{u1.user_id}|999999|2026-12-05T00:00:00.000000Z|1",
                "m": "0" * 64,
            },
        )
        assert conn.exec_driver_sql("SELECT identity.safe_current_org_id()").scalar_one() is None
        conn.rollback()

    # Suspended organization refuses session binding.
    with live_identity_env["migrator"].engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_identity_broker")
        conn.execute(
            text(
                "UPDATE identity.organizations SET status = 'suspended' WHERE organization_id = :o"
            ),
            {"o": org_a},
        )
    with api_db.engine.connect() as conn:
        with pytest.raises(DatabaseAuthorizationError):
            SessionContextBinder.bind_verified_session(conn, raw_session_token=issued.raw_token)
        conn.rollback()

    # Reactivate org then revoke session -> binding refused.
    with live_identity_env["migrator"].engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_identity_broker")
        conn.execute(
            text("UPDATE identity.organizations SET status = 'active' WHERE organization_id = :o"),
            {"o": org_a},
        )
    with auth_db.engine.begin() as conn:
        assert auth_repo.revoke_session(conn, session_id=issued.session.session_id) is True
    with api_db.engine.connect() as conn:
        with pytest.raises(DatabaseAuthorizationError):
            SessionContextBinder.bind_verified_session(conn, raw_session_token=issued.raw_token)


def test_multi_tenant_isolation_custom_roles_factories_and_concurrent_last_admin(
    live_identity_env,
) -> None:
    auth_db = live_identity_env["auth"]
    api_db = live_identity_env["api"]
    auth_repo = AuthPersistenceRepository()

    admin1 = _create_user(auth_repo, auth_db, f"adm1+{uuid4().hex[:8]}@example.com")
    admin2 = _create_user(auth_repo, auth_db, f"adm2+{uuid4().hex[:8]}@example.com")
    viewer = _create_user(auth_repo, auth_db, f"view+{uuid4().hex[:8]}@example.com")
    org_b_user = _create_user(auth_repo, auth_db, f"orgb+{uuid4().hex[:8]}@example.com")

    with auth_db.engine.begin() as conn:
        org_a, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"org-iso-a-{uuid4().hex[:6]}",
            display_name="Org Iso A",
            kms_key_alias="kms/a",
            initial_admin_user_id=admin1.user_id,
        )
        org_b, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"org-iso-b-{uuid4().hex[:6]}",
            display_name="Org Iso B",
            kms_key_alias="kms/b",
            initial_admin_user_id=org_b_user.user_id,
        )
        sess_a1 = auth_repo.create_session(
            conn,
            user_id=admin1.user_id,
            organization_id=org_a,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        sess_b = auth_repo.create_session(
            conn,
            user_id=org_b_user.user_id,
            organization_id=org_b,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    # Org A admin provisions two factories, viewer & second admin memberships, and custom role.
    with api_db.engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess_a1.raw_token)
        admin_role_id = TenancyRepository.get_role_id(
            conn, organization_id=org_a, role_code="org_admin"
        )
        viewer_role_id = TenancyRepository.get_role_id(
            conn, organization_id=org_a, role_code="plant_viewer"
        )
        assert admin_role_id is not None and viewer_role_id is not None

        TenancyRepository.assign_membership(conn, user_id=admin2.user_id, role_id=admin_role_id)
        viewer_mem_id = TenancyRepository.assign_membership(
            conn, user_id=viewer.user_id, role_id=viewer_role_id
        )

        fac_1 = TenancyRepository.create_factory(
            conn,
            organization_id=org_a,
            sector_code="textile",
            factory_code="TEX-01",
            display_name="Textile Plant 1",
        )
        fac_2 = TenancyRepository.create_factory(
            conn,
            organization_id=org_a,
            sector_code="textile",
            factory_code="TEX-02",
            display_name="Textile Plant 2",
        )
        TenancyRepository.enable_factory_process(
            conn,
            organization_id=org_a,
            factory_id=fac_1.factory_id,
            sector_code="textile",
            process_code="weaving",
        )
        # Grant viewer access only on fac_1, NOT fac_2.
        TenancyRepository.grant_factory_access(
            conn, membership_id=viewer_mem_id, factory_id=fac_1.factory_id, access_level="viewer"
        )
        custom_role_id = TenancyRepository.create_custom_role(
            conn,
            role_code="line_auditor",
            display_name="Line Auditor",
            permissions=["factory:read", "dataset:read"],
        )
        TenancyRepository.update_custom_role_permissions(
            conn, role_id=custom_role_id, permissions=["factory:read"]
        )
        roster = TenancyRepository.get_visible_users(conn)
        assert len(roster) == 3

    with auth_db.engine.begin() as conn:
        sess_a2 = auth_repo.create_session(
            conn,
            user_id=admin2.user_id,
            organization_id=org_a,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        sess_viewer = auth_repo.create_session(
            conn,
            user_id=viewer.user_id,
            organization_id=org_a,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    # Viewer can read fac_1, CANNOT see fac_2, CANNOT create factory or grant access (42501).
    with api_db.engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess_viewer.raw_token)
        visible_factories = TenancyRepository.list_factories(conn, organization_id=org_a)
        assert [f.factory_id for f in visible_factories] == [fac_1.factory_id]
        assert (
            TenancyRepository.has_factory_capability(
                conn,
                organization_id=org_a,
                factory_id=fac_2.factory_id,
                capability_code="factory:read",
            )
            is False
        )
        assert TenancyRepository.update_own_display_name(conn, display_name="Renamed Viewer")

    with api_db.engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess_viewer.raw_token)
        with pytest.raises(DatabaseAuthorizationError):
            TenancyRepository.create_factory(
                conn,
                organization_id=org_a,
                sector_code="textile",
                factory_code="TEX-DENIED",
                display_name="Denied",
            )
        conn.rollback()

    # Cross-tenant isolation: Org B sees 0 factories/users belonging to Org A.
    with api_db.engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess_b.raw_token)
        assert TenancyRepository.list_factories(conn, organization_id=org_a) == []
        assert [m.user_id for m in TenancyRepository.get_visible_users(conn)] == [
            org_b_user.user_id
        ]
        conn.rollback()

    # Concurrency race behind Barrier(2): both Org A admins race to revoke each other concurrently.
    barrier = Barrier(2)

    def _race_revoke(actor_token: str, target_uid) -> str:
        barrier.wait(timeout=10)
        try:
            with api_db.engine.begin() as conn:
                SessionContextBinder.bind_verified_session(conn, raw_session_token=actor_token)
                TenancyRepository.revoke_or_demote_membership(
                    conn, target_user_id=target_uid, new_status="revoked"
                )
            return "committed"
        except PersistenceError as exc:
            return f"rejected:{exc.sqlstate or type(exc).__name__}"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_race_revoke, sess_a1.raw_token, admin2.user_id)
        f2 = pool.submit(_race_revoke, sess_a2.raw_token, admin1.user_id)
        outcomes = [f1.result(timeout=20), f2.result(timeout=20)]

    assert outcomes.count("committed") == 1
    assert any(o.startswith("rejected:") for o in outcomes)
    # Exactly one active admin MUST remain in Org A!
    surviving_token = sess_a1.raw_token if outcomes[0] == "committed" else sess_a2.raw_token
    with api_db.engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=surviving_token)
        active_admins = [
            m
            for m in TenancyRepository.get_visible_users(conn)
            if m.role_code == "org_admin" and m.membership_status == "active"
        ]
        assert len(active_admins) == 1
        with pytest.raises(PersistenceError) as last_exc:
            TenancyRepository.revoke_or_demote_membership(
                conn, target_user_id=active_admins[0].user_id, new_status="revoked"
            )
        assert last_exc.value.sqlstate == "P0001"
