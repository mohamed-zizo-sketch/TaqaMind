"""Live DB-WP05 authority, scanner custody and genuine scientific execution."""

import hashlib
import os
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.persistence import (
    ArtifactLifecycleRepository,
    DatabaseRole,
    IndustrialDataRepository,
    OperationsRepository,
    ScientificCatalogReconciler,
    SigningKeyLifecycleManager,
    scientific_manifest_entry,
)
from taqamind.core.persistence.exceptions import DatabaseAuthorizationError, DatabaseIntegrityError
from taqamind.core.persistence.industrial_repository import LocalIsolatedArtifactStore
from taqamind.core.persistence.scientific_worker_repository import (
    ScientificWorkerRepository as Worker,
)
from taqamind.core.persistence.scientific_worker_repository import scientific_worker_payload
from taqamind.core.workflow import _identity
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.domain import make_synthetic_target_confirmation
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from taqamind.optimization import canonical_sha256
from tests.core.persistence.test_wp03_scientific_authority_integration import _admit_clean, _role_db
from tests.core.persistence.test_wp04_authority_integration import (
    TASK,
    _authenticated,
    _create_tenant_actor,
    _read_bytes,
    _register,
)
from tests.domains.food_beverage.conftest import FACTORY_A
from tests.domains.food_beverage.test_wp10_c3_food_waste import synthetic_csv

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires the marked disposable PostgreSQL 17.12 verification database.",
)


@pytest.fixture(scope="module")
def db_environment(tmp_path_factory):
    with _role_db(DatabaseRole.MIGRATOR) as db, db.read_transaction() as conn:
        assert conn.execute(
            text("""
            SELECT current_setting('server_version_num'),
                pg_catalog.shobj_description(oid,'pg_database'),host(inet_server_addr())
              FROM pg_catalog.pg_database WHERE datname=current_database()
        """)
        ).one() == ("170012", "TaqaMind disposable DB-WP01 verification", "127.0.0.1")
    roles = {
        label: _role_db(role)
        for label, role in (
            ("migrator", DatabaseRole.MIGRATOR),
            ("maint", DatabaseRole.MAINTENANCE),
            ("auth", DatabaseRole.AUTH),
            ("api", DatabaseRole.APPLICATION),
            ("scanner", DatabaseRole.SCANNER),
            ("worker", DatabaseRole.WORKER),
        )
    }
    try:
        with roles["maint"].transaction() as conn:
            SigningKeyLifecycleManager.initialize_key(conn)
        with roles["migrator"].transaction() as conn:
            conn.exec_driver_sql("SET LOCAL ROLE taqamind_owner")
            ScientificCatalogReconciler.sync_to_database(conn)
        yield roles
    finally:
        for db in roles.values():
            db.dispose()


@pytest.fixture
def prepared_scope(db_environment, tmp_path):
    env = dict(db_environment, blob_store=LocalIsolatedArtifactStore(tmp_path / "blobs"))
    org, factory, actor, reviewer, token, reviewer_token = _create_tenant_actor(env)
    pipeline = FoodBeveragePipeline(FoodBeverageStorageConfig(root_dir=tmp_path / "s"))
    csv = synthetic_csv(tmp_path, TASK["process_code"], 0)
    csv.write_bytes(csv.read_bytes().replace(str(FACTORY_A).encode(), str(factory).encode()))
    source = pipeline.prepare_dataset(
        factory_id=factory,
        process_id=TASK["process_code"],
        csv_path=csv,
        purpose=DatasetPurpose.TRAINING,
        target_confirmation=make_synthetic_target_confirmation(),
        explicit_source_units={"planned_batch_quantity_kg": "kg", "waste_quantity_kg": "kg"},
    )
    artifact, digest = _admit_clean(
        env,
        tok=token,
        fac_id=factory,
        data=_read_bytes(pipeline.dataset_storage, factory, source.engineered_artifact.reference),
    )
    raw_blob, raw_digest = _admit_clean(
        env,
        tok=token,
        fac_id=factory,
        data=_read_bytes(pipeline.dataset_storage, factory, source.raw_artifact.reference),
    )
    with _authenticated(env, token) as conn:
        raw_revision = _register(
            conn,
            dict(organization_id=org, factory_id=factory),
            actor,
            "training",
            raw_blob,
            raw_digest,
            pipeline.dataset_registry.get(
                factory_id=factory, dataset_revision_id=_identity(source.context, "ingested")
            ).metadata,
            source.contract,
        )
        revision = _register(
            conn,
            dict(organization_id=org, factory_id=factory),
            actor,
            "training",
            artifact,
            digest,
            source.engineered_artifact.metadata,
            source.contract,
            dataset_id=raw_revision.dataset_id,
            parent=raw_revision.revision_id,
        )
        mapping = source.mapping.model_dump(mode="json")
        approval = IndustrialDataRepository.record_mapping_approval(
            conn,
            organization_id=org,
            factory_id=factory,
            revision_id=revision.revision_id,
            mapping_spec=mapping,
            unit_conversions=source.mapping.source_units,
            spec_sha256=canonical_sha256(mapping),
            approved_by_user_id=actor,
        )
    return env, org, factory, actor, token, pipeline, source, revision, approval


def _submit(scope, *, approval_id=None, deadline_seconds=300):
    env, _, factory, _, token, _, _, revision, approval = scope
    with _authenticated(env, token) as conn:
        return OperationsRepository.submit_durable_job(
            conn,
            factory_id=factory,
            job_type="dataset_validation",
            idempotency_key=str(uuid4()),
            dataset_revision_id=revision.revision_id,
            payload=scientific_worker_payload(
                {
                    "mapping_approval_id": str(
                        approval.approval_id if approval_id is None else approval_id
                    )
                }
            ),
            deadline_seconds=deadline_seconds,
        )


def _claim(env, job, *, seconds=120):
    with env["worker"].transaction() as conn:
        lease = Worker.claim(conn, lease_seconds=seconds)
    assert lease is not None and lease.job_id == job.job_id
    return lease


def _stage(
    env, lease, content, *, kind="dataset_validation_readiness", media_type="application/json"
):
    digest = hashlib.sha256(content).hexdigest()
    with env["worker"].transaction() as conn:
        handle = Worker.stage_output(
            conn,
            lease=lease,
            kind=kind,
            content_sha256=digest,
            byte_size=len(content),
            media_type=media_type,
        )
    return handle, digest


def _location(value):
    return {
        name: getattr(value, name)
        for name in ("storage_bucket", "storage_key", "storage_generation")
    }


def _scan(env, handle, content):
    env["blob_store"].write_staged_blob(**_location(handle), content=content)
    inspected = env["blob_store"].verify_and_scan_blob(**_location(handle))
    with env["scanner"].transaction() as conn:
        return ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=handle.artifact_id,
            **_location(handle),
            **asdict(inspected),
        )


def _input_bytes(env, artifact):
    assert all(env[key].engine.pool.checkedout() == 0 for key in ("worker", "api", "scanner"))
    path = env["blob_store"].resolve_generation_path(**_location(artifact))
    raw = Path(path).read_bytes()
    assert len(raw) == artifact.byte_size
    assert hashlib.sha256(raw).hexdigest() == artifact.content_sha256
    return raw


def test_genuine_scoped_readiness_and_committed_result(prepared_scope):
    env, org, factory, _, token, pipeline, prepared, revision, approval = prepared_scope
    job = _submit(prepared_scope)
    lease = _claim(env, job)
    assert "lease_token" not in repr(lease) and "lease_token" not in lease.model_dump()
    with env["worker"].transaction() as conn:
        inputs = Worker.resolve_inputs(conn, lease=lease)
    assert inputs.binding.canonical_request_sha256 == job.canonical_request_sha256
    assert inputs.dataset == revision and inputs.mapping.approval_id == approval.approval_id
    (artifact,) = inputs.artifacts
    assert _input_bytes(env, artifact) == _read_bytes(
        pipeline.dataset_storage, factory, prepared.engineered_artifact.reference
    )
    readiness = pipeline._services.readiness_checker.assess(
        context=prepared.context,
        artifact=prepared.engineered_artifact,
        contract=prepared.contract,
    )
    readiness.require_split_eligibility()
    payload = readiness.model_dump_json().encode()
    handle, digest = _stage(env, lease, payload)
    replay, _ = _stage(env, lease, payload)
    assert replay == handle
    with (
        pytest.raises(DatabaseIntegrityError, match="database guard"),
        env["worker"].transaction() as conn,
    ):
        Worker.stage_output(
            conn,
            lease=lease,
            kind="dataset_validation_readiness",
            content_sha256="1" * 64,
            byte_size=100,
            media_type="application/json",
        )
    assert _scan(env, handle, payload)["scan_status"] == "clean"
    args = dict(
        revision_id=revision.revision_id,
        readiness_status=readiness.status.value,
        blocking_issue_count=readiness.result.report.summary.blocking_count,
        warning_count=readiness.result.report.summary.warning_count,
        evidence_artifact_id=handle.artifact_id,
    )
    profile = {"rows": revision.row_count}
    entry = scientific_manifest_entry(
        "dataset_validation_readiness",
        args
        | {
            "profile_summary_jsonb": profile,
            "evidence_artifact_sha256": digest,
        },
    )
    with env["worker"].transaction() as conn:
        manifest = Worker.begin_publication(conn, lease=lease, entries=[entry])
        result_id = IndustrialDataRepository.publish_validation_readiness(
            conn,
            **lease.publication_arguments(),
            **args,
            profile_summary=profile,
            evidence_sha256=digest,
        )
        receipt = Worker.commit_publication(conn, lease=lease)
    with env["worker"].read_transaction() as conn:
        replay = Worker.reconcile_publication(
            conn, lease=lease, manifest_sha256=manifest.manifest_sha256
        )
    assert replay.published_set_sha256 == receipt.published_set_sha256
    with _authenticated(env, token) as conn:
        (result,) = Worker.committed_results(
            conn, organization_id=org, factory_id=factory, job_id=job.job_id
        )
        assert result.result_id == result_id
        assert (
            OperationsRepository.get_durable_job(
                conn, organization_id=org, job_id=job.job_id
            ).status
            == "succeeded"
        )
        assert (
            Worker.committed_results(
                conn, organization_id=org, factory_id=uuid4(), job_id=job.job_id
            )
            == ()
        )
    with pytest.raises(DatabaseIntegrityError) as expired, env["worker"].transaction() as conn:
        Worker.resolve_inputs(conn, lease=lease)
    assert expired.value.sqlstate == "55000"


def test_worker_authority_rejects_forged_token_binding_scanner_and_context(prepared_scope):
    env, _, factory, _, token, _, _, _, _ = prepared_scope
    job = _submit(prepared_scope)
    with env["worker"].transaction() as conn:
        legacy = OperationsRepository.claim_next_durable_job(conn, worker_id="arbitrary")
    assert legacy is None or legacy.job_id != job.job_id
    lease = _claim(env, job)
    for altered in (
        lease.model_copy(update={"lease_token": SecretStr("0" * 64)}),
        lease.model_copy(update={"job_id": job.job_id + 1}),
        lease.model_copy(update={"canonical_request_sha256": "0" * 64}),
        lease.model_copy(update={"fencing_token": lease.fencing_token + 1}),
    ):
        with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
            conn.execute(
                text("SELECT pg_catalog.set_config('taqamind.worker_context','forged',true)")
            )
            Worker.resolve_inputs(conn, lease=altered)
    with pytest.raises(DatabaseAuthorizationError), _authenticated(env, token) as conn:
        Worker.resolve_inputs(conn, lease=lease)
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        OperationsRepository.get_job_request_binding(conn, **lease.publication_arguments())
    with env["worker"].transaction() as conn:
        assert Worker.renew(conn, lease=lease).extended
        with pytest.raises(DatabaseAuthorizationError), conn.begin_nested():
            OperationsRepository.heartbeat_durable_job(conn, **lease.publication_arguments())
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        OperationsRepository.heartbeat_durable_job(conn, **lease.publication_arguments())
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        OperationsRepository.fail_durable_job(
            conn,
            **lease.publication_arguments(),
            retryable=False,
            error_class="SyntheticDenied",
            error_summary="Expected scoped boundary",
        )
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        OperationsRepository.begin_scientific_publication_v2(
            conn,
            **lease.publication_arguments(),
            organization_id=lease.organization_id,
            factory_id=lease.factory_id,
            canonical_request_sha256=lease.canonical_request_sha256,
            expected=[scientific_manifest_entry("dataset_validation_readiness", {"fixture": True})],
        )
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        ArtifactLifecycleRepository.begin_admission(
            conn,
            factory_id=factory,
            content_sha256="0" * 64,
            byte_size=1,
            media_type="application/json",
            kms_key_ref="synthetic-fixture",
            classification="internal_operational",
        )
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        Worker.mark_abandoned_outputs(conn)
    for relation in (
        "operations.durable_jobs",
        "operations.scientific_worker_attempts",
        "operations.scientific_publications_v2",
        "industrial.scientific_worker_artifacts",
    ):
        with env["worker"].transaction() as conn:
            assert conn.execute(
                text("SELECT NOT has_table_privilege(current_user, :relation, 'INSERT')"),
                {"relation": relation},
            ).scalar_one()
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        Worker.stage_output(
            conn,
            lease=lease,
            kind="optimization_result",
            content_sha256="0" * 64,
            byte_size=1,
            media_type="application/json",
        )
    handle, _ = _stage(env, lease, b'{"synthetic":true}')
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=handle.artifact_id,
            **_location(handle),
            verified_sha256="0" * 64,
            verified_byte_size=1,
            scan_status="clean",
            scanner_attestation_sha256="0" * 64,
        )
    with _authenticated(env, token) as conn:
        OperationsRepository.request_cancel_durable_job(conn, job_id=job.job_id)
    with pytest.raises(DatabaseIntegrityError) as rejected, env["scanner"].transaction() as conn:
        ArtifactLifecycleRepository.finalize_admission(
            conn,
            artifact_id=handle.artifact_id,
            **_location(handle),
            verified_sha256="0" * 64,
            verified_byte_size=1,
            scan_status="clean",
            scanner_attestation_sha256="0" * 64,
        )
    assert rejected.value.sqlstate == "55000"
    with pytest.raises(DatabaseIntegrityError), env["worker"].transaction() as conn:
        Worker.resolve_inputs(conn, lease=lease)


def test_substituted_mapping_is_unavailable(prepared_scope):
    env, *_ = prepared_scope
    job = _submit(prepared_scope, approval_id=uuid4())
    lease = _claim(env, job)
    with pytest.raises(DatabaseIntegrityError) as rejected, env["worker"].transaction() as conn:
        Worker.resolve_inputs(conn, lease=lease)
    assert rejected.value.sqlstate == "55000"
    with env["worker"].transaction() as conn:
        Worker.fail(conn, lease=lease, retryable=False, failure_code="MAPPING_UNAVAILABLE")


def test_unattended_bakery_training_and_prediction(prepared_scope, tmp_path):
    from datetime import timedelta
    from decimal import Decimal

    from taqamind.analytics.prediction_consumer import IssuedPrediction
    from taqamind.core.interfaces import (
        EvaluationDecision,
        ModelTransitionAction,
        ModelTransitionRequest,
    )
    from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
    from taqamind.core.interfaces.splitting import SplitConfiguration, SplitStrategy
    from taqamind.core.persistence import MLRepository
    from taqamind.integration import PredictionIssuance
    from tests.core.persistence._publication_v2 import model_entry, prediction_entries
    from tests.domains.food_beverage.test_wp10_c3_food_waste import configuration

    env, org, factory, actor, token, pipeline, prepared, revision, approval = prepared_scope
    tenant = {"organization_id": org, "factory_id": factory}
    # Preparation is an admitted prerequisite. No model or predictions exist at admission.
    readiness = pipeline._services.readiness_checker.assess(
        context=prepared.context,
        artifact=prepared.engineered_artifact,
        contract=prepared.contract,
    )
    splits = SplitConfiguration(
        strategy=SplitStrategy.TEMPORAL,
        train_ratio=0.70,
        validation_ratio=0.15,
        test_ratio=0.15,
        random_seed=42,
        justification="Temporal Bakery synthetic verification",
    )
    split = pipeline._services.splitter.split(readiness=readiness, configuration=splits)
    split_blob, _ = _admit_clean(
        env, tok=token, fac_id=factory, data=split.model_dump_json().encode()
    )
    configuration_record = configuration()
    preparation_sha = build_preparation_descriptor(pipeline._services).canonical_sha256
    with _authenticated(env, token) as conn:
        split_row = MLRepository.create_preprocessing_split(
            conn,
            **tenant,
            **TASK,
            dataset_revision_id=revision.revision_id,
            split_strategy="time",
            preparation_semantic_sha256=preparation_sha,
            split_manifest_artifact_id=split_blob.artifact_id,
            train_row_count=split.train.row_count,
            val_row_count=split.validation.row_count,
            test_row_count=split.test.row_count,
        )
        run = MLRepository.create_training_run(
            conn,
            **tenant,
            **TASK,
            dataset_revision_id=revision.revision_id,
            split_id=split_row.split_id,
            requested_by_user_id=actor,
            candidate_config=configuration_record.model_dump(mode="json"),
        )
        train_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=factory,
            job_type="ml_train",
            idempotency_key="wp05-unattended-training",
            payload=scientific_worker_payload({"mapping_approval_id": str(approval.approval_id)}),
            training_run_id=run.training_run_id,
        )
    lease = _claim(env, train_job)
    with env["worker"].transaction() as conn:
        inputs = Worker.resolve_inputs(conn, lease=lease)
    by_role = {artifact.role: artifact for artifact in inputs.artifacts}
    assert (
        inputs.training.split_id == split_row.split_id
        and inputs.mapping.approval_id == approval.approval_id
    )
    assert inputs.source_dataset.revision_id == revision.parent_revision_id
    assert _input_bytes(env, by_role["source_dataset"]) == _read_bytes(
        pipeline.dataset_storage, factory, prepared.raw_artifact.reference
    )
    assert _input_bytes(env, by_role["raw_dataset"]) == _read_bytes(
        pipeline.dataset_storage, factory, prepared.engineered_artifact.reference
    )
    assert _input_bytes(env, by_role["split_manifest"]) == split.model_dump_json().encode()
    assert inputs.training.candidate_config_jsonb == configuration_record.model_dump(mode="json")

    trained = pipeline.train_prepared(
        prepared,
        training_config=configuration_record,
        split_config=splits,
        auto_activate_if_accepted=False,
    )
    assert (
        trained.evaluation.decision == EvaluationDecision.ACCEPTED and not trained.reused_existing
    )
    assert trained.split_manifest.train.record_ids == split.train.record_ids
    version = trained.registry_entry.version
    assert version.preparation_semantic_sha256 == preparation_sha
    model_bytes = _read_bytes(pipeline.model_storage, factory, version.artifact)
    model_blob, digest = _stage(
        env, lease, model_bytes, kind="model_version", media_type="application/octet-stream"
    )
    assert digest == version.artifact.content_sha256
    assert _scan(env, model_blob, model_bytes)["scan_status"] == "clean"
    mae = Decimal(str(trained.evaluation.selected_mae)).quantize(Decimal("0.000001"))
    model_args = dict(
        training_run_id=run.training_run_id,
        model_artifact_id=model_blob.artifact_id,
        contract_sha256=version.contract_sha256,
        implementation_sha256=version.implementation_sha256,
        preparation_semantic_sha256=preparation_sha,
        primary_metric_name="mae",
        primary_metric_value=mae,
    )
    metrics = {"mae": float(mae)}
    with env["worker"].transaction() as conn:
        Worker.begin_publication(conn, lease=lease, entries=[model_entry(model_args, run, metrics)])
        model_id, _ = MLRepository.publish_model_version(
            conn, **lease.publication_arguments(), **model_args, metrics=metrics
        )
        Worker.commit_publication(conn, lease=lease)

    # Activation stays an explicitly authorized human action.
    eval_blob, _ = _admit_clean(
        env, tok=token, fac_id=factory, data=trained.evaluation.model_dump_json().encode()
    )
    with _authenticated(env, token) as conn:
        assert (
            Worker.committed_results(conn, **tenant, job_id=train_job.job_id)[0].result_id
            == model_id
        )
        MLRepository.promote_model_version(
            conn,
            factory_id=factory,
            **TASK,
            action="promote",
            operation_id=uuid4(),
            expected_active_model_version_id=None,
            expected_generation=0,
            to_model_version_id=model_id,
            comparison_evidence_artifact_id=eval_blob.artifact_id,
            active_mae=None,
            challenger_mae=None,
            reason="Authorized synthetic model activation",
        )
    pipeline.model_registry.transition(
        request=ModelTransitionRequest(
            scope=version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=version.model_version_id,
            requested_by=str(actor),
            reason="Authorized synthetic registry activation",
        )
    )
    future = synthetic_csv(tmp_path, TASK["process_code"], 500, rows=4, training=False)
    future.write_bytes(future.read_bytes().replace(str(FACTORY_A).encode(), str(factory).encode()))
    options = dict(factory_id=factory, process_id=TASK["process_code"])
    prediction_context, prediction_raw, prediction_mapping = pipeline._raw_request(
        factory_id=factory,
        csv_path=future,
        contract=prepared.contract,
        purpose=DatasetPurpose.PREDICTION,
        explicit_source_units=None,
        model_version_id=version.model_version_id,
    )
    prediction_engineered, _ = pipeline._services.workflow().prepare_dataset(
        context=prediction_context,
        raw_artifact=prediction_raw,
        contract=prepared.contract,
        mapping=prediction_mapping,
    )
    raw_data = _read_bytes(pipeline.dataset_storage, factory, prediction_raw.reference)
    engineered_data = _read_bytes(
        pipeline.dataset_storage, factory, prediction_engineered.reference
    )
    raw_blob, raw_sha = _admit_clean(env, tok=token, fac_id=factory, data=raw_data)
    eng_blob, eng_sha = _admit_clean(env, tok=token, fac_id=factory, data=engineered_data)
    with _authenticated(env, token) as conn:
        raw_rev = _register(
            conn,
            tenant,
            actor,
            "prediction",
            raw_blob,
            raw_sha,
            pipeline.dataset_registry.get(
                factory_id=factory,
                dataset_revision_id=_identity(prediction_context, "ingested"),
            ).metadata,
            prepared.contract,
        )
        eng_rev = _register(
            conn,
            tenant,
            actor,
            "prediction",
            eng_blob,
            eng_sha,
            prediction_engineered.metadata,
            prepared.contract,
            dataset_id=raw_rev.dataset_id,
            parent=raw_rev.revision_id,
        )
        prediction_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=factory,
            job_type="ml_predict",
            idempotency_key="wp05-unattended-prediction",
            payload=scientific_worker_payload({}),
            model_version_id=model_id,
            dataset_revision_id=raw_rev.revision_id,
            engineered_revision_id=eng_rev.revision_id,
        )
    lease = _claim(env, prediction_job)
    with env["worker"].transaction() as conn:
        inputs = Worker.resolve_inputs(conn, lease=lease)
    assert inputs.model.model_version_id == model_id
    custody = {artifact.role: _input_bytes(env, artifact) for artifact in inputs.artifacts}
    assert custody == {
        "raw_dataset": raw_data,
        "engineered_dataset": engineered_data,
        "model": model_bytes,
    }
    materialized = tmp_path / "verified-prediction.csv"
    materialized.write_bytes(custody["raw_dataset"])
    batch = pipeline.predict(**options, csv_path=materialized)
    assert batch.successful_count == 4
    assert batch.input_artifact.reference.content_sha256 == eng_sha
    issuance = PredictionIssuance.capture(
        IssuedPrediction(batch, "authorized_waste"),
        issuer_id="wp05-synthetic",
        issued_at=batch.timing.finished_at + timedelta(microseconds=1),
        synthetic_reference=True,
    )
    _, issue = issuance.resolve()
    content = batch.model_dump_json(warnings="error").encode()
    handle, digest = _stage(env, lease, content, kind="prediction_execution")
    assert digest == issue.payload_sha256
    _scan(env, handle, content)
    prediction_args = dict(
        model_version_id=model_id,
        request_revision_id=raw_rev.revision_id,
        engineered_revision_id=eng_rev.revision_id,
        receipt_sha256=issue.receipt_sha256,
        payload_sha256=digest,
        canonical_payload_artifact_id=handle.artifact_id,
        is_synthetic_reference=True,
    )
    rows = [
        dict(
            observation_id=str(row.observation_id),
            record_id=str(row.record_id),
            row_position=row.row_position,
            prediction_status="issued",
            predicted_value=str(Decimal(str(row.predicted_value)).quantize(Decimal("0.000001"))),
        )
        for row in batch.predictions
    ]
    with env["worker"].transaction() as conn:
        Worker.begin_publication(
            conn, lease=lease, entries=prediction_entries(prediction_args, rows)
        )
        prediction_id = MLRepository.publish_prediction_execution(
            conn,
            **lease.publication_arguments(),
            **prediction_args,
            rows=rows,
        )
        Worker.commit_publication(conn, lease=lease)
    with _authenticated(env, token) as conn:
        (receipt,) = Worker.committed_results(conn, **tenant, job_id=prediction_job.job_id)
        assert receipt.result_id == prediction_id


def test_competing_claim_expiry_reclaim_and_abandoned_output(prepared_scope):
    from concurrent.futures import ThreadPoolExecutor
    from datetime import UTC, datetime
    from threading import Barrier
    from time import sleep

    env, organization, factory, _, token, pipeline, prepared, revision, _ = prepared_scope
    readiness = pipeline._services.readiness_checker.assess(
        context=prepared.context, artifact=prepared.engineered_artifact, contract=prepared.contract
    )
    payload = readiness.model_dump_json().encode()
    job = _submit(prepared_scope)
    synchronize = Barrier(2)

    def claim():
        with env["worker"].transaction() as conn:
            synchronize.wait(timeout=5)
            return Worker.claim(conn, lease_seconds=8)

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(claim) for _ in range(2)]
        claims = [future.result(timeout=10) for future in calls]
    (lease,) = [item for item in claims if item is not None]
    assert lease.job_id == job.job_id
    with env["worker"].transaction() as conn:
        assert Worker.renew(conn, lease=lease, extend_seconds=2).extended
    handle, _ = _stage(env, lease, payload)
    with env["worker"].transaction() as conn:
        expires = Worker.resolve_inputs(conn, lease=lease).lease_expires_at
    sleep(max(0, (expires - datetime.now(UTC)).total_seconds()) + 0.1)
    with pytest.raises(DatabaseIntegrityError), env["worker"].transaction() as conn:
        Worker.resolve_inputs(conn, lease=lease)
    with env["worker"].transaction() as conn:
        assert OperationsRepository.reclaim_expired_durable_jobs(conn) >= 1
    replacement = _claim(env, job)
    assert replacement.fencing_token > lease.fencing_token
    assert replacement.lease_token != lease.lease_token
    replacement_handle, digest = _stage(env, replacement, payload)
    assert replacement_handle.artifact_id != handle.artifact_id
    assert replacement_handle.storage_key != handle.storage_key
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        Worker.resolve_inputs(
            conn, lease=replacement.model_copy(update={"lease_token": lease.lease_token})
        )
    with pytest.raises(DatabaseIntegrityError), env["worker"].transaction() as conn:
        Worker.resolve_inputs(conn, lease=lease)
    # Backdate only synthetic fixture metadata to exercise the maintenance retention gate.
    with env["migrator"].transaction() as conn:
        conn.exec_driver_sql("SET LOCAL ROLE taqamind_artifact_broker")
        conn.execute(
            text("""
            UPDATE industrial.artifact_blobs SET created_at=clock_timestamp()-interval '16 minutes'
            WHERE artifact_id=:id
        """),
            {"id": handle.artifact_id},
        )
    with env["maint"].transaction() as conn:
        assert handle.artifact_id in Worker.mark_abandoned_outputs(conn)
    assert _scan(env, replacement_handle, payload)["scan_status"] == "clean"
    args = dict(
        revision_id=revision.revision_id,
        readiness_status=readiness.status.value,
        blocking_issue_count=readiness.result.report.summary.blocking_count,
        warning_count=readiness.result.report.summary.warning_count,
        evidence_artifact_id=replacement_handle.artifact_id,
    )
    entry = scientific_manifest_entry(
        "dataset_validation_readiness",
        args | {"profile_summary_jsonb": {}, "evidence_artifact_sha256": digest},
    )
    with pytest.raises(DatabaseIntegrityError) as superseded, env["worker"].transaction() as conn:
        Worker.begin_publication(conn, lease=lease, entries=[entry])
    assert superseded.value.sqlstate == "55000"
    with env["worker"].transaction() as conn:
        opened = Worker.begin_publication(conn, lease=replacement, entries=[entry])
        result_id = IndustrialDataRepository.publish_validation_readiness(
            conn,
            **replacement.publication_arguments(),
            **args,
            evidence_sha256=digest,
            profile_summary={},
        )
        receipt = Worker.commit_publication(conn, lease=replacement)
    with pytest.raises(DatabaseIntegrityError) as absent, env["worker"].read_transaction() as conn:
        Worker.reconcile_publication(conn, lease=lease, manifest_sha256=opened.manifest_sha256)
    assert absent.value.sqlstate == "55000"
    with env["worker"].read_transaction() as conn:
        recovered = Worker.reconcile_publication(
            conn,
            lease=replacement,
            manifest_sha256=opened.manifest_sha256,
        )
    assert recovered.published_set_sha256 == receipt.published_set_sha256
    with _authenticated(env, token) as conn:
        (result,) = Worker.committed_results(
            conn,
            organization_id=organization,
            factory_id=factory,
            job_id=job.job_id,
        )
        assert result.result_id == result_id


def test_same_tenant_different_factory_and_other_tenant_never_share_attempt(prepared_scope):
    from taqamind.core.persistence import TenancyRepository

    env, org, factory, actor, token, _, source, _, _ = prepared_scope
    other_org, other_factory, other_actor, _, other_token, _ = _create_tenant_actor(env)
    with _authenticated(env, token) as conn:
        alternate_factory = TenancyRepository.create_factory(
            conn,
            organization_id=org,
            sector_code=TASK["sector_code"],
            factory_code="WP05-B",
            display_name="Other authorized test facility",
        ).factory_id
        TenancyRepository.enable_factory_process(
            conn,
            organization_id=org,
            factory_id=alternate_factory,
            sector_code=TASK["sector_code"],
            process_code=TASK["process_code"],
        )
    home_job = _submit(prepared_scope)
    home = _claim(env, home_job)
    for job_org, job_factory, job_actor, job_token in (
        (org, alternate_factory, actor, token),
        (other_org, other_factory, other_actor, other_token),
    ):
        asset, digest = _admit_clean(
            env,
            tok=job_token,
            fac_id=job_factory,
            data=uuid4().hex.encode(),
        )
        with _authenticated(env, job_token) as conn:
            d = _register(
                conn,
                dict(organization_id=job_org, factory_id=job_factory),
                job_actor,
                "training",
                asset,
                digest,
                source.engineered_artifact.metadata,
                source.contract,
            )
            other_job = OperationsRepository.submit_durable_job(
                conn,
                factory_id=job_factory,
                job_type="dataset_validation",
                idempotency_key=str(uuid4()),
                dataset_revision_id=d.revision_id,
                payload=scientific_worker_payload({}),
            )
        other = _claim(env, other_job)
        forged = other.model_copy(update={"lease_token": home.lease_token})
        with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
            Worker.resolve_inputs(conn, lease=forged)
        with env["worker"].transaction() as conn:
            assert Worker.resolve_inputs(conn, lease=other).dataset.revision_id == d.revision_id
            Worker.fail(conn, lease=other, retryable=False, failure_code="SYNTHETIC_TEST_END")
    assert home.factory_id == factory
    with env["worker"].transaction() as conn:
        Worker.fail(conn, lease=home, retryable=False, failure_code="SYNTHETIC_TEST_END")


def test_scoped_native_or_indicative_valuation_and_cei(db_environment, tmp_path, record_property):
    from tests.core.persistence.test_wp04_authority_integration import _run_genuine_cei

    class ScopedExecution:
        payload = staticmethod(scientific_worker_payload)

        def claim(self, env, submission):
            self.lease = _claim(env, submission, seconds=180)
            self.attempt = self.lease.publication_arguments()

        def inputs(self, env):
            with env["worker"].transaction() as conn:
                inputs = Worker.resolve_inputs(conn, lease=self.lease)
            return inputs, {asset.role: _input_bytes(env, asset) for asset in inputs.artifacts}

        def admit(self, env, kind, content):
            handle, digest = _stage(env, self.lease, content, kind=kind)
            assert _scan(env, handle, content)["scan_status"] == "clean"
            return handle, digest

        def begin(self, conn, entries):
            return Worker.begin_publication(conn, lease=self.lease, entries=entries)

        def reconcile(self, conn, manifest_sha256):
            return Worker.reconcile_publication(
                conn, lease=self.lease, manifest_sha256=manifest_sha256
            )

        def committed(self, conn, *, organization_id, factory_id):
            return {
                row.result_kind: row.result_id
                for row in Worker.committed_results(
                    conn,
                    organization_id=organization_id,
                    factory_id=factory_id,
                    job_id=self.lease.job_id,
                )
            }

    env = dict(db_environment, blob_store=LocalIsolatedArtifactStore(tmp_path / "blobs"))
    _run_genuine_cei(env, tmp_path, record_property, scoped_worker=ScopedExecution())


def test_lease_operation_costs_on_actual_postgresql(prepared_scope):
    import json
    from functools import partial
    from time import perf_counter_ns

    import psycopg
    from sqlalchemy import event

    from taqamind.core.persistence import Database

    env, _, _, _, _, pipeline, prepared, revision, _ = prepared_scope
    observations = []
    current = None

    def count(key):
        if current is not None:
            current[key] += 1

    class CountedCursor(psycopg.Cursor):
        def execute(self, query, params=None, **options):
            count("dbapi_cursor_executions")
            return super().execute(query, params, **options)

    class CountedConnection(psycopg.Connection):
        def commit(self):
            count("dbapi_commit_methods")
            return super().commit()

        def rollback(self):
            count("dbapi_rollback_methods")
            return super().rollback()

    def observe(sample):
        if current is not None and sample.metric in {"acquisition", "transaction", "pool_busy"}:
            current["database_samples"].append(asdict(sample))

    def record(database, name, invoke, *, read_only=False):
        nonlocal current
        current = {
            "operation": name,
            "business_cursor_executions": 0,
            "transaction_setup_cursors": 0,
            "pool_reset_events": 0,
            "dbapi_cursor_executions": 0,
            "dbapi_commit_methods": 0,
            "dbapi_rollback_methods": 0,
            "database_samples": [],
        }
        started = perf_counter_ns()
        try:
            transaction = database.read_transaction if read_only else database.transaction
            with transaction() as conn:
                return invoke(conn)
        finally:
            current["duration_ns"] = perf_counter_ns() - started
            observations.append(current)
            current = None

    readiness = pipeline._services.readiness_checker.assess(
        context=prepared.context,
        artifact=prepared.engineered_artifact,
        contract=prepared.contract,
    )
    readiness.require_split_eligibility()
    payload = readiness.model_dump_json().encode()
    digest = hashlib.sha256(payload).hexdigest()
    with Database(env["worker"].config, observer=observe) as worker_db:

        @event.listens_for(worker_db.engine, "do_connect")
        def connect(dialect, connection_record, cargs, cparams):
            return CountedConnection.connect(*cargs, **cparams, cursor_factory=CountedCursor)

        @event.listens_for(worker_db.engine, "before_cursor_execute")
        def before_cursor(conn, cursor, statement, parameters, context, executemany):
            if statement.lstrip().upper().startswith("SET TRANSACTION "):
                count("transaction_setup_cursors")
            else:
                count("business_cursor_executions")

        @event.listens_for(worker_db.engine, "reset")
        def reset(*_):
            count("pool_reset_events")

        for _ in range(12):
            job = _submit(prepared_scope)
            lease = record(worker_db, "scoped_claim", Worker.claim)
            assert lease.job_id == job.job_id
            for _ in range(4):
                inputs = record(
                    worker_db,
                    "scoped_resolve_inputs",
                    partial(Worker.resolve_inputs, lease=lease),
                )
                assert inputs.dataset.revision_id == revision.revision_id
                assert record(
                    worker_db, "scoped_heartbeat", partial(Worker.renew, lease=lease)
                ).extended

            if output := os.getenv("TAQAMIND_WP05_BENCHMARK_OUTPUT"):
                plan_output = Path(output).with_suffix(".explain.json")
                if not plan_output.exists():
                    secret = lease.lease_token.get_secret_value()
                    with worker_db.transaction() as conn:
                        plan = conn.execute(
                            text(
                                "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT "
                                "operations.get_scientific_worker_inputs(:job,:fence,:token,:sha)"
                            ),
                            {
                                "job": lease.job_id,
                                "fence": lease.fencing_token,
                                "token": secret,
                                "sha": lease.canonical_request_sha256,
                            },
                        ).scalar_one()
                    encoded = json.dumps(plan, indent=2)
                    assert secret not in encoded
                    plan_output.write_text(encoded + "\n", encoding="utf-8")

            stage = partial(
                Worker.stage_output,
                lease=lease,
                kind="dataset_validation_readiness",
                content_sha256=digest,
                byte_size=len(payload),
                media_type="application/json",
            )
            handle = record(worker_db, "scoped_output_begin", stage)
            assert record(worker_db, "scoped_output_replay", stage) == handle
            scan_started = perf_counter_ns()
            assert _scan(env, handle, payload)["scan_status"] == "clean"
            observations.append(
                {
                    "operation": "independent_scan_and_finalize",
                    "duration_ns": perf_counter_ns() - scan_started,
                    "measurement_boundary": "local object write, verification, scanner transaction",
                }
            )
            args = dict(
                revision_id=revision.revision_id,
                readiness_status=readiness.status.value,
                blocking_issue_count=readiness.result.report.summary.blocking_count,
                warning_count=readiness.result.report.summary.warning_count,
                evidence_artifact_id=handle.artifact_id,
            )
            profile = {"rows": revision.row_count}
            entries = [
                scientific_manifest_entry(
                    "dataset_validation_readiness",
                    args
                    | {
                        "profile_summary_jsonb": profile,
                        "evidence_artifact_sha256": digest,
                    },
                )
            ]

            def publish(conn, lease=lease, entries=entries, args=args, profile=profile):
                opened = Worker.begin_publication(conn, lease=lease, entries=entries)
                IndustrialDataRepository.publish_validation_readiness(
                    conn,
                    **lease.publication_arguments(),
                    **args,
                    profile_summary=profile,
                    evidence_sha256=digest,
                )
                Worker.commit_publication(conn, lease=lease)
                return opened

            opened = record(worker_db, "scoped_v2_publication", publish)
            receipt = record(
                worker_db,
                "scoped_reconcile",
                partial(
                    Worker.reconcile_publication,
                    lease=lease,
                    manifest_sha256=opened.manifest_sha256,
                ),
                read_only=True,
            )
            assert receipt.finalization_state == "replay_committed"
    assert all(
        row["business_cursor_executions"]
        == (3 if row["operation"] == "scoped_v2_publication" else 1)
        for row in observations
        if "business_cursor_executions" in row
    )
    if output := os.getenv("TAQAMIND_WP05_BENCHMARK_OUTPUT"):
        Path(output).write_text(json.dumps(observations, indent=2) + "\n", encoding="utf-8")


def test_cancellation_waits_for_the_input_authority_linearization(prepared_scope, record_property):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic, perf_counter_ns, sleep

    env, _, _, _, token, _, _, _, _ = prepared_scope
    job = _submit(prepared_scope)
    lease = _claim(env, job)
    started = Event()

    def cancel():
        with _authenticated(env, token) as conn:
            started.set()
            return OperationsRepository.request_cancel_durable_job(conn, job_id=job.job_id)

    with ThreadPoolExecutor(max_workers=1) as threads:
        with env["worker"].transaction() as conn:
            assert Worker.resolve_inputs(conn, lease=lease).binding.job_id == job.job_id
            started_ns = perf_counter_ns()
            pending = threads.submit(cancel)
            assert started.wait(2)
            with _role_db(DatabaseRole.MONITOR) as monitor, monitor.read_transaction() as observer:
                until = monotonic() + 1
                blocked = False
                while not blocked and monotonic() < until:
                    blocked = observer.exec_driver_sql(
                        "SELECT EXISTS (SELECT 1 FROM pg_catalog.pg_locks "
                        "WHERE NOT granted AND locktype IN ('tuple','transactionid'))"
                    ).scalar_one()
                    if not blocked:
                        sleep(0.01)
                assert blocked and not pending.done()
        assert pending.result(timeout=5) in {"cancelled", "cancel_requested"}
        record_property(
            "cancellation_with_controlled_lock_elapsed_ns", perf_counter_ns() - started_ns
        )
    with pytest.raises(DatabaseIntegrityError), env["worker"].transaction() as conn:
        Worker.resolve_inputs(conn, lease=lease)


def test_transport_loss_discards_uncommitted_scoped_publication(prepared_scope):
    from taqamind.core.persistence.exceptions import DatabaseTransactionError

    env, org, factory, _, token, _, _, revision, _ = prepared_scope
    job = _submit(prepared_scope)
    lease = _claim(env, job)
    payload = b'{"synthetic_transport_probe":true}'
    asset, digest = _stage(env, lease, payload)
    _scan(env, asset, payload)
    args = dict(
        revision_id=revision.revision_id,
        readiness_status="ready",
        blocking_issue_count=0,
        warning_count=0,
        profile_summary_jsonb={},
        evidence_artifact_id=asset.artifact_id,
        evidence_artifact_sha256=digest,
    )
    entry = scientific_manifest_entry("dataset_validation_readiness", args)
    with pytest.raises(DatabaseTransactionError), env["worker"].transaction() as conn:
        opened = Worker.begin_publication(conn, lease=lease, entries=[entry])
        conn.connection.driver_connection.close()
    with (
        pytest.raises(DatabaseIntegrityError) as rejected,
        env["worker"].read_transaction() as conn,
    ):
        Worker.reconcile_publication(conn, lease=lease, manifest_sha256=opened.manifest_sha256)
    assert rejected.value.sqlstate == "55000"
    with _authenticated(env, token) as conn:
        assert (
            Worker.committed_results(
                conn, organization_id=org, factory_id=factory, job_id=job.job_id
            )
            == ()
        )
    with env["worker"].transaction() as conn:
        assert (
            Worker.begin_publication(conn, lease=lease, entries=[entry]).manifest_sha256
            == opened.manifest_sha256
        )
        conn.rollback()
    with env["worker"].transaction() as conn:
        Worker.fail(conn, lease=lease, retryable=False, failure_code="SYNTHETIC_TEST_END")


def test_scoped_authority_rechecks_account_before_read_or_scanner_completion(prepared_scope):
    env, _, _, actor, _, _, _, _, _ = prepared_scope
    lease = _claim(env, _submit(prepared_scope))
    handle, _ = _stage(env, lease, b'{"account_revocation_probe":true}')
    statement = text("UPDATE identity.users SET account_status=:status WHERE user_id=:uid")
    with env["auth"].transaction() as conn:
        conn.execute(statement, {"status": "disabled", "uid": actor})
    try:
        with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
            Worker.resolve_inputs(conn, lease=lease)
        with pytest.raises(DatabaseAuthorizationError), env["scanner"].transaction() as conn:
            ArtifactLifecycleRepository.finalize_admission(
                conn,
                artifact_id=handle.artifact_id,
                **_location(handle),
                verified_sha256="0" * 64,
                verified_byte_size=1,
                scan_status="clean",
                scanner_attestation_sha256="0" * 64,
            )
    finally:
        with env["auth"].transaction() as conn:
            conn.execute(statement, {"status": "active", "uid": actor})
    with env["worker"].transaction() as conn:
        Worker.fail(conn, lease=lease, retryable=False, failure_code="SYNTHETIC_TEST_END")


def test_scanned_output_from_another_attempt_cannot_publish(prepared_scope):
    env, _, _, _, _, pipeline, prepared, revision, _ = prepared_scope
    with env["worker"].read_transaction() as conn:
        assert conn.exec_driver_sql("SELECT current_user").scalar_one() == "taqamind_worker"
    with env["scanner"].read_transaction() as conn:
        assert conn.exec_driver_sql("SELECT current_user").scalar_one() == "taqamind_scanner"
    first = _claim(env, _submit(prepared_scope))
    second = _claim(env, _submit(prepared_scope))
    readiness = pipeline._services.readiness_checker.assess(
        context=prepared.context, artifact=prepared.engineered_artifact, contract=prepared.contract
    )
    payload = readiness.model_dump_json().encode()
    output, sha = _stage(env, second, payload)
    assert _scan(env, output, payload)["scan_status"] == "clean"
    args = dict(
        revision_id=revision.revision_id,
        readiness_status=readiness.status.value,
        blocking_issue_count=readiness.result.report.summary.blocking_count,
        warning_count=readiness.result.report.summary.warning_count,
        evidence_artifact_id=output.artifact_id,
    )
    manifest = scientific_manifest_entry(
        "dataset_validation_readiness",
        args
        | {
            "profile_summary_jsonb": {},
            "evidence_artifact_sha256": sha,
        },
    )
    with pytest.raises(DatabaseAuthorizationError), env["worker"].transaction() as conn:
        Worker.begin_publication(conn, lease=first, entries=[manifest])
        IndustrialDataRepository.publish_validation_readiness(
            conn, **first.publication_arguments(), **args, evidence_sha256=sha, profile_summary={}
        )
    with env["worker"].transaction() as conn:
        Worker.fail(conn, lease=first, retryable=False, failure_code="SYNTHETIC_TEST_END")
    with env["worker"].transaction() as conn:
        Worker.begin_publication(conn, lease=second, entries=[manifest])
        IndustrialDataRepository.publish_validation_readiness(
            conn, **second.publication_arguments(), **args, evidence_sha256=sha, profile_summary={}
        )
        assert Worker.commit_publication(conn, lease=second).job_status == "succeeded"
