SET LOCAL ROLE taqamind_job_broker;

CREATE FUNCTION operations._verify_scientific_attempt(
    p_job bigint,p_fence bigint,p_token text,p_request text
) RETURNS operations.scientific_worker_attempts
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
BEGIN
    IF p_token IS NULL OR p_token !~ '^[0-9a-f]{64}$'
       OR p_request IS NULL OR p_request !~ '^[0-9a-f]{64}$' THEN
        RAISE EXCEPTION 'Invalid scientific worker authority' USING ERRCODE='22023';
    END IF;
    SELECT a0.* INTO a FROM operations.scientific_worker_attempts a0
    JOIN operations.job_request_bindings b
      ON (b.organization_id,b.factory_id,b.job_id)=(a0.organization_id,a0.factory_id,a0.job_id)
    WHERE a0.job_id=p_job AND a0.fencing_token=p_fence
      AND a0.worker_principal=SESSION_USER
      AND a0.credential_sha256=pg_catalog.sha256(pg_catalog.convert_to(p_token,'UTF8'))
      AND b.canonical_request_sha256=p_request;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Scientific worker authority denied' USING ERRCODE='42501';
    END IF;
    RETURN a;
END $$;
REVOKE ALL ON FUNCTION operations._verify_scientific_attempt(bigint,bigint,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations._verify_scientific_attempt(bigint,bigint,text,text)
    TO taqamind_artifact_broker;

CREATE FUNCTION operations._lock_scientific_attempt(p_job bigint,p_fence bigint)
RETURNS operations.durable_jobs
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE j operations.durable_jobs%ROWTYPE;
BEGIN
    IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Worker operations require READ COMMITTED' USING ERRCODE='25000';
    END IF;
    SELECT d.* INTO j FROM operations.durable_jobs d
    JOIN operations.scientific_worker_attempts a ON a.job_id=d.job_id
    WHERE d.job_id=p_job AND a.fencing_token=p_fence
      AND d.fencing_token=a.fencing_token AND d.locked_by_worker_id=a.worker_id
    FOR SHARE OF d;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Scientific attempt superseded' USING ERRCODE='55000';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock_shared(pg_catalog.hashtextextended(
        'taqamind.authz_epoch:' || j.organization_id::text,0));
    IF NOT identity._lock_active_scientific_actor(j.requested_by_user_id)
       OR NOT COALESCE(operations._actor_job_authority(
          j.organization_id,j.factory_id,j.requested_by_user_id,j.job_type),false) THEN
        RAISE EXCEPTION 'Scientific actor authority denied' USING ERRCODE='42501';
    END IF;
    IF j.status NOT IN ('leased','running') OR j.cancel_requested_at IS NOT NULL
       OR j.lease_expires_at IS NULL
       OR LEAST(j.lease_expires_at,j.deadline_at) <= pg_catalog.clock_timestamp() THEN
        RAISE EXCEPTION 'Scientific attempt no longer active' USING ERRCODE='55000';
    END IF;
    RETURN j;
END $$;
REVOKE ALL ON FUNCTION operations._lock_scientific_attempt(bigint,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations._lock_scientific_attempt(bigint,bigint)
    TO taqamind_artifact_broker;

CREATE FUNCTION operations._scientific_output_allowed(p_job bigint,p_kind text)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path='' AS $$
    SELECT EXISTS (SELECT 1 FROM operations.job_request_bindings b
                   WHERE b.job_id=p_job AND p_kind=ANY(b.expected_result_kinds))
$$;
REVOKE ALL ON FUNCTION operations._scientific_output_allowed(bigint,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations._scientific_output_allowed(bigint,text)
    TO taqamind_artifact_broker;

CREATE FUNCTION operations._scientific_attempt_is_managed(p_job bigint,p_fence bigint)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path='' AS $$
    SELECT EXISTS (SELECT 1 FROM operations.scientific_worker_attempts a
                   WHERE a.job_id=p_job AND a.fencing_token=p_fence)
$$;
REVOKE ALL ON FUNCTION operations._scientific_attempt_is_managed(bigint,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations._scientific_attempt_is_managed(bigint,bigint)
    TO taqamind_artifact_broker;

CREATE FUNCTION operations._scope_worker_job_write() RETURNS trigger
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF SESSION_USER='taqamind_worker' AND OLD.status IN ('leased','running')
       AND NOT (OLD.lease_expires_at <= pg_catalog.clock_timestamp()
                AND NEW.lease_expires_at IS NULL
                AND NEW.status IN ('failed_retryable','dead_lettered','cancelled'))
       AND EXISTS (
          SELECT 1 FROM operations.scientific_worker_attempts a
          WHERE a.job_id=OLD.job_id AND a.fencing_token=OLD.fencing_token
            AND a.execution_xid IS DISTINCT FROM pg_catalog.pg_current_xact_id()
            AND a.publication_xid IS DISTINCT FROM pg_catalog.pg_current_xact_id()
       ) THEN
        RAISE EXCEPTION 'Scoped worker write requires attempt authority' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION operations._scope_worker_job_write() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations._scope_worker_job_write() TO taqamind_owner;

CREATE FUNCTION operations._scope_worker_publication() RETURNS trigger
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM operations.scientific_worker_attempts a
        WHERE a.job_id=NEW.job_id AND a.fencing_token=NEW.fencing_token
          AND (a.publication_xid IS DISTINCT FROM pg_catalog.pg_current_xact_id()
             OR NOT EXISTS (
                  SELECT 1 FROM operations.scientific_publications_v2 v
                  WHERE v.organization_id=NEW.organization_id AND v.job_id=NEW.job_id
                    AND v.fencing_token=NEW.fencing_token))
    ) THEN
        RAISE EXCEPTION 'Scoped worker requires Canonical V2 authority' USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION operations._scope_worker_publication() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations._scope_worker_publication() TO taqamind_owner;

ALTER FUNCTION operations.get_job_request_binding(bigint,bigint,text)
    RENAME TO _wp04_get_job_request_binding;
REVOKE EXECUTE ON FUNCTION operations._wp04_get_job_request_binding(bigint,bigint,text)
    FROM taqamind_worker;
CREATE FUNCTION operations.get_job_request_binding(
    p_job_id bigint,p_fencing_token bigint,p_worker_id text
) RETURNS SETOF operations.job_request_bindings
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF operations._scientific_attempt_is_managed(p_job_id,p_fencing_token) THEN
        RAISE EXCEPTION 'Scientific worker authority required' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT * FROM operations._wp04_get_job_request_binding(
        p_job_id,p_fencing_token,p_worker_id);
END $$;
REVOKE ALL ON FUNCTION operations.get_job_request_binding(bigint,bigint,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.get_job_request_binding(bigint,bigint,text) TO taqamind_worker;


ALTER FUNCTION operations.fail_durable_job(bigint,bigint,text,boolean,text,text)
    RENAME TO _wp04_fail_durable_job;
REVOKE EXECUTE ON FUNCTION operations._wp04_fail_durable_job(bigint,bigint,text,boolean,text,text)
    FROM taqamind_worker;
CREATE FUNCTION operations.fail_durable_job(
    p_job_id bigint,p_fencing_token bigint,p_worker_id text,
    p_retryable boolean,p_error_class text,p_error_summary text
) RETURNS TABLE (new_status text,rejected_stale boolean)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF operations._scientific_attempt_is_managed(p_job_id,p_fencing_token) THEN
        RAISE EXCEPTION 'Scientific worker authority required' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT * FROM operations._wp04_fail_durable_job(
        p_job_id,p_fencing_token,p_worker_id,p_retryable,p_error_class,p_error_summary);
END $$;
REVOKE ALL ON FUNCTION operations.fail_durable_job(bigint,bigint,text,boolean,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.fail_durable_job(bigint,bigint,text,boolean,text,text)
    TO taqamind_worker;

ALTER FUNCTION operations.heartbeat_durable_job(bigint,bigint,text,integer)
    RENAME TO _wp04_heartbeat_durable_job;
REVOKE EXECUTE ON FUNCTION operations._wp04_heartbeat_durable_job(bigint,bigint,text,integer)
    FROM taqamind_worker;
CREATE FUNCTION operations.heartbeat_durable_job(
    p_job_id bigint,p_fencing_token bigint,p_worker_id text,p_extend_seconds integer DEFAULT 120
) RETURNS TABLE (extended boolean,cancel_requested boolean)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF operations._scientific_attempt_is_managed(p_job_id,p_fencing_token) THEN
        RAISE EXCEPTION 'Scientific worker authority required' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT * FROM operations._wp04_heartbeat_durable_job(
        p_job_id,p_fencing_token,p_worker_id,p_extend_seconds);
END $$;
REVOKE ALL ON FUNCTION operations.heartbeat_durable_job(bigint,bigint,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.heartbeat_durable_job(bigint,bigint,text,integer)
    TO taqamind_worker;
