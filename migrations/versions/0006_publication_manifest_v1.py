"""Add a canonical, bounded lineage publication protocol without rewriting legacy evidence."""

from alembic import op

revision = "0006_publication_manifest_v1"
down_revision = "0005_scientific_engines_and_atomic_jobs"
branch_labels = None
depends_on = None

OPEN = "operations.open_lineage_manifest_v1(bigint,bigint,text,text,uuid,text,integer)"
PUBLISH = (
    "industrial.publish_lineage_manifest_v1(bigint,bigint,text,uuid,uuid,bigint,text,jsonb,jsonb)"
)
ROW_HASH = "industrial.lineage_row_sha256_v1(integer,text,text,text,text)"
MANIFEST_HASH = (
    "operations.lineage_manifest_sha256_v1(uuid,uuid,bigint,text,uuid,uuid,bigint,jsonb)"
)

LEGACY_BEGIN = "operations._begin_job_finalization_v0(bigint,bigint,text,text)"
BEGIN = "operations.begin_job_finalization(bigint,bigint,text,text)"


def upgrade() -> None:
    op.execute("""
        CREATE TABLE operations.lineage_manifests_v1 (
            organization_id uuid NOT NULL,
            factory_id uuid NOT NULL,
            job_id bigint NOT NULL,
            fencing_token bigint NOT NULL,
            xact_id xid8 NOT NULL,
            manifest_sha256 text NOT NULL,
            row_count integer NOT NULL,
            CONSTRAINT pk_lineage_manifests_v1
                PRIMARY KEY (organization_id, job_id, fencing_token),
            CONSTRAINT ck_lineage_manifests_v1_hash CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_lineage_manifests_v1_bound CHECK (row_count BETWEEN 1 AND 256),
            CONSTRAINT fk_lineage_manifests_v1_binding FOREIGN KEY
                (organization_id, factory_id, job_id)
            REFERENCES operations.job_request_bindings (organization_id, factory_id, job_id)
            ON DELETE RESTRICT
        )
    """)
    op.execute("""
        CREATE INDEX ix_lineage_manifests_v1_binding ON operations.lineage_manifests_v1
        (organization_id, factory_id, job_id)
    """)
    op.execute("""
        ALTER TABLE operations.lineage_manifests_v1 ENABLE ROW LEVEL SECURITY
    """)
    op.execute("""
        ALTER TABLE operations.lineage_manifests_v1 FORCE ROW LEVEL SECURITY
    """)
    op.execute("""
        CREATE POLICY lineage_marker_read ON operations.lineage_manifests_v1
        FOR SELECT TO taqamind_job_broker, taqamind_publication_broker USING (true)
    """)
    op.execute("""
        CREATE POLICY lineage_marker_insert ON operations.lineage_manifests_v1
        FOR INSERT TO taqamind_job_broker WITH CHECK (true)
    """)
    op.execute("""
        GRANT SELECT ON operations.lineage_manifests_v1
        TO taqamind_job_broker, taqamind_publication_broker
    """)
    op.execute("GRANT INSERT ON operations.lineage_manifests_v1 TO taqamind_job_broker")
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("GRANT CREATE ON SCHEMA industrial TO taqamind_publication_broker")
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    op.execute(f"ALTER FUNCTION {BEGIN} RENAME TO _begin_job_finalization_v0")
    op.execute(f"REVOKE EXECUTE ON FUNCTION {LEGACY_BEGIN} FROM taqamind_worker")
    op.execute("""
        CREATE FUNCTION operations.begin_job_finalization(
            p_job_id bigint, p_fencing_token bigint, p_worker_id text,
            p_result_manifest_sha256 text
        ) RETURNS TABLE (
            finalization_state text, organization_id uuid, factory_id uuid,
            expected_result_kinds text[]
        ) LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM operations.job_request_bindings b
                WHERE b.job_id = p_job_id AND b.request_kind = 'record_lineage_sync'
            ) THEN
                RAISE EXCEPTION 'Use the canonical V1 lineage publication endpoint'
                    USING ERRCODE = '55000';
            END IF;
            RETURN QUERY SELECT * FROM operations._begin_job_finalization_v0(
                p_job_id,p_fencing_token,p_worker_id,p_result_manifest_sha256);
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {BEGIN} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {BEGIN} TO taqamind_worker")
    op.execute("""
        CREATE FUNCTION operations.lineage_manifest_sha256_v1(
            org uuid, factory uuid, job bigint, request_hash text,
            revision_id uuid, upload_id uuid, generation bigint, expected jsonb
        ) RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path = ''
        AS $$
            SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
              pg_catalog.concat_ws('|', 'taqamind.publication.lineage.manifest.v1',
                org::text, factory::text, job::text, request_hash, revision_id::text,
                upload_id::text, generation::text, pg_catalog.jsonb_array_length(expected),
                (SELECT pg_catalog.string_agg(
                    (item->>'row_position') || ':' || (item->>'content_sha256'),
                    ',' ORDER BY (item->>'row_position')::integer)
                 FROM pg_catalog.jsonb_array_elements(expected) item)
              ), 'UTF8')), 'hex')
        $$
    """)
    op.execute("""
        CREATE FUNCTION operations.require_lineage_manifest_v1() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM operations.job_request_bindings b
                WHERE b.organization_id = NEW.organization_id AND b.job_id = NEW.job_id
                  AND b.request_kind = 'record_lineage_sync'
            ) AND NOT EXISTS (
                SELECT 1 FROM operations.lineage_manifests_v1 m
                WHERE m.organization_id = NEW.organization_id AND m.factory_id = NEW.factory_id
                  AND m.job_id = NEW.job_id AND m.fencing_token = NEW.fencing_token
                  AND m.xact_id = pg_catalog.pg_current_xact_id()
                  AND m.manifest_sha256 = NEW.result_manifest_sha256
            ) THEN
                RAISE EXCEPTION 'New lineage jobs require the bounded V1 publication protocol'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION operations.open_lineage_manifest_v1(
            job bigint, fence bigint, worker text, request_hash text,
            revision_id uuid, manifest_hash text, expected_count integer
        ) RETURNS TABLE (scope_org uuid, scope_factory uuid, state text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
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
            PERFORM 1 FROM operations.tenant_resource_quotas q
              WHERE q.organization_id = org FOR UPDATE;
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
    """)
    for fn in (OPEN, MANIFEST_HASH):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO taqamind_publication_broker")
    op.execute("""
        GRANT EXECUTE ON FUNCTION operations.commit_job_finalization(bigint,bigint,text)
        TO taqamind_publication_broker
    """)
    op.execute("""
        REVOKE ALL ON FUNCTION operations.require_lineage_manifest_v1() FROM PUBLIC
    """)
    op.execute("""
        GRANT EXECUTE ON FUNCTION operations.require_lineage_manifest_v1()
        TO taqamind_owner
    """)
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("""
        CREATE TRIGGER require_lineage_manifest_v1 BEFORE INSERT ON operations.job_finalizations
        FOR EACH ROW EXECUTE FUNCTION operations.require_lineage_manifest_v1()
    """)

    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    op.execute("""
        CREATE FUNCTION industrial.lineage_row_sha256_v1(
            pos integer, record_id text, observation_id text, record_hash text, trust text
        ) RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path = ''
        AS $$
            SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
              pg_catalog.concat_ws('|', 'taqamind.publication.lineage.row.v1', pos::text,
                pg_catalog.encode(pg_catalog.convert_to(record_id, 'UTF8'), 'hex'),
                pg_catalog.encode(pg_catalog.convert_to(observation_id, 'UTF8'), 'hex'),
                record_hash, trust), 'UTF8')), 'hex')
        $$
    """)
    op.execute("""
        CREATE FUNCTION industrial.publish_lineage_manifest_v1(
            job bigint, fence bigint, worker text,
            revision_id uuid, upload_id uuid, generation bigint,
            request_hash text, expected jsonb, batch jsonb
        ) RETURNS TABLE (
            finalization_state text, manifest_sha256 text, published_set_sha256 text,
            row_count integer
        ) LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            b operations.job_request_bindings%ROWTYPE;
            h record;
            source record;
            expected_sha text;
            actual_sha text;
            actual_entries jsonb;
            actual_count integer;
            receipt_id uuid;
        BEGIN
            IF job IS NULL OR fence IS NULL OR worker IS NULL OR revision_id IS NULL
               OR upload_id IS NULL OR generation IS NULL OR generation < 1
               OR request_hash IS NULL OR request_hash !~ '^[0-9a-f]{64}$'
               OR pg_catalog.jsonb_typeof(expected) IS DISTINCT FROM 'array'
               OR pg_catalog.jsonb_typeof(batch) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Invalid V1 publication arguments' USING ERRCODE = '22023';
            END IF;
            IF pg_catalog.jsonb_array_length(expected) NOT BETWEEN 1 AND 256
               OR pg_catalog.jsonb_array_length(batch) > 256
               OR pg_catalog.pg_column_size(batch) > 1048576
               OR pg_catalog.pg_column_size(expected) > 65536 THEN
                RAISE EXCEPTION 'V1 batch exceeds protocol bounds' USING ERRCODE = '22023';
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_catalog.jsonb_array_elements(expected) e
                WHERE pg_catalog.jsonb_typeof(e) IS DISTINCT FROM 'object'
                   OR (e - ARRAY['row_position','content_sha256']) <> '{}'::jsonb
                   OR pg_catalog.jsonb_typeof(e->'row_position') IS DISTINCT FROM 'number'
                   OR COALESCE(e->>'row_position','') !~ '^(0|[1-9][0-9]{0,9})$'
                   OR pg_catalog.jsonb_typeof(e->'content_sha256') IS DISTINCT FROM 'string'
                   OR COALESCE(e->>'content_sha256','') !~ '^[0-9a-f]{64}$'
            ) OR EXISTS (
                SELECT 1 FROM pg_catalog.jsonb_array_elements(expected) e
                GROUP BY (e->>'row_position') HAVING count(*) > 1
            ) THEN
                RAISE EXCEPTION 'Invalid or duplicate V1 manifest key' USING ERRCODE = '22023';
            END IF;
            SELECT b0.* INTO STRICT b FROM operations.job_request_bindings b0
            WHERE b0.job_id = job AND b0.canonical_request_sha256 = request_hash;
            expected_sha := operations.lineage_manifest_sha256_v1(
                b.organization_id, b.factory_id, job, request_hash,
                revision_id, upload_id, generation, expected);
            SELECT * INTO STRICT h FROM operations.open_lineage_manifest_v1(
                job, fence, worker, request_hash, revision_id,
                expected_sha, pg_catalog.jsonb_array_length(expected));
            manifest_sha256 := expected_sha;
            finalization_state := CASE WHEN h.state = 'open' THEN 'committed' ELSE h.state END;
            IF h.state = 'replay_committed' THEN
                IF pg_catalog.jsonb_array_length(batch) <> 0 THEN
                    RAISE EXCEPTION 'V1 replay accepts no replacement content'
                        USING ERRCODE = '22023';
                END IF;
                SELECT jf.published_set_sha256 INTO STRICT published_set_sha256
                  FROM operations.job_finalizations jf
                  WHERE jf.organization_id = b.organization_id
                    AND jf.job_id = job AND jf.fencing_token = fence;
                row_count := pg_catalog.jsonb_array_length(expected);
                RETURN NEXT;
                RETURN;
            END IF;

            SELECT dr.parent_revision_id, dr.row_count INTO source
              FROM industrial.dataset_revisions dr
              JOIN industrial.artifact_blobs ab ON ab.organization_id = dr.organization_id
                  AND ab.artifact_id = dr.artifact_id
              WHERE dr.organization_id = h.scope_org AND dr.factory_id = h.scope_factory
                AND dr.revision_id = publish_lineage_manifest_v1.revision_id
                AND dr.upload_id = publish_lineage_manifest_v1.upload_id
                AND ab.storage_generation = generation AND ab.lifecycle_state = 'admitted'
                AND ab.scan_status = 'clean';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'V1 source binding mismatch' USING ERRCODE = '42501';
            END IF;
            IF source.row_count <> pg_catalog.jsonb_array_length(expected) THEN
                RAISE EXCEPTION 'V1 requires a complete revision with at most 256 rows'
                    USING ERRCODE = '23514';
            END IF;
            IF EXISTS (
                SELECT 1 FROM pg_catalog.jsonb_array_elements(batch) x
                WHERE pg_catalog.jsonb_typeof(x) IS DISTINCT FROM 'object'
                   OR (x - ARRAY['row_position','record_canonical_id','observation_id',
                                 'record_sha256','trust_status']) <> '{}'::jsonb
                   OR pg_catalog.jsonb_typeof(x->'row_position') IS DISTINCT FROM 'number'
                   OR COALESCE(x->>'row_position','') !~ '^(0|[1-9][0-9]{0,9})$'
                   OR pg_catalog.jsonb_typeof(x->'record_canonical_id') IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(x->'observation_id') IS DISTINCT FROM 'string'
                   OR pg_catalog.octet_length(x->>'record_canonical_id') NOT BETWEEN 1 AND 512
                   OR pg_catalog.octet_length(x->>'observation_id') NOT BETWEEN 1 AND 512
                   OR pg_catalog.jsonb_typeof(x->'record_sha256') IS DISTINCT FROM 'string'
                   OR COALESCE(x->>'record_sha256','') !~ '^[0-9a-f]{64}$'
                   OR COALESCE(x->>'trust_status','') NOT IN
                         ('verified','quarantined','synthetic_reference')
            ) THEN
                RAISE EXCEPTION 'Invalid V1 row encoding' USING ERRCODE = '22023';
            END IF;

            WITH written AS (
                INSERT INTO industrial.record_lineage_events (
                    organization_id, factory_id, revision_id, parent_revision_id,
                    row_position, record_canonical_id, observation_id, record_sha256,
                    trust_status, source_job_id, published_by_worker_id, published_fencing_token
                )
                SELECT h.scope_org, h.scope_factory, publish_lineage_manifest_v1.revision_id,
                    source.parent_revision_id, x.row_position, x.record_canonical_id,
                    x.observation_id, x.record_sha256, x.trust_status, job, worker, fence
                FROM pg_catalog.jsonb_to_recordset(batch) AS x(
                    row_position integer, record_canonical_id text, observation_id text,
                    record_sha256 text, trust_status text)
                WHERE x.row_position < source.row_count
                RETURNING row_position, record_canonical_id, observation_id,
                          record_sha256, trust_status
            )
            SELECT count(*)::integer, pg_catalog.jsonb_agg(pg_catalog.jsonb_build_object(
                'row_position', w.row_position,
                'content_sha256', industrial.lineage_row_sha256_v1(w.row_position,
                    w.record_canonical_id, w.observation_id, w.record_sha256, w.trust_status))
                ORDER BY w.row_position)
            INTO actual_count, actual_entries FROM written w;
            actual_sha := operations.lineage_manifest_sha256_v1(
                h.scope_org, h.scope_factory, job, request_hash,
                publish_lineage_manifest_v1.revision_id, publish_lineage_manifest_v1.upload_id,
                generation, actual_entries);
            IF actual_count <> pg_catalog.jsonb_array_length(batch)
               OR actual_count <> pg_catalog.jsonb_array_length(expected)
               OR actual_sha IS DISTINCT FROM expected_sha THEN
                RAISE EXCEPTION 'Actual lineage publications do not match admitted V1 manifest'
                    USING ERRCODE = '23514';
            END IF;
            receipt_id := pg_catalog.md5(pg_catalog.concat_ws('|',
                'taqamind.publication.lineage.batch.v1', h.scope_org::text, job::text))::uuid;
            INSERT INTO operations.job_finalization_results(
                organization_id,factory_id,job_id,fencing_token,result_kind,result_id,content_sha256
            ) VALUES (h.scope_org,h.scope_factory,job,fence,'record_lineage_event',
                      receipt_id,actual_sha);
            SELECT r.published_set_sha256 INTO STRICT published_set_sha256
              FROM operations.commit_job_finalization(job, fence, worker) r;
            row_count := actual_count;
            RETURN NEXT;
        END
        $$
    """)
    for fn in (ROW_HASH, PUBLISH):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PUBLISH} TO taqamind_worker")
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_publication_broker")


def downgrade() -> None:
    # Close the migration path on a populated V1 deployment. A transactional
    # owner inspection is required because this table is protected by FORCE RLS.
    op.execute("LOCK TABLE operations.lineage_manifests_v1 IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE operations.lineage_manifests_v1 NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM operations.lineage_manifests_v1) THEN
                RAISE EXCEPTION 'Downgrade would discard V1 publication evidence'
                    USING ERRCODE = '55000';
            END IF;
        END $$
    """)
    op.execute("DROP TRIGGER require_lineage_manifest_v1 ON operations.job_finalizations")
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    op.execute(f"DROP FUNCTION {PUBLISH}")
    op.execute(f"DROP FUNCTION {ROW_HASH}")
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    op.execute(f"DROP FUNCTION {BEGIN}")
    op.execute(f"ALTER FUNCTION {LEGACY_BEGIN} RENAME TO begin_job_finalization")
    op.execute(f"GRANT EXECUTE ON FUNCTION {BEGIN} TO taqamind_worker")
    op.execute(f"DROP FUNCTION {OPEN}")
    op.execute(f"DROP FUNCTION {MANIFEST_HASH}")
    op.execute("DROP FUNCTION operations.require_lineage_manifest_v1()")
    op.execute("""
        REVOKE EXECUTE ON FUNCTION operations.commit_job_finalization(bigint,bigint,text)
        FROM taqamind_publication_broker
    """)
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")
    op.execute("DROP TABLE operations.lineage_manifests_v1")
