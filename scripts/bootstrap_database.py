"""Initialize and verify local TaqaMind PostgreSQL infrastructure."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from dotenv import dotenv_values
from psycopg import sql

PROJECT_ROOT = Path(__file__).resolve().parents[1]

ADMIN_USER = "taqamind_admin"
SCHEMA_NAME = "taqamind"

BOOTSTRAP_LOCK_ID = 714082611
OWNER = "taqamind_owner"
BROKERS = tuple(
    f"taqamind_{kind}_broker" for kind in ("identity", "job", "artifact", "audit", "publication")
)
# Statement, lock and idle-in-transaction limits from DB-WP00-D.
ROLE_LIMITS = {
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
OPTIONAL_MAIN_ROLES = {
    "AUTH": "taqamind_auth",
    "WORKER": "taqamind_worker",
    "SCANNER": "taqamind_scanner",
    "AUDIT_WRITER": "taqamind_audit_writer",
    "AUDIT_EXPORTER": "taqamind_audit_exporter",
    "MAINTENANCE": "taqamind_maintenance",
    "MONITOR": "taqamind_monitor",
}

INVALID_PASSWORDS = {
    "",
    "CHANGE_ME",
    "YOUR_APP_PASSWORD",
    "YOUR_MIGRATOR_PASSWORD",
    "YOUR_TEST_APP_PASSWORD",
    "YOUR_TEST_MIGRATOR_PASSWORD",
}


class BootstrapError(Exception):
    """Raised when database infrastructure cannot be initialized safely."""


@dataclass(frozen=True, slots=True)
class RoleSettings:
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class EnvironmentSettings:
    host: str
    port: int
    database: str
    application: RoleSettings
    migrator: RoleSettings
    extra_passwords: dict[str, str] = field(default_factory=dict, repr=False)


@dataclass(frozen=True, slots=True)
class AdminSettings:
    host: str
    port: int
    username: str
    password: str = field(repr=False)


def read_environment(path: Path) -> dict[str, str | None]:
    """Read an explicit environment file without modifying os.environ."""

    if not path.is_file():
        raise BootstrapError(f"Missing configuration file: {path.name}")

    return dict(
        dotenv_values(
            dotenv_path=path,
            interpolate=False,
        )
    )


def require_value(
    settings: dict[str, str | None],
    key: str,
) -> str:
    value = settings.get(key)

    if value is None or not value.strip():
        raise BootstrapError(f"Missing configuration value: {key}")

    return value


def require_password(
    settings: dict[str, str | None],
    key: str,
) -> str:
    value = require_value(settings, key)

    if value.strip() in INVALID_PASSWORDS:
        raise BootstrapError(f"Password must be configured: {key}")

    return value


def load_environment(
    settings: dict[str, str | None],
    *,
    expected_database: str,
    expected_app: str,
    expected_migrator: str,
) -> EnvironmentSettings:
    """Validate the expected local database configuration."""

    host = require_value(settings, "POSTGRES_HOST")

    if host != "127.0.0.1":
        raise BootstrapError("Bootstrap supports local PostgreSQL only.")

    try:
        port = int(require_value(settings, "POSTGRES_PORT"))
    except ValueError:
        raise BootstrapError("Invalid PostgreSQL port.") from None

    if not 1 <= port <= 65535:
        raise BootstrapError("PostgreSQL port is out of range.")

    database = require_value(settings, "POSTGRES_DB")
    app_user = require_value(settings, "DB_APP_USER")
    migrator_user = require_value(settings, "DB_MIGRATOR_USER")

    if database != expected_database:
        raise BootstrapError("Unexpected database name.")

    if app_user != expected_app:
        raise BootstrapError("Unexpected application role.")

    if migrator_user != expected_migrator:
        raise BootstrapError("Unexpected migration role.")

    expected_schema = SCHEMA_NAME if database == "taqamind_test" else "pg_catalog"
    if settings.get("DB_SCHEMA", expected_schema) != expected_schema:
        raise BootstrapError("Unexpected database schema.")

    extra_passwords: dict[str, str] = {}
    if database == "taqamind":
        for suffix, expected_role in OPTIONAL_MAIN_ROLES.items():
            user_key = f"DB_{suffix}_USER"
            pass_key = f"DB_{suffix}_PASSWORD"
            if user_key in settings or pass_key in settings:
                configured_user = require_value(settings, user_key)
                if configured_user != expected_role:
                    raise BootstrapError(f"Unexpected role for {user_key}.")
                extra_passwords[expected_role] = require_password(settings, pass_key)

    return EnvironmentSettings(
        host=host,
        port=port,
        database=database,
        application=RoleSettings(
            username=app_user,
            password=require_password(settings, "DB_APP_PASSWORD"),
        ),
        migrator=RoleSettings(
            username=migrator_user,
            password=require_password(settings, "DB_MIGRATOR_PASSWORD"),
        ),
        extra_passwords=extra_passwords,
    )


def load_settings():
    """Load and validate both environments before making changes."""

    main_values = read_environment(PROJECT_ROOT / ".env")
    test_values = read_environment(PROJECT_ROOT / ".env.test")

    main = load_environment(
        main_values,
        expected_database="taqamind",
        expected_app="taqamind_api",
        expected_migrator="taqamind_migrator",
    )

    test = load_environment(
        test_values,
        expected_database="taqamind_test",
        expected_app="taqamind_test_app",
        expected_migrator="taqamind_test_migrator",
    )

    if (main.host, main.port) != (test.host, test.port):
        raise BootstrapError("Main and test databases must use the same local server.")

    admin_user = require_value(main_values, "POSTGRES_USER")

    if admin_user != ADMIN_USER:
        raise BootstrapError("Unexpected administrative role.")

    admin = AdminSettings(
        host=main.host,
        port=main.port,
        username=admin_user,
        password=require_password(main_values, "POSTGRES_PASSWORD"),
    )

    return admin, main, test


def connect_as_admin(
    admin: AdminSettings,
    database: str = "postgres",
) -> psycopg.Connection:
    """Open an administrative connection for infrastructure operations."""

    return psycopg.connect(
        host=admin.host,
        port=admin.port,
        dbname=database,
        user=admin.username,
        password=admin.password,
        connect_timeout=10,
        autocommit=True,
    )


def verify_admin(conn: psycopg.Connection) -> None:
    row = conn.execute(
        """
        SELECT current_user, rolsuper
        FROM pg_roles
        WHERE rolname = current_user
        """
    ).fetchone()

    if conn.info.server_version // 10000 != 17:
        raise BootstrapError("PostgreSQL major version 17 is required.")
    if row != (ADMIN_USER, True):
        raise BootstrapError("Expected administrative role is required.")


def ensure_role(conn: psycopg.Connection, name: str, *, login: bool, password: str | None) -> None:
    """Validate existing accounts without silently changing their credentials."""
    row = conn.execute(
        """
        SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication,
               rolbypassrls, rolinherit
        FROM pg_catalog.pg_roles WHERE rolname = %s
        """,
        (name,),
    ).fetchone()
    if row is not None:
        if row != (login, False, False, False, False, False, False):
            raise BootstrapError(f"Unsafe existing role attributes: {name}")
        return
    query = sql.SQL(
        "CREATE ROLE {} {} NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
    ).format(sql.Identifier(name), sql.SQL("LOGIN" if login else "NOLOGIN"))
    if password is not None:
        # Send a SCRAM verifier to the server rather than embedding the plaintext in DDL.
        encrypted = conn.pgconn.encrypt_password(password.encode(), name.encode(), b"scram-sha-256")
        query += sql.SQL(" PASSWORD {}").format(sql.Literal(encrypted.decode("ascii")))
    conn.execute(query)


def configure_roles(conn, main, test):
    secrets = {
        role.username: role.password
        for environment in (main, test)
        for role in (environment.application, environment.migrator)
    }
    secrets.update(main.extra_passwords)
    roles = set(ROLE_LIMITS) | set(secrets) | {OWNER, *BROKERS}
    for name in sorted(roles):
        ensure_role(
            conn, name, login=name != OWNER and name not in BROKERS, password=secrets.get(name)
        )
    allowed = {(main.migrator.username, parent) for parent in (OWNER, *BROKERS)}
    allowed.add(("taqamind_monitor", "pg_monitor"))
    rows = conn.execute(
        """
        SELECT member.rolname, parent.rolname, m.admin_option, m.inherit_option, m.set_option
        FROM pg_catalog.pg_auth_members m
        JOIN pg_catalog.pg_roles member ON member.oid = m.member
        JOIN pg_catalog.pg_roles parent ON parent.oid = m.roleid
        WHERE member.rolname = ANY(%s) OR parent.rolname = ANY(%s)
        """,
        (sorted(roles), sorted(roles)),
    ).fetchall()
    for member, parent, admin, inherit, can_set in rows:
        if (member, parent) not in allowed or (admin, inherit, can_set) != (False, False, True):
            raise BootstrapError(f"Unexpected membership or grant options: {member}, {parent}")
    existing = {(row[0], row[1]) for row in rows}
    for member, parent in sorted(allowed - existing):
        conn.execute(
            sql.SQL("GRANT {} TO {} WITH INHERIT FALSE, SET TRUE, ADMIN FALSE").format(
                sql.Identifier(parent), sql.Identifier(member)
            )
        )


def configure_foundation(admin, environment):
    """Bootstrap only privileged prerequisites. Alembic owns domain-schema history."""
    with connect_as_admin(admin, environment.database) as conn, conn.transaction():
        verify_admin(conn)
        conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
        conn.execute("GRANT CREATE ON DATABASE taqamind TO taqamind_owner")
        for role, limits in ROLE_LIMITS.items():
            ident = sql.Identifier(role)
            conn.execute(sql.SQL("GRANT CONNECT ON DATABASE taqamind TO {}").format(ident))
            conn.execute(
                sql.SQL("ALTER ROLE {} IN DATABASE taqamind SET search_path TO ''").format(ident)
            )
            for setting, limit in zip(
                ("statement_timeout", "lock_timeout", "idle_in_transaction_session_timeout"),
                limits,
                strict=True,
            ):
                conn.execute(
                    sql.SQL("ALTER ROLE {} IN DATABASE taqamind SET {} TO {}").format(
                        ident, sql.Identifier(setting), sql.Literal(limit)
                    )
                )
        for role in (OWNER, *BROKERS):
            conn.execute(
                sql.SQL("ALTER ROLE {} IN DATABASE taqamind SET search_path TO ''").format(
                    sql.Identifier(role)
                )
            )
        for namespace in ("extensions", "migrations"):
            ns = sql.Identifier(namespace)
            conn.execute(
                sql.SQL("CREATE SCHEMA IF NOT EXISTS {} AUTHORIZATION taqamind_owner").format(ns)
            )
            if conn.execute(
                "SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname = %s",
                (namespace,),
            ).fetchone() != (OWNER,):
                raise BootstrapError(f"Unexpected schema owner: {namespace}")
            conn.execute(sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(ns))
        for ext in ("pgcrypto", "btree_gist", "pg_stat_statements"):
            conn.execute(
                sql.SQL("CREATE EXTENSION IF NOT EXISTS {} WITH SCHEMA extensions").format(
                    sql.Identifier(ext)
                )
            )
            row = conn.execute(
                """
                SELECT n.nspname, pg_get_userbyid(e.extowner)
                FROM pg_extension e JOIN pg_namespace n ON e.extnamespace = n.oid
                WHERE e.extname = %s
                """,
                (ext,),
            ).fetchone()
            if row != ("extensions", ADMIN_USER):
                raise BootstrapError(f"Unexpected extension authority: {ext}")
        conn.execute("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA extensions FROM PUBLIC")
        conn.execute("REVOKE ALL ON ALL TABLES IN SCHEMA extensions FROM PUBLIC")
        conn.execute(
            "GRANT USAGE ON SCHEMA extensions"
            " TO taqamind_owner, taqamind_identity_broker, taqamind_audit_broker,"
            " taqamind_job_broker, taqamind_publication_broker, taqamind_monitor"
        )
        conn.execute(
            "GRANT EXECUTE ON FUNCTION extensions.hmac(bytea,bytea,text)"
            " TO taqamind_identity_broker"
        )
        conn.execute(
            "GRANT EXECUTE ON FUNCTION extensions.gen_random_bytes(integer)"
            " TO taqamind_identity_broker"
        )
        conn.execute(
            "GRANT EXECUTE ON FUNCTION extensions.digest(bytea,text)"
            " TO taqamind_audit_broker, taqamind_job_broker, taqamind_publication_broker"
        )
        conn.execute("GRANT SELECT ON extensions.pg_stat_statements TO taqamind_monitor")
        conn.execute(
            "GRANT EXECUTE ON FUNCTION extensions.pg_stat_statements(boolean) TO taqamind_monitor"
        )
        for role in (OWNER, *BROKERS, *ROLE_LIMITS):
            for kind in ("TABLES", "SEQUENCES", "FUNCTIONS", "TYPES"):
                conn.execute(
                    sql.SQL(
                        "ALTER DEFAULT PRIVILEGES FOR ROLE {} REVOKE ALL ON {} FROM PUBLIC"
                    ).format(sql.Identifier(role), sql.SQL(kind))
                )


def ensure_database(
    conn: psycopg.Connection,
    database: str,
) -> None:
    """Create a missing database without dropping existing data."""

    row = conn.execute(
        """
        SELECT pg_get_userbyid(datdba)
        FROM pg_database
        WHERE datname = %s
        """,
        (database,),
    ).fetchone()

    if row is None:
        conn.execute(
            sql.SQL("CREATE DATABASE {} OWNER {}").format(
                sql.Identifier(database),
                sql.Identifier(ADMIN_USER),
            )
        )

        print(f"[CREATED] Database: {database}")

    else:
        if row[0] != ADMIN_USER:
            raise BootstrapError(f"Unexpected database owner: {database}")

        print(f"[EXISTS] Database: {database}")


def configure_database_access(
    conn: psycopg.Connection,
    environment: EnvironmentSettings,
) -> None:
    """Apply the expected database-level access policy."""

    conn.execute(
        sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(
            sql.Identifier(environment.database)
        )
    )

    for role in (environment.application, environment.migrator):
        conn.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(environment.database),
                sql.Identifier(role.username),
            )
        )

    print(f"[CONFIGURED] Database access: {environment.database}")


def configure_application_timeouts(
    conn: psycopg.Connection,
    environment: EnvironmentSettings,
) -> None:
    """Configure safe transaction timeouts for application roles."""

    timeout_settings = {
        "statement_timeout": "60s",
        "lock_timeout": "10s",
        "idle_in_transaction_session_timeout": "60s",
    }

    for setting, value in timeout_settings.items():
        conn.execute(
            sql.SQL("ALTER ROLE {} IN DATABASE {} SET {} = {}").format(
                sql.Identifier(environment.application.username),
                sql.Identifier(environment.database),
                sql.Identifier(setting),
                sql.Literal(value),
            )
        )

    print(f"[CONFIGURED] Application timeouts: {environment.application.username}")


def configure_schema(
    admin: AdminSettings,
    environment: EnvironmentSettings,
) -> None:
    """Initialize the schema and its least-privilege permissions."""

    with connect_as_admin(admin, environment.database) as conn:
        verify_admin(conn)

        with conn.transaction():
            row = conn.execute(
                """
                SELECT pg_get_userbyid(nspowner)
                FROM pg_namespace
                WHERE nspname = %s
                """,
                (SCHEMA_NAME,),
            ).fetchone()

            if row is None:
                conn.execute(
                    sql.SQL("CREATE SCHEMA {} AUTHORIZATION {}").format(
                        sql.Identifier(SCHEMA_NAME),
                        sql.Identifier(environment.migrator.username),
                    )
                )

                print(f"[CREATED] Schema: {environment.database}.{SCHEMA_NAME}")

            elif row[0] != environment.migrator.username:
                raise BootstrapError(f"Unexpected schema owner: {environment.database}")

            conn.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")

            conn.execute(
                sql.SQL("REVOKE ALL ON SCHEMA {} FROM PUBLIC").format(sql.Identifier(SCHEMA_NAME))
            )

            conn.execute(
                sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(SCHEMA_NAME),
                    sql.Identifier(environment.application.username),
                )
            )

            for role in (
                environment.application,
                environment.migrator,
            ):
                conn.execute(
                    sql.SQL(
                        """
                        ALTER ROLE {}
                        IN DATABASE {}
                        SET search_path TO {}
                        """
                    ).format(
                        sql.Identifier(role.username),
                        sql.Identifier(environment.database),
                        sql.Identifier(SCHEMA_NAME),
                    )
                )

            privileges = conn.execute(
                """
                SELECT
                    has_schema_privilege(%s, %s, 'USAGE'),
                    has_schema_privilege(%s, %s, 'CREATE')
                """,
                (
                    environment.application.username,
                    SCHEMA_NAME,
                    environment.application.username,
                    SCHEMA_NAME,
                ),
            ).fetchone()

            if privileges != (True, False):
                raise BootstrapError("Unsafe application schema permissions.")

    print(f"[CONFIGURED] Schema: {environment.database}.{SCHEMA_NAME}")


def verify_database_isolation(
    conn: psycopg.Connection,
    main: EnvironmentSettings,
    test: EnvironmentSettings,
) -> None:
    """Verify that application and test accounts cannot cross databases."""

    for environment in (main, test):
        for role in (environment.application, environment.migrator):
            row = conn.execute(
                """
                SELECT
                    has_database_privilege(%s, %s, 'CONNECT'),
                    has_database_privilege(%s, %s, 'CONNECT')
                """,
                (
                    role.username,
                    main.database,
                    role.username,
                    test.database,
                ),
            ).fetchone()

            expected = (True, False) if environment.database == main.database else (False, True)

            if row != expected:
                raise BootstrapError(f"Database isolation failed: {role.username}")

            print(f"[PASSED] Database isolation: {role.username}")


def verify_authentication(
    environment: EnvironmentSettings,
) -> None:
    """Verify actual connections using application and migration roles."""

    for role in (environment.application, environment.migrator):
        try:
            with psycopg.connect(
                host=environment.host,
                port=environment.port,
                dbname=environment.database,
                user=role.username,
                password=role.password,
                connect_timeout=10,
            ) as conn:
                row = conn.execute(
                    """
                    SELECT
                        current_database(),
                        current_user,
                        current_schema()
                    """
                ).fetchone()

                expected = (
                    environment.database,
                    role.username,
                    SCHEMA_NAME if environment.database == "taqamind_test" else None,
                )

                if row != expected:
                    raise BootstrapError(f"Unexpected connection identity: {role.username}")

        except psycopg.Error:
            raise BootstrapError(f"Authentication or connection failed: {role.username}") from None

        print(f"[PASSED] Connection: {role.username}")


def verify_application_timeouts(
    environment: EnvironmentSettings,
) -> None:
    """Verify effective application transaction timeouts."""

    role = environment.application

    with psycopg.connect(
        host=environment.host,
        port=environment.port,
        dbname=environment.database,
        user=role.username,
        password=role.password,
        connect_timeout=10,
    ) as conn:
        row = conn.execute(
            """
            SELECT
                current_setting('statement_timeout'),
                current_setting('lock_timeout'),
                current_setting(
                    'idle_in_transaction_session_timeout'
                )
            """
        ).fetchone()

        if row != ("1min", "10s", "1min"):
            raise BootstrapError(f"Unexpected application timeouts: {role.username}")

    print(f"[PASSED] Application timeouts: {role.username}")


def verify_foundation_policies(
    conn: psycopg.Connection,
    main: EnvironmentSettings,
) -> None:
    """Verify per-role search_path, timeouts and live taqamind_api timeout policies."""
    rows = conn.execute(
        """
        SELECT r.rolname, s.setconfig
        FROM pg_catalog.pg_db_role_setting AS s
        JOIN pg_catalog.pg_database AS d ON d.oid = s.setdatabase
        JOIN pg_catalog.pg_roles AS r ON r.oid = s.setrole
        WHERE d.datname = %s
        """,
        (main.database,),
    ).fetchall()

    parsed: dict[str, dict[str, str]] = {}
    for role_name, entries in rows:
        settings_map: dict[str, str] = {}
        for item in entries or ():
            key, _, val = item.partition("=")
            settings_map[key] = val
        parsed[role_name] = settings_map

    for role in (OWNER, *BROKERS):
        if parsed.get(role, {}).get("search_path") not in {'""', ""}:
            raise BootstrapError(f"Missing hardened search_path for role: {role}")

    for role, (stmt_t, lock_t, idle_t) in ROLE_LIMITS.items():
        cfg = parsed.get(role, {})
        if cfg.get("search_path") not in {'""', ""}:
            raise BootstrapError(f"Missing hardened search_path for role: {role}")
        if (
            cfg.get("statement_timeout") != stmt_t
            or cfg.get("lock_timeout") != lock_t
            or cfg.get("idle_in_transaction_session_timeout") != idle_t
        ):
            raise BootstrapError(f"Unexpected DB-WP00-D timeout policy for role: {role}")

    role = main.application
    with psycopg.connect(
        host=main.host,
        port=main.port,
        dbname=main.database,
        user=role.username,
        password=role.password,
        connect_timeout=10,
    ) as app_conn:
        effective = app_conn.execute(
            """
            SELECT
                current_setting('statement_timeout'),
                current_setting('lock_timeout'),
                current_setting('idle_in_transaction_session_timeout')
            """
        ).fetchone()
        if effective != ("5s", "2s", "15s"):
            raise BootstrapError(f"Unexpected effective timeouts for {role.username}: {effective}")

    print("[PASSED] Foundation role timeout & search_path policies")


def bootstrap() -> None:
    """Initialize and verify the local database infrastructure."""

    admin, main, test = load_settings()

    print("[PASSED] Environment configuration")

    with connect_as_admin(admin) as conn:
        verify_admin(conn)

        acquired = conn.execute(
            "SELECT pg_try_advisory_lock(%s)",
            (BOOTSTRAP_LOCK_ID,),
        ).fetchone()[0]

        if not acquired:
            raise BootstrapError("Another database bootstrap is already running.")

        try:
            with conn.transaction():
                configure_roles(conn, main, test)

            for environment in (main, test):
                ensure_database(conn, environment.database)

            for environment in (main, test):
                configure_database_access(conn, environment)

            configure_application_timeouts(conn, test)
            configure_schema(admin, test)
            configure_foundation(admin, main)

            verify_database_isolation(conn, main, test)

            verify_authentication(main)
            verify_authentication(test)
            verify_application_timeouts(test)
            verify_foundation_policies(conn, main)

        finally:
            conn.execute(
                "SELECT pg_advisory_unlock(%s)",
                (BOOTSTRAP_LOCK_ID,),
            )

    print("\nDatabase bootstrap completed successfully.")


def main() -> int:
    try:
        bootstrap()

    except BootstrapError as exc:
        print(f"[FAILED] {exc}", file=sys.stderr)
        return 1

    except psycopg.Error as exc:
        print(
            f"[FAILED] PostgreSQL operation failed. SQLSTATE: {exc.sqlstate or 'UNAVAILABLE'}",
            file=sys.stderr,
        )
        return 1

    except (OSError, UnicodeError):
        print(
            "[FAILED] Unable to read configuration files.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
