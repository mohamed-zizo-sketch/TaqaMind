"""Implement ML, analytics, optimization, integration, operations schemas and atomic jobs."""

from __future__ import annotations

from alembic import op

revision = "0005_scientific_engines_and_atomic_jobs"
down_revision = "0004_wp02_security_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # =========================================================================
    # 1. Cross-Schema Broker Prerequisites
    # =========================================================================
    op.execute("GRANT USAGE ON SCHEMA identity TO taqamind_job_broker, taqamind_publication_broker")
    op.execute("GRANT USAGE ON SCHEMA industrial TO taqamind_job_broker")
    op.execute("GRANT USAGE ON SCHEMA audit TO taqamind_job_broker")
    op.execute(
        "GRANT USAGE ON SCHEMA ml, analytics, optimization, integration, operations "
        "TO taqamind_job_broker, taqamind_publication_broker, taqamind_artifact_broker, "
        "taqamind_api, taqamind_worker, taqamind_maintenance"
    )

    op.execute("SET LOCAL ROLE taqamind_identity_broker")
    for fn in (
        "safe_current_org_id()",
        "safe_current_user_id()",
        "has_org_capability(UUID, TEXT)",
        "has_factory_capability(UUID, UUID, TEXT)",
    ):
        op.execute(
            f"GRANT EXECUTE ON FUNCTION identity.{fn} TO "
            "taqamind_job_broker, taqamind_publication_broker"
        )
    op.execute("SET LOCAL ROLE taqamind_audit_broker")
    op.execute(
        "GRANT EXECUTE ON FUNCTION audit.append_security_audit_event("
        "TEXT, UUID, UUID, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, TEXT, UUID, BYTEA, JSONB, "
        "TIMESTAMPTZ) TO taqamind_job_broker"
    )
    op.execute("SET LOCAL ROLE taqamind_owner")

    # =========================================================================
    # 2. SCHEMA 3: ml (7 tables)
    # =========================================================================
    op.execute(
        """
        CREATE TABLE ml.preprocessing_and_split_records (
            split_id UUID CONSTRAINT pk_preprocessing_and_split_records
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            dataset_revision_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            split_strategy TEXT NOT NULL,
            preparation_semantic_sha256 TEXT NOT NULL,
            split_manifest_artifact_id UUID NOT NULL,
            train_row_count INTEGER NOT NULL,
            val_row_count INTEGER NOT NULL,
            test_row_count INTEGER NOT NULL,
            leakage_checked BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_psr_prep_sha CHECK (preparation_semantic_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_psr_train_cnt CHECK (train_row_count > 0),
            CONSTRAINT ck_psr_val_cnt CHECK (val_row_count >= 0),
            CONSTRAINT ck_psr_test_cnt CHECK (test_row_count >= 0),
            CONSTRAINT ck_psr_leak CHECK (leakage_checked = true),
            CONSTRAINT uq_psr_scope UNIQUE (organization_id, factory_id, split_id),
            CONSTRAINT fk_psr_rev FOREIGN KEY (
                organization_id, factory_id, dataset_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_psr_task FOREIGN KEY (sector_code, process_code, task_id)
                REFERENCES identity.scientific_catalog_tasks(sector_code, process_code, task_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_psr_art FOREIGN KEY (organization_id, split_manifest_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE ml.training_runs (
            training_run_id UUID CONSTRAINT pk_training_runs
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            dataset_revision_id UUID NOT NULL,
            split_id UUID NOT NULL,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_tr_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            status TEXT NOT NULL,
            candidate_config_jsonb JSONB NOT NULL,
            started_at TIMESTAMPTZ NULL,
            finished_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_tr_status CHECK (
                status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
            ),
            CONSTRAINT uq_tr_scope UNIQUE (organization_id, factory_id, training_run_id),
            CONSTRAINT fk_tr_proc FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code
            ) REFERENCES identity.factory_enabled_processes(
                organization_id, factory_id, sector_code, process_code
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_tr_task FOREIGN KEY (sector_code, process_code, task_id)
                REFERENCES identity.scientific_catalog_tasks(sector_code, process_code, task_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_tr_rev FOREIGN KEY (
                organization_id, factory_id, dataset_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_tr_split FOREIGN KEY (organization_id, factory_id, split_id)
                REFERENCES ml.preprocessing_and_split_records(
                    organization_id, factory_id, split_id
                ) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE ml.model_versions (
            model_version_id UUID CONSTRAINT pk_model_versions
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            version_number INTEGER NOT NULL,
            training_run_id UUID NOT NULL,
            training_dataset_revision_id UUID NOT NULL,
            split_id UUID NOT NULL,
            model_artifact_id UUID NOT NULL,
            contract_sha256 TEXT NOT NULL,
            implementation_sha256 TEXT NOT NULL,
            preparation_semantic_sha256 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'candidate',
            primary_metric_name TEXT NOT NULL,
            primary_metric_value NUMERIC(20, 6) NOT NULL,
            metrics_jsonb JSONB NOT NULL,
            previous_model_version_id UUID NULL,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_mv_ver CHECK (version_number > 0),
            CONSTRAINT ck_mv_csha CHECK (contract_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_mv_isha CHECK (implementation_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_mv_psha CHECK (preparation_semantic_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_mv_status CHECK (status IN ('candidate', 'evaluated', 'rejected')),
            CONSTRAINT ck_mv_metric CHECK (
                primary_metric_value > '-Infinity'::numeric
                AND primary_metric_value < 'Infinity'::numeric
            ),
            CONSTRAINT ck_mv_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_mv_fence CHECK (published_fencing_token > 0),
            CONSTRAINT uq_mv_scope_ver UNIQUE (
                organization_id, factory_id, sector_code, process_code, task_id, version_number
            ),
            CONSTRAINT uq_mv_scope_id UNIQUE (
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ),
            CONSTRAINT fk_mv_tr FOREIGN KEY (organization_id, factory_id, training_run_id)
                REFERENCES ml.training_runs(organization_id, factory_id, training_run_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_mv_rev FOREIGN KEY (
                organization_id, factory_id, training_dataset_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_mv_split FOREIGN KEY (organization_id, factory_id, split_id)
                REFERENCES ml.preprocessing_and_split_records(
                    organization_id, factory_id, split_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_mv_art FOREIGN KEY (organization_id, model_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE ml.active_model_pointers (
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            active_model_version_id UUID NOT NULL,
            active_generation BIGINT NOT NULL DEFAULT 1,
            last_transition_id BIGINT NOT NULL,
            promoted_by_user_id UUID NOT NULL CONSTRAINT fk_amp_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            promoted_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT pk_active_model_pointers PRIMARY KEY (
                organization_id, factory_id, sector_code, process_code, task_id
            ),
            CONSTRAINT ck_amp_gen CHECK (active_generation > 0),
            CONSTRAINT fk_amp_mv FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code, task_id,
                active_model_version_id
            ) REFERENCES ml.model_versions(
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE ml.model_registry_transitions (
            transition_id BIGINT GENERATED ALWAYS AS IDENTITY
                CONSTRAINT pk_model_registry_transitions PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            request_id UUID NOT NULL,
            action TEXT NOT NULL,
            from_model_version_id UUID NULL,
            to_model_version_id UUID NOT NULL,
            expected_generation BIGINT NULL,
            resulting_generation BIGINT NULL,
            comparison_evidence_artifact_id UUID NULL,
            active_mae NUMERIC(20, 6) NULL,
            challenger_mae NUMERIC(20, 6) NULL,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_mrt_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            reason TEXT NOT NULL,
            occurred_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_mrt_action CHECK (
                action IN ('register', 'promote', 'rollback', 'retire')
            ),
            CONSTRAINT ck_mrt_egen CHECK (expected_generation IS NULL OR expected_generation >= 0),
            CONSTRAINT ck_mrt_rgen CHECK (
                resulting_generation IS NULL OR resulting_generation > 0
            ),
            CONSTRAINT ck_mrt_amae CHECK (
                active_mae IS NULL OR (
                    active_mae > '-Infinity'::numeric AND active_mae < 'Infinity'::numeric
                )
            ),
            CONSTRAINT ck_mrt_cmae CHECK (
                challenger_mae IS NULL OR (
                    challenger_mae > '-Infinity'::numeric AND challenger_mae < 'Infinity'::numeric
                )
            ),
            CONSTRAINT ck_mrt_gen_pair CHECK (
                (action IN ('promote', 'rollback') AND expected_generation IS NOT NULL
                 AND resulting_generation = expected_generation + 1)
                OR action IN ('register', 'retire')
            ),
            CONSTRAINT uq_mrt_org_trans UNIQUE (organization_id, transition_id),
            CONSTRAINT uq_mrt_org_req UNIQUE (organization_id, request_id),
            CONSTRAINT fk_mrt_mv FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code, task_id,
                to_model_version_id
            ) REFERENCES ml.model_versions(
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_mrt_art FOREIGN KEY (
                organization_id, comparison_evidence_artifact_id
            ) REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        "ALTER TABLE ml.active_model_pointers "
        "ADD CONSTRAINT fk_active_model_pointers_last_transition "
        "FOREIGN KEY (organization_id, last_transition_id) "
        "REFERENCES ml.model_registry_transitions(organization_id, transition_id) "
        "ON DELETE RESTRICT"
    )

    op.execute(
        """
        CREATE TABLE ml.prediction_executions (
            prediction_id UUID CONSTRAINT pk_prediction_executions
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            model_version_id UUID NOT NULL,
            request_revision_id UUID NOT NULL,
            engineered_revision_id UUID NOT NULL,
            issuer_id TEXT NOT NULL,
            receipt_sha256 TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            canonical_payload_artifact_id UUID NOT NULL,
            is_synthetic_reference BOOLEAN NOT NULL DEFAULT false,
            row_count INTEGER NOT NULL,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            issued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_pe_rsha CHECK (receipt_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_pe_psha CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_pe_rcnt CHECK (row_count >= 0),
            CONSTRAINT ck_pe_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_pe_fence CHECK (published_fencing_token > 0),
            CONSTRAINT uq_pe_scope UNIQUE (organization_id, factory_id, prediction_id),
            CONSTRAINT uq_pe_receipt UNIQUE (organization_id, receipt_sha256),
            CONSTRAINT fk_pe_mv FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ) REFERENCES ml.model_versions(
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_pe_req_rev FOREIGN KEY (
                organization_id, factory_id, request_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_pe_eng_rev FOREIGN KEY (
                organization_id, factory_id, engineered_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_pe_art FOREIGN KEY (organization_id, canonical_payload_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE ml.prediction_rows_and_drift (
            prediction_row_id BIGINT GENERATED ALWAYS AS IDENTITY
                CONSTRAINT pk_prediction_rows_and_drift PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            prediction_id UUID NOT NULL,
            row_position INTEGER NOT NULL,
            observation_id TEXT NOT NULL,
            record_id TEXT NOT NULL,
            predicted_value NUMERIC(20, 6) NOT NULL,
            prediction_status TEXT NOT NULL,
            drift_score NUMERIC(12, 6) NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_prd_pos CHECK (row_position >= 0),
            CONSTRAINT ck_prd_val CHECK (
                predicted_value > '-Infinity'::numeric AND predicted_value < 'Infinity'::numeric
            ),
            CONSTRAINT ck_prd_status CHECK (
                prediction_status IN ('issued', 'abstained', 'flagged_drift')
            ),
            CONSTRAINT ck_prd_drift CHECK (
                drift_score IS NULL OR (
                    drift_score > '-Infinity'::numeric AND drift_score < 'Infinity'::numeric
                )
            ),
            CONSTRAINT uq_prd_row UNIQUE (organization_id, prediction_id, row_position),
            CONSTRAINT fk_prd_pred FOREIGN KEY (organization_id, factory_id, prediction_id)
                REFERENCES ml.prediction_executions(organization_id, factory_id, prediction_id)
                ON DELETE RESTRICT
        )
        """
    )

    # =========================================================================
    # 3. SCHEMA 4: analytics (6 tables)
    # =========================================================================
    op.execute(
        """
        CREATE TABLE analytics.metric_definitions (
            metric_def_id UUID CONSTRAINT pk_metric_definitions
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT fk_md_org
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            metric_code TEXT NOT NULL,
            sector_code TEXT NOT NULL,
            platform_module TEXT NOT NULL,
            formula_version TEXT NOT NULL,
            unit_code TEXT NOT NULL,
            assumptions_jsonb JSONB NOT NULL,
            definition_sha256 TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_md_sec CHECK (
                sector_code IN ('textile', 'iron_manufacturing', 'food_beverage')
            ),
            CONSTRAINT ck_md_mod CHECK (
                platform_module IN ('waste', 'energy', 'waste_management', 'energy_efficiency')
            ),
            CONSTRAINT ck_md_sha CHECK (definition_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_md_org_code UNIQUE (organization_id, metric_code, formula_version)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE analytics.approved_material_prices (
            price_id UUID CONSTRAINT pk_approved_material_prices
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            material_code TEXT NOT NULL,
            price_kind TEXT NOT NULL,
            currency_code CHAR(3) NOT NULL,
            unit_price NUMERIC(20, 6) NOT NULL,
            unit_code TEXT NOT NULL,
            effective_range TSTZRANGE NOT NULL,
            policy_version TEXT NOT NULL,
            content_sha256 TEXT NOT NULL,
            approved_by_user_id UUID NOT NULL CONSTRAINT fk_amp_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            approved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_amp_kind CHECK (
                price_kind IN ('virgin_input', 'scrap_recovery', 'disposal_cost')
            ),
            CONSTRAINT ck_amp_curr CHECK (currency_code ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_amp_price CHECK (unit_price >= 0 AND unit_price < 'Infinity'::numeric),
            CONSTRAINT ck_amp_range CHECK (NOT isempty(effective_range)),
            CONSTRAINT ck_amp_sha CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_amp_scope UNIQUE (organization_id, factory_id, price_id),
            CONSTRAINT fk_amp_fac FOREIGN KEY (organization_id, factory_id)
                REFERENCES identity.factories(organization_id, factory_id) ON DELETE RESTRICT,
            CONSTRAINT ex_amp_no_overlap EXCLUDE USING gist (
                organization_id extensions.gist_uuid_ops WITH =,
                factory_id extensions.gist_uuid_ops WITH =,
                material_code extensions.gist_text_ops WITH =,
                price_kind extensions.gist_text_ops WITH =,
                effective_range WITH &&
            )
        )
        """
    )

    op.execute(
        """
        CREATE TABLE analytics.approved_energy_tariffs (
            tariff_id UUID CONSTRAINT pk_approved_energy_tariffs
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            billing_scope TEXT NOT NULL,
            tariff_mode TEXT NOT NULL,
            currency_code CHAR(3) NOT NULL,
            rate_per_kwh NUMERIC(20, 6) NOT NULL,
            demand_charge NUMERIC(20, 6) NOT NULL DEFAULT 0,
            effective_range TSTZRANGE NOT NULL,
            tariff_schedule_jsonb JSONB NOT NULL,
            content_sha256 TEXT NOT NULL,
            approved_by_user_id UUID NOT NULL CONSTRAINT fk_aet_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            approved_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_aet_mode CHECK (tariff_mode IN ('flat', 'tou', 'demand_tiered')),
            CONSTRAINT ck_aet_curr CHECK (currency_code ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_aet_rate CHECK (rate_per_kwh >= 0 AND rate_per_kwh < 'Infinity'::numeric),
            CONSTRAINT ck_aet_dem CHECK (
                demand_charge >= 0 AND demand_charge < 'Infinity'::numeric
            ),
            CONSTRAINT ck_aet_range CHECK (NOT isempty(effective_range)),
            CONSTRAINT ck_aet_sha CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_aet_scope UNIQUE (organization_id, factory_id, tariff_id),
            CONSTRAINT fk_aet_fac FOREIGN KEY (organization_id, factory_id)
                REFERENCES identity.factories(organization_id, factory_id) ON DELETE RESTRICT,
            CONSTRAINT ex_aet_no_overlap EXCLUDE USING gist (
                organization_id extensions.gist_uuid_ops WITH =,
                factory_id extensions.gist_uuid_ops WITH =,
                billing_scope extensions.gist_text_ops WITH =,
                tariff_mode extensions.gist_text_ops WITH =,
                effective_range WITH &&
            )
        )
        """
    )

    op.execute(
        """
        CREATE TABLE analytics.indicative_financial_outcomes (
            outcome_id UUID CONSTRAINT pk_indicative_financial_outcomes
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            prediction_id UUID NOT NULL,
            platform_module TEXT NOT NULL,
            accounting_scope TEXT NOT NULL,
            price_id UUID NULL,
            tariff_id UUID NULL,
            currency_code CHAR(3) NOT NULL,
            indicative_amount NUMERIC(20, 6) NOT NULL,
            is_realized_savings BOOLEAN NOT NULL DEFAULT false,
            is_synthetic_reference BOOLEAN NOT NULL DEFAULT false,
            canonical_evidence_artifact_id UUID NOT NULL,
            evidence_sha256 TEXT NOT NULL,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            as_of TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ifo_mod CHECK (
                platform_module IN ('waste', 'energy', 'waste_management', 'energy_efficiency')
            ),
            CONSTRAINT ck_ifo_curr CHECK (currency_code ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_ifo_amt CHECK (
                indicative_amount > '-Infinity'::numeric
                AND indicative_amount < 'Infinity'::numeric
            ),
            CONSTRAINT ck_ifo_real CHECK (is_realized_savings = false),
            CONSTRAINT ck_ifo_sha CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ifo_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_ifo_fence CHECK (published_fencing_token > 0),
            CONSTRAINT ck_ifo_rate CHECK (price_id IS NOT NULL OR tariff_id IS NOT NULL),
            CONSTRAINT uq_ifo_scope UNIQUE (organization_id, factory_id, outcome_id),
            CONSTRAINT fk_ifo_pred FOREIGN KEY (organization_id, factory_id, prediction_id)
                REFERENCES ml.prediction_executions(organization_id, factory_id, prediction_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_ifo_price FOREIGN KEY (organization_id, factory_id, price_id)
                REFERENCES analytics.approved_material_prices(
                    organization_id, factory_id, price_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ifo_tariff FOREIGN KEY (organization_id, factory_id, tariff_id)
                REFERENCES analytics.approved_energy_tariffs(
                    organization_id, factory_id, tariff_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ifo_art FOREIGN KEY (organization_id, canonical_evidence_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE analytics.observed_financial_outcomes (
            observed_outcome_id UUID CONSTRAINT pk_observed_financial_outcomes
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            platform_module TEXT NOT NULL,
            accounting_scope TEXT NOT NULL,
            measurement_revision_id UUID NOT NULL,
            price_id UUID NULL,
            tariff_id UUID NULL,
            currency_code CHAR(3) NOT NULL,
            approved_accounting_cost NUMERIC(20, 6) NOT NULL,
            period_range TSTZRANGE NOT NULL,
            supersedes_outcome_id UUID NULL,
            canonical_evidence_artifact_id UUID NOT NULL,
            evidence_sha256 TEXT NOT NULL,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ofo_mod CHECK (
                platform_module IN ('waste', 'energy', 'waste_management', 'energy_efficiency')
            ),
            CONSTRAINT ck_ofo_curr CHECK (currency_code ~ '^[A-Z]{3}$'),
            CONSTRAINT ck_ofo_cost CHECK (
                approved_accounting_cost > '-Infinity'::numeric
                AND approved_accounting_cost < 'Infinity'::numeric
            ),
            CONSTRAINT ck_ofo_range CHECK (NOT isempty(period_range)),
            CONSTRAINT ck_ofo_sha CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ofo_rate CHECK (price_id IS NOT NULL OR tariff_id IS NOT NULL),
            CONSTRAINT ck_ofo_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_ofo_fence CHECK (published_fencing_token > 0),
            CONSTRAINT uq_ofo_scope UNIQUE (organization_id, factory_id, observed_outcome_id),
            CONSTRAINT fk_ofo_rev FOREIGN KEY (
                organization_id, factory_id, measurement_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_ofo_price FOREIGN KEY (organization_id, factory_id, price_id)
                REFERENCES analytics.approved_material_prices(
                    organization_id, factory_id, price_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ofo_tariff FOREIGN KEY (organization_id, factory_id, tariff_id)
                REFERENCES analytics.approved_energy_tariffs(
                    organization_id, factory_id, tariff_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ofo_super FOREIGN KEY (
                organization_id, factory_id, supersedes_outcome_id
            ) REFERENCES analytics.observed_financial_outcomes(
                organization_id, factory_id, observed_outcome_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_ofo_art FOREIGN KEY (organization_id, canonical_evidence_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE analytics.monitoring_matches_and_corrections (
            match_id BIGINT GENERATED ALWAYS AS IDENTITY
                CONSTRAINT pk_monitoring_matches_and_corrections PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            prediction_id UUID NOT NULL,
            measurement_id BIGINT NOT NULL,
            observation_id TEXT NOT NULL,
            predicted_value NUMERIC(20, 6) NOT NULL,
            observed_value NUMERIC(20, 6) NOT NULL,
            absolute_error NUMERIC(20, 6) NOT NULL,
            qualification_status TEXT NOT NULL,
            monitoring_result_sha256 TEXT NOT NULL,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            matched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_mmc_pval CHECK (
                predicted_value > '-Infinity'::numeric AND predicted_value < 'Infinity'::numeric
            ),
            CONSTRAINT ck_mmc_oval CHECK (
                observed_value > '-Infinity'::numeric AND observed_value < 'Infinity'::numeric
            ),
            CONSTRAINT ck_mmc_err CHECK (
                absolute_error >= 0 AND absolute_error < 'Infinity'::numeric
            ),
            CONSTRAINT ck_mmc_qual CHECK (
                qualification_status IN (
                    'qualified', 'insufficient_coverage', 'reconciled_adjusted'
                )
            ),
            CONSTRAINT ck_mmc_sha CHECK (monitoring_result_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_mmc_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_mmc_fence CHECK (published_fencing_token > 0),
            CONSTRAINT uq_mmc_pair UNIQUE (
                organization_id, factory_id, prediction_id, measurement_id
            ),
            CONSTRAINT fk_mmc_pred FOREIGN KEY (organization_id, factory_id, prediction_id)
                REFERENCES ml.prediction_executions(organization_id, factory_id, prediction_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_mmc_meas FOREIGN KEY (organization_id, factory_id, measurement_id)
                REFERENCES industrial.observed_measurements(
                    organization_id, factory_id, measurement_id
                ) ON DELETE RESTRICT
        )
        """
    )

    # =========================================================================
    # 4. SCHEMA 5: optimization (5 tables)
    # =========================================================================
    op.execute(
        """
        CREATE TABLE optimization.optimization_requests (
            opt_request_id UUID CONSTRAINT pk_optimization_requests
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            task_id TEXT NOT NULL,
            operation_type TEXT NOT NULL,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_orq_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            status TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_payload_sha256 TEXT NOT NULL,
            canonical_request_artifact_id UUID NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_orq_optype CHECK (
                operation_type IN ('allocation', 'scheduling', 'campaign_multi_objective', 'robust')
            ),
            CONSTRAINT ck_orq_status CHECK (
                status IN ('queued', 'solving', 'solved', 'infeasible', 'failed')
            ),
            CONSTRAINT ck_orq_sha CHECK (request_payload_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_orq_scope UNIQUE (organization_id, factory_id, opt_request_id),
            CONSTRAINT uq_orq_idem UNIQUE (
                organization_id, factory_id, operation_type, idempotency_key
            ),
            CONSTRAINT fk_orq_proc FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code
            ) REFERENCES identity.factory_enabled_processes(
                organization_id, factory_id, sector_code, process_code
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_orq_task FOREIGN KEY (sector_code, process_code, task_id)
                REFERENCES identity.scientific_catalog_tasks(sector_code, process_code, task_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_orq_art FOREIGN KEY (organization_id, canonical_request_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE optimization.solver_policies (
            solver_policy_id UUID CONSTRAINT pk_solver_policies
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT fk_sp_org
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            solver_engine TEXT NOT NULL,
            policy_version TEXT NOT NULL,
            max_time_seconds INTEGER NOT NULL,
            mip_gap_tolerance NUMERIC(12, 8) NOT NULL,
            deterministic_seed INTEGER NOT NULL,
            policy_config_jsonb JSONB NOT NULL,
            policy_sha256 TEXT NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT true,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_sp_engine CHECK (solver_engine IN ('highs', 'cpsat')),
            CONSTRAINT ck_sp_time CHECK (max_time_seconds BETWEEN 1 AND 3600),
            CONSTRAINT ck_sp_gap CHECK (
                mip_gap_tolerance >= 0 AND mip_gap_tolerance < 'Infinity'::numeric
            ),
            CONSTRAINT ck_sp_sha CHECK (policy_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_sp_org_id UNIQUE (organization_id, solver_policy_id),
            CONSTRAINT uq_sp_org_ver UNIQUE (organization_id, solver_engine, policy_version)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE optimization.optimization_scenarios (
            scenario_id UUID CONSTRAINT pk_optimization_scenarios
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            opt_request_id UUID NOT NULL,
            solver_policy_id UUID NOT NULL,
            scenario_name TEXT NOT NULL,
            problem_digest_sha256 TEXT NOT NULL,
            canonical_problem_artifact_id UUID NOT NULL,
            constraints_summary_jsonb JSONB NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_os_sha CHECK (problem_digest_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_os_scope UNIQUE (organization_id, factory_id, scenario_id),
            CONSTRAINT uq_os_req_scen UNIQUE (
                organization_id, factory_id, opt_request_id, scenario_id
            ),
            CONSTRAINT fk_os_req FOREIGN KEY (organization_id, factory_id, opt_request_id)
                REFERENCES optimization.optimization_requests(
                    organization_id, factory_id, opt_request_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_os_pol FOREIGN KEY (organization_id, solver_policy_id)
                REFERENCES optimization.solver_policies(organization_id, solver_policy_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_os_art FOREIGN KEY (organization_id, canonical_problem_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE optimization.optimization_results_and_attestations (
            opt_result_id UUID CONSTRAINT pk_optimization_results_and_attestations
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            opt_request_id UUID NOT NULL,
            scenario_id UUID NOT NULL,
            solver_status TEXT NOT NULL,
            objective_value NUMERIC(20, 6) NULL,
            effective_policy_consistent BOOLEAN NOT NULL,
            is_approved_operational_decision BOOLEAN NOT NULL DEFAULT false,
            operation_digest_sha256 TEXT NOT NULL,
            attestation_digest_sha256 TEXT NOT NULL,
            canonical_attestation_artifact_id UUID NOT NULL,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ora_status CHECK (
                solver_status IN ('optimal', 'feasible', 'infeasible', 'timeout', 'error')
            ),
            CONSTRAINT ck_ora_obj CHECK (
                objective_value IS NULL OR (
                    objective_value > '-Infinity'::numeric AND objective_value < 'Infinity'::numeric
                )
            ),
            CONSTRAINT ck_ora_unapp CHECK (is_approved_operational_decision = false),
            CONSTRAINT ck_ora_osha CHECK (operation_digest_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ora_asha CHECK (attestation_digest_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ora_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_ora_fence CHECK (published_fencing_token > 0),
            CONSTRAINT uq_ora_scope UNIQUE (organization_id, factory_id, opt_result_id),
            CONSTRAINT fk_ora_req FOREIGN KEY (organization_id, factory_id, opt_request_id)
                REFERENCES optimization.optimization_requests(
                    organization_id, factory_id, opt_request_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ora_scen FOREIGN KEY (organization_id, factory_id, scenario_id)
                REFERENCES optimization.optimization_scenarios(
                    organization_id, factory_id, scenario_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ora_art FOREIGN KEY (organization_id, canonical_attestation_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE optimization.human_operational_approvals (
            human_approval_id UUID CONSTRAINT pk_human_operational_approvals
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            opt_result_id UUID NOT NULL,
            decision_status TEXT NOT NULL,
            approved_by_user_id UUID NOT NULL CONSTRAINT fk_hoa_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            approval_rationale TEXT NOT NULL,
            approval_signature_sha256 TEXT NOT NULL,
            decided_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_hoa_status CHECK (
                decision_status IN ('approved', 'rejected', 'deferred')
            ),
            CONSTRAINT ck_hoa_rat CHECK (char_length(btrim(approval_rationale)) > 0),
            CONSTRAINT ck_hoa_sha CHECK (approval_signature_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_hoa_res UNIQUE (organization_id, opt_result_id),
            CONSTRAINT fk_hoa_res FOREIGN KEY (organization_id, factory_id, opt_result_id)
                REFERENCES optimization.optimization_results_and_attestations(
                    organization_id, factory_id, opt_result_id
                ) ON DELETE RESTRICT
        )
        """
    )

    # =========================================================================
    # 5. SCHEMA 6: integration (3 tables)
    # =========================================================================
    op.execute(
        """
        CREATE TABLE integration.integrated_workflows (
            workflow_id UUID CONSTRAINT pk_integrated_workflows
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            sector_code TEXT NOT NULL,
            process_code TEXT NOT NULL,
            workflow_kind TEXT NOT NULL,
            request_id UUID NOT NULL,
            status TEXT NOT NULL,
            prediction_id UUID NULL,
            indicative_outcome_id UUID NULL,
            observed_outcome_id UUID NULL,
            opt_result_id UUID NULL,
            is_replayed BOOLEAN NOT NULL DEFAULT false,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_iw_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ NULL,
            CONSTRAINT ck_iw_kind CHECK (
                workflow_kind IN (
                    'waste_valuation', 'energy_valuation', 'customer_decision', 'planning_support'
                )
            ),
            CONSTRAINT ck_iw_status CHECK (
                status IN ('pending', 'completed', 'blocked', 'failed')
            ),
            CONSTRAINT uq_iw_scope UNIQUE (organization_id, factory_id, workflow_id),
            CONSTRAINT uq_iw_req UNIQUE (organization_id, request_id),
            CONSTRAINT fk_iw_proc FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code
            ) REFERENCES identity.factory_enabled_processes(
                organization_id, factory_id, sector_code, process_code
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_iw_pred FOREIGN KEY (organization_id, factory_id, prediction_id)
                REFERENCES ml.prediction_executions(organization_id, factory_id, prediction_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_iw_ind FOREIGN KEY (organization_id, factory_id, indicative_outcome_id)
                REFERENCES analytics.indicative_financial_outcomes(
                    organization_id, factory_id, outcome_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_iw_obs FOREIGN KEY (organization_id, factory_id, observed_outcome_id)
                REFERENCES analytics.observed_financial_outcomes(
                    organization_id, factory_id, observed_outcome_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_iw_or FOREIGN KEY (organization_id, factory_id, opt_result_id)
                REFERENCES optimization.optimization_results_and_attestations(
                    organization_id, factory_id, opt_result_id
                ) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE integration.workflow_idempotency_reservations (
            reservation_id UUID CONSTRAINT pk_workflow_idempotency_reservations
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            workflow_kind TEXT NOT NULL,
            scope_fingerprint_sha256 TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_sha256 TEXT NOT NULL,
            workflow_id UUID NULL,
            reservation_state TEXT NOT NULL,
            lease_expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_wir_ssha CHECK (scope_fingerprint_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_wir_rsha CHECK (request_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_wir_state CHECK (
                reservation_state IN ('reserved', 'completed', 'failed')
            ),
            CONSTRAINT uq_wir_idem UNIQUE (
                organization_id, factory_id, workflow_kind, idempotency_key
            ),
            CONSTRAINT fk_wir_wf FOREIGN KEY (organization_id, factory_id, workflow_id)
                REFERENCES integration.integrated_workflows(
                    organization_id, factory_id, workflow_id
                ) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE integration.integrated_decision_evidence (
            evidence_id UUID CONSTRAINT pk_integrated_decision_evidence
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            workflow_id UUID NOT NULL,
            dependency_binding_sha256 TEXT NOT NULL,
            projection_sha256 TEXT NOT NULL,
            economics_sha256 TEXT NOT NULL,
            evidence_sha256 TEXT NOT NULL,
            issuance_receipt_sha256 TEXT NOT NULL,
            canonical_evidence_artifact_id UUID NOT NULL,
            non_execution_attestation BOOLEAN NOT NULL DEFAULT true,
            source_job_id BIGINT NOT NULL,
            published_by_worker_id TEXT NOT NULL,
            published_fencing_token BIGINT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_ide_dsha CHECK (dependency_binding_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ide_psha CHECK (projection_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ide_esha CHECK (economics_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ide_evsha CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ide_isha CHECK (issuance_receipt_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_ide_noexec CHECK (non_execution_attestation = true),
            CONSTRAINT ck_ide_worker CHECK (
                char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200
            ),
            CONSTRAINT ck_ide_fence CHECK (published_fencing_token > 0),
            CONSTRAINT uq_ide_wf UNIQUE (organization_id, workflow_id),
            CONSTRAINT fk_ide_wf FOREIGN KEY (organization_id, factory_id, workflow_id)
                REFERENCES integration.integrated_workflows(
                    organization_id, factory_id, workflow_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_ide_art FOREIGN KEY (organization_id, canonical_evidence_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    # =========================================================================
    # 6. SCHEMA 7: operations (9 tables) + DB-I02/OBS-01 Provenance Alterations
    # =========================================================================
    op.execute(
        """
        CREATE TABLE operations.result_kind_registry (
            result_kind TEXT CONSTRAINT pk_result_kind_registry PRIMARY KEY,
            publish_capability TEXT NOT NULL CONSTRAINT fk_rkr_cap
                REFERENCES identity.capability_registry(capability_code) ON DELETE RESTRICT,
            CONSTRAINT ck_rkr_kind CHECK (result_kind IN (
                'model_version', 'prediction_execution', 'indicative_financial_outcome',
                'observed_financial_outcome', 'monitoring_match',
                'optimization_result', 'integrated_decision_evidence',
                'dataset_validation_readiness', 'record_lineage_event',
                'verified_observed_measurement'
            ))
        )
        """
    )
    op.execute(
        """
        INSERT INTO operations.result_kind_registry (result_kind, publish_capability) VALUES
            ('model_version',                'ml:execute'),
            ('prediction_execution',         'ml:execute'),
            ('indicative_financial_outcome', 'analytics:create'),
            ('observed_financial_outcome',   'analytics:create'),
            ('monitoring_match',             'analytics:create'),
            ('optimization_result',          'optimization:execute'),
            ('integrated_decision_evidence', 'integration:execute'),
            ('dataset_validation_readiness', 'dataset:create'),
            ('record_lineage_event',         'dataset:create'),
            ('verified_observed_measurement','measurement:create')
        ON CONFLICT (result_kind) DO NOTHING
        """
    )

    op.execute(
        """
        CREATE TABLE operations.job_type_registry (
            job_type TEXT CONSTRAINT pk_job_type_registry PRIMARY KEY,
            job_scope TEXT NOT NULL,
            request_kind TEXT NOT NULL,
            execute_capability TEXT NOT NULL CONSTRAINT fk_jtr_exec_cap
                REFERENCES identity.capability_registry(capability_code) ON DELETE RESTRICT,
            cancel_capability TEXT NOT NULL CONSTRAINT fk_jtr_cancel_cap
                REFERENCES identity.capability_registry(capability_code) ON DELETE RESTRICT,
            expected_result_kinds TEXT[] NOT NULL,
            requires_atomic_finalization BOOLEAN GENERATED ALWAYS AS (
                cardinality(expected_result_kinds) > 0
            ) STORED,
            CONSTRAINT ck_jtr_type CHECK (job_type ~ '^[a-z][a-z0-9_]{1,63}$'),
            CONSTRAINT ck_jtr_scope CHECK (job_scope IN ('factory', 'organization')),
            CONSTRAINT ck_jtr_rkind CHECK (request_kind IN (
                'ml_training', 'ml_prediction', 'financial_valuation',
                'financial_reconciliation', 'monitoring_reconciliation',
                'optimization', 'integrated_cei', 'dataset_validation',
                'record_lineage_sync', 'observation_verification', 'none'
            )),
            CONSTRAINT ck_jtr_kinds CHECK (expected_result_kinds <@ ARRAY[
                'model_version', 'prediction_execution', 'indicative_financial_outcome',
                'observed_financial_outcome', 'monitoring_match',
                'optimization_result', 'integrated_decision_evidence',
                'dataset_validation_readiness', 'record_lineage_event',
                'verified_observed_measurement'
            ]::text[]),
            CONSTRAINT uq_jtr_pair UNIQUE (job_type, request_kind),
            CONSTRAINT ck_jtr_org_none CHECK (
                (job_scope = 'organization') = (request_kind = 'none')
            )
        )
        """
    )
    op.execute(
        """
        INSERT INTO operations.job_type_registry (
            job_type, job_scope, request_kind, execute_capability, cancel_capability,
            expected_result_kinds
        ) VALUES
            ('ml_train', 'factory', 'ml_training', 'ml:execute', 'job:update',
                ARRAY['model_version']),
            ('ml_predict', 'factory', 'ml_prediction', 'ml:execute', 'job:update',
                ARRAY['prediction_execution']),
            ('batch_predict', 'factory', 'ml_prediction', 'ml:execute', 'job:update',
                ARRAY['prediction_execution']),
            ('financial_valuation', 'factory', 'financial_valuation', 'analytics:create',
                'job:update', ARRAY['indicative_financial_outcome']),
            ('financial_reconciliation', 'factory', 'financial_reconciliation',
                'analytics:create', 'job:update', ARRAY['observed_financial_outcome']),
            ('monitoring_reconciliation', 'factory', 'monitoring_reconciliation',
                'analytics:create', 'job:update', ARRAY['monitoring_match']),
            ('or_solve', 'factory', 'optimization', 'optimization:execute', 'job:update',
                ARRAY['optimization_result']),
            ('integrated_cei', 'factory', 'integrated_cei', 'integration:execute', 'job:update',
                ARRAY[
                    'prediction_execution', 'indicative_financial_outcome',
                    'optimization_result', 'integrated_decision_evidence'
                ]),
            ('dataset_validation', 'factory', 'dataset_validation', 'dataset:create', 'job:update',
                ARRAY['dataset_validation_readiness']),
            ('record_lineage_sync', 'factory', 'record_lineage_sync', 'dataset:create',
                'job:update', ARRAY['record_lineage_event']),
            ('observation_verification', 'factory', 'observation_verification',
                'measurement:create', 'job:update', ARRAY['verified_observed_measurement']),
            ('tenant_export', 'organization', 'none', 'tenant:export', 'tenant:administer',
                ARRAY[]::text[])
        ON CONFLICT (job_type) DO NOTHING
        """
    )

    op.execute(
        """
        CREATE TABLE operations.durable_jobs (
            job_id BIGINT GENERATED ALWAYS AS IDENTITY CONSTRAINT pk_durable_jobs PRIMARY KEY,
            organization_id UUID NOT NULL CONSTRAINT fk_dj_org
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            factory_id UUID NULL,
            job_type TEXT NOT NULL CONSTRAINT fk_dj_type
                REFERENCES operations.job_type_registry(job_type) ON DELETE RESTRICT,
            subject_id UUID NULL,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_dj_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            auth_scope_jsonb JSONB NOT NULL DEFAULT '{}'::jsonb,
            status TEXT NOT NULL DEFAULT 'queued',
            priority SMALLINT NOT NULL DEFAULT 100,
            idempotency_key TEXT NOT NULL,
            payload_sha256 TEXT NOT NULL,
            payload_jsonb JSONB NOT NULL,
            fencing_token BIGINT NOT NULL DEFAULT 0,
            attempt_count SMALLINT NOT NULL DEFAULT 0,
            max_attempts SMALLINT NOT NULL DEFAULT 5,
            deadline_at TIMESTAMPTZ NOT NULL,
            cancel_requested_at TIMESTAMPTZ NULL,
            cancel_requested_by_user_id UUID NULL CONSTRAINT fk_dj_cancel_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            result_digest_sha256 TEXT NULL,
            result_artifact_id UUID NULL,
            available_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            lease_expires_at TIMESTAMPTZ NULL,
            locked_by_worker_id TEXT NULL,
            completed_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_dj_status CHECK (status IN (
                'queued', 'leased', 'running', 'succeeded', 'failed_retryable',
                'dead_lettered', 'cancelled'
            )),
            CONSTRAINT ck_dj_prio CHECK (priority BETWEEN 0 AND 1000),
            CONSTRAINT ck_dj_idem CHECK (char_length(idempotency_key) BETWEEN 1 AND 200),
            CONSTRAINT ck_dj_psha CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_dj_fence CHECK (fencing_token >= 0),
            CONSTRAINT ck_dj_acnt CHECK (attempt_count >= 0),
            CONSTRAINT ck_dj_mxcnt CHECK (max_attempts BETWEEN 1 AND 20),
            CONSTRAINT ck_dj_rsha CHECK (
                result_digest_sha256 IS NULL OR result_digest_sha256 ~ '^[0-9a-f]{64}$'
            ),
            CONSTRAINT ck_dj_lease CHECK (
                (status IN ('queued', 'failed_retryable', 'dead_lettered', 'cancelled', 'succeeded')
                 AND locked_by_worker_id IS NULL AND lease_expires_at IS NULL)
                OR (status IN ('leased', 'running') AND locked_by_worker_id IS NOT NULL
                    AND lease_expires_at IS NOT NULL)
            ),
            CONSTRAINT ck_dj_succ CHECK (
                (status = 'succeeded' AND result_digest_sha256 IS NOT NULL
                    AND completed_at IS NOT NULL)
                OR (status <> 'succeeded')
            ),
            CONSTRAINT uq_durable_jobs_idem_namespace UNIQUE NULLS NOT DISTINCT (
                organization_id, factory_id, requested_by_user_id, job_type, idempotency_key
            ),
            CONSTRAINT uq_dj_org_job UNIQUE (organization_id, job_id),
            CONSTRAINT uq_dj_org_job_fac UNIQUE NULLS NOT DISTINCT (
                organization_id, job_id, factory_id
            ),
            CONSTRAINT fk_dj_fac FOREIGN KEY (organization_id, factory_id)
                REFERENCES identity.factories(organization_id, factory_id) ON DELETE RESTRICT,
            CONSTRAINT fk_dj_art FOREIGN KEY (organization_id, result_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE operations.job_request_bindings (
            organization_id UUID NOT NULL,
            factory_id UUID NULL,
            job_id BIGINT NOT NULL,
            job_type TEXT NOT NULL,
            request_kind TEXT NOT NULL,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_jrb_user
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            sector_code TEXT NULL,
            process_code TEXT NULL,
            task_id TEXT NULL,
            training_run_id UUID NULL,
            dataset_revision_id UUID NULL,
            engineered_revision_id UUID NULL,
            model_version_id UUID NULL,
            prediction_id UUID NULL,
            price_id UUID NULL,
            tariff_id UUID NULL,
            opt_request_id UUID NULL,
            scenario_id UUID NULL,
            operation_type TEXT NULL,
            workflow_id UUID NULL,
            submission_batch_id UUID NULL,
            measurement_revision_id UUID NULL,
            supersedes_outcome_id UUID NULL,
            expected_result_kinds TEXT[] NOT NULL,
            payload_sha256 TEXT NOT NULL,
            canonical_request_sha256 TEXT NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT pk_job_request_bindings PRIMARY KEY (organization_id, job_id),
            CONSTRAINT ck_jrb_kinds CHECK (expected_result_kinds <@ ARRAY[
                'model_version', 'prediction_execution', 'indicative_financial_outcome',
                'observed_financial_outcome', 'monitoring_match',
                'optimization_result', 'integrated_decision_evidence',
                'dataset_validation_readiness', 'record_lineage_event',
                'verified_observed_measurement'
            ]::text[]),
            CONSTRAINT ck_jrb_psha CHECK (payload_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_jrb_csha CHECK (canonical_request_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_jrb_scope UNIQUE NULLS NOT DISTINCT (
                organization_id, factory_id, job_id
            ),
            CONSTRAINT fk_jrb_dj FOREIGN KEY (organization_id, job_id, factory_id)
                REFERENCES operations.durable_jobs(organization_id, job_id, factory_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_jtr FOREIGN KEY (job_type, request_kind)
                REFERENCES operations.job_type_registry(job_type, request_kind)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_task FOREIGN KEY (sector_code, process_code, task_id)
                REFERENCES identity.scientific_catalog_tasks(sector_code, process_code, task_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_tr FOREIGN KEY (organization_id, factory_id, training_run_id)
                REFERENCES ml.training_runs(organization_id, factory_id, training_run_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_rev FOREIGN KEY (organization_id, factory_id, dataset_revision_id)
                REFERENCES industrial.dataset_revisions(organization_id, factory_id, revision_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_eng FOREIGN KEY (
                organization_id, factory_id, engineered_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_mv FOREIGN KEY (
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ) REFERENCES ml.model_versions(
                organization_id, factory_id, sector_code, process_code, task_id, model_version_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_pred FOREIGN KEY (organization_id, factory_id, prediction_id)
                REFERENCES ml.prediction_executions(organization_id, factory_id, prediction_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_price FOREIGN KEY (organization_id, factory_id, price_id)
                REFERENCES analytics.approved_material_prices(
                    organization_id, factory_id, price_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_tariff FOREIGN KEY (organization_id, factory_id, tariff_id)
                REFERENCES analytics.approved_energy_tariffs(
                    organization_id, factory_id, tariff_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_orq FOREIGN KEY (organization_id, factory_id, opt_request_id)
                REFERENCES optimization.optimization_requests(
                    organization_id, factory_id, opt_request_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_scen FOREIGN KEY (
                organization_id, factory_id, opt_request_id, scenario_id
            ) REFERENCES optimization.optimization_scenarios(
                organization_id, factory_id, opt_request_id, scenario_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_wf FOREIGN KEY (organization_id, factory_id, workflow_id)
                REFERENCES integration.integrated_workflows(
                    organization_id, factory_id, workflow_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_sob FOREIGN KEY (organization_id, factory_id, submission_batch_id)
                REFERENCES industrial.submitted_observation_batches(
                    organization_id, factory_id, submission_batch_id
                ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_mrev FOREIGN KEY (
                organization_id, factory_id, measurement_revision_id
            ) REFERENCES industrial.dataset_revisions(
                organization_id, factory_id, revision_id
            ) ON DELETE RESTRICT,
            CONSTRAINT fk_jrb_sofo FOREIGN KEY (
                organization_id, factory_id, supersedes_outcome_id
            ) REFERENCES analytics.observed_financial_outcomes(
                organization_id, factory_id, observed_outcome_id
            ) ON DELETE RESTRICT,
            CONSTRAINT ck_jrb_exact_binding CHECK (
                (request_kind = 'ml_training' AND factory_id IS NOT NULL
                 AND training_run_id IS NOT NULL AND dataset_revision_id IS NOT NULL
                 AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                 AND engineered_revision_id IS NULL AND model_version_id IS NULL
                 AND prediction_id IS NULL AND price_id IS NULL AND tariff_id IS NULL
                 AND opt_request_id IS NULL AND scenario_id IS NULL AND operation_type IS NULL
                 AND workflow_id IS NULL AND submission_batch_id IS NULL
                 AND measurement_revision_id IS NULL AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'ml_prediction' AND factory_id IS NOT NULL
                    AND model_version_id IS NOT NULL AND dataset_revision_id IS NOT NULL
                    AND engineered_revision_id IS NOT NULL
                    AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                    AND training_run_id IS NULL AND prediction_id IS NULL AND price_id IS NULL
                    AND tariff_id IS NULL AND opt_request_id IS NULL AND scenario_id IS NULL
                    AND operation_type IS NULL AND workflow_id IS NULL
                    AND submission_batch_id IS NULL AND measurement_revision_id IS NULL
                    AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'financial_valuation' AND factory_id IS NOT NULL
                    AND prediction_id IS NOT NULL
                    AND (price_id IS NOT NULL OR tariff_id IS NOT NULL)
                    AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                    AND training_run_id IS NULL AND dataset_revision_id IS NULL
                    AND engineered_revision_id IS NULL AND model_version_id IS NULL
                    AND opt_request_id IS NULL AND scenario_id IS NULL AND operation_type IS NULL
                    AND workflow_id IS NULL AND submission_batch_id IS NULL
                    AND measurement_revision_id IS NULL AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'financial_reconciliation' AND factory_id IS NOT NULL
                    AND measurement_revision_id IS NOT NULL
                    AND (price_id IS NOT NULL OR tariff_id IS NOT NULL)
                    AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                    AND training_run_id IS NULL AND dataset_revision_id IS NULL
                    AND engineered_revision_id IS NULL AND model_version_id IS NULL
                    AND prediction_id IS NULL AND opt_request_id IS NULL AND scenario_id IS NULL
                    AND operation_type IS NULL AND workflow_id IS NULL
                    AND submission_batch_id IS NULL)
                OR (request_kind = 'monitoring_reconciliation' AND factory_id IS NOT NULL
                    AND prediction_id IS NOT NULL AND measurement_revision_id IS NOT NULL
                    AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                    AND training_run_id IS NULL AND dataset_revision_id IS NULL
                    AND engineered_revision_id IS NULL AND model_version_id IS NULL
                    AND price_id IS NULL AND tariff_id IS NULL AND opt_request_id IS NULL
                    AND scenario_id IS NULL AND operation_type IS NULL AND workflow_id IS NULL
                    AND submission_batch_id IS NULL AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'optimization' AND factory_id IS NOT NULL
                    AND opt_request_id IS NOT NULL AND scenario_id IS NOT NULL
                    AND operation_type IS NOT NULL
                    AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                    AND training_run_id IS NULL AND dataset_revision_id IS NULL
                    AND engineered_revision_id IS NULL AND model_version_id IS NULL
                    AND prediction_id IS NULL AND price_id IS NULL AND tariff_id IS NULL
                    AND workflow_id IS NULL AND submission_batch_id IS NULL
                    AND measurement_revision_id IS NULL AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'integrated_cei' AND factory_id IS NOT NULL
                    AND workflow_id IS NOT NULL AND model_version_id IS NOT NULL
                    AND dataset_revision_id IS NOT NULL AND engineered_revision_id IS NOT NULL
                    AND opt_request_id IS NOT NULL AND scenario_id IS NOT NULL
                    AND operation_type IS NOT NULL
                    AND (price_id IS NOT NULL OR tariff_id IS NOT NULL)
                    AND sector_code IS NOT NULL AND process_code IS NOT NULL AND task_id IS NOT NULL
                    AND training_run_id IS NULL AND prediction_id IS NULL
                    AND submission_batch_id IS NULL AND measurement_revision_id IS NULL
                    AND supersedes_outcome_id IS NULL)
                OR (request_kind IN ('dataset_validation', 'record_lineage_sync')
                    AND factory_id IS NOT NULL AND dataset_revision_id IS NOT NULL
                    AND sector_code IS NULL AND process_code IS NULL AND task_id IS NULL
                    AND training_run_id IS NULL AND engineered_revision_id IS NULL
                    AND model_version_id IS NULL AND prediction_id IS NULL AND price_id IS NULL
                    AND tariff_id IS NULL AND opt_request_id IS NULL AND scenario_id IS NULL
                    AND operation_type IS NULL AND workflow_id IS NULL
                    AND submission_batch_id IS NULL AND measurement_revision_id IS NULL
                    AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'observation_verification' AND factory_id IS NOT NULL
                    AND submission_batch_id IS NOT NULL
                    AND sector_code IS NULL AND process_code IS NULL AND task_id IS NULL
                    AND training_run_id IS NULL AND dataset_revision_id IS NULL
                    AND engineered_revision_id IS NULL AND model_version_id IS NULL
                    AND prediction_id IS NULL AND price_id IS NULL AND tariff_id IS NULL
                    AND opt_request_id IS NULL AND scenario_id IS NULL AND operation_type IS NULL
                    AND workflow_id IS NULL AND measurement_revision_id IS NULL
                    AND supersedes_outcome_id IS NULL)
                OR (request_kind = 'none' AND factory_id IS NULL
                    AND sector_code IS NULL AND process_code IS NULL AND task_id IS NULL
                    AND training_run_id IS NULL AND dataset_revision_id IS NULL
                    AND engineered_revision_id IS NULL AND model_version_id IS NULL
                    AND prediction_id IS NULL AND price_id IS NULL AND tariff_id IS NULL
                    AND opt_request_id IS NULL AND scenario_id IS NULL AND operation_type IS NULL
                    AND workflow_id IS NULL AND submission_batch_id IS NULL
                    AND measurement_revision_id IS NULL AND supersedes_outcome_id IS NULL)
            )
        )
        """
    )

    op.execute(
        """
        CREATE TABLE operations.job_finalizations (
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            job_id BIGINT NOT NULL,
            fencing_token BIGINT NOT NULL,
            worker_id TEXT NOT NULL,
            attempt_number SMALLINT NOT NULL,
            xact_id xid8 NOT NULL,
            state TEXT NOT NULL,
            result_manifest_sha256 TEXT NOT NULL,
            canonical_request_sha256 TEXT NOT NULL,
            published_set_sha256 TEXT NULL,
            opened_at TIMESTAMPTZ NOT NULL,
            committed_at TIMESTAMPTZ NULL,
            CONSTRAINT pk_job_finalizations PRIMARY KEY (organization_id, job_id, fencing_token),
            CONSTRAINT ck_jf_fence CHECK (fencing_token > 0),
            CONSTRAINT ck_jf_worker CHECK (char_length(btrim(worker_id)) BETWEEN 1 AND 200),
            CONSTRAINT ck_jf_att CHECK (attempt_number > 0),
            CONSTRAINT ck_jf_state CHECK (state IN ('open', 'committed')),
            CONSTRAINT ck_jf_msha CHECK (result_manifest_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_jf_csha CHECK (canonical_request_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_jf_psha CHECK (
                published_set_sha256 IS NULL OR published_set_sha256 ~ '^[0-9a-f]{64}$'
            ),
            CONSTRAINT ck_jf_commit_fields CHECK (
                (state = 'committed' AND published_set_sha256 IS NOT NULL
                 AND committed_at IS NOT NULL)
                OR (state = 'open' AND published_set_sha256 IS NULL AND committed_at IS NULL)
            ),
            CONSTRAINT uq_jf_scope UNIQUE (organization_id, factory_id, job_id, fencing_token),
            CONSTRAINT fk_jf_dj FOREIGN KEY (organization_id, job_id, factory_id)
                REFERENCES operations.durable_jobs(organization_id, job_id, factory_id)
                ON DELETE RESTRICT,
            CONSTRAINT fk_jf_bind FOREIGN KEY (organization_id, factory_id, job_id)
                REFERENCES operations.job_request_bindings(organization_id, factory_id, job_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE operations.job_finalization_results (
            organization_id UUID NOT NULL,
            factory_id UUID NOT NULL,
            job_id BIGINT NOT NULL,
            fencing_token BIGINT NOT NULL,
            result_kind TEXT NOT NULL CONSTRAINT fk_jfr_kind
                REFERENCES operations.result_kind_registry(result_kind) ON DELETE RESTRICT,
            result_id UUID NOT NULL,
            content_sha256 TEXT NOT NULL,
            published_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT pk_job_finalization_results PRIMARY KEY (
                organization_id, job_id, fencing_token, result_kind
            ),
            CONSTRAINT ck_jfr_sha CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT uq_jfr_res UNIQUE (organization_id, result_kind, result_id),
            CONSTRAINT fk_jfr_fin FOREIGN KEY (
                organization_id, factory_id, job_id, fencing_token
            ) REFERENCES operations.job_finalizations(
                organization_id, factory_id, job_id, fencing_token
            ) ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE operations.durable_job_attempts (
            attempt_id BIGINT GENERATED ALWAYS AS IDENTITY
                CONSTRAINT pk_durable_job_attempts PRIMARY KEY,
            organization_id UUID NOT NULL,
            factory_id UUID NULL,
            job_id BIGINT NOT NULL,
            attempt_number SMALLINT NOT NULL,
            fencing_token BIGINT NOT NULL,
            worker_id TEXT NOT NULL,
            outcome_status TEXT NOT NULL,
            error_class TEXT NULL,
            error_summary_redacted TEXT NULL,
            started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            finished_at TIMESTAMPTZ NULL,
            duration_ms INTEGER NULL,
            CONSTRAINT ck_dja_att CHECK (attempt_number > 0),
            CONSTRAINT ck_dja_fence CHECK (fencing_token > 0),
            CONSTRAINT ck_dja_outcome CHECK (outcome_status IN (
                'leased', 'succeeded', 'failed_retryable', 'dead_lettered',
                'stale_fenced', 'cancelled', 'permission_revoked', 'deadline_exceeded'
            )),
            CONSTRAINT ck_dja_dur CHECK (duration_ms IS NULL OR duration_ms >= 0),
            CONSTRAINT fk_dja_dj FOREIGN KEY (organization_id, job_id, factory_id)
                REFERENCES operations.durable_jobs(organization_id, job_id, factory_id)
                ON DELETE RESTRICT
        )
        """
    )

    op.execute(
        """
        CREATE TABLE operations.tenant_resource_quotas (
            organization_id UUID CONSTRAINT pk_tenant_resource_quotas PRIMARY KEY
                CONSTRAINT fk_trq_org REFERENCES identity.organizations(organization_id)
                ON DELETE RESTRICT,
            max_concurrent_jobs INTEGER NOT NULL DEFAULT 10,
            active_leased_jobs INTEGER NOT NULL DEFAULT 0,
            max_concurrent_ml_jobs INTEGER NOT NULL DEFAULT 2,
            max_concurrent_or_jobs INTEGER NOT NULL DEFAULT 2,
            max_upload_bytes BIGINT NOT NULL DEFAULT 536870912,
            max_storage_bytes BIGINT NOT NULL DEFAULT 53687091200,
            api_rpm_limit INTEGER NOT NULL DEFAULT 600,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT ck_trq_maxj CHECK (max_concurrent_jobs > 0),
            CONSTRAINT ck_trq_actj CHECK (active_leased_jobs >= 0),
            CONSTRAINT ck_trq_mlj CHECK (max_concurrent_ml_jobs > 0),
            CONSTRAINT ck_trq_orj CHECK (max_concurrent_or_jobs > 0),
            CONSTRAINT ck_trq_upb CHECK (max_upload_bytes > 0),
            CONSTRAINT ck_trq_stb CHECK (max_storage_bytes > 0),
            CONSTRAINT ck_trq_rpm CHECK (api_rpm_limit > 0)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE operations.tenant_lifecycle_requests (
            lifecycle_request_id UUID CONSTRAINT pk_tenant_lifecycle_requests
                PRIMARY KEY DEFAULT gen_random_uuid(),
            organization_id UUID NOT NULL CONSTRAINT fk_tlr_org
                REFERENCES identity.organizations(organization_id) ON DELETE RESTRICT,
            request_type TEXT NOT NULL,
            target_user_id UUID NULL CONSTRAINT fk_tlr_tuser
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            status TEXT NOT NULL,
            requested_by_user_id UUID NOT NULL CONSTRAINT fk_tlr_ruser
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            approved_by_user_id UUID NULL CONSTRAINT fk_tlr_auser
                REFERENCES identity.users(user_id) ON DELETE RESTRICT,
            export_artifact_id UUID NULL,
            retention_deadline_at TIMESTAMPTZ NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            completed_at TIMESTAMPTZ NULL,
            CONSTRAINT ck_tlr_type CHECK (request_type IN (
                'export', 'account_deletion', 'tenant_offboarding',
                'legal_hold_apply', 'legal_hold_release'
            )),
            CONSTRAINT ck_tlr_status CHECK (status IN (
                'requested', 'approved', 'in_progress', 'completed',
                'blocked_legal_hold', 'rejected'
            )),
            CONSTRAINT fk_tlr_art FOREIGN KEY (organization_id, export_artifact_id)
                REFERENCES industrial.artifact_blobs(organization_id, artifact_id)
                ON DELETE RESTRICT
        )
        """
    )

    # DB-I02: Add job-provenance columns + FKs onto trusted industrial evidence tables
    for tbl, pfx in (
        ("industrial.validation_and_readiness_records", "vrr"),
        ("industrial.record_lineage_events", "rle"),
        ("industrial.observed_measurements", "om"),
    ):
        op.execute(
            f"ALTER TABLE {tbl} "
            "ADD COLUMN source_job_id BIGINT, "
            "ADD COLUMN published_by_worker_id TEXT, "
            "ADD COLUMN published_fencing_token BIGINT, "
            f"ADD CONSTRAINT ck_{pfx}_provenance CHECK ("
            "num_nonnulls(source_job_id, published_by_worker_id, published_fencing_token)"
            " IN (0, 3)), "
            f"ADD CONSTRAINT ck_{pfx}_worker CHECK ("
            "char_length(btrim(published_by_worker_id)) BETWEEN 1 AND 200), "
            f"ADD CONSTRAINT ck_{pfx}_fence CHECK (published_fencing_token > 0), "
            f"ADD CONSTRAINT fk_{pfx}_source_binding FOREIGN KEY ("
            "organization_id, factory_id, source_job_id) REFERENCES "
            "operations.job_request_bindings(organization_id, factory_id, job_id) "
            "ON DELETE RESTRICT, "
            f"ADD CONSTRAINT fk_{pfx}_source_finalization FOREIGN KEY ("
            "organization_id, factory_id, source_job_id, published_fencing_token) REFERENCES "
            "operations.job_finalizations(organization_id, factory_id, job_id, fencing_token) "
            "ON DELETE RESTRICT"
        )

    # Composite provenance FKs + uniqueness across scientific & OBS-01 publication tables
    for tbl, pfx, is_unique_job in (
        ("ml.model_versions", "mv", True),
        ("ml.prediction_executions", "pe", True),
        ("analytics.indicative_financial_outcomes", "ifo", True),
        ("analytics.observed_financial_outcomes", "ofo", True),
        ("analytics.monitoring_matches_and_corrections", "mmc", False),
        ("optimization.optimization_results_and_attestations", "ora", True),
        ("integration.integrated_decision_evidence", "ide", True),
    ):
        uq_sql = (
            f", ADD CONSTRAINT uq_{pfx}_source_job UNIQUE "
            "(organization_id, factory_id, source_job_id)"
            if is_unique_job
            else ""
        )
        op.execute(
            f"ALTER TABLE {tbl} "
            f"ADD CONSTRAINT fk_{pfx}_source_binding FOREIGN KEY ("
            "organization_id, factory_id, source_job_id) REFERENCES "
            "operations.job_request_bindings(organization_id, factory_id, job_id) "
            "ON DELETE RESTRICT, "
            f"ADD CONSTRAINT fk_{pfx}_source_finalization FOREIGN KEY ("
            "organization_id, factory_id, source_job_id, published_fencing_token) REFERENCES "
            "operations.job_finalizations(organization_id, factory_id, job_id, fencing_token) "
            f"ON DELETE RESTRICT{uq_sql}"
        )

    # =========================================================================
    # 7. Canonical Composite, Covering & Partial Indexes
    # =========================================================================
    for idx_sql in (
        (
            "CREATE INDEX idx_prep_splits_org_rev "
            "ON ml.preprocessing_and_split_records ("
            "organization_id, factory_id, dataset_revision_id, task_id)"
        ),
        (
            "CREATE INDEX idx_prep_splits_artifact "
            "ON ml.preprocessing_and_split_records (organization_id, split_manifest_artifact_id)"
        ),
        (
            "CREATE INDEX idx_training_runs_org_scope_created "
            "ON ml.training_runs (organization_id, factory_id, task_id, created_at DESC) "
            "INCLUDE (status, dataset_revision_id, split_id)"
        ),
        (
            "CREATE INDEX idx_model_versions_registry_list "
            "ON ml.model_versions ("
            "organization_id, factory_id, sector_code, process_code, task_id, version_number DESC) "
            "INCLUDE (model_version_id, status, primary_metric_name, primary_metric_value, "
            "model_artifact_id, source_job_id, created_at)"
        ),
        (
            "CREATE INDEX idx_model_versions_artifact "
            "ON ml.model_versions (organization_id, model_artifact_id)"
        ),
        (
            "CREATE INDEX idx_model_transitions_org_scope_time "
            "ON ml.model_registry_transitions ("
            "organization_id, factory_id, task_id, occurred_at DESC, transition_id DESC)"
        ),
        (
            "CREATE UNIQUE INDEX uq_mrt_promote_evidence_once "
            "ON ml.model_registry_transitions (organization_id, comparison_evidence_artifact_id) "
            "WHERE action = 'promote'"
        ),
        (
            "CREATE UNIQUE INDEX uq_mrt_scope_generation "
            "ON ml.model_registry_transitions (organization_id, factory_id, "
            "sector_code, process_code, task_id, resulting_generation) "
            "WHERE action IN ('promote', 'rollback')"
        ),
        (
            "CREATE INDEX idx_prediction_exec_org_factory_issued "
            "ON ml.prediction_executions (organization_id, factory_id, issued_at DESC, "
            "prediction_id DESC) "
            "INCLUDE (sector_code, process_code, task_id, model_version_id, receipt_sha256, "
            "is_synthetic_reference, row_count, source_job_id)"
        ),
        (
            "CREATE INDEX idx_prediction_exec_artifact "
            "ON ml.prediction_executions (organization_id, canonical_payload_artifact_id)"
        ),
        (
            "CREATE INDEX idx_prediction_exec_model "
            "ON ml.prediction_executions ("
            "organization_id, factory_id, sector_code, process_code, task_id, model_version_id)"
        ),
        (
            "CREATE INDEX idx_prediction_rows_org_pred_obs "
            "ON ml.prediction_rows_and_drift (organization_id, prediction_id, observation_id) "
            "INCLUDE (prediction_row_id, row_position, predicted_value, prediction_status, "
            "drift_score)"
        ),
        (
            "CREATE INDEX idx_material_prices_lookup "
            "ON analytics.approved_material_prices USING gist ("
            "organization_id extensions.gist_uuid_ops, factory_id extensions.gist_uuid_ops, "
            "material_code extensions.gist_text_ops, price_kind extensions.gist_text_ops, "
            "effective_range)"
        ),
        (
            "CREATE INDEX idx_energy_tariffs_lookup "
            "ON analytics.approved_energy_tariffs USING gist ("
            "organization_id extensions.gist_uuid_ops, factory_id extensions.gist_uuid_ops, "
            "billing_scope extensions.gist_text_ops, tariff_mode extensions.gist_text_ops, "
            "effective_range)"
        ),
        (
            "CREATE INDEX idx_indicative_outcomes_dashboard "
            "ON analytics.indicative_financial_outcomes ("
            "organization_id, factory_id, platform_module, as_of DESC, outcome_id DESC) "
            "INCLUDE (indicative_amount, currency_code, is_realized_savings, "
            "is_synthetic_reference, prediction_id)"
        ),
        (
            "CREATE INDEX idx_observed_outcomes_dashboard "
            "ON analytics.observed_financial_outcomes ("
            "organization_id, factory_id, platform_module, created_at DESC, "
            "observed_outcome_id DESC) "
            "INCLUDE (approved_accounting_cost, currency_code, measurement_revision_id, "
            "supersedes_outcome_id)"
        ),
        (
            "CREATE INDEX idx_monitoring_matches_org_pred "
            "ON analytics.monitoring_matches_and_corrections ("
            "organization_id, factory_id, prediction_id, matched_at DESC)"
        ),
        (
            "CREATE INDEX idx_opt_requests_history "
            "ON optimization.optimization_requests ("
            "organization_id, factory_id, created_at DESC, opt_request_id DESC) "
            "INCLUDE (operation_type, sector_code, process_code, task_id, status)"
        ),
        (
            "CREATE INDEX idx_opt_scenarios_request "
            "ON optimization.optimization_scenarios (organization_id, factory_id, opt_request_id)"
        ),
        (
            "CREATE INDEX idx_opt_results_request "
            "ON optimization.optimization_results_and_attestations ("
            "organization_id, factory_id, opt_request_id, created_at DESC) "
            "INCLUDE (solver_status, objective_value, is_approved_operational_decision, "
            "attestation_digest_sha256)"
        ),
        (
            "CREATE INDEX idx_integrated_workflows_history "
            "ON integration.integrated_workflows ("
            "organization_id, factory_id, created_at DESC, workflow_id DESC) "
            "INCLUDE (workflow_kind, sector_code, process_code, status, is_replayed, "
            "prediction_id, opt_result_id)"
        ),
        (
            "CREATE INDEX idx_idempotency_reservations_expiry "
            "ON integration.workflow_idempotency_reservations (lease_expires_at) "
            "WHERE reservation_state = 'reserved'"
        ),
        (
            "CREATE INDEX idx_durable_jobs_claim_queue "
            "ON operations.durable_jobs (priority ASC, available_at ASC, job_id ASC) "
            "WHERE status IN ('queued', 'failed_retryable') AND cancel_requested_at IS NULL"
        ),
        (
            "CREATE INDEX idx_durable_jobs_org_queued "
            "ON operations.durable_jobs ("
            "organization_id, priority ASC, available_at ASC, job_id ASC) "
            "WHERE status IN ('queued', 'failed_retryable') AND cancel_requested_at IS NULL"
        ),
        (
            "CREATE INDEX idx_durable_jobs_lease_expiry "
            "ON operations.durable_jobs (lease_expires_at ASC) "
            "WHERE status IN ('leased', 'running')"
        ),
        (
            "CREATE INDEX idx_durable_job_attempts_org_job "
            "ON operations.durable_job_attempts (organization_id, job_id, attempt_number DESC)"
        ),
        (
            "CREATE INDEX idx_durable_job_attempts_org_factory_job "
            "ON operations.durable_job_attempts ("
            "organization_id, factory_id, job_id, attempt_id DESC)"
        ),
        (
            "CREATE UNIQUE INDEX uq_job_finalizations_one_committed "
            "ON operations.job_finalizations (organization_id, job_id) "
            "WHERE state = 'committed'"
        ),
    ):
        op.execute(idx_sql)

    # =========================================================================
    # 8. Broker Schema Object Privileges (Brokers 2, 3, 5)
    # =========================================================================
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON "
        "operations.durable_jobs, operations.durable_job_attempts, "
        "operations.tenant_resource_quotas, operations.tenant_lifecycle_requests, "
        "operations.job_finalizations TO taqamind_job_broker"
    )
    op.execute("GRANT SELECT, INSERT ON operations.job_request_bindings TO taqamind_job_broker")
    op.execute("GRANT USAGE ON ALL SEQUENCES IN SCHEMA operations TO taqamind_job_broker")
    op.execute(
        "GRANT SELECT ON "
        "identity.organizations, identity.factories, identity.roles, "
        "identity.role_permissions, identity.capability_registry, "
        "identity.organization_memberships, identity.factory_access_grants, "
        "industrial.artifact_blobs, industrial.datasets, industrial.dataset_revisions, "
        "industrial.submitted_observation_batches, "
        "ml.training_runs, ml.model_versions, ml.prediction_executions, "
        "analytics.approved_material_prices, analytics.approved_energy_tariffs, "
        "analytics.observed_financial_outcomes, "
        "optimization.optimization_requests, optimization.optimization_scenarios, "
        "integration.integrated_workflows, operations.result_kind_registry, "
        "operations.job_type_registry, operations.job_finalization_results "
        "TO taqamind_job_broker"
    )
    op.execute(
        "GRANT SELECT (user_id, account_status, deleted_at) ON identity.users "
        "TO taqamind_job_broker"
    )
    op.execute("GRANT UPDATE (status, finished_at) ON ml.training_runs TO taqamind_job_broker")
    op.execute(
        "GRANT UPDATE (status, prediction_id, indicative_outcome_id, opt_result_id, completed_at) "
        "ON integration.integrated_workflows TO taqamind_job_broker"
    )

    op.execute(
        "GRANT SELECT ON "
        "identity.users, identity.roles, identity.role_permissions, "
        "identity.organization_memberships, identity.factory_access_grants, "
        "identity.capability_registry, "
        "industrial.artifact_blobs, industrial.datasets, industrial.dataset_revisions, "
        "industrial.submitted_observation_batches, industrial.observed_measurements, "
        "ml.preprocessing_and_split_records, ml.training_runs, "
        "optimization.optimization_requests, optimization.optimization_scenarios, "
        "integration.integrated_workflows, operations.result_kind_registry, "
        "operations.job_type_registry, operations.job_request_bindings, "
        "operations.job_finalizations TO taqamind_publication_broker"
    )
    op.execute(
        "GRANT SELECT, INSERT ON operations.job_finalization_results TO taqamind_publication_broker"
    )
    op.execute(
        "GRANT SELECT, INSERT ON "
        "ml.model_versions, ml.model_registry_transitions, ml.prediction_executions, "
        "ml.prediction_rows_and_drift, analytics.approved_material_prices, "
        "analytics.approved_energy_tariffs, analytics.indicative_financial_outcomes, "
        "analytics.observed_financial_outcomes, analytics.monitoring_matches_and_corrections, "
        "optimization.optimization_results_and_attestations, "
        "optimization.human_operational_approvals, integration.integrated_decision_evidence "
        "TO taqamind_publication_broker"
    )
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON ml.active_model_pointers TO taqamind_publication_broker"
    )
    op.execute(
        "GRANT USAGE ON ALL SEQUENCES IN SCHEMA ml, analytics, industrial "
        "TO taqamind_publication_broker"
    )

    op.execute(
        "GRANT SELECT ON "
        "ml.preprocessing_and_split_records, ml.model_versions, ml.model_registry_transitions, "
        "ml.prediction_executions, analytics.indicative_financial_outcomes, "
        "analytics.observed_financial_outcomes, optimization.optimization_requests, "
        "optimization.optimization_scenarios, optimization.optimization_results_and_attestations, "
        "integration.integrated_decision_evidence, operations.durable_jobs, "
        "operations.tenant_lifecycle_requests TO taqamind_artifact_broker"
    )

    # =========================================================================
    # 9. Broker 3 Functions — Owned by taqamind_job_broker
    # =========================================================================
    op.execute("GRANT USAGE, CREATE ON SCHEMA operations TO taqamind_job_broker")
    op.execute("SET LOCAL ROLE taqamind_job_broker")

    op.execute(
        """
        CREATE FUNCTION operations._actor_job_authority(
            p_org UUID, p_factory UUID, p_user UUID, p_job_type TEXT
        ) RETURNS BOOLEAN
        LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_reg RECORD;
            v_mem RECORD;
            v_caps TEXT[];
            v_cap TEXT;
            v_min SMALLINT;
            v_rank INTEGER;
        BEGIN
            IF p_org IS NULL OR p_user IS NULL OR p_job_type IS NULL THEN
                RETURN FALSE;
            END IF;
            SELECT jtr.* INTO v_reg FROM operations.job_type_registry AS jtr
            WHERE jtr.job_type = p_job_type;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
            IF (v_reg.job_scope = 'factory' AND p_factory IS NULL)
               OR (v_reg.job_scope = 'organization' AND p_factory IS NOT NULL) THEN
                RETURN FALSE;
            END IF;

            SELECT m.membership_id, m.role_id, r.role_code INTO v_mem
            FROM identity.organization_memberships AS m
            JOIN identity.roles AS r
              ON r.organization_id = m.organization_id AND r.role_id = m.role_id
            JOIN identity.users AS u ON u.user_id = m.user_id
            JOIN identity.organizations AS o ON o.organization_id = m.organization_id
            WHERE m.organization_id = p_org
              AND m.user_id = p_user
              AND m.membership_status = 'active'
              AND m.revoked_at IS NULL
              AND u.account_status = 'active'
              AND u.deleted_at IS NULL
              AND o.status = 'active';
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
            IF v_mem.role_code = 'org_admin' THEN
                RETURN TRUE;
            END IF;

            v_caps := ARRAY[v_reg.execute_capability]
                || CASE WHEN v_reg.job_scope = 'factory'
                        THEN ARRAY['job:execute']::text[] ELSE ARRAY[]::text[] END
                || COALESCE((
                    SELECT pg_catalog.array_agg(rkr.publish_capability ORDER BY rkr.result_kind)
                    FROM operations.result_kind_registry AS rkr
                    WHERE rkr.result_kind = ANY (v_reg.expected_result_kinds)
                ), ARRAY[]::text[]);

            FOREACH v_cap IN ARRAY v_caps LOOP
                SELECT cap.min_factory_rank INTO v_min
                FROM identity.capability_registry AS cap WHERE cap.capability_code = v_cap;
                IF NOT FOUND THEN
                    RETURN FALSE;
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM identity.role_permissions AS rp
                    WHERE rp.organization_id = p_org
                      AND rp.role_id = v_mem.role_id
                      AND rp.permission_code = v_cap
                ) THEN
                    RETURN FALSE;
                END IF;
                IF v_reg.job_scope = 'factory' THEN
                    SELECT MAX(CASE fg.access_level
                        WHEN 'viewer' THEN 1
                        WHEN 'operator' THEN 2
                        WHEN 'engineer' THEN 3
                        WHEN 'admin' THEN 4
                        ELSE 0 END)
                    INTO v_rank
                    FROM identity.factory_access_grants AS fg
                    WHERE fg.organization_id = p_org
                      AND fg.membership_id = v_mem.membership_id
                      AND fg.factory_id = p_factory
                      AND fg.revoked_at IS NULL;
                    IF v_rank IS NULL OR v_rank < v_min THEN
                        RETURN FALSE;
                    END IF;
                END IF;
            END LOOP;
            RETURN TRUE;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.submit_durable_job(
            p_factory_id UUID,
            p_job_type TEXT,
            p_idempotency_key TEXT,
            p_payload_jsonb JSONB,
            p_training_run_id UUID DEFAULT NULL,
            p_model_version_id UUID DEFAULT NULL,
            p_dataset_revision_id UUID DEFAULT NULL,
            p_engineered_revision_id UUID DEFAULT NULL,
            p_prediction_id UUID DEFAULT NULL,
            p_price_id UUID DEFAULT NULL,
            p_tariff_id UUID DEFAULT NULL,
            p_opt_request_id UUID DEFAULT NULL,
            p_scenario_id UUID DEFAULT NULL,
            p_workflow_id UUID DEFAULT NULL,
            p_submission_batch_id UUID DEFAULT NULL,
            p_measurement_revision_id UUID DEFAULT NULL,
            p_supersedes_outcome_id UUID DEFAULT NULL,
            p_expected_canonical_sha256 TEXT DEFAULT NULL,
            p_deadline_seconds INTEGER DEFAULT 3600,
            p_priority SMALLINT DEFAULT 100
        )
        RETURNS TABLE (
            job_id BIGINT, status TEXT, replayed BOOLEAN, canonical_request_sha256 TEXT
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        #variable_conflict use_column
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_reg RECORD;
            v_kind TEXT;
            v_role_code TEXT;
            v_sector TEXT := NULL;
            v_process TEXT := NULL;
            v_task TEXT := NULL;
            v_tr UUID := NULL;
            v_tr_status TEXT := NULL;
            v_rev UUID := NULL;
            v_eng UUID := NULL;
            v_model UUID := NULL;
            v_pred UUID := NULL;
            v_price UUID := NULL;
            v_tariff UUID := NULL;
            v_orq UUID := NULL;
            v_scen UUID := NULL;
            v_optype TEXT := NULL;
            v_wf UUID := NULL;
            v_wf_status TEXT := NULL;
            v_sob UUID := NULL;
            v_mrev UUID := NULL;
            v_sofo UUID := NULL;
            v_row RECORD;
            v_mvrow RECORD;
            v_orqrow RECORD;
            v_rev_ds RECORD;
            v_eng_ds RECORD;
            v_payload_sha TEXT;
            v_canon TEXT;
            v_existing RECORD;
            v_new_job BIGINT;
            v_new_status TEXT;
        BEGIN
            IF p_job_type IS NULL OR p_idempotency_key IS NULL OR p_payload_jsonb IS NULL THEN
                RAISE EXCEPTION 'DB-C03: job_type, idempotency_key, payload_jsonb mandatory'
                    USING ERRCODE = '22004';
            END IF;
            IF pg_catalog.char_length(p_idempotency_key) < 1
               OR pg_catalog.char_length(p_idempotency_key) > 200 THEN
                RAISE EXCEPTION 'DB-C03: idempotency_key length must be 1..200'
                    USING ERRCODE = '22023';
            END IF;
            IF pg_catalog.jsonb_typeof(p_payload_jsonb) <> 'object'
               OR pg_catalog.octet_length(p_payload_jsonb::text) > 65536 THEN
                RAISE EXCEPTION 'DB-C03: payload_jsonb must be JSON object <= 65536 bytes'
                    USING ERRCODE = '22023';
            END IF;
            IF p_expected_canonical_sha256 IS NOT NULL
               AND p_expected_canonical_sha256 !~ '^[0-9a-f]{64}$' THEN
                RAISE EXCEPTION 'DB-C03: expected canonical SHA-256 must be 64 hex chars'
                    USING ERRCODE = '22023';
            END IF;
            IF v_oid IS NULL OR v_uid IS NULL THEN
                RAISE EXCEPTION 'DB-C04: Verified session context required'
                    USING ERRCODE = '42501';
            END IF;

            SELECT jtr.* INTO v_reg FROM operations.job_type_registry AS jtr
            WHERE jtr.job_type = p_job_type;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C04: Unknown job type %', p_job_type USING ERRCODE = '22023';
            END IF;
            v_kind := v_reg.request_kind;
            IF (v_reg.job_scope = 'factory' AND p_factory_id IS NULL)
               OR (v_reg.job_scope = 'organization' AND p_factory_id IS NOT NULL) THEN
                RAISE EXCEPTION 'DB-C04: Job type % scope mismatch', p_job_type
                    USING ERRCODE = '22023';
            END IF;
            IF NOT COALESCE(
                operations._actor_job_authority(v_oid, p_factory_id, v_uid, p_job_type), FALSE
            ) THEN
                RAISE EXCEPTION 'DB-C04: Actor lacks job-type capability set for %', p_job_type
                    USING ERRCODE = '42501';
            END IF;

            IF (v_kind <> 'ml_training' AND p_training_run_id IS NOT NULL)
               OR (v_kind NOT IN (
                   'ml_prediction', 'integrated_cei', 'dataset_validation', 'record_lineage_sync'
               ) AND p_dataset_revision_id IS NOT NULL)
               OR (v_kind NOT IN ('ml_prediction', 'integrated_cei')
                   AND (p_engineered_revision_id IS NOT NULL OR p_model_version_id IS NOT NULL))
               OR (v_kind NOT IN ('financial_valuation', 'monitoring_reconciliation')
                   AND p_prediction_id IS NOT NULL)
               OR (v_kind NOT IN (
                   'financial_valuation', 'financial_reconciliation', 'integrated_cei'
               ) AND (p_price_id IS NOT NULL OR p_tariff_id IS NOT NULL))
               OR (v_kind NOT IN ('optimization', 'integrated_cei')
                   AND (p_opt_request_id IS NOT NULL OR p_scenario_id IS NOT NULL))
               OR (v_kind <> 'integrated_cei' AND p_workflow_id IS NOT NULL)
               OR (v_kind <> 'observation_verification' AND p_submission_batch_id IS NOT NULL)
               OR (v_kind NOT IN ('financial_reconciliation', 'monitoring_reconciliation')
                   AND p_measurement_revision_id IS NOT NULL)
               OR (v_kind <> 'financial_reconciliation'
                   AND p_supersedes_outcome_id IS NOT NULL) THEN
                RAISE EXCEPTION 'DB-C01: Extraneous reference supplied for kind %', v_kind
                    USING ERRCODE = '22023';
            END IF;

            IF v_kind = 'ml_training' THEN
                IF p_training_run_id IS NULL THEN
                    RAISE EXCEPTION 'DB-C01: ml_training requires training_run_id'
                        USING ERRCODE = '22004';
                END IF;
                SELECT tr.* INTO v_row FROM ml.training_runs AS tr
                WHERE tr.organization_id = v_oid AND tr.factory_id = p_factory_id
                  AND tr.training_run_id = p_training_run_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Training run outside tenant/factory scope'
                        USING ERRCODE = '42501';
                END IF;
                v_tr := v_row.training_run_id; v_tr_status := v_row.status;
                v_rev := v_row.dataset_revision_id;
                v_sector := v_row.sector_code; v_process := v_row.process_code;
                v_task := v_row.task_id;

            ELSIF v_kind IN ('ml_prediction', 'integrated_cei') THEN
                IF p_model_version_id IS NULL OR p_dataset_revision_id IS NULL
                   OR p_engineered_revision_id IS NULL THEN
                    RAISE EXCEPTION 'DB-C01: % requires model, req rev, eng rev', v_kind
                        USING ERRCODE = '22004';
                END IF;
                SELECT mv.* INTO v_mvrow FROM ml.model_versions AS mv
                WHERE mv.organization_id = v_oid AND mv.factory_id = p_factory_id
                  AND mv.model_version_id = p_model_version_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Model version outside tenant/factory scope'
                        USING ERRCODE = '42501';
                END IF;
                IF v_mvrow.status <> 'evaluated' THEN
                    RAISE EXCEPTION 'DB-C01: Model version must be evaluated (got %)',
                        v_mvrow.status USING ERRCODE = '55000';
                END IF;
                SELECT ds.sector_code, ds.process_code, ds.task_id, dr.contract_sha256
                INTO v_rev_ds
                FROM industrial.dataset_revisions AS dr
                JOIN industrial.datasets AS ds ON ds.organization_id = dr.organization_id
                  AND ds.factory_id = dr.factory_id AND ds.dataset_id = dr.dataset_id
                WHERE dr.organization_id = v_oid AND dr.factory_id = p_factory_id
                  AND dr.revision_id = p_dataset_revision_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Request dataset revision outside scope'
                        USING ERRCODE = '42501';
                END IF;
                SELECT ds.sector_code, ds.process_code, ds.task_id, dr.contract_sha256
                INTO v_eng_ds
                FROM industrial.dataset_revisions AS dr
                JOIN industrial.datasets AS ds ON ds.organization_id = dr.organization_id
                  AND ds.factory_id = dr.factory_id AND ds.dataset_id = dr.dataset_id
                WHERE dr.organization_id = v_oid AND dr.factory_id = p_factory_id
                  AND dr.revision_id = p_engineered_revision_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Engineered dataset revision outside scope'
                        USING ERRCODE = '42501';
                END IF;
                IF v_rev_ds.sector_code IS DISTINCT FROM v_mvrow.sector_code
                   OR v_rev_ds.process_code IS DISTINCT FROM v_mvrow.process_code
                   OR v_rev_ds.task_id IS DISTINCT FROM v_mvrow.task_id
                   OR v_eng_ds.sector_code IS DISTINCT FROM v_mvrow.sector_code
                   OR v_eng_ds.process_code IS DISTINCT FROM v_mvrow.process_code
                   OR v_eng_ds.task_id IS DISTINCT FROM v_mvrow.task_id
                   OR v_rev_ds.contract_sha256 IS DISTINCT FROM v_mvrow.contract_sha256
                   OR v_eng_ds.contract_sha256 IS DISTINCT FROM v_mvrow.contract_sha256 THEN
                    RAISE EXCEPTION 'DB-D01: Dataset revision & model task compatibility mismatch'
                        USING ERRCODE = '22023';
                END IF;
                v_model := v_mvrow.model_version_id;
                v_rev := p_dataset_revision_id;
                v_eng := p_engineered_revision_id;
                v_sector := v_mvrow.sector_code;
                v_process := v_mvrow.process_code;
                v_task := v_mvrow.task_id;

                IF v_kind = 'integrated_cei' THEN
                    IF p_workflow_id IS NULL OR p_opt_request_id IS NULL OR p_scenario_id IS NULL
                       OR (p_price_id IS NULL AND p_tariff_id IS NULL) THEN
                        RAISE EXCEPTION 'DB-C01: integrated_cei missing required dependencies'
                            USING ERRCODE = '22004';
                    END IF;
                    SELECT wf.* INTO v_row FROM integration.integrated_workflows AS wf
                    WHERE wf.organization_id = v_oid AND wf.factory_id = p_factory_id
                      AND wf.workflow_id = p_workflow_id;
                    IF NOT FOUND THEN
                        RAISE EXCEPTION 'DB-C01: Integrated workflow outside scope'
                            USING ERRCODE = '42501';
                    END IF;
                    IF v_row.sector_code IS DISTINCT FROM v_mvrow.sector_code
                       OR v_row.process_code IS DISTINCT FROM v_mvrow.process_code THEN
                        RAISE EXCEPTION 'DB-D01: Workflow & model sector/process mismatch'
                            USING ERRCODE = '22023';
                    END IF;
                    v_wf := v_row.workflow_id; v_wf_status := v_row.status;
                END IF;

            ELSIF v_kind = 'financial_valuation' THEN
                IF p_prediction_id IS NULL OR (p_price_id IS NULL AND p_tariff_id IS NULL) THEN
                    RAISE EXCEPTION 'DB-C01: financial_valuation requires pred & rate'
                        USING ERRCODE = '22004';
                END IF;
                SELECT pe.* INTO v_row FROM ml.prediction_executions AS pe
                WHERE pe.organization_id = v_oid AND pe.factory_id = p_factory_id
                  AND pe.prediction_id = p_prediction_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Prediction outside scope' USING ERRCODE = '42501';
                END IF;
                v_pred := v_row.prediction_id; v_sector := v_row.sector_code;
                v_process := v_row.process_code; v_task := v_row.task_id;

            ELSIF v_kind = 'financial_reconciliation' THEN
                IF p_measurement_revision_id IS NULL
                   OR (p_price_id IS NULL AND p_tariff_id IS NULL) THEN
                    RAISE EXCEPTION 'OBS-01: financial_reconciliation requires rev & rate'
                        USING ERRCODE = '22004';
                END IF;
                SELECT ds.sector_code, ds.process_code, ds.task_id INTO v_row
                FROM industrial.dataset_revisions AS dr
                JOIN industrial.datasets AS ds ON ds.organization_id = dr.organization_id
                  AND ds.factory_id = dr.factory_id AND ds.dataset_id = dr.dataset_id
                WHERE dr.organization_id = v_oid AND dr.factory_id = p_factory_id
                  AND dr.revision_id = p_measurement_revision_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'OBS-01: Measurement revision outside scope'
                        USING ERRCODE = '42501';
                END IF;
                IF p_supersedes_outcome_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM analytics.observed_financial_outcomes AS ofo
                    WHERE ofo.organization_id = v_oid AND ofo.factory_id = p_factory_id
                      AND ofo.observed_outcome_id = p_supersedes_outcome_id
                ) THEN
                    RAISE EXCEPTION 'OBS-01: Superseding target outcome outside scope'
                        USING ERRCODE = '42501';
                END IF;
                v_mrev := p_measurement_revision_id;
                v_sofo := p_supersedes_outcome_id;
                v_sector := v_row.sector_code;
                v_process := v_row.process_code;
                v_task := v_row.task_id;

            ELSIF v_kind = 'monitoring_reconciliation' THEN
                IF p_prediction_id IS NULL OR p_measurement_revision_id IS NULL THEN
                    RAISE EXCEPTION 'OBS-01: monitoring_reconciliation requires pred & rev'
                        USING ERRCODE = '22004';
                END IF;
                SELECT pe.* INTO v_row FROM ml.prediction_executions AS pe
                WHERE pe.organization_id = v_oid AND pe.factory_id = p_factory_id
                  AND pe.prediction_id = p_prediction_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'OBS-01: Prediction outside scope' USING ERRCODE = '42501';
                END IF;
                SELECT ds.sector_code, ds.process_code, ds.task_id, dr.contract_sha256
                INTO v_rev_ds
                FROM industrial.dataset_revisions AS dr
                JOIN industrial.datasets AS ds ON ds.organization_id = dr.organization_id
                  AND ds.factory_id = dr.factory_id AND ds.dataset_id = dr.dataset_id
                WHERE dr.organization_id = v_oid AND dr.factory_id = p_factory_id
                  AND dr.revision_id = p_measurement_revision_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'OBS-01: Measurement revision outside scope'
                        USING ERRCODE = '42501';
                END IF;
                IF v_rev_ds.sector_code IS DISTINCT FROM v_row.sector_code
                   OR v_rev_ds.process_code IS DISTINCT FROM v_row.process_code
                   OR v_rev_ds.task_id IS DISTINCT FROM v_row.task_id THEN
                    RAISE EXCEPTION 'OBS-01: Monitoring revision & prediction task mismatch'
                        USING ERRCODE = '22023';
                END IF;
                v_pred := v_row.prediction_id; v_mrev := p_measurement_revision_id;
                v_sector := v_row.sector_code; v_process := v_row.process_code;
                v_task := v_row.task_id;

            ELSIF v_kind = 'optimization' THEN
                IF p_opt_request_id IS NULL OR p_scenario_id IS NULL THEN
                    RAISE EXCEPTION 'DB-C01: optimization requires opt_request & scenario'
                        USING ERRCODE = '22004';
                END IF;

            ELSIF v_kind IN ('dataset_validation', 'record_lineage_sync') THEN
                IF p_dataset_revision_id IS NULL THEN
                    RAISE EXCEPTION 'DB-I02: % requires dataset_revision_id', v_kind
                        USING ERRCODE = '22004';
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM industrial.dataset_revisions AS dr
                    WHERE dr.organization_id = v_oid AND dr.factory_id = p_factory_id
                      AND dr.revision_id = p_dataset_revision_id
                ) THEN
                    RAISE EXCEPTION 'DB-C01: Dataset revision outside scope'
                        USING ERRCODE = '42501';
                END IF;
                v_rev := p_dataset_revision_id;

            ELSIF v_kind = 'observation_verification' THEN
                IF p_submission_batch_id IS NULL THEN
                    RAISE EXCEPTION 'DB-I02: observation_verification requires batch id'
                        USING ERRCODE = '22004';
                END IF;
                IF NOT EXISTS (
                    SELECT 1 FROM industrial.submitted_observation_batches AS sb
                    WHERE sb.organization_id = v_oid AND sb.factory_id = p_factory_id
                      AND sb.submission_batch_id = p_submission_batch_id
                ) THEN
                    RAISE EXCEPTION 'DB-I02: Observation batch outside scope'
                        USING ERRCODE = '42501';
                END IF;
                v_sob := p_submission_batch_id;
            END IF;

            IF v_kind IN ('optimization', 'integrated_cei') THEN
                SELECT orq.* INTO v_orqrow FROM optimization.optimization_requests AS orq
                WHERE orq.organization_id = v_oid AND orq.factory_id = p_factory_id
                  AND orq.opt_request_id = p_opt_request_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Optimization request outside scope'
                        USING ERRCODE = '42501';
                END IF;
                SELECT s.* INTO v_row FROM optimization.optimization_scenarios AS s
                WHERE s.organization_id = v_oid AND s.factory_id = p_factory_id
                  AND s.scenario_id = p_scenario_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'DB-C01: Optimization scenario outside scope'
                        USING ERRCODE = '42501';
                END IF;
                IF v_row.opt_request_id IS DISTINCT FROM p_opt_request_id THEN
                    RAISE EXCEPTION 'DB-C01: Scenario does not belong to opt request'
                        USING ERRCODE = '22023';
                END IF;
                v_orq := v_orqrow.opt_request_id; v_scen := p_scenario_id;
                v_optype := v_orqrow.operation_type;
                IF v_kind = 'optimization' THEN
                    v_sector := v_orqrow.sector_code; v_process := v_orqrow.process_code;
                    v_task := v_orqrow.task_id;
                ELSIF v_orqrow.sector_code IS DISTINCT FROM v_sector
                      OR v_orqrow.process_code IS DISTINCT FROM v_process THEN
                    RAISE EXCEPTION 'DB-D01: Optimization & CEI workflow mismatch'
                        USING ERRCODE = '22023';
                END IF;
            END IF;

            IF v_kind IN ('financial_valuation', 'financial_reconciliation', 'integrated_cei') THEN
                IF p_price_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM analytics.approved_material_prices AS amp
                    WHERE amp.organization_id = v_oid AND amp.factory_id = p_factory_id
                      AND amp.price_id = p_price_id
                ) THEN
                    RAISE EXCEPTION 'DB-C01: Approved price outside scope'
                        USING ERRCODE = '42501';
                END IF;
                IF p_tariff_id IS NOT NULL AND NOT EXISTS (
                    SELECT 1 FROM analytics.approved_energy_tariffs AS aet
                    WHERE aet.organization_id = v_oid AND aet.factory_id = p_factory_id
                      AND aet.tariff_id = p_tariff_id
                ) THEN
                    RAISE EXCEPTION 'DB-C01: Approved tariff outside scope'
                        USING ERRCODE = '42501';
                END IF;
                v_price := p_price_id; v_tariff := p_tariff_id;
            END IF;

            v_payload_sha := pg_catalog.encode(
                extensions.digest(pg_catalog.convert_to(p_payload_jsonb::text, 'UTF8'), 'sha256'),
                'hex'
            );
            v_canon := pg_catalog.encode(
                extensions.digest(
                    pg_catalog.convert_to(
                        pg_catalog.concat_ws(
                            '|', 'taqamind.job_request.v2', v_oid::text,
                            COALESCE(p_factory_id::text, '-'), p_job_type, v_kind,
                            COALESCE(v_tr::text, '-'), COALESCE(v_rev::text, '-'),
                            COALESCE(v_eng::text, '-'), COALESCE(v_model::text, '-'),
                            COALESCE(v_pred::text, '-'), COALESCE(v_price::text, '-'),
                            COALESCE(v_tariff::text, '-'), COALESCE(v_orq::text, '-'),
                            COALESCE(v_scen::text, '-'), COALESCE(v_optype, '-'),
                            COALESCE(v_wf::text, '-'), COALESCE(v_sob::text, '-'),
                            COALESCE(v_mrev::text, '-'), COALESCE(v_sofo::text, '-'),
                            v_payload_sha
                        ),
                        'UTF8'
                    ),
                    'sha256'
                ),
                'hex'
            );

            IF p_expected_canonical_sha256 IS NOT NULL
               AND p_expected_canonical_sha256 IS DISTINCT FROM v_canon THEN
                RAISE EXCEPTION 'DB-C03: Canonical SHA-256 mismatch' USING ERRCODE = '22023';
            END IF;

            PERFORM pg_catalog.pg_advisory_xact_lock(
                pg_catalog.hashtextextended(
                    pg_catalog.concat_ws(
                        '|', 'taqamind.job_idem', v_oid::text,
                        COALESCE(p_factory_id::text, '-'), v_uid::text, p_job_type,
                        p_idempotency_key
                    ),
                    0
                )
            );

            SELECT dj.job_id AS ex_job_id, dj.status AS ex_status,
                   b.canonical_request_sha256 AS ex_canon
            INTO v_existing
            FROM operations.durable_jobs AS dj
            JOIN operations.job_request_bindings AS b
              ON b.organization_id = dj.organization_id AND b.job_id = dj.job_id
            WHERE dj.organization_id = v_oid
              AND dj.factory_id IS NOT DISTINCT FROM p_factory_id
              AND dj.requested_by_user_id = v_uid
              AND dj.job_type = p_job_type
              AND dj.idempotency_key = p_idempotency_key;

            IF FOUND THEN
                IF v_existing.ex_canon IS DISTINCT FROM v_canon THEN
                    RAISE EXCEPTION 'DB-C03: Conflicting replay for idempotency_key'
                        USING ERRCODE = '23505';
                END IF;
                job_id := v_existing.ex_job_id;
                status := v_existing.ex_status;
                replayed := TRUE;
                canonical_request_sha256 := v_canon;
                RETURN NEXT;
                RETURN;
            END IF;

            IF v_kind = 'ml_training' AND v_tr_status IN ('succeeded', 'failed', 'cancelled') THEN
                RAISE EXCEPTION 'DB-C01: Training run is terminal (%)', v_tr_status
                    USING ERRCODE = '55000';
            END IF;
            IF v_kind = 'integrated_cei' AND v_wf_status <> 'pending' THEN
                RAISE EXCEPTION 'DB-C01: Integrated workflow must be pending (got %)',
                    v_wf_status USING ERRCODE = '55000';
            END IF;

            INSERT INTO operations.tenant_resource_quotas (organization_id)
            VALUES (v_oid)
            ON CONFLICT (organization_id) DO NOTHING;

            SELECT r.role_code INTO v_role_code
            FROM identity.organization_memberships AS m
            JOIN identity.roles AS r
              ON r.organization_id = m.organization_id AND r.role_id = m.role_id
            WHERE m.organization_id = v_oid AND m.user_id = v_uid;

            INSERT INTO operations.durable_jobs (
                organization_id, factory_id, job_type, requested_by_user_id, auth_scope_jsonb,
                status, priority, idempotency_key, payload_sha256, payload_jsonb,
                deadline_at, available_at, created_at, updated_at
            ) VALUES (
                v_oid, p_factory_id, p_job_type, v_uid,
                pg_catalog.jsonb_build_object(
                    'role_code', v_role_code, 'factory_id', p_factory_id, 'request_kind', v_kind
                ),
                'queued', COALESCE(p_priority, 100::smallint), p_idempotency_key,
                v_payload_sha, p_payload_jsonb,
                v_now + pg_catalog.make_interval(
                    secs => GREATEST(10, COALESCE(p_deadline_seconds, 3600))
                ),
                v_now, v_now, v_now
            )
            RETURNING operations.durable_jobs.job_id, operations.durable_jobs.status
            INTO v_new_job, v_new_status;

            INSERT INTO operations.job_request_bindings (
                organization_id, factory_id, job_id, job_type, request_kind, requested_by_user_id,
                sector_code, process_code, task_id, training_run_id, dataset_revision_id,
                engineered_revision_id, model_version_id, prediction_id, price_id, tariff_id,
                opt_request_id, scenario_id, operation_type, workflow_id,
                submission_batch_id, measurement_revision_id, supersedes_outcome_id,
                expected_result_kinds, payload_sha256, canonical_request_sha256, created_at
            ) VALUES (
                v_oid, p_factory_id, v_new_job, p_job_type, v_kind, v_uid,
                v_sector, v_process, v_task, v_tr, v_rev, v_eng,
                v_model, v_pred, v_price, v_tariff, v_orq, v_scen, v_optype, v_wf,
                v_sob, v_mrev, v_sofo,
                v_reg.expected_result_kinds, v_payload_sha, v_canon, v_now
            );

            job_id := v_new_job;
            status := v_new_status;
            replayed := FALSE;
            canonical_request_sha256 := v_canon;
            RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.claim_next_durable_job(
            p_worker_id TEXT,
            p_lease_seconds INTEGER DEFAULT 120
        )
        RETURNS TABLE (
            job_id BIGINT, organization_id UUID, factory_id UUID, requested_by_user_id UUID,
            job_type TEXT, payload_jsonb JSONB, fencing_token BIGINT, attempt_count SMALLINT,
            lease_expires_at TIMESTAMPTZ
        )
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_lease_until TIMESTAMPTZ;
            v_cand_org UUID;
            v_quota RECORD;
            v_live_leases INTEGER;
            v_job RECORD;
        BEGIN
            IF p_worker_id IS NULL OR pg_catalog.char_length(pg_catalog.btrim(p_worker_id)) < 1
               OR pg_catalog.char_length(p_worker_id) > 200 THEN
                RAISE EXCEPTION 'DB-C04: Non-blank worker_id required' USING ERRCODE = '22004';
            END IF;

            FOR v_cand_org IN
                SELECT DISTINCT ON (dj.organization_id) dj.organization_id
                FROM operations.durable_jobs AS dj
                WHERE dj.status IN ('queued', 'failed_retryable')
                  AND dj.available_at <= v_now
                  AND dj.cancel_requested_at IS NULL
                  AND dj.deadline_at > v_now
                ORDER BY dj.organization_id, dj.priority ASC, dj.available_at ASC
            LOOP
                SELECT * INTO v_quota FROM operations.tenant_resource_quotas AS trq
                WHERE trq.organization_id = v_cand_org FOR UPDATE SKIP LOCKED;
                IF NOT FOUND THEN
                    CONTINUE;
                END IF;

                v_now := pg_catalog.clock_timestamp();
                v_lease_until := v_now + pg_catalog.make_interval(
                    secs => GREATEST(1, COALESCE(p_lease_seconds, 120))
                );

                SELECT COUNT(*)::integer INTO v_live_leases
                FROM operations.durable_jobs AS adj
                WHERE adj.organization_id = v_cand_org
                  AND adj.status IN ('leased', 'running')
                  AND adj.lease_expires_at > v_now;

                UPDATE operations.tenant_resource_quotas
                SET active_leased_jobs = v_live_leases, updated_at = v_now
                WHERE operations.tenant_resource_quotas.organization_id = v_cand_org;

                IF v_live_leases >= v_quota.max_concurrent_jobs THEN
                    CONTINUE;
                END IF;

                LOOP
                    SELECT dj.* INTO v_job FROM operations.durable_jobs AS dj
                    WHERE dj.organization_id = v_cand_org
                      AND dj.status IN ('queued', 'failed_retryable')
                      AND dj.available_at <= v_now
                      AND dj.cancel_requested_at IS NULL
                      AND dj.deadline_at > v_now
                    ORDER BY dj.priority ASC, dj.available_at ASC, dj.job_id ASC
                    FOR UPDATE SKIP LOCKED LIMIT 1;
                    EXIT WHEN NOT FOUND;

                    IF NOT COALESCE(
                        operations._actor_job_authority(
                            v_job.organization_id, v_job.factory_id,
                            v_job.requested_by_user_id, v_job.job_type
                        ),
                        FALSE
                    ) THEN
                        UPDATE operations.durable_jobs AS dj
                        SET status = 'cancelled', cancel_requested_at = v_now,
                            locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
                        WHERE dj.job_id = v_job.job_id;
                        INSERT INTO operations.durable_job_attempts (
                            organization_id, factory_id, job_id, attempt_number, fencing_token,
                            worker_id, outcome_status, error_class, started_at, finished_at
                        ) VALUES (
                            v_job.organization_id, v_job.factory_id, v_job.job_id,
                            GREATEST(1, v_job.attempt_count), GREATEST(1, v_job.fencing_token),
                            p_worker_id, 'permission_revoked', 'SubmitterAuthorityRevoked',
                            v_now, v_now
                        );
                        CONTINUE;
                    END IF;

                    UPDATE operations.tenant_resource_quotas
                    SET active_leased_jobs = v_live_leases + 1, updated_at = v_now
                    WHERE operations.tenant_resource_quotas.organization_id = v_cand_org;

                    UPDATE operations.durable_jobs AS dj
                    SET status = 'leased',
                        fencing_token = dj.fencing_token + 1,
                        attempt_count = dj.attempt_count + 1,
                        locked_by_worker_id = p_worker_id,
                        lease_expires_at = LEAST(v_lease_until, v_job.deadline_at),
                        updated_at = v_now
                    WHERE dj.job_id = v_job.job_id
                    RETURNING dj.job_id, dj.organization_id, dj.factory_id,
                        dj.requested_by_user_id, dj.job_type, dj.payload_jsonb,
                        dj.fencing_token, dj.attempt_count, dj.lease_expires_at
                    INTO job_id, organization_id, factory_id, requested_by_user_id,
                        job_type, payload_jsonb, fencing_token, attempt_count, lease_expires_at;

                    INSERT INTO operations.durable_job_attempts (
                        organization_id, factory_id, job_id, attempt_number, fencing_token,
                        worker_id, outcome_status, started_at
                    ) VALUES (
                        organization_id, factory_id, job_id, attempt_count, fencing_token,
                        p_worker_id, 'leased', v_now
                    );

                    RETURN NEXT;
                    RETURN;
                END LOOP;
            END LOOP;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.get_job_request_binding(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT
        )
        RETURNS SETOF operations.job_request_bindings
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_dj RECORD;
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL THEN
                RAISE EXCEPTION 'DB-C04: job_id, fencing_token, worker_id mandatory'
                    USING ERRCODE = '22004';
            END IF;
            SELECT dj.* INTO v_dj FROM operations.durable_jobs AS dj WHERE dj.job_id = p_job_id;
            IF NOT FOUND OR COALESCE(
                v_dj.status NOT IN ('leased', 'running')
                OR v_dj.fencing_token IS DISTINCT FROM p_fencing_token
                OR v_dj.locked_by_worker_id IS DISTINCT FROM p_worker_id
                OR v_dj.lease_expires_at <= v_now,
                TRUE
            ) THEN
                RAISE EXCEPTION 'DB-C01: Caller lacks active lease for job %', p_job_id
                    USING ERRCODE = '55000';
            END IF;
            RETURN QUERY
            SELECT b.* FROM operations.job_request_bindings AS b
            WHERE b.organization_id = v_dj.organization_id AND b.job_id = p_job_id;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.heartbeat_durable_job(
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
            PERFORM 1 FROM operations.tenant_resource_quotas WHERE organization_id = v_oid
            FOR UPDATE;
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
        """
        CREATE FUNCTION operations.request_cancel_durable_job(p_job_id BIGINT)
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

            PERFORM 1 FROM operations.tenant_resource_quotas WHERE organization_id = v_oid
            FOR UPDATE;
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
        """
        CREATE FUNCTION operations.complete_durable_job(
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
            PERFORM 1 FROM operations.tenant_resource_quotas WHERE organization_id = v_oid
            FOR UPDATE;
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

    op.execute(
        """
        CREATE FUNCTION operations.begin_job_finalization(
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
            IF p_fencing_token <= 0 OR p_result_manifest_sha256 !~ '^[0-9a-f]{64}$'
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
            PERFORM 1 FROM operations.tenant_resource_quotas AS trq
            WHERE trq.organization_id = v_oid FOR UPDATE;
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
        """
        CREATE FUNCTION operations.commit_job_finalization(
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

            PERFORM 1 FROM operations.tenant_resource_quotas AS trq
            WHERE trq.organization_id = v_fin.organization_id FOR UPDATE;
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

            -- DB-D02: Synchronize training_runs / integrated_workflows atomically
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
        """
        CREATE FUNCTION operations.enforce_finalization_committed() RETURNS TRIGGER
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM operations.job_finalizations AS f
                WHERE f.organization_id = NEW.organization_id AND f.job_id = NEW.job_id
                  AND f.fencing_token = NEW.fencing_token AND f.state = 'committed'
            ) THEN
                RAISE EXCEPTION 'DB-C02: Finalization for job % (fence %) uncommitted',
                    NEW.job_id, NEW.fencing_token USING ERRCODE = '55000';
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.enforce_publication_finalized() RETURNS TRIGGER
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = ''
        AS $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM operations.job_finalizations AS f
                WHERE f.organization_id = NEW.organization_id AND f.job_id = NEW.source_job_id
                  AND f.fencing_token = NEW.published_fencing_token AND f.state = 'committed'
            ) THEN
                RAISE EXCEPTION 'DB-C02: Row in %.% lacks committed finalization (job %)',
                    TG_TABLE_SCHEMA, TG_TABLE_NAME, NEW.source_job_id USING ERRCODE = '55000';
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.reclaim_expired_durable_jobs(
            p_max_batch INTEGER DEFAULT 100
        ) RETURNS INTEGER
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_now TIMESTAMPTZ := pg_catalog.clock_timestamp();
            v_cand_org UUID;
            v_rec RECORD;
            v_bind RECORD;
            v_reclaimed INTEGER := 0;
            v_limit INTEGER := GREATEST(1, COALESCE(p_max_batch, 100));
            v_target TEXT;
            v_revoked BOOLEAN;
        BEGIN
            FOR v_cand_org IN
                SELECT DISTINCT dj.organization_id FROM operations.durable_jobs AS dj
                WHERE (dj.status IN ('leased', 'running') AND dj.lease_expires_at <= v_now)
                   OR (dj.status IN ('queued', 'failed_retryable')
                       AND (dj.deadline_at <= v_now OR dj.cancel_requested_at IS NOT NULL))
                ORDER BY dj.organization_id
            LOOP
                EXIT WHEN v_reclaimed >= v_limit;
                PERFORM 1 FROM operations.tenant_resource_quotas AS trq
                WHERE trq.organization_id = v_cand_org FOR UPDATE SKIP LOCKED;
                IF NOT FOUND THEN CONTINUE; END IF;
                v_now := pg_catalog.clock_timestamp();

                FOR v_rec IN
                    SELECT dj.job_id, dj.organization_id, dj.factory_id, dj.attempt_count,
                           dj.max_attempts, dj.fencing_token, dj.locked_by_worker_id,
                           dj.requested_by_user_id, dj.job_type, dj.deadline_at,
                           dj.cancel_requested_at, dj.status
                    FROM operations.durable_jobs AS dj
                    WHERE dj.organization_id = v_cand_org AND (
                        (dj.status IN ('leased', 'running') AND dj.lease_expires_at <= v_now)
                        OR (dj.status IN ('queued', 'failed_retryable')
                            AND (dj.deadline_at <= v_now OR dj.cancel_requested_at IS NOT NULL))
                    )
                    ORDER BY dj.job_id ASC
                    FOR UPDATE OF dj SKIP LOCKED LIMIT (v_limit - v_reclaimed)
                LOOP
                    v_revoked := FALSE;
                    IF v_rec.cancel_requested_at IS NOT NULL THEN
                        v_target := 'cancelled';
                    ELSIF v_rec.deadline_at <= v_now
                          OR v_rec.attempt_count >= v_rec.max_attempts THEN
                        v_target := 'dead_lettered';
                    ELSIF NOT COALESCE(
                        operations._actor_job_authority(
                            v_rec.organization_id, v_rec.factory_id,
                            v_rec.requested_by_user_id, v_rec.job_type
                        ),
                        FALSE
                    ) THEN
                        v_target := 'cancelled';
                        v_revoked := TRUE;
                    ELSE
                        v_target := 'failed_retryable';
                    END IF;

                    UPDATE operations.durable_jobs AS dj
                    SET status = v_target, available_at = v_now,
                        cancel_requested_at = CASE WHEN v_revoked THEN v_now
                                                   ELSE dj.cancel_requested_at END,
                        locked_by_worker_id = NULL, lease_expires_at = NULL, updated_at = v_now
                    WHERE dj.job_id = v_rec.job_id;

                    IF v_target IN ('dead_lettered', 'cancelled') THEN
                        SELECT b.* INTO v_bind FROM operations.job_request_bindings AS b
                        WHERE b.organization_id = v_rec.organization_id AND b.job_id = v_rec.job_id;
                        IF v_bind.training_run_id IS NOT NULL THEN
                            UPDATE ml.training_runs
                            SET status = CASE WHEN v_target = 'cancelled' THEN 'cancelled'
                                              ELSE 'failed' END,
                                finished_at = v_now
                            WHERE organization_id = v_rec.organization_id
                              AND factory_id = v_bind.factory_id
                              AND training_run_id = v_bind.training_run_id
                              AND status IN ('queued', 'running');
                        END IF;
                        IF v_bind.workflow_id IS NOT NULL THEN
                            UPDATE integration.integrated_workflows
                            SET status = 'failed', completed_at = v_now
                            WHERE organization_id = v_rec.organization_id
                              AND factory_id = v_bind.factory_id
                              AND workflow_id = v_bind.workflow_id AND status = 'pending';
                        END IF;
                    END IF;

                    UPDATE operations.tenant_resource_quotas
                    SET active_leased_jobs = (
                            SELECT count(*)::integer FROM operations.durable_jobs AS active
                            WHERE active.organization_id = v_rec.organization_id
                              AND active.status IN ('leased', 'running')
                              AND active.lease_expires_at > v_now
                        ), updated_at = v_now
                    WHERE organization_id = v_rec.organization_id;

                    IF v_revoked THEN
                        INSERT INTO operations.durable_job_attempts (
                            organization_id, factory_id, job_id, attempt_number, fencing_token,
                            worker_id, outcome_status, error_class, started_at, finished_at
                        ) VALUES (
                            v_rec.organization_id, v_rec.factory_id, v_rec.job_id,
                            GREATEST(1, v_rec.attempt_count), GREATEST(1, v_rec.fencing_token),
                            COALESCE(v_rec.locked_by_worker_id, 'reaper'), 'permission_revoked',
                            'SubmitterAuthorityRevoked', v_now, v_now
                        );
                    END IF;
                    v_reclaimed := v_reclaimed + 1;
                END LOOP;
            END LOOP;
            RETURN v_reclaimed;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.fail_durable_job(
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
            PERFORM 1 FROM operations.tenant_resource_quotas WHERE organization_id = v_oid
            FOR UPDATE;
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
        """
        CREATE FUNCTION operations.submit_tenant_lifecycle_request(
            p_request_type TEXT, p_target_user_id UUID DEFAULT NULL,
            p_export_artifact_id UUID DEFAULT NULL
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_cap TEXT := CASE WHEN p_request_type = 'export' THEN 'tenant:export'
                               ELSE 'tenant:administer' END;
            v_lrid UUID;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, v_cap) THEN
                RAISE EXCEPTION 'Lifecycle request capability % denied', v_cap
                    USING ERRCODE = '42501';
            END IF;
            INSERT INTO operations.tenant_lifecycle_requests (
                organization_id, request_type, target_user_id, status,
                requested_by_user_id, export_artifact_id
            ) VALUES (
                v_oid, p_request_type, p_target_user_id, 'requested', v_uid, p_export_artifact_id
            ) RETURNING lifecycle_request_id INTO v_lrid;
            RETURN v_lrid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION operations.approve_tenant_lifecycle_request(
            p_lifecycle_request_id UUID, p_approve BOOLEAN
        ) RETURNS TEXT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_rec RECORD;
            v_new_status TEXT;
        BEGIN
            IF NOT identity.has_org_capability(v_oid, 'lifecycle:approve') THEN
                RAISE EXCEPTION 'Lifecycle approval privilege required' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_rec FROM operations.tenant_lifecycle_requests AS tlr
            WHERE tlr.organization_id = v_oid AND tlr.lifecycle_request_id = p_lifecycle_request_id
            FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Lifecycle request not found' USING ERRCODE = 'P0002';
            END IF;
            IF v_uid IS NULL OR v_uid = v_rec.requested_by_user_id THEN
                RAISE EXCEPTION 'Lifecycle approval requires a separate authorized actor'
                    USING ERRCODE = '42501';
            END IF;
            IF p_approve IS NULL THEN
                RAISE EXCEPTION 'Lifecycle approval decision is required' USING ERRCODE = '22004';
            END IF;
            IF v_rec.status NOT IN ('requested', 'blocked_legal_hold') THEN
                RAISE EXCEPTION 'Lifecycle request already decided' USING ERRCODE = '55000';
            END IF;
            IF p_approve AND EXISTS (
                SELECT 1 FROM identity.organizations
                WHERE organization_id = v_oid AND legal_hold_active = TRUE
            ) AND v_rec.request_type IN (
                'account_deletion', 'tenant_offboarding', 'legal_hold_release'
            ) THEN
                v_new_status := 'blocked_legal_hold';
            ELSE
                v_new_status := CASE WHEN p_approve THEN 'approved' ELSE 'rejected' END;
            END IF;
            UPDATE operations.tenant_lifecycle_requests
            SET status = v_new_status, approved_by_user_id = v_uid
            WHERE organization_id = v_oid AND lifecycle_request_id = p_lifecycle_request_id;
            RETURN v_new_status;
        END;
        $$
        """
    )

    for fn in (
        "_actor_job_authority(UUID, UUID, UUID, TEXT)",
        (
            "submit_durable_job(UUID, TEXT, TEXT, JSONB, UUID, UUID, UUID, UUID, UUID, "
            "UUID, UUID, UUID, UUID, UUID, UUID, UUID, UUID, TEXT, INTEGER, SMALLINT)"
        ),
        "claim_next_durable_job(TEXT, INTEGER)",
        "get_job_request_binding(BIGINT, BIGINT, TEXT)",
        "heartbeat_durable_job(BIGINT, BIGINT, TEXT, INTEGER)",
        "request_cancel_durable_job(BIGINT)",
        "complete_durable_job(BIGINT, BIGINT, TEXT, TEXT, UUID)",
        "begin_job_finalization(BIGINT, BIGINT, TEXT, TEXT)",
        "commit_job_finalization(BIGINT, BIGINT, TEXT)",
        "enforce_finalization_committed()",
        "enforce_publication_finalized()",
        "reclaim_expired_durable_jobs(INTEGER)",
        "fail_durable_job(BIGINT, BIGINT, TEXT, BOOLEAN, TEXT, TEXT)",
        "submit_tenant_lifecycle_request(TEXT, UUID, UUID)",
        "approve_tenant_lifecycle_request(UUID, BOOLEAN)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION operations.{fn} FROM PUBLIC")

    for fn in (
        (
            "submit_durable_job(UUID, TEXT, TEXT, JSONB, UUID, UUID, UUID, UUID, UUID, "
            "UUID, UUID, UUID, UUID, UUID, UUID, UUID, UUID, TEXT, INTEGER, SMALLINT)"
        ),
        "request_cancel_durable_job(BIGINT)",
        "submit_tenant_lifecycle_request(TEXT, UUID, UUID)",
        "approve_tenant_lifecycle_request(UUID, BOOLEAN)",
    ):
        op.execute(f"GRANT EXECUTE ON FUNCTION operations.{fn} TO taqamind_api")

    for fn in (
        "claim_next_durable_job(TEXT, INTEGER)",
        "get_job_request_binding(BIGINT, BIGINT, TEXT)",
        "heartbeat_durable_job(BIGINT, BIGINT, TEXT, INTEGER)",
        "complete_durable_job(BIGINT, BIGINT, TEXT, TEXT, UUID)",
        "begin_job_finalization(BIGINT, BIGINT, TEXT, TEXT)",
        "commit_job_finalization(BIGINT, BIGINT, TEXT)",
        "reclaim_expired_durable_jobs(INTEGER)",
        "fail_durable_job(BIGINT, BIGINT, TEXT, BOOLEAN, TEXT, TEXT)",
    ):
        op.execute(f"GRANT EXECUTE ON FUNCTION operations.{fn} TO taqamind_worker")

    op.execute(
        "GRANT EXECUTE ON FUNCTION operations.enforce_finalization_committed() TO taqamind_owner"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION operations.enforce_publication_finalized() TO taqamind_owner"
    )
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA operations FROM taqamind_job_broker")

    # =========================================================================
    # 10. Broker 5 Functions — Owned by taqamind_publication_broker
    # =========================================================================
    op.execute(
        "GRANT USAGE, CREATE ON SCHEMA ml, analytics, optimization, integration, industrial "
        "TO taqamind_publication_broker"
    )
    op.execute("SET LOCAL ROLE taqamind_publication_broker")

    op.execute(
        """
        CREATE FUNCTION ml._require_open_finalization(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT, p_result_kind TEXT
        )
        RETURNS SETOF operations.job_request_bindings
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_bind operations.job_request_bindings%ROWTYPE;
        BEGIN
            IF p_job_id IS NULL OR p_fencing_token IS NULL OR p_worker_id IS NULL
               OR p_result_kind IS NULL THEN
                RAISE EXCEPTION 'DB-C02/C04: job_id, fence, worker, result_kind mandatory'
                    USING ERRCODE = '22004';
            END IF;
            SELECT b.* INTO v_bind FROM operations.job_finalizations AS f
            JOIN operations.job_request_bindings AS b
              ON b.organization_id = f.organization_id AND b.job_id = f.job_id
            WHERE f.job_id = p_job_id AND f.fencing_token = p_fencing_token
              AND f.worker_id = p_worker_id AND f.state = 'open'
              AND f.xact_id = pg_catalog.pg_current_xact_id();
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C02: no_open_finalization_in_current_transaction (job %)',
                    p_job_id USING ERRCODE = '55000';
            END IF;
            IF NOT (p_result_kind = ANY (v_bind.expected_result_kinds)) THEN
                RAISE EXCEPTION 'DB-C01: Result kind % not in expected_result_kinds',
                    p_result_kind USING ERRCODE = '42501';
            END IF;
            RETURN NEXT v_bind;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION ml.publish_model_version(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_training_run_id UUID, p_model_artifact_id UUID, p_contract_sha256 TEXT,
            p_implementation_sha256 TEXT, p_preparation_semantic_sha256 TEXT,
            p_primary_metric_name TEXT, p_primary_metric_value NUMERIC,
            p_metrics_jsonb JSONB, p_previous_model_version_id UUID DEFAULT NULL
        )
        RETURNS TABLE (model_version_id UUID, version_number INTEGER)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_tr RECORD;
            v_next_ver INTEGER;
            v_mvid UUID;
            v_csha TEXT;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'model_version'
            );
            IF p_training_run_id IS DISTINCT FROM v_b.training_run_id THEN
                RAISE EXCEPTION 'DB-C01: Training run mismatch' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_tr FROM ml.training_runs AS tr
            WHERE tr.organization_id = v_b.organization_id AND tr.factory_id = v_b.factory_id
              AND tr.training_run_id = p_training_run_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C01: Training run outside scope' USING ERRCODE = '42501';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM industrial.dataset_revisions AS dr
                WHERE dr.organization_id = v_b.organization_id AND dr.factory_id = v_b.factory_id
                  AND dr.revision_id = v_tr.dataset_revision_id
                  AND dr.contract_sha256 = p_contract_sha256
            ) THEN
                RAISE EXCEPTION 'DB-D01: Model contract differs from its bound training revision'
                    USING ERRCODE = '22023';
            END IF;
            IF p_previous_model_version_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM ml.model_versions AS pmv
                WHERE pmv.organization_id = v_b.organization_id AND pmv.factory_id = v_b.factory_id
                  AND pmv.sector_code = v_b.sector_code AND pmv.process_code = v_b.process_code
                  AND pmv.task_id = v_b.task_id
                  AND pmv.model_version_id = p_previous_model_version_id
            ) THEN
                RAISE EXCEPTION 'DB-C01: Previous model outside bound task scope'
                    USING ERRCODE = '42501';
            END IF;

            SELECT COALESCE(MAX(mv.version_number), 0) + 1 INTO v_next_ver
            FROM ml.model_versions AS mv
            WHERE mv.organization_id = v_b.organization_id AND mv.factory_id = v_b.factory_id
              AND mv.sector_code = v_tr.sector_code AND mv.process_code = v_tr.process_code
              AND mv.task_id = v_tr.task_id;

            v_mvid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text, 'model_version'
            )))::uuid;

            INSERT INTO ml.model_versions (
                model_version_id, organization_id, factory_id, sector_code, process_code, task_id,
                version_number, training_run_id, training_dataset_revision_id, split_id,
                model_artifact_id, contract_sha256, implementation_sha256,
                preparation_semantic_sha256, status, primary_metric_name, primary_metric_value,
                metrics_jsonb, previous_model_version_id, source_job_id,
                published_by_worker_id, published_fencing_token
            ) VALUES (
                v_mvid, v_b.organization_id, v_b.factory_id, v_tr.sector_code, v_tr.process_code,
                v_tr.task_id, v_next_ver, p_training_run_id, v_tr.dataset_revision_id,
                v_tr.split_id, p_model_artifact_id, p_contract_sha256, p_implementation_sha256,
                p_preparation_semantic_sha256, 'evaluated', p_primary_metric_name,
                p_primary_metric_value, p_metrics_jsonb, p_previous_model_version_id,
                p_job_id, p_worker_id, p_fencing_token
            );

            v_csha := pg_catalog.encode(extensions.digest(pg_catalog.convert_to(
                pg_catalog.concat_ws(
                    '|', p_contract_sha256, p_implementation_sha256, p_preparation_semantic_sha256
                ),
                'UTF8'
            ), 'sha256'), 'hex');

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'model_version', v_mvid, v_csha
            );

            model_version_id := v_mvid; version_number := v_next_ver; RETURN NEXT;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION ml.publish_prediction_execution(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_model_version_id UUID, p_request_revision_id UUID, p_engineered_revision_id UUID,
            p_receipt_sha256 TEXT, p_payload_sha256 TEXT, p_canonical_payload_artifact_id UUID,
            p_is_synthetic_reference BOOLEAN, p_rows_jsonb JSONB
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_mv RECORD;
            v_pid UUID;
            v_row_count INTEGER;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'prediction_execution'
            );
            IF p_model_version_id IS DISTINCT FROM v_b.model_version_id
               OR p_request_revision_id IS DISTINCT FROM v_b.dataset_revision_id
               OR p_engineered_revision_id IS DISTINCT FROM v_b.engineered_revision_id THEN
                RAISE EXCEPTION 'DB-C01: Prediction dependency mismatch' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_mv FROM ml.model_versions AS mv
            WHERE mv.organization_id = v_b.organization_id AND mv.factory_id = v_b.factory_id
              AND mv.model_version_id = p_model_version_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-C01: Model outside factory scope' USING ERRCODE = '42501';
            END IF;

            v_row_count := pg_catalog.jsonb_array_length(COALESCE(p_rows_jsonb, '[]'::jsonb));
            v_pid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'prediction_execution'
            )))::uuid;

            INSERT INTO ml.prediction_executions (
                prediction_id, organization_id, factory_id, sector_code, process_code, task_id,
                model_version_id, request_revision_id, engineered_revision_id,
                issuer_id, receipt_sha256, payload_sha256, canonical_payload_artifact_id,
                is_synthetic_reference, row_count, source_job_id,
                published_by_worker_id, published_fencing_token
            ) VALUES (
                v_pid, v_b.organization_id, v_b.factory_id, v_mv.sector_code, v_mv.process_code,
                v_mv.task_id, p_model_version_id, p_request_revision_id, p_engineered_revision_id,
                p_worker_id, p_receipt_sha256, p_payload_sha256, p_canonical_payload_artifact_id,
                p_is_synthetic_reference, v_row_count, p_job_id, p_worker_id, p_fencing_token
            );

            INSERT INTO ml.prediction_rows_and_drift (
                organization_id, factory_id, prediction_id, row_position, observation_id,
                record_id, predicted_value, prediction_status, drift_score
            )
            SELECT
                v_b.organization_id, v_b.factory_id, v_pid,
                (r ->> 'row_position')::integer, r ->> 'observation_id', r ->> 'record_id',
                (r ->> 'predicted_value')::numeric(20, 6), r ->> 'prediction_status',
                NULLIF(r ->> 'drift_score', '')::numeric(12, 6)
            FROM pg_catalog.jsonb_array_elements(COALESCE(p_rows_jsonb, '[]'::jsonb)) AS r;

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'prediction_execution', v_pid, p_receipt_sha256
            );
            RETURN v_pid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION analytics.publish_indicative_financial_outcome(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_prediction_id UUID, p_platform_module TEXT, p_accounting_scope TEXT,
            p_price_id UUID, p_tariff_id UUID, p_currency_code TEXT,
            p_indicative_amount NUMERIC, p_is_synthetic_reference BOOLEAN,
            p_canonical_evidence_artifact_id UUID, p_evidence_sha256 TEXT, p_as_of TIMESTAMPTZ
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_oid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'indicative_financial_outcome'
            );
            IF v_b.prediction_id IS NOT NULL THEN
                IF p_prediction_id IS DISTINCT FROM v_b.prediction_id THEN
                    RAISE EXCEPTION 'DB-C01: Prediction mismatch' USING ERRCODE = '42501';
                END IF;
            ELSE
                IF p_prediction_id IS NULL OR NOT EXISTS (
                    SELECT 1 FROM operations.job_finalization_results AS jfr
                    WHERE jfr.organization_id = v_b.organization_id AND jfr.job_id = p_job_id
                      AND jfr.fencing_token = p_fencing_token
                      AND jfr.result_kind = 'prediction_execution'
                      AND jfr.result_id = p_prediction_id
                ) THEN
                    RAISE EXCEPTION 'DB-C01: Prediction missing in active CEI finalization'
                        USING ERRCODE = '42501';
                END IF;
            END IF;
            IF p_price_id IS DISTINCT FROM v_b.price_id
               OR p_tariff_id IS DISTINCT FROM v_b.tariff_id THEN
                RAISE EXCEPTION 'DB-C01: Approved price/tariff mismatch' USING ERRCODE = '42501';
            END IF;

            v_oid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'indicative_financial_outcome'
            )))::uuid;

            INSERT INTO analytics.indicative_financial_outcomes (
                outcome_id, organization_id, factory_id, prediction_id, platform_module,
                accounting_scope, price_id, tariff_id, currency_code, indicative_amount,
                is_realized_savings, is_synthetic_reference, canonical_evidence_artifact_id,
                evidence_sha256, as_of, source_job_id, published_by_worker_id,
                published_fencing_token
            ) VALUES (
                v_oid, v_b.organization_id, v_b.factory_id, p_prediction_id, p_platform_module,
                p_accounting_scope, p_price_id, p_tariff_id, p_currency_code, p_indicative_amount,
                FALSE, p_is_synthetic_reference, p_canonical_evidence_artifact_id,
                p_evidence_sha256, p_as_of, p_job_id, p_worker_id, p_fencing_token
            );

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'indicative_financial_outcome', v_oid, p_evidence_sha256
            );
            RETURN v_oid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION analytics.publish_observed_financial_outcome(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_platform_module TEXT, p_accounting_scope TEXT, p_measurement_revision_id UUID,
            p_price_id UUID, p_tariff_id UUID, p_currency_code TEXT,
            p_approved_accounting_cost NUMERIC, p_period_range TSTZRANGE,
            p_supersedes_outcome_id UUID, p_canonical_evidence_artifact_id UUID,
            p_evidence_sha256 TEXT
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_oid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'observed_financial_outcome'
            );
            IF p_measurement_revision_id IS DISTINCT FROM v_b.measurement_revision_id
               OR p_price_id IS DISTINCT FROM v_b.price_id
               OR p_tariff_id IS DISTINCT FROM v_b.tariff_id
               OR p_supersedes_outcome_id IS DISTINCT FROM v_b.supersedes_outcome_id THEN
                RAISE EXCEPTION 'OBS-01: Binding mismatch for observed financial outcome'
                    USING ERRCODE = '42501';
            END IF;

            v_oid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'observed_financial_outcome'
            )))::uuid;

            INSERT INTO analytics.observed_financial_outcomes (
                observed_outcome_id, organization_id, factory_id, platform_module, accounting_scope,
                measurement_revision_id, price_id, tariff_id, currency_code,
                approved_accounting_cost, period_range, supersedes_outcome_id,
                canonical_evidence_artifact_id, evidence_sha256, source_job_id,
                published_by_worker_id, published_fencing_token
            ) VALUES (
                v_oid, v_b.organization_id, v_b.factory_id, p_platform_module, p_accounting_scope,
                p_measurement_revision_id, p_price_id, p_tariff_id, p_currency_code,
                p_approved_accounting_cost, p_period_range, p_supersedes_outcome_id,
                p_canonical_evidence_artifact_id, p_evidence_sha256, p_job_id, p_worker_id,
                p_fencing_token
            );

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'observed_financial_outcome', v_oid, p_evidence_sha256
            );
            RETURN v_oid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION analytics.publish_monitoring_match(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_prediction_id UUID, p_measurement_id BIGINT, p_observation_id TEXT,
            p_predicted_value NUMERIC, p_observed_value NUMERIC, p_absolute_error NUMERIC,
            p_qualification_status TEXT, p_monitoring_result_sha256 TEXT
        ) RETURNS BIGINT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_mid BIGINT;
            v_res_uuid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'monitoring_match'
            );
            IF p_prediction_id IS DISTINCT FROM v_b.prediction_id THEN
                RAISE EXCEPTION 'OBS-01: Prediction mismatch for monitoring match'
                    USING ERRCODE = '42501';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM industrial.observed_measurements AS om
                WHERE om.organization_id = v_b.organization_id AND om.factory_id = v_b.factory_id
                  AND om.measurement_id = p_measurement_id
                  AND om.revision_id = v_b.measurement_revision_id
            ) THEN
                RAISE EXCEPTION 'OBS-01: Observed measurement outside bound revision scope'
                    USING ERRCODE = '42501';
            END IF;

            INSERT INTO analytics.monitoring_matches_and_corrections (
                organization_id, factory_id, prediction_id, measurement_id, observation_id,
                predicted_value, observed_value, absolute_error, qualification_status,
                monitoring_result_sha256, source_job_id, published_by_worker_id,
                published_fencing_token
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_prediction_id, p_measurement_id,
                p_observation_id, p_predicted_value, p_observed_value, p_absolute_error,
                p_qualification_status, p_monitoring_result_sha256, p_job_id, p_worker_id,
                p_fencing_token
            ) RETURNING match_id INTO v_mid;

            v_res_uuid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'monitoring_match', v_mid::text
            )))::uuid;

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'monitoring_match', v_res_uuid, p_monitoring_result_sha256
            );

            RETURN v_mid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION optimization.publish_optimization_result(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_opt_request_id UUID, p_scenario_id UUID, p_solver_status TEXT,
            p_objective_value NUMERIC, p_effective_policy_consistent BOOLEAN,
            p_operation_digest_sha256 TEXT, p_attestation_digest_sha256 TEXT,
            p_canonical_attestation_artifact_id UUID
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_orid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'optimization_result'
            );
            IF p_opt_request_id IS DISTINCT FROM v_b.opt_request_id
               OR p_scenario_id IS DISTINCT FROM v_b.scenario_id THEN
                RAISE EXCEPTION 'DB-C01: Optimization request/scenario mismatch'
                    USING ERRCODE = '42501';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM optimization.optimization_scenarios AS s
                WHERE s.organization_id = v_b.organization_id AND s.factory_id = v_b.factory_id
                  AND s.opt_request_id = p_opt_request_id AND s.scenario_id = p_scenario_id
            ) THEN
                RAISE EXCEPTION 'DB-C01: Scenario outside optimization request'
                    USING ERRCODE = '42501';
            END IF;

            v_orid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'optimization_result'
            )))::uuid;

            INSERT INTO optimization.optimization_results_and_attestations (
                opt_result_id, organization_id, factory_id, opt_request_id, scenario_id,
                solver_status, objective_value, effective_policy_consistent,
                is_approved_operational_decision, operation_digest_sha256,
                attestation_digest_sha256, canonical_attestation_artifact_id,
                source_job_id, published_by_worker_id, published_fencing_token
            ) VALUES (
                v_orid, v_b.organization_id, v_b.factory_id, p_opt_request_id, p_scenario_id,
                p_solver_status, p_objective_value, p_effective_policy_consistent, FALSE,
                p_operation_digest_sha256, p_attestation_digest_sha256,
                p_canonical_attestation_artifact_id, p_job_id, p_worker_id, p_fencing_token
            );

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'optimization_result', v_orid, p_attestation_digest_sha256
            );
            RETURN v_orid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION integration.publish_integrated_decision_evidence(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_workflow_id UUID, p_dependency_binding_sha256 TEXT, p_projection_sha256 TEXT,
            p_economics_sha256 TEXT, p_evidence_sha256 TEXT, p_issuance_receipt_sha256 TEXT,
            p_canonical_evidence_artifact_id UUID
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_evid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'integrated_decision_evidence'
            );
            IF p_workflow_id IS DISTINCT FROM v_b.workflow_id THEN
                RAISE EXCEPTION 'DB-C01: Integrated workflow mismatch' USING ERRCODE = '42501';
            END IF;

            v_evid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'integrated_decision_evidence'
            )))::uuid;

            INSERT INTO integration.integrated_decision_evidence (
                evidence_id, organization_id, factory_id, workflow_id, dependency_binding_sha256,
                projection_sha256, economics_sha256, evidence_sha256, issuance_receipt_sha256,
                canonical_evidence_artifact_id, non_execution_attestation,
                source_job_id, published_by_worker_id, published_fencing_token
            ) VALUES (
                v_evid, v_b.organization_id, v_b.factory_id, p_workflow_id,
                p_dependency_binding_sha256, p_projection_sha256, p_economics_sha256,
                p_evidence_sha256, p_issuance_receipt_sha256,
                p_canonical_evidence_artifact_id, TRUE, p_job_id, p_worker_id, p_fencing_token
            );

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'integrated_decision_evidence', v_evid, p_evidence_sha256
            );
            RETURN v_evid;
        END;
        $$
        """
    )

    # DB-I02: Trusted worker-only industrial readiness, lineage, and verified measurement RPCs
    op.execute(
        """
        CREATE FUNCTION industrial.publish_dataset_validation_readiness(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_revision_id UUID, p_readiness_status TEXT, p_blocking_issue_count INTEGER,
            p_warning_count INTEGER, p_profile_summary_jsonb JSONB,
            p_evidence_artifact_id UUID, p_evidence_sha256 TEXT
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_vid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'dataset_validation_readiness'
            );
            IF p_revision_id IS DISTINCT FROM v_b.dataset_revision_id THEN
                RAISE EXCEPTION 'DB-I02: Revision mismatch for validation readiness'
                    USING ERRCODE = '42501';
            END IF;
            v_vid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'dataset_validation_readiness'
            )))::uuid;

            INSERT INTO industrial.validation_and_readiness_records (
                validation_id, organization_id, factory_id, revision_id, readiness_status,
                blocking_issue_count, warning_count, profile_summary_jsonb, evidence_artifact_id,
                source_job_id, published_by_worker_id, published_fencing_token
            ) VALUES (
                v_vid, v_b.organization_id, v_b.factory_id, p_revision_id, p_readiness_status,
                p_blocking_issue_count, p_warning_count, p_profile_summary_jsonb,
                p_evidence_artifact_id, p_job_id, p_worker_id, p_fencing_token
            );

            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'dataset_validation_readiness', v_vid, p_evidence_sha256
            );
            RETURN v_vid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.publish_record_lineage_event(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_revision_id UUID, p_upload_id UUID, p_row_position INTEGER,
            p_record_canonical_id TEXT, p_observation_id TEXT, p_record_sha256 TEXT,
            p_trust_status TEXT,
            p_source_artifact_generation BIGINT
        ) RETURNS BIGINT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_lid BIGINT;
            v_res_uuid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'record_lineage_event'
            );
            IF p_revision_id IS DISTINCT FROM v_b.dataset_revision_id THEN
                RAISE EXCEPTION 'DB-I02: Revision mismatch for record lineage'
                    USING ERRCODE = '42501';
            END IF;

            INSERT INTO industrial.record_lineage_events (
                organization_id, factory_id, revision_id, parent_revision_id, row_position,
                record_canonical_id, observation_id, record_sha256, trust_status,
                source_job_id, published_by_worker_id, published_fencing_token
            )
            SELECT dr.organization_id, dr.factory_id, dr.revision_id, dr.parent_revision_id,
                p_row_position, p_record_canonical_id, p_observation_id, p_record_sha256,
                p_trust_status, p_job_id, p_worker_id, p_fencing_token
            FROM industrial.dataset_revisions AS dr
            JOIN industrial.artifact_blobs AS ab ON ab.organization_id = dr.organization_id
                AND ab.artifact_id = dr.artifact_id
            WHERE dr.organization_id = v_b.organization_id
              AND dr.factory_id = v_b.factory_id AND dr.revision_id = p_revision_id
              AND dr.upload_id = p_upload_id
              AND ab.storage_generation = p_source_artifact_generation
              AND ab.lifecycle_state = 'admitted' AND ab.scan_status = 'clean'
              AND p_row_position >= 0 AND p_row_position < dr.row_count
              AND pg_catalog.length(pg_catalog.btrim(p_record_canonical_id)) > 0
            RETURNING lineage_id INTO v_lid;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'DB-I02: Lineage source binding rejected' USING ERRCODE = '42501';
            END IF;

            v_res_uuid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'record_lineage_event'
            )))::uuid;
            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'record_lineage_event', v_res_uuid, p_record_sha256
            );

            RETURN v_lid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION industrial.publish_verified_observed_measurement(
            p_job_id BIGINT, p_fencing_token BIGINT, p_worker_id TEXT,
            p_submission_batch_id UUID, p_revision_id UUID, p_event_id TEXT,
            p_observation_id TEXT, p_metric_code TEXT, p_measured_value NUMERIC,
            p_unit_code TEXT, p_receipt_sha256 TEXT, p_measured_at TIMESTAMPTZ,
            p_is_synthetic_reference BOOLEAN
        ) RETURNS BIGINT
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_b operations.job_request_bindings%ROWTYPE;
            v_sb RECORD;
            v_mid BIGINT;
            v_res_uuid UUID;
        BEGIN
            SELECT * INTO v_b FROM ml._require_open_finalization(
                p_job_id, p_fencing_token, p_worker_id, 'verified_observed_measurement'
            );
            IF p_submission_batch_id IS DISTINCT FROM v_b.submission_batch_id THEN
                RAISE EXCEPTION 'DB-I02: Submission batch mismatch' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_sb FROM industrial.submitted_observation_batches AS sb
            WHERE sb.organization_id = v_b.organization_id AND sb.factory_id = v_b.factory_id
              AND sb.submission_batch_id = p_submission_batch_id;
            IF NOT FOUND OR v_sb.dataset_revision_id IS NULL
               OR p_revision_id IS DISTINCT FROM v_sb.dataset_revision_id THEN
                RAISE EXCEPTION 'DB-I02: Observation revision is outside the batch binding'
                    USING ERRCODE = '42501';
            END IF;

            INSERT INTO industrial.observed_measurements (
                organization_id, factory_id, sector_code, process_code, revision_id,
                event_id, observation_id, metric_code, measured_value, unit_code,
                receipt_sha256, is_synthetic_reference, measured_at,
                source_job_id, published_by_worker_id, published_fencing_token
            ) VALUES (
                v_b.organization_id, v_b.factory_id, v_sb.sector_code, v_sb.process_code,
                p_revision_id, p_event_id, p_observation_id, p_metric_code, p_measured_value,
                p_unit_code, p_receipt_sha256, p_is_synthetic_reference, p_measured_at,
                p_job_id, p_worker_id, p_fencing_token
            ) RETURNING measurement_id INTO v_mid;

            v_res_uuid := (pg_catalog.md5(pg_catalog.concat_ws(
                ':', 'taqamind.pub.v1', v_b.organization_id::text, p_job_id::text,
                'verified_observed_measurement'
            )))::uuid;
            INSERT INTO operations.job_finalization_results (
                organization_id, factory_id, job_id, fencing_token,
                result_kind, result_id, content_sha256
            ) VALUES (
                v_b.organization_id, v_b.factory_id, p_job_id, p_fencing_token,
                'verified_observed_measurement', v_res_uuid, p_receipt_sha256
            );

            RETURN v_mid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION analytics.approve_material_price(
            p_factory_id UUID, p_material_code TEXT, p_price_kind TEXT, p_currency_code TEXT,
            p_unit_price NUMERIC, p_unit_code TEXT, p_effective_range TSTZRANGE,
            p_policy_version TEXT, p_content_sha256 TEXT
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_pid UUID;
        BEGIN
            IF NOT identity.has_factory_capability(v_oid, p_factory_id, 'analytics:approve') THEN
                RAISE EXCEPTION 'analytics:approve capability required' USING ERRCODE = '42501';
            END IF;
            INSERT INTO analytics.approved_material_prices (
                organization_id, factory_id, material_code, price_kind, currency_code,
                unit_price, unit_code, effective_range, policy_version, content_sha256,
                approved_by_user_id
            ) VALUES (
                v_oid, p_factory_id, p_material_code, p_price_kind, p_currency_code,
                p_unit_price, p_unit_code, p_effective_range, p_policy_version, p_content_sha256,
                v_uid
            ) RETURNING price_id INTO v_pid;
            RETURN v_pid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION analytics.approve_energy_tariff(
            p_factory_id UUID, p_billing_scope TEXT, p_tariff_mode TEXT, p_currency_code TEXT,
            p_rate_per_kwh NUMERIC, p_demand_charge NUMERIC, p_effective_range TSTZRANGE,
            p_tariff_schedule_jsonb JSONB, p_content_sha256 TEXT
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_tid UUID;
        BEGIN
            IF NOT identity.has_factory_capability(v_oid, p_factory_id, 'analytics:approve') THEN
                RAISE EXCEPTION 'analytics:approve capability required' USING ERRCODE = '42501';
            END IF;
            INSERT INTO analytics.approved_energy_tariffs (
                organization_id, factory_id, billing_scope, tariff_mode, currency_code,
                rate_per_kwh, demand_charge, effective_range, tariff_schedule_jsonb,
                content_sha256, approved_by_user_id
            ) VALUES (
                v_oid, p_factory_id, p_billing_scope, p_tariff_mode, p_currency_code,
                p_rate_per_kwh, p_demand_charge, p_effective_range, p_tariff_schedule_jsonb,
                p_content_sha256, v_uid
            ) RETURNING tariff_id INTO v_tid;
            RETURN v_tid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION optimization.record_human_operational_approval(
            p_factory_id UUID, p_opt_result_id UUID, p_decision_status TEXT,
            p_approval_rationale TEXT, p_approval_signature_sha256 TEXT
        ) RETURNS UUID
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_haid UUID;
        BEGIN
            IF NOT identity.has_factory_capability(v_oid, p_factory_id, 'optimization:approve') THEN
                RAISE EXCEPTION 'optimization:approve capability required'
                    USING ERRCODE = '42501';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM optimization.optimization_results_and_attestations AS r
                WHERE r.organization_id = v_oid AND r.factory_id = p_factory_id
                  AND r.opt_result_id = p_opt_result_id
            ) THEN
                RAISE EXCEPTION 'Optimization result % not found', p_opt_result_id
                    USING ERRCODE = 'P0002';
            END IF;
            INSERT INTO optimization.human_operational_approvals (
                organization_id, factory_id, opt_result_id, decision_status,
                approved_by_user_id, approval_rationale, approval_signature_sha256
            ) VALUES (
                v_oid, p_factory_id, p_opt_result_id, p_decision_status,
                v_uid, p_approval_rationale, p_approval_signature_sha256
            ) RETURNING human_approval_id INTO v_haid;
            RETURN v_haid;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION ml.promote_model_version(
            p_factory_id UUID, p_action TEXT, p_operation_id UUID,
            p_sector_code TEXT, p_process_code TEXT, p_task_id TEXT,
            p_expected_active_model_version_id UUID, p_expected_generation BIGINT,
            p_to_model_version_id UUID, p_comparison_evidence_artifact_id UUID,
            p_active_mae NUMERIC, p_challenger_mae NUMERIC, p_reason TEXT
        )
        RETURNS TABLE (transition_id BIGINT, active_generation BIGINT, replayed BOOLEAN)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = ''
        AS $$
        #variable_conflict use_column
        DECLARE
            v_oid UUID := identity.safe_current_org_id();
            v_uid UUID := identity.safe_current_user_id();
            v_rep RECORD;
            v_mv RECORD;
            v_amp RECORD;
            v_prev UUID;
            v_curr_gen BIGINT;
            v_new_gen BIGINT;
            v_tid BIGINT;
            v_rc INTEGER;
        BEGIN
            IF p_factory_id IS NULL OR p_action IS NULL OR p_operation_id IS NULL
               OR p_sector_code IS NULL OR p_process_code IS NULL OR p_task_id IS NULL
               OR p_to_model_version_id IS NULL OR p_expected_generation IS NULL
               OR p_reason IS NULL OR pg_catalog.btrim(p_reason) = '' THEN
                RAISE EXCEPTION 'DB-C05: Mandatory promotion arguments missing'
                    USING ERRCODE = '22004';
            END IF;
            IF p_action NOT IN ('promote', 'rollback') OR p_expected_generation < 0 THEN
                RAISE EXCEPTION 'DB-C05: Invalid action or negative generation'
                    USING ERRCODE = '22023';
            END IF;
            IF NOT COALESCE(
                identity.has_factory_capability(v_oid, p_factory_id, 'ml:approve'), FALSE
            ) THEN
                RAISE EXCEPTION 'ml:approve capability required' USING ERRCODE = '42501';
            END IF;

            PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
                pg_catalog.concat_ws(
                    '|', 'taqamind.model_pointer', v_oid::text, p_factory_id::text,
                    p_sector_code, p_process_code, p_task_id
                ),
                0
            ));

            SELECT mrt.* INTO v_rep FROM ml.model_registry_transitions AS mrt
            WHERE mrt.organization_id = v_oid AND mrt.request_id = p_operation_id;
            IF FOUND THEN
                IF v_rep.factory_id = p_factory_id AND v_rep.action = p_action
                   AND v_rep.sector_code = p_sector_code AND v_rep.process_code = p_process_code
                   AND v_rep.task_id = p_task_id
                   AND v_rep.from_model_version_id IS NOT DISTINCT FROM
                       p_expected_active_model_version_id
                   AND v_rep.expected_generation IS NOT DISTINCT FROM p_expected_generation
                   AND v_rep.to_model_version_id = p_to_model_version_id
                   AND v_rep.comparison_evidence_artifact_id IS NOT DISTINCT FROM
                       p_comparison_evidence_artifact_id
                   AND v_rep.active_mae IS NOT DISTINCT FROM p_active_mae
                   AND v_rep.challenger_mae IS NOT DISTINCT FROM p_challenger_mae
                   AND v_rep.reason = p_reason THEN
                    transition_id := v_rep.transition_id;
                    active_generation := v_rep.resulting_generation;
                    replayed := TRUE; RETURN NEXT; RETURN;
                END IF;
                RAISE EXCEPTION 'DB-C05: Operation % conflicting replay', p_operation_id
                    USING ERRCODE = '23505';
            END IF;

            SELECT * INTO v_mv FROM ml.model_versions AS mv
            WHERE mv.organization_id = v_oid AND mv.factory_id = p_factory_id
              AND mv.model_version_id = p_to_model_version_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'Model version % not found', p_to_model_version_id
                    USING ERRCODE = 'P0002';
            END IF;
            IF v_mv.sector_code IS DISTINCT FROM p_sector_code
               OR v_mv.process_code IS DISTINCT FROM p_process_code
               OR v_mv.task_id IS DISTINCT FROM p_task_id THEN
                RAISE EXCEPTION 'DB-C05: Cross-task promotion rejected' USING ERRCODE = '22023';
            END IF;
            IF v_mv.status <> 'evaluated' THEN
                RAISE EXCEPTION 'DB-C05: Model version must be evaluated' USING ERRCODE = '55000';
            END IF;

            SELECT amp.* INTO v_amp FROM ml.active_model_pointers AS amp
            WHERE amp.organization_id = v_oid AND amp.factory_id = p_factory_id
              AND amp.sector_code = p_sector_code AND amp.process_code = p_process_code
              AND amp.task_id = p_task_id FOR UPDATE;
            IF NOT FOUND THEN
                IF p_expected_generation IS DISTINCT FROM 0
                   OR p_expected_active_model_version_id IS NOT NULL THEN
                    RAISE EXCEPTION 'DB-C05: stale_promotion_expected_generation'
                        USING ERRCODE = '40001';
                END IF;
                v_prev := NULL; v_curr_gen := 0;
            ELSE
                IF v_amp.active_generation IS DISTINCT FROM p_expected_generation
                   OR v_amp.active_model_version_id IS DISTINCT FROM
                      p_expected_active_model_version_id THEN
                    RAISE EXCEPTION 'DB-C05: stale_promotion_expected_generation'
                        USING ERRCODE = '40001';
                END IF;
                v_prev := v_amp.active_model_version_id;
                v_curr_gen := v_amp.active_generation;
            END IF;

            IF v_prev IS NOT DISTINCT FROM p_to_model_version_id THEN
                RAISE EXCEPTION 'DB-C05: Target already active' USING ERRCODE = '22023';
            END IF;
            IF p_action = 'promote' AND p_comparison_evidence_artifact_id IS NULL THEN
                RAISE EXCEPTION 'DB-C05: Comparison evidence required' USING ERRCODE = '22004';
            END IF;
            IF p_action = 'rollback' AND NOT EXISTS (
                SELECT 1 FROM ml.model_registry_transitions AS hist
                WHERE hist.organization_id = v_oid AND hist.factory_id = p_factory_id
                  AND hist.sector_code = p_sector_code AND hist.process_code = p_process_code
                  AND hist.task_id = p_task_id AND hist.to_model_version_id = p_to_model_version_id
                  AND hist.action IN ('promote', 'rollback')
            ) THEN
                RAISE EXCEPTION 'DB-C05: Target model never previously active in task scope'
                    USING ERRCODE = '42501';
            END IF;

            v_new_gen := v_curr_gen + 1;
            INSERT INTO ml.model_registry_transitions (
                organization_id, factory_id, sector_code, process_code, task_id, request_id,
                action, from_model_version_id, to_model_version_id, expected_generation,
                resulting_generation, comparison_evidence_artifact_id, active_mae, challenger_mae,
                requested_by_user_id, reason
            ) VALUES (
                v_oid, p_factory_id, p_sector_code, p_process_code, p_task_id, p_operation_id,
                p_action, v_prev, p_to_model_version_id, v_curr_gen, v_new_gen,
                p_comparison_evidence_artifact_id, p_active_mae, p_challenger_mae, v_uid, p_reason
            ) RETURNING ml.model_registry_transitions.transition_id INTO v_tid;

            IF v_curr_gen = 0 THEN
                INSERT INTO ml.active_model_pointers (
                    organization_id, factory_id, sector_code, process_code, task_id,
                    active_model_version_id, active_generation, last_transition_id,
                    promoted_by_user_id
                ) VALUES (
                    v_oid, p_factory_id, p_sector_code, p_process_code, p_task_id,
                    p_to_model_version_id, 1, v_tid, v_uid
                );
            ELSE
                UPDATE ml.active_model_pointers
                SET active_model_version_id = p_to_model_version_id,
                    active_generation = active_generation + 1,
                    last_transition_id = v_tid,
                    promoted_by_user_id = v_uid,
                    promoted_at = pg_catalog.clock_timestamp()
                WHERE organization_id = v_oid AND factory_id = p_factory_id
                  AND sector_code = p_sector_code AND process_code = p_process_code
                  AND task_id = p_task_id AND active_generation = p_expected_generation;
                GET DIAGNOSTICS v_rc = ROW_COUNT;
                IF v_rc <> 1 THEN
                    RAISE EXCEPTION 'DB-C05: CAS update conflict' USING ERRCODE = '40001';
                END IF;
            END IF;

            transition_id := v_tid; active_generation := v_new_gen; replayed := FALSE; RETURN NEXT;
        END;
        $$
        """
    )

    for fn in (
        "ml._require_open_finalization(BIGINT, BIGINT, TEXT, TEXT)",
        (
            "ml.publish_model_version(BIGINT, BIGINT, TEXT, UUID, UUID, TEXT, TEXT, TEXT, "
            "TEXT, NUMERIC, JSONB, UUID)"
        ),
        (
            "ml.publish_prediction_execution(BIGINT, BIGINT, TEXT, UUID, UUID, UUID, TEXT, "
            "TEXT, UUID, BOOLEAN, JSONB)"
        ),
        (
            "analytics.publish_indicative_financial_outcome(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "TEXT, UUID, UUID, TEXT, NUMERIC, BOOLEAN, UUID, TEXT, TIMESTAMPTZ)"
        ),
        (
            "analytics.publish_observed_financial_outcome(BIGINT, BIGINT, TEXT, TEXT, TEXT, "
            "UUID, UUID, UUID, TEXT, NUMERIC, TSTZRANGE, UUID, UUID, TEXT)"
        ),
        (
            "analytics.publish_monitoring_match(BIGINT, BIGINT, TEXT, UUID, BIGINT, TEXT, "
            "NUMERIC, NUMERIC, NUMERIC, TEXT, TEXT)"
        ),
        (
            "optimization.publish_optimization_result(BIGINT, BIGINT, TEXT, UUID, UUID, TEXT, "
            "NUMERIC, BOOLEAN, TEXT, TEXT, UUID)"
        ),
        (
            "integration.publish_integrated_decision_evidence(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "TEXT, TEXT, TEXT, TEXT, UUID)"
        ),
        (
            "industrial.publish_dataset_validation_readiness(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "INTEGER, INTEGER, JSONB, UUID, TEXT)"
        ),
        (
            "industrial.publish_record_lineage_event(BIGINT, BIGINT, TEXT, UUID, UUID, INTEGER, "
            "TEXT, TEXT, TEXT, TEXT, BIGINT)"
        ),
        (
            "industrial.publish_verified_observed_measurement(BIGINT, BIGINT, TEXT, UUID, UUID, "
            "TEXT, TEXT, TEXT, NUMERIC, TEXT, TEXT, TIMESTAMPTZ, BOOLEAN)"
        ),
        (
            "analytics.approve_material_price(UUID, TEXT, TEXT, TEXT, NUMERIC, TEXT, "
            "TSTZRANGE, TEXT, TEXT)"
        ),
        (
            "analytics.approve_energy_tariff(UUID, TEXT, TEXT, TEXT, NUMERIC, NUMERIC, TSTZRANGE, "
            "JSONB, TEXT)"
        ),
        "optimization.record_human_operational_approval(UUID, UUID, TEXT, TEXT, TEXT)",
        (
            "ml.promote_model_version(UUID, TEXT, UUID, TEXT, TEXT, TEXT, UUID, BIGINT, UUID, "
            "UUID, NUMERIC, NUMERIC, TEXT)"
        ),
    ):
        op.execute(f"REVOKE ALL ON FUNCTION {fn} FROM PUBLIC")

    for fn in (
        (
            "ml.publish_model_version(BIGINT, BIGINT, TEXT, UUID, UUID, TEXT, TEXT, TEXT, "
            "TEXT, NUMERIC, JSONB, UUID)"
        ),
        (
            "ml.publish_prediction_execution(BIGINT, BIGINT, TEXT, UUID, UUID, UUID, TEXT, "
            "TEXT, UUID, BOOLEAN, JSONB)"
        ),
        (
            "analytics.publish_indicative_financial_outcome(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "TEXT, UUID, UUID, TEXT, NUMERIC, BOOLEAN, UUID, TEXT, TIMESTAMPTZ)"
        ),
        (
            "analytics.publish_observed_financial_outcome(BIGINT, BIGINT, TEXT, TEXT, TEXT, "
            "UUID, UUID, UUID, TEXT, NUMERIC, TSTZRANGE, UUID, UUID, TEXT)"
        ),
        (
            "analytics.publish_monitoring_match(BIGINT, BIGINT, TEXT, UUID, BIGINT, TEXT, "
            "NUMERIC, NUMERIC, NUMERIC, TEXT, TEXT)"
        ),
        (
            "optimization.publish_optimization_result(BIGINT, BIGINT, TEXT, UUID, UUID, TEXT, "
            "NUMERIC, BOOLEAN, TEXT, TEXT, UUID)"
        ),
        (
            "integration.publish_integrated_decision_evidence(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "TEXT, TEXT, TEXT, TEXT, UUID)"
        ),
        (
            "industrial.publish_dataset_validation_readiness(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "INTEGER, INTEGER, JSONB, UUID, TEXT)"
        ),
        (
            "industrial.publish_record_lineage_event(BIGINT, BIGINT, TEXT, UUID, UUID, INTEGER, "
            "TEXT, TEXT, TEXT, TEXT, BIGINT)"
        ),
        (
            "industrial.publish_verified_observed_measurement(BIGINT, BIGINT, TEXT, UUID, UUID, "
            "TEXT, TEXT, TEXT, NUMERIC, TEXT, TEXT, TIMESTAMPTZ, BOOLEAN)"
        ),
    ):
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO taqamind_worker")

    for fn in (
        (
            "analytics.approve_material_price(UUID, TEXT, TEXT, TEXT, NUMERIC, TEXT, "
            "TSTZRANGE, TEXT, TEXT)"
        ),
        (
            "analytics.approve_energy_tariff(UUID, TEXT, TEXT, TEXT, NUMERIC, NUMERIC, TSTZRANGE, "
            "JSONB, TEXT)"
        ),
        "optimization.record_human_operational_approval(UUID, UUID, TEXT, TEXT, TEXT)",
        (
            "ml.promote_model_version(UUID, TEXT, UUID, TEXT, TEXT, TEXT, UUID, BIGINT, UUID, "
            "UUID, NUMERIC, NUMERIC, TEXT)"
        ),
    ):
        op.execute(f"GRANT EXECUTE ON FUNCTION {fn} TO taqamind_api")

    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute(
        "REVOKE CREATE ON SCHEMA ml, analytics, optimization, integration, industrial "
        "FROM taqamind_publication_broker"
    )

    # =========================================================================
    # 11. Extend Artifact Reference Guards + Finalization / Immutability Triggers
    # =========================================================================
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
                'artifact_id', 'evidence_artifact_id', 'source_artifact_id',
                'split_manifest_artifact_id', 'model_artifact_id',
                'comparison_evidence_artifact_id', 'canonical_payload_artifact_id',
                'canonical_evidence_artifact_id', 'canonical_request_artifact_id',
                'canonical_problem_artifact_id', 'canonical_attestation_artifact_id',
                'result_artifact_id', 'export_artifact_id'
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
            SELECT EXISTS (SELECT 1 FROM industrial.upload_records
                           WHERE organization_id = p_org_id AND artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.dataset_revisions
                           WHERE organization_id = p_org_id AND artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.validation_and_readiness_records
                           WHERE organization_id = p_org_id
                             AND evidence_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.submitted_observation_batches
                           WHERE organization_id = p_org_id AND source_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM ml.preprocessing_and_split_records
                           WHERE organization_id = p_org_id
                             AND split_manifest_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM ml.model_versions
                           WHERE organization_id = p_org_id AND model_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM ml.model_registry_transitions
                           WHERE organization_id = p_org_id
                             AND comparison_evidence_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM ml.prediction_executions
                           WHERE organization_id = p_org_id
                             AND canonical_payload_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM analytics.indicative_financial_outcomes
                           WHERE organization_id = p_org_id
                             AND canonical_evidence_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM analytics.observed_financial_outcomes
                           WHERE organization_id = p_org_id
                             AND canonical_evidence_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM optimization.optimization_requests
                           WHERE organization_id = p_org_id
                             AND canonical_request_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM optimization.optimization_scenarios
                           WHERE organization_id = p_org_id
                             AND canonical_problem_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM optimization.optimization_results_and_attestations
                           WHERE organization_id = p_org_id
                             AND canonical_attestation_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM integration.integrated_decision_evidence
                           WHERE organization_id = p_org_id
                             AND canonical_evidence_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM operations.durable_jobs
                           WHERE organization_id = p_org_id AND result_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM operations.tenant_lifecycle_requests
                           WHERE organization_id = p_org_id AND export_artifact_id = p_artifact_id);
        $$
        """
    )
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker")

    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.enforce_immutable_evidence() TO "
        "taqamind_owner, taqamind_publication_broker, taqamind_job_broker, "
        "taqamind_api, taqamind_worker"
    )
    op.execute(
        """
        CREATE FUNCTION industrial.enforce_terminal_execution_freeze() RETURNS TRIGGER
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = ''
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Deleting execution record in %.% is forbidden',
                    TG_TABLE_SCHEMA, TG_TABLE_NAME USING ERRCODE = '55000';
            END IF;
            IF OLD.status IN (
                'succeeded', 'failed', 'cancelled', 'solved', 'infeasible', 'completed', 'blocked'
            ) THEN
                RAISE EXCEPTION 'Terminal execution record in %.% is immutable (status=%)',
                    TG_TABLE_SCHEMA, TG_TABLE_NAME, OLD.status USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION industrial.enforce_terminal_execution_freeze() FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION industrial.enforce_terminal_execution_freeze() TO "
        "taqamind_owner, taqamind_job_broker, taqamind_api, taqamind_worker"
    )

    op.execute(
        """
        CREATE FUNCTION operations.guard_finalization_transition() RETURNS TRIGGER
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = ''
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'DB-C02: Deleting job_finalizations forbidden'
                    USING ERRCODE = '55000';
            END IF;
            IF OLD.state = 'committed' THEN
                RAISE EXCEPTION 'DB-C02: Committed job_finalizations immutable'
                    USING ERRCODE = '55000';
            END IF;
            IF OLD.state <> 'open' OR NEW.state <> 'committed' THEN
                RAISE EXCEPTION 'DB-C02: Invalid transition % -> %', OLD.state, NEW.state
                    USING ERRCODE = '55000';
            END IF;
            IF NEW.organization_id IS DISTINCT FROM OLD.organization_id
               OR NEW.factory_id IS DISTINCT FROM OLD.factory_id
               OR NEW.job_id IS DISTINCT FROM OLD.job_id
               OR NEW.fencing_token IS DISTINCT FROM OLD.fencing_token
               OR NEW.worker_id IS DISTINCT FROM OLD.worker_id
               OR NEW.attempt_number IS DISTINCT FROM OLD.attempt_number
               OR NEW.xact_id IS DISTINCT FROM OLD.xact_id
               OR NEW.result_manifest_sha256 IS DISTINCT FROM OLD.result_manifest_sha256
               OR NEW.canonical_request_sha256 IS DISTINCT FROM OLD.canonical_request_sha256
               OR NEW.opened_at IS DISTINCT FROM OLD.opened_at THEN
                RAISE EXCEPTION 'DB-C02: Immutable job_finalizations keys altered'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION operations.guard_finalization_transition() FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION operations.guard_finalization_transition() TO "
        "taqamind_owner, taqamind_job_broker"
    )

    op.execute(
        "CREATE TRIGGER trg_guard_finalization_transition BEFORE UPDATE OR DELETE ON "
        "operations.job_finalizations FOR EACH ROW "
        "EXECUTE FUNCTION operations.guard_finalization_transition()"
    )
    op.execute(
        "CREATE CONSTRAINT TRIGGER trg_finalization_must_commit AFTER INSERT ON "
        "operations.job_finalizations DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION operations.enforce_finalization_committed()"
    )

    for tbl in (
        "ml.preprocessing_and_split_records",
        "ml.model_versions",
        "ml.model_registry_transitions",
        "ml.prediction_executions",
        "ml.prediction_rows_and_drift",
        "analytics.approved_material_prices",
        "analytics.approved_energy_tariffs",
        "analytics.indicative_financial_outcomes",
        "analytics.observed_financial_outcomes",
        "analytics.monitoring_matches_and_corrections",
        "optimization.optimization_scenarios",
        "optimization.optimization_results_and_attestations",
        "optimization.human_operational_approvals",
        "integration.integrated_decision_evidence",
        "operations.job_request_bindings",
        "operations.job_finalization_results",
    ):
        op.execute(
            f"CREATE TRIGGER trg_immutable_evidence BEFORE UPDATE OR DELETE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION industrial.enforce_immutable_evidence()"
        )

    for tbl in (
        "ml.model_versions",
        "ml.prediction_executions",
        "analytics.indicative_financial_outcomes",
        "analytics.observed_financial_outcomes",
        "analytics.monitoring_matches_and_corrections",
        "optimization.optimization_results_and_attestations",
        "integration.integrated_decision_evidence",
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
    ):
        op.execute(
            f"CREATE CONSTRAINT TRIGGER trg_publication_must_be_finalized AFTER INSERT ON {tbl} "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
            "EXECUTE FUNCTION operations.enforce_publication_finalized()"
        )

    for tbl in (
        "ml.training_runs",
        "optimization.optimization_requests",
        "integration.integrated_workflows",
    ):
        op.execute(
            f"CREATE TRIGGER trg_terminal_freeze BEFORE UPDATE OR DELETE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION industrial.enforce_terminal_execution_freeze()"
        )

    for tbl in (
        "ml.preprocessing_and_split_records",
        "ml.model_versions",
        "ml.model_registry_transitions",
        "ml.prediction_executions",
        "analytics.indicative_financial_outcomes",
        "analytics.observed_financial_outcomes",
        "optimization.optimization_requests",
        "optimization.optimization_scenarios",
        "optimization.optimization_results_and_attestations",
        "integration.integrated_decision_evidence",
        "operations.durable_jobs",
        "operations.tenant_lifecycle_requests",
    ):
        op.execute(
            f"CREATE TRIGGER trg_guard_artifact_ref BEFORE INSERT OR UPDATE ON {tbl} "
            "FOR EACH ROW EXECUTE FUNCTION industrial.guard_artifact_reference()"
        )

    # =========================================================================
    # 12. RLS + FORCE RLS + Command Policies on All WP03 Tables
    # =========================================================================
    for tbl in (
        "operations.tenant_resource_quotas",
        "operations.tenant_lifecycle_requests",
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY org_cmd_select ON {tbl} FOR SELECT TO taqamind_api "
            "USING (organization_id = (SELECT identity.safe_current_org_id()) "
            "AND (SELECT identity.has_org_capability(organization_id, 'tenant:read')))"
        )

    op.execute("ALTER TABLE analytics.metric_definitions ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE analytics.metric_definitions FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY metric_def_select ON analytics.metric_definitions FOR SELECT "
        "TO taqamind_api USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'analytics:read')))"
    )
    op.execute(
        "CREATE POLICY metric_def_insert ON analytics.metric_definitions FOR INSERT "
        "TO taqamind_api WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'analytics:approve')))"
    )
    op.execute(
        "CREATE POLICY metric_def_update ON analytics.metric_definitions FOR UPDATE "
        "TO taqamind_api USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'analytics:approve'))) "
        "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'analytics:approve')))"
    )

    op.execute("ALTER TABLE optimization.solver_policies ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE optimization.solver_policies FORCE ROW LEVEL SECURITY")
    op.execute(
        "CREATE POLICY solver_pol_select ON optimization.solver_policies FOR SELECT "
        "TO taqamind_api USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'optimization:read')))"
    )
    op.execute(
        "CREATE POLICY solver_pol_insert ON optimization.solver_policies FOR INSERT "
        "TO taqamind_api WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'optimization:approve')))"
    )
    op.execute(
        "CREATE POLICY solver_pol_update ON optimization.solver_policies FOR UPDATE "
        "TO taqamind_api USING (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'optimization:approve'))) "
        "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
        "AND (SELECT identity.has_org_capability(organization_id, 'optimization:approve')))"
    )

    initial_command_checks = {
        "ml.training_runs": "status = 'queued' AND started_at IS NULL AND finished_at IS NULL",
        "optimization.optimization_requests": "status = 'queued'",
        "integration.integrated_workflows": (
            "status = 'pending' AND NOT is_replayed AND completed_at IS NULL "
            "AND prediction_id IS NULL AND indicative_outcome_id IS NULL "
            "AND observed_outcome_id IS NULL AND opt_result_id IS NULL"
        ),
    }
    for tbl, rcap, icap, ucap in (
        ("ml.preprocessing_and_split_records", "ml:read", "ml:execute", ""),
        ("ml.training_runs", "ml:read", "ml:execute", ""),
        (
            "optimization.optimization_requests",
            "optimization:read",
            "optimization:execute",
            "",
        ),
        ("optimization.optimization_scenarios", "optimization:read", "optimization:execute", ""),
        (
            "integration.integrated_workflows",
            "integration:read",
            "integration:execute",
            "",
        ),
        (
            "integration.workflow_idempotency_reservations",
            "integration:read",
            "integration:execute",
            "integration:execute",
        ),
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY fac_cmd_select ON {tbl} FOR SELECT TO taqamind_api, taqamind_worker "
            "USING (organization_id = (SELECT identity.safe_current_org_id()) "
            f"AND (SELECT identity.has_factory_capability(organization_id, factory_id, '{rcap}')))"
        )
        if icap:
            initial = initial_command_checks.get(tbl)
            actor_check = (
                f" AND requested_by_user_id = (SELECT identity.safe_current_user_id()) "
                f"AND ({initial})"
                if initial
                else ""
            )
            op.execute(
                f"CREATE POLICY fac_cmd_insert ON {tbl} FOR INSERT TO taqamind_api "
                "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
                "AND (SELECT identity.has_factory_capability("
                f"organization_id, factory_id, '{icap}')){actor_check})"
            )
        if ucap:
            op.execute(
                f"CREATE POLICY fac_cmd_update ON {tbl} FOR UPDATE TO taqamind_api "
                "USING (organization_id = (SELECT identity.safe_current_org_id()) "
                "AND (SELECT identity.has_factory_capability("
                f"organization_id, factory_id, '{ucap}'))) "
                "WITH CHECK (organization_id = (SELECT identity.safe_current_org_id()) "
                "AND (SELECT identity.has_factory_capability("
                f"organization_id, factory_id, '{ucap}')))"
            )

    for tbl, rcap in (
        ("ml.model_versions", "ml:read"),
        ("ml.active_model_pointers", "ml:read"),
        ("ml.model_registry_transitions", "ml:read"),
        ("ml.prediction_executions", "ml:read"),
        ("ml.prediction_rows_and_drift", "ml:read"),
        ("analytics.approved_material_prices", "analytics:read"),
        ("analytics.approved_energy_tariffs", "analytics:read"),
        ("analytics.indicative_financial_outcomes", "analytics:read"),
        ("analytics.observed_financial_outcomes", "analytics:read"),
        ("analytics.monitoring_matches_and_corrections", "analytics:read"),
        ("optimization.optimization_results_and_attestations", "optimization:read"),
        ("optimization.human_operational_approvals", "optimization:read"),
        ("integration.integrated_decision_evidence", "integration:read"),
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY fac_pub_select ON {tbl} FOR SELECT TO taqamind_api, taqamind_worker "
            "USING (organization_id = (SELECT identity.safe_current_org_id()) "
            f"AND (SELECT identity.has_factory_capability(organization_id, factory_id, '{rcap}')))"
        )

    for tbl in (
        "operations.durable_jobs",
        "operations.durable_job_attempts",
        "operations.job_request_bindings",
        "operations.job_finalizations",
        "operations.job_finalization_results",
    ):
        op.execute(f"ALTER TABLE {tbl} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {tbl} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY job_scope_select ON {tbl} FOR SELECT TO taqamind_api "
            "USING (organization_id = (SELECT identity.safe_current_org_id()) AND ("
            "(factory_id IS NULL AND (SELECT identity.has_org_capability("
            "organization_id, 'tenant:read'))) OR "
            "(factory_id IS NOT NULL AND (SELECT identity.has_factory_capability("
            "organization_id, factory_id, 'job:read')))))"
        )

    # Scoped NOLOGIN Broker RLS Bypass Policies
    for pname, tbl in (
        ("job_broker_jobs", "operations.durable_jobs"),
        ("job_broker_attempts", "operations.durable_job_attempts"),
        ("job_broker_bindings", "operations.job_request_bindings"),
        ("job_broker_finalizations", "operations.job_finalizations"),
        ("job_broker_quotas", "operations.tenant_resource_quotas"),
        ("job_broker_tlr", "operations.tenant_lifecycle_requests"),
    ):
        op.execute(
            f"CREATE POLICY {pname} ON {tbl} FOR ALL TO taqamind_job_broker "
            "USING (true) WITH CHECK (true)"
        )
    op.execute(
        "CREATE POLICY job_broker_fin_results ON operations.job_finalization_results FOR SELECT "
        "TO taqamind_job_broker USING (true)"
    )
    for pname, tbl in (
        ("job_broker_orgs", "identity.organizations"),
        ("job_broker_users", "identity.users"),
        ("job_broker_mems", "identity.organization_memberships"),
        ("job_broker_roles", "identity.roles"),
        ("job_broker_rperms", "identity.role_permissions"),
        ("job_broker_fgrants", "identity.factory_access_grants"),
        ("job_broker_blobs", "industrial.artifact_blobs"),
        ("job_broker_ds", "industrial.datasets"),
        ("job_broker_revs", "industrial.dataset_revisions"),
        ("job_broker_sob", "industrial.submitted_observation_batches"),
        ("job_broker_mv", "ml.model_versions"),
        ("job_broker_pe", "ml.prediction_executions"),
        ("job_broker_amp_pr", "analytics.approved_material_prices"),
        ("job_broker_aet", "analytics.approved_energy_tariffs"),
        ("job_broker_ofo", "analytics.observed_financial_outcomes"),
        ("job_broker_orq", "optimization.optimization_requests"),
        ("job_broker_ors", "optimization.optimization_scenarios"),
    ):
        op.execute(f"CREATE POLICY {pname} ON {tbl} FOR SELECT TO taqamind_job_broker USING (true)")
    for pname, tbl in (
        ("job_broker_tr_rw", "ml.training_runs"),
        ("job_broker_wf_rw", "integration.integrated_workflows"),
    ):
        op.execute(
            f"CREATE POLICY {pname} ON {tbl} FOR ALL TO taqamind_job_broker "
            "USING (true) WITH CHECK (true)"
        )

    for pname, tbl in (
        ("art_broker_splits", "ml.preprocessing_and_split_records"),
        ("art_broker_models", "ml.model_versions"),
        ("art_broker_trans", "ml.model_registry_transitions"),
        ("art_broker_preds", "ml.prediction_executions"),
        ("art_broker_ind", "analytics.indicative_financial_outcomes"),
        ("art_broker_obs", "analytics.observed_financial_outcomes"),
        ("art_broker_orq", "optimization.optimization_requests"),
        ("art_broker_ors", "optimization.optimization_scenarios"),
        ("art_broker_or", "optimization.optimization_results_and_attestations"),
        ("art_broker_cei", "integration.integrated_decision_evidence"),
        ("art_broker_jobs", "operations.durable_jobs"),
        ("art_broker_tlr", "operations.tenant_lifecycle_requests"),
    ):
        op.execute(
            f"CREATE POLICY {pname} ON {tbl} FOR SELECT TO taqamind_artifact_broker USING (true)"
        )

    for pname, tbl in (
        ("pub_broker_mems", "identity.organization_memberships"),
        ("pub_broker_roles", "identity.roles"),
        ("pub_broker_rperms", "identity.role_permissions"),
        ("pub_broker_fgrants", "identity.factory_access_grants"),
        ("pub_broker_blobs", "industrial.artifact_blobs"),
        ("pub_broker_ds", "industrial.datasets"),
        ("pub_broker_revs", "industrial.dataset_revisions"),
        ("pub_broker_om_sel", "industrial.observed_measurements"),
        ("pub_broker_splits", "ml.preprocessing_and_split_records"),
        ("pub_broker_tr", "ml.training_runs"),
        ("pub_broker_orq", "optimization.optimization_requests"),
        ("pub_broker_ors", "optimization.optimization_scenarios"),
        ("pub_broker_wf", "integration.integrated_workflows"),
        ("pub_broker_bindings", "operations.job_request_bindings"),
        ("pub_broker_finalizations", "operations.job_finalizations"),
    ):
        op.execute(
            f"CREATE POLICY {pname} ON {tbl} FOR SELECT TO taqamind_publication_broker USING (true)"
        )
    for pname, tbl in (
        ("pub_broker_fin_results", "operations.job_finalization_results"),
        ("pub_broker_mv", "ml.model_versions"),
        ("pub_broker_amp", "ml.active_model_pointers"),
        ("pub_broker_mrt", "ml.model_registry_transitions"),
        ("pub_broker_pe", "ml.prediction_executions"),
        ("pub_broker_prd", "ml.prediction_rows_and_drift"),
        ("pub_broker_amp_pr", "analytics.approved_material_prices"),
        ("pub_broker_aet", "analytics.approved_energy_tariffs"),
        ("pub_broker_ifo", "analytics.indicative_financial_outcomes"),
        ("pub_broker_ofo", "analytics.observed_financial_outcomes"),
        ("pub_broker_mmc", "analytics.monitoring_matches_and_corrections"),
        ("pub_broker_ora", "optimization.optimization_results_and_attestations"),
        ("pub_broker_hoa", "optimization.human_operational_approvals"),
        ("pub_broker_ide", "integration.integrated_decision_evidence"),
    ):
        op.execute(
            f"CREATE POLICY {pname} ON {tbl} FOR ALL TO taqamind_publication_broker "
            "USING (true) WITH CHECK (true)"
        )

    # =========================================================================
    # 13. Minimal Login Role Table/Sequence Privileges (taqamind_api, taqamind_worker)
    # =========================================================================
    op.execute(
        "GRANT SELECT ON "
        "ml.model_versions, ml.active_model_pointers, ml.model_registry_transitions, "
        "ml.prediction_executions, ml.prediction_rows_and_drift, "
        "analytics.approved_material_prices, analytics.approved_energy_tariffs, "
        "analytics.indicative_financial_outcomes, analytics.observed_financial_outcomes, "
        "analytics.monitoring_matches_and_corrections, "
        "optimization.optimization_results_and_attestations, "
        "optimization.human_operational_approvals, integration.integrated_decision_evidence, "
        "operations.result_kind_registry, operations.job_type_registry, "
        "operations.job_request_bindings, operations.job_finalizations, "
        "operations.job_finalization_results, operations.durable_jobs, "
        "operations.durable_job_attempts, operations.tenant_resource_quotas, "
        "operations.tenant_lifecycle_requests TO taqamind_api"
    )
    op.execute("GRANT SELECT, INSERT ON ml.preprocessing_and_split_records TO taqamind_api")
    op.execute("GRANT SELECT, INSERT ON ml.training_runs TO taqamind_api")
    op.execute("GRANT SELECT, INSERT, UPDATE ON analytics.metric_definitions TO taqamind_api")
    op.execute("GRANT SELECT, INSERT ON optimization.optimization_scenarios TO taqamind_api")
    op.execute("GRANT SELECT, INSERT, UPDATE ON optimization.solver_policies TO taqamind_api")
    op.execute("GRANT SELECT, INSERT ON optimization.optimization_requests TO taqamind_api")
    op.execute("GRANT SELECT, INSERT ON integration.integrated_workflows TO taqamind_api")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE ON integration.workflow_idempotency_reservations "
        "TO taqamind_api"
    )

    op.execute(
        "GRANT SELECT ON "
        "operations.result_kind_registry, operations.job_type_registry, "
        "ml.preprocessing_and_split_records, ml.training_runs, ml.model_versions, "
        "ml.active_model_pointers, ml.prediction_executions, ml.prediction_rows_and_drift, "
        "analytics.approved_material_prices, analytics.approved_energy_tariffs, "
        "analytics.indicative_financial_outcomes, analytics.observed_financial_outcomes, "
        "analytics.monitoring_matches_and_corrections, "
        "optimization.optimization_requests, optimization.optimization_scenarios, "
        "optimization.optimization_results_and_attestations, "
        "integration.integrated_workflows, integration.integrated_decision_evidence "
        "TO taqamind_worker"
    )
    op.execute(
        "GRANT MAINTAIN ON ALL TABLES IN SCHEMA "
        "ml, analytics, optimization, integration, operations TO taqamind_maintenance"
    )


def downgrade() -> None:
    # 1. Revert artifact_blobs helpers to 0004 definitions
    op.execute("GRANT USAGE, CREATE ON SCHEMA industrial TO taqamind_artifact_broker")
    op.execute("SET LOCAL ROLE taqamind_artifact_broker")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION industrial._has_active_artifact_reference(
            p_org_id UUID, p_artifact_id UUID
        ) RETURNS BOOLEAN
        LANGUAGE sql STABLE SECURITY INVOKER SET search_path = ''
        AS $$
            SELECT EXISTS (SELECT 1 FROM industrial.upload_records
                           WHERE organization_id = p_org_id AND artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.dataset_revisions
                           WHERE organization_id = p_org_id AND artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.validation_and_readiness_records
                           WHERE organization_id = p_org_id
                             AND evidence_artifact_id = p_artifact_id)
                OR EXISTS (SELECT 1 FROM industrial.submitted_observation_batches
                           WHERE organization_id = p_org_id AND source_artifact_id = p_artifact_id);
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
            FOREACH v_col IN ARRAY ARRAY[
                'artifact_id', 'evidence_artifact_id', 'source_artifact_id'
            ] LOOP
                IF v_json ? v_col AND NULLIF(v_json ->> v_col, '') IS NOT NULL THEN
                    v_aid := (v_json ->> v_col)::uuid;
                    SELECT organization_id, factory_id, artifact_scope,
                           lifecycle_state, scan_status
                    INTO v_blob FROM industrial.artifact_blobs
                    WHERE organization_id = v_org AND artifact_id = v_aid FOR KEY SHARE;
                    IF NOT FOUND OR v_blob.lifecycle_state <> 'admitted'
                       OR v_blob.scan_status <> 'clean' THEN
                        RAISE EXCEPTION 'Artifact % rejected', v_aid USING ERRCODE = '55000';
                    END IF;
                    IF v_row_factory IS NOT NULL THEN
                        IF v_blob.artifact_scope <> 'factory'
                           OR v_blob.factory_id IS DISTINCT FROM v_row_factory THEN
                            RAISE EXCEPTION 'Artifact % factory mismatch', v_aid
                                USING ERRCODE = '55000';
                        END IF;
                    ELSE
                        IF v_blob.artifact_scope <> 'organization'
                           OR v_blob.factory_id IS NOT NULL THEN
                            RAISE EXCEPTION 'Artifact % org-wide mismatch', v_aid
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
    op.execute("SET LOCAL ROLE taqamind_owner")
    op.execute("REVOKE CREATE ON SCHEMA industrial FROM taqamind_artifact_broker")

    # 2. Drop cross-schema broker policies on WP02 tables & industrial provenance columns
    for pname, tbl in (
        ("job_broker_orgs", "identity.organizations"),
        ("job_broker_users", "identity.users"),
        ("job_broker_mems", "identity.organization_memberships"),
        ("job_broker_roles", "identity.roles"),
        ("job_broker_rperms", "identity.role_permissions"),
        ("job_broker_fgrants", "identity.factory_access_grants"),
        ("job_broker_blobs", "industrial.artifact_blobs"),
        ("job_broker_ds", "industrial.datasets"),
        ("job_broker_revs", "industrial.dataset_revisions"),
        ("job_broker_sob", "industrial.submitted_observation_batches"),
        ("pub_broker_mems", "identity.organization_memberships"),
        ("pub_broker_roles", "identity.roles"),
        ("pub_broker_rperms", "identity.role_permissions"),
        ("pub_broker_fgrants", "identity.factory_access_grants"),
        ("pub_broker_blobs", "industrial.artifact_blobs"),
        ("pub_broker_ds", "industrial.datasets"),
        ("pub_broker_revs", "industrial.dataset_revisions"),
        ("pub_broker_om_sel", "industrial.observed_measurements"),
    ):
        op.execute(f"DROP POLICY IF EXISTS {pname} ON {tbl}")

    for tbl in (
        "industrial.validation_and_readiness_records",
        "industrial.record_lineage_events",
        "industrial.observed_measurements",
    ):
        op.execute(f"DROP TRIGGER IF EXISTS trg_publication_must_be_finalized ON {tbl}")

    for tbl, pfx in (
        ("industrial.validation_and_readiness_records", "vrr"),
        ("industrial.record_lineage_events", "rle"),
        ("industrial.observed_measurements", "om"),
    ):
        op.execute(
            f"ALTER TABLE {tbl} "
            f"DROP CONSTRAINT fk_{pfx}_source_finalization, "
            f"DROP CONSTRAINT fk_{pfx}_source_binding, "
            f"DROP CONSTRAINT ck_{pfx}_fence, "
            f"DROP CONSTRAINT ck_{pfx}_worker, "
            f"DROP CONSTRAINT ck_{pfx}_provenance, "
            "DROP COLUMN published_fencing_token, "
            "DROP COLUMN published_by_worker_id, "
            "DROP COLUMN source_job_id"
        )

    # Composite-returning functions must be removed before their row type.
    op.execute("SET LOCAL ROLE taqamind_job_broker")
    op.execute("DROP FUNCTION operations.get_job_request_binding(BIGINT, BIGINT, TEXT) RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    op.execute("DROP FUNCTION ml._require_open_finalization(BIGINT, BIGINT, TEXT, TEXT) RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_owner")
    # 3. Drop tables in strict reverse dependency order across schemas
    for tbl in (
        "operations.tenant_lifecycle_requests",
        "operations.tenant_resource_quotas",
        "operations.durable_job_attempts",
        "operations.job_finalization_results",
        "integration.integrated_decision_evidence",
        "integration.workflow_idempotency_reservations",
        "integration.integrated_workflows",
        "analytics.monitoring_matches_and_corrections",
        "analytics.observed_financial_outcomes",
        "analytics.indicative_financial_outcomes",
        "optimization.human_operational_approvals",
        "optimization.optimization_results_and_attestations",
        "ml.prediction_rows_and_drift",
        "ml.prediction_executions",
        "ml.model_registry_transitions",
    ):
        op.execute(f"DROP TABLE {tbl} CASCADE")

    op.execute(
        "ALTER TABLE ml.active_model_pointers "
        "DROP CONSTRAINT IF EXISTS fk_active_model_pointers_last_transition"
    )
    op.execute("DROP TABLE ml.active_model_pointers RESTRICT")
    op.execute("DROP TABLE ml.model_versions CASCADE")
    op.execute("DROP TABLE operations.job_finalizations RESTRICT")
    op.execute("DROP TABLE operations.job_request_bindings RESTRICT")
    op.execute("DROP TABLE operations.durable_jobs RESTRICT")
    op.execute("DROP TABLE operations.job_type_registry RESTRICT")
    op.execute("DROP TABLE operations.result_kind_registry RESTRICT")
    op.execute("DROP TABLE optimization.optimization_scenarios RESTRICT")
    op.execute("DROP TABLE optimization.solver_policies RESTRICT")
    op.execute("DROP TABLE optimization.optimization_requests RESTRICT")
    op.execute("DROP TABLE analytics.approved_energy_tariffs RESTRICT")
    op.execute("DROP TABLE analytics.approved_material_prices RESTRICT")
    op.execute("DROP TABLE analytics.metric_definitions RESTRICT")
    op.execute("DROP TABLE ml.training_runs RESTRICT")
    op.execute("DROP TABLE ml.preprocessing_and_split_records RESTRICT")

    # 4. Drop broker functions owned by Brokers 3 & 5 and owner helper trigger functions
    op.execute("DROP FUNCTION operations.guard_finalization_transition() RESTRICT")
    op.execute("DROP FUNCTION industrial.enforce_terminal_execution_freeze() RESTRICT")

    op.execute("SET LOCAL ROLE taqamind_publication_broker")
    for fn in (
        (
            "ml.promote_model_version(UUID, TEXT, UUID, TEXT, TEXT, TEXT, UUID, BIGINT, UUID, "
            "UUID, NUMERIC, NUMERIC, TEXT)"
        ),
        "optimization.record_human_operational_approval(UUID, UUID, TEXT, TEXT, TEXT)",
        (
            "analytics.approve_energy_tariff(UUID, TEXT, TEXT, TEXT, NUMERIC, NUMERIC, TSTZRANGE, "
            "JSONB, TEXT)"
        ),
        (
            "analytics.approve_material_price(UUID, TEXT, TEXT, TEXT, NUMERIC, TEXT, "
            "TSTZRANGE, TEXT, TEXT)"
        ),
        (
            "industrial.publish_verified_observed_measurement(BIGINT, BIGINT, TEXT, UUID, UUID, "
            "TEXT, TEXT, TEXT, NUMERIC, TEXT, TEXT, TIMESTAMPTZ, BOOLEAN)"
        ),
        (
            "industrial.publish_record_lineage_event(BIGINT, BIGINT, TEXT, UUID, UUID, INTEGER, "
            "TEXT, TEXT, TEXT, TEXT, BIGINT)"
        ),
        (
            "industrial.publish_dataset_validation_readiness(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "INTEGER, INTEGER, JSONB, UUID, TEXT)"
        ),
        (
            "integration.publish_integrated_decision_evidence(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "TEXT, TEXT, TEXT, TEXT, UUID)"
        ),
        (
            "optimization.publish_optimization_result(BIGINT, BIGINT, TEXT, UUID, UUID, TEXT, "
            "NUMERIC, BOOLEAN, TEXT, TEXT, UUID)"
        ),
        (
            "analytics.publish_monitoring_match(BIGINT, BIGINT, TEXT, UUID, BIGINT, TEXT, "
            "NUMERIC, NUMERIC, NUMERIC, TEXT, TEXT)"
        ),
        (
            "analytics.publish_observed_financial_outcome(BIGINT, BIGINT, TEXT, TEXT, TEXT, "
            "UUID, UUID, UUID, TEXT, NUMERIC, TSTZRANGE, UUID, UUID, TEXT)"
        ),
        (
            "analytics.publish_indicative_financial_outcome(BIGINT, BIGINT, TEXT, UUID, TEXT, "
            "TEXT, UUID, UUID, TEXT, NUMERIC, BOOLEAN, UUID, TEXT, TIMESTAMPTZ)"
        ),
        (
            "ml.publish_prediction_execution(BIGINT, BIGINT, TEXT, UUID, UUID, UUID, TEXT, "
            "TEXT, UUID, BOOLEAN, JSONB)"
        ),
        (
            "ml.publish_model_version(BIGINT, BIGINT, TEXT, UUID, UUID, TEXT, TEXT, TEXT, "
            "TEXT, NUMERIC, JSONB, UUID)"
        ),
    ):
        op.execute(f"DROP FUNCTION {fn} RESTRICT")

    op.execute("SET LOCAL ROLE taqamind_job_broker")
    for fn in (
        "approve_tenant_lifecycle_request(UUID, BOOLEAN)",
        "submit_tenant_lifecycle_request(TEXT, UUID, UUID)",
        "fail_durable_job(BIGINT, BIGINT, TEXT, BOOLEAN, TEXT, TEXT)",
        "reclaim_expired_durable_jobs(INTEGER)",
        "enforce_publication_finalized()",
        "enforce_finalization_committed()",
        "commit_job_finalization(BIGINT, BIGINT, TEXT)",
        "begin_job_finalization(BIGINT, BIGINT, TEXT, TEXT)",
        "complete_durable_job(BIGINT, BIGINT, TEXT, TEXT, UUID)",
        "request_cancel_durable_job(BIGINT)",
        "heartbeat_durable_job(BIGINT, BIGINT, TEXT, INTEGER)",
        "claim_next_durable_job(TEXT, INTEGER)",
        (
            "submit_durable_job(UUID, TEXT, TEXT, JSONB, UUID, UUID, UUID, UUID, UUID, "
            "UUID, UUID, UUID, UUID, UUID, UUID, UUID, UUID, TEXT, INTEGER, SMALLINT)"
        ),
        "_actor_job_authority(UUID, UUID, UUID, TEXT)",
    ):
        op.execute(f"DROP FUNCTION operations.{fn} RESTRICT")
    op.execute("SET LOCAL ROLE taqamind_owner")

    op.execute(
        "REVOKE SELECT (user_id, account_status, deleted_at) ON identity.users "
        "FROM taqamind_job_broker"
    )
    op.execute("REVOKE USAGE ON SCHEMA industrial FROM taqamind_job_broker")
    op.execute(
        "REVOKE USAGE ON SCHEMA ml, analytics, optimization, integration, operations "
        "FROM taqamind_job_broker, taqamind_publication_broker, taqamind_artifact_broker, "
        "taqamind_api, taqamind_worker, taqamind_maintenance"
    )
    op.execute(
        "REVOKE USAGE ON SCHEMA identity FROM taqamind_job_broker, taqamind_publication_broker"
    )
    op.execute("REVOKE USAGE ON SCHEMA audit FROM taqamind_job_broker")
