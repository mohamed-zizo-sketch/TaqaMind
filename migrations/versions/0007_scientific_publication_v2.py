"""Require versioned canonical commitments for scientific job finalization."""

from alembic import op

revision = "0007_scientific_publication_v2"
down_revision = "0006_publication_manifest_v1"
branch_labels = None
depends_on = None

# Fields are the versioned authoritative projection. Scope and request identity are
# committed by the enclosing manifest. Operational metadata and generated IDs are excluded.
PROJECTIONS = (
    (
        "industrial.validation_and_readiness_records",
        "dataset_validation_readiness",
        "",
        "revision_id readiness_status blocking_issue_count warning_count profile_summary_jsonb "
        "evidence_artifact_id evidence_artifact_sha256",
    ),
    (
        "industrial.record_lineage_events",
        "record_lineage_event",
        "row_position",
        "revision_id parent_revision_id row_position record_canonical_id observation_id "
        "record_sha256 trust_status upload_id storage_generation",
    ),
    (
        "industrial.observed_measurements",
        "verified_observed_measurement",
        "event_id observation_id metric_code",
        "revision_id event_id observation_id metric_code measured_value unit_code receipt_sha256 "
        "is_synthetic_reference measured_at",
    ),
    (
        "ml.model_versions",
        "model_version",
        "",
        "training_run_id training_dataset_revision_id split_id model_artifact_id contract_sha256 "
        "implementation_sha256 preparation_semantic_sha256 primary_metric_name "
        "primary_metric_value metrics_jsonb previous_model_version_id",
    ),
    (
        "ml.prediction_executions",
        "prediction_execution",
        "",
        "model_version_id request_revision_id engineered_revision_id receipt_sha256 payload_sha256 "
        "canonical_payload_artifact_id is_synthetic_reference row_count",
    ),
    (
        "ml.prediction_rows_and_drift",
        "prediction_row",
        "row_position",
        "row_position observation_id record_id predicted_value prediction_status drift_score",
    ),
    (
        "analytics.indicative_financial_outcomes",
        "indicative_financial_outcome",
        "",
        "prediction_id platform_module accounting_scope price_id tariff_id currency_code "
        "indicative_amount is_realized_savings is_synthetic_reference "
        "canonical_evidence_artifact_id evidence_sha256 as_of",
    ),
    (
        "analytics.observed_financial_outcomes",
        "observed_financial_outcome",
        "",
        "platform_module accounting_scope measurement_revision_id price_id tariff_id currency_code "
        "approved_accounting_cost period_range supersedes_outcome_id "
        "canonical_evidence_artifact_id evidence_sha256",
    ),
    (
        "analytics.monitoring_matches_and_corrections",
        "monitoring_match",
        "observation_id measurement_id",
        "prediction_id measurement_id observation_id predicted_value observed_value absolute_error "
        "qualification_status monitoring_result_sha256",
    ),
    (
        "optimization.optimization_results_and_attestations",
        "optimization_result",
        "",
        "opt_request_id scenario_id solver_status objective_value effective_policy_consistent "
        "is_approved_operational_decision operation_digest_sha256 attestation_digest_sha256 "
        "canonical_attestation_artifact_id attestation_artifact_sha256 request_payload_sha256 "
        "operation_type problem_digest_sha256 solver_policy_id requested_policy",
    ),
    (
        "integration.integrated_decision_evidence",
        "integrated_decision_evidence",
        "",
        "workflow_id dependency_binding_sha256 projection_sha256 economics_sha256 evidence_sha256 "
        "issuance_receipt_sha256 canonical_evidence_artifact_id non_execution_attestation "
        "prediction_id indicative_outcome_id opt_result_id",
    ),
)

BEGIN_V0 = "operations.begin_job_finalization(bigint,bigint,text,text)"
COMMIT = "operations.commit_job_finalization(bigint,bigint,text)"
INTERNAL_COMMIT = "operations._commit_job_finalization_v0(bigint,bigint,text)"
BEGIN_V2 = "operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb)"
BULK_LINEAGE = "industrial.publish_lineage_batch_v2(bigint,bigint,text,uuid,uuid,bigint,jsonb)"
BULK_OBSERVATIONS = "industrial.publish_observed_batch_v2(bigint,bigint,text,uuid,uuid,jsonb)"
BULK_MONITORING = "analytics.publish_monitoring_batch_v2(bigint,bigint,text,uuid,jsonb)"
PREDICTION_ARGS = "bigint,bigint,text,uuid,uuid,uuid,text,text,uuid,boolean,jsonb"
PREDICTION = f"ml.publish_prediction_execution({PREDICTION_ARGS})"
PREDICTION_V0 = f"ml._publish_prediction_execution_v0({PREDICTION_ARGS})"
V2_TABLES = ("operations.scientific_publications_v2", "operations.scientific_members_v2")


def upgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("""
        CREATE TABLE operations.scientific_publications_v2 (
            organization_id uuid NOT NULL,
            factory_id uuid NOT NULL,
            job_id bigint NOT NULL,
            fencing_token bigint NOT NULL CHECK (fencing_token > 0),
            xact_id xid8 NOT NULL,
            manifest_sha256 text NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT pk_scientific_publications_v2
                PRIMARY KEY (organization_id, job_id, fencing_token),
            CONSTRAINT uq_scientific_publications_v2_scope
                UNIQUE (organization_id, factory_id, job_id, fencing_token),
            CONSTRAINT fk_scientific_publications_v2_binding
                FOREIGN KEY (organization_id, factory_id, job_id)
                REFERENCES operations.job_request_bindings (organization_id, factory_id, job_id)
        )
    """)
    op.execute("""
        CREATE TABLE operations.scientific_members_v2 (
            organization_id uuid NOT NULL,
            factory_id uuid NOT NULL,
            job_id bigint NOT NULL,
            fencing_token bigint NOT NULL,
            kind text COLLATE "C" NOT NULL,
            member_key_sha256 text COLLATE "C" NOT NULL
                CHECK (member_key_sha256 ~ '^[0-9a-f]{64}$'),
            content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            verified boolean NOT NULL DEFAULT false,
            CONSTRAINT pk_scientific_members_v2 PRIMARY KEY
                (organization_id, factory_id, job_id, fencing_token, kind, member_key_sha256),
            CONSTRAINT fk_scientific_members_v2_publication
                FOREIGN KEY (organization_id, factory_id, job_id, fencing_token)
                REFERENCES operations.scientific_publications_v2
                    (organization_id, factory_id, job_id, fencing_token)
        )
    """)
    for table in V2_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY scientific_v2_broker_stream ON {table}
            FOR ALL TO taqamind_job_broker USING (true) WITH CHECK (true)
        """)
        op.execute(f"GRANT SELECT, INSERT ON {table} TO taqamind_job_broker")
    op.execute("""
        GRANT UPDATE (verified) ON operations.scientific_members_v2 TO taqamind_job_broker
    """)
    op.execute("""
        GRANT SELECT ON ml.prediction_rows_and_drift, industrial.observed_measurements
        TO taqamind_job_broker
    """)
    for table in (
        "ml.prediction_rows_and_drift",
        "industrial.observed_measurements",
    ):
        op.execute(f"""
            CREATE POLICY scientific_v2_broker_lookup ON {table}
            FOR SELECT TO taqamind_job_broker USING (true)
        """)
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("GRANT CREATE ON SCHEMA industrial, analytics, ml TO taqamind_publication_broker")
    op.execute("GRANT SELECT ON optimization.solver_policies TO taqamind_job_broker")
    op.execute("""
        CREATE POLICY scientific_v2_requested_policy ON optimization.solver_policies
        FOR SELECT TO taqamind_job_broker USING (true)
    """)
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    _canonical_functions()
    _capture_functions()
    _finalization_functions()
    for function in (
        "operations.canonical_publication_value_v2(jsonb)",
        "operations.publication_digest_v2(text,jsonb)",
        "operations.capture_scientific_members_v2()",
        "operations.bind_scientific_result_kind_v2()",
        "operations.require_scientific_publication_v2()",
        BEGIN_V2,
        COMMIT,
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
    for function in (
        "operations.capture_scientific_members_v2()",
        "operations.bind_scientific_result_kind_v2()",
        "operations.require_scientific_publication_v2()",
    ):
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO taqamind_owner")
    op.execute(f"GRANT EXECUTE ON FUNCTION {BEGIN_V2}, {COMMIT} TO taqamind_worker")
    op.execute(f"GRANT EXECUTE ON FUNCTION {COMMIT} TO taqamind_publication_broker")
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    _bulk_functions()
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("DROP TRIGGER require_lineage_manifest_v1 ON operations.job_finalizations")
    for table, kind, keys, columns in PROJECTIONS:
        op.execute(f"""
            CREATE TRIGGER capture_scientific_members_v2 AFTER INSERT ON {table}
            REFERENCING NEW TABLE AS published_rows FOR EACH STATEMENT EXECUTE FUNCTION
            operations.capture_scientific_members_v2('{kind}', '{keys}', '{columns}')
        """)
    op.execute("""
        CREATE TRIGGER bind_scientific_result_kind_v2 BEFORE INSERT
        ON operations.job_finalization_results FOR EACH ROW
        EXECUTE FUNCTION operations.bind_scientific_result_kind_v2()
    """)
    op.execute("""
        CREATE TRIGGER require_scientific_publication_v2 BEFORE INSERT
        ON operations.job_finalizations FOR EACH ROW
        EXECUTE FUNCTION operations.require_scientific_publication_v2()
    """)
    op.execute("""
        CREATE FUNCTION optimization.freeze_solver_policy_identity_v2() RETURNS trigger
        LANGUAGE plpgsql SET search_path = '' AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'A solver policy version must remain readable'
                    USING ERRCODE='55000';
            END IF;
            IF pg_catalog.to_jsonb(OLD) - 'is_active' <>
                pg_catalog.to_jsonb(NEW) - 'is_active' THEN
                RAISE EXCEPTION 'Publish a new solver policy version to change its identity'
                    USING ERRCODE='55000';
            END IF;
            RETURN NEW;
        END
        $$;
        REVOKE ALL ON FUNCTION optimization.freeze_solver_policy_identity_v2() FROM PUBLIC;
        CREATE TRIGGER freeze_solver_policy_identity_v2 BEFORE UPDATE OR DELETE
        ON optimization.solver_policies FOR EACH ROW
        EXECUTE FUNCTION optimization.freeze_solver_policy_identity_v2()
    """)
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")
    op.execute("REVOKE CREATE ON SCHEMA industrial, analytics, ml FROM taqamind_publication_broker")


def _canonical_functions() -> None:
    op.execute("""
        CREATE FUNCTION operations.canonical_publication_value_v2(value jsonb)
        RETURNS text LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = '' AS $$
        DECLARE encoded text;
        BEGIN
            CASE pg_catalog.jsonb_typeof(value)
            WHEN 'null' THEN RETURN 'n;';
            WHEN 'boolean' THEN RETURN CASE WHEN value = 'true'::jsonb THEN 't;' ELSE 'f;' END;
            WHEN 'number' THEN
                RETURN 'd' || pg_catalog.trim_scale((value #>> '{}')::numeric) || ';';
            WHEN 'string' THEN RETURN 's' ||
                pg_catalog.encode(pg_catalog.convert_to(value #>> '{}', 'UTF8'), 'hex') || ';';
            WHEN 'array' THEN
                SELECT pg_catalog.string_agg(operations.canonical_publication_value_v2(items.item),
                    '' ORDER BY items.ordinal) INTO encoded
                FROM pg_catalog.jsonb_array_elements(value) WITH ORDINALITY AS items(item, ordinal);
                RETURN '[' || COALESCE(encoded, '') || ']';
            WHEN 'object' THEN
                SELECT pg_catalog.string_agg(
                    operations.canonical_publication_value_v2(pg_catalog.to_jsonb(fields.key)) ||
                    operations.canonical_publication_value_v2(fields.item),
                    '' ORDER BY fields.key COLLATE "C") INTO encoded
                FROM pg_catalog.jsonb_each(value) fields(key, item);
                RETURN '{' || COALESCE(encoded, '') || '}';
            END CASE;
            RAISE EXCEPTION 'Invalid canonical publication type' USING ERRCODE = '22023';
        END
        $$
    """)


def _capture_functions() -> None:
    op.execute("""
        CREATE FUNCTION operations.capture_scientific_members_v2()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        SET TimeZone = 'UTC' AS $$
        DECLARE
            member_kind text := TG_ARGV[0];
            keys text[] := pg_catalog.string_to_array(TG_ARGV[1], ' ');
            columns text[] := pg_catalog.string_to_array(TG_ARGV[2], ' ');
            received integer;
            confirmed integer;
        BEGIN
            WITH incoming AS (
                SELECT pg_catalog.to_jsonb(r) AS data FROM published_rows r
            ), source AS (
                SELECT i.data, (i.data->>'organization_id')::uuid AS org,
                    (i.data->>'factory_id')::uuid AS factory,
                    COALESCE(p.source_job_id, (i.data->>'source_job_id')::bigint) AS job,
                    COALESCE(p.published_fencing_token,
                        (i.data->>'published_fencing_token')::bigint) AS fence
                FROM incoming i
                LEFT JOIN ml.prediction_executions p ON member_kind = 'prediction_row'
                  AND p.organization_id = (i.data->>'organization_id')::uuid
                  AND p.factory_id = (i.data->>'factory_id')::uuid
                  AND p.prediction_id = (i.data->>'prediction_id')::uuid
            ), normalized AS MATERIALIZED (
                SELECT s.*, s.data || CASE member_kind
                WHEN 'dataset_validation_readiness' THEN pg_catalog.jsonb_build_object(
                    'evidence_artifact_sha256', (
                        SELECT a.content_sha256 FROM industrial.artifact_blobs a
                        WHERE a.organization_id = s.org
                          AND a.artifact_id = (s.data->>'evidence_artifact_id')::uuid
                    ))
                WHEN 'record_lineage_event' THEN (
                    SELECT pg_catalog.jsonb_build_object(
                        'upload_id', d.upload_id, 'storage_generation', a.storage_generation)
                    FROM industrial.dataset_revisions d
                    JOIN industrial.artifact_blobs a
                      ON a.organization_id = d.organization_id AND a.artifact_id = d.artifact_id
                    WHERE d.organization_id = s.org AND d.factory_id = s.factory
                      AND d.revision_id = (s.data->>'revision_id')::uuid
                      AND a.lifecycle_state = 'admitted' AND a.scan_status = 'clean'
                )
                WHEN 'observed_financial_outcome' THEN pg_catalog.jsonb_build_object(
                    'period_range', pg_catalog.jsonb_build_array(
                        pg_catalog.lower((s.data->>'period_range')::tstzrange),
                        pg_catalog.upper((s.data->>'period_range')::tstzrange),
                        pg_catalog.lower_inc((s.data->>'period_range')::tstzrange),
                        pg_catalog.upper_inc((s.data->>'period_range')::tstzrange)))
                WHEN 'optimization_result' THEN (
                    SELECT pg_catalog.jsonb_build_object(
                        'solver_policy_id', p.solver_policy_id,
                        'requested_policy', pg_catalog.to_jsonb(p) -
                            ARRAY['organization_id','solver_policy_id','created_at','is_active'],
                        'operation_type', q.operation_type,
                        'request_payload_sha256', q.request_payload_sha256,
                        'problem_digest_sha256', c.problem_digest_sha256,
                        'attestation_artifact_sha256', a.content_sha256
                    )
                    FROM optimization.optimization_scenarios c
                    JOIN optimization.optimization_requests q
                      ON q.organization_id = c.organization_id
                      AND q.factory_id = c.factory_id AND q.opt_request_id = c.opt_request_id
                    JOIN optimization.solver_policies p ON p.organization_id = c.organization_id
                      AND p.solver_policy_id = c.solver_policy_id
                    JOIN industrial.artifact_blobs a ON a.organization_id = c.organization_id
                      AND a.artifact_id = (s.data->>'canonical_attestation_artifact_id')::uuid
                    WHERE c.organization_id = s.org AND c.factory_id = s.factory
                      AND c.scenario_id = (s.data->>'scenario_id')::uuid
                )
                WHEN 'integrated_decision_evidence' THEN (
                    SELECT pg_catalog.jsonb_object_agg(
                        CASE r.result_kind WHEN 'prediction_execution' THEN 'prediction_id'
                            WHEN 'indicative_financial_outcome' THEN 'indicative_outcome_id'
                            WHEN 'optimization_result' THEN 'opt_result_id' END, r.result_id)
                    FROM operations.job_finalization_results r
                    LEFT JOIN ml.prediction_executions p
                      ON r.result_kind = 'prediction_execution'
                     AND p.organization_id = r.organization_id AND p.factory_id = r.factory_id
                     AND p.prediction_id = r.result_id AND p.source_job_id = r.job_id
                     AND p.published_fencing_token = r.fencing_token
                    WHERE r.organization_id = s.org AND r.factory_id = s.factory
                      AND r.job_id = s.job AND r.fencing_token = s.fence
                      AND r.result_kind IN
                        ('prediction_execution', 'indicative_financial_outcome',
                         'optimization_result')
                      AND (r.result_kind <> 'prediction_execution'
                           OR p.receipt_sha256 = s.data->>'issuance_receipt_sha256')
                    HAVING count(*) = 3
                )
                ELSE '{}'::jsonb END AS projection
                FROM source s
            ), members AS MATERIALIZED (
                SELECT n.org, n.factory, n.job, n.fence,
                    operations.publication_digest_v2(
                        'taqamind.publication.member-key.v2',
                        pg_catalog.jsonb_build_array(member_kind, (
                            SELECT COALESCE(pg_catalog.jsonb_agg(n.projection->k.field
                                ORDER BY k.position), '[]'::jsonb)
                            FROM pg_catalog.unnest(keys) WITH ORDINALITY k(field, position)
                        ))) AS key_digest,
                    operations.publication_digest_v2(
                        'taqamind.publication.member.v2',
                        pg_catalog.jsonb_build_array(member_kind, (
                            SELECT pg_catalog.jsonb_object_agg(field, n.projection->field)
                            FROM pg_catalog.unnest(columns) field
                        ))) AS content_digest
                FROM normalized n
                JOIN operations.scientific_publications_v2 h
                  ON h.organization_id = n.org AND h.factory_id = n.factory
                 AND h.job_id = n.job AND h.fencing_token = n.fence
                 AND h.xact_id = pg_catalog.pg_current_xact_id()
                JOIN operations.job_finalizations f
                  ON f.organization_id = h.organization_id AND f.job_id = h.job_id
                 AND f.fencing_token = h.fencing_token AND f.state = 'open'
                WHERE n.projection ?& columns
                  AND pg_catalog.octet_length(n.projection::text) <= CASE WHEN member_kind IN (
                      'record_lineage_event','prediction_row','verified_observed_measurement',
                      'monitoring_match'
                  ) THEN 16384 ELSE 262144 END
                  AND (member_kind <> 'prediction_row' OR EXISTS (
                    SELECT 1 FROM ml.prediction_executions p
                    WHERE p.organization_id = n.org AND p.factory_id = n.factory
                      AND p.prediction_id = (n.projection->>'prediction_id')::uuid
                      AND (n.projection->>'row_position')::integer < p.row_count
                  ))
                  AND (member_kind <> 'monitoring_match' OR EXISTS (
                    SELECT 1 FROM industrial.observed_measurements o
                    JOIN ml.prediction_rows_and_drift p
                      ON p.organization_id = o.organization_id AND p.factory_id = o.factory_id
                     AND p.observation_id = o.observation_id
                    WHERE o.organization_id = n.org AND o.factory_id = n.factory
                      AND o.measurement_id = (n.projection->>'measurement_id')::bigint
                      AND o.observation_id = n.projection->>'observation_id'
                      AND o.measured_value = (n.projection->>'observed_value')::numeric
                      AND p.prediction_id = (n.projection->>'prediction_id')::uuid
                    HAVING count(*) = 1
                      AND min(p.predicted_value) = (n.projection->>'predicted_value')::numeric
                  ))
            ), matched AS (
                UPDATE operations.scientific_members_v2 e SET verified = true
                FROM members m
                WHERE e.organization_id = m.org AND e.factory_id = m.factory
                  AND e.job_id = m.job AND e.fencing_token = m.fence AND e.kind = member_kind
                  AND e.member_key_sha256 = m.key_digest AND e.content_sha256 = m.content_digest
                  AND NOT e.verified
                RETURNING 1
            )
            SELECT (SELECT count(*) FROM source),
                (SELECT count(*) FROM matched) + (
                    SELECT count(*) FROM source v
                    JOIN operations.lineage_manifests_v1 h
                      ON member_kind = 'record_lineage_event'
                     AND h.organization_id = v.org AND h.factory_id = v.factory
                     AND h.job_id = v.job AND h.fencing_token = v.fence
                     AND h.xact_id = pg_catalog.pg_current_xact_id()
                )
            INTO received, confirmed;
            IF received <> confirmed THEN
                RAISE EXCEPTION 'Written scientific member differs from admitted V2 projection'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION operations.bind_scientific_result_kind_v2()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            manifest text;
            members jsonb;
        BEGIN
            SELECT h.manifest_sha256 INTO manifest FROM operations.scientific_publications_v2 h
            WHERE h.organization_id = NEW.organization_id AND h.factory_id = NEW.factory_id
              AND h.job_id = NEW.job_id AND h.fencing_token = NEW.fencing_token
              AND h.xact_id = pg_catalog.pg_current_xact_id();
            IF NOT FOUND THEN
                RETURN NEW;
            END IF;
            IF NEW.result_kind IN
                ('record_lineage_event','verified_observed_measurement','monitoring_match')
                AND EXISTS (
                    SELECT 1 FROM operations.job_finalization_results r
                    WHERE r.organization_id = NEW.organization_id AND r.job_id = NEW.job_id
                      AND r.fencing_token = NEW.fencing_token AND r.result_kind = NEW.result_kind
                ) THEN
                RETURN NULL;
            END IF;
            SELECT pg_catalog.jsonb_agg(pg_catalog.jsonb_build_array(
                       m.kind, m.member_key_sha256, m.content_sha256)
                       ORDER BY m.kind, m.member_key_sha256) INTO members
            FROM operations.scientific_members_v2 m
            WHERE m.organization_id = NEW.organization_id AND m.factory_id = NEW.factory_id
              AND m.job_id = NEW.job_id AND m.fencing_token = NEW.fencing_token
              AND (m.kind = NEW.result_kind OR (
                  NEW.result_kind = 'prediction_execution' AND m.kind = 'prediction_row'));
            IF members IS NULL THEN
                RAISE EXCEPTION 'Scientific kind does not occur in V2 manifest'
                    USING ERRCODE = '23514';
            END IF;
            NEW.content_sha256 := operations.publication_digest_v2(
                'taqamind.publication.kind.v2',
                pg_catalog.jsonb_build_array(manifest, NEW.result_kind, members));
            IF NEW.result_kind IN
                ('record_lineage_event','verified_observed_measurement','monitoring_match') THEN
                NEW.result_id := pg_catalog.md5(pg_catalog.concat_ws('|',
                    'taqamind.publication.batch-ref.v2', NEW.organization_id,
                    NEW.job_id, NEW.result_kind))::uuid;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION operations.require_scientific_publication_v2()
        RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM operations.scientific_publications_v2 h
                WHERE h.organization_id = NEW.organization_id AND h.factory_id = NEW.factory_id
                  AND h.job_id = NEW.job_id AND h.fencing_token = NEW.fencing_token
                  AND h.xact_id = NEW.xact_id AND h.manifest_sha256 = NEW.result_manifest_sha256
            ) OR EXISTS (
                SELECT 1 FROM operations.lineage_manifests_v1 h
                WHERE h.organization_id = NEW.organization_id AND h.factory_id = NEW.factory_id
                  AND h.job_id = NEW.job_id AND h.fencing_token = NEW.fencing_token
                  AND h.xact_id = NEW.xact_id AND h.manifest_sha256 = NEW.result_manifest_sha256
            ) THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Scientific publication requires an admitted manifest'
                USING ERRCODE = '55000';
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION operations.publication_digest_v2(domain text, value jsonb)
        RETURNS text LANGUAGE sql IMMUTABLE STRICT SET search_path = '' AS $$
            SELECT pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
                domain || '|' || operations.canonical_publication_value_v2(value), 'UTF8')), 'hex')
        $$
    """)


def _finalization_functions() -> None:
    op.execute(f"REVOKE EXECUTE ON FUNCTION {BEGIN_V0} FROM taqamind_worker")
    op.execute(f"ALTER FUNCTION {COMMIT} RENAME TO _commit_job_finalization_v0")
    op.execute(f"""
        REVOKE EXECUTE ON FUNCTION {INTERNAL_COMMIT}
        FROM taqamind_worker, taqamind_publication_broker
    """)
    op.execute("""
        CREATE FUNCTION operations.begin_scientific_publication_v2(
            org uuid, factory uuid, job bigint, fence bigint, worker text,
            request_hash text, expected jsonb
        ) RETURNS TABLE (
            finalization_state text, manifest_sha256 text, published_set_sha256 text
        ) LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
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
               OR request_hash IS NULL OR request_hash !~ '^[0-9a-f]{64}$'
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
                   OR (e - ARRAY['kind','member_key_sha256','content_sha256']) <> '{}'::jsonb
                   OR pg_catalog.jsonb_typeof(e->'kind') IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(e->'member_key_sha256') IS DISTINCT FROM 'string'
                   OR pg_catalog.jsonb_typeof(e->'content_sha256') IS DISTINCT FROM 'string'
                   OR e->>'member_key_sha256' !~ '^[0-9a-f]{64}$'
                   OR e->>'content_sha256' !~ '^[0-9a-f]{64}$'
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

            PERFORM 1 FROM operations.tenant_resource_quotas q
                WHERE q.organization_id = org FOR UPDATE;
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
    """)
    op.execute("""
        CREATE FUNCTION operations.commit_job_finalization(
            p_job_id bigint, p_fencing_token bigint, p_worker_id text
        ) RETURNS TABLE (job_status text, published_set_sha256 text)
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            f operations.job_finalizations%ROWTYPE;
            j operations.durable_jobs%ROWTYPE;
        BEGIN
            SELECT h.* INTO f FROM operations.job_finalizations h
            WHERE h.job_id = p_job_id AND h.fencing_token = p_fencing_token
              AND h.worker_id = p_worker_id AND h.xact_id = pg_catalog.pg_current_xact_id()
              AND h.state = 'open';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'No open scientific finalization in this transaction'
                    USING ERRCODE='55000';
            END IF;
            IF EXISTS (
                SELECT 1 FROM operations.scientific_members_v2 m
                WHERE m.organization_id = f.organization_id AND m.factory_id = f.factory_id
                  AND m.job_id = f.job_id AND m.fencing_token = f.fencing_token AND NOT m.verified
            ) THEN
                RAISE EXCEPTION 'Scientific publication is missing required V2 members'
                    USING ERRCODE = '23514';
            END IF;
            SELECT d.* INTO STRICT j FROM operations.durable_jobs d
                WHERE d.organization_id = f.organization_id AND d.job_id = f.job_id;
            SELECT r.job_status, r.published_set_sha256 INTO STRICT job_status, published_set_sha256
            FROM operations._commit_job_finalization_v0(p_job_id, p_fencing_token, p_worker_id) r;
            IF j.lease_expires_at IS NULL OR j.deadline_at IS NULL OR
                LEAST(j.lease_expires_at, j.deadline_at) <= pg_catalog.clock_timestamp() THEN
                RAISE EXCEPTION 'Scientific publication expired while finalizing'
                    USING ERRCODE = '55000';
            END IF;
            IF NOT COALESCE(operations._actor_job_authority(
                j.organization_id, j.factory_id, j.requested_by_user_id, j.job_type), false) THEN
                RAISE EXCEPTION 'Scientific actor authority revoked while finalizing'
                    USING ERRCODE = '42501';
            END IF;
            RETURN NEXT;
        END
        $$
    """)


def _bulk_functions() -> None:
    op.execute(f"ALTER FUNCTION {PREDICTION} RENAME TO _publish_prediction_execution_v0")
    op.execute(f"REVOKE EXECUTE ON FUNCTION {PREDICTION_V0} FROM taqamind_worker")
    op.execute("""
        CREATE FUNCTION ml.publish_prediction_execution(
            job bigint, fence bigint, worker text, model uuid, request_revision uuid,
            engineered_revision uuid, receipt_hash text, payload_hash text, artifact uuid,
            synthetic boolean, batch jsonb
        ) RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        BEGIN
            IF pg_catalog.jsonb_typeof(batch) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Prediction child set must be an array' USING ERRCODE='22023';
            END IF;
            IF pg_catalog.jsonb_array_length(batch) > 10000
                OR pg_catalog.octet_length(batch::text) > 8388608 THEN
                RAISE EXCEPTION 'Prediction child set exceeds the transport budget'
                    USING ERRCODE='22023';
            END IF;
            RETURN ml._publish_prediction_execution_v0(
                job, fence, worker, model, request_revision, engineered_revision,
                receipt_hash, payload_hash, artifact, synthetic, batch);
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {PREDICTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PREDICTION} TO taqamind_worker")
    op.execute("""
        CREATE FUNCTION industrial.publish_lineage_batch_v2(
            job bigint, fence bigint, worker text, rev uuid, upload uuid,
            generation bigint, batch jsonb
        ) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            b operations.job_request_bindings%ROWTYPE;
            source industrial.dataset_revisions%ROWTYPE;
            published integer;
        BEGIN
            IF pg_catalog.jsonb_typeof(batch) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Lineage transport batch must be an array' USING ERRCODE='22023';
            END IF;
            IF pg_catalog.jsonb_array_length(batch) NOT BETWEEN 1 AND 512
                OR pg_catalog.octet_length(batch::text) > 1048576 THEN
                RAISE EXCEPTION 'Lineage transport batch exceeds its bound' USING ERRCODE='22023';
            END IF;
            SELECT * INTO STRICT b FROM ml._require_open_finalization(
                job, fence, worker, 'record_lineage_event');
            IF b.dataset_revision_id IS DISTINCT FROM rev THEN
                RAISE EXCEPTION 'Lineage revision does not match request' USING ERRCODE='42501';
            END IF;
            SELECT d.* INTO source FROM industrial.dataset_revisions d
            JOIN industrial.artifact_blobs a
              ON a.organization_id = d.organization_id AND a.artifact_id = d.artifact_id
            WHERE d.organization_id = b.organization_id AND d.factory_id = b.factory_id
              AND d.revision_id = rev AND d.upload_id = upload AND a.storage_generation = generation
              AND a.lifecycle_state = 'admitted' AND a.scan_status = 'clean';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Lineage source does not match the admitted artifact'
                    USING ERRCODE='42501';
            END IF;
            INSERT INTO industrial.record_lineage_events (
                organization_id, factory_id, revision_id, parent_revision_id,
                row_position, record_canonical_id, observation_id, record_sha256, trust_status,
                source_job_id, published_by_worker_id, published_fencing_token
            )
            SELECT b.organization_id, b.factory_id, rev, source.parent_revision_id,
                r.row_position, r.record_canonical_id, r.observation_id,
                r.record_sha256, r.trust_status,
                job, worker, fence
            FROM pg_catalog.jsonb_to_recordset(batch) r(
                row_position integer, record_canonical_id text, observation_id text,
                record_sha256 text, trust_status text)
            WHERE r.row_position >= 0 AND r.row_position < source.row_count
              AND pg_catalog.octet_length(r.record_canonical_id) BETWEEN 1 AND 512
              AND pg_catalog.octet_length(r.observation_id) BETWEEN 1 AND 512;
            GET DIAGNOSTICS published = ROW_COUNT;
            IF published <> pg_catalog.jsonb_array_length(batch) THEN
                RAISE EXCEPTION 'Lineage batch contains a missing or invalid row'
                    USING ERRCODE='23514';
            END IF;
            INSERT INTO operations.job_finalization_results (
                organization_id,factory_id,job_id,fencing_token,result_kind,result_id,content_sha256
            ) VALUES (b.organization_id,b.factory_id,job,fence,'record_lineage_event',
                pg_catalog.md5('taqamind.publication.lineage.v2|' || job)::uuid,
                pg_catalog.repeat('0', 64));
            RETURN published;
        END
        $$
    """)
    op.execute(f"REVOKE ALL ON FUNCTION {BULK_LINEAGE} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {BULK_LINEAGE} TO taqamind_worker")
    op.execute("""
        CREATE FUNCTION industrial.publish_observed_batch_v2(
            job bigint, fence bigint, worker text, submission uuid, rev uuid, batch jsonb
        ) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            b operations.job_request_bindings%ROWTYPE;
            source industrial.submitted_observation_batches%ROWTYPE;
            published integer;
        BEGIN
            IF pg_catalog.jsonb_typeof(batch) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Observation batch must be an array' USING ERRCODE='22023';
            END IF;
            IF pg_catalog.jsonb_array_length(batch) NOT BETWEEN 1 AND 512
                OR pg_catalog.octet_length(batch::text) > 1048576 THEN
                RAISE EXCEPTION 'Observation transport batch exceeds its bound'
                    USING ERRCODE='22023';
            END IF;
            SELECT * INTO STRICT b FROM ml._require_open_finalization(
                job, fence, worker, 'verified_observed_measurement');
            SELECT s.* INTO source FROM industrial.submitted_observation_batches s
            WHERE s.organization_id = b.organization_id AND s.factory_id = b.factory_id
              AND s.submission_batch_id = submission AND s.dataset_revision_id = rev
              AND s.submission_batch_id = b.submission_batch_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Observation batch does not match the admitted revision'
                    USING ERRCODE='42501';
            END IF;
            INSERT INTO industrial.observed_measurements (
                organization_id, factory_id, sector_code, process_code, revision_id, event_id,
                observation_id, metric_code, measured_value, unit_code, receipt_sha256,
                is_synthetic_reference, measured_at, source_job_id, published_by_worker_id,
                published_fencing_token
            )
            SELECT b.organization_id, b.factory_id, source.sector_code, source.process_code,
                rev, r.event_id, r.observation_id, r.metric_code, r.measured_value, r.unit_code,
                r.receipt_sha256, r.is_synthetic_reference, r.measured_at, job, worker, fence
            FROM pg_catalog.jsonb_to_recordset(batch) r(
                event_id text, observation_id text, metric_code text, measured_value numeric,
                unit_code text, receipt_sha256 text, is_synthetic_reference boolean,
                measured_at timestamptz);
            GET DIAGNOSTICS published = ROW_COUNT;
            INSERT INTO operations.job_finalization_results (
                organization_id,factory_id,job_id,fencing_token,result_kind,result_id,content_sha256
            ) VALUES (b.organization_id,b.factory_id,job,fence,'verified_observed_measurement',
                pg_catalog.md5('taqamind.publication.observation.v2|' || job)::uuid,
                pg_catalog.repeat('0', 64));
            RETURN published;
        END
        $$
    """)
    op.execute("""
        CREATE FUNCTION analytics.publish_monitoring_batch_v2(
            job bigint, fence bigint, worker text, prediction uuid, batch jsonb
        ) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $$
        DECLARE
            b operations.job_request_bindings%ROWTYPE;
            published integer;
        BEGIN
            IF pg_catalog.jsonb_typeof(batch) IS DISTINCT FROM 'array' THEN
                RAISE EXCEPTION 'Monitoring batch must be an array' USING ERRCODE='22023';
            END IF;
            IF pg_catalog.jsonb_array_length(batch) NOT BETWEEN 1 AND 512
                OR pg_catalog.octet_length(batch::text) > 1048576 THEN
                RAISE EXCEPTION 'Monitoring transport batch exceeds its bound'
                    USING ERRCODE='22023';
            END IF;
            SELECT * INTO STRICT b FROM ml._require_open_finalization(
                job, fence, worker, 'monitoring_match');
            IF b.prediction_id IS DISTINCT FROM prediction THEN
                RAISE EXCEPTION 'Monitoring prediction does not match request'
                    USING ERRCODE='42501';
            END IF;
            INSERT INTO analytics.monitoring_matches_and_corrections (
                organization_id,factory_id,prediction_id,measurement_id,observation_id,
                predicted_value,observed_value,absolute_error,qualification_status,
                monitoring_result_sha256, source_job_id,
                published_by_worker_id, published_fencing_token
            )
            SELECT b.organization_id,b.factory_id,prediction,r.measurement_id,r.observation_id,
                r.predicted_value,r.observed_value,r.absolute_error,r.qualification_status,
                r.monitoring_result_sha256,job,worker,fence
            FROM pg_catalog.jsonb_to_recordset(batch) r(
                measurement_id bigint, observation_id text, predicted_value numeric,
                observed_value numeric, absolute_error numeric, qualification_status text,
                monitoring_result_sha256 text
            )
            JOIN industrial.observed_measurements o
              ON o.organization_id = b.organization_id AND o.factory_id = b.factory_id
             AND o.measurement_id = r.measurement_id AND o.revision_id = b.measurement_revision_id;
            GET DIAGNOSTICS published = ROW_COUNT;
            IF published <> pg_catalog.jsonb_array_length(batch) THEN
                RAISE EXCEPTION 'A monitoring member is outside the measurement request'
                    USING ERRCODE='42501';
            END IF;
            INSERT INTO operations.job_finalization_results (
                organization_id,factory_id,job_id,fencing_token,result_kind,result_id,content_sha256
            ) VALUES (b.organization_id,b.factory_id,job,fence,'monitoring_match',
                pg_catalog.md5('taqamind.publication.monitoring.v2|' || job)::uuid,
                pg_catalog.repeat('0', 64));
            RETURN published;
        END
        $$
    """)
    for function in (BULK_OBSERVATIONS, BULK_MONITORING):
        op.execute(f"REVOKE ALL ON FUNCTION {function} FROM PUBLIC")
        op.execute(f"GRANT EXECUTE ON FUNCTION {function} TO taqamind_worker")


def downgrade() -> None:
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("LOCK TABLE operations.scientific_publications_v2 IN ACCESS EXCLUSIVE MODE")
    op.execute("ALTER TABLE operations.scientific_publications_v2 NO FORCE ROW LEVEL SECURITY")
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM operations.scientific_publications_v2) THEN
                RAISE EXCEPTION 'Downgrade would erase canonical scientific publication evidence';
            END IF;
        END $$
    """)
    for table, _, _, _ in PROJECTIONS:
        op.execute(f"DROP TRIGGER capture_scientific_members_v2 ON {table}")
    op.execute("DROP TRIGGER bind_scientific_result_kind_v2 ON operations.job_finalization_results")
    op.execute("DROP TRIGGER require_scientific_publication_v2 ON operations.job_finalizations")
    op.execute("""
        DROP TRIGGER freeze_solver_policy_identity_v2 ON optimization.solver_policies;
        DROP FUNCTION optimization.freeze_solver_policy_identity_v2();
        DROP POLICY scientific_v2_requested_policy ON optimization.solver_policies;
        REVOKE SELECT ON optimization.solver_policies FROM taqamind_job_broker
    """)
    op.execute("""
        CREATE TRIGGER require_lineage_manifest_v1 BEFORE INSERT ON operations.job_finalizations
        FOR EACH ROW EXECUTE FUNCTION operations.require_lineage_manifest_v1()
    """)
    op.execute("GRANT CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("GRANT CREATE ON SCHEMA ml TO taqamind_publication_broker")
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    op.execute(f"DROP FUNCTION {BEGIN_V2}")
    op.execute(f"DROP FUNCTION {COMMIT}")
    op.execute(f"ALTER FUNCTION {INTERNAL_COMMIT} RENAME TO commit_job_finalization")
    op.execute(
        f"GRANT EXECUTE ON FUNCTION {COMMIT} TO taqamind_worker, taqamind_publication_broker"
    )
    op.execute(f"GRANT EXECUTE ON FUNCTION {BEGIN_V0} TO taqamind_worker")
    op.execute("DROP FUNCTION operations.require_scientific_publication_v2()")
    op.execute("DROP FUNCTION operations.bind_scientific_result_kind_v2()")
    op.execute("DROP FUNCTION operations.capture_scientific_members_v2()")
    op.execute("DROP FUNCTION operations.publication_digest_v2(text,jsonb)")
    op.execute("DROP FUNCTION operations.canonical_publication_value_v2(jsonb)")
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    op.execute(f"DROP FUNCTION {PREDICTION}")
    op.execute(f"ALTER FUNCTION {PREDICTION_V0} RENAME TO publish_prediction_execution")
    op.execute(f"GRANT EXECUTE ON FUNCTION {PREDICTION} TO taqamind_worker")
    for function in (BULK_LINEAGE, BULK_OBSERVATIONS, BULK_MONITORING):
        op.execute(f"DROP FUNCTION IF EXISTS {function}")
    op.execute("SET LOCAL ROLE taqamind_owner")
    for table in (
        "ml.prediction_rows_and_drift",
        "industrial.observed_measurements",
    ):
        op.execute(f"DROP POLICY scientific_v2_broker_lookup ON {table}")
        op.execute(f"REVOKE SELECT ON {table} FROM taqamind_job_broker")
    op.execute("DROP TABLE operations.scientific_members_v2")
    op.execute("DROP TABLE operations.scientific_publications_v2")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")
    op.execute("REVOKE CREATE ON SCHEMA ml FROM taqamind_publication_broker")
