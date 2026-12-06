"""DB-I01 artifact admission hardening and DB-I02 trusted industrial readiness separation."""

from __future__ import annotations

from alembic import op

revision = "0004_wp02_security_hardening"
down_revision = "0003_industrial_artifacts_audit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # =========================================================================
    # 1. DB-I01: Harden industrial.finalize_artifact_admission()
    # =========================================================================
    op.execute("GRANT USAGE, CREATE ON SCHEMA industrial TO taqamind_artifact_broker")
    op.execute("SET LOCAL ROLE taqamind_artifact_broker")

    op.execute(
        "DROP FUNCTION industrial.finalize_artifact_admission("
        "UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT) RESTRICT"
    )
    op.execute(
        """
        CREATE FUNCTION industrial.finalize_artifact_admission(
            p_artifact_id UUID,
            p_storage_generation BIGINT,
            p_verified_sha256 TEXT,
            p_verified_byte_size BIGINT,
            p_storage_bucket TEXT,
            p_storage_key TEXT,
            p_scan_status TEXT,
            p_scanner_attestation_sha256 TEXT
        )
        RETURNS TABLE (
            artifact_id UUID,
            storage_generation BIGINT,
            lifecycle_state TEXT,
            scan_status TEXT
        )
        LANGUAGE plpgsql
        VOLATILE
        SECURITY DEFINER
        SET search_path = ''
        AS $$
        DECLARE
            v_ab RECORD;
        BEGIN
            IF p_artifact_id IS NULL
               OR p_storage_generation IS NULL
               OR p_verified_sha256 IS NULL
               OR p_verified_byte_size IS NULL
               OR p_storage_bucket IS NULL
               OR p_storage_key IS NULL
               OR p_scan_status IS NULL
               OR p_scanner_attestation_sha256 IS NULL THEN
                RAISE EXCEPTION
                    'All scanner artifact verification arguments are required'
                    USING ERRCODE = '22004';
            END IF;

            IF p_storage_generation < 1 OR p_verified_byte_size < 0 THEN
                RAISE EXCEPTION
                    'Invalid storage generation or verified byte size'
                    USING ERRCODE = '22023';
            END IF;

            IF p_verified_sha256 !~ '^[0-9a-f]{64}$'
               OR p_scanner_attestation_sha256 !~ '^[0-9a-f]{64}$' THEN
                RAISE EXCEPTION
                    'Digest and attestation must be 64 lowercase hex characters'
                    USING ERRCODE = '22023';
            END IF;

            IF pg_catalog.char_length(pg_catalog.btrim(p_storage_bucket)) = 0
               OR pg_catalog.char_length(pg_catalog.btrim(p_storage_key)) = 0 THEN
                RAISE EXCEPTION
                    'Storage bucket and key must be non-blank'
                    USING ERRCODE = '22023';
            END IF;

            IF p_scan_status NOT IN ('clean', 'quarantined') THEN
                RAISE EXCEPTION
                    'Scanner finalization requires clean or quarantined, got %',
                    p_scan_status
                    USING ERRCODE = '22023';
            END IF;

            SELECT *
            INTO v_ab
            FROM industrial.artifact_blobs AS ab
            WHERE ab.artifact_id = p_artifact_id
            FOR UPDATE;

            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'Artifact % not found for scanner finalization', p_artifact_id
                    USING ERRCODE = '55000';
            END IF;

            IF v_ab.lifecycle_state IS DISTINCT FROM 'pending_admission'
               OR v_ab.scan_status IS DISTINCT FROM 'pending'
               OR v_ab.scanned_at IS NOT NULL THEN
                RAISE EXCEPTION
                    'Artifact % is stale or invalid for scanner finalization (state=%, scan=%)',
                    p_artifact_id, v_ab.lifecycle_state, v_ab.scan_status
                    USING ERRCODE = '55000';
            END IF;

            IF v_ab.storage_generation IS DISTINCT FROM p_storage_generation
               OR v_ab.content_sha256 IS DISTINCT FROM p_verified_sha256
               OR v_ab.byte_size IS DISTINCT FROM p_verified_byte_size
               OR v_ab.storage_bucket IS DISTINCT FROM p_storage_bucket
               OR v_ab.storage_key IS DISTINCT FROM p_storage_key THEN
                RAISE EXCEPTION
                    'Uploaded object metadata mismatch against admitted blob %',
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
        "REVOKE ALL ON FUNCTION industrial.finalize_artifact_admission("
        "UUID, BIGINT, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.finalize_artifact_admission("
        "UUID, BIGINT, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT) TO taqamind_scanner"
    )

    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker")

    # =========================================================================
    # 2. DB-I02: Trusted readiness/lineage/measurements separation
    # =========================================================================
    for trusted_tbl in (
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
    ):
        op.execute(f"REVOKE INSERT ON {trusted_tbl} FROM taqamind_api")
        op.execute(f"DROP POLICY IF EXISTS fac_cmd_insert ON {trusted_tbl}")

    # Intake table for user-submitted industrial observation batches (unverified intake)
    op.execute(
        """
        CREATE TABLE industrial.submitted_observation_batches (
            submission_batch_id UUID CONSTRAINT pk_submitted_observation_batches
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            dataset_revision_id UUID NULL,
            source_artifact_id UUID NOT NULL,
            submitted_by_user_id UUID NOT NULL
                CONSTRAINT fk_sub_obs_user REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            batch_label TEXT NOT NULL,
            observation_payload_sha256 TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            submission_notes_jsonb JSONB NOT NULL DEFAULT '{}'::jsonb,
            submitted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_sob_label CHECK (char_length(btrim(batch_label)) BETWEEN 1 AND 128),
            CONSTRAINT ck_sob_sha CHECK (observation_payload_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_sob_rows CHECK (row_count > 0),
            CONSTRAINT uq_sob_scope UNIQUE (organization_id, factory_id, submission_batch_id),
            CONSTRAINT fk_sob_process FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code
            ) REFERENCES identity.factory_enabled_processes(
                organization_id, factory_id, sector_code, process_code
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_sob_artifact FOREIGN KEY (organization_id, source_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_sob_revision FOREIGN KEY (
                organization_id, factory_id, dataset_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT
        )
        """
    )
    op.execute(
        "CREATE INDEX idx_sub_obs_batches_org_fac_time ON "
        "industrial.submitted_observation_batches (organization_id, factory_id, submitted_at DESC)"
    )
    op.execute(
        "CREATE INDEX idx_sub_obs_batches_art "
        "ON industrial.submitted_observation_batches (organization_id, source_artifact_id)"
    )

    op.execute(
        "CREATE TRIGGER trg_guard_artifact_reference BEFORE INSERT OR UPDATE ON "
        "industrial.submitted_observation_batches "
        "FOR EACH ROW EXECUTE FUNCTION industrial.guard_artifact_reference()"
    )
    op.execute(
        "CREATE TRIGGER trg_immutable_evidence BEFORE UPDATE OR DELETE ON "
        "industrial.submitted_observation_batches "
        "FOR EACH ROW EXECUTE FUNCTION industrial.enforce_immutable_evidence()"
    )

    # Extend guard_artifact_reference to enforce source_artifact_id in submitted_observation_batches
    op.execute("GRANT USAGE, CREATE ON SCHEMA industrial TO taqamind_artifact_broker")
    op.execute("SET LOCAL ROLE taqamind_artifact_broker")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION industrial.guard_artifact_reference() RETURNS TRIGGER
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
            FOREACH v_col IN ARRAY ARRAY[
                'artifact_id', 'evidence_artifact_id', 'source_artifact_id'
            ] LOOP
                IF v_json ? v_col AND NULLIF(v_json ->> v_col, '') IS NOT NULL THEN
                    v_aid := (v_json ->> v_col)::uuid;
                    SELECT organization_id, factory_id, artifact_scope,
                           lifecycle_state, scan_status
                    INTO v_blob
                    FROM industrial.artifact_blobs
                    WHERE organization_id = v_org AND artifact_id = v_aid
                    FOR KEY SHARE;

                    IF NOT FOUND
                       OR v_blob.lifecycle_state <> 'admitted'
                       OR v_blob.scan_status <> 'clean' THEN
                        RAISE EXCEPTION
                            'Artifact % referenced via %.%.% rejected (state=%, scan=%)',
                            v_aid, TG_TABLE_SCHEMA, TG_TABLE_NAME, v_col,
                            COALESCE(v_blob.lifecycle_state, 'MISSING'),
                            COALESCE(v_blob.scan_status, 'MISSING')
                            USING ERRCODE = '55000';
                    END IF;

                    IF v_row_factory IS NOT NULL THEN
                        IF v_blob.artifact_scope <> 'factory'
                           OR v_blob.factory_id IS DISTINCT FROM v_row_factory THEN
                            RAISE EXCEPTION
                                'Artifact % (scope=%, factory=%) cannot bind to factory row %',
                                v_aid, v_blob.artifact_scope, v_blob.factory_id, v_row_factory
                                USING ERRCODE = '55000';
                        END IF;
                    ELSE
                        IF v_blob.artifact_scope <> 'organization'
                           OR v_blob.factory_id IS NOT NULL THEN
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
        CREATE OR REPLACE FUNCTION industrial._has_active_artifact_reference(
            p_org_id UUID, p_artifact_id UUID
        ) RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path = ''
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM industrial.upload_records
                WHERE organization_id = p_org_id AND artifact_id = p_artifact_id
            )
            OR EXISTS (
                SELECT 1 FROM industrial.dataset_revisions
                WHERE organization_id = p_org_id AND artifact_id = p_artifact_id
            )
            OR EXISTS (
                SELECT 1 FROM industrial.validation_and_readiness_records
                WHERE organization_id = p_org_id AND evidence_artifact_id = p_artifact_id
            )
            OR EXISTS (
                SELECT 1 FROM industrial.submitted_observation_batches
                WHERE organization_id = p_org_id AND source_artifact_id = p_artifact_id
            );
        $$
        """
    )
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker")

    # RLS + grants for submitted_observation_batches and broker industrial write paths
    op.execute("ALTER TABLE industrial.submitted_observation_batches ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE industrial.submitted_observation_batches FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY fac_cmd_select ON industrial.submitted_observation_batches FOR SELECT "
        "TO taqamind_api, taqamind_worker "
        "USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, "
        "'measurement:read')))"
    )
    op.execute(
        "CREATE POLICY fac_cmd_insert ON industrial.submitted_observation_batches FOR INSERT "
        "TO taqamind_api "
        "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_factory_capability(organization_id, factory_id, "
        "'measurement:create')) "
        "AND submitted_by_user_id = (SELECT identity.safe_current_user_id()))"
    )
    op.execute(
        "CREATE POLICY art_broker_sub_obs ON industrial.submitted_observation_batches FOR SELECT "
        "TO taqamind_artifact_broker USING (true)"
    )
    op.execute(
        "CREATE POLICY pub_broker_sub_obs ON industrial.submitted_observation_batches FOR SELECT "
        "TO taqamind_publication_broker USING (true)"
    )

    op.execute("GRANT USAGE ON SCHEMA industrial TO taqamind_publication_broker")
    for tbl in (
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
    ):
        op.execute(
            f"CREATE POLICY pub_broker_all ON {tbl} FOR ALL TO taqamind_publication_broker "
            "USING (true) WITH CHECK (true)"
        )
        op.execute(f"GRANT SELECT, INSERT ON {tbl} TO taqamind_publication_broker")

    op.execute("GRANT SELECT, INSERT ON industrial.submitted_observation_batches TO taqamind_api")
    op.execute(
        "GRANT SELECT ON industrial.submitted_observation_batches TO "
        "taqamind_worker, taqamind_artifact_broker, taqamind_publication_broker"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE SELECT ON industrial.submitted_observation_batches FROM "
        "taqamind_worker, taqamind_artifact_broker, taqamind_publication_broker"
    )
    op.execute(
        "REVOKE SELECT, INSERT ON industrial.submitted_observation_batches FROM taqamind_api"
    )

    for tbl in (
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
    ):
        op.execute(f"REVOKE SELECT, INSERT ON {tbl} FROM taqamind_publication_broker")
        op.execute(f"DROP POLICY IF EXISTS pub_broker_all ON {tbl}")
    op.execute("REVOKE USAGE ON SCHEMA industrial FROM taqamind_publication_broker")

    op.execute("GRANT USAGE, CREATE ON SCHEMA industrial TO taqamind_artifact_broker")
    op.execute("SET LOCAL ROLE taqamind_artifact_broker")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION industrial._has_active_artifact_reference(
            p_org_id UUID, p_artifact_id UUID
        ) RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path = ''
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM industrial.upload_records
                WHERE organization_id = p_org_id AND artifact_id = p_artifact_id
            )
            OR EXISTS (
                SELECT 1 FROM industrial.dataset_revisions
                WHERE organization_id = p_org_id AND artifact_id = p_artifact_id
            )
            OR EXISTS (
                SELECT 1 FROM industrial.validation_and_readiness_records
                WHERE organization_id = p_org_id AND evidence_artifact_id = p_artifact_id
            );
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION industrial.guard_artifact_reference() RETURNS TRIGGER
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
                    SELECT organization_id, factory_id, artifact_scope,
                           lifecycle_state, scan_status
                    INTO v_blob
                    FROM industrial.artifact_blobs
                    WHERE organization_id = v_org AND artifact_id = v_aid
                    FOR KEY SHARE;

                    IF NOT FOUND OR v_blob.lifecycle_state <> 'admitted'
                       OR v_blob.scan_status <> 'clean' THEN
                        RAISE EXCEPTION
                            'Artifact % referenced via %.%.% rejected (state=%, scan=%)',
                            v_aid, TG_TABLE_SCHEMA, TG_TABLE_NAME, v_col,
                            COALESCE(v_blob.lifecycle_state, 'MISSING'),
                            COALESCE(v_blob.scan_status, 'MISSING')
                            USING ERRCODE = '55000';
                    END IF;

                    IF v_row_factory IS NOT NULL THEN
                        IF v_blob.artifact_scope <> 'factory'
                           OR v_blob.factory_id IS DISTINCT FROM v_row_factory THEN
                            RAISE EXCEPTION
                                'Artifact % (scope=%, factory=%) cannot bind to factory row %',
                                v_aid, v_blob.artifact_scope, v_blob.factory_id, v_row_factory
                                USING ERRCODE = '55000';
                        END IF;
                    ELSE
                        IF v_blob.artifact_scope <> 'organization'
                           OR v_blob.factory_id IS NOT NULL THEN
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
        "DROP FUNCTION industrial.finalize_artifact_admission("
        "UUID, BIGINT, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT) RESTRICT"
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
                RAISE EXCEPTION 'Verified scanner attestation SHA-256 is required'
                    USING ERRCODE = '22004';
            END IF;
            IF p_scan_status NOT IN ('clean', 'quarantined') THEN
                RAISE EXCEPTION 'Scanner finalization requires clean or quarantined, got %',
                    p_scan_status USING ERRCODE = '22023';
            END IF;
            SELECT * INTO v_ab FROM industrial.artifact_blobs AS ab
            WHERE ab.artifact_id = p_artifact_id FOR UPDATE;
            IF NOT FOUND OR v_ab.lifecycle_state <> 'pending_admission' THEN
                RAISE EXCEPTION 'Artifact % invalid state for scanner finalization', p_artifact_id
                    USING ERRCODE = '55000';
            END IF;
            IF v_ab.content_sha256 <> p_verified_sha256
               OR v_ab.byte_size <> p_verified_byte_size
               OR v_ab.storage_bucket <> p_storage_bucket
               OR v_ab.storage_key <> p_storage_key THEN
                RAISE EXCEPTION 'Uploaded object metadata mismatch against admitted blob %',
                    p_artifact_id USING ERRCODE = '55000';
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
        "REVOKE ALL ON FUNCTION industrial.finalize_artifact_admission("
        "UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.finalize_artifact_admission("
        "UUID, TEXT, BIGINT, TEXT, TEXT, TEXT, TEXT) TO taqamind_scanner"
    )
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker")

    op.execute("DROP TABLE industrial.submitted_observation_batches RESTRICT")

    for tbl, icap in (
        ("industrial.validation_and_readiness_records", "dataset:create"),
        ("industrial.record_lineage_events", "dataset:create"),
        ("industrial.observed_measurements", "measurement:create"),
    ):
        op.execute(
            f"CREATE POLICY fac_cmd_insert ON {tbl} FOR INSERT TO taqamind_api "
            f"WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
            f"AND (SELECT identity.has_factory_capability(organization_id, factory_id, '{icap}')))"
        )
        op.execute(f"GRANT INSERT ON {tbl} TO taqamind_api")
