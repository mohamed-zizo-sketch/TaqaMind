"""Versioned, non-operational Bakery decision and report snapshots."""

from alembic import op

revision = "0014_bakery_report_history"
down_revision = "0013_prediction_observations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE integration.bakery_reports (
            organization_id uuid NOT NULL,
            factory_id uuid NOT NULL,
            prediction_id uuid NOT NULL,
            revision integer NOT NULL CHECK (revision > 0),
            actor_id uuid NOT NULL DEFAULT identity.safe_current_user_id(),
            saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            document text NOT NULL CHECK (octet_length(document) BETWEEN 2 AND 1048576
                AND jsonb_typeof(document::jsonb)='object'),
            seal text NOT NULL CHECK (seal ~ '^[0-9a-f]{64}$'),
            PRIMARY KEY (organization_id,factory_id,prediction_id,revision),
            FOREIGN KEY (organization_id,factory_id,prediction_id)
                REFERENCES ml.prediction_executions(organization_id,factory_id,prediction_id)
        );
        CREATE INDEX ix_bakery_reports_recent ON integration.bakery_reports
            (organization_id, factory_id, saved_at DESC, prediction_id, revision DESC);
        ALTER TABLE integration.bakery_reports ENABLE ROW LEVEL SECURITY;
        ALTER TABLE integration.bakery_reports FORCE ROW LEVEL SECURITY;
        REVOKE ALL ON integration.bakery_reports FROM PUBLIC,taqamind_api;
        GRANT SELECT,INSERT(organization_id,factory_id,prediction_id,revision,document,seal)
            ON integration.bakery_reports TO taqamind_api;
        CREATE POLICY scoped_report ON integration.bakery_reports FOR ALL TO taqamind_api
        USING (
            organization_id=identity.safe_current_org_id()
            AND identity.has_factory_capability(organization_id,factory_id,'ml:read')
            AND identity.has_factory_capability(organization_id,factory_id,'ml:execute')
            AND identity.has_factory_capability(organization_id,factory_id,'dataset:read')
            AND identity.has_factory_capability(organization_id,factory_id,'artifact:read')
            AND identity.has_factory_capability(organization_id,factory_id,'job:read')
            AND identity.has_factory_capability(organization_id,factory_id,'analytics:create')
            AND identity.has_factory_capability(organization_id,factory_id,'optimization:execute')
            AND identity.has_factory_capability(organization_id,factory_id,'integration:execute')
        );
    """)


def downgrade() -> None:
    # Do not depend on SELECT visibility under FORCE RLS.
    op.execute("""
        LOCK TABLE integration.bakery_reports IN ACCESS EXCLUSIVE MODE;
        ALTER TABLE integration.bakery_reports ADD CONSTRAINT empty_history CHECK (false);
        DROP TABLE integration.bakery_reports;
    """)
