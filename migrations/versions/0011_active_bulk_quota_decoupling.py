"""Decouple tenant quota row locks from active bulk publication, heartbeat, and cancel."""

from __future__ import annotations

from alembic import op

revision = "0011_active_bulk_quota_decoupling"
down_revision = "0010_observed_ledger_gate"
branch_labels = None
depends_on = None

BEGIN_V2 = "operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb)"
OPEN_V1 = "operations.open_lineage_manifest_v1(bigint,bigint,text,text,uuid,text,integer)"
BEGIN_V0 = "operations._begin_job_finalization_v0(bigint,bigint,text,text)"
HEARTBEAT = "operations.heartbeat_durable_job(bigint,bigint,text,integer)"
CANCEL = "operations.request_cancel_durable_job(bigint)"
COMMIT_V0 = "operations._commit_job_finalization_v0(bigint,bigint,text)"
FAIL = "operations.fail_durable_job(bigint,bigint,text,boolean,text,text)"
COMPLETE = "operations.complete_durable_job(bigint,bigint,text,text,uuid)"


def _install_functions(*, decoupled: bool) -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("SET LOCAL ROLE taqamind_job_broker")

    early_quota_org = (
        ""
        if decoupled
        else "PERFORM 1 FROM operations.tenant_resource_quotas q "
        "WHERE q.organization_id = org FOR UPDATE;\n"
    )
    early_quota_void = (
        ""
        if decoupled
        else "PERFORM 1 FROM operations.tenant_resource_quotas AS trq "
        "WHERE trq.organization_id = v_oid FOR UPDATE;\n"
    )
    early_quota_fin = (
        ""
        if decoupled
        else "PERFORM 1 FROM operations.tenant_resource_quotas AS trq "
        "WHERE trq.organization_id = v_fin.organization_id FOR UPDATE;\n"
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations.begin_scientific_publication_v2(
            org uuid, factory uuid, job bigint, fence bigint, worker text,
            request_hash text, expected jsonb
        ) RETURNS TABLE (
            finalization_state text, manifest_sha256 text, published_set_sha256 text
        ) LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            j operations.durable_jobs%ROWTYPE;
            b operations.job_request_bindings%ROWTYPE;
            h operations.job_finalizations%ROWTYPE;
            kinds text[];
            entries jsonb;
            expected_rows integer;
            required_rows integer;
        BEGIN
            IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'Scientific publication requires READ COMMITTED'
                    USING ERRCODE='25000';
            END IF;
            IF org IS NULL OR factory IS NULL OR job IS NULL OR fence IS NULL OR fence < 1
               OR worker IS NULL
               OR pg_catalog.length(pg_catalog.btrim(worker)) NOT BETWEEN 1 AND 200
               OR request_hash IS NULL OR request_hash !~ '^[0-9a-f]{{64}}$'
               OR pg_catalog.jsonb_typeof(expected) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Invalid scientific publication envelope' USING ERRCODE='22023';
            END IF;
            IF pg_catalog.jsonb_array_length(expected) NOT BETWEEN 1 AND 10016
               OR pg_catalog.octet_length(expected::text) > 3000000 THEN
                RAISE EXCEPTION 'Scientific manifest exceeds the resource limit'
                    USING ERRCODE='22023';
            END IF;
            SELECT b0.* INTO b FROM operations.job_request_bindings b0
            WHERE b0.organization_id = org AND b0.factory_id = factory AND b0.job_id = job
              AND b0.canonical_request_sha256 = request_hash;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Scientific request scope mismatch' USING ERRCODE='42501';
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_catalog.jsonb_array_elements(expected) AS e
                WHERE pg_catalog.jsonb_typeof(e) IS DISTINCT FROM 'object'
                   OR NOT e ?& ARRAY['kind','member_key_sha256','content_sha256']
                   OR (e - ARRAY['kind','member_key_sha256','content_sha256']) <> '{{}}'::jsonb
                   OR pg_catalog.jsonb_typeof(e->'kind') IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(e->'member_key_sha256') IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(e->'content_sha256') IS DISTINCT FROM 'string'
                   OR e->>'member_key_sha256' !~ '^[0-9a-f]{{64}}$'
                   OR e->>'content_sha256' !~ '^[0-9a-f]{{64}}$'
            ) THEN
                RAISE EXCEPTION 'Malformed scientific manifest member' USING ERRCODE='22023';
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_catalog.jsonb_to_recordset(expected)
                    e(kind text, member_key_sha256 text, content_sha256 text)
                GROUP BY e.kind, e.member_key_sha256 HAVING count(*) > 1
            ) OR EXISTS (
                SELECT 1 FROM pg_catalog.jsonb_to_recordset(expected)
                    e(kind text, member_key_sha256 text, content_sha256 text)
                WHERE e.kind NOT IN ('record_lineage_event','verified_observed_measurement',
                    'monitoring_match','prediction_row')
                GROUP BY e.kind HAVING count(*) <> 1
            ) THEN
                RAISE EXCEPTION 'Duplicate scientific member or singleton kind'
                    USING ERRCODE='23514';
            END IF;
            SELECT pg_catalog.array_agg(DISTINCT e.kind) FILTER (WHERE e.kind <> 'prediction_row'),
                pg_catalog.jsonb_agg(
                    pg_catalog.jsonb_build_array(e.kind, e.member_key_sha256, e.content_sha256)
                    ORDER BY e.kind COLLATE "C", e.member_key_sha256 COLLATE "C")
            INTO kinds, entries
            FROM pg_catalog.jsonb_to_recordset(expected)
                e(kind text, member_key_sha256 text, content_sha256 text);
            IF kinds IS NULL OR NOT (kinds @> b.expected_result_kinds
                AND kinds <@ b.expected_result_kinds)
                OR ('prediction_row' = ANY (
                    SELECT e->>'kind' FROM pg_catalog.jsonb_array_elements(expected) e)
                    AND NOT 'prediction_execution' = ANY(kinds)) THEN
                RAISE EXCEPTION 'Missing or unexpected scientific result kind'
                    USING ERRCODE='23514';
            END IF;
            IF 'prediction_execution' = ANY(kinds) OR 'record_lineage_event' = ANY(kinds)
                OR 'verified_observed_measurement' = ANY(kinds) THEN
                IF 'verified_observed_measurement' = ANY(kinds) THEN
                    SELECT o.row_count INTO required_rows
                    FROM industrial.submitted_observation_batches o
                    WHERE o.organization_id = org AND o.factory_id = factory
                      AND o.submission_batch_id = b.submission_batch_id;
                    expected_rows := (
                        SELECT count(*) FROM pg_catalog.jsonb_array_elements(expected) e
                        WHERE e->>'kind' = 'verified_observed_measurement');
                ELSE
                    SELECT d.row_count INTO required_rows FROM industrial.dataset_revisions d
                    WHERE d.organization_id = org AND d.factory_id = factory
                      AND d.revision_id = CASE WHEN 'prediction_execution' = ANY(kinds)
                          THEN b.engineered_revision_id ELSE b.dataset_revision_id END;
                    expected_rows := (
                        SELECT count(*) FROM pg_catalog.jsonb_array_elements(expected) e
                        WHERE e->>'kind' IN ('prediction_row','record_lineage_event'));
                END IF;
                IF required_rows IS DISTINCT FROM expected_rows OR expected_rows > 10000 THEN
                    RAISE EXCEPTION 'Scientific manifest does not cover the complete bound row set'
                        USING ERRCODE='23514';
                END IF;
            END IF;
            manifest_sha256 := operations.publication_digest_v2(
                'taqamind.publication.manifest.v2',
                pg_catalog.jsonb_build_array(org, factory, job, request_hash, entries));

            {early_quota_org}
            SELECT d.* INTO STRICT j FROM operations.durable_jobs d
                WHERE d.organization_id = org AND d.factory_id = factory AND d.job_id = job
                FOR UPDATE;
            PERFORM pg_catalog.pg_advisory_xact_lock_shared(pg_catalog.hashtextextended(
                'taqamind.authz_epoch:' || org::text, 0));
            IF NOT COALESCE(operations._actor_job_authority(
                org, factory, j.requested_by_user_id, j.job_type), false) THEN
                RAISE EXCEPTION 'Scientific publication actor authority revoked'
                    USING ERRCODE='42501';
            END IF;
            IF j.status = 'succeeded' THEN
                SELECT f.* INTO h FROM operations.job_finalizations f
                JOIN operations.scientific_publications_v2 r
                  ON r.organization_id = f.organization_id AND r.job_id = f.job_id
                 AND r.fencing_token = f.fencing_token
                WHERE f.organization_id = org AND f.factory_id = factory AND f.job_id = job
                  AND f.fencing_token = fence AND f.worker_id = worker AND f.state = 'committed';
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'No committed V2 receipt for this worker attempt'
                        USING ERRCODE='55000';
                END IF;
                IF h.result_manifest_sha256 IS DISTINCT FROM manifest_sha256 THEN
                    RAISE EXCEPTION 'Conflicting scientific publication replay'
                        USING ERRCODE='23505';
                END IF;
                finalization_state := 'replay_committed';
                published_set_sha256 := h.published_set_sha256;
                RETURN NEXT;
                RETURN;
            END IF;
            INSERT INTO operations.scientific_publications_v2 VALUES (
                org, factory, job, fence, pg_catalog.pg_current_xact_id(), manifest_sha256);
            SELECT f.finalization_state INTO STRICT finalization_state
            FROM operations._begin_job_finalization_v0(job, fence, worker, manifest_sha256) f;
            INSERT INTO operations.scientific_members_v2 (
                organization_id, factory_id, job_id, fencing_token,
                kind, member_key_sha256, content_sha256
            )
            SELECT org, factory, job, fence, e.kind, e.member_key_sha256, e.content_sha256
            FROM pg_catalog.jsonb_to_recordset(expected)
                e(kind text, member_key_sha256 text, content_sha256 text);
            RETURN NEXT;
        END
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations.open_lineage_manifest_v1(
            job bigint, fence bigint, worker text, request_hash text,
            revision_id uuid, manifest_hash text, expected_count integer
        ) RETURNS TABLE (scope_org uuid, scope_factory uuid, state text)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            j operations.durable_jobs%ROWTYPE;
            b operations.job_request_bindings%ROWTYPE;
            org uuid;
            marked operations.lineage_manifests_v1%ROWTYPE;
        BEGIN
            IF pg_catalog.current_setting('transaction_isolation') <> 'read committed' THEN
                RAISE EXCEPTION 'V1 requires READ COMMITTED' USING ERRCODE = '25000';
            END IF;
            SELECT dj.organization_id INTO STRICT org
            FROM operations.durable_jobs dj WHERE dj.job_id = job;
            {early_quota_org}
            SELECT dj.* INTO STRICT j FROM operations.durable_jobs dj
              WHERE dj.organization_id = org AND dj.job_id = job FOR UPDATE;
            SELECT b0.* INTO STRICT b FROM operations.job_request_bindings b0
              WHERE b0.organization_id = org AND b0.job_id = job;
            IF b.request_kind <> 'record_lineage_sync'
               OR b.dataset_revision_id IS DISTINCT FROM revision_id
               OR b.canonical_request_sha256 IS DISTINCT FROM request_hash THEN
                RAISE EXCEPTION 'V1 request binding mismatch' USING ERRCODE = '42501';
            END IF;

            IF j.status = 'succeeded' THEN
                PERFORM pg_catalog.pg_advisory_xact_lock_shared(pg_catalog.hashtextextended(
                    'taqamind.authz_epoch:' || org::text, 0));
                IF NOT COALESCE(operations._actor_job_authority(
                    org, j.factory_id, j.requested_by_user_id, j.job_type), false) THEN
                    RAISE EXCEPTION 'V1 replay authority revoked' USING ERRCODE = '42501';
                END IF;
                SELECT m.* INTO marked FROM operations.lineage_manifests_v1 m
                  WHERE m.organization_id = org AND m.job_id = job AND m.fencing_token = fence;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'No canonical V1 receipt for this attempt'
                        USING ERRCODE = '55000';
                END IF;
                IF marked.manifest_sha256 IS DISTINCT FROM manifest_hash THEN
                    RAISE EXCEPTION 'Conflicting canonical V1 replay' USING ERRCODE = '23505';
                END IF;
            ELSE
                INSERT INTO operations.lineage_manifests_v1
                VALUES (org, j.factory_id, job, fence, pg_catalog.pg_current_xact_id(),
                        manifest_hash, expected_count);
            END IF;
            RETURN QUERY SELECT h.organization_id, h.factory_id, h.finalization_state
                FROM operations._begin_job_finalization_v0(job, fence, worker, manifest_hash) h;
        END
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations._begin_job_finalization_v0(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_result_manifest_sha256 TEXT
        )
        RETURNS TABLE (
            finalization_state TEXT, organization_id UUID, factory_id UUID,
            expected_result_kinds TEXT[]
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        #variable_conflict use_column
        DECLARE
            v_oid UUID;
            v_dj RECORD;
            v_now TIMESTAMPTZ;
            v_reg RECORD;
            v_bind RECORD;
            v_fin RECORD;
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL
               OR p_result_manifest_sha256 IS NULL THEN
                RAISE EXCEPTION 'DB-C04: mandatory finalization args missing'
                    USING ERRCODE = '22004';
            END IF;
            IF p_fencing_token <= 0 OR p_result_manifest_sha256 !~ '^[0-9a-f]{{64}}$'
               OR pg_catalog.char_length(pg_catalog.btrim(p_worker_id)) < 1
               OR pg_catalog.char_length(p_worker_id) > 200 THEN
                RAISE EXCEPTION 'DB-C04: Malformed execution authority args'
                    USING ERRCODE = '22023';
            END IF;
            SELECT dj.organization_id INTO v_oid FROM operations.durable_jobs AS dj
            WHERE dj.job_id = p_job_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C02: Durable job % not found', p_job_id
                    USING ERRCODE = 'P0002';
            END IF;
            {early_quota_void}
            SELECT dj.* INTO v_dj FROM operations.durable_jobs AS dj
            WHERE dj.job_id = p_job_id FOR UPDATE;
            v_now := pg_catalog.clock_timestamp();

            SELECT jtr.* INTO v_reg FROM operations.job_type_registry AS jtr
            WHERE jtr.job_type = v_dj.job_type;
            IF NOT COALESCE(v_reg.requires_atomic_finalization, FALSE) THEN
                RAISE EXCEPTION 'DB-C02: Job type % is non-atomic', v_dj.job_type
                    USING ERRCODE = '55000';
            END IF;

            IF v_dj.status = 'succeeded' THEN
                SELECT f.* INTO v_fin FROM operations.job_finalizations AS f
                WHERE f.organization_id = v_oid AND f.job_id = p_job_id AND f.state = 'committed';
                IF FOUND AND v_fin.fencing_token = p_fencing_token
                   AND v_fin.worker_id = p_worker_id THEN
                    IF v_fin.result_manifest_sha256 = p_result_manifest_sha256 THEN
                        finalization_state := 'replay_committed';
                        organization_id := v_dj.organization_id;
                        factory_id := v_dj.factory_id;
                        expected_result_kinds := v_reg.expected_result_kinds;
                        RETURN NEXT; RETURN;
                    END IF;
                    RAISE EXCEPTION 'DB-C02: conflicting_finalization_replay (job %)', p_job_id
                        USING ERRCODE = '23505';
                END IF;
                RAISE EXCEPTION 'DB-C02: finalized_by_other_attempt (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;

            IF COALESCE(
                v_dj.status NOT IN ('leased', 'running')
                OR v_dj.fencing_token IS DISTINCT FROM p_fencing_token
                OR v_dj.locked_by_worker_id IS DISTINCT FROM p_worker_id,
                TRUE
            ) THEN
                RAISE EXCEPTION 'DB-C02: stale_fencing_or_not_leased (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            IF COALESCE(v_dj.lease_expires_at <= v_now, TRUE) THEN
                RAISE EXCEPTION 'DB-C02: lease_expired (job %)', p_job_id USING ERRCODE = '55000';
            END IF;
            IF v_dj.deadline_at <= v_now THEN
                RAISE EXCEPTION 'DB-C02: deadline_exceeded (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            IF v_dj.cancel_requested_at IS NOT NULL THEN
                RAISE EXCEPTION 'DB-C02: cancel_requested (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            IF NOT COALESCE(
                operations._actor_job_authority(
                    v_dj.organization_id, v_dj.factory_id, v_dj.requested_by_user_id, v_dj.job_type
                ),
                FALSE
            ) THEN
                RAISE EXCEPTION 'DB-C04: Submitting actor lost capability' USING ERRCODE = '42501';
            END IF;

            SELECT b.* INTO v_bind FROM operations.job_request_bindings AS b
            WHERE b.organization_id = v_oid AND b.job_id = p_job_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C01: Missing request binding for job %', p_job_id
                    USING ERRCODE = '55000';
            END IF;

            INSERT INTO operations.job_finalizations (
                organization_id, factory_id, job_id, fencing_token, worker_id, attempt_number,
                xact_id, state, result_manifest_sha256, canonical_request_sha256, opened_at
            ) VALUES (
                v_oid, v_dj.factory_id, p_job_id, p_fencing_token, p_worker_id,
                GREATEST(1, v_dj.attempt_count), pg_catalog.pg_current_xact_id(),
                'open', p_result_manifest_sha256, v_bind.canonical_request_sha256, v_now
            );

            finalization_state := 'open';
            organization_id := v_dj.organization_id;
            factory_id := v_dj.factory_id;
            expected_result_kinds := v_bind.expected_result_kinds;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations.heartbeat_durable_job(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_extend_seconds INTEGER DEFAULT 120
        )
        RETURNS TABLE (extended BOOLEAN, cancel_requested BOOLEAN)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID;
            v_now TIMESTAMPTZ;
            v_dj RECORD;
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL THEN
                RAISE EXCEPTION 'DB-C04: job_id, fencing_token, worker_id mandatory'
                    USING ERRCODE = '22004';
            END IF;
            SELECT dj.organization_id INTO v_oid FROM operations.durable_jobs AS dj
            WHERE dj.job_id = p_job_id;
            IF NOT FOUND THEN
                extended := FALSE; cancel_requested := FALSE; RETURN NEXT; RETURN;
            END IF;
            {early_quota_void}
            SELECT * INTO v_dj FROM operations.durable_jobs AS dj WHERE dj.job_id = p_job_id
            FOR UPDATE;
            v_now := pg_catalog.clock_timestamp();

            IF NOT FOUND OR COALESCE(
                v_dj.status NOT IN ('leased', 'running')
                OR v_dj.fencing_token IS DISTINCT FROM p_fencing_token
                OR v_dj.locked_by_worker_id IS DISTINCT FROM p_worker_id
                OR v_dj.lease_expires_at <= v_now
                OR v_dj.deadline_at <= v_now,
                TRUE
            ) THEN
                extended := FALSE;
                cancel_requested := COALESCE(v_dj.cancel_requested_at IS NOT NULL, FALSE);
                RETURN NEXT;
                RETURN;
            END IF;
            IF NOT COALESCE(
                operations._actor_job_authority(
                    v_dj.organization_id, v_dj.factory_id, v_dj.requested_by_user_id, v_dj.job_type
                ),
                FALSE
            ) THEN
                extended := FALSE; cancel_requested := TRUE; RETURN NEXT; RETURN;
            END IF;

            IF v_dj.cancel_requested_at IS NOT NULL OR v_dj.deadline_at <= v_now THEN
                extended := FALSE;
                cancel_requested := v_dj.cancel_requested_at IS NOT NULL;
                RETURN NEXT;
                RETURN;
            END IF;

            UPDATE operations.durable_jobs
            SET status = 'running',
                lease_expires_at = LEAST(v_dj.deadline_at, v_now + pg_catalog.make_interval(
                    secs => GREATEST(1, COALESCE(p_extend_seconds, 120))
                )),
                updated_at = v_now
            WHERE operations.durable_jobs.job_id = p_job_id;

            extended := TRUE;
            cancel_requested := (v_dj.cancel_requested_at IS NOT NULL);
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations.request_cancel_durable_job(p_job_id BIGINT)
        RETURNS TEXT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_job_org UUID;
            v_now TIMESTAMPTZ;
            v_dj RECORD;
            v_bind RECORD;
            v_cancel_cap TEXT;
        BEGIN
            IF p_job_id IS NULL THEN
                RAISE EXCEPTION 'DB-C04: job_id is mandatory' USING ERRCODE = '22004';
            END IF;
            IF v_oid IS NULL OR v_uid IS NULL THEN
                RAISE EXCEPTION 'DB-C04: Verified session context required'
                    USING ERRCODE = '42501';
            END IF;
            SELECT dj.organization_id INTO v_job_org FROM operations.durable_jobs AS dj
            WHERE dj.job_id = p_job_id AND dj.organization_id = v_oid;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Job not found in caller organization' USING ERRCODE = 'P0002';
            END IF;
            {early_quota_void}
            SELECT * INTO v_dj FROM operations.durable_jobs AS dj
            WHERE dj.organization_id = v_oid AND dj.job_id = p_job_id FOR UPDATE;
            v_now := pg_catalog.clock_timestamp();

            SELECT jtr.cancel_capability INTO v_cancel_cap FROM operations.job_type_registry AS jtr
            WHERE jtr.job_type = v_dj.job_type;
            IF v_dj.factory_id IS NOT NULL THEN
                IF NOT COALESCE(
                    identity.has_factory_capability(v_oid, v_dj.factory_id, v_cancel_cap), FALSE
                ) THEN
                    RAISE EXCEPTION 'Factory cancel capability % denied', v_cancel_cap
                        USING ERRCODE = '42501';
                END IF;
            ELSE
                IF NOT COALESCE(identity.has_org_capability(v_oid, v_cancel_cap), FALSE) THEN
                    RAISE EXCEPTION 'Org cancel capability % denied', v_cancel_cap
                        USING ERRCODE = '42501';
                END IF;
            END IF;

            IF v_dj.status IN ('queued', 'failed_retryable') THEN
                UPDATE operations.durable_jobs
                SET status = 'cancelled', locked_by_worker_id = NULL, lease_expires_at = NULL,
                    cancel_requested_at = v_now, cancel_requested_by_user_id = v_uid,
                    updated_at = v_now
                WHERE job_id = p_job_id;
                SELECT b.* INTO v_bind FROM operations.job_request_bindings AS b
                WHERE b.organization_id = v_oid AND b.job_id = p_job_id;
                IF v_bind.training_run_id IS NOT NULL THEN
                    UPDATE ml.training_runs SET status = 'cancelled', finished_at = v_now
                    WHERE organization_id = v_oid AND factory_id = v_bind.factory_id
                      AND training_run_id = v_bind.training_run_id
                      AND status IN ('queued', 'running');
                END IF;
                IF v_bind.workflow_id IS NOT NULL THEN
                    UPDATE integration.integrated_workflows
                    SET status = 'failed', completed_at = v_now
                    WHERE organization_id = v_oid AND factory_id = v_bind.factory_id
                      AND workflow_id = v_bind.workflow_id AND status = 'pending';
                END IF;
                RETURN 'cancelled';
            ELSIF v_dj.status IN ('leased', 'running') THEN
                UPDATE operations.durable_jobs
                SET cancel_requested_at = v_now, cancel_requested_by_user_id = v_uid,
                    updated_at = v_now
                WHERE job_id = p_job_id;
                RETURN 'cancel_requested';
            END IF;
            RETURN v_dj.status;
        END;
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations._commit_job_finalization_v0(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT
        )
        RETURNS TABLE (job_status TEXT, published_set_sha256 TEXT)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        #variable_conflict use_column
        DECLARE
            v_fin RECORD;
            v_dj RECORD;
            v_now TIMESTAMPTZ;
            v_bind RECORD;
            v_got TEXT[];
            v_set TEXT;
            v_set_sha TEXT;
            v_pred_id UUID;
            v_ind_id UUID;
            v_or_id UUID;
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL THEN
                RAISE EXCEPTION 'DB-C04: mandatory commit args missing' USING ERRCODE = '22004';
            END IF;
            SELECT f.* INTO v_fin FROM operations.job_finalizations AS f
            WHERE f.job_id = p_job_id AND f.fencing_token = p_fencing_token
              AND f.worker_id = p_worker_id AND f.state = 'open'
              AND f.xact_id = pg_catalog.pg_current_xact_id();
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C02: no_open_finalization_in_current_transaction (job %)',
                    p_job_id USING ERRCODE = '55000';
            END IF;

            {early_quota_fin}
            SELECT dj.* INTO v_dj FROM operations.durable_jobs AS dj
            WHERE dj.organization_id = v_fin.organization_id AND dj.job_id = p_job_id FOR UPDATE;
            v_now := pg_catalog.clock_timestamp();

            IF COALESCE(
                v_dj.status NOT IN ('leased', 'running')
                OR v_dj.fencing_token IS DISTINCT FROM p_fencing_token
                OR v_dj.locked_by_worker_id IS DISTINCT FROM p_worker_id,
                TRUE
            ) THEN
                RAISE EXCEPTION 'DB-C02: stale_fencing at commit (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            IF COALESCE(v_dj.lease_expires_at <= v_now, TRUE) THEN
                RAISE EXCEPTION 'DB-C02: lease_expired at commit (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            IF v_dj.deadline_at <= v_now THEN
                RAISE EXCEPTION 'DB-C02: deadline_exceeded at commit (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            IF v_dj.cancel_requested_at IS NOT NULL THEN
                RAISE EXCEPTION 'DB-C02: cancel_requested at commit (job %)', p_job_id
                    USING ERRCODE = '55000';
            END IF;

            PERFORM pg_catalog.pg_advisory_xact_lock_shared(
                pg_catalog.hashtextextended(
                    'taqamind.authz_epoch:' || v_fin.organization_id::text, 0
                )
            );
            IF NOT COALESCE(
                operations._actor_job_authority(
                    v_dj.organization_id, v_dj.factory_id, v_dj.requested_by_user_id, v_dj.job_type
                ),
                FALSE
            ) THEN
                RAISE EXCEPTION 'DB-C04: Submitting actor lost capability before commit'
                    USING ERRCODE = '42501';
            END IF;

            SELECT b.* INTO v_bind FROM operations.job_request_bindings AS b
            WHERE b.organization_id = v_fin.organization_id AND b.job_id = p_job_id;

            SELECT COALESCE(
                pg_catalog.array_agg(r.result_kind ORDER BY r.result_kind), ARRAY[]::text[]
            ),
            pg_catalog.string_agg(
                r.result_kind || ':' || r.result_id::text || ':' || r.content_sha256,
                '|' ORDER BY r.result_kind
            )
            INTO v_got, v_set
            FROM operations.job_finalization_results AS r
            WHERE r.organization_id = v_fin.organization_id AND r.job_id = p_job_id
              AND r.fencing_token = p_fencing_token;

            IF pg_catalog.cardinality(v_got) = 0
               OR NOT (v_got @> v_bind.expected_result_kinds
                       AND v_got <@ v_bind.expected_result_kinds) THEN
                RAISE EXCEPTION 'DB-C02: missing_or_extra_result_kinds (expected %, got %)',
                    v_bind.expected_result_kinds, v_got USING ERRCODE = '23514';
            END IF;

            v_set_sha := pg_catalog.encode(
                extensions.digest(
                    pg_catalog.convert_to('taqamind.published_set.v1|' || v_set, 'UTF8'), 'sha256'
                ),
                'hex'
            );

            UPDATE operations.job_finalizations AS f
            SET state = 'committed', published_set_sha256 = v_set_sha, committed_at = v_now
            WHERE f.organization_id = v_fin.organization_id AND f.job_id = p_job_id
              AND f.fencing_token = p_fencing_token;

            UPDATE operations.durable_jobs AS dj
            SET status = 'succeeded', locked_by_worker_id = NULL, lease_expires_at = NULL,
                result_digest_sha256 = v_set_sha, completed_at = v_now, updated_at = v_now
            WHERE dj.organization_id = v_fin.organization_id AND dj.job_id = p_job_id;

            IF v_bind.request_kind = 'ml_training' AND v_bind.training_run_id IS NOT NULL THEN
                UPDATE ml.training_runs
                SET status = 'succeeded', finished_at = v_now
                WHERE organization_id = v_fin.organization_id
                  AND factory_id = v_fin.factory_id
                  AND training_run_id = v_bind.training_run_id
                  AND status IN ('queued', 'running');
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-D02: Training run cannot be completed'
                        USING ERRCODE = '55000';
                END IF;
            ELSIF v_bind.request_kind = 'integrated_cei' AND v_bind.workflow_id IS NOT NULL THEN
                SELECT (pg_catalog.array_agg(r.result_id) FILTER (
                            WHERE r.result_kind = 'prediction_execution'
                       ))[1],
                       (pg_catalog.array_agg(r.result_id) FILTER (
                            WHERE r.result_kind = 'indicative_financial_outcome'
                       ))[1],
                       (pg_catalog.array_agg(r.result_id) FILTER (
                            WHERE r.result_kind = 'optimization_result'
                       ))[1]
                INTO v_pred_id, v_ind_id, v_or_id
                FROM operations.job_finalization_results AS r
                WHERE r.organization_id = v_fin.organization_id AND r.job_id = p_job_id
                  AND r.fencing_token = p_fencing_token;

                UPDATE integration.integrated_workflows
                SET status = 'completed', prediction_id = v_pred_id,
                    indicative_outcome_id = v_ind_id, opt_result_id = v_or_id,
                    completed_at = v_now
                WHERE organization_id = v_fin.organization_id
                  AND factory_id = v_fin.factory_id
                  AND workflow_id = v_bind.workflow_id
                  AND status = 'pending';
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-D02: Workflow cannot be completed'
                        USING ERRCODE = '55000';
                END IF;
            END IF;

            IF LEAST(v_dj.lease_expires_at, v_dj.deadline_at) <= pg_catalog.clock_timestamp() THEN
                RAISE EXCEPTION 'DB-C02: Lease or deadline expired during finalization'
                    USING ERRCODE = '55000';
            END IF;

            -- Short leaf lock on tenant_resource_quotas only at final lease decrement.
            UPDATE operations.tenant_resource_quotas AS trq
            SET active_leased_jobs = GREATEST(0, trq.active_leased_jobs - 1), updated_at = v_now
            WHERE trq.organization_id = v_fin.organization_id;

            INSERT INTO operations.durable_job_attempts (
                organization_id, factory_id, job_id, attempt_number, fencing_token,
                worker_id, outcome_status, started_at, finished_at
            ) VALUES (
                v_dj.organization_id, v_dj.factory_id, p_job_id, v_dj.attempt_count,
                p_fencing_token, p_worker_id, 'succeeded', v_now, v_now
            );

            PERFORM audit.append_security_audit_event(
                'org:' || v_fin.organization_id::text || ':' || 'publication',
                v_fin.organization_id, v_dj.requested_by_user_id, 'taqamind_worker',
                'data_access', 'scientific_publication.finalized', 'operations', 'durable_jobs',
                p_job_id::text, 'allow', NULL, NULL,
                pg_catalog.jsonb_build_object(
                    'fencing_token', p_fencing_token, 'worker_id', p_worker_id,
                    'job_type', v_dj.job_type, 'published_set_sha256', v_set_sha,
                    'canonical_request_sha256', v_bind.canonical_request_sha256,
                    'result_kinds', pg_catalog.to_jsonb(v_got)
                ),
                v_now
            );

            job_status := 'succeeded';
            published_set_sha256 := v_set_sha;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations.fail_durable_job(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_retryable BOOLEAN, p_error_class TEXT, p_error_summary TEXT
        )
        RETURNS TABLE (new_status TEXT, rejected_stale BOOLEAN)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID;
            v_now TIMESTAMPTZ;
            v_dj RECORD;
            v_bind RECORD;
            v_target_status TEXT;
            v_attempt_outcome TEXT;
            v_error_class TEXT := p_error_class;
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL
               OR p_retryable IS NULL THEN
                RAISE EXCEPTION 'DB-C04: mandatory fail args missing' USING ERRCODE = '22004';
            END IF;
            SELECT dj.organization_id INTO v_oid FROM operations.durable_jobs AS dj
            WHERE dj.job_id = p_job_id;
            IF NOT FOUND THEN
                new_status := 'missing'; rejected_stale := TRUE; RETURN NEXT; RETURN;
            END IF;
            {early_quota_void}
            SELECT * INTO v_dj FROM operations.durable_jobs AS dj WHERE dj.job_id = p_job_id
            FOR UPDATE;
            v_now := pg_catalog.clock_timestamp();

            IF NOT FOUND OR COALESCE(
                v_dj.status NOT IN ('leased', 'running')
                OR v_dj.fencing_token IS DISTINCT FROM p_fencing_token
                OR v_dj.locked_by_worker_id IS DISTINCT FROM p_worker_id
                OR v_dj.lease_expires_at <= v_now,
                TRUE
            ) THEN
                new_status := COALESCE(v_dj.status, 'missing');
                rejected_stale := TRUE; RETURN NEXT; RETURN;
            END IF;

            v_target_status := CASE
                WHEN v_dj.cancel_requested_at IS NOT NULL THEN 'cancelled'
                WHEN (NOT p_retryable) OR v_dj.attempt_count >= v_dj.max_attempts THEN
                    'dead_lettered'
                ELSE 'failed_retryable'
            END;
            v_attempt_outcome := v_target_status;

            IF v_target_status = 'failed_retryable' AND NOT COALESCE(
                operations._actor_job_authority(
                    v_dj.organization_id, v_dj.factory_id, v_dj.requested_by_user_id, v_dj.job_type
                ),
                FALSE
            ) THEN
                v_target_status := 'cancelled';
                v_attempt_outcome := 'permission_revoked';
                v_error_class := 'SubmitterAuthorityRevoked';
            END IF;

            UPDATE operations.durable_jobs
            SET status = v_target_status,
                available_at = CASE WHEN v_target_status = 'failed_retryable'
                                    THEN v_now + interval '5 seconds' ELSE available_at END,
                cancel_requested_at = CASE WHEN v_attempt_outcome = 'permission_revoked'
                                           THEN v_now ELSE cancel_requested_at END,
                locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
            WHERE operations.durable_jobs.job_id = p_job_id;

            IF v_target_status IN ('dead_lettered', 'cancelled') THEN
                SELECT b.* INTO v_bind FROM operations.job_request_bindings AS b
                WHERE b.organization_id = v_dj.organization_id AND b.job_id = p_job_id;
                IF v_bind.training_run_id IS NOT NULL THEN
                    UPDATE ml.training_runs
                    SET status = CASE WHEN v_target_status = 'cancelled' THEN 'cancelled'
                                      ELSE 'failed' END,
                        finished_at = v_now
                    WHERE organization_id = v_dj.organization_id AND factory_id = v_bind.factory_id
                      AND training_run_id = v_bind.training_run_id
                      AND status IN ('queued', 'running');
                END IF;
                IF v_bind.workflow_id IS NOT NULL THEN
                    UPDATE integration.integrated_workflows
                    SET status = 'failed', completed_at = v_now
                    WHERE organization_id = v_dj.organization_id AND factory_id = v_bind.factory_id
                      AND workflow_id = v_bind.workflow_id AND status = 'pending';
                END IF;
            END IF;

            UPDATE operations.tenant_resource_quotas
            SET active_leased_jobs = GREATEST(0, active_leased_jobs - 1), updated_at = v_now
            WHERE organization_id = v_dj.organization_id;

            INSERT INTO operations.durable_job_attempts (
                organization_id, factory_id, job_id, attempt_number, fencing_token, worker_id,
                outcome_status, error_class, error_summary_redacted, started_at, finished_at
            ) VALUES (
                v_dj.organization_id, v_dj.factory_id, p_job_id, v_dj.attempt_count,
                p_fencing_token, p_worker_id, v_attempt_outcome, v_error_class,
                pg_catalog.left(COALESCE(p_error_summary, ''), 500), v_now, v_now
            );

            new_status := v_target_status; rejected_stale := FALSE; RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        f"""
        CREATE OR REPLACE FUNCTION operations.complete_durable_job(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_result_digest_sha256 TEXT, p_result_artifact_id UUID DEFAULT NULL
        )
        RETURNS TABLE (published BOOLEAN, rejection_reason TEXT)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID;
            v_now TIMESTAMPTZ;
            v_dj RECORD;
            v_requires_final BOOLEAN;
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL
               OR p_result_digest_sha256 IS NULL THEN
                RAISE EXCEPTION 'DB-C04: mandatory args missing' USING ERRCODE = '22004';
            END IF;
            SELECT dj.organization_id INTO v_oid FROM operations.durable_jobs AS dj
            WHERE dj.job_id = p_job_id;
            IF NOT FOUND THEN
                published := FALSE; rejection_reason := 'job_not_found'; RETURN NEXT; RETURN;
            END IF;
            {early_quota_void}
            SELECT * INTO v_dj FROM operations.durable_jobs AS dj WHERE dj.job_id = p_job_id
            FOR UPDATE;
            v_now := pg_catalog.clock_timestamp();

            SELECT jtr.requires_atomic_finalization INTO v_requires_final
            FROM operations.job_type_registry AS jtr WHERE jtr.job_type = v_dj.job_type;
            IF COALESCE(v_requires_final, TRUE) THEN
                RAISE EXCEPTION 'DB-C02: Job type % requires atomic finalization', v_dj.job_type
                    USING ERRCODE = '55000';
            END IF;
            IF COALESCE(
                v_dj.status NOT IN ('leased', 'running')
                OR v_dj.fencing_token IS DISTINCT FROM p_fencing_token
                OR v_dj.locked_by_worker_id IS DISTINCT FROM p_worker_id,
                TRUE
            ) THEN
                INSERT INTO operations.durable_job_attempts (
                    organization_id, factory_id, job_id, attempt_number, fencing_token,
                    worker_id, outcome_status, error_class, started_at, finished_at
                ) VALUES (
                    v_dj.organization_id, v_dj.factory_id, p_job_id,
                    GREATEST(1, v_dj.attempt_count), GREATEST(1, p_fencing_token),
                    p_worker_id, 'stale_fenced', 'StaleFencingToken', v_now, v_now
                );
                published := FALSE; rejection_reason := 'stale_fencing_or_not_leased';
                RETURN NEXT; RETURN;
            END IF;
            IF COALESCE(v_dj.lease_expires_at <= v_now, TRUE) THEN
                published := FALSE; rejection_reason := 'lease_expired_before_reclaim';
                RETURN NEXT; RETURN;
            END IF;
            IF v_dj.deadline_at <= v_now THEN
                UPDATE operations.durable_jobs SET status = 'dead_lettered',
                    locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
                WHERE job_id = p_job_id;
                UPDATE operations.tenant_resource_quotas
                SET active_leased_jobs = GREATEST(0, active_leased_jobs - 1), updated_at = v_now
                WHERE organization_id = v_dj.organization_id;
                INSERT INTO operations.durable_job_attempts (
                    organization_id, factory_id, job_id, attempt_number, fencing_token,
                    worker_id, outcome_status, error_class, started_at, finished_at
                ) VALUES (
                    v_dj.organization_id, v_dj.factory_id, p_job_id, v_dj.attempt_count,
                    p_fencing_token, p_worker_id, 'deadline_exceeded', 'DeadlineExceeded',
                    v_now, v_now
                );
                published := FALSE; rejection_reason := 'deadline_exceeded'; RETURN NEXT; RETURN;
            END IF;
            IF v_dj.cancel_requested_at IS NOT NULL THEN
                UPDATE operations.durable_jobs SET status = 'cancelled',
                    locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
                WHERE job_id = p_job_id;
                UPDATE operations.tenant_resource_quotas
                SET active_leased_jobs = GREATEST(0, active_leased_jobs - 1), updated_at = v_now
                WHERE organization_id = v_dj.organization_id;
                INSERT INTO operations.durable_job_attempts (
                    organization_id, factory_id, job_id, attempt_number, fencing_token,
                    worker_id, outcome_status, error_class, started_at, finished_at
                ) VALUES (
                    v_dj.organization_id, v_dj.factory_id, p_job_id, v_dj.attempt_count,
                    p_fencing_token, p_worker_id, 'cancelled', 'CancelledMidFlight', v_now, v_now
                );
                published := FALSE; rejection_reason := 'cancelled_mid_flight'; RETURN NEXT; RETURN;
            END IF;
            IF NOT COALESCE(
                operations._actor_job_authority(
                    v_dj.organization_id, v_dj.factory_id, v_dj.requested_by_user_id, v_dj.job_type
                ),
                FALSE
            ) THEN
                UPDATE operations.durable_jobs
                SET status = 'cancelled', cancel_requested_at = v_now,
                    locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
                WHERE job_id = p_job_id;
                UPDATE operations.tenant_resource_quotas
                SET active_leased_jobs = GREATEST(0, active_leased_jobs - 1), updated_at = v_now
                WHERE organization_id = v_dj.organization_id;
                INSERT INTO operations.durable_job_attempts (
                    organization_id, factory_id, job_id, attempt_number, fencing_token,
                    worker_id, outcome_status, error_class, started_at, finished_at
                ) VALUES (
                    v_dj.organization_id, v_dj.factory_id, p_job_id, v_dj.attempt_count,
                    p_fencing_token, p_worker_id, 'permission_revoked', 'ActorPermissionRevoked',
                    v_now, v_now
                );
                published := FALSE; rejection_reason := 'actor_authorization_revoked';
                RETURN NEXT; RETURN;
            END IF;

            UPDATE operations.durable_jobs
            SET status = 'succeeded', locked_by_worker_id = NULL, lease_expires_at = NULL,
                result_digest_sha256 = p_result_digest_sha256,
                result_artifact_id = p_result_artifact_id,
                completed_at = v_now, updated_at = v_now
            WHERE operations.durable_jobs.job_id = p_job_id;
            UPDATE operations.tenant_resource_quotas
            SET active_leased_jobs = GREATEST(0, active_leased_jobs - 1), updated_at = v_now
            WHERE organization_id = v_dj.organization_id;
            INSERT INTO operations.durable_job_attempts (
                organization_id, factory_id, job_id, attempt_number, fencing_token,
                worker_id, outcome_status, started_at, finished_at
            ) VALUES (
                v_dj.organization_id, v_dj.factory_id, p_job_id, v_dj.attempt_count,
                p_fencing_token, p_worker_id, 'succeeded', v_now, v_now
            );
            published := TRUE; rejection_reason := 'ok'; RETURN NEXT;
        END;
        $$
        """
    )

    for fn in (BEGIN_V2, OPEN_V1, BEGIN_V0, HEARTBEAT, CANCEL, COMMIT_V0, FAIL, COMPLETE):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    for fn in (BEGIN_V2, HEARTBEAT, FAIL, COMPLETE):
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO taqamind_worker")
    op.execute(f"GRANT EXECUTE ON FUNCTION {OPEN_V1} TO taqamind_publication_broker")
    op.execute(f"GRANT EXECUTE ON FUNCTION {CANCEL} TO taqamind_api")

    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")


def upgrade() -> None:
    _install_functions(decoupled=True)


def downgrade() -> None:
    _install_functions(decoupled=False)
