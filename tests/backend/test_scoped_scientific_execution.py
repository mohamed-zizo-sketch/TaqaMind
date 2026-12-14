"""Synthetic HTTP-to-worker execution using the qualified PostgreSQL authorities."""

from __future__ import annotations

import hashlib
import json
import os
from csv import reader, writer
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from threading import Event, Thread
from time import perf_counter_ns
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from taqamind.analytics.financial import EffectivePriceSpec, PriceBasisKind
from taqamind.backend.api import COOKIE_NAME
from taqamind.backend.app import create_app
from taqamind.backend.cei_execution import SyntheticPlanningAuthority
from taqamind.backend.demo_science import FACTORY_ID, write_bakery_csv
from taqamind.backend.financial_execution import SyntheticEconomicAuthority
from taqamind.backend.postgres_app import create_postgres_app, describe_postgres_contract
from taqamind.backend.postgres_authority import PostgresAuthority
from taqamind.backend.postgres_training import LocalTrainingPreparation
from taqamind.backend.postgres_upload import LocalArtifactIntake
from taqamind.backend.scientific_custody import LocalScientificCustody, LocalScientificScanner
from taqamind.backend.scoped_worker import ScopedScientificWorker
from taqamind.backend.services import BackendService
from taqamind.backend.settings import BackendSettings
from taqamind.core.interfaces.model_registry import ModelScope
from taqamind.core.persistence import Database, DatabaseConfig, DatabaseRole
from taqamind.core.persistence.analytics_repository import AnalyticsRepository
from taqamind.core.persistence.auth_repository import AuthPersistenceRepository
from taqamind.core.persistence.optimization_repository import OptimizationRepository
from taqamind.core.persistence.tenancy_repository import SessionContextBinder, TenancyRepository
from taqamind.domains.food_beverage.processes.bakery import TASK_ID
from taqamind.integration.contracts import ApprovedDisposition
from taqamind.optimization import OptimizationExecutionRequest, canonical_sha256
from tests.backend.test_live_postgres import ORIGIN, live, login  # noqa: F401
from tests.core.persistence.test_wp03_scientific_authority_integration import _admit_clean
from tests.integration.cross_engine.test_cei_wp05_planning import food_plan

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_BE_WP02_DB_TESTS") != "1",
    reason="Requires the disposable PostgreSQL integration database",
)


@pytest.mark.parametrize("kind", ("dataset_readiness", "training"))
def test_http_scientific_job_through_scoped_worker_and_scanner(live, tmp_path, kind):  # noqa: F811
    _, tenants, databases = live
    tenant, other = tenants
    factory, org = tenant["factory_id"], tenant["organization_id"]
    base = f"/api/v1/organizations/{org}/factories/{factory}"
    root = tmp_path / "private"
    intake = LocalArtifactIntake(databases[DatabaseRole.SCANNER], root)
    custody = LocalScientificCustody(intake.store, tmp_path / "scanner")
    scoped = PostgresAuthority(
        databases[DatabaseRole.APPLICATION],
        databases[DatabaseRole.AUTH],
        request_key=b"wp03-test-only-key-must-be-unique" * 2,
        intake=intake,
        scoped_science=True,
        training=LocalTrainingPreparation(custody, tmp_path / "prep"),
    )
    app = create_app(BackendSettings(browser_origin=ORIGIN), backend_service=BackendService(scoped))
    describe_postgres_contract(
        app, isolated_artifact_intake=True, scoped_science=True, training_enabled=True
    )
    cfg = DatabaseConfig.from_env(
        role=DatabaseRole.WORKER, env_file=os.environ["TAQAMIND_MIGRATION_ENV_FILE"]
    )
    source = write_bakery_csv(tmp_path / "bakery.csv", training=True)
    body = source.read_bytes().replace(str(FACTORY_ID).encode(), factory.encode())
    if kind == "training":
        body = body.replace(b"synthetic-bakery-", b"synthetic-training-")
    columns = next(reader(body.decode().splitlines()))
    observations = {"scope": {"organization_id": org, "factory_id": factory}}
    phases = {}

    def observe_phase(name: str, elapsed_ns: int) -> None:
        phases.setdefault(name, []).append(elapsed_ns)

    with TestClient(app, base_url=ORIGIN) as client, Database(cfg) as worker_db:
        csrf = login(client, tenant).json()["csrf_token"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
        uploaded = client.post(
            base + f"/datasets?task_id={TASK_ID}&process_code=bakery&synthetic_reference=true",
            headers=headers
            | {
                "Content-Type": "text/csv",
                "X-Filename": "bakery.csv",
                "Idempotency-Key": f"wp03-source-{kind}",
            },
            content=body,
        )
        assert uploaded.status_code == 201, uploaded.text
        observations["upload"] = uploaded.json()
        revision = uploaded.json()["latest_revision_id"]
        readiness_path = base + f"/revisions/{revision}/readiness"
        assert client.get(readiness_path).status_code == 404
        approved = client.post(
            base + f"/revisions/{revision}/mapping-approvals",
            headers=headers,
            json={
                "confirmed_source_columns": columns,
                "source_units": {
                    "planned_batch_quantity_kg": "kg",
                    "planned_raw_material_kg": "kg",
                    "planned_processing_temp_c": "degC",
                    "planned_processing_duration_min": "min",
                    "waste_quantity_kg": "kg",
                },
            },
        )
        assert approved.status_code == 200, approved.text
        command = {
            "kind": kind,
            "task_id": TASK_ID,
            "dataset_revision_id": revision,
            "mapping_approval_id": approved.json()["approval_id"],
        }
        observations["mapping"] = approved.json()
        observations["job_request"] = command
        admission_headers = headers | {"Idempotency-Key": f"wp03-valid-{kind}"}
        forged = client.post(
            base + "/jobs",
            headers=admission_headers,
            json=command | {"mapping_approval_id": str(uuid4())},
        )
        assert forged.status_code == 404, forged.text
        worker = ScopedScientificWorker(
            worker_db, custody, tmp_path / "scratch", observe_phase=observe_phase
        )
        scanner = LocalScientificScanner(custody, databases[DatabaseRole.SCANNER])
        done = Event()
        scanner_outcomes = []

        def inspect():
            while not done.wait(0.02):
                if scanner.scan_once():
                    scanner_outcomes.append(True)

        thread = Thread(target=inspect)
        thread.start()
        try:
            started = perf_counter_ns()
            submitted = client.post(base + "/jobs", headers=admission_headers, json=command)
            observations["admission_ns"] = perf_counter_ns() - started
            assert submitted.status_code == 202, submitted.text
            assert submitted.json()["state"] == "queued"
            job_id = submitted.json()["job_id"]
            replay = client.post(base + "/jobs", headers=admission_headers, json=command)
            assert replay.status_code == 202 and replay.json()["job_id"] == job_id
            started = perf_counter_ns()
            assert worker.execute_once()
            observations["worker_total_ns"] = perf_counter_ns() - started
        finally:
            done.set()
            thread.join()
            worker.close()
        started = perf_counter_ns()
        job = client.get(base + f"/jobs/{job_id}")
        observations["retrieval_ns"] = perf_counter_ns() - started
        assert job.status_code == 200, job.text
        outcome = job.json()
        assert outcome["state"] == "succeeded", outcome
        (result,) = outcome["results"]
        assert outcome["result_id"] == result["result_id"]
        if kind == "training":
            assert len(scanner_outcomes) == 3
            assert result["result_kind"] == "model_version"
            response = client.get(base + "/models/" + result["result_id"])
            assert response.status_code == 200, response.text
            assert response.json()["model_status"] != "active"
            assert response.json()["preparation_semantic_fingerprint"]
            model_id = result["result_id"]
            path = base + "/models/" + model_id + "/activation"
            approval = {
                "operation_id": str(uuid4()),
                "expected_generation": 0,
                "reason": "Explicit human authorization of synthetic Bakery comparison",
            }
            wrong_factory = base.replace(str(factory), str(uuid4()))
            denied = client.post(
                wrong_factory + "/models/" + model_id + "/activation",
                headers=headers,
                json=approval,
            )
            assert denied.status_code == 404, denied.text
            foreign_csrf = login(client, other).json()["csrf_token"]
            denied = client.post(
                path,
                headers={"Origin": ORIGIN, "X-CSRF-Token": foreign_csrf},
                json=approval,
            )
            assert denied.status_code == 404, denied.text
            csrf = login(client, tenant).json()["csrf_token"]
            approval_headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf}
            done.clear()
            activation_scanner = Thread(target=inspect)
            activation_scanner.start()
            try:
                approved_model = client.post(path, headers=approval_headers, json=approval)
                assert approved_model.status_code == 200, approved_model.text
                assert approved_model.json()["active_generation"] == 1
                replay_model = client.post(path, headers=approval_headers, json=approval)
                assert replay_model.status_code == 200, replay_model.text
                assert replay_model.json()["replayed"] is True
            finally:
                done.set()
                activation_scanner.join()
            assert client.get(base + "/models/" + model_id).json()["model_status"] == "active"
            observations["activation"] = approved_model.json()

            # Existing historical business keys are actual Core record identities.
            # The qualified DB cannot represent a missing record id for a novel row.
            train_rows = list(reader(body.decode().splitlines()))
            target_index = train_rows[0].index("waste_quantity_kg")
            forecast = StringIO()
            output = writer(forecast)
            for row in train_rows[:5]:
                output.writerow(row[:target_index] + row[target_index + 1 :])
            forecast_body = forecast.getvalue().encode()
            done.clear()
            inference_scanner = Thread(target=inspect)
            inference_scanner.start()
            try:
                prediction_upload = client.post(
                    base + f"/datasets?task_id={TASK_ID}&process_code=bakery&purpose=prediction"
                    f"&synthetic_reference=true&model_id={model_id}",
                    headers=approval_headers
                    | {
                        "Content-Type": "text/csv",
                        "X-Filename": "forecast.csv",
                        "Idempotency-Key": "wp03a-approved-forecast",
                    },
                    content=forecast_body,
                )
                assert prediction_upload.status_code == 201, prediction_upload.text
                observations["prediction_upload"] = prediction_upload.json()
                prediction_revision = prediction_upload.json()["latest_revision_id"]
                prediction_mapping = client.post(
                    base + f"/revisions/{prediction_revision}/mapping-approvals",
                    headers=approval_headers,
                    json={
                        "confirmed_source_columns": train_rows[0][:target_index],
                        "source_units": {
                            "planned_batch_quantity_kg": "kg",
                            "planned_raw_material_kg": "kg",
                            "planned_processing_temp_c": "degC",
                            "planned_processing_duration_min": "min",
                        },
                    },
                )
                assert prediction_mapping.status_code == 200, prediction_mapping.text
                request = {
                    "kind": "prediction",
                    "task_id": TASK_ID,
                    "model_id": model_id,
                    "dataset_revision_id": prediction_revision,
                    "mapping_approval_id": prediction_mapping.json()["approval_id"],
                }
                submitted_prediction = client.post(
                    base + "/jobs",
                    headers=approval_headers | {"Idempotency-Key": "wp03a-approved-prediction"},
                    json=request,
                )
                assert submitted_prediction.status_code == 202, submitted_prediction.text
                inference_worker = ScopedScientificWorker(worker_db, custody, tmp_path / "scratch")
                try:
                    assert inference_worker.execute_once()
                finally:
                    inference_worker.close()
                prediction_job = client.get(
                    base + "/jobs/" + submitted_prediction.json()["job_id"]
                ).json()
                assert prediction_job["state"] == "succeeded", prediction_job
                (prediction_link,) = prediction_job["results"]
                assert prediction_link["result_kind"] == "prediction_execution"
                prediction_result = client.get(
                    base + "/predictions/" + prediction_link["result_id"]
                )
                assert prediction_result.status_code == 200, prediction_result.text
                assert prediction_result.json()["model_id"] == model_id
                assert len(prediction_result.json()["rows"]) == 4
                observations["prediction"] = prediction_result.json()
                observations["prediction_job"] = prediction_job
                observations["prediction_request"] = request
                observations["activation_request"] = approval
                _qualify_valuation(
                    client,
                    base,
                    factory,
                    approval_headers,
                    scoped,
                    worker_db,
                    custody,
                    tmp_path,
                    prediction_link["result_id"],
                    observations,
                )
                _qualify_cei(
                    client,
                    base,
                    tenant,
                    approval_headers,
                    scoped,
                    worker_db,
                    custody,
                    tmp_path,
                    prediction_link["result_id"],
                    observations,
                )
            finally:
                done.set()
                inference_scanner.join()

        else:
            assert scanner_outcomes == [True]
            assert result["result_kind"] == "dataset_validation_readiness"
            status = client.get(readiness_path)
            assert status.status_code == 200
            assert status.json()["engine_status"] == "blocked"
            observations["readiness"] = status.json()
            evidence = [
                json.loads(path.read_bytes())
                for path in root.rglob("*.blob")
                if path.read_bytes().startswith(b'{"task_id"')
            ]
            (report,) = evidence
            assert report["synthetic_reference"] and report["revision_id"] == revision
            issue_codes = {item["code"] for item in report["science"]["report"]["issues"]}
            assert "TARGET_SEMANTICS_UNCONFIRMED" in issue_codes
            assert len(result["content_sha256"]) == hashlib.sha256().digest_size * 2
        assert login(client, other).status_code == 200
        assert client.get(base + f"/jobs/{job_id}").status_code == 404

    if path := os.getenv("TAQAMIND_BE_WP03_JOURNEY_EVIDENCE"):
        from pathlib import Path

        target = Path(path)
        if kind == "training":
            target = target.with_name("wp03-http-training.json")
        target.write_text(
            json.dumps(observations | {"worker_phases_ns": phases, "outcome": outcome}, indent=2),
            encoding="utf-8",
        )


def _qualify_valuation(
    client, base, factory, headers, scoped, worker_db, custody, directory, prediction, evidence
):
    now = datetime.now(UTC)
    price = EffectivePriceSpec(
        price_id="wp03a-synthetic-bakery-rate",
        factory_id=UUID(factory),
        material_or_scrap_code="bakery-waste",
        accounting_scope="estimate",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        unit_price=Decimal("2"),
        currency="CUR",
        denominator_unit="kg",
        effective_start=now - timedelta(days=1),
        effective_end=now + timedelta(days=1),
        source_identity="Central Review local synthetic Bakery fixture",
        approval_ref="WP03-A synthetic price qualification",
        policy_version="1.0",
    )
    with scoped.api.transaction() as conn:
        SessionContextBinder.bind_verified_session(
            conn, raw_session_token=client.cookies[COOKIE_NAME]
        )
        database_price_id = AnalyticsRepository.approve_material_price(
            conn,
            factory_id=price.factory_id,
            material_code=price.material_or_scrap_code,
            price_kind="disposal_cost",
            currency_code=price.currency,
            unit_price=price.unit_price,
            unit_code=price.denominator_unit,
            effective_from=price.effective_start,
            effective_to=price.effective_end,
            policy_version=price.policy_version,
            content_sha256=canonical_sha256(price.model_dump(mode="json")),
        )
    authority = SyntheticEconomicAuthority(
        factory_id=UUID(factory),
        database_price_id=database_price_id,
        price=price,
        disposition=ApprovedDisposition(
            policy_ref="Local approval for synthetic disposal", eligible_fraction="0.4"
        ),
        as_of=now,
    )
    command = {
        "kind": "valuation",
        "task_id": TASK_ID,
        "prediction_id": prediction,
        "price_id": str(database_price_id),
    }
    keys = headers | {"Idempotency-Key": "wp03a-qualified-valuation"}
    assert client.post(base + "/jobs", headers=keys, json=command).status_code == 503
    scoped.economics = authority
    assert (
        client.post(base + "/jobs", headers=keys, json=command | {"unit_price": 700}).status_code
        == 422
    )
    assert (
        client.post(
            base + "/jobs", headers=keys, json=command | {"price_id": str(uuid4())}
        ).status_code
        == 404
    )
    assert (
        client.post(
            base + "/jobs", headers=keys, json=command | {"prediction_id": str(uuid4())}
        ).status_code
        == 404
    )
    scoped.economics = authority.model_copy(
        update={"price": price.model_copy(update={"source_identity": "Different source"})}
    )
    assert client.post(base + "/jobs", headers=keys, json=command).status_code == 409
    scoped.economics = authority

    submitted = client.post(base + "/jobs", headers=keys, json=command)
    assert submitted.status_code == 202, submitted.text
    replay = client.post(base + "/jobs", headers=keys, json=command)
    assert replay.status_code == 202 and replay.json()["job_id"] == submitted.json()["job_id"]
    worker = ScopedScientificWorker(worker_db, custody, directory / "scratch")
    try:
        assert worker.execute_once()
    finally:
        worker.close()
    job = client.get(base + "/jobs/" + submitted.json()["job_id"]).json()
    assert job["state"] == "succeeded", job
    (link,) = job["results"]
    assert link["result_kind"] == "indicative_financial_outcome"
    result = client.get(base + "/financial-results/" + link["result_id"])
    assert result.status_code == 200, result.text
    assert result.json()["prediction_id"] == prediction
    assert result.json()["indicative_amount"]["currency"] == "CUR"
    assert result.json()["origin"] == "indicative"
    assert Decimal(result.json()["indicative_amount"]["amount"]) > 0
    assert result.json() == client.get(base + "/financial-results/" + prediction).json()
    with scoped.api.read_transaction() as conn:
        SessionContextBinder.bind_verified_session(
            conn, raw_session_token=client.cookies[COOKIE_NAME]
        )
        digest = conn.execute(
            text("""SELECT evidence_sha256 FROM analytics.indicative_financial_outcomes
                     WHERE factory_id=:factory AND outcome_id=:outcome"""),
            {"factory": UUID(factory), "outcome": UUID(link["result_id"])},
        ).scalar_one()
    (published,) = [
        raw
        for blob in custody.store.root_dir.rglob("*.blob")
        if hashlib.sha256(raw := blob.read_bytes()).hexdigest() == digest
    ]
    financial_proof = json.loads(published)
    assert financial_proof["synthetic_reference"] and not financial_proof["realized_savings"]
    assert financial_proof["valuation"]["price_sha256"] == authority.price_sha256
    evidence.update(
        valuation_request=command,
        valuation_job=job,
        valuation=result.json(),
        valuation_provenance=financial_proof,
        valuation_artifact_sha256=digest,
    )


def test_synthetic_economic_authority_rejected_in_production(monkeypatch, tmp_path):
    monkeypatch.setenv("TAQAMIND_BACKEND_BROWSER_ORIGIN", ORIGIN)
    monkeypatch.setenv("TAQAMIND_BACKEND_ENVIRONMENT", "production")
    monkeypatch.setenv(
        "TAQAMIND_BACKEND_LOCAL_ECONOMIC_AUTHORITY_FILE", str(tmp_path / "rate.json")
    )
    monkeypatch.delenv("TAQAMIND_BACKEND_LOCAL_ARTIFACT_ROOT", raising=False)
    monkeypatch.delenv("TAQAMIND_BACKEND_JOB_REFERENCE_KEYS_FILE", raising=False)
    with pytest.raises(ValueError, match="Synthetic economics require explicit loopback"):
        create_postgres_app()
    monkeypatch.delenv("TAQAMIND_BACKEND_LOCAL_ECONOMIC_AUTHORITY_FILE")
    monkeypatch.setenv(
        "TAQAMIND_BACKEND_LOCAL_PLANNING_AUTHORITY_FILE", str(tmp_path / "plan.json")
    )
    with pytest.raises(ValueError, match="Synthetic planning requires explicit local"):
        create_postgres_app()


def _qualify_cei(
    client, base, tenant, headers, scoped, worker_db, custody, directory, prediction, evidence
):
    org, factory = UUID(tenant["organization_id"]), UUID(tenant["factory_id"])
    actor = tenant["user_id"]
    actor_token = client.cookies[COOKIE_NAME]
    scope = ModelScope(
        factory_id=factory, domain="food_beverage", process="bakery", task_id=TASK_ID
    )
    plan = food_plan(scope)
    operation = plan.operation
    request = OptimizationExecutionRequest(
        app_job_id=str(uuid4()),
        instance_digest=operation.instance.instance_digest,
        objective_spec=operation.objective,
        solver_config=operation.solver,
        factory_id=str(factory),
        requested_by=str(actor),
    )
    env = {"api": scoped.api, "scanner": scoped.intake.scanner, "blob_store": custody.store}
    request_artifact, request_digest = _admit_clean(
        env, tok=actor_token, fac_id=factory, data=request.to_canonical_json().encode()
    )
    scenario_artifact, _ = _admit_clean(
        env, tok=actor_token, fac_id=factory, data=operation.instance.to_canonical_json().encode()
    )
    policy_body = operation.solver.model_dump(mode="json")
    auth = AuthPersistenceRepository()
    with scoped.auth.transaction() as conn:
        reviewer = auth.create_user_with_password(
            conn,
            email=f"wp03a-reviewer-{uuid4().hex}@example.test",
            display_name="Synthetic independent reviewer",
            raw_password="Synthetic-reviewer-test-only#29",
        )
    with scoped.api.transaction() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=actor_token)
        role = conn.execute(
            text("""SELECT role_id FROM identity.organization_memberships
                    WHERE organization_id=:org AND user_id=:actor"""),
            {"org": org, "actor": actor},
        ).scalar_one()
        TenancyRepository.assign_membership(conn, user_id=reviewer.user_id, role_id=role)
        policy = OptimizationRepository.create_solver_policy(
            conn,
            organization_id=org,
            solver_engine="highs",
            policy_version="1.0.0",
            max_time_seconds=int(operation.solver.requested_time_limit_s),
            mip_gap_tolerance=Decimal(str(operation.solver.requested_mip_rel_gap)),
            deterministic_seed=operation.solver.requested_seed,
            policy_config=policy_body,
            policy_sha256=canonical_sha256(policy_body),
        )
        optimization = OptimizationRepository.create_optimization_request(
            conn,
            organization_id=org,
            factory_id=factory,
            sector_code="food_beverage",
            process_code="bakery",
            task_id=TASK_ID,
            operation_type="allocation",
            requested_by_user_id=actor,
            idempotency_key="wp03a-qualified-cei-plan",
            request_payload_sha256=request_digest,
            canonical_request_artifact_id=request_artifact.artifact_id,
        )
        scenario = OptimizationRepository.create_optimization_scenario(
            conn,
            organization_id=org,
            factory_id=factory,
            opt_request_id=optimization.opt_request_id,
            solver_policy_id=policy.solver_policy_id,
            scenario_name="Authorized Bakery allocation",
            problem_digest_sha256=operation.instance.instance_digest,
            canonical_problem_artifact_id=scenario_artifact.artifact_id,
            constraints_summary=operation.instance.constraint_config.model_dump(mode="json"),
        )
    with scoped.auth.transaction() as conn:
        reviewer_session = auth.create_session(
            conn,
            user_id=reviewer.user_id,
            organization_id=org,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    rate = scoped.economics
    assert rate is not None
    scoped.planning = SyntheticPlanningAuthority(
        factory_id=factory,
        source_prediction_id=UUID(prediction),
        scenario_id=scenario.scenario_id,
        baseline_kg=(Decimal("26"), Decimal("35"), Decimal("41"), Decimal("0")),
        measurement_authority="Central Review approved synthetic Bakery measurements",
        material_price=EffectivePriceSpec(
            price_id="approved-synthetic-material",
            factory_id=factory,
            accounting_scope="plan",
            material_or_scrap_code="material",
            price_kind=PriceBasisKind.MATERIAL_UNIT,
            unit_price=Decimal("3"),
            currency="CUR",
            denominator_unit="kg",
            effective_start=rate.price.effective_start,
            effective_end=rate.price.effective_end,
            source_identity="synthetic-approved-price-source",
            approval_ref="reference-approval",
            policy_version="1",
        ),
    )
    command = {
        "kind": "integrated_decision",
        "task_id": TASK_ID,
        "prediction_id": prediction,
        "scenario_id": str(scenario.scenario_id),
        "price_id": str(rate.database_price_id),
    }
    key = headers | {"Idempotency-Key": "wp03a-http-cei"}
    forged = client.post(base + "/jobs", headers=key, json=command | {"scenario_id": str(uuid4())})
    assert forged.status_code == 404, forged.text
    submitted = client.post(base + "/jobs", headers=key, json=command)
    assert submitted.status_code == 202, submitted.text
    replay = client.post(base + "/jobs", headers=key, json=command)
    assert replay.status_code == 202 and replay.json()["job_id"] == submitted.json()["job_id"]
    worker = ScopedScientificWorker(worker_db, custody, directory / "scratch")
    try:
        assert worker.execute_once()
    finally:
        worker.close()
    job = client.get(base + "/jobs/" + submitted.json()["job_id"]).json()
    assert job["state"] == "succeeded", job
    assert job["result_id"] is None
    links = {value["result_kind"]: value["result_id"] for value in job["results"]}
    assert set(links) == {
        "prediction_execution",
        "indicative_financial_outcome",
        "optimization_result",
        "integrated_decision_evidence",
    }
    decision = client.get(base + "/integrated-decisions/" + links["integrated_decision_evidence"])
    assert decision.status_code == 200, decision.text
    assert decision.json()["prediction_id"] == links["prediction_execution"]
    assert decision.json()["optimization_result_id"] == links["optimization_result"]
    assert decision.json()["approval_required"] is True
    optimizer = client.get(base + "/optimization-results/" + links["optimization_result"]).json()
    assert optimizer["solver_status"] == "optimal" and optimizer["approval_required"] is True
    finance = client.get(
        base + "/financial-results/" + links["indicative_financial_outcome"]
    ).json()
    assert finance["prediction_id"] == links["prediction_execution"]
    with scoped.api.read_transaction() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=actor_token)
        projection, digest, non_execution = conn.execute(
            text("""SELECT projection_sha256,evidence_sha256,non_execution_attestation
                    FROM integration.integrated_decision_evidence
                    WHERE organization_id=:org AND factory_id=:factory AND evidence_id=:id"""),
            {"org": org, "factory": factory, "id": UUID(links["integrated_decision_evidence"])},
        ).one()
    (payload,) = [
        raw
        for item in custody.store.root_dir.rglob("*.blob")
        if hashlib.sha256(raw := item.read_bytes()).hexdigest() == digest
    ]
    proof = json.loads(payload)
    assert non_execution and proof["non_execution_attestation"]
    assert proof["monitoring_result_sha256"] == projection
    assert len(proof["measurement_receipts"]) == 4
    assert proof["native_attestation_sha256"] == optimizer["attestation_digest"]
    review_path = base + "/integrated-decisions/" + decision.json()["result_id"] + "/review"
    review_request = {
        "decision": "approved",
        "evidence_sha256": digest,
        "rationale": "Independent human review of the local synthetic recommendation.",
    }
    denied = client.post(review_path, json=review_request, headers=key)
    assert denied.status_code == 403, denied.text
    reviewer_cookie = {"Cookie": f"{COOKIE_NAME}={reviewer_session.raw_token}"}
    csrf = client.get("/api/v1/auth/session", headers=reviewer_cookie).json()["csrf_token"]
    review_headers = (
        reviewer_cookie | headers | {"X-CSRF-Token": csrf, "Idempotency-Key": "wp03a-cei-human"}
    )
    approved = client.post(review_path, json=review_request, headers=review_headers)
    assert approved.status_code == 200, approved.text
    evidence.update(
        cei_request=command,
        cei_job=job,
        cei_result=decision.json(),
        cei_provenance=proof,
        cei_review_request=review_request,
        cei_human_review=approved.json(),
    )
