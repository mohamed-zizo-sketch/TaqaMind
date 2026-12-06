"""Preserve historical evidence and suspend unverified observed publication routes."""

from alembic import op

revision = "0010_observed_ledger_gate"
down_revision = "0009_prediction_abstention"
branch_labels = None
depends_on = None

PUBLISHERS = (
    "analytics.publish_observed_financial_outcome(bigint,bigint,text,text,text,uuid,uuid,uuid,"
    "text,numeric,tstzrange,uuid,uuid,text)",
    "analytics.publish_monitoring_match(bigint,bigint,text,uuid,bigint,text,"
    "numeric,numeric,numeric,text,text)",
    "analytics.publish_monitoring_batch_v2(bigint,bigint,text,uuid,jsonb)",
)


def upgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("""
        ALTER TABLE operations.job_request_bindings
        ADD CONSTRAINT ck_job_request_bindings_observed_authority
        CHECK (job_type NOT IN ('financial_reconciliation', 'monitoring_reconciliation')) NOT VALID
    """)
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    for publisher in PUBLISHERS:
        op.execute(f"REVOKE EXECUTE ON FUNCTION {publisher} FROM taqamind_worker")
    op.execute("SET LOCAL ROLE taqamind_owner")


def downgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("""
        ALTER TABLE operations.job_request_bindings
        DROP CONSTRAINT ck_job_request_bindings_observed_authority
    """)
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    for publisher in PUBLISHERS:
        op.execute(f"GRANT EXECUTE ON FUNCTION {publisher} TO taqamind_worker")
    op.execute("SET LOCAL ROLE taqamind_owner")
