"""Execute production revisions under the verified deployment owner in one transaction."""

import os

from alembic import context

from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole
from taqamind.core.persistence.schema import DOMAIN_SCHEMAS, metadata


# Database bootstrap owns migrations and extensions. Domain tables belong to Alembic.
def include_name(name, type_, parent_names):
    if type_ == "schema":
        return name in DOMAIN_SCHEMAS
    if (
        type_ == "table"
        and parent_names.get("schema_name") == "audit"
        and name is not None
        and name.startswith("security_audit_events_")
    ):
        return False
    return True


def run_online() -> None:
    settings = DatabaseConfig.from_env(
        role=DatabaseRole.MIGRATOR,
        env_file=os.environ.get("TAQAMIND_MIGRATION_ENV_FILE"),
    )
    if settings.username != "taqamind_migrator":
        raise RuntimeError("Production revisions require the dedicated migration login.")

    with Database(settings) as db, db.engine.begin() as conn:
        info = conn.exec_driver_sql(
            """SELECT session_user, current_user, current_database(),
                      current_setting('server_version_num')::int / 10000,
                      pg_catalog.pg_has_role(session_user, 'taqamind_owner', 'SET')"""
        ).one()
        if tuple(info) != (
            settings.username,
            settings.username,
            settings.database,
            17,
            True,
        ):
            raise RuntimeError("Unexpected migration identity, database, role membership or major.")
        conn.exec_driver_sql("SET LOCAL search_path = pg_catalog")
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        # Serialize CLI invocations before Alembic checks the current revision.
        conn.exec_driver_sql("SELECT pg_catalog.pg_advisory_xact_lock(714082612)")
        owners = conn.exec_driver_sql(
            """SELECT nspname, pg_catalog.pg_get_userbyid(nspowner)
                 FROM pg_catalog.pg_namespace
                WHERE nspname IN ('migrations','extensions')"""
        ).all()
        if dict(owners) != dict.fromkeys(("migrations", "extensions"), "taqamind_owner"):
            raise RuntimeError("Migration and extension namespaces require verified bootstrap.")
        installed = conn.exec_driver_sql(
            """SELECT e.extname FROM pg_catalog.pg_extension e
                 JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
                WHERE n.nspname = 'extensions'"""
        ).scalars()
        if not {"pgcrypto", "btree_gist", "pg_stat_statements"} <= set(installed):
            raise RuntimeError("Required extensions are missing from the protected namespace.")
        context.configure(
            connection=conn,
            target_metadata=metadata,
            include_schemas=True,
            include_name=include_name,
            version_table_schema="migrations",
            compare_type=True,
            compare_server_default=True,
            transactional_ddl=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    raise RuntimeError("Foundation migrations require online catalog and identity checks.")
run_online()
