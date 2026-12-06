"""Separate receipt reconciliation and serialize completion with account revocation."""

from alembic import op

revision = "0008_publication_completion_authority"
down_revision = "0007_scientific_publication_v2"
branch_labels = None
depends_on = None

COMMIT = "operations.commit_job_finalization(bigint,bigint,text)"
PREVIOUS_COMMIT = "operations._commit_job_finalization_v2(bigint,bigint,text)"
RECONCILE = "operations.reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text)"
ACCOUNT_LOCK = "identity._lock_active_scientific_actor(uuid)"
ACCOUNT_CHANGE = "identity._serialize_scientific_actor_change()"


def upgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("GRANT CREATE ON SCHEMA identity TO taqamind_identity_broker")
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    op.execute("""
        CREATE FUNCTION identity._lock_active_scientific_actor(actor uuid)
        RETURNS boolean
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $$
        BEGIN
            PERFORM pg_catalog.pg_advisory_xact_lock_shared(pg_catalog.hashtextextended(
                'taqamind.scientific_actor:' || actor::text, 0));
            PERFORM 1 FROM identity.users u
                WHERE u.user_id = actor AND u.account_status = 'active' AND u.deleted_at IS NULL;
            RETURN FOUND;
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {ACCOUNT_LOCK} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ACCOUNT_LOCK} TO taqamind_job_broker")
    op.execute("""
        CREATE FUNCTION identity._serialize_scientific_actor_change()
        RETURNS trigger LANGUAGE plpgsql SET search_path = '' AS $$
        BEGIN
            PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
                'taqamind.scientific_actor:' || OLD.user_id::text, 0));
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {ACCOUNT_CHANGE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {ACCOUNT_CHANGE} TO taqamind_owner")
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    op.execute(f"ALTER FUNCTION {COMMIT} RENAME TO _commit_job_finalization_v2")
    op.execute(f"""
        REVOKE EXECUTE ON FUNCTION {PREVIOUS_COMMIT}
        FROM taqamind_worker, taqamind_publication_broker
    """)
    _create_finalizer()
    _create_reconciler()
    op.execute(f"REVOKE ALL ON FUNCTION {COMMIT}, {RECONCILE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {COMMIT}, {RECONCILE} TO taqamind_worker")
    op.execute(f"GRANT EXECUTE ON FUNCTION {COMMIT} TO taqamind_publication_broker")
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("""
        CREATE TRIGGER serialize_scientific_actor_update
        BEFORE UPDATE OF account_status, deleted_at ON identity.users
        FOR EACH ROW WHEN (OLD.account_status IS DISTINCT FROM NEW.account_status OR
                           OLD.deleted_at IS DISTINCT FROM NEW.deleted_at)
        EXECUTE FUNCTION identity._serialize_scientific_actor_change()
    """)
    op.execute("""
        CREATE TRIGGER serialize_scientific_actor_delete
        BEFORE DELETE ON identity.users
        FOR EACH ROW EXECUTE FUNCTION identity._serialize_scientific_actor_change()
    """)
    op.execute("REVOKE CREATE ON SCHEMA identity FROM taqamind_identity_broker")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")


def _create_finalizer() -> None:
    op.execute("""
        CREATE FUNCTION operations.commit_job_finalization(
            p_job_id bigint, p_fencing_token bigint, p_worker_id text
        ) RETURNS TABLE (job_status text, published_set_sha256 text)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            j operations.durable_jobs%ROWTYPE;
        BEGIN
            SELECT d.* INTO j FROM operations.durable_jobs d
            JOIN operations.job_finalizations f
              ON f.organization_id = d.organization_id AND f.factory_id = d.factory_id
             AND f.job_id = d.job_id
            WHERE f.job_id = p_job_id AND f.fencing_token = p_fencing_token
              AND f.worker_id = p_worker_id AND f.state = 'open'
              AND f.xact_id = pg_catalog.pg_current_xact_id_if_assigned();
            IF NOT FOUND THEN
                RAISE EXCEPTION 'No open scientific finalization in this transaction'
                    USING ERRCODE='55000';
            END IF;

            SELECT r.job_status, r.published_set_sha256 INTO STRICT job_status, published_set_sha256
            FROM operations._commit_job_finalization_v2(p_job_id, p_fencing_token, p_worker_id) r;
            IF NOT identity._lock_active_scientific_actor(j.requested_by_user_id)
               OR NOT COALESCE(operations._actor_job_authority(
                   j.organization_id, j.factory_id, j.requested_by_user_id, j.job_type), false) THEN
                RAISE EXCEPTION 'Scientific actor authority revoked while finalizing'
                    USING ERRCODE='42501';
            END IF;
            IF j.lease_expires_at IS NULL OR j.deadline_at IS NULL OR
                LEAST(j.lease_expires_at, j.deadline_at) <= pg_catalog.clock_timestamp() THEN
                RAISE EXCEPTION 'Scientific publication expired at completion'
                    USING ERRCODE='55000';
            END IF;
            RETURN NEXT;
        END
        $$
    """)


def _create_reconciler() -> None:
    op.execute("""
        CREATE FUNCTION operations.reconcile_scientific_publication_v2(
            org uuid, factory uuid, job bigint, fence bigint, worker text,
            request_hash text, manifest_hash text
        ) RETURNS TABLE (
            finalization_state text, manifest_sha256 text, published_set_sha256 text
        ) LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            binding operations.job_request_bindings%ROWTYPE;
            receipt operations.job_finalizations%ROWTYPE;
        BEGIN
            IF pg_catalog.current_setting('transaction_read_only') <> 'on'
                OR pg_catalog.current_setting('transaction_isolation') <> 'read committed'
                OR pg_catalog.pg_current_xact_id_if_assigned() IS NOT NULL THEN
                RAISE EXCEPTION 'Reconciliation requires a read-only READ COMMITTED transaction'
                    USING ERRCODE='25000';
            END IF;
            IF org IS NULL OR factory IS NULL OR job IS NULL OR fence IS NULL OR fence < 1
                OR worker IS NULL
                OR pg_catalog.length(pg_catalog.btrim(worker)) NOT BETWEEN 1 AND 200
                OR request_hash IS NULL OR request_hash !~ '^[0-9a-f]{64}$'
                OR manifest_hash IS NULL OR manifest_hash !~ '^[0-9a-f]{64}$' THEN
                RAISE EXCEPTION 'Invalid reconciliation request' USING ERRCODE='22023';
            END IF;
            SELECT b.* INTO binding FROM operations.job_request_bindings b
            WHERE b.organization_id = org AND b.factory_id = factory AND b.job_id = job
              AND b.canonical_request_sha256 = request_hash;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Receipt reconciliation denied' USING ERRCODE='42501';
            END IF;
            PERFORM pg_catalog.pg_advisory_xact_lock_shared(pg_catalog.hashtextextended(
                'taqamind.authz_epoch:' || org::text, 0));
            IF NOT COALESCE(operations._actor_job_authority(
                org, factory, binding.requested_by_user_id, binding.job_type), false) THEN
                RAISE EXCEPTION 'Receipt reconciliation denied' USING ERRCODE='42501';
            END IF;
            SELECT f.* INTO receipt FROM operations.job_finalizations f
            JOIN operations.scientific_publications_v2 h
              ON h.organization_id = f.organization_id AND h.factory_id = f.factory_id
             AND h.job_id = f.job_id AND h.fencing_token = f.fencing_token
             AND h.manifest_sha256 = f.result_manifest_sha256
            WHERE f.organization_id = org AND f.factory_id = factory AND f.job_id = job
              AND f.fencing_token = fence AND f.worker_id = worker AND f.state = 'committed'
              AND f.canonical_request_sha256 = request_hash;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'No committed V2 receipt for this worker attempt'
                    USING ERRCODE='55000';
            END IF;
            IF receipt.result_manifest_sha256 IS DISTINCT FROM manifest_hash THEN
                RAISE EXCEPTION 'Conflicting scientific publication replay' USING ERRCODE='23505';
            END IF;
            RETURN QUERY SELECT 'replay_committed'::text, receipt.result_manifest_sha256,
                receipt.published_set_sha256;
        END
        $$
    """)


def downgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("DROP TRIGGER serialize_scientific_actor_update ON identity.users")
    op.execute("DROP TRIGGER serialize_scientific_actor_delete ON identity.users")
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    op.execute(f"DROP FUNCTION {RECONCILE}")
    op.execute(f"DROP FUNCTION {COMMIT}")
    op.execute(f"ALTER FUNCTION {PREVIOUS_COMMIT} RENAME TO commit_job_finalization")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION {COMMIT} TO taqamind_worker, taqamind_publication_broker"
    )
    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    op.execute(f"DROP FUNCTION {ACCOUNT_LOCK}")
    op.execute(f"DROP FUNCTION {ACCOUNT_CHANGE}")
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")
