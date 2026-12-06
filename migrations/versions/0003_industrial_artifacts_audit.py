"""Create industrial datasets, private artifact lifecycle, and hash-chained audit tables."""

from alembic import op

revision = "0003_industrial_artifacts_audit"
down_revision = "0002_identity_tenancy_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # =========================================================================
    # 1. SCHEMA 2: industrial (9 tables)
    # =========================================================================
    op.execute(
        """
        CREATE TABLE industrial.artifact_blobs (
            artifact_id UUID CONSTRAINT pk_artifact_blobs PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT fk_artifact_blobs_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            factory_id UUID NULL,
            artifact_scope TEXT NOT NULL DEFAULT 'factory',
            content_sha256 TEXT NOT NULL,
            byte_size BIGINT NOT NULL,
            media_type TEXT NOT NULL,
            storage_bucket TEXT NOT NULL,
            storage_key TEXT NOT NULL,
            storage_generation BIGINT NOT NULL DEFAULT 1,
            kms_key_ref TEXT NOT NULL,
            classification TEXT NOT NULL,
            scan_status TEXT NOT NULL DEFAULT 'pending',
            scanner_attestation_sha256 TEXT NULL,
            scanned_at TIMESTAMPTZ NULL,
            scanned_by_role TEXT NULL,
            lifecycle_state TEXT NOT NULL DEFAULT 'pending_admission',
            deletion_fence_token BIGINT NOT NULL DEFAULT 0,
            deletion_started_at TIMESTAMPTZ NULL,
            deletion_worker_id TEXT NULL,
            legal_hold_count INTEGER NOT NULL DEFAULT 0,
            retention_until TIMESTAMPTZ NULL,
            deleted_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ab_scope_val CHECK (artifact_scope IN ('factory', 'organization')),
            CONSTRAINT ck_ab_sha CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ab_size CHECK (byte_size >= 0),
            CONSTRAINT ck_ab_gen CHECK (storage_generation >= 1),
            CONSTRAINT ck_ab_class CHECK (classification IN (
                'public_information', 'internal_operational', 'confidential_customer',
                'sensitive_industrial', 'financial_information', 'security_evidence'
            )),
            CONSTRAINT ck_ab_scan CHECK (scan_status IN ('pending', 'clean', 'quarantined')),
            CONSTRAINT ck_ab_attest_sha CHECK (
                scanner_attestation_sha256 IS NULL OR scanner_attestation_sha256 ~ '^[0-9a-f]{64}$'
            ),
            CONSTRAINT ck_ab_state CHECK (lifecycle_state IN (
                'pending_admission', 'admitted', 'deletion_eligible', 'deleting', 'deleted'
            )),
            CONSTRAINT ck_ab_fence CHECK (deletion_fence_token >= 0),
            CONSTRAINT ck_ab_hold CHECK (legal_hold_count >= 0),
            CONSTRAINT ck_ab_scope_factory CHECK (
                (artifact_scope = 'factory' AND factory_id IS NOT NULL)
                OR (artifact_scope = 'organization' AND factory_id IS NULL)
            ),
            CONSTRAINT ck_ab_deleted_ts CHECK (
                (lifecycle_state = 'deleted' AND deleted_at IS NOT NULL) OR lifecycle_state <>
                    'deleted'
            ),
            CONSTRAINT ck_ab_admitted_scan CHECK (
                (lifecycle_state = 'admitted' AND scan_status IN ('pending', 'clean',
                    'quarantined'))
                OR lifecycle_state <> 'admitted'
            ),
            CONSTRAINT ck_ab_clean_attest CHECK (
                scan_status <> 'clean'
                OR (scanner_attestation_sha256 IS NOT NULL AND scanned_at IS NOT NULL AND
                    scanned_by_role IS NOT NULL)
            ),
            CONSTRAINT uq_artifact_blobs_org_art UNIQUE (organization_id, artifact_id),
            CONSTRAINT uq_artifact_blobs_loc_gen UNIQUE (storage_bucket, storage_key,
                storage_generation),
            CONSTRAINT fk_artifact_blobs_factory FOREIGN KEY (organization_id, factory_id)
                REFERENCES identity.factories(organization_id, factory_id) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX uq_artifact_blobs_active_content
        ON industrial.artifact_blobs (organization_id, content_sha256, media_type)
        WHERE lifecycle_state <> 'deleted'
        """
    )
    op.execute(
        """
        CREATE INDEX idx_artifact_blobs_org_active_lookup
        ON industrial.artifact_blobs (organization_id, created_at DESC, artifact_id)
        INCLUDE (
            factory_id, artifact_scope, content_sha256, byte_size, media_type,
            storage_generation, scan_status, lifecycle_state, legal_hold_count
        )
        WHERE lifecycle_state <> 'deleted'
        """
    )
    op.execute(
        """
        CREATE INDEX idx_artifact_blobs_stuck_deleting
        ON industrial.artifact_blobs (deletion_started_at ASC)
        WHERE lifecycle_state = 'deleting'
        """
    )

    op.execute(
        """
        CREATE TABLE industrial.upload_records (
            upload_id UUID CONSTRAINT pk_upload_records PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            artifact_id UUID NOT NULL,
            uploaded_by_user_id UUID NOT NULL CONSTRAINT fk_upload_records_uploaded_by_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            sanitized_filename TEXT NOT NULL,
            ingestion_status TEXT NOT NULL DEFAULT 'staged',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ur_fname CHECK (char_length(sanitized_filename) BETWEEN 1 AND 255),
            CONSTRAINT ck_ur_status CHECK (ingestion_status IN ('staged', 'validated',
                'quarantined', 'archived')),
            CONSTRAINT uq_upload_records_scope UNIQUE (organization_id, factory_id, upload_id),
            CONSTRAINT fk_upload_records_process FOREIGN KEY (organization_id, factory_id,
                sector_code, process_code)
                REFERENCES identity.factory_enabled_processes(organization_id, factory_id,
                    sector_code, process_code) ON DELETE RESTRICT,
            CONSTRAINT fk_upload_records_artifact FOREIGN KEY (organization_id, artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id) ON DELETE
                    RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_upload_records_org_factory_created
        ON industrial.upload_records (organization_id, factory_id, created_at DESC, upload_id)
        INCLUDE (sector_code, process_code, artifact_id, ingestion_status)
        """
    )
    op.execute(
        "CREATE INDEX idx_upload_records_artifact ON industrial.upload_records (organization_id, "
        "artifact_id)"
    )
    op.execute(
        "CREATE INDEX idx_upload_records_user ON industrial.upload_records (uploaded_by_user_id)"
    )

    op.execute(
        """
        CREATE TABLE industrial.datasets (
            dataset_id UUID CONSTRAINT pk_datasets PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            purpose TEXT NOT NULL,
            display_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ds_purpose CHECK (purpose IN ('training', 'evaluation', 'prediction',
                'monitoring')),
            CONSTRAINT ck_ds_display CHECK (char_length(btrim(display_name)) > 0),
            CONSTRAINT ck_ds_status CHECK (status IN ('active', 'archived')),
            CONSTRAINT uq_datasets_scope UNIQUE (organization_id, factory_id, dataset_id),
            CONSTRAINT uq_datasets_task_scope UNIQUE (organization_id, factory_id, sector_code,
                process_code, task_id, dataset_id),
            CONSTRAINT fk_datasets_process FOREIGN KEY (organization_id, factory_id, sector_code,
                process_code)
                REFERENCES identity.factory_enabled_processes(organization_id, factory_id,
                    sector_code, process_code) ON DELETE RESTRICT,
            CONSTRAINT fk_datasets_task FOREIGN KEY (sector_code, process_code, task_id)
                REFERENCES identity.scientific_catalog_tasks(sector_code, process_code, task_id) ON
                    DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_datasets_org_factory_task
        ON industrial.datasets (organization_id, factory_id, task_id, created_at DESC, dataset_id)
        INCLUDE (sector_code, process_code, purpose, display_name, status)
        """
    )

    op.execute(
        """
        CREATE TABLE industrial.dataset_revisions (
            revision_id UUID CONSTRAINT pk_dataset_revisions PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            dataset_id UUID NOT NULL,
            revision_number INTEGER NOT NULL,
            parent_revision_id UUID NULL,
            upload_id UUID NOT NULL,
            artifact_id UUID NOT NULL,
            row_count INTEGER NOT NULL,
            canonical_content_sha256 TEXT NOT NULL,
            contract_sha256 TEXT NOT NULL,
            schema_fingerprint_sha256 TEXT NOT NULL,
            feature_identities_jsonb JSONB NOT NULL DEFAULT '[]'::jsonb,
            is_synthetic_reference BOOLEAN NOT NULL DEFAULT false,
            status TEXT NOT NULL DEFAULT 'registered',
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_drev_num CHECK (revision_number > 0),
            CONSTRAINT ck_drev_not_self CHECK (parent_revision_id IS NULL OR parent_revision_id <>
                revision_id),
            CONSTRAINT ck_drev_rows CHECK (row_count >= 0),
            CONSTRAINT ck_drev_sha CHECK (canonical_content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_drev_csha CHECK (contract_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_drev_ssha CHECK (schema_fingerprint_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_drev_status CHECK (status IN ('registered', 'ready', 'rejected',
                'superseded')),
            CONSTRAINT uq_drev_org_ds_num UNIQUE (organization_id, dataset_id, revision_number),
            CONSTRAINT uq_drev_org_fac_rev UNIQUE (organization_id, factory_id, revision_id),
            CONSTRAINT uq_drev_full_scope UNIQUE (organization_id, factory_id, dataset_id,
                revision_id),
            CONSTRAINT fk_drev_dataset FOREIGN KEY (organization_id, factory_id, dataset_id)
                REFERENCES industrial.datasets(organization_id, factory_id, dataset_id) ON DELETE
                    RESTRICT,
            CONSTRAINT fk_drev_parent_revision FOREIGN KEY (organization_id, factory_id, dataset_id,
                parent_revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, dataset_id,
                    revision_id) ON DELETE RESTRICT,
            CONSTRAINT fk_drev_upload FOREIGN KEY (organization_id, factory_id, upload_id)
                REFERENCES industrial.upload_records(organization_id, factory_id, upload_id) ON
                    DELETE RESTRICT,
            CONSTRAINT fk_drev_artifact FOREIGN KEY (organization_id, artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id) ON DELETE
                    RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_dataset_revisions_org_dataset_rev
        ON industrial.dataset_revisions (organization_id, dataset_id, revision_number DESC,
            revision_id)
        INCLUDE (
            factory_id, parent_revision_id, row_count, status, is_synthetic_reference,
            canonical_content_sha256, schema_fingerprint_sha256, created_at
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_dataset_revisions_artifact ON industrial.dataset_revisions "
        "(organization_id, artifact_id)"
    )
    op.execute(
        "CREATE INDEX idx_dataset_revisions_upload ON industrial.dataset_revisions "
        "(organization_id, factory_id, upload_id)"
    )
    op.execute(
        "CREATE INDEX idx_dataset_revisions_parent "
        "ON industrial.dataset_revisions (organization_id, factory_id, dataset_id, "
        "parent_revision_id)"
    )

    op.execute(
        """
        CREATE TABLE industrial.dataset_revision_status_events (
            revision_status_event_id BIGINT GENERATED ALWAYS AS IDENTITY
                CONSTRAINT pk_dataset_revision_status_events PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            status TEXT NOT NULL,
            changed_by_user_id UUID NOT NULL
                CONSTRAINT fk_dataset_revision_status_events_changed_by_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            reason TEXT NOT NULL,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_drse_status CHECK (status IN ('registered', 'ready', 'rejected',
                'superseded')),
            CONSTRAINT ck_drse_reason CHECK (char_length(btrim(reason)) > 0),
            CONSTRAINT fk_drev_status_events_rev FOREIGN KEY (organization_id, factory_id,
                revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id) ON
                    DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_dataset_rev_status_events_rev "
        "ON industrial.dataset_revision_status_events (organization_id, revision_id, occurred_at "
        "DESC)"
    )
    op.execute(
        "CREATE INDEX idx_dataset_rev_status_events_actor "
        "ON industrial.dataset_revision_status_events (changed_by_user_id)"
    )

    op.execute(
        """
        CREATE TABLE industrial.mapping_and_unit_approvals (
            approval_id UUID CONSTRAINT pk_mapping_and_unit_approvals PRIMARY KEY DEFAULT
                gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            mapping_spec_jsonb JSONB NOT NULL,
            unit_conversions_jsonb JSONB NOT NULL,
            spec_sha256 TEXT NOT NULL,
            approval_status TEXT NOT NULL DEFAULT 'approved',
            approved_by_user_id UUID NOT NULL
                CONSTRAINT fk_mapping_and_unit_approvals_approved_by_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            approved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_mua_sha CHECK (spec_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_mua_status CHECK (approval_status IN ('pending', 'approved', 'rejected')),
            CONSTRAINT uq_map_app_org_rev_sha UNIQUE (organization_id, revision_id, spec_sha256),
            CONSTRAINT fk_map_app_rev FOREIGN KEY (organization_id, factory_id, revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id) ON
                    DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_mapping_approvals_rev "
        "ON industrial.mapping_and_unit_approvals (organization_id, factory_id, revision_id, "
        "approved_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_mapping_approvals_actor ON industrial.mapping_and_unit_approvals "
        "(approved_by_user_id)"
    )

    op.execute(
        """
        CREATE TABLE industrial.validation_and_readiness_records (
            validation_id UUID CONSTRAINT pk_validation_and_readiness_records PRIMARY KEY DEFAULT
                gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            readiness_status TEXT NOT NULL,
            blocking_issue_count INTEGER NOT NULL,
            warning_count INTEGER NOT NULL,
            profile_summary_jsonb JSONB NOT NULL,
            evidence_artifact_id UUID NOT NULL,
            validated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_vrr_status CHECK (readiness_status IN ('ready', 'ready_with_warnings',
                'blocked')),
            CONSTRAINT ck_vrr_block CHECK (blocking_issue_count >= 0),
            CONSTRAINT ck_vrr_warn CHECK (warning_count >= 0),
            CONSTRAINT fk_val_ready_rev FOREIGN KEY (organization_id, factory_id, revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id) ON
                    DELETE RESTRICT,
            CONSTRAINT fk_val_ready_artifact FOREIGN KEY (organization_id, evidence_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id) ON DELETE
                    RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_validation_readiness_org_rev_time
        ON industrial.validation_and_readiness_records (organization_id, factory_id, revision_id,
            validated_at DESC)
        INCLUDE (readiness_status, blocking_issue_count, warning_count, evidence_artifact_id)
        """
    )
    op.execute(
        "CREATE INDEX idx_validation_readiness_artifact "
        "ON industrial.validation_and_readiness_records (organization_id, evidence_artifact_id)"
    )

    op.execute(
        """
        CREATE TABLE industrial.record_lineage_events (
            lineage_id BIGINT GENERATED ALWAYS AS IDENTITY CONSTRAINT pk_record_lineage_events
                PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            revision_id UUID NOT NULL,
            parent_revision_id UUID NULL,
            record_canonical_id TEXT NOT NULL,
            observation_id TEXT NOT NULL,
            row_position INTEGER NOT NULL,
            record_sha256 TEXT NOT NULL,
            trust_status TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_rle_row CHECK (row_position >= 0),
            CONSTRAINT ck_rle_sha CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_rle_trust CHECK (trust_status IN ('verified', 'quarantined',
                'synthetic_reference')),
            CONSTRAINT uq_rec_lineage_row UNIQUE (organization_id, revision_id, row_position),
            CONSTRAINT fk_rec_lineage_rev FOREIGN KEY (organization_id, factory_id, revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id) ON
                    DELETE RESTRICT,
            CONSTRAINT fk_rec_lineage_parent_rev FOREIGN KEY (organization_id, factory_id,
                parent_revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id) ON
                    DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_record_lineage_org_rev_obs
        ON industrial.record_lineage_events (organization_id, revision_id, observation_id)
        INCLUDE (lineage_id, row_position, record_sha256, trust_status)
        """
    )
    op.execute(
        "CREATE INDEX idx_record_lineage_parent "
        "ON industrial.record_lineage_events (organization_id, factory_id, parent_revision_id)"
    )

    op.execute(
        """
        CREATE TABLE industrial.observed_measurements (
            measurement_id BIGINT GENERATED ALWAYS AS IDENTITY CONSTRAINT pk_observed_measurements
                PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            revision_id UUID NOT NULL,
            event_id TEXT NOT NULL,
            observation_id TEXT NOT NULL,
            metric_code TEXT NOT NULL,
            measured_value NUMERIC(20, 6) NOT NULL,
            unit_code TEXT NOT NULL,
            receipt_sha256 TEXT NOT NULL,
            is_synthetic_reference BOOLEAN NOT NULL DEFAULT false,
            measured_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_om_finite CHECK (
                measured_value > '-Infinity'::numeric AND measured_value < 'Infinity'::numeric
            ),
            CONSTRAINT ck_om_sha CHECK (receipt_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_obs_meas_scope UNIQUE (organization_id, factory_id, measurement_id),
            CONSTRAINT uq_obs_meas_event UNIQUE (organization_id, factory_id, event_id,
                observation_id, metric_code),
            CONSTRAINT fk_obs_meas_process FOREIGN KEY (organization_id, factory_id, sector_code,
                process_code)
                REFERENCES identity.factory_enabled_processes(organization_id, factory_id,
                    sector_code, process_code) ON DELETE RESTRICT,
            CONSTRAINT fk_obs_meas_rev FOREIGN KEY (organization_id, factory_id, revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id) ON
                    DELETE RESTRICT
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_observed_measurements_tenant_factory_metric_time
        ON industrial.observed_measurements (organization_id, factory_id, metric_code, measured_at
            DESC)
        INCLUDE (measurement_id, measured_value, unit_code, observation_id, is_synthetic_reference)
        """
    )

    # =========================================================================
    # 2. SCHEMA 8: audit (4 parent tables + 4 monthly partitions)
    # =========================================================================
    op.execute(
        """
        CREATE TABLE audit.audit_chain_heads (
            chain_scope TEXT CONSTRAINT pk_audit_chain_heads PRIMARY KEY,
            last_seq BIGINT NOT NULL DEFAULT 0,
            last_occurred_at TIMESTAMPTZ NULL,
            last_event_sha256 TEXT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ach_seq CHECK (last_seq >= 0),
            CONSTRAINT ck_ach_sha CHECK (last_event_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )

    op.execute(
        """
        CREATE TABLE audit.security_audit_events (
            audit_event_id BIGINT GENERATED ALWAYS AS IDENTITY,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            chain_scope TEXT NOT NULL,
            chain_seq BIGINT NOT NULL,
            canonical_encoding_version SMALLINT NOT NULL DEFAULT 1,
            organization_id UUID NULL,
            actor_user_id UUID NULL,
            actor_role TEXT NOT NULL,
            event_category TEXT NOT NULL,
            action_code TEXT NOT NULL,
            target_schema TEXT NULL,
            target_table TEXT NULL,
            target_id TEXT NULL,
            outcome TEXT NOT NULL,
            request_id UUID NULL,
            ip_hash BYTEA NULL,
            metadata_redacted_jsonb JSONB NOT NULL DEFAULT '{}'::jsonb,
            prev_chain_sha256 TEXT NOT NULL,
            event_sha256 TEXT NOT NULL,
            CONSTRAINT pk_security_audit_events PRIMARY KEY (occurred_at, audit_event_id),
            CONSTRAINT uq_sec_audit_chain_seq UNIQUE (occurred_at, chain_scope, chain_seq),
            CONSTRAINT ck_sae_seq CHECK (chain_seq > 0),
            CONSTRAINT ck_sae_ver CHECK (canonical_encoding_version > 0),
            CONSTRAINT ck_sae_cat CHECK (event_category IN (
                'auth', 'authz', 'tenant_lifecycle', 'data_access',
                'model_registry', 'or_approval', 'admin_ddl', 'security_alert'
            )),
            CONSTRAINT ck_sae_outcome CHECK (outcome IN ('allow', 'deny', 'error')),
            CONSTRAINT ck_sae_ip CHECK (ip_hash IS NULL OR octet_length(ip_hash) = 32),
            CONSTRAINT ck_sae_prev_sha CHECK (prev_chain_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_sae_ev_sha CHECK (event_sha256 ~ '^[0-9a-f]{64}$')
        ) PARTITION BY RANGE (occurred_at)
        """
    )
    op.execute(
        "CREATE TABLE audit.security_audit_events_2026_11 "
        "PARTITION OF audit.security_audit_events FOR VALUES FROM ('2026-11-01 00:00:00+00') TO "
        "('2026-12-01 00:00:00+00')"
    )
    op.execute(
        "CREATE TABLE audit.security_audit_events_2026_12 "
        "PARTITION OF audit.security_audit_events FOR VALUES FROM ('2026-12-01 00:00:00+00') TO "
        "('2027-01-01 00:00:00+00')"
    )
    op.execute(
        "CREATE TABLE audit.security_audit_events_2027_01 "
        "PARTITION OF audit.security_audit_events FOR VALUES FROM ('2027-01-01 00:00:00+00') TO "
        "('2027-02-01 00:00:00+00')"
    )
    op.execute(
        "CREATE TABLE audit.security_audit_events_default "
        "PARTITION OF audit.security_audit_events DEFAULT"
    )
    op.execute(
        """
        CREATE INDEX idx_audit_events_org_keyset
        ON audit.security_audit_events (organization_id, occurred_at DESC, audit_event_id DESC)
        INCLUDE (actor_user_id, actor_role, event_category, action_code, outcome, chain_scope,
            chain_seq)
        """
    )
    op.execute(
        "CREATE INDEX idx_audit_events_chain_seq "
        "ON audit.security_audit_events (chain_scope, chain_seq ASC, occurred_at ASC)"
    )
    op.execute(
        "CREATE INDEX idx_audit_events_metadata_gin "
        "ON audit.security_audit_events USING gin (metadata_redacted_jsonb jsonb_path_ops)"
    )

    op.execute(
        """
        CREATE TABLE audit.audit_export_checkpoints (
            checkpoint_id BIGINT GENERATED ALWAYS AS IDENTITY CONSTRAINT pk_audit_export_checkpoints
                PRIMARY KEY,
            partition_name TEXT NOT NULL,
            chain_scope TEXT NOT NULL,
            from_seq BIGINT NOT NULL,
            to_seq BIGINT NOT NULL,
            from_occurred_at TIMESTAMPTZ NOT NULL,
            to_occurred_at TIMESTAMPTZ NOT NULL,
            event_count BIGINT NOT NULL,
            chain_tip_sha256 TEXT NOT NULL,
            external_worm_uri TEXT NOT NULL,
            exported_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            verified_at TIMESTAMPTZ NULL,
            CONSTRAINT ck_aec_from CHECK (from_seq > 0),
            CONSTRAINT ck_aec_to CHECK (to_seq >= from_seq),
            CONSTRAINT ck_aec_cnt CHECK (event_count > 0),
            CONSTRAINT ck_aec_sha CHECK (chain_tip_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )

    op.execute(
        """
        CREATE TABLE audit.legal_hold_records (
            legal_hold_id UUID CONSTRAINT pk_legal_hold_records PRIMARY KEY DEFAULT
                gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT
                fk_legal_hold_records_organization_id_organizations
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            scope_type TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            reason_code TEXT NOT NULL,
            placed_by_user_id UUID NOT NULL CONSTRAINT fk_legal_hold_records_placed_by_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            placed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            released_by_user_id UUID NULL CONSTRAINT fk_legal_hold_records_released_by_user_id_users
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            released_at TIMESTAMPTZ NULL,
            status TEXT NOT NULL DEFAULT 'active',
            CONSTRAINT ck_lhr_scope CHECK (scope_type IN ('organization', 'factory', 'artifact',
                'user')),
            CONSTRAINT ck_lhr_status CHECK (status IN ('active', 'released'))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX idx_legal_holds_org_active
        ON audit.legal_hold_records (organization_id, scope_type, scope_id)
        WHERE status = 'active'
        """
    )
    op.execute(
        "CREATE INDEX idx_legal_holds_placed_by ON audit.legal_hold_records (placed_by_user_id)"
    )
    op.execute(
        "CREATE INDEX idx_legal_holds_released_by ON audit.legal_hold_records (released_by_user_id)"
    )

    # =========================================================================
    # 3. Schema & Broker Privileges (Brokers 2 & 4 + Cross-Schema Helpers)
    # =========================================================================
    op.execute(
        "GRANT USAGE ON SCHEMA industrial TO taqamind_artifact_broker, taqamind_audit_broker, "
        "taqamind_api, taqamind_worker, taqamind_scanner, taqamind_maintenance"
    )
    op.execute(
        "GRANT USAGE ON SCHEMA audit TO taqamind_audit_broker, taqamind_artifact_broker, "
        "taqamind_api, taqamind_audit_writer, taqamind_audit_exporter, taqamind_monitor, "
        "taqamind_maintenance"
    )
    op.execute("GRANT USAGE ON SCHEMA identity TO taqamind_artifact_broker, taqamind_audit_broker")

    # Cross-schema helper grants for Brokers 2 & 4 (must run under identity function owner)
    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.safe_current_org_id() TO taqamind_artifact_broker, "
        "taqamind_audit_broker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.safe_current_user_id() TO taqamind_artifact_broker, "
        "taqamind_audit_broker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.is_active_org_member(UUID) TO "
        "taqamind_artifact_broker, taqamind_audit_broker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.has_org_capability(UUID, TEXT) TO "
        "taqamind_artifact_broker, taqamind_audit_broker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION identity.has_factory_capability(UUID, UUID, TEXT) TO "
        "taqamind_artifact_broker, taqamind_audit_broker"
    )
    op.execute("SET LOCAL ROLE taqamind_owner")

    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON industrial.artifact_blobs TO taqamind_artifact_broker"
    )
    op.execute(
        "GRANT SELECT ON identity.organizations, identity.factories, audit.legal_hold_records, "
        "industrial.upload_records, industrial.dataset_revisions, "
        "industrial.validation_and_readiness_records "
        "TO taqamind_artifact_broker"
    )

    op.execute(
        "GRANT SELECT, INSERT ON audit.security_audit_events, audit.audit_export_checkpoints TO "
        "taqamind_audit_broker"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON audit.audit_chain_heads, audit.legal_hold_records TO "
        "taqamind_audit_broker"
    )
    op.execute(
        "GRANT SELECT, UPDATE (legal_hold_active) ON identity.organizations TO "
        "taqamind_audit_broker"
    )
    op.execute(
        "GRANT SELECT, UPDATE (legal_hold_count) ON industrial.artifact_blobs TO "
        "taqamind_audit_broker"
    )
    op.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA audit TO taqamind_audit_broker")

    # =========================================================================
    # 4. Immutability Trigger (SECURITY INVOKER, taqamind_owner)
    # =========================================================================
    op.execute(
        """
        CREATE FUNCTION industrial.enforce_immutable_evidence() RETURNS TRIGGER
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = ''
        AS $$
        BEGIN
            RAISE EXCEPTION
                'Finalized scientific or audit evidence table %.% is immutable (% denied)',
                TG_TABLE_SCHEMA, TG_TABLE_NAME, TG_OP
                USING ERRCODE = '55000';
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION industrial.enforce_immutable_evidence() FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.enforce_immutable_evidence() TO taqamind_owner, "
        "taqamind_api, taqamind_worker"
    )

    # =========================================================================
    # 5. Broker 2 Functions — Owned by taqamind_artifact_broker
    # =========================================================================
    op.execute("GRANT USAGE, CREATE ON SCHEMA industrial TO taqamind_artifact_broker")
    op.execute("SET LOCAL ROLE taqamind_artifact_broker")

    op.execute(
        """
        CREATE FUNCTION industrial._has_active_artifact_reference(p_org_id UUID, p_artifact_id UUID)
            RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
            SELECT EXISTS (SELECT 1 FROM industrial.upload_records AS r WHERE r.organization_id =
                p_org_id AND r.artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.dataset_revisions AS r WHERE r.organization_id =
                    p_org_id AND r.artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.validation_and_readiness_records AS r WHERE
                    r.organization_id = p_org_id AND r.evidence_artifact_id = p_artifact_id);
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.guard_artifact_reference() RETURNS TRIGGER
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_json JSONB := pg_catalog.to_jsonb(NEW);
            v_org UUID := (v_json ->> 'organization_id')::uuid;
            v_row_factory UUID := NULLIF(v_json ->> 'factory_id', '')::uuid;
            v_col TEXT;
            v_aid UUID;
            v_blob RECORD;
        BEGIN
            FOREACH v_col IN ARRAY ARRAY['artifact_id', 'evidence_artifact_id'] LOOP
                IF v_json ? v_col AND NULLIF(v_json ->> v_col, '') IS NOT NULL THEN
                    v_aid := (v_json ->> v_col)::uuid;
                    SELECT organization_id, factory_id, artifact_scope, lifecycle_state, scan_status
                    INTO v_blob
                    FROM industrial.artifact_blobs
                    WHERE organization_id = v_org AND artifact_id = v_aid
                    FOR KEY SHARE;

                    IF NOT FOUND OR v_blob.lifecycle_state <> 'admitted' OR v_blob.scan_status <>
                        'clean' THEN
                        RAISE EXCEPTION
                            'Artifact % referenced via %.%.% rejected (state=%, scan=%)',
                            v_aid, TG_TABLE_SCHEMA, TG_TABLE_NAME, v_col,
                            COALESCE(v_blob.lifecycle_state, 'MISSING'),
                            COALESCE(v_blob.scan_status, 'MISSING')
                            USING ERRCODE = '55000';
                    END IF;

                    IF v_row_factory IS NOT NULL THEN
                        IF v_blob.artifact_scope <> 'factory' OR v_blob.factory_id IS DISTINCT FROM
                            v_row_factory THEN
                            RAISE EXCEPTION
                                'Artifact % (scope=%, factory=%) cannot bind to factory row %',
                                v_aid, v_blob.artifact_scope, v_blob.factory_id, v_row_factory
                                USING ERRCODE = '55000';
                        END IF;
                    ELSE
                        IF v_blob.artifact_scope <> 'organization' OR v_blob.factory_id IS NOT NULL
                            THEN
                            RAISE EXCEPTION
                                'Factory artifact % cannot bind to organization-wide row', v_aid
                                USING ERRCODE = '55000';
                        END IF;
                    END IF;
                END IF;
            END LOOP;
            RETURN NEW;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.begin_artifact_admission(
            p_factory_id UUID,
            p_content_sha256 TEXT,
            p_byte_size BIGINT,
            p_media_type TEXT,
            p_kms_key_ref TEXT,
            p_classification TEXT,
            p_artifact_scope TEXT DEFAULT 'factory'
        )
        RETURNS TABLE (
            artifact_id UUID, storage_bucket TEXT, storage_key TEXT,
            storage_generation BIGINT, lifecycle_state TEXT
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_bucket TEXT := 'taqamind-artifacts-local';
            v_key TEXT;
            v_gen BIGINT;
            v_aid UUID;
        BEGIN
            IF p_artifact_scope NOT IN ('factory', 'organization') THEN
                RAISE EXCEPTION 'Invalid artifact_scope %', p_artifact_scope USING ERRCODE =
                    '22023';
            END IF;
            IF p_artifact_scope = 'factory' THEN
                IF p_factory_id IS NULL THEN
                    RAISE EXCEPTION 'factory_id required for factory artifact scope' USING ERRCODE =
                        '22023';
                END IF;
                IF NOT identity.has_factory_capability(v_oid, p_factory_id, 'artifact:create') THEN
                    RAISE EXCEPTION 'Artifact creation capability denied for factory' USING ERRCODE
                        = '42501';
                END IF;
                v_key := pg_catalog.format('org/%s/fac/%s/sha256/%s', v_oid, p_factory_id,
                    p_content_sha256);
            ELSE
                IF p_factory_id IS NOT NULL THEN
                    RAISE EXCEPTION 'factory_id must be NULL for organization artifact scope' USING
                        ERRCODE = '22023';
                END IF;
                IF NOT (
                    identity.has_org_capability(v_oid, 'tenant:administer')
                    OR identity.has_org_capability(v_oid, 'tenant:export')
                ) THEN
                    RAISE EXCEPTION 'Organization-wide artifact admission denied' USING ERRCODE =
                        '42501';
                END IF;
                v_key := pg_catalog.format('org/%s/org-wide/sha256/%s', v_oid, p_content_sha256);
            END IF;

            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended(v_bucket || '/' || v_key, 3007)
            );
            SELECT COALESCE(MAX(ab.storage_generation), 0) + 1 INTO v_gen
            FROM industrial.artifact_blobs AS ab
            WHERE ab.storage_bucket = v_bucket AND ab.storage_key = v_key;

            INSERT INTO industrial.artifact_blobs (
                organization_id, factory_id, artifact_scope, content_sha256, byte_size, media_type,
                storage_bucket, storage_key, storage_generation, kms_key_ref, classification,
                scan_status, lifecycle_state
            ) VALUES (
                v_oid, p_factory_id, p_artifact_scope, p_content_sha256, p_byte_size, p_media_type,
                v_bucket, v_key, v_gen, p_kms_key_ref, p_classification,
                'pending', 'pending_admission'
            )
            RETURNING industrial.artifact_blobs.artifact_id INTO v_aid;

            artifact_id := v_aid;
            storage_bucket := v_bucket;
            storage_key := v_key;
            storage_generation := v_gen;
            lifecycle_state := 'pending_admission';
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.finalize_artifact_admission(
            p_artifact_id UUID,
            p_verified_sha256 TEXT,
            p_verified_byte_size BIGINT,
            p_storage_bucket TEXT,
            p_storage_key TEXT,
            p_scan_status TEXT,
            p_scanner_attestation_sha256 TEXT
        )
        RETURNS TABLE (artifact_id UUID, storage_generation BIGINT, lifecycle_state TEXT,
            scan_status TEXT)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_ab RECORD;
        BEGIN
            IF p_scanner_attestation_sha256 IS NULL THEN
                RAISE EXCEPTION 'Verified scanner attestation SHA-256 is required' USING ERRCODE =
                    '22004';
            END IF;
            IF p_scan_status NOT IN ('clean', 'quarantined') THEN
                RAISE EXCEPTION 'Scanner finalization requires clean or quarantined, got %',
                    p_scan_status USING ERRCODE = '22023';
            END IF;
            SELECT * INTO v_ab FROM industrial.artifact_blobs AS ab WHERE ab.artifact_id =
                p_artifact_id FOR UPDATE;
            IF NOT FOUND OR v_ab.lifecycle_state <> 'pending_admission' THEN
                RAISE EXCEPTION 'Artifact % invalid state for scanner finalization', p_artifact_id
                    USING ERRCODE = '55000';
            END IF;
            IF v_ab.content_sha256 <> p_verified_sha256
               OR v_ab.byte_size <> p_verified_byte_size
               OR v_ab.storage_bucket <> p_storage_bucket
               OR v_ab.storage_key <> p_storage_key THEN
                RAISE EXCEPTION 'Uploaded object metadata mismatch against admitted blob %',
                    p_artifact_id
                    USING ERRCODE = '55000';
            END IF;

            UPDATE industrial.artifact_blobs AS ab
            SET lifecycle_state = 'admitted',
                scan_status = p_scan_status,
                scanner_attestation_sha256 = p_scanner_attestation_sha256,
                scanned_at = pg_catalog.clock_timestamp(),
                scanned_by_role = CURRENT_USER
            WHERE ab.artifact_id = p_artifact_id
            RETURNING ab.artifact_id, ab.storage_generation, ab.lifecycle_state, ab.scan_status
            INTO artifact_id, storage_generation, lifecycle_state, scan_status;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.mark_artifact_deletion_eligible(p_artifact_id UUID) RETURNS
            BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_ab RECORD;
        BEGIN
            SELECT * INTO v_ab FROM industrial.artifact_blobs AS ab
            WHERE ab.organization_id = v_oid AND ab.artifact_id = p_artifact_id FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Artifact not found in caller organization' USING ERRCODE = 'P0002';
            END IF;
            IF v_ab.factory_id IS NOT NULL THEN
                IF NOT identity.has_factory_capability(v_oid, v_ab.factory_id, 'artifact:delete')
                    THEN
                    RAISE EXCEPTION 'Artifact deletion authorization denied for factory' USING
                        ERRCODE = '42501';
                END IF;
            ELSE
                IF NOT identity.has_org_capability(v_oid, 'tenant:administer') THEN
                    RAISE EXCEPTION 'Artifact deletion authorization denied for org artifact' USING
                        ERRCODE = '42501';
                END IF;
            END IF;
            IF v_ab.legal_hold_count > 0
               OR EXISTS (SELECT 1 FROM identity.organizations WHERE organization_id = v_oid AND
                   legal_hold_active = TRUE)
               OR EXISTS (
                   SELECT 1 FROM audit.legal_hold_records AS lhr
                   WHERE lhr.organization_id = v_oid AND lhr.status = 'active'
                     AND (
                         lhr.scope_type = 'organization'
                         OR (lhr.scope_type = 'factory' AND lhr.scope_id = v_ab.factory_id::text)
                         OR (lhr.scope_type = 'artifact' AND lhr.scope_id = p_artifact_id::text)
                     )
               ) THEN
                RAISE EXCEPTION 'Artifact or organization under active legal hold' USING ERRCODE =
                    '55000';
            END IF;
            IF industrial._has_active_artifact_reference(v_oid, p_artifact_id) THEN
                RAISE EXCEPTION 'Cannot delete referenced artifact %', p_artifact_id USING ERRCODE =
                    '23503';
            END IF;
            UPDATE industrial.artifact_blobs AS ab
            SET lifecycle_state = 'deletion_eligible'
            WHERE ab.artifact_id = p_artifact_id
              AND ab.lifecycle_state IN ('admitted', 'pending_admission');
            RETURN FOUND;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.begin_artifact_deletion(p_artifact_id UUID, p_worker_id TEXT)
        RETURNS TABLE (
            artifact_id UUID, storage_bucket TEXT, storage_key TEXT,
            storage_generation BIGINT, deletion_fence_token BIGINT
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_ab RECORD;
            v_oid UUID;
        BEGIN
            SELECT * INTO v_ab FROM industrial.artifact_blobs AS ab
            WHERE ab.artifact_id = p_artifact_id FOR UPDATE;
            IF NOT FOUND OR v_ab.lifecycle_state <> 'deletion_eligible' OR v_ab.legal_hold_count > 0
                THEN
                RAISE EXCEPTION 'Artifact % not deletion_eligible or held', p_artifact_id USING
                    ERRCODE = '55000';
            END IF;
            v_oid := v_ab.organization_id;
            IF EXISTS (SELECT 1 FROM identity.organizations WHERE organization_id = v_oid AND
                legal_hold_active = TRUE) THEN
                RAISE EXCEPTION 'Organization under legal hold %', v_oid USING ERRCODE = '55000';
            END IF;
            IF industrial._has_active_artifact_reference(v_oid, p_artifact_id) THEN
                RAISE EXCEPTION 'Concurrent reference blocked deletion %', p_artifact_id USING
                    ERRCODE = '23503';
            END IF;
            UPDATE industrial.artifact_blobs AS ab
            SET lifecycle_state = 'deleting',
                deletion_fence_token = ab.deletion_fence_token + 1,
                deletion_started_at = pg_catalog.clock_timestamp(),
                deletion_worker_id = p_worker_id
            WHERE ab.artifact_id = p_artifact_id
            RETURNING ab.artifact_id, ab.storage_bucket, ab.storage_key, ab.storage_generation,
                ab.deletion_fence_token
            INTO artifact_id, storage_bucket, storage_key, storage_generation, deletion_fence_token;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.complete_artifact_deletion(
            p_artifact_id UUID, p_storage_generation BIGINT, p_fence_token BIGINT
        ) RETURNS BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_rc INTEGER;
        BEGIN
            UPDATE industrial.artifact_blobs AS ab
            SET lifecycle_state = 'deleted',
                deleted_at = pg_catalog.clock_timestamp(),
                deletion_worker_id = NULL
            WHERE ab.artifact_id = p_artifact_id
              AND ab.lifecycle_state = 'deleting'
              AND ab.storage_generation = p_storage_generation
              AND ab.deletion_fence_token = p_fence_token;
            GET DIAGNOSTICS v_rc = ROW_COUNT;
            RETURN v_rc = 1;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.recover_stuck_artifact_deletions(p_stale_seconds INTEGER DEFAULT
            300)
        RETURNS INTEGER
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_rc INTEGER := 0;
        BEGIN
            UPDATE industrial.artifact_blobs AS ab
            SET lifecycle_state = 'deletion_eligible',
                deletion_started_at = NULL,
                deletion_worker_id = NULL
            WHERE ab.lifecycle_state = 'deleting'
              AND ab.deletion_started_at <= v_now - pg_catalog.make_interval(secs => GREATEST(1,
                  p_stale_seconds));
            GET DIAGNOSTICS v_rc = ROW_COUNT;
            RETURN v_rc;
        END;
        $$
        """
    )

    for fn in (
        "_has_active_artifact_reference(UUID, UUID)",
        "guard_artifact_reference()",
        "begin_artifact_admission(UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT)",
        "finalize_artifact_admission(UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT)",
        "mark_artifact_deletion_eligible(UUID)",
        "begin_artifact_deletion(UUID, TEXT)",
        "complete_artifact_deletion(UUID, BIGINT, BIGINT)",
        "recover_stuck_artifact_deletions(INTEGER)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION industrial.{fn} FROM PUBLIC")

    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.guard_artifact_reference() TO taqamind_owner, "
        "taqamind_api, taqamind_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.begin_artifact_admission(UUID, TEXT, BIGINT, TEXT, "
        "TEXT, TEXT, TEXT) TO taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.finalize_artifact_admission(UUID, TEXT, BIGINT, "
        "TEXT, TEXT, TEXT, TEXT) TO taqamind_scanner"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.mark_artifact_deletion_eligible(UUID) TO taqamind_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.begin_artifact_deletion(UUID, TEXT) TO "
        "taqamind_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.complete_artifact_deletion(UUID, BIGINT, BIGINT) TO "
        "taqamind_worker"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.recover_stuck_artifact_deletions(INTEGER) TO "
        "taqamind_worker"
    )

    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker")

    # =========================================================================
    # 6. Broker 4 Functions — Owned by taqamind_audit_broker
    # =========================================================================
    op.execute("GRANT USAGE, CREATE ON SCHEMA audit TO taqamind_audit_broker")
    op.execute("SET LOCAL ROLE taqamind_audit_broker")

    op.execute(
        """
        CREATE FUNCTION audit.append_security_audit_event(
            p_chain_scope TEXT,
            p_organization_id UUID,
            p_actor_user_id UUID,
            p_actor_role TEXT,
            p_event_category TEXT,
            p_action_code TEXT,
            p_target_schema TEXT,
            p_target_table TEXT,
            p_target_id TEXT,
            p_outcome TEXT,
            p_request_id UUID DEFAULT NULL,
            p_ip_hash BYTEA DEFAULT NULL,
            p_metadata_redacted_jsonb JSONB DEFAULT '{}'::jsonb,
            p_occurred_at TIMESTAMPTZ DEFAULT NULL
        )
        RETURNS TABLE (audit_event_id BIGINT, chain_seq BIGINT, event_sha256 TEXT, occurred_at
            TIMESTAMPTZ)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_ts TIMESTAMPTZ := COALESCE(p_occurred_at, pg_catalog.clock_timestamp());
            v_head RECORD;
            v_next_seq BIGINT;
            v_prev_hash TEXT;
            v_canonical TEXT;
            v_hash TEXT;
            v_eid BIGINT;
        BEGIN
            INSERT INTO audit.audit_chain_heads (chain_scope, last_seq, last_event_sha256)
            VALUES (p_chain_scope, 0, pg_catalog.repeat('0', 64))
            ON CONFLICT (chain_scope) DO NOTHING;

            SELECT * INTO v_head FROM audit.audit_chain_heads AS ch
            WHERE ch.chain_scope = p_chain_scope FOR UPDATE;

            v_next_seq := v_head.last_seq + 1;
            v_prev_hash := v_head.last_event_sha256;
            v_canonical := pg_catalog.concat_ws(
                '|',
                'v1',
                p_chain_scope,
                v_next_seq::text,
                pg_catalog.to_char(v_ts AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                COALESCE(p_organization_id::text, 'NULL'),
                COALESCE(p_actor_user_id::text, 'NULL'),
                p_actor_role,
                p_event_category,
                p_action_code,
                COALESCE(p_target_schema, ''),
                COALESCE(p_target_table, ''),
                COALESCE(p_target_id, ''),
                p_outcome,
                COALESCE(p_request_id::text, ''),
                p_metadata_redacted_jsonb::text,
                v_prev_hash
            );
            v_hash := pg_catalog.encode(
                extensions.digest(pg_catalog.convert_to(v_canonical, 'UTF8'), 'sha256'),
                'hex'
            );

            INSERT INTO audit.security_audit_events (
                occurred_at, chain_scope, chain_seq, canonical_encoding_version,
                organization_id, actor_user_id, actor_role, event_category, action_code,
                target_schema, target_table, target_id, outcome, request_id, ip_hash,
                metadata_redacted_jsonb, prev_chain_sha256, event_sha256
            ) VALUES (
                v_ts, p_chain_scope, v_next_seq, 1,
                p_organization_id, p_actor_user_id, p_actor_role, p_event_category, p_action_code,
                p_target_schema, p_target_table, p_target_id, p_outcome, p_request_id, p_ip_hash,
                p_metadata_redacted_jsonb, v_prev_hash, v_hash
            )
            RETURNING audit.security_audit_events.audit_event_id INTO v_eid;

            UPDATE audit.audit_chain_heads
            SET last_seq = v_next_seq,
                last_occurred_at = v_ts,
                last_event_sha256 = v_hash,
                updated_at = v_ts
            WHERE audit.audit_chain_heads.chain_scope = p_chain_scope;

            audit_event_id := v_eid;
            chain_seq := v_next_seq;
            event_sha256 := v_hash;
            occurred_at := v_ts;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION audit.verify_audit_chain(p_chain_scope TEXT)
        RETURNS TABLE (verified BOOLEAN, event_count BIGINT, first_broken_seq BIGINT,
            chain_tip_sha256 TEXT)
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_ev RECORD;
            v_expected_seq BIGINT := 1;
            v_prev TEXT := pg_catalog.repeat('0', 64);
            v_canonical TEXT;
            v_recomputed TEXT;
        BEGIN
            FOR v_ev IN
                SELECT * FROM audit.security_audit_events AS e
                WHERE e.chain_scope = p_chain_scope
                ORDER BY e.chain_seq ASC
            LOOP
                IF v_ev.chain_seq <> v_expected_seq OR v_ev.prev_chain_sha256 <> v_prev THEN
                    verified := FALSE;
                    event_count := v_expected_seq - 1;
                    first_broken_seq := v_expected_seq;
                    chain_tip_sha256 := v_prev;
                    RETURN NEXT;
                    RETURN;
                END IF;
                v_canonical := pg_catalog.concat_ws(
                    '|',
                    'v1',
                    v_ev.chain_scope,
                    v_ev.chain_seq::text,
                    pg_catalog.to_char(v_ev.occurred_at AT TIME ZONE 'UTC',
                        'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                    COALESCE(v_ev.organization_id::text, 'NULL'),
                    COALESCE(v_ev.actor_user_id::text, 'NULL'),
                    v_ev.actor_role,
                    v_ev.event_category,
                    v_ev.action_code,
                    COALESCE(v_ev.target_schema, ''),
                    COALESCE(v_ev.target_table, ''),
                    COALESCE(v_ev.target_id, ''),
                    v_ev.outcome,
                    COALESCE(v_ev.request_id::text, ''),
                    v_ev.metadata_redacted_jsonb::text,
                    v_ev.prev_chain_sha256
                );
                v_recomputed := pg_catalog.encode(
                    extensions.digest(pg_catalog.convert_to(v_canonical, 'UTF8'), 'sha256'),
                    'hex'
                );
                IF v_recomputed <> v_ev.event_sha256 THEN
                    verified := FALSE;
                    event_count := v_expected_seq - 1;
                    first_broken_seq := v_ev.chain_seq;
                    chain_tip_sha256 := v_prev;
                    RETURN NEXT;
                    RETURN;
                END IF;
                v_prev := v_ev.event_sha256;
                v_expected_seq := v_expected_seq + 1;
            END LOOP;

            verified := TRUE;
            event_count := v_expected_seq - 1;
            first_broken_seq := NULL;
            chain_tip_sha256 := v_prev;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION audit.record_audit_export_checkpoint(
            p_partition_name TEXT, p_chain_scope TEXT, p_external_worm_uri TEXT
        ) RETURNS BIGINT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_chk RECORD;
            v_bounds RECORD;
            v_cid BIGINT;
        BEGIN
            SELECT * INTO v_chk FROM audit.verify_audit_chain(p_chain_scope);
            IF NOT v_chk.verified OR v_chk.event_count = 0 THEN
                RAISE EXCEPTION 'Audit chain % verification failed or empty before checkpoint',
                    p_chain_scope USING ERRCODE = '55000';
            END IF;
            SELECT MIN(e.chain_seq) AS min_seq, MAX(e.chain_seq) AS max_seq,
                   MIN(e.occurred_at) AS min_ts, MAX(e.occurred_at) AS max_ts, COUNT(*) AS cnt
            INTO v_bounds
            FROM audit.security_audit_events AS e
            WHERE e.chain_scope = p_chain_scope AND e.chain_seq <= v_chk.event_count;

            INSERT INTO audit.audit_export_checkpoints (
                partition_name, chain_scope, from_seq, to_seq, from_occurred_at, to_occurred_at,
                event_count, chain_tip_sha256, external_worm_uri, verified_at
            ) VALUES (
                p_partition_name, p_chain_scope, v_bounds.min_seq, v_bounds.max_seq,
                    v_bounds.min_ts,
                v_bounds.max_ts, v_bounds.cnt, v_chk.chain_tip_sha256, p_external_worm_uri,
                    pg_catalog.clock_timestamp()
            )
            RETURNING checkpoint_id INTO v_cid;
            RETURN v_cid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION audit.place_legal_hold(
            p_scope_type TEXT, p_scope_id TEXT, p_reason_code TEXT
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_lhid UUID;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'legal_hold:administer') THEN
                RAISE EXCEPTION 'legal_hold:administer capability required' USING ERRCODE = '42501';
            END IF;
            INSERT INTO audit.legal_hold_records (
                organization_id, scope_type, scope_id, reason_code, placed_by_user_id, status
            ) VALUES (v_oid, p_scope_type, p_scope_id, p_reason_code, v_uid, 'active')
            RETURNING legal_hold_id INTO v_lhid;

            IF p_scope_type = 'organization' THEN
                UPDATE identity.organizations SET legal_hold_active = TRUE WHERE organization_id =
                    v_oid;
            ELSIF p_scope_type = 'artifact' THEN
                UPDATE industrial.artifact_blobs
                SET legal_hold_count = legal_hold_count + 1
                WHERE organization_id = v_oid AND artifact_id = p_scope_id::uuid;
            END IF;
            RETURN v_lhid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION audit.release_legal_hold(p_legal_hold_id UUID) RETURNS BOOLEAN
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_rec RECORD;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'legal_hold:administer') THEN
                RAISE EXCEPTION 'legal_hold:administer capability required' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_rec FROM audit.legal_hold_records AS lh
            WHERE lh.organization_id = v_oid AND lh.legal_hold_id = p_legal_hold_id AND lh.status =
                'active'
            FOR UPDATE;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
            UPDATE audit.legal_hold_records
            SET status = 'released', released_by_user_id = v_uid, released_at =
                pg_catalog.clock_timestamp()
            WHERE legal_hold_id = p_legal_hold_id;
            IF v_rec.scope_type = 'organization' THEN
                UPDATE identity.organizations
                SET legal_hold_active = EXISTS (
                    SELECT 1 FROM audit.legal_hold_records AS o
                    WHERE o.organization_id = v_oid AND o.scope_type = 'organization' AND o.status =
                        'active'
                )
                WHERE organization_id = v_oid;
            ELSIF v_rec.scope_type = 'artifact' THEN
                UPDATE industrial.artifact_blobs
                SET legal_hold_count = GREATEST(0, legal_hold_count - 1)
                WHERE organization_id = v_oid AND artifact_id = v_rec.scope_id::uuid;
            END IF;
            RETURN TRUE;
        END;
        $$
        """
    )

    for fn in (
        (
            "append_security_audit_event(TEXT, UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, "
            "TEXT, UUID, BYTEA, JSONB, TIMESTAMPTZ)"
        ),
        "verify_audit_chain(TEXT)",
        "record_audit_export_checkpoint(TEXT, TEXT, TEXT)",
        "place_legal_hold(TEXT, TEXT, TEXT)",
        "release_legal_hold(UUID)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION audit.{fn} FROM PUBLIC")

    op.execute(
        "GRANT EXECUTE ON FUNCTION audit.append_security_audit_event("
        "TEXT, UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, UUID, BYTEA, JSONB, "
        "TIMESTAMPTZ) TO taqamind_audit_writer"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION audit.verify_audit_chain(TEXT) TO taqamind_audit_exporter, "
        "taqamind_monitor"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION audit.record_audit_export_checkpoint(TEXT, TEXT, TEXT) TO "
        "taqamind_audit_exporter"
    )
    op.execute("GRANT EXECUTE ON FUNCTION audit.place_legal_hold(TEXT, TEXT, TEXT) TO taqamind_api")
    op.execute("GRANT EXECUTE ON FUNCTION audit.release_legal_hold(UUID) TO taqamind_api")

    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA audit FROM taqamind_audit_broker")

    # =========================================================================
    # 7. Attach Immutability & Artifact Reference Triggers
    # =========================================================================
    for tbl in (
        "industrial.dataset_revisions",
        "industrial.dataset_revision_status_events",
        "industrial.mapping_and_unit_approvals",
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
        "audit.security_audit_events",
    ):
        op.execute(
            f"CREATE TRIGGER trg_immutable_evidence BEFORE UPDATE OR DELETE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION industrial.enforce_immutable_evidence()"
        )

    for tbl in (
        "industrial.upload_records",
        "industrial.dataset_revisions",
        "industrial.validation_and_readiness_records",
    ):
        op.execute(
            f"CREATE TRIGGER trg_guard_artifact_ref BEFORE INSERT OR UPDATE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION industrial.guard_artifact_reference()"
        )

    # =========================================================================
    # 8. RLS + Policies on industrial and audit tables
    # =========================================================================
    op.execute("ALTER TABLE industrial.artifact_blobs ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE industrial.artifact_blobs FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY art_cmd_select ON industrial.artifact_blobs FOR SELECT TO taqamind_api
        USING (
            organization_id = (SELECT identity.safe_current_org_id())
            AND (
                (factory_id IS NULL AND (SELECT identity.has_org_capability(organization_id,
                    'tenant:read')))
                OR (factory_id IS NOT NULL AND (SELECT
                    identity.has_factory_capability(organization_id, factory_id, 'artifact:read')))
            )
        )
        """
    )
    op.execute(
        "CREATE POLICY art_broker_blobs ON industrial.artifact_blobs FOR ALL TO "
        "taqamind_artifact_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY audit_broker_blobs ON industrial.artifact_blobs FOR ALL TO "
        "taqamind_audit_broker USING (true) WITH CHECK (true)"
    )

    op.execute(
        "CREATE POLICY art_broker_orgs ON identity.organizations FOR SELECT TO "
        "taqamind_artifact_broker USING (true)"
    )
    op.execute(
        "CREATE POLICY art_broker_uploads ON industrial.upload_records FOR SELECT TO "
        "taqamind_artifact_broker USING (true)"
    )
    op.execute(
        "CREATE POLICY art_broker_revs ON industrial.dataset_revisions FOR SELECT TO "
        "taqamind_artifact_broker USING (true)"
    )
    op.execute(
        "CREATE POLICY art_broker_val ON industrial.validation_and_readiness_records FOR SELECT "
        "TO taqamind_artifact_broker USING (true)"
    )
    op.execute(
        "CREATE POLICY art_broker_holds ON audit.legal_hold_records FOR SELECT TO "
        "taqamind_artifact_broker USING (true)"
    )

    actor_checks = {
        "industrial.upload_records": (
            " AND uploaded_by_user_id = (SELECT identity.safe_current_user_id())"
        ),
        "industrial.dataset_revision_status_events": (
            " AND changed_by_user_id = (SELECT identity.safe_current_user_id())"
        ),
        "industrial.mapping_and_unit_approvals": (
            " AND approved_by_user_id = (SELECT identity.safe_current_user_id())"
        ),
    }
    for tbl, rcap, icap in (
        ("industrial.upload_records", "dataset:read", "dataset:create"),
        ("industrial.datasets", "dataset:read", "dataset:create"),
        ("industrial.dataset_revisions", "dataset:read", "dataset:create"),
        ("industrial.dataset_revision_status_events", "dataset:read", "dataset:update"),
        ("industrial.mapping_and_unit_approvals", "dataset:read", "dataset:update"),
        ("industrial.validation_and_readiness_records", "dataset:read", "dataset:create"),
        ("industrial.record_lineage_events", "dataset:read", "dataset:create"),
        ("industrial.observed_measurements", "measurement:read", "measurement:create"),
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY fac_cmd_select ON {tbl} FOR SELECT TO taqamind_api, taqamind_worker "
            f"USING (organization_id = (SELECT identity.safe_current_org_id()) "
            f"AND (SELECT identity.has_factory_capability(organization_id, factory_id, '{rcap}')))"
        )
        extra = actor_checks.get(tbl, "")
        op.execute(
            f"CREATE POLICY fac_cmd_insert ON {tbl} FOR INSERT TO taqamind_api "
            f"WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
            f"AND (SELECT identity.has_factory_capability("
            f"organization_id, factory_id, '{icap}')){extra})"
        )

    op.execute("ALTER TABLE audit.security_audit_events ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit.security_audit_events FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY audit_broker_all ON audit.security_audit_events FOR ALL TO "
        "taqamind_audit_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY audit_exporter_select ON audit.security_audit_events FOR SELECT TO "
        "taqamind_audit_exporter USING (true)"
    )
    op.execute(
        """
        CREATE POLICY audit_api_org_read_select ON audit.security_audit_events FOR SELECT TO
            taqamind_api
        USING (
            organization_id IS NOT NULL
            AND organization_id = (SELECT identity.safe_current_org_id())
            AND (SELECT identity.has_org_capability(organization_id, 'audit:read'))
        )
        """
    )

    op.execute("ALTER TABLE audit.legal_hold_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE audit.legal_hold_records FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY org_cmd_select ON audit.legal_hold_records FOR SELECT TO taqamind_api "
        "USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'tenant:read')))"
    )
    op.execute(
        "CREATE POLICY audit_broker_holds ON audit.legal_hold_records FOR ALL TO "
        "taqamind_audit_broker USING (true) WITH CHECK (true)"
    )
    op.execute(
        "CREATE POLICY audit_broker_orgs ON identity.organizations FOR ALL TO "
        "taqamind_audit_broker USING (true) WITH CHECK (true)"
    )

    # =========================================================================
    # 9. Login Role Table, Sequence & Maintenance Grants
    # =========================================================================
    op.execute("GRANT SELECT ON industrial.artifact_blobs TO taqamind_api")
    op.execute(
        """
        GRANT SELECT, INSERT ON
            industrial.upload_records,
            industrial.datasets,
            industrial.dataset_revisions,
            industrial.dataset_revision_status_events,
            industrial.mapping_and_unit_approvals,
            industrial.validation_and_readiness_records,
            industrial.record_lineage_events,
            industrial.observed_measurements
        TO taqamind_api
        """
    )
    op.execute(
        "GRANT SELECT ON industrial.datasets, industrial.dataset_revisions, "
        "industrial.mapping_and_unit_approvals TO taqamind_worker"
    )
    op.execute(
        "GRANT SELECT ON audit.security_audit_events, audit.legal_hold_records TO taqamind_api"
    )
    op.execute(
        "GRANT SELECT ON audit.security_audit_events, audit.audit_chain_heads, "
        "audit.audit_export_checkpoints TO taqamind_audit_exporter"
    )
    op.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA industrial TO taqamind_api")
    op.execute(
        "GRANT MAINTAIN ON ALL TABLES IN SCHEMA identity, industrial, audit TO taqamind_maintenance"
    )


def downgrade() -> None:
    op.execute("DROP POLICY IF EXISTS art_broker_orgs ON identity.organizations")
    op.execute("DROP POLICY IF EXISTS audit_broker_orgs ON identity.organizations")

    for tbl in (
        "industrial.dataset_revisions",
        "industrial.dataset_revision_status_events",
        "industrial.mapping_and_unit_approvals",
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
        "audit.security_audit_events",
    ):
        op.execute(f"DROP TRIGGER trg_immutable_evidence ON {tbl}")
    for tbl in (
        "industrial.upload_records",
        "industrial.dataset_revisions",
        "industrial.validation_and_readiness_records",
    ):
        op.execute(f"DROP TRIGGER trg_guard_artifact_ref ON {tbl}")

    op.execute("DROP FUNCTION industrial.enforce_immutable_evidence() RESTRICT")

    op.execute("SET LOCAL ROLE taqamind_artifact_broker")
    for fn in (
        "recover_stuck_artifact_deletions(INTEGER)",
        "complete_artifact_deletion(UUID, BIGINT, BIGINT)",
        "begin_artifact_deletion(UUID, TEXT)",
        "mark_artifact_deletion_eligible(UUID)",
        "finalize_artifact_admission(UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT)",
        "begin_artifact_admission(UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT)",
        "guard_artifact_reference()",
        "_has_active_artifact_reference(UUID, UUID)",
    ):
        op.execute(f"DROP FUNCTION industrial.{fn} RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_owner")

    op.execute("SET LOCAL ROLE taqamind_audit_broker")
    for fn in (
        "release_legal_hold(UUID)",
        "place_legal_hold(TEXT, TEXT, TEXT)",
        "record_audit_export_checkpoint(TEXT, TEXT, TEXT)",
        "verify_audit_chain(TEXT)",
        (
            "append_security_audit_event(TEXT, UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, "
            "TEXT, UUID, BYTEA, JSONB, TIMESTAMPTZ)"
        ),
    ):
        op.execute(f"DROP FUNCTION audit.{fn} RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_owner")

    for tbl in (
        "audit.legal_hold_records",
        "audit.audit_export_checkpoints",
        "audit.security_audit_events",
        "audit.audit_chain_heads",
        "industrial.observed_measurements",
        "industrial.record_lineage_events",
        "industrial.validation_and_readiness_records",
        "industrial.mapping_and_unit_approvals",
        "industrial.dataset_revision_status_events",
        "industrial.dataset_revisions",
        "industrial.datasets",
        "industrial.upload_records",
        "industrial.artifact_blobs",
    ):
        op.execute(f"DROP TABLE {tbl} RESTRICT")
