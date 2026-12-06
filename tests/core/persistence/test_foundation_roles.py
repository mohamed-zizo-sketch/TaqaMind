"""Read-only assertions on the PostgreSQL role and ACL catalogs after migration."""

import os
from pathlib import Path

import psycopg
import pytest
from dotenv import dotenv_values

RUNTIMES = {
    "taqamind_api",
    "taqamind_auth",
    "taqamind_worker",
    "taqamind_scanner",
    "taqamind_audit_writer",
    "taqamind_audit_exporter",
    "taqamind_maintenance",
    "taqamind_monitor",
}
BROKERS = {
    "taqamind_identity_broker",
    "taqamind_job_broker",
    "taqamind_publication_broker",
    "taqamind_artifact_broker",
    "taqamind_audit_broker",
}
OWNER = "taqamind_owner"
MIGRATOR = "taqamind_migrator"
SCHEMAS = {
    "identity",
    "industrial",
    "ml",
    "analytics",
    "optimization",
    "integration",
    "operations",
    "audit",
    "migrations",
    "extensions",
}


@pytest.fixture(scope="module")
def catalog():
    if os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1":
        pytest.skip("Requires the isolated migrated PostgreSQL 17 foundation.")
    path = Path(os.environ["TAQAMIND_MIGRATION_ENV_FILE"])
    cfg = dotenv_values(path, interpolate=False)
    assert (cfg["POSTGRES_HOST"], cfg["POSTGRES_DB"], cfg["POSTGRES_USER"]) == (
        "127.0.0.1",
        "taqamind",
        "taqamind_admin",
    )
    with psycopg.connect(
        host=cfg["POSTGRES_HOST"],
        port=cfg["POSTGRES_PORT"],
        dbname=cfg["POSTGRES_DB"],
        user=cfg["POSTGRES_USER"],
        password=cfg["POSTGRES_PASSWORD"],
        connect_timeout=5,
    ) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        assert conn.info.server_version // 10000 == 17
        yield conn


def test_role_attributes_and_edges(catalog):
    expected = RUNTIMES | BROKERS | {OWNER, MIGRATOR}
    flags = catalog.execute(
        """
        SELECT rolname,rolcanlogin,rolsuper,rolcreaterole,rolcreatedb,rolreplication,
               rolbypassrls,rolinherit FROM pg_roles WHERE rolname = ANY(%s)
        """,
        (sorted(expected),),
    ).fetchall()
    assert {r for r, *_ in flags} == expected
    assert all(
        login == (name in RUNTIMES or name == MIGRATOR) and not any(excess)
        for name, login, *excess in flags
    )
    edges = set(
        catalog.execute(
            """
        SELECT m.rolname,p.rolname,g.admin_option,g.inherit_option,g.set_option
        FROM pg_auth_members g JOIN pg_roles p ON p.oid=g.roleid JOIN pg_roles m ON m.oid=g.member
        WHERE m.rolname=ANY(%s) OR p.rolname=ANY(%s)
        """,
            (sorted(expected), sorted(expected)),
        ).fetchall()
    )
    assert edges == {(MIGRATOR, p, False, False, True) for p in {OWNER, *BROKERS}} | {
        ("taqamind_monitor", "pg_monitor", False, False, True)
    }


def test_runtime_schema_and_database_privileges(catalog):
    owners = dict(
        catalog.execute(
            "SELECT nspname,pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname=ANY(%s)",
            (sorted(SCHEMAS),),
        ).fetchall()
    )
    assert owners == dict.fromkeys(SCHEMAS, OWNER)
    for runtime in sorted(RUNTIMES):
        assert catalog.execute(
            """
            SELECT has_database_privilege(%s,current_database(),'CONNECT'),
                   has_database_privilege(%s,current_database(),'CREATE,TEMP'),
                   EXISTS(SELECT 1 FROM pg_namespace WHERE has_schema_privilege(%s,oid,'CREATE')),
                   has_schema_privilege(%s,'migrations','USAGE'),
                   has_database_privilege(%s,'taqamind_test','CONNECT')
            """,
            (runtime,) * 5,
        ).fetchone() == (True, False, False, False, False)
    assert catalog.execute("""
        SELECT pg_get_userbyid(relowner) FROM pg_class
        WHERE oid='migrations.alembic_version'::regclass
        """).fetchone() == (OWNER,)


def test_public_privilege_lockdown(catalog):
    assert not catalog.execute("""
        SELECT 1 FROM pg_database d, aclexplode(coalesce(d.datacl, acldefault('d',d.datdba))) a
        WHERE d.datname=current_database() AND a.grantee=0
        """).fetchall()
    assert not catalog.execute(
        """
        SELECT 1 FROM pg_namespace n, aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a
        WHERE n.nspname=ANY(%s) AND a.grantee=0
        """,
        (sorted(SCHEMAS | {"public"}),),
    ).fetchall()
    assert not catalog.execute(
        """
        SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace,
        aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE n.nspname=ANY(%s) AND a.grantee=0
        """,
        (sorted(SCHEMAS),),
    ).fetchall()
    for role in {OWNER, *BROKERS, MIGRATOR}:
        # Default function EXECUTE would be public without the owner's global revocation.
        assert catalog.execute(
            """
            SELECT NOT EXISTS (SELECT 1 FROM aclexplode(d.defaclacl) a WHERE a.grantee=0)
            FROM pg_default_acl d WHERE d.defaclrole=%s::regrole
              AND d.defaclobjtype='f' AND d.defaclnamespace=0
            """,
            (role,),
        ).fetchone() == (True,)


def test_extension_custody_and_privileges(catalog):
    rows = catalog.execute("""
        SELECT e.extname,n.nspname,pg_get_userbyid(e.extowner)
        FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace
        WHERE e.extname IN ('pgcrypto','btree_gist','pg_stat_statements')
        """).fetchall()
    assert {r[0] for r in rows} == {"pgcrypto", "btree_gist", "pg_stat_statements"}
    assert all((ns, owner) == ("extensions", "taqamind_admin") for _, ns, owner in rows)
    assert catalog.execute("""
        SELECT has_function_privilege('taqamind_identity_broker',
                   'extensions.hmac(bytea,bytea,text)','EXECUTE'),
               has_function_privilege('taqamind_api','extensions.hmac(bytea,bytea,text)','EXECUTE')
        """).fetchone() == (True, False)


def test_role_timeout_and_search_path_policies(catalog):
    expected_limits = {
        "taqamind_migrator": ("10min", "5s", "30s"),
        "taqamind_api": ("5s", "2s", "15s"),
        "taqamind_auth": ("3s", "1s", "10s"),
        "taqamind_worker": ("5min", "2s", "30s"),
        "taqamind_scanner": ("30s", "2s", "15s"),
        "taqamind_audit_writer": ("3s", "1s", "10s"),
        "taqamind_audit_exporter": ("2min", "2s", "30s"),
        "taqamind_maintenance": ("30min", "5s", "60s"),
        "taqamind_monitor": ("5s", "1s", "10s"),
    }
    rows = catalog.execute(
        """
        SELECT r.rolname, s.setconfig
        FROM pg_catalog.pg_db_role_setting AS s
        JOIN pg_catalog.pg_database AS d ON d.oid = s.setdatabase
        JOIN pg_catalog.pg_roles AS r ON r.oid = s.setrole
        WHERE d.datname = current_database()
        """
    ).fetchall()
    parsed = {
        role_name: dict(item.partition("=")[0::2] for item in (entries or ()))
        for role_name, entries in rows
    }
    for role in BROKERS | {OWNER}:
        assert parsed[role]["search_path"] in {'""', ""}
    for role, limits in expected_limits.items():
        cfg = parsed[role]
        assert cfg["search_path"] in {'""', ""}
        assert (
            cfg["statement_timeout"],
            cfg["lock_timeout"],
            cfg["idle_in_transaction_session_timeout"],
        ) == limits


def test_monitor_observability_and_api_least_privilege(catalog):
    assert catalog.execute(
        """
        SELECT has_schema_privilege('taqamind_monitor', 'extensions', 'USAGE'),
               has_table_privilege('taqamind_monitor', 'extensions.pg_stat_statements', 'SELECT'),
               has_function_privilege(
                   'taqamind_monitor', 'extensions.pg_stat_statements(boolean)', 'EXECUTE'
               ),
               has_table_privilege('taqamind_api', 'extensions.pg_stat_statements', 'SELECT'),
               has_table_privilege('taqamind_api', 'identity.context_signing_keys', 'SELECT'),
               has_function_privilege('taqamind_api', 'identity.context_mac_valid()', 'EXECUTE'),
               has_schema_privilege('taqamind_api', 'migrations', 'USAGE,CREATE')
        """
    ).fetchone() == (True, True, True, False, False, False, False)
