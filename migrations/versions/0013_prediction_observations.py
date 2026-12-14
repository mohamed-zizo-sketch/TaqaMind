"""Allow missing historical links only for admitted new Bakery observations."""

from alembic import op

revision = "0013_prediction_observations"
down_revision = "0012_worker_execution_authority"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        GRANT CREATE ON SCHEMA operations TO taqamind_job_broker;
        SET LOCAL ROLE taqamind_job_broker;
        CREATE FUNCTION operations.check_prediction_identity() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
        DECLARE
            job record;
        BEGIN
            FOR job IN
                SELECT r.organization_id, r.factory_id, r.prediction_id,
                       jsonb_agg(jsonb_build_array(r.row_position, r.observation_id, r.record_id)
                                 ORDER BY r.row_position) AS identities,
                       bool_or(r.record_id IS NULL) AS novel
                FROM inserted_predictions r
                GROUP BY r.organization_id, r.factory_id, r.prediction_id
            LOOP
                IF NOT EXISTS (
                    SELECT 1 FROM ml.prediction_executions p
                    JOIN operations.durable_jobs j ON j.organization_id=p.organization_id
                      AND j.factory_id=p.factory_id AND j.job_id=p.source_job_id
                    WHERE p.organization_id=job.organization_id AND p.factory_id=job.factory_id
                      AND p.prediction_id=job.prediction_id
                      AND (
                        (NOT job.novel AND NOT (j.payload_jsonb ? 'prediction_identities_v1'))
                        OR (j.job_type='ml_predict'
                            AND j.payload_jsonb->>'worker_authority'='lease_scoped_v1'
                            AND jsonb_typeof(j.payload_jsonb->'observation_proof')='string'
                            AND j.payload_jsonb->'prediction_identities_v1'=job.identities
                            AND p.row_count=jsonb_array_length(job.identities))
                      )
                ) THEN
                    RAISE EXCEPTION 'Prediction identity mismatch' USING ERRCODE='42501';
                END IF;
            END LOOP;
            RETURN NULL;
        END $$;
        REVOKE ALL ON FUNCTION operations.check_prediction_identity() FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION operations.check_prediction_identity() TO taqamind_owner;
        SET LOCAL ROLE taqamind_owner;
        REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker;
        ALTER TABLE ml.prediction_rows_and_drift ALTER COLUMN record_id DROP NOT NULL;
        CREATE TRIGGER check_prediction_identity AFTER INSERT ON ml.prediction_rows_and_drift
            REFERENCING NEW TABLE AS inserted_predictions
            FOR EACH STATEMENT EXECUTE FUNCTION operations.check_prediction_identity();
    """)


def downgrade() -> None:
    # PostgreSQL enforces this even under FORCE RLS. Never manufacture historical IDs.
    op.execute("""
        ALTER TABLE ml.prediction_rows_and_drift ALTER COLUMN record_id SET NOT NULL;
        DROP TRIGGER check_prediction_identity ON ml.prediction_rows_and_drift;
        SET LOCAL ROLE taqamind_job_broker;
        DROP FUNCTION operations.check_prediction_identity();
        SET LOCAL ROLE taqamind_owner;
    """)
