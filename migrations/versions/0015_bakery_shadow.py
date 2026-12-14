"""Lab-only, immutable self-reported batch measurements and shadow snapshots."""

from alembic import op

revision = "0015_bakery_shadow"
down_revision = "0014_bakery_report_history"
branch_labels = depends_on = None


def upgrade():
    op.execute("""
    DO $$ BEGIN
      IF current_database() <> 'taqamind' OR inet_server_port() <> 55442 OR
          inet_server_addr() IS DISTINCT FROM '127.0.0.1'::inet THEN
        RAISE EXCEPTION 'Isolated bakery only';
      END IF;
    END $$;
    CREATE TABLE integration.bakery_performance (
      organization_id uuid NOT NULL, factory_id uuid NOT NULL, prediction_id uuid NOT NULL,
      row_position integer NOT NULL CHECK (row_position BETWEEN -1 AND 99),
      actor_id uuid NOT NULL DEFAULT identity.safe_current_user_id(),
      saved_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      document text NOT NULL CHECK(octet_length(document) BETWEEN 2 AND 262144
        AND jsonb_typeof(document::jsonb)='object'),
      seal text NOT NULL CHECK(seal ~ '^[0-9a-f]{64}$'),
      PRIMARY KEY (organization_id,factory_id,prediction_id,row_position),
      FOREIGN KEY (organization_id,factory_id,prediction_id)
        REFERENCES ml.prediction_executions(organization_id,factory_id,prediction_id)
    );
    ALTER TABLE integration.bakery_performance ENABLE ROW LEVEL SECURITY;
    ALTER TABLE integration.bakery_performance FORCE ROW LEVEL SECURITY;
    REVOKE ALL ON integration.bakery_performance FROM PUBLIC,taqamind_api;
    GRANT SELECT, INSERT(organization_id,factory_id,prediction_id,row_position,document,seal)
      ON integration.bakery_performance TO taqamind_api;
    CREATE POLICY performance_reader ON integration.bakery_performance FOR SELECT TO taqamind_api
    USING (
      organization_id=identity.safe_current_org_id()
      AND identity.has_factory_capability(organization_id,factory_id,'ml:read')
      AND identity.has_factory_capability(organization_id,factory_id,'dataset:read')
      AND identity.has_factory_capability(organization_id,factory_id,'artifact:read'));
    CREATE POLICY performance_recorder ON integration.bakery_performance FOR INSERT TO taqamind_api
    WITH CHECK (
      organization_id=identity.safe_current_org_id() AND actor_id=identity.safe_current_user_id()
      AND identity.has_factory_capability(organization_id,factory_id,'ml:read')
      AND identity.has_factory_capability(organization_id,factory_id,'dataset:read')
      AND identity.has_factory_capability(organization_id,factory_id,'artifact:read')
      AND identity.has_factory_capability(organization_id,factory_id,'ml:execute')
      AND identity.has_factory_capability(organization_id,factory_id,'dataset:update')
      AND (row_position=-1 OR EXISTS(SELECT 1 FROM ml.prediction_rows_and_drift r
        WHERE (r.organization_id,r.factory_id,r.prediction_id,r.row_position)=
        (bakery_performance.organization_id,bakery_performance.factory_id,
         bakery_performance.prediction_id,bakery_performance.row_position))));
    """)


def downgrade():
    op.execute("""LOCK TABLE integration.bakery_performance IN ACCESS EXCLUSIVE MODE;
    ALTER TABLE integration.bakery_performance ADD CONSTRAINT empty_performance CHECK(false);
    DROP TABLE integration.bakery_performance;""")

