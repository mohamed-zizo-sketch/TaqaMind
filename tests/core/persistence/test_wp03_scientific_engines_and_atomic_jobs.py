"""DB-WP03 live PG17 tests for ML/Analytics/Optimization/Integration/Operations & Concurrency."""

from __future__ import annotations

import hashlib
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from taqamind.core.persistence import (
    AnalyticsRepository,
    ArtifactLifecycleRepository,
    AuthPersistenceRepository,
    Database,
    DatabaseAuthorizationError,
    DatabaseConfig,
    DatabaseIntegrityError,
    DatabaseRole,
    IndustrialDataRepository,
    IntegrationRepository,
    LocalIsolatedArtifactStore,
    MLRepository,
    ObservedMeasurementPublicationRow,
    OperationsRepository,
    OptimizationRepository,
    PersistenceError,
    ScientificCatalogReconciler,
    SessionContextBinder,
    SigningKeyLifecycleManager,
    TenancyRepository,
    scientific_manifest_entry,
)
from tests.core.persistence._publication_v2 import (
    begin_with_entries,
    model_entry,
    optimization_entry,
    prediction_entries,
)

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires an explicitly marked disposable foundation database.",
)

ROOT = Path(__file__).resolve().parents[3]


def _make_role_db(role: DatabaseRole) -> Database:
    env_file = os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    cfg = DatabaseConfig.from_env(role=role, env_file=env_file)
    if cfg.host != "127.0.0.1" or cfg.database != "taqamind":
        pytest.fail("Live DB-WP03 tests require local disposable taqamind DB.")
    return Database(cfg)


@pytest.fixture()
def live_wp03_env(tmp_path):
    config = Config(str(ROOT / "alembic.ini"))
    migrator = _make_role_db(DatabaseRole.MIGRATOR)
    with migrator.engine.connect() as conn:
        identity = conn.exec_driver_sql(
            """SELECT session_user, pg_catalog.shobj_description(oid, 'pg_database'),
                      pg_catalog.inet_server_addr() = inet '127.0.0.1'
                 FROM pg_catalog.pg_database WHERE datname = current_database()"""
        ).one()
        if tuple(identity) != (
            "taqamind_migrator",
            "TaqaMind disposable DB-WP01 verification",
            True,
        ):
            pytest.fail("Refused to run live WP03 tests against unmarked database.")
    command.upgrade(config, "head")

    roles = {
        "migrator": migrator,
        "maint": _make_role_db(DatabaseRole.MAINTENANCE),
        "auth": _make_role_db(DatabaseRole.AUTH),
        "api": _make_role_db(DatabaseRole.APPLICATION),
        "scanner": _make_role_db(DatabaseRole.SCANNER),
        "worker": _make_role_db(DatabaseRole.WORKER),
        "blob_store": LocalIsolatedArtifactStore(tmp_path / "blobs"),
    }
    with roles["maint"].engine.begin() as conn:
        SigningKeyLifecycleManager.initialize_key(conn)
    with migrator.engine.begin() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
        ScientificCatalogReconciler.sync_to_database(conn)

    try:
        yield roles
    finally:
        with migrator.engine.begin() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys NO FORCE ROW LEVEL SECURITY"
            )
            conn.exec_driver_sql("DELETE FROM identity.context_signing_keys")
            conn.exec_driver_sql(
                "ALTER TABLE identity.context_signing_keys FORCE ROW LEVEL SECURITY"
            )
        for key in ("worker", "scanner", "api", "auth", "maint", "migrator"):
            roles[key].dispose()


def _create_tenant_actor(env, *, sector: str = "food_beverage", proc: str = "bakery"):
    auth_repo = AuthPersistenceRepository()
    with env["auth"].engine.begin() as conn:
        u1 = auth_repo.create_user_with_password(
            conn,
            email=f"u1-{uuid4()}@taqamind.example",
            display_name="Primary Actor",
            raw_password="WP03Password#2026!",
        )
        u2 = auth_repo.create_user_with_password(
            conn,
            email=f"u2-{uuid4()}@taqamind.example",
            display_name="Secondary Admin",
            raw_password="WP03Password#2026!",
        )
        org_id, admin_role_id, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"wp03-org-{uuid4().hex[:8]}",
            display_name="WP03 Tenant",
            kms_key_alias="kms/local/test",
            initial_admin_user_id=u1.user_id,
        )
        s1 = auth_repo.create_session(
            conn,
            user_id=u1.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=s1.raw_token)
        TenancyRepository.assign_membership(conn, user_id=u2.user_id, role_id=admin_role_id)
        fac = TenancyRepository.create_factory(
            conn,
            organization_id=org_id,
            sector_code=sector,
            factory_code="BAK-01",
            display_name="Bakery Plant 01",
        )
        TenancyRepository.enable_factory_process(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code=sector,
            process_code=proc,
        )
        if sector == "food_beverage":
            TenancyRepository.enable_factory_process(
                conn,
                organization_id=org_id,
                factory_id=fac.factory_id,
                sector_code="food_beverage",
                process_code="dairy",
            )
    with env["auth"].engine.begin() as conn:
        s2 = auth_repo.create_session(
            conn,
            user_id=u2.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )

    return org_id, fac.factory_id, u1.user_id, u2.user_id, s1.raw_token, s2.raw_token


def _admit_clean_artifact(env, *, api_token: str, factory_id, content: bytes):
    sha = hashlib.sha256(content).hexdigest()
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=api_token)
        handle = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=factory_id,
            content_sha256=sha,
            byte_size=len(content),
            media_type="application/json",
            kms_key_ref="kms/local/test",
            classification="confidential_customer",
            artifact_scope="factory",
        )
    env["blob_store"].write_staged_blob(
        storage_bucket=handle.storage_bucket,
        storage_key=handle.storage_key,
        storage_generation=handle.storage_generation,
        content=content,
    )
    scan_res = env["blob_store"].verify_and_scan_blob(
        storage_bucket=handle.storage_bucket,
        storage_key=handle.storage_key,
        storage_generation=handle.storage_generation,
    )
    with env["scanner"].engine.begin() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=handle.artifact_id,
            storage_generation=handle.storage_generation,
            verified_sha256=scan_res.verified_sha256,
            verified_byte_size=scan_res.verified_byte_size,
            storage_bucket=handle.storage_bucket,
            storage_key=handle.storage_key,
            scan_status=scan_res.scan_status,
            scanner_attestation_sha256=scan_res.scanner_attestation_sha256,
        )
    return handle, sha


def test_full_scientific_engines_obs01_db_d01_to_d03_and_dual_control(live_wp03_env) -> None:
    env = live_wp03_env
    org_id, fac_id, u1_id, u2_id, tok1, tok2 = _create_tenant_actor(env)
    org2_id, _, _, _, tok_other_org, _ = _create_tenant_actor(env)

    art_data, data_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"ds":1}'
    )
    art_split, split_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"sp":1}'
    )
    art_model, _ = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b"MODEL_BIN"
    )
    art_ev0, _ = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"initial_model_review":true}'
    )
    art_ev1, ev1_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"cmp":1}'
    )
    art_pred, pred_sha = _admit_clean_artifact(
        env,
        api_token=tok1,
        factory_id=fac_id,
        content=b'{"synthetic_reference":true,"rejections":{"99":"missing synthetic predictor"}}',
    )
    art_fin, fin_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"fin":1}'
    )
    art_or_req, orr_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"orq":1}'
    )
    art_or_prob, orp_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"orp":1}'
    )
    art_or_att, ora_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"ora":1}'
    )
    art_cei, cei_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"cei":1}'
    )
    art_obs_src, obs_sha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"obs":1}'
    )

    # Org-scoped export artifact for tenant_lifecycle_requests test
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        art_export = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=None,
            content_sha256="7" * 64,
            byte_size=32,
            media_type="application/zip",
            kms_key_ref="kms/local/test",
            classification="confidential_customer",
            artifact_scope="organization",
        )
    with env["scanner"].engine.begin() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=art_export.artifact_id,
            storage_generation=art_export.storage_generation,
            verified_sha256="7" * 64,
            verified_byte_size=32,
            storage_bucket=art_export.storage_bucket,
            storage_key=art_export.storage_key,
            scan_status="clean",
            scanner_attestation_sha256="8" * 64,
        )

    now = datetime.now(UTC)
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        up = IndustrialDataRepository.record_upload(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            artifact_id=art_data.artifact_id,
            uploaded_by_user_id=u1_id,
            sanitized_filename="bakery.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            purpose="training",
            display_name="Bakery Waste Dataset",
        )
        rev = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_id=ds.dataset_id,
            revision_number=1,
            upload_id=up.upload_id,
            artifact_id=art_data.artifact_id,
            row_count=100,
            canonical_content_sha256=data_sha,
            contract_sha256="1" * 64,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=["temp", "waste"],
        )
        # Another dataset for DAIRY (different task scope) to prove DB-D01!
        ds_dairy = IndustrialDataRepository.create_dataset(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="dairy",
            task_id="pre_production_waste_kg",
            purpose="training",
            display_name="Dairy Waste Dataset",
        )
        rev_dairy = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_id=ds_dairy.dataset_id,
            revision_number=1,
            upload_id=up.upload_id,
            artifact_id=art_data.artifact_id,
            row_count=100,
            canonical_content_sha256=data_sha,
            contract_sha256="1" * 64,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=["temp", "waste"],
        )

        split = MLRepository.create_preprocessing_split(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_revision_id=rev.revision_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            split_strategy="time_blocked",
            preparation_semantic_sha256=split_sha,
            split_manifest_artifact_id=art_split.artifact_id,
            train_row_count=70,
            val_row_count=15,
            test_row_count=15,
        )
        trun = MLRepository.create_training_run(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            dataset_revision_id=rev.revision_id,
            split_id=split.split_id,
            requested_by_user_id=u1_id,
            candidate_config={"model": "gbm", "seed": 42},
        )
        train_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="ml_train",
            idempotency_key="ml-train-01",
            payload={"run_id": str(trun.training_run_id)},
            training_run_id=trun.training_run_id,
        )
        # DB-D03: quota row must be initialized on first submit!
        quota = OperationsRepository.get_tenant_resource_quota(conn, organization_id=org_id)
        assert quota is not None and quota.active_leased_jobs == 0

        # Analytics approvals & GiST overlap exclusion check
        mdef = AnalyticsRepository.create_metric_definition(
            conn,
            organization_id=org_id,
            metric_code="waste_cost_usd",
            sector_code="food_beverage",
            platform_module="waste",
            formula_version="1.0.0",
            unit_code="USD",
            assumptions={"basis": "standard_cost"},
            definition_sha256="9" * 64,
        )
        assert mdef.metric_code == "waste_cost_usd"

        price_id = AnalyticsRepository.approve_material_price(
            conn,
            factory_id=fac_id,
            material_code="DOUGH_BASE",
            price_kind="virgin_input",
            currency_code="USD",
            unit_price=Decimal("3.250000"),
            unit_code="kg",
            effective_from=now - timedelta(days=10),
            effective_to=now + timedelta(days=20),
            policy_version="v1",
            content_sha256="a" * 64,
        )
        tariff_id = AnalyticsRepository.approve_energy_tariff(
            conn,
            factory_id=fac_id,
            billing_scope="oven_line",
            tariff_mode="tou",
            currency_code="USD",
            rate_per_kwh=Decimal("0.140000"),
            demand_charge=Decimal("25.000000"),
            effective_from=now - timedelta(days=10),
            effective_to=now + timedelta(days=20),
            tariff_schedule={"peak_kwh": "0.18"},
            content_sha256="b" * 64,
        )

    # GiST overlapping range rejected with 23P01!
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        with pytest.raises(PersistenceError) as overlap_exc:
            AnalyticsRepository.approve_material_price(
                conn,
                factory_id=fac_id,
                material_code="DOUGH_BASE",
                price_kind="virgin_input",
                currency_code="USD",
                unit_price=Decimal("4.000000"),
                unit_code="kg",
                effective_from=now,
                effective_to=now + timedelta(days=5),
                policy_version="v2",
                content_sha256="c" * 64,
            )
        assert overlap_exc.value.sqlstate == "23P01"
        conn.rollback()

    # Worker completes ml_train -> model_versions + DB-D02 training_runs = 'succeeded'
    worker_id = "sci-worker-01"
    with env["worker"].engine.begin() as wconn:
        j = OperationsRepository.claim_next_durable_job(wconn, worker_id=worker_id)
        assert j is not None and j.job_id == train_job.job_id
        model = dict(
            training_run_id=trun.training_run_id,
            model_artifact_id=art_model.artifact_id,
            contract_sha256="1" * 64,
            implementation_sha256="2" * 64,
            preparation_semantic_sha256=split_sha,
            primary_metric_name="mae",
            primary_metric_value=Decimal("1.150000"),
        )
        begin_with_entries(wconn, j, worker_id, model_entry(model, trun, {"mae": 1.15}))
        mvid1, vnum1 = MLRepository.publish_model_version(
            wconn,
            job_id=j.job_id,
            fencing_token=j.fencing_token,
            worker_id=worker_id,
            **model,
            metrics={"mae": 1.15},
        )
        assert vnum1 == 1
        OperationsRepository.commit_job_finalization(
            wconn, job_id=j.job_id, fencing_token=j.fencing_token, worker_id=worker_id
        )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        tr_after = MLRepository.get_training_run(
            conn, organization_id=org_id, factory_id=fac_id, training_run_id=trun.training_run_id
        )
        assert tr_after is not None and tr_after.status == "succeeded"

        # Register MV1 -> Active Generation 1
        reg_rcpt = MLRepository.promote_model_version(
            conn,
            factory_id=fac_id,
            action="promote",
            operation_id=uuid4(),
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            expected_active_model_version_id=None,
            expected_generation=0,
            to_model_version_id=mvid1,
            comparison_evidence_artifact_id=art_ev0.artifact_id,
            active_mae=None,
            challenger_mae=None,
            reason="Initial bakery active model",
        )
        assert reg_rcpt.active_generation == 1

        # DB-D01: Using dairy revision with bakery model rejected at submit_durable_job!
        with pytest.raises(DatabaseIntegrityError), conn.begin_nested():
            OperationsRepository.submit_durable_job(
                conn,
                factory_id=fac_id,
                job_type="ml_predict",
                idempotency_key="bad-cross-proc-pred",
                payload={"x": 1},
                model_version_id=mvid1,
                dataset_revision_id=rev_dairy.revision_id,
                engineered_revision_id=rev_dairy.revision_id,
            )

    # Contract drift for a revision in the very same task is also rejected.
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        drift = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_id=rev.dataset_id,
            revision_number=2,
            parent_revision_id=rev.revision_id,
            upload_id=rev.upload_id,
            artifact_id=rev.artifact_id,
            row_count=rev.row_count,
            canonical_content_sha256=rev.canonical_content_sha256,
            contract_sha256="0" * 64,
            schema_fingerprint_sha256=rev.schema_fingerprint_sha256,
            feature_identities=rev.feature_identities_jsonb,
        )
        with pytest.raises(DatabaseIntegrityError) as drift_error, conn.begin_nested():
            OperationsRepository.submit_durable_job(
                conn,
                factory_id=fac_id,
                job_type="ml_predict",
                idempotency_key="same-task-wrong-contract",
                payload={"drift": True},
                model_version_id=mvid1,
                dataset_revision_id=rev.revision_id,
                engineered_revision_id=drift.revision_id,
            )
        assert drift_error.value.sqlstate == "22023"

    # Second training run -> MV2 -> concurrent CAS promotion race (Barrier(2))
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        trun2 = MLRepository.create_training_run(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            dataset_revision_id=rev.revision_id,
            split_id=split.split_id,
            requested_by_user_id=u1_id,
            candidate_config={"model": "gbm_v2"},
        )
        OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="ml_train",
            idempotency_key="ml-train-02",
            payload={"run": 2},
            training_run_id=trun2.training_run_id,
        )
    with env["worker"].engine.begin() as wconn:
        j2 = OperationsRepository.claim_next_durable_job(wconn, worker_id=worker_id)
        model = dict(
            training_run_id=trun2.training_run_id,
            model_artifact_id=art_model.artifact_id,
            contract_sha256="1" * 64,
            implementation_sha256="2" * 64,
            preparation_semantic_sha256=split_sha,
            primary_metric_name="mae",
            primary_metric_value=Decimal("0.920000"),
        )
        begin_with_entries(wconn, j2, worker_id, model_entry(model, trun2, {"mae": 0.92}, mvid1))
        mvid2, vnum2 = MLRepository.publish_model_version(
            wconn,
            job_id=j2.job_id,
            fencing_token=j2.fencing_token,
            worker_id=worker_id,
            **model,
            metrics={"mae": 0.92},
            previous_model_version_id=mvid1,
        )
        assert vnum2 == 2
        OperationsRepository.commit_job_finalization(
            wconn, job_id=j2.job_id, fencing_token=j2.fencing_token, worker_id=worker_id
        )

    art_ev2, _ = _admit_clean_artifact(env, api_token=tok1, factory_id=fac_id, content=b'{"cmp":2}')
    barrier = Barrier(2)
    op_a, op_b = uuid4(), uuid4()

    def _race_promote(op_id, ev_aid):
        db_local = _make_role_db(DatabaseRole.APPLICATION)
        try:
            with db_local.engine.begin() as lconn:
                SessionContextBinder.bind_verified_session(lconn, raw_session_token=tok1)
                barrier.wait(timeout=10)
                return MLRepository.promote_model_version(
                    lconn,
                    factory_id=fac_id,
                    action="promote",
                    operation_id=op_id,
                    sector_code="food_beverage",
                    process_code="bakery",
                    task_id="pre_production_waste_kg",
                    expected_active_model_version_id=mvid1,
                    expected_generation=1,
                    to_model_version_id=mvid2,
                    comparison_evidence_artifact_id=ev_aid,
                    active_mae=Decimal("1.150000"),
                    challenger_mae=Decimal("0.920000"),
                    reason="CAS promote challenger",
                )
        finally:
            db_local.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_race_promote, op_a, art_ev1.artifact_id)
        f2 = pool.submit(_race_promote, op_b, art_ev2.artifact_id)
        wins, losses = [], []
        winning_op = None
        for op_id, fut in ((op_a, f1), (op_b, f2)):
            try:
                wins.append(fut.result())
                winning_op = op_id
            except PersistenceError as exc:
                losses.append(exc)
        assert len(wins) == 1 and wins[0].active_generation == 2
        assert len(losses) == 1 and losses[0].sqlstate == "40001"

    # Idempotent replay on winning_op returns replayed=True!
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        rep = MLRepository.promote_model_version(
            conn,
            factory_id=fac_id,
            action="promote",
            operation_id=winning_op,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            expected_active_model_version_id=mvid1,
            expected_generation=1,
            to_model_version_id=mvid2,
            comparison_evidence_artifact_id=(
                art_ev1.artifact_id if winning_op == op_a else art_ev2.artifact_id
            ),
            active_mae=Decimal("1.150000"),
            challenger_mae=Decimal("0.920000"),
            reason="CAS promote challenger",
        )
        assert rep.replayed is True and rep.active_generation == 2

    # Integrated CEI 4-table atomic job + DB-D02 completion sync + OBS-01 jobs
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        spol = OptimizationRepository.create_solver_policy(
            conn,
            organization_id=org_id,
            solver_engine="highs",
            policy_version="1.0.0",
            max_time_seconds=60,
            mip_gap_tolerance=Decimal("0.00100000"),
            deterministic_seed=777,
            policy_config={"presolve": True},
            policy_sha256="1" * 64,
        )
        oreq = OptimizationRepository.create_optimization_request(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            operation_type="allocation",
            requested_by_user_id=u1_id,
            idempotency_key="or-req-01",
            request_payload_sha256=orr_sha,
            canonical_request_artifact_id=art_or_req.artifact_id,
        )
        oscen = OptimizationRepository.create_optimization_scenario(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            opt_request_id=oreq.opt_request_id,
            solver_policy_id=spol.solver_policy_id,
            scenario_name="baseline-alloc",
            problem_digest_sha256=orp_sha,
            canonical_problem_artifact_id=art_or_prob.artifact_id,
            constraints_summary={"shift_hours": 8},
        )
        resv = IntegrationRepository.reserve_idempotency(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            workflow_kind="customer_decision",
            scope_fingerprint_sha256="2" * 64,
            idempotency_key="cei-wf-01",
            request_sha256="3" * 64,
            lease_expires_at=now + timedelta(minutes=15),
        )
        assert resv.reservation_state == "reserved"
        wf = IntegrationRepository.create_integrated_workflow(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            workflow_kind="customer_decision",
            request_id=uuid4(),
            requested_by_user_id=u1_id,
        )
        cei_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="integrated_cei",
            idempotency_key="cei-job-01",
            payload={"workflow_id": str(wf.workflow_id)},
            workflow_id=wf.workflow_id,
            model_version_id=mvid2,
            dataset_revision_id=rev.revision_id,
            engineered_revision_id=rev.revision_id,
            opt_request_id=oreq.opt_request_id,
            scenario_id=oscen.scenario_id,
            price_id=price_id,
            tariff_id=tariff_id,
        )

    prediction = dict(
        model_version_id=mvid2,
        request_revision_id=rev.revision_id,
        engineered_revision_id=rev.revision_id,
        receipt_sha256="1" * 64,
        payload_sha256=pred_sha,
        canonical_payload_artifact_id=art_pred.artifact_id,
        is_synthetic_reference=True,
    )
    prediction_rows = [
        dict(
            observation_id=f"obs-{i + 1}",
            record_id=f"rec-{i + 1}",
            row_position=i,
            predicted_value="5.5",
            prediction_status="issued",
        )
        for i in range(rev.row_count)
    ]
    prediction_rows[-1] = {
        **prediction_rows[-1],
        "predicted_value": None,
        "prediction_status": "abstained",
    }
    optimization = dict(
        opt_request_id=oreq.opt_request_id,
        scenario_id=oscen.scenario_id,
        solver_status="optimal",
        objective_value=Decimal("100.000000"),
        effective_policy_consistent=True,
        operation_digest_sha256="4" * 64,
        attestation_digest_sha256=ora_sha,
        canonical_attestation_artifact_id=art_or_att.artifact_id,
    )
    decision = dict(
        workflow_id=wf.workflow_id,
        dependency_binding_sha256="5" * 64,
        projection_sha256="6" * 64,
        economics_sha256="7" * 64,
        evidence_sha256=cei_sha,
        issuance_receipt_sha256=prediction["receipt_sha256"],
        canonical_evidence_artifact_id=art_cei.artifact_id,
    )

    def publish_cei(
        conn,
        job,
        worker,
        *,
        omit_decision=False,
        substitute_edge=False,
        substitute_receipt=False,
        wrong_prediction_artifact=False,
        invented_abstention_value=False,
    ):
        def result_ref(kind):
            storage_key = f"taqamind.pub.v1:{org_id}:{job.job_id}:{kind}".encode()
            return UUID(hex=hashlib.md5(storage_key, usedforsecurity=False).hexdigest())

        pred_ref = result_ref("prediction_execution")
        parent = (
            {**prediction, "payload_sha256": "2" * 64} if wrong_prediction_artifact else prediction
        )
        children = (
            [*prediction_rows[:-1], {**prediction_rows[-1], "predicted_value": "0"}]
            if invented_abstention_value
            else prediction_rows
        )
        issued_decision = (
            {**decision, "issuance_receipt_sha256": "8" * 64} if substitute_receipt else decision
        )
        finance = dict(
            prediction_id=pred_ref,
            platform_module="waste",
            accounting_scope="standard_cost",
            price_id=price_id,
            tariff_id=tariff_id,
            currency_code="USD",
            indicative_amount=Decimal("17.875000"),
            is_synthetic_reference=True,
            canonical_evidence_artifact_id=art_fin.artifact_id,
            evidence_sha256=fin_sha,
            as_of=now,
        )
        begin_with_entries(
            conn,
            job,
            worker,
            *prediction_entries(parent, children),
            scientific_manifest_entry(
                "indicative_financial_outcome",
                {
                    **finance,
                    "is_realized_savings": False,
                },
            ),
            optimization_entry(optimization, oreq, oscen, spol, ora_sha),
            scientific_manifest_entry(
                "integrated_decision_evidence",
                {
                    **issued_decision,
                    "non_execution_attestation": True,
                    "prediction_id": uuid4() if substitute_edge else pred_ref,
                    "indicative_outcome_id": result_ref("indicative_financial_outcome"),
                    "opt_result_id": result_ref("optimization_result"),
                },
            ),
        )
        attempt = dict(job_id=job.job_id, fencing_token=job.fencing_token, worker_id=worker)
        pred_id = MLRepository.publish_prediction_execution(
            conn,
            **attempt,
            **parent,
            rows=children,
        )
        assert pred_id == pred_ref
        assert AnalyticsRepository.publish_indicative_financial_outcome(
            conn,
            **attempt,
            **finance,
        ) == result_ref("indicative_financial_outcome")
        or_id = OptimizationRepository.publish_optimization_result(conn, **attempt, **optimization)
        assert or_id == result_ref("optimization_result")
        if not omit_decision:
            assert IntegrationRepository.publish_integrated_decision_evidence(
                conn,
                **attempt,
                **issued_decision,
            ) == result_ref("integrated_decision_evidence")
        OperationsRepository.commit_job_finalization(conn, **attempt)
        return pred_id, or_id

    # Neither a missing result nor an incorrect dependency commitment may leave partial evidence.
    for options in (
        {"omit_decision": True},
        {"substitute_edge": True},
        {"substitute_receipt": True},
        {"wrong_prediction_artifact": True},
        {"invented_abstention_value": True},
    ):
        with pytest.raises(DatabaseIntegrityError) as partial_error:
            with env["worker"].engine.begin() as wconn:
                worker = "bad-partial-worker"
                jc = OperationsRepository.claim_next_durable_job(wconn, worker_id=worker)
                assert jc is not None and jc.job_id == cei_job.job_id
                publish_cei(wconn, jc, worker, **options)
        assert partial_error.value.sqlstate == "23514"

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        assert (
            MLRepository.list_prediction_executions(conn, organization_id=org_id, factory_id=fac_id)
            == []
        )
        assert (
            AnalyticsRepository.list_indicative_outcomes(
                conn, organization_id=org_id, factory_id=fac_id
            )
            == []
        )
        assert (
            OptimizationRepository.list_optimization_results(
                conn, organization_id=org_id, factory_id=fac_id
            )
            == []
        )

    with env["worker"].engine.begin() as wconn:
        jc = OperationsRepository.claim_next_durable_job(wconn, worker_id=worker_id)
        assert jc is not None and jc.job_id == cei_job.job_id
        pred_id, or_res_id = publish_cei(wconn, jc, worker_id)

    # Verify DB-D02 workflow completion sync + human approval + OBS-01 jobs
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        wf_done = IntegrationRepository.get_integrated_workflow(
            conn, organization_id=org_id, factory_id=fac_id, workflow_id=wf.workflow_id
        )
        assert (
            wf_done is not None
            and wf_done.status == "completed"
            and wf_done.opt_result_id == or_res_id
        )
        stored_rows = MLRepository.list_prediction_rows(
            conn,
            organization_id=org_id,
            prediction_id=pred_id,
        )
        assert len(stored_rows) == rev.row_count
        assert stored_rows[-1].prediction_status == "abstained"
        assert stored_rows[-1].predicted_value is None
        approval_id = OptimizationRepository.record_human_operational_approval(
            conn,
            factory_id=fac_id,
            opt_result_id=or_res_id,
            decision_status="approved",
            approval_rationale="Shift supervisor verified kiln constraints",
            approval_signature_sha256="9" * 64,
        )
        assert approval_id is not None
        or_list = OptimizationRepository.list_optimization_results(
            conn, organization_id=org_id, factory_id=fac_id, opt_request_id=oreq.opt_request_id
        )
        assert or_list[0].is_approved_operational_decision is False
        approvals = OptimizationRepository.list_human_operational_approvals(
            conn, organization_id=org_id, factory_id=fac_id, opt_result_id=or_res_id
        )
        assert len(approvals) == 1
        assert approvals[0].human_approval_id == approval_id
        assert approvals[0].decision_status == "approved"
        assert approvals[0].approved_by_user_id == u1_id

        # OBS-01: verify measurements and reconcile monitoring; ledger publication is gated.
        batch = IndustrialDataRepository.submit_observation_batch(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="food_beverage",
            process_code="bakery",
            source_artifact_id=art_obs_src.artifact_id,
            submitted_by_user_id=u1_id,
            batch_label="bakery-obs-01",
            observation_payload_sha256=obs_sha,
            row_count=2,
            dataset_revision_id=rev.revision_id,
        )
        j_meas = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="observation_verification",
            idempotency_key="obs01-meas",
            payload={"b": 1},
            submission_batch_id=batch.submission_batch_id,
        )
        with pytest.raises(DatabaseIntegrityError) as observed_denied, conn.begin_nested():
            OperationsRepository.submit_durable_job(
                conn,
                factory_id=fac_id,
                job_type="financial_reconciliation",
                idempotency_key="obs01-fin",
                payload={"f": 1},
                measurement_revision_id=rev.revision_id,
                price_id=price_id,
                tariff_id=tariff_id,
            )
        assert observed_denied.value.sqlstate == "23514"

    measurements = tuple(
        ObservedMeasurementPublicationRow(
            event_id=f"evt-bak-{i}",
            observation_id=f"obs-{i}",
            metric_code="waste_kg",
            measured_value=Decimal("5.200000"),
            unit_code="kg",
            receipt_sha256="e" * 64,
            measured_at=now,
            is_synthetic_reference=True,
        )
        for i in (1, 2)
    )
    with env["worker"].engine.begin() as wconn:
        assert not wconn.execute(
            text("""
            SELECT pg_catalog.has_function_privilege(current_user,
                'analytics.publish_observed_financial_outcome(bigint,bigint,text,text,text,'
                'uuid,uuid,uuid,text,numeric,tstzrange,uuid,uuid,text)', 'EXECUTE')
        """)
        ).scalar_one()
        jw = OperationsRepository.claim_next_durable_job(wconn, worker_id=worker_id)
        assert jw is not None and jw.job_id == j_meas.job_id
        attempt = dict(job_id=jw.job_id, fencing_token=jw.fencing_token, worker_id=worker_id)
        begin_with_entries(
            wconn,
            jw,
            worker_id,
            *(
                scientific_manifest_entry(
                    "verified_observed_measurement",
                    {
                        **row.model_dump(),
                        "revision_id": rev.revision_id,
                    },
                )
                for row in measurements
            ),
        )
        assert (
            OperationsRepository.publish_observed_batch_v2(
                wconn,
                **attempt,
                revision_id=rev.revision_id,
                submission_batch_id=batch.submission_batch_id,
                rows=measurements,
            )
            == 2
        )
        OperationsRepository.commit_job_finalization(wconn, **attempt)

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        observed = IndustrialDataRepository.list_observed_measurements(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
        )
        observed = [row for row in observed if row.revision_id == rev.revision_id]
        assert {row.observation_id for row in observed} == {"obs-1", "obs-2"}
        with pytest.raises(DatabaseIntegrityError) as standalone_denied, conn.begin_nested():
            OperationsRepository.submit_durable_job(
                conn, factory_id=fac_id, job_type="monitoring_reconciliation",
                idempotency_key="obs01-mon", payload={"m": 1}, prediction_id=pred_id,
                measurement_revision_id=rev.revision_id,
            )
        assert standalone_denied.value.sqlstate == "23514"
    with env["worker"].read_transaction() as conn:
        assert not conn.execute(text(
            "SELECT pg_catalog.has_function_privilege(current_user, "
            "'analytics.publish_monitoring_batch_v2(bigint,bigint,text,uuid,jsonb)', 'EXECUTE')"
        )).scalar_one()

    # Tenant lifecycle dual-control + Cross-tenant RLS isolation check
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        lreq_id = OperationsRepository.submit_tenant_lifecycle_request(
            conn, request_type="export", export_artifact_id=art_export.artifact_id
        )
    with env["api"].engine.connect() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        with pytest.raises(DatabaseAuthorizationError):
            OperationsRepository.approve_tenant_lifecycle_request(
                conn, lifecycle_request_id=lreq_id, approve=True
            )
        conn.rollback()
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok2)
        assert (
            OperationsRepository.approve_tenant_lifecycle_request(
                conn, lifecycle_request_id=lreq_id, approve=True
            )
            == "approved"
        )

    # Org 2 MUST see 0 rows of Org 1 across all WP03 schemas
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok_other_org)
        assert (
            MLRepository.list_prediction_executions(conn, organization_id=org_id, factory_id=fac_id)
            == []
        )
        assert (
            AnalyticsRepository.list_observed_outcomes(
                conn, organization_id=org_id, factory_id=fac_id
            )
            == []
        )
        assert (
            OptimizationRepository.list_optimization_results(
                conn, organization_id=org_id, factory_id=fac_id
            )
            == []
        )
        assert (
            IntegrationRepository.list_integrated_workflows(
                conn, organization_id=org_id, factory_id=fac_id
            )
            == []
        )
        assert (
            OperationsRepository.get_durable_job(
                conn, organization_id=org_id, job_id=cei_job.job_id
            )
            is None
        )
        assert org2_id != org_id


def test_job_concurrency_idempotency_cancellation_reclaim_and_auth_revocation(
    live_wp03_env,
) -> None:
    env = live_wp03_env
    org_id, fac_id, u1_id, _, tok1, tok2 = _create_tenant_actor(
        env, sector="iron_manufacturing", proc="eaf_meltshop"
    )
    art_d, dsha = _admit_clean_artifact(
        env, api_token=tok1, factory_id=fac_id, content=b'{"eaf":1}'
    )
    art_s, ssha = _admit_clean_artifact(env, api_token=tok1, factory_id=fac_id, content=b'{"sp":1}')

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        up = IndustrialDataRepository.record_upload(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="iron_manufacturing",
            process_code="eaf_meltshop",
            artifact_id=art_d.artifact_id,
            uploaded_by_user_id=u1_id,
            sanitized_filename="eaf.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="iron_manufacturing",
            process_code="eaf_meltshop",
            task_id="eaf_metallic_waste_loss_prediction",
            purpose="training",
            display_name="EAF Power",
        )
        rev = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_id=ds.dataset_id,
            revision_number=1,
            upload_id=up.upload_id,
            artifact_id=art_d.artifact_id,
            row_count=50,
            canonical_content_sha256=dsha,
            contract_sha256="1" * 64,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=["mw"],
        )
        split = MLRepository.create_preprocessing_split(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            dataset_revision_id=rev.revision_id,
            sector_code="iron_manufacturing",
            process_code="eaf_meltshop",
            task_id="eaf_metallic_waste_loss_prediction",
            split_strategy="random",
            preparation_semantic_sha256=ssha,
            split_manifest_artifact_id=art_s.artifact_id,
            train_row_count=40,
            val_row_count=5,
            test_row_count=5,
        )
        trun = MLRepository.create_training_run(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="iron_manufacturing",
            process_code="eaf_meltshop",
            task_id="eaf_metallic_waste_loss_prediction",
            dataset_revision_id=rev.revision_id,
            split_id=split.split_id,
            requested_by_user_id=u1_id,
            candidate_config={"epochs": 10},
        )

    # 1. Concurrent Barrier(2) idempotent submit_durable_job
    b_sub = Barrier(2)

    def _race_submit():
        db_loc = _make_role_db(DatabaseRole.APPLICATION)
        try:
            with db_loc.engine.begin() as c:
                SessionContextBinder.bind_verified_session(c, raw_session_token=tok1)
                b_sub.wait(timeout=10)
                return OperationsRepository.submit_durable_job(
                    c,
                    factory_id=fac_id,
                    job_type="ml_train",
                    idempotency_key="same-idem-key",
                    payload={"run": 1},
                    training_run_id=trun.training_run_id,
                )
        finally:
            db_loc.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_race_submit)
        second = pool.submit(_race_submit)
        r1, r2 = first.result(), second.result()
        assert r1.job_id == r2.job_id
        assert sorted((r1.replayed, r2.replayed)) == [False, True]

    # 2. Lease expiry + reclaim_expired_durable_jobs + DB-D02 fail sync + cancel + auth revocation
    with env["worker"].engine.begin() as wconn:
        claimed = OperationsRepository.claim_next_durable_job(
            wconn, worker_id="stale-worker", lease_seconds=1
        )
        assert claimed is not None and claimed.job_id == r1.job_id and claimed.fencing_token == 1
    time.sleep(1.25)
    with env["worker"].engine.begin() as wconn:
        reclaimed = OperationsRepository.reclaim_expired_durable_jobs(wconn, max_batch=10)
        assert reclaimed >= 1
        # Stale worker attempt with fencing_token=1 MUST return rejected_stale=True!
        fail_stale = OperationsRepository.fail_durable_job(
            wconn,
            job_id=claimed.job_id,
            fencing_token=1,
            worker_id="stale-worker",
            retryable=False,
            error_class="Stale",
            error_summary="late",
        )
        assert fail_stale.rejected_stale is True

        # Active worker re-claims at fence 2; API cancels while running; commit must block (55000)
        reclaimed_job = OperationsRepository.claim_next_durable_job(wconn, worker_id="worker-2")
        assert reclaimed_job is not None and reclaimed_job.fencing_token == 2

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        assert (
            OperationsRepository.request_cancel_durable_job(conn, job_id=reclaimed_job.job_id)
            == "cancel_requested"
        )

    with env["worker"].engine.connect() as wconn:
        hb = OperationsRepository.heartbeat_durable_job(
            wconn, job_id=reclaimed_job.job_id, fencing_token=2, worker_id="worker-2"
        )
        assert hb.extended is False and hb.cancel_requested is True
        wconn.commit()
        with pytest.raises(PersistenceError) as cancel_exc:
            OperationsRepository.begin_scientific_publication_v2(
                wconn,
                organization_id=org_id,
                factory_id=fac_id,
                job_id=reclaimed_job.job_id,
                fencing_token=2,
                worker_id="worker-2",
                canonical_request_sha256=r1.canonical_request_sha256,
                expected=[
                    scientific_manifest_entry(
                        "model_version",
                        {
                            "training_run_id": trun.training_run_id,
                        },
                    )
                ],
            )
            OperationsRepository.commit_job_finalization(
                wconn, job_id=reclaimed_job.job_id, fencing_token=2, worker_id="worker-2"
            )
        assert cancel_exc.value.sqlstate == "55000"
        wconn.rollback()

    # A pending cancellation wins over an otherwise non-retryable failure.
    with env["worker"].engine.begin() as wconn:
        fail_res = OperationsRepository.fail_durable_job(
            wconn,
            job_id=reclaimed_job.job_id,
            fencing_token=2,
            worker_id="worker-2",
            retryable=False,
            error_class="OOM",
            error_summary="CUDA OOM",
        )
        assert fail_res.new_status == "cancelled" and fail_res.rejected_stale is False

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        tr_failed = MLRepository.get_training_run(
            conn, organization_id=org_id, factory_id=fac_id, training_run_id=trun.training_run_id
        )
        assert tr_failed is not None and tr_failed.status == "cancelled"

    # The normal revocation workflow wins the authorization epoch before publication.
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok1)
        trun_b = MLRepository.create_training_run(
            conn,
            organization_id=org_id,
            factory_id=fac_id,
            sector_code="iron_manufacturing",
            process_code="eaf_meltshop",
            task_id="eaf_metallic_waste_loss_prediction",
            dataset_revision_id=rev.revision_id,
            split_id=split.split_id,
            requested_by_user_id=u1_id,
            candidate_config={"epochs": 5},
        )
        j_rev = OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac_id,
            job_type="ml_train",
            idempotency_key="revoked-before-commit",
            payload={"run": 2},
            training_run_id=trun_b.training_run_id,
        )
    with env["worker"].engine.begin() as wconn:
        jc = OperationsRepository.claim_next_durable_job(wconn, worker_id="worker-rev")
        assert jc is not None and jc.job_id == j_rev.job_id

    ready = Future()

    def race_publication():
        with env["worker"].engine.begin() as conn:
            ready.set_result(conn.exec_driver_sql("SELECT pg_backend_pid()").scalar_one())
            OperationsRepository.begin_scientific_publication_v2(
                conn,
                organization_id=org_id,
                factory_id=fac_id,
                job_id=jc.job_id,
                fencing_token=jc.fencing_token,
                worker_id="worker-rev",
                canonical_request_sha256=j_rev.canonical_request_sha256,
                expected=[
                    scientific_manifest_entry(
                        "model_version",
                        {
                            "training_run_id": trun_b.training_run_id,
                        },
                    )
                ],
            )

    with ThreadPoolExecutor(max_workers=1) as pool:
        with env["api"].engine.begin() as conn:
            SessionContextBinder.bind_verified_session(conn, raw_session_token=tok2)
            TenancyRepository.revoke_or_demote_membership(
                conn, target_user_id=u1_id, new_status="revoked"
            )
            contender = pool.submit(race_publication)
            pid = ready.result(timeout=5)
            stop = time.monotonic() + 1.5
            while not conn.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=:pid "
                    "AND locktype='advisory' AND NOT granted)"
                ),
                {"pid": pid},
            ).scalar_one():
                assert time.monotonic() < stop and not contender.done()
                time.sleep(0.025)
        with pytest.raises(DatabaseAuthorizationError) as auth_exc:
            contender.result(timeout=5)
        assert auth_exc.value.sqlstate == "42501"
