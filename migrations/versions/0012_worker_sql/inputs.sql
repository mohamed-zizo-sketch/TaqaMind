SET LOCAL ROLE taqamind_job_broker;

CREATE FUNCTION operations.get_scientific_worker_inputs(
    p_job bigint,p_fence bigint,p_token text,p_request text
) RETURNS jsonb LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path='' AS $$
DECLARE a operations.scientific_worker_attempts%ROWTYPE;
        j operations.durable_jobs%ROWTYPE;
        b operations.job_request_bindings%ROWTYPE;
        inputs jsonb;
BEGIN
    a := operations._verify_scientific_attempt(p_job,p_fence,p_token,p_request);
    j := operations._lock_scientific_attempt(p_job,p_fence);
    SELECT b0.* INTO STRICT b FROM operations.job_request_bindings b0
        WHERE (b0.organization_id,b0.factory_id,b0.job_id)=(a.organization_id,a.factory_id,p_job);

    WITH dataset AS (
        SELECT d.* FROM industrial.dataset_revisions d
        WHERE (d.organization_id,d.factory_id,d.revision_id)=
              (a.organization_id,a.factory_id,b.dataset_revision_id)
    ), source_dataset AS (
        SELECT p.* FROM dataset d JOIN industrial.dataset_revisions p
          ON (p.organization_id,p.factory_id,p.dataset_id,p.revision_id)=
             (d.organization_id,d.factory_id,d.dataset_id,d.parent_revision_id)
        WHERE b.request_kind='ml_training'
    ), engineered AS (
        SELECT d.* FROM industrial.dataset_revisions d
        WHERE (d.organization_id,d.factory_id,d.revision_id)=
              (a.organization_id,a.factory_id,b.engineered_revision_id)
    ), mapping AS (
        SELECT m.approval_id,m.revision_id,m.spec_sha256,
               m.mapping_spec_jsonb,m.unit_conversions_jsonb
        FROM industrial.mapping_and_unit_approvals m
        WHERE (m.organization_id,m.factory_id,m.revision_id)=
              (a.organization_id,a.factory_id,b.dataset_revision_id)
          AND m.approval_id::text=j.payload_jsonb->>'mapping_approval_id'
          AND m.approval_status='approved'
    ), readiness AS (
        SELECT v.validation_id,v.revision_id,v.readiness_status,v.evidence_artifact_id,
               v.blocking_issue_count,v.warning_count,v.profile_summary_jsonb
        FROM industrial.validation_and_readiness_records v
        WHERE (v.organization_id,v.factory_id,v.revision_id)=
              (a.organization_id,a.factory_id,b.dataset_revision_id)
          AND v.validation_id::text=j.payload_jsonb->>'validation_id'
    ), training AS (
        SELECT t.training_run_id,t.candidate_config_jsonb,s.split_id,s.preparation_semantic_sha256,
               s.split_manifest_artifact_id,s.split_strategy,s.train_row_count,s.val_row_count,s.test_row_count
        FROM ml.training_runs t JOIN ml.preprocessing_and_split_records s
          ON (s.organization_id,s.factory_id,s.split_id,s.dataset_revision_id)=
             (t.organization_id,t.factory_id,t.split_id,t.dataset_revision_id)
        WHERE (t.organization_id,t.factory_id,t.training_run_id)=
              (a.organization_id,a.factory_id,b.training_run_id)
    ), model AS (
        SELECT m.model_version_id,m.contract_sha256,m.implementation_sha256,
               m.preparation_semantic_sha256,m.model_artifact_id
        FROM ml.model_versions m
        WHERE (m.organization_id,m.factory_id,m.model_version_id)=
              (a.organization_id,a.factory_id,b.model_version_id)
    ), prediction AS (
        SELECT p.prediction_id,p.canonical_payload_artifact_id,p.payload_sha256
        FROM ml.prediction_executions p
        WHERE (p.organization_id,p.factory_id,p.prediction_id)=
              (a.organization_id,a.factory_id,b.prediction_id)
    ), price AS (
        SELECT p.price_id,p.material_code,p.price_kind,p.currency_code,p.unit_price::text,
               p.unit_code,p.effective_range::text,p.policy_version,p.content_sha256
        FROM analytics.approved_material_prices p
        WHERE (p.organization_id,p.factory_id,p.price_id)=(a.organization_id,a.factory_id,b.price_id)
    ), tariff AS (
        SELECT t.tariff_id,t.billing_scope,t.tariff_mode,t.currency_code,t.rate_per_kwh::text,
               t.demand_charge::text,t.effective_range::text,t.tariff_schedule_jsonb,t.content_sha256
        FROM analytics.approved_energy_tariffs t
        WHERE (t.organization_id,t.factory_id,t.tariff_id)=(a.organization_id,a.factory_id,b.tariff_id)
    ), opt_request AS (
        SELECT o.* FROM optimization.optimization_requests o
        WHERE (o.organization_id,o.factory_id,o.opt_request_id)=(a.organization_id,a.factory_id,b.opt_request_id)
    ), scenario AS (
        SELECT s.* FROM optimization.optimization_scenarios s
        WHERE (s.organization_id,s.factory_id,s.scenario_id)=(a.organization_id,a.factory_id,b.scenario_id)
    ), solver_policy AS (
        SELECT p.* FROM scenario s JOIN optimization.solver_policies p
          ON (p.organization_id,p.solver_policy_id)=(s.organization_id,s.solver_policy_id)
    ), workflow AS (
        SELECT w.* FROM integration.integrated_workflows w
        WHERE (w.organization_id,w.factory_id,w.workflow_id)=(a.organization_id,a.factory_id,b.workflow_id)
    ), expected_artifacts(role,artifact_id,expected_digest) AS (
        SELECT 'raw_dataset',d.artifact_id,d.canonical_content_sha256 FROM dataset d UNION ALL
        SELECT 'source_dataset',p.artifact_id,p.canonical_content_sha256 FROM source_dataset p UNION ALL
        SELECT 'engineered_dataset',d.artifact_id,d.canonical_content_sha256 FROM engineered d UNION ALL
        SELECT 'split_manifest',t.split_manifest_artifact_id,NULL::text FROM training t UNION ALL
        SELECT 'readiness_evidence',v.evidence_artifact_id,NULL::text FROM readiness v UNION ALL
        SELECT 'model',m.model_artifact_id,NULL::text FROM model m UNION ALL
        SELECT 'prediction',p.canonical_payload_artifact_id,p.payload_sha256 FROM prediction p UNION ALL
        SELECT 'optimization_request',o.canonical_request_artifact_id,o.request_payload_sha256 FROM opt_request o UNION ALL
        SELECT 'optimization_scenario',s.canonical_problem_artifact_id,NULL::text FROM scenario s
    ), artifacts AS (
        SELECT e.role,x.artifact_id,x.content_sha256,x.byte_size,x.media_type,
               x.storage_bucket,x.storage_key,x.storage_generation
        FROM expected_artifacts e JOIN industrial.artifact_blobs x
          ON (x.organization_id,x.factory_id,x.artifact_id)=(a.organization_id,a.factory_id,e.artifact_id)
        WHERE x.artifact_scope='factory' AND x.lifecycle_state='admitted'
          AND x.scan_status='clean' AND x.scanner_attestation_sha256 IS NOT NULL
          AND (e.expected_digest IS NULL OR x.content_sha256=e.expected_digest)
    )
    SELECT pg_catalog.jsonb_build_object(
        'binding',pg_catalog.to_jsonb(b),'payload',j.payload_jsonb,
        'lease_expires_at',j.lease_expires_at,'deadline_at',j.deadline_at,
        'dataset',(SELECT pg_catalog.to_jsonb(d) FROM dataset d),
        'source_dataset',(SELECT pg_catalog.to_jsonb(p) FROM source_dataset p),
        'engineered',(SELECT pg_catalog.to_jsonb(d) FROM engineered d),
        'mapping',(SELECT pg_catalog.to_jsonb(m) FROM mapping m),
        'readiness',(SELECT pg_catalog.to_jsonb(v) FROM readiness v),
        'training',(SELECT pg_catalog.to_jsonb(t) FROM training t),
        'model',(SELECT pg_catalog.to_jsonb(m) FROM model m),
        'prediction',(SELECT pg_catalog.to_jsonb(p) FROM prediction p),
        'price',(SELECT pg_catalog.to_jsonb(p) FROM price p),
        'tariff',(SELECT pg_catalog.to_jsonb(t) FROM tariff t),
        'optimization_request',(SELECT pg_catalog.to_jsonb(o) FROM opt_request o),
        'scenario',(SELECT pg_catalog.to_jsonb(s) FROM scenario s),
        'solver_policy',(SELECT pg_catalog.to_jsonb(p) FROM solver_policy p),
        'workflow',(SELECT pg_catalog.to_jsonb(w) FROM workflow w),
        'artifacts',COALESCE((SELECT pg_catalog.jsonb_agg(
            pg_catalog.to_jsonb(x) ORDER BY x.role) FROM artifacts x),'[]'::jsonb))
          INTO inputs
    WHERE (SELECT count(*) FROM artifacts)=(SELECT count(*) FROM expected_artifacts)
      AND (b.dataset_revision_id IS NULL OR EXISTS (SELECT 1 FROM dataset))
      AND (b.engineered_revision_id IS NULL OR EXISTS (SELECT 1 FROM engineered))
      AND (b.training_run_id IS NULL OR EXISTS (SELECT 1 FROM training))
      AND (b.model_version_id IS NULL OR EXISTS (SELECT 1 FROM model))
      AND (b.prediction_id IS NULL OR EXISTS (SELECT 1 FROM prediction))
      AND (b.price_id IS NULL OR EXISTS (SELECT 1 FROM price))
      AND (b.tariff_id IS NULL OR EXISTS (SELECT 1 FROM tariff))
      AND (b.opt_request_id IS NULL OR EXISTS (SELECT 1 FROM opt_request))
      AND (b.scenario_id IS NULL OR EXISTS (SELECT 1 FROM solver_policy))
      AND (b.workflow_id IS NULL OR EXISTS (SELECT 1 FROM workflow))
      AND (NOT (j.payload_jsonb ? 'mapping_approval_id') OR EXISTS (SELECT 1 FROM mapping))
      AND (NOT (j.payload_jsonb ? 'validation_id') OR EXISTS (SELECT 1 FROM readiness));
    IF NOT FOUND THEN
        RAISE EXCEPTION 'An exact scientific input is unavailable' USING ERRCODE='55000';
    END IF;
    RETURN inputs;
END $$;
REVOKE ALL ON FUNCTION operations.get_scientific_worker_inputs(bigint,bigint,text,text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION operations.get_scientific_worker_inputs(bigint,bigint,text,text) TO taqamind_worker;
