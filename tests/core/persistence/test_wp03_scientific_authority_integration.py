"""DB-WP03 scientific authority integration tests (Analytics & Optimization engines -> PG17)."""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config

from taqamind.analytics import (
    AnalyticsUnitAuthority,
    CurrencyAmount,
    EffectivePriceSpec,
    FinancialAuthorityStatus,
    PriceBasisKind,
    value_physical_quantity,
)
from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.model_registry import (
    ModelScope,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.persistence import (
    AnalyticsRepository,
    ArtifactLifecycleRepository,
    AuthPersistenceRepository,
    Database,
    DatabaseConfig,
    DatabaseRole,
    IndustrialDataRepository,
    LocalIsolatedArtifactStore,
    MLRepository,
    OperationsRepository,
    OptimizationRepository,
    ScientificCatalogReconciler,
    SessionContextBinder,
    SigningKeyLifecycleManager,
    TenancyRepository,
    scientific_manifest_entry,
)
from taqamind.core.pipeline import CorePlatformServices
from taqamind.integration.issuance import PredictionIssuance
from taqamind.optimization import (
    canonical_json_bytes,
    canonical_sha256,
)
from tests.core.persistence._publication_v2 import (
    begin_with_entries,
    optimization_entry,
    prediction_entries,
)
from tests.core.test_automl_and_evaluation import _build_contract
from tests.core.test_model_registry_and_prediction import (
    _ingest_through_engineered,
    _train_and_evaluate_model,
)
from tests.integration.cross_engine.test_cei_wp05_planning import (
    build_workflow,
    food_plan,
    price_book,
    request_for,
)

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires an explicitly marked disposable foundation database.",
)

ROOT = Path(__file__).resolve().parents[3]


def _role_db(role: DatabaseRole) -> Database:
    env_file = os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    cfg = DatabaseConfig.from_env(role=role, env_file=env_file)
    if cfg.host != "127.0.0.1" or cfg.database != "taqamind":
        pytest.fail("Scientific authority integration test requires local disposable DB.")
    return Database(cfg)


@pytest.fixture()
def sci_live_env(tmp_path):
    config = Config(str(ROOT / "alembic.ini"))
    migrator = _role_db(DatabaseRole.MIGRATOR)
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
            pytest.fail("Refused to run against unmarked database.")
    command.upgrade(config, "head")

    roles = {
        "migrator": migrator,
        "maint": _role_db(DatabaseRole.MAINTENANCE),
        "auth": _role_db(DatabaseRole.AUTH),
        "api": _role_db(DatabaseRole.APPLICATION),
        "scanner": _role_db(DatabaseRole.SCANNER),
        "worker": _role_db(DatabaseRole.WORKER),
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


def _admit_clean(env, *, tok: str, fac_id, data: bytes):
    sha = hashlib.sha256(data).hexdigest()
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=tok)
        h = ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=fac_id,
            content_sha256=sha,
            byte_size=len(data),
            media_type="application/json",
            kms_key_ref="kms/local/test",
            classification="confidential_customer",
            artifact_scope="factory",
        )
    env["blob_store"].write_staged_blob(
        storage_bucket=h.storage_bucket,
        storage_key=h.storage_key,
        storage_generation=h.storage_generation,
        content=data,
    )
    sr = env["blob_store"].verify_and_scan_blob(
        storage_bucket=h.storage_bucket,
        storage_key=h.storage_key,
        storage_generation=h.storage_generation,
    )
    with env["scanner"].engine.begin() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=h.artifact_id,
            storage_generation=h.storage_generation,
            verified_sha256=sr.verified_sha256,
            verified_byte_size=sr.verified_byte_size,
            storage_bucket=h.storage_bucket,
            storage_key=h.storage_key,
            scan_status=sr.scan_status,
            scanner_attestation_sha256=sr.scanner_attestation_sha256,
        )
    return h, sha


def test_real_analytics_and_optimization_authorities_persist_atomically(
    sci_live_env,
    tmp_path,
) -> None:
    env = sci_live_env
    auth_repo = AuthPersistenceRepository()
    with env["auth"].engine.begin() as conn:
        u = auth_repo.create_user_with_password(
            conn,
            email=f"sci-{uuid4()}@taqamind.example",
            display_name="Sci Engineer",
            raw_password="SciPassword#2026!",
        )
        org_id, _, _ = auth_repo.bootstrap_organization(
            conn,
            slug=f"sci-org-{uuid4().hex[:8]}",
            display_name="Sci Corp",
            kms_key_alias="kms/local/test",
            initial_admin_user_id=u.user_id,
        )
        sess = auth_repo.create_session(
            conn,
            user_id=u.user_id,
            organization_id=org_id,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess.raw_token)
        fac = TenancyRepository.create_factory(
            conn,
            organization_id=org_id,
            sector_code="food_beverage",
            factory_code="BEV-01",
            display_name="Synthetic Bakery Plant",
        )
        TenancyRepository.enable_factory_process(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="food_beverage",
            process_code="bakery",
        )

    services = CorePlatformServices.create_local(tmp_path / "ml")
    contract = _build_contract()
    contract = contract.model_copy(
        update={
            "domain": "food_beverage",
            "process": "bakery",
            "target": contract.target.model_copy(update={"target_id": "pre_production_waste_kg"}),
        }
    )
    trained = _train_and_evaluate_model(services, factory_id=fac.factory_id, contract=contract)
    services.model_registry.transition(
        request=ModelTransitionRequest(
            scope=trained.version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=trained.version.model_version_id,
            expected_active_model_version_id=None,
            requested_by="synthetic-test",
            reason="Authorize the synthetic regression prediction.",
        )
    )
    split = services.split_registry.get_split(
        factory_id=fac.factory_id,
        split_id=trained.version.split_id,
    )
    training_artifact = services.dataset_registry.get(
        factory_id=fac.factory_id,
        dataset_revision_id=split.dataset_revision_id,
    )
    readiness = services.readiness_checker.assess(
        context=split.context,
        artifact=training_artifact,
        contract=contract,
    )
    readiness.require_split_eligibility()
    evaluation = services.evaluation_registry.get_evaluation(
        factory_id=fac.factory_id,
        evaluation_id=trained.evaluation_id,
    )
    mae = Decimal(str(evaluation.selected_mae)).quantize(Decimal("0.000001"))
    pred_context = PipelineContext(
        factory_id=fac.factory_id,
        dataset_revision_id=uuid4(),
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=DatasetPurpose.PREDICTION,
        model_version_id=trained.version.model_version_id,
    )
    pred_artifact = _ingest_through_engineered(
        services,
        ctx=pred_context,
        contract=contract,
        csv_payload=(
            b"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
            b"PE01,LOT_E1,2026-08-01T00:00:00+00:00,220.0,L1\n"
            b"PE02,LOT_E1,2026-08-01T01:00:00+00:00,320.0,L2\n"
        ),
    )
    predicted = services.prediction_engine.predict(
        context=pred_context,
        artifact=pred_artifact,
        contract=contract,
        model=trained.version.identity,
    )
    assert predicted.successful_count == len(predicted.predictions) == 2
    issuance = PredictionIssuance.capture(
        IssuedPrediction(result=predicted, execution_scope="synthetic_engineering"),
        issuer_id="synthetic-test-host",
        issued_at=datetime.now(UTC),
        synthetic_reference=True,
    )
    _, issuance_evidence = issuance.resolve()
    prediction_rows = [
        dict(
            observation_id=str(row.observation_id),
            record_id=str(row.record_id),
            row_position=row.row_position,
            predicted_value=str(Decimal(str(row.predicted_value)).quantize(Decimal("0.000001"))),
            prediction_status="issued",
        )
        for row in predicted.predictions
    ]

    now = datetime.now(UTC)
    # 1. Execute REAL Analytics engine valuation (`value_physical_quantity`)
    unit_auth = AnalyticsUnitAuthority(profile="food")
    price_spec = EffectivePriceSpec(
        price_id="PRICE-PET-RESIN-01",
        factory_id=fac.factory_id,
        accounting_scope="standard_cost",
        material_or_scrap_code="PET_RESIN",
        price_kind=PriceBasisKind.MATERIAL_UNIT,
        unit_price=Decimal("2.000000"),
        currency="USD",
        denominator_unit="kg",
        effective_start=now - timedelta(days=5),
        effective_end=now + timedelta(days=30),
        source_identity="erp:sap:mm:pet",
        approval_ref="FIN-APR-2026-01",
        policy_version="v1.0",
        authority_status=FinancialAuthorityStatus.APPROVED,
    )
    valued_amount: CurrencyAmount = value_physical_quantity(
        quantity=Decimal(prediction_rows[0]["predicted_value"]),
        quantity_unit="kg",
        price_spec=price_spec,
        unit_authority=unit_auth,
    )
    assert valued_amount.currency == "USD"
    assert valued_amount.amount > Decimal("0")

    # Execute the native Optimization authority for a scoped synthetic planning instance.
    plan = food_plan(
        ModelScope(
            factory_id=fac.factory_id,
            domain="food_beverage",
            process="bakery",
            task_id="pre_production_waste_kg",
        )
    )
    workflow, _ = build_workflow(plan, prices=lambda _: price_book(factory=fac.factory_id))
    planning = workflow.execute("engineer", request_for(plan))
    candidate = planning.candidate
    assert candidate is not None and candidate.operation_attestation is not None
    attestation = candidate.operation_attestation
    assert attestation.effective_policy_consistent
    assert not candidate.is_approved_operational_decision
    policy_payload = plan.operation.solver.model_dump(mode="json")
    policy_sha = canonical_sha256(policy_payload)
    fin_evidence_bytes = canonical_json_bytes(
        {
            "metric": "pet_scrap_valuation",
            "amount": str(valued_amount.amount),
            "currency": valued_amount.currency,
            "policy_version": price_spec.policy_version,
        }
    )
    fin_sha = hashlib.sha256(fin_evidence_bytes).hexdigest()

    with services.dataset_storage.open_verified(
        factory_id=fac.factory_id,
        reference=training_artifact.reference,
    ) as stream:
        art_data, data_sha = _admit_clean(
            env, tok=sess.raw_token, fac_id=fac.factory_id, data=stream.read()
        )
    art_split, split_sha = _admit_clean(
        env,
        tok=sess.raw_token,
        fac_id=fac.factory_id,
        data=split.model_dump_json().encode(),
    )
    with services.model_storage.open_verified(
        factory_id=fac.factory_id,
        reference=trained.version.artifact,
    ) as stream:
        art_model, model_sha = _admit_clean(
            env, tok=sess.raw_token, fac_id=fac.factory_id, data=stream.read()
        )
    assert model_sha == trained.version.artifact.content_sha256
    art_readiness, readiness_sha = _admit_clean(
        env,
        tok=sess.raw_token,
        fac_id=fac.factory_id,
        data=readiness.model_dump_json().encode(),
    )
    with services.dataset_storage.open_verified(
        factory_id=fac.factory_id,
        reference=pred_artifact.reference,
    ) as stream:
        art_pred_input, pred_input_sha = _admit_clean(
            env,
            tok=sess.raw_token,
            fac_id=fac.factory_id,
            data=stream.read(),
        )
    art_pred, pred_sha = _admit_clean(
        env,
        tok=sess.raw_token,
        fac_id=fac.factory_id,
        data=predicted.model_dump_json().encode(),
    )
    art_fin, _ = _admit_clean(
        env, tok=sess.raw_token, fac_id=fac.factory_id, data=fin_evidence_bytes
    )
    art_orq, orq_sha = _admit_clean(
        env, tok=sess.raw_token, fac_id=fac.factory_id, data=canonical_json_bytes(policy_payload)
    )
    art_orp, _ = _admit_clean(
        env,
        tok=sess.raw_token,
        fac_id=fac.factory_id,
        data=plan.operation.instance.model_dump_json().encode(),
    )
    art_ora, ora_sha = _admit_clean(
        env,
        tok=sess.raw_token,
        fac_id=fac.factory_id,
        data=attestation.model_dump_json().encode(),
    )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess.raw_token)
        up = IndustrialDataRepository.record_upload(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="food_beverage",
            process_code="bakery",
            artifact_id=art_data.artifact_id,
            uploaded_by_user_id=u.user_id,
            sanitized_filename="bev.csv",
        )
        ds = IndustrialDataRepository.create_dataset(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            purpose="training",
            display_name="Bev Overfill",
        )
        rev = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            dataset_id=ds.dataset_id,
            revision_number=1,
            upload_id=up.upload_id,
            artifact_id=art_data.artifact_id,
            row_count=training_artifact.metadata.row_count,
            canonical_content_sha256=data_sha,
            contract_sha256=trained.version.contract_sha256,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=list(contract.predictor_names),
        )
        sp = MLRepository.create_preprocessing_split(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            dataset_revision_id=rev.revision_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            split_strategy="time",
            preparation_semantic_sha256=split_sha,
            split_manifest_artifact_id=art_split.artifact_id,
            train_row_count=split.train.row_count,
            val_row_count=split.validation.row_count,
            test_row_count=split.test.row_count,
        )
        tr = MLRepository.create_training_run(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            dataset_revision_id=rev.revision_id,
            split_id=sp.split_id,
            requested_by_user_id=u.user_id,
            candidate_config={"model": "ridge"},
        )
        price_id = AnalyticsRepository.approve_material_price(
            conn,
            factory_id=fac.factory_id,
            material_code=price_spec.material_or_scrap_code,
            price_kind="virgin_input",
            currency_code=price_spec.currency,
            unit_price=price_spec.unit_price,
            unit_code=price_spec.denominator_unit,
            effective_from=price_spec.effective_start,
            effective_to=price_spec.effective_end,
            policy_version=price_spec.policy_version,
            content_sha256=fin_sha,
        )
        spol = OptimizationRepository.create_solver_policy(
            conn,
            organization_id=org_id,
            solver_engine="highs",
            policy_version="1.7.0",
            max_time_seconds=30,
            mip_gap_tolerance=Decimal("0.00500000"),
            deterministic_seed=42,
            policy_config=policy_payload,
            policy_sha256=policy_sha,
        )
        orq = OptimizationRepository.create_optimization_request(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="food_beverage",
            process_code="bakery",
            task_id="pre_production_waste_kg",
            operation_type="allocation",
            requested_by_user_id=u.user_id,
            idempotency_key="sci-orq-1",
            request_payload_sha256=orq_sha,
            canonical_request_artifact_id=art_orq.artifact_id,
        )
        osc = OptimizationRepository.create_optimization_scenario(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            opt_request_id=orq.opt_request_id,
            solver_policy_id=spol.solver_policy_id,
            scenario_name="sci-base",
            problem_digest_sha256=candidate.instance_digest,
            canonical_problem_artifact_id=art_orp.artifact_id,
            constraints_summary={"lines": 2},
        )
        OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac.factory_id,
            job_type="dataset_validation",
            idempotency_key="sci-readiness",
            payload={"revision": str(rev.revision_id)},
            dataset_revision_id=rev.revision_id,
        )
        OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac.factory_id,
            job_type="ml_train",
            idempotency_key="sci-train",
            payload={"tr": str(tr.training_run_id)},
            training_run_id=tr.training_run_id,
        )

    # Execute ML Train -> Predict -> Indicative Financial Outcome (Analytics) -> OR Solve
    w = "sci-auth-worker"
    with env["worker"].transaction() as conn:
        validation = OperationsRepository.claim_next_durable_job(conn, worker_id=w)
        assert validation is not None and validation.job_type == "dataset_validation"
        validation_scope = dict(
            revision_id=rev.revision_id,
            readiness_status=readiness.status.value,
            blocking_issue_count=0,
            warning_count=readiness.result.report.summary.warning_count,
            evidence_artifact_id=art_readiness.artifact_id,
        )
        profile = {"rows": training_artifact.metadata.row_count}
        begin_with_entries(
            conn,
            validation,
            w,
            scientific_manifest_entry(
                "dataset_validation_readiness",
                {
                    **validation_scope,
                    "profile_summary_jsonb": profile,
                    "evidence_artifact_sha256": readiness_sha,
                },
            ),
        )
        attempt = dict(
            job_id=validation.job_id, fencing_token=validation.fencing_token, worker_id=w
        )
        IndustrialDataRepository.publish_validation_readiness(
            conn,
            **attempt,
            **validation_scope,
            profile_summary=profile,
            evidence_sha256=readiness_sha,
        )
        OperationsRepository.commit_job_finalization(conn, **attempt)
    model = dict(
        training_run_id=tr.training_run_id,
        model_artifact_id=art_model.artifact_id,
        contract_sha256=trained.version.contract_sha256,
        implementation_sha256=trained.version.implementation_sha256,
        preparation_semantic_sha256=split_sha,
        primary_metric_name="mae",
        primary_metric_value=mae,
    )
    with env["worker"].engine.begin() as wc:
        jt = OperationsRepository.claim_next_durable_job(wc, worker_id=w)
        begin_with_entries(
            wc,
            jt,
            w,
            scientific_manifest_entry(
                "model_version",
                {
                    **model,
                    "training_dataset_revision_id": rev.revision_id,
                    "split_id": sp.split_id,
                    "metrics_jsonb": {"mae": mae},
                    "previous_model_version_id": None,
                },
            ),
        )
        mvid, _ = MLRepository.publish_model_version(
            wc,
            job_id=jt.job_id,
            fencing_token=jt.fencing_token,
            worker_id=w,
            **model,
            metrics={"mae": float(mae)},
        )
        OperationsRepository.commit_job_finalization(
            wc, job_id=jt.job_id, fencing_token=jt.fencing_token, worker_id=w
        )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess.raw_token)
        pred_upload = IndustrialDataRepository.record_upload(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            sector_code="food_beverage",
            process_code="bakery",
            artifact_id=art_pred_input.artifact_id,
            uploaded_by_user_id=u.user_id,
            sanitized_filename="prediction.csv",
        )
        pred_revision = IndustrialDataRepository.register_dataset_revision(
            conn,
            organization_id=org_id,
            factory_id=fac.factory_id,
            dataset_id=ds.dataset_id,
            revision_number=2,
            upload_id=pred_upload.upload_id,
            artifact_id=art_pred_input.artifact_id,
            row_count=len(prediction_rows),
            canonical_content_sha256=pred_input_sha,
            contract_sha256=trained.version.contract_sha256,
            schema_fingerprint_sha256="2" * 64,
            feature_identities=list(contract.predictor_names),
            parent_revision_id=rev.revision_id,
        )
        OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac.factory_id,
            job_type="ml_predict",
            idempotency_key="sci-pred",
            payload={"mvid": str(mvid)},
            model_version_id=mvid,
            dataset_revision_id=pred_revision.revision_id,
            engineered_revision_id=pred_revision.revision_id,
        )
        OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac.factory_id,
            job_type="or_solve",
            idempotency_key="sci-or",
            payload={"orq": str(orq.opt_request_id)},
            opt_request_id=orq.opt_request_id,
            scenario_id=osc.scenario_id,
        )

    prediction = dict(
        model_version_id=mvid,
        request_revision_id=pred_revision.revision_id,
        engineered_revision_id=pred_revision.revision_id,
        receipt_sha256=issuance_evidence.receipt_sha256,
        payload_sha256=pred_sha,
        canonical_payload_artifact_id=art_pred.artifact_id,
        is_synthetic_reference=True,
    )
    optimization = dict(
        opt_request_id=orq.opt_request_id,
        scenario_id=osc.scenario_id,
        solver_status="optimal",
        objective_value=candidate.payload["recomputed_objective"],
        effective_policy_consistent=attestation.effective_policy_consistent,
        operation_digest_sha256=attestation.operation_digest,
        attestation_digest_sha256=attestation.attestation_digest,
        canonical_attestation_artifact_id=art_ora.artifact_id,
    )
    pred_id = None
    for _ in range(2):
        with env["worker"].engine.begin() as wc:
            jw = OperationsRepository.claim_next_durable_job(wc, worker_id=w)
            if jw.job_type == "ml_predict":
                begin_with_entries(wc, jw, w, *prediction_entries(prediction, prediction_rows))
                pred_id = MLRepository.publish_prediction_execution(
                    wc,
                    job_id=jw.job_id,
                    fencing_token=jw.fencing_token,
                    worker_id=w,
                    **prediction,
                    rows=prediction_rows,
                )
            else:
                begin_with_entries(
                    wc, jw, w, optimization_entry(optimization, orq, osc, spol, ora_sha)
                )
                OptimizationRepository.publish_optimization_result(
                    wc,
                    job_id=jw.job_id,
                    fencing_token=jw.fencing_token,
                    worker_id=w,
                    **optimization,
                )
            OperationsRepository.commit_job_finalization(
                wc, job_id=jw.job_id, fencing_token=jw.fencing_token, worker_id=w
            )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess.raw_token)
        OperationsRepository.submit_durable_job(
            conn,
            factory_id=fac.factory_id,
            job_type="financial_valuation",
            idempotency_key="sci-fin",
            payload={"pid": str(pred_id)},
            prediction_id=pred_id,
            price_id=price_id,
        )
    with env["worker"].engine.begin() as wc:
        jf = OperationsRepository.claim_next_durable_job(wc, worker_id=w)
        financial = dict(
            prediction_id=pred_id,
            platform_module="waste",
            accounting_scope="standard_cost",
            price_id=price_id,
            tariff_id=None,
            currency_code=valued_amount.currency,
            indicative_amount=valued_amount.amount,
            is_synthetic_reference=True,
            canonical_evidence_artifact_id=art_fin.artifact_id,
            evidence_sha256=fin_sha,
            as_of=now,
        )
        begin_with_entries(
            wc,
            jf,
            w,
            scientific_manifest_entry(
                "indicative_financial_outcome",
                {
                    **financial,
                    "is_realized_savings": False,
                },
            ),
        )
        AnalyticsRepository.publish_indicative_financial_outcome(
            wc,
            job_id=jf.job_id,
            fencing_token=jf.fencing_token,
            worker_id=w,
            **financial,
        )
        OperationsRepository.commit_job_finalization(
            wc, job_id=jf.job_id, fencing_token=jf.fencing_token, worker_id=w
        )

    with env["api"].engine.begin() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=sess.raw_token)
        ind = AnalyticsRepository.list_indicative_outcomes(
            conn, organization_id=org_id, factory_id=fac.factory_id
        )
        assert len(ind) == 1
        assert ind[0].indicative_amount == valued_amount.amount
        assert ind[0].is_realized_savings is False
        assert ind[0].evidence_sha256 == fin_sha
        or_res = OptimizationRepository.list_optimization_results(
            conn, organization_id=org_id, factory_id=fac.factory_id
        )
        assert len(or_res) == 1
        assert or_res[0].operation_digest_sha256 == attestation.operation_digest
        assert or_res[0].attestation_digest_sha256 == attestation.attestation_digest
        assert or_res[0].objective_value == candidate.payload["recomputed_objective"]
