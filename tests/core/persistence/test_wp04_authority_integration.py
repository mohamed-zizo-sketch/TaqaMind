"""Publish genuine synthetic Food Waste and native Optimization through CEI and V2."""

import hashlib
import os
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from taqamind.analytics.contracts import ScientificQualification, ValueOrigin
from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import (
    EvaluationDecision,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.persistence import (
    AnalyticsRepository,
    IndustrialDataRepository,
    IntegrationRepository,
    MLRepository,
    OperationsRepository,
    OptimizationRepository,
    SessionContextBinder,
    TenancyRepository,
    scientific_manifest_entry,
)
from taqamind.core.workflow import _identity
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.domain import make_synthetic_target_confirmation
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from taqamind.integration import (
    ApprovedDisposition,
    CustomerDecisionRequest,
    CustomerDecisionWorkflow,
    Outcome,
    PredictionIssuance,
    WasteValuationRequest,
    WasteValuationWorkflow,
)
from taqamind.integration.matching import (
    ExpectedEvent,
    ForecastLink,
    MonitoringPopulation,
    MonitoringWindow,
    PhysicalEvent,
    VerifiedPredictionMatcher,
)
from taqamind.integration.measurements import (
    ActualMeasurement,
    ActualOutcomeAuthority,
    AdmissionStatus,
    EvidenceMode,
    MeasurementApproval,
    MonitoringTarget,
)
from taqamind.integration.monitoring import MonitoringSupportPolicy, PerformanceMonitor
from taqamind.integration.planning import PlanningEvidence, PlanningOrigin
from taqamind.optimization import NativeTerminationStatus, canonical_json_bytes, canonical_sha256
from tests.core.persistence._publication_v2 import (
    begin_with_entries,
    model_entry,
    optimization_entry,
    prediction_entries,
)
from tests.core.persistence.test_wp03_scientific_authority_integration import _admit_clean
from tests.core.persistence.test_wp03_scientific_authority_integration import (
    sci_live_env as sci_live_env,
)
from tests.core.persistence.test_wp03_scientific_engines_and_atomic_jobs import _create_tenant_actor
from tests.domains.food_beverage.conftest import FACTORY_A
from tests.domains.food_beverage.test_wp10_c3_food_waste import configuration, synthetic_csv
from tests.integration.cross_engine.test_cei_wp05_planning import (
    build_workflow,
    food_plan,
    price_book,
    request_for,
)

pytestmark = pytest.mark.skipif(
    os.getenv("TAQAMIND_RUN_FOUNDATION_TESTS") != "1",
    reason="Requires a marked disposable foundation PostgreSQL database.",
)
PROCESS = {"sector_code": "food_beverage", "process_code": "bakery"}
TASK = {**PROCESS, "task_id": "pre_production_waste_kg"}
WORKER = "wp04-synthetic-authority"


@contextmanager
def _authenticated(env, token):
    with env["api"].transaction() as conn:
        SessionContextBinder.bind_verified_session(conn, raw_session_token=token)
        yield conn


def _read_bytes(storage, factory_id, reference):
    with storage.open_verified(factory_id=factory_id, reference=reference) as stream:
        return stream.read()


def _register(
    conn, tenant, actor, purpose, artifact, sha, metadata, contract, *, dataset_id=None, parent=None
):
    upload = IndustrialDataRepository.record_upload(
        conn,
        **tenant,
        **PROCESS,
        artifact_id=artifact.artifact_id,
        uploaded_by_user_id=actor,
        sanitized_filename=f"{purpose}.csv",
    )
    if dataset_id is None:
        dataset_id = IndustrialDataRepository.create_dataset(
            conn,
            **tenant,
            **TASK,
            purpose=purpose,
            display_name=f"Synthetic bakery {purpose}",
        ).dataset_id
    return IndustrialDataRepository.register_dataset_revision(
        conn,
        **tenant,
        dataset_id=dataset_id,
        revision_number=2 if parent else 1,
        upload_id=upload.upload_id,
        artifact_id=artifact.artifact_id,
        row_count=metadata.row_count,
        canonical_content_sha256=sha,
        contract_sha256=calculate_contract_fingerprint(contract),
        schema_fingerprint_sha256=metadata.schema_fingerprint,
        feature_identities=list(contract.predictor_names),
        parent_revision_id=parent,
        is_synthetic_reference=True,
    )


def _claim(conn, submitted):
    claim = OperationsRepository.claim_next_durable_job(conn, worker_id=WORKER)
    assert claim is not None and claim.job_id == submitted.job_id
    return claim, dict(job_id=claim.job_id, fencing_token=claim.fencing_token, worker_id=WORKER)


def _monitor(actor, scope, authorize, resolvers, issue, task):
    contract = task.dataset_contract
    target = MonitoringTarget(
        scope=scope,
        task_version=task.version,
        contract_version=contract.version,
        contract_sha256=calculate_contract_fingerprint(contract),
        target_id=contract.target.target_id,
        target_version=contract.target.version,
        grain=contract.target.definition.granularity,
        boundary="WP04 synthetic bakery weighings",
        unit="kg",
        evidence_mode=EvidenceMode.SYNTHETIC_REFERENCE,
    )
    event_at = issue.issued_at + timedelta(hours=2)
    as_of = event_at + timedelta(minutes=2)
    actuals = ActualOutcomeAuthority(
        authorize=authorize,
        resolve_task=lambda _: task,
        clock=lambda: as_of,
        approve=lambda value: MeasurementApproval(
            measurement_sha256=value.content_sha256,
            evidence_mode=EvidenceMode.SYNTHETIC_REFERENCE,
            authority_ref="Independent synthetic measurement approval",
        ),
    )
    events = []
    for row, quantity in zip(issue.rows, (26, 35, 41, 0), strict=True):
        event = PhysicalEvent(
            event_id=uuid4(),
            event_at=event_at,
            cutoff_at=event_at - timedelta(hours=1),
            published_at=event_at,
            prospective=True,
            authority_ref="WP04 synthetic event register",
            forecasts=(
                ForecastLink(
                    prediction_id=issue.prediction_id,
                    row_position=row.row_position,
                    observation_id=row.observation_id,
                    record_id=row.record_id,
                ),
            ),
        )
        measurement = ActualMeasurement(
            target=target,
            event_id=event.event_id,
            measurement_id=uuid4(),
            revision_id=uuid4(),
            quantity=quantity,
            origin="measured",
            quality="valid",
            unit="kg",
            source_ref=f"Synthetic independent weight {row.row_position}",
            instrument_ref="Synthetic scale",
            observed_at=event_at,
            available_at=event_at + timedelta(minutes=1),
        )
        assert actuals.admit(actor, measurement).status == AdmissionStatus.ADMITTED
        events.append(event)
    support = MonitoringSupportPolicy(
        policy_ref="WP04 synthetic monitoring",
        minimum_samples=1,
        minimum_coverage="1",
        late_grace_seconds=600,
    )
    window = MonitoringWindow(
        target=target,
        model_version_id=issue.model.model_version_id,
        start=event_at - timedelta(minutes=1),
        end=event_at + timedelta(hours=1),
        as_of=as_of,
        owner_policy_ref=support.policy_ref,
        forecast_selection="unique_eligible_per_event_v1",
        measurement_selection="latest_visible_linear_revision_v1",
    )
    return window, PerformanceMonitor(
        authorize=authorize,
        actuals=actuals,
        resolve_support=lambda _: support,
        matcher=VerifiedPredictionMatcher(**resolvers),
        resolve_population=lambda request: MonitoringPopulation(
            window_sha256=request.sha256,
            population_ref="WP04 synthetic expected events",
            events=tuple(events),
            expected_events=tuple(
                ExpectedEvent(event_id=event.event_id, forecast_rows=1) for event in events
            ),
        ),
    )


def test_wp04_genuine_cei_v2_publication_and_separate_approval(
    sci_live_env, tmp_path, record_property
):
    _run_genuine_cei(sci_live_env, tmp_path, record_property)


def _run_genuine_cei(env, tmp_path, record_property, *, scoped_worker=None):
    org, factory, actor, reviewer, token, reviewer_token = _create_tenant_actor(env)
    tenant = dict(organization_id=org, factory_id=factory)

    def admit(content):
        return _admit_clean(env, tok=token, fac_id=factory, data=content)

    pipeline = FoodBeveragePipeline(FoodBeverageStorageConfig(root_dir=tmp_path / "s"))
    task = pipeline._domain.get_task(TASK["process_code"], TASK["task_id"])
    options = dict(factory_id=factory, process_id=TASK["process_code"])
    train_csv = synthetic_csv(tmp_path, options["process_id"], 0)
    future_csv = synthetic_csv(tmp_path, options["process_id"], 500, rows=4, training=False)
    for path in (train_csv, future_csv):
        path.write_bytes(path.read_bytes().replace(str(FACTORY_A).encode(), str(factory).encode()))
    prepared = pipeline.prepare_dataset(
        **options,
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        target_confirmation=make_synthetic_target_confirmation(),
        explicit_source_units={"planned_batch_quantity_kg": "kg", "waste_quantity_kg": "kg"},
    )
    contract, engineered = prepared.contract, prepared.engineered_artifact
    art, sha = admit(_read_bytes(pipeline.dataset_storage, factory, engineered.reference))
    assert sha == engineered.reference.content_sha256
    with _authenticated(env, token) as conn:
        assert [
            row.factory_id for row in TenancyRepository.list_factories(conn, organization_id=org)
        ] == [factory]
        rev = _register(conn, tenant, actor, "training", art, sha, engineered.metadata, contract)
        mapping = prepared.mapping.model_dump(mode="json")
        approval = IndustrialDataRepository.record_mapping_approval(
            conn,
            **tenant,
            revision_id=rev.revision_id,
            mapping_spec=mapping,
            unit_conversions=prepared.mapping.source_units,
            spec_sha256=canonical_sha256(mapping),
            approved_by_user_id=actor,
        )
        assert approval.approval_status == "approved"
        ready_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=factory,
            job_type="dataset_validation",
            idempotency_key="wp04-ready",
            payload={"mapping_approval_id": str(approval.approval_id)},
            dataset_revision_id=rev.revision_id,
        )
    readiness = pipeline._services.readiness_checker.assess(
        context=prepared.context,
        artifact=engineered,
        contract=contract,
    )
    readiness.require_split_eligibility()
    ready_art, ready_sha = admit(readiness.model_dump_json().encode())
    with env["worker"].transaction() as conn:
        claim, attempt = _claim(conn, ready_job)
        args = dict(
            revision_id=rev.revision_id,
            readiness_status=readiness.status.value,
            blocking_issue_count=readiness.result.report.summary.blocking_count,
            warning_count=readiness.result.report.summary.warning_count,
            evidence_artifact_id=ready_art.artifact_id,
        )
        profile = {"rows": engineered.metadata.row_count}
        begin_with_entries(
            conn,
            claim,
            WORKER,
            scientific_manifest_entry(
                "dataset_validation_readiness",
                args | {"profile_summary_jsonb": profile, "evidence_artifact_sha256": ready_sha},
            ),
        )
        IndustrialDataRepository.publish_validation_readiness(
            conn,
            **attempt,
            **args,
            profile_summary=profile,
            evidence_sha256=ready_sha,
        )
        OperationsRepository.commit_job_finalization(conn, **attempt)
    with _authenticated(env, token) as conn:
        persisted = IndustrialDataRepository.get_latest_readiness(
            conn, **tenant, revision_id=rev.revision_id
        )
        assert persisted.readiness_status == readiness.status.value
        assert persisted.evidence_artifact_id == ready_art.artifact_id

    config = configuration()
    trained = pipeline.train_prepared(
        prepared, training_config=config, auto_activate_if_accepted=False
    )
    assert (
        trained.evaluation.decision == EvaluationDecision.ACCEPTED and not trained.reused_existing
    )
    version, split = trained.registry_entry.version, trained.split_manifest
    model_art, model_sha = admit(_read_bytes(pipeline.model_storage, factory, version.artifact))
    assert model_sha == version.artifact.content_sha256
    split_art, _ = admit(split.model_dump_json().encode())
    preparation_sha = version.preparation_semantic_sha256
    assert preparation_sha is not None
    eval_art, _ = admit(trained.evaluation.model_dump_json().encode())
    mae = Decimal(str(trained.evaluation.selected_mae)).quantize(Decimal("0.000001"))
    with _authenticated(env, token) as conn:
        persisted_split = MLRepository.create_preprocessing_split(
            conn,
            **tenant,
            **TASK,
            dataset_revision_id=rev.revision_id,
            split_strategy="time",
            preparation_semantic_sha256=preparation_sha,
            split_manifest_artifact_id=split_art.artifact_id,
            train_row_count=split.train.row_count,
            val_row_count=split.validation.row_count,
            test_row_count=split.test.row_count,
        )
        run = MLRepository.create_training_run(
            conn,
            **tenant,
            **TASK,
            dataset_revision_id=rev.revision_id,
            split_id=persisted_split.split_id,
            requested_by_user_id=actor,
            candidate_config=config.model_dump(mode="json"),
        )
        train_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=factory,
            job_type="ml_train",
            idempotency_key="wp04-train",
            payload={"scientific_training_run_id": str(trained.training_run.training_run_id)},
            training_run_id=run.training_run_id,
        )
    with env["worker"].transaction() as conn:
        claim, attempt = _claim(conn, train_job)
        model = dict(
            training_run_id=run.training_run_id,
            model_artifact_id=model_art.artifact_id,
            contract_sha256=version.contract_sha256,
            implementation_sha256=version.implementation_sha256,
            preparation_semantic_sha256=preparation_sha,
            primary_metric_name="mae",
            primary_metric_value=mae,
        )
        metrics = {"mae": float(mae)}
        begin_with_entries(conn, claim, WORKER, model_entry(model, run, metrics))
        model_id, _ = MLRepository.publish_model_version(conn, **attempt, **model, metrics=metrics)
        OperationsRepository.commit_job_finalization(conn, **attempt)
    with _authenticated(env, reviewer_token) as conn:
        MLRepository.promote_model_version(
            conn,
            factory_id=factory,
            **TASK,
            action="promote",
            operation_id=uuid4(),
            expected_active_model_version_id=None,
            expected_generation=0,
            to_model_version_id=model_id,
            comparison_evidence_artifact_id=eval_art.artifact_id,
            active_mae=None,
            challenger_mae=None,
            reason="Approved WP04 synthetic model activation",
        )
        pointer = MLRepository.get_active_model_pointer(conn, **tenant, **TASK)
        assert (
            pointer.active_model_version_id == model_id and pointer.promoted_by_user_id == reviewer
        )
    active = pipeline.model_registry.transition(
        request=ModelTransitionRequest(
            scope=version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=version.model_version_id,
            requested_by=str(reviewer),
            reason="Corresponds to authorized synthetic database model activation",
        )
    )
    assert active.status == ModelStatus.ACTIVE
    batch = pipeline.predict(**options, csv_path=future_csv)
    assert batch.successful_count == len(batch.predictions) == 4
    assert batch.model.model_version_id == version.model_version_id
    issuance = PredictionIssuance.capture(
        IssuedPrediction(batch, "authorized_waste"),
        issuer_id="wp04-synthetic-ml",
        issued_at=batch.timing.finished_at + timedelta(microseconds=1),
        synthetic_reference=True,
    )
    _, issue = issuance.resolve()
    prediction_bytes = batch.model_dump_json(warnings="error").encode()
    if scoped_worker is None:
        prediction_art, prediction_sha = admit(prediction_bytes)
        assert prediction_sha == issue.payload_sha256
    input_art, input_sha = admit(
        _read_bytes(pipeline.dataset_storage, factory, batch.input_artifact.reference)
    )

    source = pipeline.dataset_registry.get(
        factory_id=factory, dataset_revision_id=issue.request_revision_id
    )
    ingested = pipeline.dataset_registry.get(
        factory_id=factory,
        dataset_revision_id=_identity(batch.context, "ingested"),
    )
    assert ingested.metadata.source_file_sha256 == source.reference.content_sha256
    assert batch.input_artifact.metadata.root_revision_id == issue.request_revision_id
    raw_art, raw_sha = admit(_read_bytes(pipeline.dataset_storage, factory, source.reference))
    assert raw_sha == source.reference.content_sha256

    def authorize(principal, _):
        return principal == actor

    resolvers = dict(
        resolve_issuance=lambda scope, key: (
            issuance if (scope, key) == (version.scope, batch.prediction_id) else None
        ),
        resolve_task=lambda scope: task if scope == version.scope else None,
        models=pipeline.model_registry,
        observations=pipeline.lineage_registry,
    )
    window, monitor = _monitor(actor, version.scope, authorize, resolvers, issue, task)
    valuation_at = datetime(2026, 1, 1, tzinfo=UTC)
    price = EffectivePriceSpec(
        price_id="wp04-synthetic-disposal",
        factory_id=factory,
        accounting_scope="estimate",
        material_or_scrap_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        unit_price=Decimal("2"),
        currency="CUR",
        denominator_unit="kg",
        effective_start=valuation_at,
        effective_end=datetime(2027, 1, 1, tzinfo=UTC),
        source_identity="WP04 synthetic price",
        approval_ref="Approved synthetic price",
        policy_version="1.0",
    )
    disposal = ApprovedDisposition(policy_ref="WP04 synthetic disposal", eligible_fraction="0.4")
    valuation = WasteValuationWorkflow(
        **resolvers,
        authorize=authorize,
        prices_for=lambda _: EffectivePriceBook([price]),
        resolve_disposition=lambda _: disposal,
    )
    decision_workflow = CustomerDecisionWorkflow(
        authorize=authorize,
        valuation=valuation,
        monitoring=monitor,
    )
    plan = food_plan(version.scope)
    policy_data = plan.operation.solver.model_dump(mode="json")
    problem_art, problem_sha = admit(plan.operation.instance.model_dump_json().encode())
    plan = replace(
        plan,
        contract_version=contract.version,
        evidence=(
            PlanningEvidence(
                origin=PlanningOrigin.OWNER_AUTHORIZED_POLICY,
                reference="WP04 synthetic solver policy",
                sha256=canonical_sha256(policy_data),
            ),
            PlanningEvidence(
                origin=PlanningOrigin.HYPOTHETICAL_PLANNING,
                reference="WP04 synthetic supply and demand",
                sha256=problem_sha,
            ),
        ),
    )
    request = request_for(
        plan,
        customer_decision=CustomerDecisionRequest(
            valuation=WasteValuationRequest(
                request_id=uuid4(),
                scope=version.scope,
                prediction_id=batch.prediction_id,
                contract_version=contract.version,
                accounting_scope=price.accounting_scope,
                material_code=price.material_or_scrap_code,
                price_kind=price.price_kind,
                as_of=valuation_at,
                disposition_policy_ref=disposal.policy_ref,
            ),
            monitoring_window=window,
        ),
    )
    request_art, request_sha = admit(request.model_dump_json().encode())
    with _authenticated(env, token) as conn:
        # PostgreSQL allocates IDs, while the decision artifact cross-links ML identities.
        raw_rev = _register(
            conn, tenant, actor, "prediction", raw_art, raw_sha, ingested.metadata, contract
        )
        pred_rev = _register(
            conn,
            tenant,
            actor,
            "prediction",
            input_art,
            input_sha,
            batch.input_artifact.metadata,
            contract,
            dataset_id=raw_rev.dataset_id,
            parent=raw_rev.revision_id,
        )
        price_id = AnalyticsRepository.approve_material_price(
            conn,
            factory_id=factory,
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
        solver = OptimizationRepository.create_solver_policy(
            conn,
            organization_id=org,
            solver_engine="highs",
            policy_version="1.0.0",
            max_time_seconds=int(plan.operation.solver.requested_time_limit_s),
            mip_gap_tolerance=Decimal(str(plan.operation.solver.requested_mip_rel_gap)),
            deterministic_seed=plan.operation.solver.requested_seed,
            policy_config=policy_data,
            policy_sha256=canonical_sha256(policy_data),
        )
        opt_request = OptimizationRepository.create_optimization_request(
            conn,
            **tenant,
            **TASK,
            operation_type="allocation",
            requested_by_user_id=actor,
            idempotency_key="wp04-or",
            request_payload_sha256=request_sha,
            canonical_request_artifact_id=request_art.artifact_id,
        )
        scenario = OptimizationRepository.create_optimization_scenario(
            conn,
            **tenant,
            opt_request_id=opt_request.opt_request_id,
            solver_policy_id=solver.solver_policy_id,
            scenario_name="WP04 synthetic bakery allocation",
            problem_digest_sha256=plan.operation.instance.instance_digest,
            canonical_problem_artifact_id=problem_art.artifact_id,
            constraints_summary=plan.operation.instance.constraint_config.model_dump(mode="json"),
        )
        reservation = IntegrationRepository.reserve_idempotency(
            conn,
            **tenant,
            workflow_kind="customer_decision",
            scope_fingerprint_sha256=canonical_sha256(version.scope.model_dump(mode="json")),
            idempotency_key="wp04-cei",
            request_sha256=request_sha,
            lease_expires_at=datetime.now(UTC) + timedelta(minutes=15),
        )
        assert reservation.reservation_state == "reserved"
        workflow = IntegrationRepository.create_integrated_workflow(
            conn,
            **tenant,
            **PROCESS,
            workflow_kind="customer_decision",
            request_id=request.request_id,
            requested_by_user_id=actor,
        )
        cei_job = OperationsRepository.submit_durable_job(
            conn,
            factory_id=factory,
            job_type="integrated_cei",
            idempotency_key="wp04-cei",
            payload=(
                {"workflow_id": str(workflow.workflow_id), "request_sha256": request_sha}
                if scoped_worker is None
                else scoped_worker.payload(
                    {"workflow_id": str(workflow.workflow_id), "request_sha256": request_sha}
                )
            ),
            workflow_id=workflow.workflow_id,
            model_version_id=model_id,
            dataset_revision_id=raw_rev.revision_id,
            engineered_revision_id=pred_rev.revision_id,
            opt_request_id=opt_request.opt_request_id,
            scenario_id=scenario.scenario_id,
            price_id=price_id,
        )
    if scoped_worker is not None:
        scoped_worker.claim(env, cei_job)
        inputs, verified = scoped_worker.inputs(env)
        assert inputs.binding.workflow_id == workflow.workflow_id
        assert inputs.binding.model_version_id == model_id
        assert inputs.dataset.revision_id == raw_rev.revision_id
        assert inputs.engineered.revision_id == pred_rev.revision_id
        assert inputs.price["price_id"] == str(price_id)
        assert Decimal(inputs.price["unit_price"]) == price.unit_price
        assert inputs.scenario.scenario_id == scenario.scenario_id
        assert inputs.solver_policy["solver_policy_id"] == str(solver.solver_policy_id)
        assert verified["optimization_request"] == request.model_dump_json().encode()
        assert (
            verified["optimization_scenario"] == plan.operation.instance.model_dump_json().encode()
        )
        assert verified["raw_dataset"] == _read_bytes(
            pipeline.dataset_storage, factory, source.reference
        )
        assert verified["engineered_dataset"] == _read_bytes(
            pipeline.dataset_storage, factory, batch.input_artifact.reference
        )
        assert hashlib.sha256(verified["model"]).hexdigest() == model_sha
        request = type(request).model_validate_json(verified["optimization_request"])
        prediction_art, prediction_sha = scoped_worker.admit(
            env, "prediction_execution", prediction_bytes
        )
        assert prediction_sha == issue.payload_sha256

    def admit_result(kind, content):
        if scoped_worker is None:
            return admit(content)
        return scoped_worker.admit(env, kind, content)

    planning, _ = build_workflow(
        plan,
        prices=lambda _: price_book(factory=factory),
        customer_decision=decision_workflow,
        authorization=lambda principal, scope: principal == actor and scope == version.scope,
    )
    assert planning.execute(reviewer, request).stage.status == Outcome.REJECTED
    result = planning.execute(actor, request)
    assert result.stage.status == Outcome.COMPLETED and result.human_approval_required
    assert planning.execute(actor, request).replayed
    candidate, decision = result.candidate, result.customer
    assert decision.status == Outcome.COMPLETED and decision.evidence_sha256, (
        decision.valuation.prediction,
        decision.valuation.valuation,
        decision.monitoring_stage,
    )
    assert decision.monitoring.coverage.population_complete
    assert decision.monitoring.coverage.matched_usable_actuals == len(batch.predictions)
    assert len(decision.monitoring.matched_actuals) == len(batch.predictions)
    assert decision.valuation.dependencies.issuance == issue
    assert decision.valuation.forecast.value_origin == ValueOrigin.PREDICTED
    assert decision.valuation.forecast.qualification == ScientificQualification.UNCONFIRMED
    assert decision.approved_accounting_cost is decision.realized_savings is None
    value = decision.valuation.indicative_estimate.amount
    assert value.amount > 0
    attestation = candidate.operation_attestation
    assert (
        attestation.effective_policy_consistent and not candidate.is_approved_operational_decision
    )
    assert candidate.instance_digest == scenario.problem_digest_sha256
    assert candidate.native_termination_statuses == (NativeTerminationStatus.NATIVE_OPTIMAL,)
    attest_art, attest_sha = admit_result(
        "optimization_result", attestation.model_dump_json().encode()
    )
    finance_art, finance_sha = admit_result(
        "indicative_financial_outcome",
        canonical_json_bytes(
            {
                "synthetic_reference": True,
                "realized_savings": False,
                "issuance_receipt_sha256": issue.receipt_sha256,
                "dependency_sha256": decision.valuation.dependencies.sha256,
                "price_sha256": decision.valuation.dependencies.price_content_sha256,
                "amount": value.amount,
                "currency": value.currency,
            }
        ),
    )
    decision_art, decision_sha = admit_result(
        "integrated_decision_evidence",
        canonical_json_bytes(
            {
                "synthetic_reference": True,
                "non_execution_attestation": True,
                "decision_evidence_sha256": decision.evidence_sha256,
                "valuation_dependency_sha256": decision.valuation.dependencies.sha256,
                "planning_dependency_sha256": result.dependency_sha256,
                "monitoring_result_sha256": decision.monitoring.result_sha256,
                "measurement_receipts": [
                    item.receipt_sha256 for item in decision.monitoring.matched_actuals
                ],
                "economics_sha256": finance_sha,
                "issuance_receipt_sha256": issue.receipt_sha256,
                "scientific_model_id": str(issue.model.model_version_id),
                "database_model_id": str(model_id),
                "scientific_request_revision_id": str(issue.request_revision_id),
                "scientific_engineered_revision_id": str(issue.engineered_revision_id),
                "database_engineered_revision_id": str(pred_rev.revision_id),
                "database_request_revision_id": str(raw_rev.revision_id),
                "native_attestation_sha256": attestation.attestation_digest,
            }
        ),
    )
    pred = dict(
        model_version_id=model_id,
        request_revision_id=raw_rev.revision_id,
        engineered_revision_id=pred_rev.revision_id,
        receipt_sha256=issue.receipt_sha256,
        payload_sha256=issue.payload_sha256,
        canonical_payload_artifact_id=prediction_art.artifact_id,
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
    optimization = dict(
        opt_request_id=opt_request.opt_request_id,
        scenario_id=scenario.scenario_id,
        solver_status="optimal",
        objective_value=candidate.payload["recomputed_objective"],
        effective_policy_consistent=attestation.effective_policy_consistent,
        operation_digest_sha256=attestation.operation_digest,
        attestation_digest_sha256=attestation.attestation_digest,
        canonical_attestation_artifact_id=attest_art.artifact_id,
    )
    result_ids = {
        kind: UUID(
            hex=hashlib.md5(
                f"taqamind.pub.v1:{org}:{cei_job.job_id}:{kind}".encode(),
                usedforsecurity=False,
            ).hexdigest()
        )
        for kind in (
            "prediction_execution",
            "indicative_financial_outcome",
            "optimization_result",
            "integrated_decision_evidence",
        )
    }
    finance = dict(
        prediction_id=result_ids["prediction_execution"],
        platform_module="waste",
        accounting_scope=price.accounting_scope,
        price_id=price_id,
        tariff_id=None,
        currency_code=value.currency,
        indicative_amount=value.amount,
        is_synthetic_reference=True,
        canonical_evidence_artifact_id=finance_art.artifact_id,
        evidence_sha256=finance_sha,
        as_of=valuation_at,
    )
    evidence_values = dict(
        workflow_id=workflow.workflow_id,
        dependency_binding_sha256=result.dependency_sha256,
        projection_sha256=decision.monitoring.result_sha256,
        economics_sha256=finance_sha,
        evidence_sha256=decision_sha,
        issuance_receipt_sha256=issue.receipt_sha256,
        canonical_evidence_artifact_id=decision_art.artifact_id,
    )
    with env["worker"].transaction() as conn:
        entries = [
            *prediction_entries(pred, rows),
            scientific_manifest_entry(
                "indicative_financial_outcome", finance | {"is_realized_savings": False}
            ),
            optimization_entry(optimization, opt_request, scenario, solver, attest_sha),
            scientific_manifest_entry(
                "integrated_decision_evidence",
                evidence_values
                | dict(
                    non_execution_attestation=True,
                    prediction_id=result_ids["prediction_execution"],
                    indicative_outcome_id=result_ids["indicative_financial_outcome"],
                    opt_result_id=result_ids["optimization_result"],
                ),
            ),
        ]
        if scoped_worker is None:
            claim, attempt = _claim(conn, cei_job)
            publication = begin_with_entries(conn, claim, WORKER, *entries)
        else:
            attempt = scoped_worker.attempt
            publication = scoped_worker.begin(conn, entries)
        assert (
            MLRepository.publish_prediction_execution(
                conn,
                **attempt,
                **pred,
                rows=rows,
            )
            == result_ids["prediction_execution"]
        )
        assert (
            AnalyticsRepository.publish_indicative_financial_outcome(
                conn,
                **attempt,
                **finance,
            )
            == result_ids["indicative_financial_outcome"]
        )
        assert (
            OptimizationRepository.publish_optimization_result(
                conn,
                **attempt,
                **optimization,
            )
            == result_ids["optimization_result"]
        )
        assert (
            IntegrationRepository.publish_integrated_decision_evidence(
                conn,
                **attempt,
                **evidence_values,
            )
            == result_ids["integrated_decision_evidence"]
        )
        receipt = OperationsRepository.commit_job_finalization(conn, **attempt)
        assert receipt.job_status == "succeeded"
    with env["worker"].read_transaction() as conn:
        if scoped_worker is None:
            reconciled = OperationsRepository.reconcile_scientific_publication_v2(
                conn,
                **tenant,
                **attempt,
                canonical_request_sha256=cei_job.canonical_request_sha256,
                manifest_sha256=publication.manifest_sha256,
            )
        else:
            reconciled = scoped_worker.reconcile(conn, publication.manifest_sha256)
        assert reconciled.finalization_state == "replay_committed"
        assert reconciled.published_set_sha256 == receipt.published_set_sha256
    with _authenticated(env, token) as conn:
        if scoped_worker is not None:
            assert scoped_worker.committed(conn, **tenant) == result_ids
        (stored,) = MLRepository.list_prediction_executions(conn, **tenant)
        assert stored.prediction_id == result_ids["prediction_execution"]
        assert stored.receipt_sha256 == issue.receipt_sha256 and stored.is_synthetic_reference
        children = MLRepository.list_prediction_rows(
            conn, organization_id=org, prediction_id=stored.prediction_id
        )
        assert stored.row_count == len(children) == len(issue.rows)
        assert [
            (row.row_position, row.observation_id, row.prediction_status, row.predicted_value)
            for row in children
        ] == [
            (
                row["row_position"],
                row["observation_id"],
                row["prediction_status"],
                Decimal(row["predicted_value"]),
            )
            for row in rows
        ]
        (ledger,) = AnalyticsRepository.list_indicative_outcomes(conn, **tenant)
        assert ledger.indicative_amount == value.amount and ledger.is_synthetic_reference
        assert not ledger.is_realized_savings
        (solved,) = OptimizationRepository.list_optimization_results(conn, **tenant)
        assert solved.operation_digest_sha256 == attestation.operation_digest
        assert solved.attestation_digest_sha256 == attestation.attestation_digest
        assert not solved.is_approved_operational_decision
        assert (
            OptimizationRepository.list_human_operational_approvals(
                conn,
                **tenant,
                opt_result_id=solved.opt_result_id,
            )
            == []
        )
        complete = IntegrationRepository.get_integrated_workflow(
            conn,
            **tenant,
            workflow_id=workflow.workflow_id,
        )
        assert (
            complete.status,
            complete.prediction_id,
            complete.indicative_outcome_id,
            complete.opt_result_id,
        ) == ("completed", stored.prediction_id, ledger.outcome_id, solved.opt_result_id)
        evidence = IntegrationRepository.get_integrated_decision_evidence(
            conn,
            **tenant,
            workflow_id=workflow.workflow_id,
        )
        assert all(getattr(evidence, key) == expected for key, expected in evidence_values.items())
        assert evidence.non_execution_attestation

    with _authenticated(env, reviewer_token) as conn:
        rationale = "Reviewer approved the candidate evidence within the synthetic exercise."
        signature = canonical_sha256(
            {
                "reviewer": str(reviewer),
                "attestation_sha256": attestation.attestation_digest,
                "rationale": rationale,
                "synthetic_reference": True,
            }
        )
        approval_id = OptimizationRepository.record_human_operational_approval(
            conn,
            factory_id=factory,
            opt_result_id=solved.opt_result_id,
            decision_status="approved",
            approval_rationale=rationale,
            approval_signature_sha256=signature,
        )
    with _authenticated(env, token) as conn:
        (approval,) = OptimizationRepository.list_human_operational_approvals(
            conn,
            **tenant,
            opt_result_id=solved.opt_result_id,
        )
        assert approval.human_approval_id == approval_id
        assert approval.approved_by_user_id == reviewer != actor
        assert approval.approval_signature_sha256 == signature
        (solved,) = OptimizationRepository.list_optimization_results(conn, **tenant)
        assert not solved.is_approved_operational_decision
    for key, data in {
        "synthetic_reference": True,
        "model_artifact_sha256": model_sha,
        "issued_prediction_rows": len(issue.rows),
        "issuance_receipt_sha256": issue.receipt_sha256,
        "planning_dependency_sha256": result.dependency_sha256,
        "monitoring_result_sha256": decision.monitoring.result_sha256,
        "matched_synthetic_actuals": decision.monitoring.coverage.matched_usable_actuals,
        "indicative_value": f"{value.amount} {value.currency}",
        "native_attestation_sha256": attestation.attestation_digest,
        "database_decision_sha256": decision_sha,
        "v2_manifest_sha256": publication.manifest_sha256,
        "v2_published_set_sha256": receipt.published_set_sha256,
        "human_approval_id": approval_id,
    }.items():
        record_property(key, str(data))
