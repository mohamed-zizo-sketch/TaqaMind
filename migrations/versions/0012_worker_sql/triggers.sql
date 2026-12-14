SET LOCAL ROLE taqamind_owner;
CREATE TRIGGER scientific_worker_job_write BEFORE UPDATE ON operations.durable_jobs
    FOR EACH ROW EXECUTE FUNCTION operations._scope_worker_job_write();
CREATE TRIGGER scientific_worker_publication BEFORE INSERT ON operations.job_finalizations
    FOR EACH ROW EXECUTE FUNCTION operations._scope_worker_publication();

CREATE TRIGGER scientific_worker_output BEFORE INSERT ON ml.model_versions
    FOR EACH ROW EXECUTE FUNCTION industrial._scope_scientific_output('model_artifact_id','model_version');
CREATE TRIGGER scientific_worker_output BEFORE INSERT ON ml.prediction_executions
    FOR EACH ROW EXECUTE FUNCTION industrial._scope_scientific_output('canonical_payload_artifact_id','prediction_execution');
CREATE TRIGGER scientific_worker_output BEFORE INSERT ON analytics.indicative_financial_outcomes
    FOR EACH ROW EXECUTE FUNCTION industrial._scope_scientific_output('canonical_evidence_artifact_id','indicative_financial_outcome');
CREATE TRIGGER scientific_worker_output BEFORE INSERT ON optimization.optimization_results_and_attestations
    FOR EACH ROW EXECUTE FUNCTION industrial._scope_scientific_output('canonical_attestation_artifact_id','optimization_result');
CREATE TRIGGER scientific_worker_output BEFORE INSERT ON integration.integrated_decision_evidence
    FOR EACH ROW EXECUTE FUNCTION industrial._scope_scientific_output('canonical_evidence_artifact_id','integrated_decision_evidence');
CREATE TRIGGER scientific_worker_output BEFORE INSERT ON industrial.validation_and_readiness_records
    FOR EACH ROW EXECUTE FUNCTION industrial._scope_scientific_output('evidence_artifact_id','dataset_validation_readiness');
REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker;
REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker;
