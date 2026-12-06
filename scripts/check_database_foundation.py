"""Check Alembic drift and foundation controls outside autogenerate's object model."""

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text

from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole
from taqamind.core.persistence.schema import DOMAIN_SCHEMAS

ROOT = Path(__file__).resolve().parents[1]

FORCE_RLS_TABLES = {
    ("identity", "context_signing_keys"),
    ("identity", "organizations"),
    ("identity", "factories"),
    ("identity", "factory_enabled_processes"),
    ("identity", "users"),
    ("identity", "user_credentials"),
    ("identity", "roles"),
    ("identity", "role_permissions"),
    ("identity", "organization_memberships"),
    ("identity", "factory_access_grants"),
    ("identity", "auth_sessions"),
    ("identity", "auth_tokens"),
    ("industrial", "artifact_blobs"),
    ("industrial", "upload_records"),
    ("industrial", "datasets"),
    ("industrial", "dataset_revisions"),
    ("industrial", "dataset_revision_status_events"),
    ("industrial", "mapping_and_unit_approvals"),
    ("industrial", "validation_and_readiness_records"),
    ("industrial", "record_lineage_events"),
    ("industrial", "observed_measurements"),
    ("industrial", "submitted_observation_batches"),
    ("ml", "preprocessing_and_split_records"),
    ("ml", "training_runs"),
    ("ml", "model_versions"),
    ("ml", "active_model_pointers"),
    ("ml", "model_registry_transitions"),
    ("ml", "prediction_executions"),
    ("ml", "prediction_rows_and_drift"),
    ("analytics", "metric_definitions"),
    ("analytics", "approved_material_prices"),
    ("analytics", "approved_energy_tariffs"),
    ("analytics", "indicative_financial_outcomes"),
    ("analytics", "observed_financial_outcomes"),
    ("analytics", "monitoring_matches_and_corrections"),
    ("optimization", "optimization_requests"),
    ("optimization", "solver_policies"),
    ("optimization", "optimization_scenarios"),
    ("optimization", "optimization_results_and_attestations"),
    ("optimization", "human_operational_approvals"),
    ("integration", "integrated_workflows"),
    ("integration", "workflow_idempotency_reservations"),
    ("integration", "integrated_decision_evidence"),
    ("operations", "durable_jobs"),
    ("operations", "job_request_bindings"),
    ("operations", "job_finalizations"),
    ("operations", "job_finalization_results"),
    ("operations", "durable_job_attempts"),
    ("operations", "tenant_resource_quotas"),
    ("operations", "tenant_lifecycle_requests"),
    ("audit", "security_audit_events"),
    ("audit", "legal_hold_records"),
}


def verify_catalog() -> None:
    config = Config(str(ROOT / "alembic.ini"))
    command.check(config)
    settings = DatabaseConfig.from_env(
        role=DatabaseRole.MIGRATOR,
        env_file=os.environ.get("TAQAMIND_MIGRATION_ENV_FILE"),
    )
    with Database(settings) as db, db.engine.begin() as conn:
        conn.exec_driver_sql("SET TRANSACTION READ ONLY")
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        owned = conn.exec_driver_sql(
            "SELECT nspname FROM pg_catalog.pg_namespace "
            "WHERE nspowner = 'taqamind_owner'::pg_catalog.regrole"
        ).scalars()
        if not {*DOMAIN_SCHEMAS, "migrations", "extensions"} <= set(owned):
            raise RuntimeError("Foundation schema ownership drift.")
        status = conn.exec_driver_sql(
            """SELECT c.relrowsecurity, c.relforcerowsecurity,
                      pg_catalog.pg_get_userbyid(c.relowner),
                      p.prosecdef, p.provolatile, p.proconfig,
                      pg_catalog.pg_get_userbyid(p.proowner)
                 FROM pg_catalog.pg_class c, pg_catalog.pg_proc p
                WHERE c.oid = 'identity.context_signing_keys'::pg_catalog.regclass
                  AND p.oid = 'identity.context_mac_valid()'::pg_catalog.regprocedure"""
        ).one()
        if tuple(status) != (
            True,
            True,
            "taqamind_owner",
            False,
            "s",
            ['search_path=""'],
            "taqamind_identity_broker",
        ):
            raise RuntimeError("Signing key RLS, verifier ownership, or function settings drift.")
        policies = sorted(
            tuple(r)
            for r in conn.exec_driver_sql(
                """SELECT policyname, roles, cmd FROM pg_catalog.pg_policies
                    WHERE schemaname = 'identity' AND tablename = 'context_signing_keys'"""
            ).all()
        )
        expected_policies = [
            ("ctx_keys_id_broker_insert", ["taqamind_identity_broker"], "INSERT"),
            ("ctx_keys_id_broker_select", ["taqamind_identity_broker"], "SELECT"),
            ("ctx_keys_id_broker_update", ["taqamind_identity_broker"], "UPDATE"),
        ]
        if policies not in (expected_policies, [expected_policies[1]]):
            raise RuntimeError(f"Signing key policy drift: {policies}")
        leaks = conn.exec_driver_sql(
            """SELECT 1 FROM pg_catalog.pg_roles
                WHERE rolname IN ('taqamind_api','taqamind_auth','taqamind_worker',
                    'taqamind_scanner','taqamind_audit_writer','taqamind_audit_exporter',
                    'taqamind_monitor','taqamind_maintenance')
                  AND (pg_catalog.has_table_privilege(oid, 'identity.context_signing_keys',
                       'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                    OR pg_catalog.has_function_privilege(oid,
                       'identity.context_mac_valid()', 'EXECUTE')
                    OR pg_catalog.has_schema_privilege(oid, 'migrations', 'USAGE,CREATE'))"""
        ).first()
        if leaks:
            raise RuntimeError("Unexpected runtime privileges on protected foundation objects.")
        owner_secdef = conn.execute(
            text(
                """SELECT COUNT(*) FROM pg_catalog.pg_proc p
                 JOIN pg_catalog.pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname = ANY(:schemas)
                  AND p.prosecdef = TRUE
                  AND pg_catalog.pg_get_userbyid(p.proowner) = 'taqamind_owner'"""
            ),
            {"schemas": list(DOMAIN_SCHEMAS)},
        ).scalar_one()
        if owner_secdef != 0:
            raise RuntimeError("Unexpected SECURITY DEFINER function owned by taqamind_owner.")
        if conn.exec_driver_sql("SELECT to_regclass('identity.organizations')").scalar_one():
            rls_rows = {
                (r[0], r[1]): (r[2], r[3])
                for r in conn.execute(
                    text(
                        """SELECT n.nspname, c.relname, c.relrowsecurity, c.relforcerowsecurity
                             FROM pg_catalog.pg_class c
                             JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                            WHERE n.nspname = ANY(:schemas)
                              AND c.relkind IN ('r', 'p')"""
                    ),
                    {"schemas": list(DOMAIN_SCHEMAS)},
                ).fetchall()
            }
            for pair in FORCE_RLS_TABLES:
                if rls_rows.get(pair) != (True, True):
                    raise RuntimeError(f"Missing ENABLE/FORCE RLS on {pair}: {rls_rows.get(pair)}")


if __name__ == "__main__":
    verify_catalog()
    print("Foundation metadata and catalog checks passed.")
