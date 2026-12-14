SET LOCAL ROLE taqamind_owner;
-- Block new attempts while verifying that the protected execution ledger is empty.
LOCK TABLE operations.scientific_worker_attempts IN ACCESS EXCLUSIVE MODE;
SET LOCAL ROLE taqamind_job_broker;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM operations.scientific_worker_attempts) THEN
        RAISE EXCEPTION 'Downgrade would discard scientific worker authority history'
            USING ERRCODE='55000';
    END IF;
END $$;

SET LOCAL ROLE taqamind_owner;
GRANT CREATE ON SCHEMA operations TO taqamind_job_broker;
GRANT CREATE ON SCHEMA industrial TO taqamind_artifact_broker;
DROP TRIGGER scientific_worker_job_write ON operations.durable_jobs;
DROP TRIGGER scientific_worker_publication ON operations.job_finalizations;
DROP TRIGGER scientific_worker_output ON ml.model_versions;
DROP TRIGGER scientific_worker_output ON ml.prediction_executions;
DROP TRIGGER scientific_worker_output ON analytics.indicative_financial_outcomes;
DROP TRIGGER scientific_worker_output ON optimization.optimization_results_and_attestations;
DROP TRIGGER scientific_worker_output ON integration.integrated_decision_evidence;
DROP TRIGGER scientific_worker_output ON industrial.validation_and_readiness_records;

SET LOCAL ROLE taqamind_artifact_broker;
DROP FUNCTION industrial.stage_scientific_worker_artifact(bigint,bigint,text,text,text,text,bigint,text);
DROP FUNCTION industrial.mark_abandoned_scientific_artifacts(integer);
DROP FUNCTION industrial._scope_scientific_output();
DROP FUNCTION industrial.finalize_artifact_admission(uuid,bigint,text,bigint,text,text,text,text);
ALTER FUNCTION industrial._wp04_finalize_artifact_admission(uuid,bigint,text,bigint,text,text,text,text) RENAME TO finalize_artifact_admission;
GRANT EXECUTE ON FUNCTION industrial.finalize_artifact_admission(uuid,bigint,text,bigint,text,text,text,text) TO taqamind_scanner;

SET LOCAL ROLE taqamind_job_broker;
DROP FUNCTION operations.claim_scientific_worker_job(integer);
DROP FUNCTION operations.get_scientific_worker_inputs(bigint,bigint,text,text);
DROP FUNCTION operations.get_committed_scientific_results(uuid,uuid,bigint);
DROP FUNCTION operations.begin_scoped_scientific_publication(bigint,bigint,text,text,jsonb);
DROP FUNCTION operations.reconcile_scoped_scientific_publication(bigint,bigint,text,text,text);
DROP FUNCTION operations.renew_scientific_worker_job(bigint,bigint,text,text,integer);
DROP FUNCTION operations.fail_scientific_worker_job(bigint,bigint,text,text,boolean,text);
DROP FUNCTION operations._scope_worker_job_write();
DROP FUNCTION operations._scope_worker_publication();
DROP FUNCTION operations.claim_next_durable_job(text,integer);
ALTER FUNCTION operations._wp04_claim_next_durable_job(text,integer) RENAME TO claim_next_durable_job;
GRANT EXECUTE ON FUNCTION operations.claim_next_durable_job(text,integer) TO taqamind_worker;
DROP FUNCTION operations.get_job_request_binding(bigint,bigint,text);
ALTER FUNCTION operations._wp04_get_job_request_binding(bigint,bigint,text) RENAME TO get_job_request_binding;
GRANT EXECUTE ON FUNCTION operations.get_job_request_binding(bigint,bigint,text) TO taqamind_worker;
DROP FUNCTION operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb);
ALTER FUNCTION operations._wp04_begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb) RENAME TO begin_scientific_publication_v2;
GRANT EXECUTE ON FUNCTION operations.begin_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,jsonb) TO taqamind_worker;
DROP FUNCTION operations.reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text);
ALTER FUNCTION operations._wp04_reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text) RENAME TO reconcile_scientific_publication_v2;
GRANT EXECUTE ON FUNCTION operations.reconcile_scientific_publication_v2(uuid,uuid,bigint,bigint,text,text,text) TO taqamind_worker;
DROP FUNCTION operations.fail_durable_job(bigint,bigint,text,boolean,text,text);
ALTER FUNCTION operations._wp04_fail_durable_job(bigint,bigint,text,boolean,text,text)
    RENAME TO fail_durable_job;
GRANT EXECUTE ON FUNCTION operations.fail_durable_job(bigint,bigint,text,boolean,text,text)
    TO taqamind_worker;
DROP FUNCTION operations.heartbeat_durable_job(bigint,bigint,text,integer);
ALTER FUNCTION operations._wp04_heartbeat_durable_job(bigint,bigint,text,integer)
    RENAME TO heartbeat_durable_job;
GRANT EXECUTE ON FUNCTION operations.heartbeat_durable_job(bigint,bigint,text,integer)
    TO taqamind_worker;
DROP FUNCTION operations._claim_durable_job(text,integer,boolean);
DROP FUNCTION operations._verify_scientific_attempt(bigint,bigint,text,text);
DROP FUNCTION operations._lock_scientific_attempt(bigint,bigint);
DROP FUNCTION operations._scientific_output_allowed(bigint,text);
DROP FUNCTION operations._scientific_attempt_is_managed(bigint,bigint);

SET LOCAL ROLE taqamind_owner;
DROP TABLE industrial.scientific_worker_artifacts;
DROP TABLE operations.scientific_worker_attempts;
DROP INDEX industrial.uq_artifact_blobs_active_content;
CREATE UNIQUE INDEX uq_artifact_blobs_active_content ON industrial.artifact_blobs
    (organization_id, content_sha256, media_type) WHERE lifecycle_state <> 'deleted';
DROP POLICY scientific_worker_inputs ON industrial.mapping_and_unit_approvals;
DROP POLICY scientific_worker_inputs ON industrial.validation_and_readiness_records;
DROP POLICY scientific_worker_inputs ON ml.preprocessing_and_split_records;
REVOKE SELECT ON industrial.mapping_and_unit_approvals,industrial.validation_and_readiness_records,
    ml.preprocessing_and_split_records FROM taqamind_job_broker;

DROP POLICY scientific_worker_inputs ON optimization.solver_policies;
REVOKE SELECT ON optimization.solver_policies FROM taqamind_job_broker;
ALTER TABLE operations.durable_jobs DROP CONSTRAINT ck_worker_authority_job_kind;


REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker;
REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker;
