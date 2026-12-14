SET LOCAL ROLE taqamind_artifact_broker;

CREATE FUNCTION industrial.stage_scientific_worker_artifact(
    p_job bigint,p_fence bigint,p_token text,p_request text,p_kind text,
    p_digest text,p_size bigint,p_media text
) RETURNS TABLE (artifact_id uuid,storage_bucket text,storage_key text,
                 storage_generation bigint,lifecycle_state text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
        j operations.durable_jobs%ROWTYPE;
        existing industrial.artifact_blobs%ROWTYPE;
        path text;
        asset uuid;
        kms text;
BEGIN
    IF p_kind IS NULL OR p_digest IS NULL OR p_digest !~ '^[0-9a-f]{64}$'
       OR p_size IS NULL OR p_size NOT BETWEEN 1 AND 268435456 OR p_media IS NULL
       OR (p_kind='model_version' AND p_media <> 'application/octet-stream')
       OR (p_kind<>'model_version' AND p_media <> 'application/json') THEN
        RAISE EXCEPTION 'Invalid scientific artifact declaration' USING ERRCODE='22023';
    END IF;
    a := operations._verify_scientific_attempt(p_job,p_fence,p_token,p_request);
    j := operations._lock_scientific_attempt(p_job,p_fence);
    IF NOT operations._scientific_output_allowed(p_job,p_kind) THEN
        RAISE EXCEPTION 'Scientific artifact purpose denied' USING ERRCODE='42501';
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
        'taqamind.worker-artifact:' || p_job::text || ':' || p_fence::text || ':' || p_kind,0));
    IF LEAST(j.lease_expires_at,j.deadline_at) <= pg_catalog.clock_timestamp() THEN
        RAISE EXCEPTION 'Scientific attempt expired while staging' USING ERRCODE='55000';
    END IF;
    SELECT b.* INTO existing FROM industrial.scientific_worker_artifacts s
    JOIN industrial.artifact_blobs b ON b.artifact_id=s.artifact_id
    WHERE s.job_id=p_job AND s.fencing_token=p_fence AND s.output_kind=p_kind;
    IF FOUND THEN
        IF (existing.content_sha256,existing.byte_size,existing.media_type)
           IS DISTINCT FROM (p_digest,p_size,p_media) THEN
            RAISE EXCEPTION 'Conflicting scientific artifact retry' USING ERRCODE='23505';
        END IF;
        IF existing.lifecycle_state NOT IN ('pending_admission','admitted')
           OR existing.scan_status='quarantined' THEN
            RAISE EXCEPTION 'Scientific output has been rejected or retired' USING ERRCODE='55000';
        END IF;
        RETURN QUERY SELECT existing.artifact_id,existing.storage_bucket,existing.storage_key,
                            existing.storage_generation,existing.lifecycle_state;
        RETURN;
    END IF;
    SELECT o.kms_key_alias INTO STRICT kms FROM identity.organizations o
        WHERE o.organization_id=a.organization_id;
    path := pg_catalog.format('org/%s/fac/%s/job/%s/%s/%s/sha256/%s',
        a.organization_id,a.factory_id,p_job,p_fence,p_kind,p_digest);
    INSERT INTO industrial.artifact_blobs AS b (
        organization_id,factory_id,content_sha256,byte_size,media_type,
        storage_bucket,storage_key,kms_key_ref,classification
    ) VALUES (a.organization_id,a.factory_id,p_digest,p_size,p_media,
              'taqamind-worker-private',path,kms,'confidential_customer')
    RETURNING b.artifact_id INTO asset;
    INSERT INTO industrial.scientific_worker_artifacts VALUES (
        a.organization_id,a.factory_id,p_job,p_fence,p_kind,asset);
    RETURN QUERY SELECT asset,'taqamind-worker-private'::text,path,1::bigint,'pending_admission'::text;
END $$;
REVOKE ALL ON FUNCTION industrial.stage_scientific_worker_artifact(
    bigint,bigint,text,text,text,text,bigint,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION industrial.stage_scientific_worker_artifact(
    bigint,bigint,text,text,text,text,bigint,text) TO taqamind_worker;

ALTER FUNCTION industrial.finalize_artifact_admission(uuid,bigint,text,bigint,text,text,text,text)
    RENAME TO _wp04_finalize_artifact_admission;
REVOKE EXECUTE ON FUNCTION industrial._wp04_finalize_artifact_admission(
    uuid,bigint,text,bigint,text,text,text,text) FROM taqamind_scanner;
CREATE FUNCTION industrial.finalize_artifact_admission(
    p_artifact_id uuid,p_storage_generation bigint,p_verified_sha256 text,
    p_verified_byte_size bigint,p_storage_bucket text,p_storage_key text,
    p_scan_status text,p_scanner_attestation_sha256 text
) RETURNS TABLE (artifact_id uuid,storage_generation bigint,lifecycle_state text,scan_status text)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE s industrial.scientific_worker_artifacts%ROWTYPE;
BEGIN
    SELECT w.* INTO s FROM industrial.scientific_worker_artifacts w
        WHERE w.artifact_id=p_artifact_id;
    IF FOUND THEN
        -- Lock job and authority before taking the artifact row lock, as in staging.
        PERFORM operations._lock_scientific_attempt(s.job_id,s.fencing_token);
        PERFORM 1 FROM industrial.artifact_blobs b WHERE b.artifact_id=p_artifact_id FOR UPDATE;
        PERFORM operations._lock_scientific_attempt(s.job_id,s.fencing_token);
    END IF;
    RETURN QUERY SELECT * FROM industrial._wp04_finalize_artifact_admission(
        p_artifact_id,p_storage_generation,p_verified_sha256,p_verified_byte_size,
        p_storage_bucket,p_storage_key,p_scan_status,p_scanner_attestation_sha256);
END $$;
REVOKE ALL ON FUNCTION industrial.finalize_artifact_admission(uuid,bigint,text,bigint,text,text,text,text)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION industrial.finalize_artifact_admission(uuid,bigint,text,bigint,text,text,text,text)
    TO taqamind_scanner;

CREATE FUNCTION industrial._scope_scientific_output() RETURNS trigger
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE datum jsonb := pg_catalog.to_jsonb(NEW);
BEGIN
    IF (operations._scientific_attempt_is_managed(
         (datum->>'source_job_id')::bigint,(datum->>'published_fencing_token')::bigint)
         OR EXISTS (SELECT 1 FROM industrial.scientific_worker_artifacts scoped
                    WHERE scoped.artifact_id=(datum->>TG_ARGV[0])::uuid))
       AND NOT EXISTS (
           SELECT 1 FROM industrial.scientific_worker_artifacts w
           JOIN industrial.artifact_blobs b ON b.artifact_id=w.artifact_id
           WHERE w.job_id=(datum->>'source_job_id')::bigint
             AND w.fencing_token=(datum->>'published_fencing_token')::bigint
             AND w.organization_id=(datum->>'organization_id')::uuid
             AND w.factory_id=(datum->>'factory_id')::uuid
             AND w.output_kind=TG_ARGV[1] AND w.artifact_id=(datum->>TG_ARGV[0])::uuid
             AND b.lifecycle_state='admitted' AND b.scan_status='clean'
       ) THEN
        RAISE EXCEPTION 'Output was not verified for the current scientific attempt'
            USING ERRCODE='42501';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION industrial._scope_scientific_output() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION industrial._scope_scientific_output() TO taqamind_owner;

CREATE FUNCTION industrial.mark_abandoned_scientific_artifacts(p_max_rows integer)
RETURNS SETOF uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
BEGIN
    IF p_max_rows IS NULL OR p_max_rows NOT BETWEEN 1 AND 100 THEN
        RAISE EXCEPTION 'Invalid artifact maintenance limit' USING ERRCODE='22023';
    END IF;
    RETURN QUERY
    WITH candidates AS (
        SELECT b.artifact_id,b.organization_id FROM industrial.artifact_blobs b
        JOIN industrial.scientific_worker_artifacts w USING (artifact_id)
        JOIN operations.durable_jobs j ON j.job_id=w.job_id
        JOIN identity.organizations o ON o.organization_id=b.organization_id
        WHERE b.lifecycle_state IN ('pending_admission','admitted')
          AND b.created_at < pg_catalog.clock_timestamp() - interval '15 minutes'
          AND (b.retention_until IS NULL OR b.retention_until <= pg_catalog.clock_timestamp())
          AND b.legal_hold_count=0 AND NOT o.legal_hold_active
          AND (j.fencing_token<>w.fencing_token OR j.status NOT IN ('leased','running'))
          AND NOT EXISTS (
              SELECT 1 FROM audit.legal_hold_records h
              WHERE h.organization_id=b.organization_id AND h.status='active'
              AND (h.scope_type='organization'
                   OR (h.scope_type='factory' AND h.scope_id=b.factory_id::text))
          )
          AND NOT industrial._has_active_artifact_reference(b.organization_id,b.artifact_id)
        ORDER BY b.created_at,b.artifact_id FOR UPDATE OF b SKIP LOCKED LIMIT p_max_rows
    )
    UPDATE industrial.artifact_blobs b SET lifecycle_state='deletion_eligible'
    FROM candidates c WHERE b.artifact_id=c.artifact_id
    RETURNING b.artifact_id;
END $$;
REVOKE ALL ON FUNCTION industrial.mark_abandoned_scientific_artifacts(integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION industrial.mark_abandoned_scientific_artifacts(integer)
    TO taqamind_maintenance;
