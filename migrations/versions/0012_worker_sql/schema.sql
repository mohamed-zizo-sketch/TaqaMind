SET LOCAL ROLE taqamind_owner;
GRANT CREATE ON SCHEMA operations TO taqamind_job_broker;
GRANT CREATE ON SCHEMA industrial TO taqamind_artifact_broker;

CREATE TABLE operations.scientific_worker_attempts (
    organization_id uuid NOT NULL,
    factory_id uuid NOT NULL,
    job_id bigint NOT NULL,
    fencing_token bigint NOT NULL CHECK (fencing_token > 0),
    worker_principal text NOT NULL,
    worker_id text NOT NULL,
    credential_sha256 bytea NOT NULL CHECK (octet_length(credential_sha256) = 32),
    execution_xid xid8,
    publication_xid xid8,
    CONSTRAINT pk_scientific_worker_attempts PRIMARY KEY (job_id, fencing_token),
    CONSTRAINT uq_worker_attempt_scope UNIQUE (organization_id, factory_id, job_id, fencing_token),
    CONSTRAINT fk_worker_attempt_job FOREIGN KEY (organization_id, job_id, factory_id)
      REFERENCES operations.durable_jobs (organization_id, job_id, factory_id)
);

CREATE TABLE industrial.scientific_worker_artifacts (
    organization_id uuid NOT NULL,
    factory_id uuid NOT NULL,
    job_id bigint NOT NULL,
    fencing_token bigint NOT NULL,
    output_kind text NOT NULL,
    artifact_id uuid NOT NULL,
    CONSTRAINT pk_scientific_worker_artifacts PRIMARY KEY (job_id, fencing_token, output_kind),
    CONSTRAINT uq_worker_artifact_blob UNIQUE (artifact_id),
    CONSTRAINT fk_worker_artifact_attempt FOREIGN KEY (
        organization_id, factory_id, job_id, fencing_token
    ) REFERENCES operations.scientific_worker_attempts (
        organization_id, factory_id, job_id, fencing_token
    ),
    CONSTRAINT fk_worker_artifact_blob FOREIGN KEY (organization_id, artifact_id)
      REFERENCES industrial.artifact_blobs (organization_id, artifact_id)
);

ALTER TABLE operations.scientific_worker_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE operations.scientific_worker_attempts FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON operations.scientific_worker_attempts TO taqamind_job_broker;
GRANT UPDATE (execution_xid, publication_xid) ON operations.scientific_worker_attempts TO taqamind_job_broker;
CREATE POLICY worker_broker_custody ON operations.scientific_worker_attempts TO taqamind_job_broker
    USING (true) WITH CHECK (true);

ALTER TABLE industrial.scientific_worker_artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE industrial.scientific_worker_artifacts FORCE ROW LEVEL SECURITY;
GRANT SELECT, INSERT ON industrial.scientific_worker_artifacts TO taqamind_artifact_broker;
CREATE POLICY worker_broker_custody ON industrial.scientific_worker_artifacts TO taqamind_artifact_broker
    USING (true) WITH CHECK (true);

-- Independent attempt destinations avoid a cross-factory digest collision signal.
-- Legacy admission still uses the original tenant-wide uniqueness rule.
DROP INDEX industrial.uq_artifact_blobs_active_content;
CREATE UNIQUE INDEX uq_artifact_blobs_active_content ON industrial.artifact_blobs
    (organization_id, content_sha256, media_type)
    WHERE lifecycle_state <> 'deleted' AND storage_bucket <> 'taqamind-worker-private';

GRANT SELECT ON industrial.mapping_and_unit_approvals, industrial.validation_and_readiness_records,
    ml.preprocessing_and_split_records TO taqamind_job_broker;
CREATE POLICY scientific_worker_inputs ON industrial.mapping_and_unit_approvals
    FOR SELECT TO taqamind_job_broker USING (true);
CREATE POLICY scientific_worker_inputs ON industrial.validation_and_readiness_records
    FOR SELECT TO taqamind_job_broker USING (true);
CREATE POLICY scientific_worker_inputs ON ml.preprocessing_and_split_records
    FOR SELECT TO taqamind_job_broker USING (true);

GRANT SELECT ON optimization.solver_policies TO taqamind_job_broker;
CREATE POLICY scientific_worker_inputs ON optimization.solver_policies
    FOR SELECT TO taqamind_job_broker USING (true);
ALTER TABLE operations.durable_jobs ADD CONSTRAINT ck_worker_authority_job_kind CHECK (
    payload_jsonb->>'worker_authority' IS DISTINCT FROM 'lease_scoped_v1'
    OR job_type IN ('ml_train','ml_predict','batch_predict','financial_valuation',
                    'or_solve','integrated_cei','dataset_validation')
);
