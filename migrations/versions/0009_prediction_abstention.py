"""Represent scientific abstentions as NULL with content-addressed parent evidence."""

from alembic import op

revision = "0009_prediction_abstention"
down_revision = "0008_publication_completion_authority"
branch_labels = None
depends_on = None

ROWS = "ml.prediction_rows_and_drift"
PREDICTION = (
    "ml.publish_prediction_execution(bigint,bigint,text,uuid,uuid,uuid,text,text,uuid,"
    "boolean,jsonb)"
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute(f"ALTER TABLE {ROWS} ALTER COLUMN predicted_value DROP NOT NULL")
    op.execute(f"""
        ALTER TABLE {ROWS} ADD CONSTRAINT ck_prd_abstention_shape CHECK (
            (prediction_status = 'abstained' AND predicted_value IS NULL AND drift_score IS NULL)
            OR (prediction_status IN ('issued', 'flagged_drift') AND predicted_value IS NOT NULL)
        ) NOT VALID
    """)
    _replace_publisher(check_artifact=True)


def _replace_publisher(*, check_artifact: bool) -> None:
    op.execute("GRANT CREATE ON SCHEMA ml TO taqamind_publication_broker")
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    guard = (
        """
        IF EXISTS (
            SELECT 1 FROM pg_catalog.jsonb_array_elements(batch) AS r
            WHERE r->>'prediction_status' = 'abstained'
        ) THEN
            SELECT * INTO STRICT binding FROM ml._require_open_finalization(
                job, fence, worker, 'prediction_execution');
            IF NOT EXISTS (
                SELECT 1 FROM industrial.artifact_blobs a
                WHERE a.organization_id = binding.organization_id AND a.artifact_id = artifact
                  AND (a.factory_id IS NULL OR a.factory_id = binding.factory_id)
                  AND a.content_sha256 = payload_hash
                  AND a.lifecycle_state = 'admitted' AND a.scan_status = 'clean'
            ) THEN
                RAISE EXCEPTION 'Abstention requires the bound prediction evidence artifact'
                    USING ERRCODE='23514';
            END IF;
        END IF;
    """
        if check_artifact
        else ""
    )
    op.execute(f"""
        CREATE OR REPLACE FUNCTION ml.publish_prediction_execution(
            job bigint, fence bigint, worker text, model uuid, request_revision uuid,
            engineered_revision uuid, receipt_hash text, payload_hash text, artifact uuid,
            synthetic boolean, batch jsonb
        ) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            binding operations.job_request_bindings%ROWTYPE;
        BEGIN
            IF pg_catalog.jsonb_typeof(batch) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Prediction child set must be an array' USING ERRCODE='22023';
            END IF;
            IF pg_catalog.jsonb_array_length(batch) > 10000
                OR pg_catalog.octet_length(batch::text) > 8388608 THEN
                RAISE EXCEPTION 'Prediction child set exceeds the transport budget'
                    USING ERRCODE='22023';
            END IF;
            {guard}
            RETURN ml._publish_prediction_execution_v0(
                job, fence, worker, model, request_revision, engineered_revision,
                receipt_hash, payload_hash, artifact, synthetic, batch);
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {PREDICTION} FROM PUBLIC")
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA ml FROM taqamind_publication_broker")


def downgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    # PostgreSQL rejects the downgrade atomically when a legitimate abstention exists.
    op.execute(f"ALTER TABLE {ROWS} ALTER COLUMN predicted_value SET NOT NULL")
    op.execute(f"ALTER TABLE {ROWS} DROP CONSTRAINT ck_prd_abstention_shape")
    _replace_publisher(check_artifact=False)
