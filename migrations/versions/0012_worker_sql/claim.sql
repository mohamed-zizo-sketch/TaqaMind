SET LOCAL ROLE taqamind_job_broker;
ALTER FUNCTION operations.claim_next_durable_job(text,integer) RENAME TO _wp04_claim_next_durable_job;
REVOKE EXECUTE ON FUNCTION operations._wp04_claim_next_durable_job(text,integer) FROM taqamind_worker;

CREATE FUNCTION operations._claim_durable_job(
    p_worker_id TEXT,
    p_lease_seconds integer,
    p_scientific_only boolean
)
RETURNS TABLE (
    job_id BIGINT, organization_id UUID, factory_id UUID, requested_by_user_id UUID,
    job_type TEXT, payload_jsonb JSONB, fencing_token BIGINT, attempt_count SMALLINT,
    lease_expires_at TIMESTAMPTZ
)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
AS $$
DECLARE
    v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
    v_lease_until TIMESTAMPTZ;
    v_cand_org UUID;
    v_quota RECORD;
    v_live_leases INTEGER;
    v_job RECORD;
BEGIN
    IF p_worker_id IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_worker_id)) < 1
       OR pg_catalog.char_length(p_worker_id) > 200 THEN
        RAISE EXCEPTION 'DB-C04: Non-blank worker_id required' USING ERRCODE = '22004';
    END IF;

    FOR v_cand_org IN
        SELECT DISTINCT ON (dj.organization_id) dj.organization_id
        FROM operations.durable_jobs AS dj
        WHERE dj.status IN ('queued', 'failed_retryable')
          AND (
              (p_scientific_only AND dj.payload_jsonb->>'worker_authority'='lease_scoped_v1'
               AND dj.job_type IN ('ml_train','ml_predict','batch_predict','financial_valuation',
                                   'or_solve','integrated_cei','dataset_validation'))
              OR (NOT p_scientific_only
                  AND dj.payload_jsonb->>'worker_authority' IS DISTINCT FROM 'lease_scoped_v1')
          )
          AND dj.available_at <= v_now
          AND dj.cancel_requested_at IS NULL
          AND dj.deadline_at > v_now
        ORDER BY dj.organization_id, dj.priority ASC, dj.available_at ASC
    LOOP
        SELECT * INTO v_quota FROM operations.tenant_resource_quotas AS trq
        WHERE trq.organization_id = v_cand_org FOR UPDATE SKIP LOCKED;
        IF NOT FOUND THEN
            CONTINUE;
        END IF;

        v_now := pg_catalog.clock_timestamp();
        v_lease_until := v_now + pg_catalog.make_interval(
            secs => GREATEST(1, COALESCE(p_lease_seconds, 120))
        );

        SELECT COUNT(*)::integer INTO v_live_leases
        FROM operations.durable_jobs AS adj
        WHERE adj.organization_id = v_cand_org
          AND adj.status IN ('leased', 'running')
          AND adj.lease_expires_at > v_now;

        UPDATE operations.tenant_resource_quotas
        SET active_leased_jobs = v_live_leases, updated_at = v_now
        WHERE operations.tenant_resource_quotas.organization_id = v_cand_org;

        IF v_live_leases >= v_quota.max_concurrent_jobs THEN
            CONTINUE;
        END IF;

        LOOP
            SELECT dj.* INTO v_job FROM operations.durable_jobs AS dj
            WHERE dj.organization_id = v_cand_org
              AND dj.status IN ('queued', 'failed_retryable')
          AND (
              (p_scientific_only AND dj.payload_jsonb->>'worker_authority'='lease_scoped_v1'
               AND dj.job_type IN ('ml_train','ml_predict','batch_predict','financial_valuation',
                                   'or_solve','integrated_cei','dataset_validation'))
              OR (NOT p_scientific_only
                  AND dj.payload_jsonb->>'worker_authority' IS DISTINCT FROM 'lease_scoped_v1')
          )
              AND dj.available_at <= v_now
              AND dj.cancel_requested_at IS NULL
              AND dj.deadline_at > v_now
            ORDER BY dj.priority ASC, dj.available_at ASC, dj.job_id ASC
            FOR UPDATE SKIP LOCKED LIMIT 1;
            EXIT WHEN NOT FOUND;

            IF NOT COALESCE(
                operations._actor_job_authority(
                    v_job.organization_id, v_job.factory_id,
                    v_job.requested_by_user_id, v_job.job_type
                ),
                FALSE
            ) THEN
                UPDATE operations.durable_jobs AS dj
                SET status = 'cancelled', cancel_requested_at = v_now,
                    locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
                WHERE dj.job_id = v_job.job_id;
                INSERT INTO operations.durable_job_attempts (
                    organization_id, factory_id, job_id, attempt_number, fencing_token,
                    worker_id, outcome_status, error_class, started_at, finished_at
                ) VALUES (
                    v_job.organization_id, v_job.factory_id, v_job.job_id,
                    GREATEST(1, v_job.attempt_count), GREATEST(1, v_job.fencing_token),
                    p_worker_id, 'permission_revoked', 'SubmitterAuthorityRevoked',
                    v_now, v_now
                );
                CONTINUE;
            END IF;

            UPDATE operations.tenant_resource_quotas
            SET active_leased_jobs = v_live_leases + 1, updated_at = v_now
            WHERE operations.tenant_resource_quotas.organization_id = v_cand_org;

            UPDATE operations.durable_jobs AS dj
            SET status = 'leased',
                fencing_token = dj.fencing_token + 1,
                attempt_count = dj.attempt_count + 1,
                locked_by_worker_id = p_worker_id,
                lease_expires_at = LEAST(v_lease_until, v_job.deadline_at),
                updated_at = v_now
            WHERE dj.job_id = v_job.job_id
            RETURNING dj.job_id, dj.organization_id, dj.factory_id,
                dj.requested_by_user_id, dj.job_type, dj.payload_jsonb,
                dj.fencing_token, dj.attempt_count, dj.lease_expires_at
            INTO job_id, organization_id, factory_id, requested_by_user_id,
                job_type, payload_jsonb, fencing_token, attempt_count, lease_expires_at;

            INSERT INTO operations.durable_job_attempts (
                organization_id, factory_id, job_id, attempt_number, fencing_token,
                worker_id, outcome_status, started_at
            ) VALUES (
                organization_id, factory_id, job_id, attempt_count, fencing_token,
                p_worker_id, 'leased', v_now
            );

            RETURN NEXT;
            RETURN;
        END LOOP;
    END LOOP;
END;
$$;
REVOKE ALL ON FUNCTION operations._claim_durable_job(text,integer,boolean) FROM PUBLIC;

CREATE FUNCTION operations.claim_next_durable_job(p_worker_id text,p_lease_seconds integer DEFAULT 120)
RETURNS TABLE (job_id bigint,organization_id uuid,factory_id uuid,requested_by_user_id uuid,
    job_type text,payload_jsonb jsonb,fencing_token bigint,attempt_count smallint,lease_expires_at timestamptz)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path='' AS $$
    SELECT * FROM operations._claim_durable_job(p_worker_id,p_lease_seconds,false)
$$;
REVOKE ALL ON FUNCTION operations.claim_next_durable_job(text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.claim_next_durable_job(text,integer) TO taqamind_worker;

CREATE FUNCTION operations.claim_scientific_worker_job(lease_seconds integer)
RETURNS TABLE (job_id bigint,organization_id uuid,factory_id uuid,fencing_token bigint,
    worker_id text,lease_token text,lease_expires_at timestamptz,
    job_type text,canonical_request_sha256 text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE claimed record;
        binding operations.job_request_bindings%ROWTYPE;
        credential text;
        owner_id text;
BEGIN
    IF SESSION_USER <> 'taqamind_worker' OR lease_seconds IS NULL
       OR lease_seconds NOT BETWEEN 1 AND 300 THEN
        RAISE EXCEPTION 'Invalid scientific claim' USING ERRCODE='22023';
    END IF;
    owner_id := 'scientific:' || pg_catalog.gen_random_uuid()::text;
    SELECT * INTO claimed FROM operations._claim_durable_job(owner_id,lease_seconds,true);
    IF NOT FOUND THEN RETURN; END IF;
    SELECT b.* INTO STRICT binding FROM operations.job_request_bindings b
      WHERE b.organization_id=claimed.organization_id AND b.job_id=claimed.job_id;
    credential := pg_catalog.replace(pg_catalog.gen_random_uuid()::text,'-','') ||
                  pg_catalog.replace(pg_catalog.gen_random_uuid()::text,'-','');
    INSERT INTO operations.scientific_worker_attempts (
        organization_id,factory_id,job_id,fencing_token,worker_principal,worker_id,credential_sha256
    ) VALUES (
        binding.organization_id,binding.factory_id,binding.job_id,claimed.fencing_token,
        SESSION_USER,owner_id,pg_catalog.sha256(pg_catalog.convert_to(credential,'UTF8'))
    );
    RETURN QUERY SELECT binding.job_id,binding.organization_id,binding.factory_id,claimed.fencing_token,
        owner_id,credential,claimed.lease_expires_at,binding.job_type,binding.canonical_request_sha256;
END $$;
REVOKE ALL ON FUNCTION operations.claim_scientific_worker_job(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.claim_scientific_worker_job(integer) TO taqamind_worker;
