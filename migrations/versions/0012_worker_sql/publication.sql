SET LOCAL ROLE taqamind_job_broker;

ALTER FUNCTION operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb)
    RENAME TO _wp04_begin_scientific_publication_v2;
REVOKE EXECUTE ON FUNCTION operations._wp04_begin_scientific_publication_v2(
    uuid,uuid,bigint,bigint,text,text,jsonb) FROM taqamind_worker;

CREATE FUNCTION operations.begin_scientific_publication_v2(
    org uuid,factory uuid,job bigint,fence bigint,worker text,request_hash text,expected jsonb
) RETURNS TABLE (finalization_state text,manifest_sha256 text,published_set_sha256 text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF operations._scientific_attempt_is_managed(job,fence) THEN
        RAISE EXCEPTION 'Scientific worker authority required' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT * FROM operations._wp04_begin_scientific_publication_v2(
        org,factory,job,fence,worker,request_hash,expected);
END $$;
REVOKE ALL ON FUNCTION operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb)
    TO taqamind_worker;

CREATE FUNCTION operations.begin_scoped_scientific_publication(
    p_job bigint,p_fence bigint,p_token text,p_request text,p_expected jsonb
) RETURNS TABLE (finalization_state text,manifest_sha256 text,published_set_sha256 text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
BEGIN
    a := operations._verify_scientific_attempt(p_job,p_fence,p_token,p_request);
    UPDATE operations.scientific_worker_attempts s SET publication_xid=pg_catalog.pg_current_xact_id()
        WHERE s.job_id=p_job AND s.fencing_token=p_fence;

    -- Lock before extracting lease-derived inputs and leave the existing V2 finalizer in charge.
    PERFORM 1 FROM operations.durable_jobs d WHERE d.job_id=p_job FOR UPDATE;
    PERFORM operations.get_scientific_worker_inputs(p_job,p_fence,p_token,p_request);
    RETURN QUERY SELECT * FROM operations._wp04_begin_scientific_publication_v2(
        a.organization_id,a.factory_id,p_job,p_fence,a.worker_id,p_request,p_expected);
END $$;
REVOKE ALL ON FUNCTION operations.begin_scoped_scientific_publication(bigint,bigint,text,text,jsonb)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.begin_scoped_scientific_publication(bigint,bigint,text,text,jsonb)
    TO taqamind_worker;

ALTER FUNCTION operations.reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text)
    RENAME TO _wp04_reconcile_scientific_publication_v2;
REVOKE EXECUTE ON FUNCTION operations._wp04_reconcile_scientific_publication_v2(
    uuid,uuid,bigint,bigint,text,text,text) FROM taqamind_worker;

CREATE FUNCTION operations.reconcile_scientific_publication_v2(
    org uuid,factory uuid,job bigint,fence bigint,worker text,request_hash text,manifest_hash text
) RETURNS TABLE (finalization_state text,manifest_sha256 text,published_set_sha256 text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF operations._scientific_attempt_is_managed(job,fence) THEN
        RAISE EXCEPTION 'Scientific worker authority required' USING ERRCODE='42501';
    END IF;
    RETURN QUERY SELECT * FROM operations._wp04_reconcile_scientific_publication_v2(
        org,factory,job,fence,worker,request_hash,manifest_hash);
END $$;
REVOKE ALL ON FUNCTION operations.reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text)
    TO taqamind_worker;

CREATE FUNCTION operations.reconcile_scoped_scientific_publication(
    job bigint,fence bigint,token text,request_hash text,manifest_hash text
) RETURNS TABLE (finalization_state text,manifest_sha256 text,published_set_sha256 text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
BEGIN
    a := operations._verify_scientific_attempt(job,fence,token,request_hash);
    RETURN QUERY SELECT * FROM operations._wp04_reconcile_scientific_publication_v2(
        a.organization_id,a.factory_id,job,fence,a.worker_id,request_hash,manifest_hash);
END $$;
REVOKE ALL ON FUNCTION operations.reconcile_scoped_scientific_publication(bigint,bigint,text,text,text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.reconcile_scoped_scientific_publication(bigint,bigint,text,text,text)
    TO taqamind_worker;

CREATE FUNCTION operations.get_committed_scientific_results(org uuid,factory uuid,job bigint)
RETURNS TABLE (result_kind text,result_id uuid,content_sha256 text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path='' AS $$
    SELECT r.result_kind,r.result_id,r.content_sha256
    FROM operations.job_finalization_results r
    JOIN operations.job_finalizations f USING (organization_id,factory_id,job_id,fencing_token)
    JOIN operations.scientific_publications_v2 v USING (organization_id,factory_id,job_id,fencing_token)
    JOIN operations.durable_jobs d USING (organization_id,factory_id,job_id)
    WHERE r.organization_id=org AND r.factory_id=factory AND r.job_id=job
      AND org=identity.safe_current_org_id()
      AND identity.has_factory_capability(org,factory,'job:read')
      AND f.state='committed' AND d.status='succeeded'
      AND v.manifest_sha256=f.result_manifest_sha256 AND d.fencing_token=r.fencing_token
    ORDER BY r.result_kind,r.result_id
$$;
REVOKE ALL ON FUNCTION operations.get_committed_scientific_results(uuid,uuid,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.get_committed_scientific_results(uuid,uuid,bigint) TO taqamind_api;

CREATE FUNCTION operations.renew_scientific_worker_job(
    p_job bigint,p_fence bigint,p_token text,p_request text,p_seconds integer
) RETURNS TABLE (extended boolean,cancel_requested boolean)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
BEGIN
    IF p_seconds IS NULL OR p_seconds NOT BETWEEN 1 AND 300 THEN
        RAISE EXCEPTION 'Invalid lease extension' USING ERRCODE='22023';
    END IF;
    a := operations._verify_scientific_attempt(p_job,p_fence,p_token,p_request);
    UPDATE operations.scientific_worker_attempts s SET execution_xid=pg_catalog.pg_current_xact_id()
        WHERE s.job_id=p_job AND s.fencing_token=p_fence;
    PERFORM 1 FROM operations.durable_jobs d WHERE d.job_id=p_job FOR UPDATE;
    PERFORM operations._lock_scientific_attempt(p_job,p_fence);
    RETURN QUERY SELECT * FROM operations._wp04_heartbeat_durable_job(p_job,p_fence,a.worker_id,p_seconds);
END $$;
REVOKE ALL ON FUNCTION operations.renew_scientific_worker_job(bigint,bigint,text,text,integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.renew_scientific_worker_job(bigint,bigint,text,text,integer)
    TO taqamind_worker;

CREATE FUNCTION operations.fail_scientific_worker_job(
    p_job bigint,p_fence bigint,p_token text,p_request text,p_retryable boolean,p_code text
) RETURNS TABLE (new_status text,rejected_stale boolean)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
BEGIN
    IF p_retryable IS NULL OR p_code IS NULL OR p_code !~ '^[A-Z][A-Z0-9_]{0,63}$' THEN
        RAISE EXCEPTION 'Invalid scientific failure code' USING ERRCODE='22023';
    END IF;
    a := operations._verify_scientific_attempt(p_job,p_fence,p_token,p_request);
    UPDATE operations.scientific_worker_attempts s SET execution_xid=pg_catalog.pg_current_xact_id()
        WHERE s.job_id=p_job AND s.fencing_token=p_fence;
    PERFORM 1 FROM operations.durable_jobs d WHERE d.job_id=p_job FOR UPDATE;
    PERFORM operations._lock_scientific_attempt(p_job,p_fence);
    RETURN QUERY SELECT * FROM operations._wp04_fail_durable_job(
        p_job,p_fence,a.worker_id,p_retryable,p_code,'Scientific execution failed');
END $$;
REVOKE ALL ON FUNCTION operations.fail_scientific_worker_job(bigint,bigint,text,text,boolean,text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.fail_scientific_worker_job(bigint,bigint,text,text,boolean,text)
    TO taqamind_worker;
