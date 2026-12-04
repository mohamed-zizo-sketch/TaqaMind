"""The first composition runs against genuine Shared ML and BA authorities."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, localcontext
from threading import Event, Thread
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics.contracts import (
    FinancialAuthorityStatus,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
)
from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.analytics.scenario import CostScenarioBaseline, ScenarioAssumptionInput
from taqamind.core.interfaces import ModelScope, ModelStatus
from taqamind.core.interfaces.dataset_registry import RegistryNotFoundError
from taqamind.core.interfaces.prediction import PredictionStatus
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from taqamind.integration import (
    ApprovedDisposition,
    CustomerDecisionRequest,
    CustomerDecisionWorkflow,
    Outcome,
    PredictionIssuance,
    ScopedEconomics,
    WasteValuationRequest,
    WasteValuationWorkflow,
)
from taqamind.integration.matching import (
    ExpectedEvent,
    ForecastLink,
    MatchStatus,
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
    MeasurementQuality,
    MonitoringTarget,
)
from taqamind.integration.monitoring import MonitoringSupportPolicy, PerformanceMonitor
from tests.domains.food_beverage.conftest import make_synthetic_target_confirmation
from tests.domains.food_beverage.test_wp10_c3_food_waste import configuration, synthetic_csv
from tests.integration.test_wp10_c4_energy import FACTORY

START = datetime(2026, 1, 1, tzinfo=UTC)
END = datetime(2027, 1, 1, tzinfo=UTC)
PRINCIPAL = "authorized-synthetic-engineer"


def capture(batch):
    return PredictionIssuance.capture(
        IssuedPrediction(batch, "authorized_waste"),
        issuer_id="synthetic-food-ml",
        issued_at=batch.timing.finished_at + timedelta(microseconds=1),
        synthetic_reference=True,
    )


@pytest.fixture(scope="module")
def producer(tmp_path_factory):
    root = tmp_path_factory.mktemp("cei-genuine-waste")
    pipeline = FoodBeveragePipeline(
        storage_config=FoodBeverageStorageConfig(root_dir=root / "scoped-stores")
    )
    options = dict(
        factory_id=FACTORY,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
    )
    pipeline.train_model(
        **options, csv_path=synthetic_csv(root, "bakery", 0), training_config=configuration()
    )
    batch = pipeline.predict(
        **options, csv_path=synthetic_csv(root, "bakery", 500, rows=4, training=False)
    )
    scope = ModelScope.from_identity(batch.model)
    return SimpleNamespace(
        pipeline=pipeline,
        batch=batch,
        scope=scope,
        issuance=capture(batch),
        task=pipeline._domain.get_task(scope.process, scope.task_id),
        model_registry=pipeline.model_registry,
        observations=pipeline._services.lineage_registry,
    )


@pytest.fixture
def host(producer):
    price = EffectivePriceSpec(
        price_id="approved-synthetic-disposal",
        factory_id=FACTORY,
        accounting_scope="estimate",
        material_or_scrap_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        unit_price=Decimal("2"),
        currency="CUR",
        denominator_unit="kg",
        effective_start=START,
        effective_end=END,
        source_identity="synthetic-price",
        approval_ref="synthetic-reference-approval",
        policy_version="1.0",
    )
    request = WasteValuationRequest(
        request_id=uuid4(),
        scope=producer.scope,
        prediction_id=producer.batch.prediction_id,
        contract_version=producer.batch.model.contract_version,
        accounting_scope="estimate",
        material_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        as_of=START,
        disposition_policy_ref="authorized-synthetic-share",
    )
    state = SimpleNamespace(
        allowed=True,
        request=request,
        book=EffectivePriceBook([price]),
        price=price,
        disposition=ApprovedDisposition(
            policy_ref="authorized-synthetic-share", eligible_fraction="0.4"
        ),
        issuance=producer.issuance,
        queries=[],
    )

    def authorize(principal, candidate):
        state.queries.append(("authorization", candidate.scope))
        return state.allowed and principal == PRINCIPAL and candidate.scope.factory_id == FACTORY

    def resolve(scope, key):
        state.queries.append(("issuance", scope, key))
        return state.issuance if key == producer.batch.prediction_id else None

    def prices(candidate):
        state.queries.append(("price", candidate.as_of))
        return state.book

    def disposition(candidate):
        state.queries.append(("disposition", candidate.disposition_policy_ref))
        return state.disposition

    state.dependencies = dict(
        authorize=authorize,
        resolve_issuance=resolve,
        resolve_task=lambda _: producer.task,
        models=producer.model_registry,
        observations=producer.observations,
        prices_for=prices,
        resolve_disposition=disposition,
    )
    state.workflow = WasteValuationWorkflow(**state.dependencies)
    return state


def test_genuine_issued_waste_composition_and_lineage(host, producer, record_property):
    result = host.workflow.execute(PRINCIPAL, host.request)
    assert result.status == result.prediction.status == result.valuation.status == Outcome.COMPLETED
    assert result.prediction.engine_status == producer.batch.status.value
    assert result.forecast.value_origin == ValueOrigin.PREDICTED
    assert result.forecast.qualification == ScientificQualification.UNCONFIRMED
    assert result.indicative_estimate.availability == ResultAvailability.AVAILABLE
    quantity = sum(Decimal(str(r.predicted_value)) for r in producer.batch.predictions)
    assert result.indicative_estimate.amount.amount == (quantity * Decimal("0.8")).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    assert result.indicative_estimate.amount.currency == "CUR"
    assert result.indicative_estimate.disposition_policy_ref == host.disposition.policy_ref
    binding = result.dependencies
    assert binding.effective_price_id == host.price.price_id
    assert binding.price_policy_version == host.price.policy_version
    assert binding.price_content_sha256
    issuance = binding.issuance
    assert issuance.synthetic_reference is True
    assert issuance.issued_at > producer.batch.timing.finished_at
    assert issuance.model.model_version_id == producer.batch.model.model_version_id
    assert issuance.prediction_id == producer.batch.prediction_id
    assert issuance.prediction_execution_id == producer.batch.context.execution_id
    assert issuance.cutoff == "pre_production"
    assert issuance.contract_sha256 == result.forecast.contract_sha256
    assert issuance.request_revision_id == producer.batch.context.dataset_revision_id
    assert issuance.engineered_revision_id == producer.batch.input_artifact.metadata.revision_id
    assert issuance.request_revision_id != issuance.engineered_revision_id
    assert [(r.row_position, r.observation_id) for r in issuance.rows] == [
        (r.row_position, r.observation_id) for r in producer.batch.predictions
    ]
    record_property("synthetic_reference", str(issuance.synthetic_reference))
    record_property("issued_prediction_id", str(issuance.prediction_id))
    record_property("issued_at", issuance.issued_at.isoformat())
    record_property("model_version_id", str(issuance.model.model_version_id))
    record_property("request_dataset_revision", str(issuance.request_revision_id))
    record_property("engineered_observation_revision", str(issuance.engineered_revision_id))
    record_property("issued_row_support", str(len(issuance.rows)))
    record_property("forecast_unit", result.forecast.unit)
    record_property("indicative_cost", str(result.indicative_estimate.amount.amount))
    record_property("currency", result.indicative_estimate.amount.currency)
    record_property("binding_sha256", binding.sha256)


def test_independent_valuation_is_decimal_context_independent(host):
    expected = host.workflow.execute(PRINCIPAL, host.request)
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.rounding = ROUND_DOWN
        fresh = WasteValuationWorkflow(**host.dependencies).execute(PRINCIPAL, host.request)
    assert not fresh.replayed and fresh == expected


def test_explicitly_synthetic_execution_cannot_claim_operational_origin(producer):
    instant = producer.batch.timing.finished_at + timedelta(microseconds=1)
    issue = IssuedPrediction(producer.batch, "synthetic_engineering")
    with pytest.raises(ValueError, match="SYNTHETIC_EXECUTION_REQUIRES_SYNTHETIC_ORIGIN"):
        PredictionIssuance.capture(
            issue, issuer_id="synthetic-reference", issued_at=instant, synthetic_reference=False
        )
    accepted = PredictionIssuance.capture(
        issue, issuer_id="synthetic-reference", issued_at=instant, synthetic_reference=True
    )
    with pytest.raises(ValueError, match="SYNTHETIC_EXECUTION_REQUIRES_SYNTHETIC_ORIGIN"):
        replace(accepted, synthetic_reference=False).resolve()
    assert producer.issuance.execution_scope == "authorized_waste"
    assert producer.issuance.resolve()[1].synthetic_reference
    evidence = accepted.resolve()[1]
    assert evidence.producer_finished_at == producer.batch.timing.finished_at
    assert evidence.producer_finished_at < evidence.issued_at
    assert evidence.cutoff == "pre_production"


def test_incompatible_price_unit_preserves_physical_support(host):
    host.book = EffectivePriceBook([host.price.model_copy(update={"denominator_unit": "kWh"})])
    result = host.workflow.execute(PRINCIPAL, host.request)
    assert result.status == Outcome.PARTIAL
    assert result.valuation.status == Outcome.UNSUPPORTED
    assert result.valuation.engine_status == "IncompatibleUnitError"
    assert result.forecast is not None and result.indicative_estimate is None


@pytest.mark.parametrize(
    "invalid",
    ["untrusted_object", "tampered_snapshot", "wrong_prediction", "missing", "wrong_scope"],
)
def test_untrusted_or_foreign_result_is_indistinguishable_from_missing(host, producer, invalid):
    request = host.request
    if invalid == "untrusted_object":
        host.issuance = IssuedPrediction(producer.batch, "authorized_waste")
    elif invalid == "tampered_snapshot":
        host.issuance = replace(producer.issuance, receipt_sha256="0" * 64)
    elif invalid == "wrong_prediction":
        request = request.model_copy(update={"prediction_id": uuid4()})
        host.dependencies["resolve_issuance"] = lambda *_: producer.issuance
    elif invalid == "missing":
        host.issuance = None
    else:
        request = request.model_copy(
            update={"scope": producer.scope.model_copy(update={"factory_id": uuid4()})}
        )
        host.dependencies["authorize"] = lambda *_: True
    actual = WasteValuationWorkflow(**host.dependencies).execute(PRINCIPAL, request)
    assert actual.status == Outcome.REJECTED
    assert actual.prediction.reason == "PREDICTION_NOT_AVAILABLE"
    assert actual.forecast is actual.indicative_estimate is actual.dependencies is None


@pytest.mark.parametrize(
    "field,value",
    [("process", "dairy"), ("task_id", "unknown_task"), ("contract_version", "2.0.0")],
)
def test_rejects_incorrect_process_task_or_contract_version(host, field, value):
    if field == "contract_version":
        request = host.request.model_copy(update={field: value})
    else:
        request = host.request.model_copy(
            update={
                "scope": host.request.scope.model_copy(update={field: value}),
            }
        )
    result = host.workflow.execute(PRINCIPAL, request)
    assert (
        result.status == Outcome.REJECTED and result.prediction.reason == "PREDICTION_NOT_AVAILABLE"
    )
    assert all(q[0] != "price" for q in host.queries)


def test_unauthorized_factory_stops_before_any_trusted_lookup(host):
    bad_scope = host.request.scope.model_copy(update={"factory_id": uuid4()})
    result = host.workflow.execute(PRINCIPAL, host.request.model_copy(update={"scope": bad_scope}))
    assert result.prediction.reason == "PREDICTION_NOT_AVAILABLE"
    assert [q[0] for q in host.queries] == ["authorization"]


@pytest.mark.parametrize("evidence", ["models", "observations"])
def test_missing_scoped_required_registry_evidence_is_unavailable(host, evidence):
    def not_found(**_):
        raise RegistryNotFoundError("Synthetic missing evidence with private storage detail")

    absent = SimpleNamespace(get=not_found, get_prediction_observations=not_found)
    host.dependencies[evidence] = absent
    result = WasteValuationWorkflow(**host.dependencies).execute(PRINCIPAL, host.request)
    assert result.status == Outcome.UNAVAILABLE and result.forecast is None
    assert result.prediction.reason == "PREDICTION_REGISTRY_EVIDENCE_MISSING"
    assert result.valuation.status == Outcome.NOT_RUN
    assert "private storage detail" not in repr(result)


def test_observations_are_resolved_only_at_engineered_revision(host, producer):
    lookups = []

    def lookup(**kwargs):
        lookups.append(kwargs["dataset_revision_id"])
        return producer.observations.get_prediction_observations(**kwargs)

    host.dependencies["observations"] = SimpleNamespace(get_prediction_observations=lookup)
    result = WasteValuationWorkflow(**host.dependencies).execute(PRINCIPAL, host.request)
    assert result.status == Outcome.COMPLETED
    assert lookups and set(lookups) == {producer.batch.input_artifact.metadata.revision_id}
    assert producer.batch.context.dataset_revision_id not in lookups


@pytest.mark.parametrize("cause", ["price", "disposition", "unsupported_price_type"])
def test_authorized_physical_result_survives_missing_or_unsupported_finance(host, cause):
    request = host.request
    if cause == "price":
        host.book = EffectivePriceBook([])
        reason, valuation_status = "MISSING_EFFECTIVE_PRICE", Outcome.UNAVAILABLE
    elif cause == "disposition":
        host.disposition = None
        reason, valuation_status = "MISSING_APPROVED_DISPOSITION_BASIS", Outcome.UNAVAILABLE
    else:
        request = request.model_copy(update={"price_kind": PriceBasisKind.REWORK_RATE})
        reason, valuation_status = "UNSUPPORTED_PREDICTED_WASTE_VALUATION", Outcome.UNSUPPORTED
    result = host.workflow.execute(PRINCIPAL, request)
    assert result.status == Outcome.PARTIAL and result.prediction.status == Outcome.COMPLETED
    assert result.forecast is not None and result.valuation.status == valuation_status
    assert result.valuation.reason == reason
    assert result.indicative_estimate is None or result.indicative_estimate.amount is None


@pytest.mark.parametrize("all_rejected", [False, True])
def test_partial_support_retains_authoritative_row_ids_and_rejection(host, producer, all_rejected):
    rows = list(producer.batch.predictions)
    for i in range(len(rows) if all_rejected else 1):
        rows[i] = rows[i].model_copy(
            update={
                "status": PredictionStatus.REJECTED,
                "predicted_value": None,
                "derived_rate": None,
                "rejection_reason": "CONTROLLED_PRODUCER_REJECTION",
            }
        )
    host.issuance = capture(
        producer.batch.model_copy(update={"predictions": tuple(reversed(rows))})
    )
    result = host.workflow.execute(PRINCIPAL, host.request)
    assert result.status == (Outcome.REJECTED if all_rejected else Outcome.PARTIAL)
    assert [r.row_position for r in result.dependencies.issuance.rows] == [
        r.row_position for r in reversed(rows)
    ]
    assert result.forecast.rows[-1].rejection_reason == "CONTROLLED_PRODUCER_REJECTION"
    if all_rejected:
        assert result.valuation.status == Outcome.NOT_RUN
    else:
        assert result.valuation.status == Outcome.PARTIAL
        assert result.indicative_estimate.amount is not None


def test_registered_historical_model_attribution_does_not_consult_current_active(host, producer):
    requested = []

    def get(**kwargs):
        requested.append(kwargs["model_version_id"])
        entry = producer.model_registry.get(**kwargs)
        return entry.model_copy(update={"status": ModelStatus.ARCHIVED})

    def forbidden(**_):
        raise AssertionError("Consumer cannot query or change active selection")

    host.dependencies["models"] = SimpleNamespace(
        get=get, get_active_snapshot=forbidden, transition=forbidden
    )
    result = WasteValuationWorkflow(**host.dependencies).execute(PRINCIPAL, host.request)
    assert result.status == Outcome.COMPLETED
    assert requested and set(requested) == {producer.batch.model.model_version_id}
    assert result.forecast.model_version_id == producer.batch.model.model_version_id


def test_exact_replay_rechecks_authorization_and_does_not_recalculate(host, monkeypatch):
    first = host.workflow.execute(PRINCIPAL, host.request)

    def unexpected(*_, **__):
        pytest.fail("Exact replay recalculated BA value")

    monkeypatch.setattr(
        "taqamind.analytics.prediction_consumer.PredictionConsumer.estimate_waste", unexpected
    )
    host.book = EffectivePriceBook([host.price.model_copy(update={"unit_price": Decimal("2.000")})])
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.rounding = ROUND_DOWN
        same = host.workflow.execute(PRINCIPAL, host.request)
    assert same == replace(first, replayed=True)
    host.allowed = False
    host.queries.clear()
    denied = host.workflow.execute(PRINCIPAL, host.request)
    assert denied.status == Outcome.REJECTED and denied.forecast is None and not denied.replayed
    assert [q[0] for q in host.queries] == ["authorization"]


def test_request_identity_conflict_happens_before_dependency_access(host):
    original = host.workflow.execute(PRINCIPAL, host.request)
    request = host.request.model_copy(update={"material_code": "another-code"})
    host.queries.clear()
    result = host.workflow.execute(PRINCIPAL, request)
    assert result.status == Outcome.REJECTED
    assert result.prediction.reason == "CONFLICTING_WORKFLOW_REQUEST"
    assert [q[0] for q in host.queries] == ["authorization"]
    assert host.workflow.execute(PRINCIPAL, host.request) == replace(original, replayed=True)


@pytest.mark.parametrize("changed", ["price_content", "disposition_fraction", "issue_receipt"])
def test_changed_dependency_under_same_workflow_id_fails_closed(host, changed):
    original = host.workflow.execute(PRINCIPAL, host.request)
    if changed == "price_content":
        host.book = EffectivePriceBook([host.price.model_copy(update={"unit_price": Decimal("3")})])
    elif changed == "disposition_fraction":
        host.disposition = host.disposition.model_copy(
            update={"eligible_fraction": Decimal("0.25")}
        )
    else:
        issued, _ = host.issuance.resolve()
        host.issuance = PredictionIssuance.capture(
            issued,
            issuer_id="different-approved-host",
            issued_at=host.issuance.issued_at,
            synthetic_reference=True,
        )
    result = host.workflow.execute(PRINCIPAL, host.request)
    assert (
        result.status == Outcome.REJECTED
        and result.prediction.reason == "CONFLICTING_ADMITTED_DEPENDENCIES"
    )
    assert result.indicative_estimate is None
    next_request = host.request.model_copy(update={"request_id": uuid4()})
    successor = host.workflow.execute(PRINCIPAL, next_request)
    assert successor.status == Outcome.COMPLETED
    assert successor.dependencies.sha256 != original.dependencies.sha256


def test_mutated_contract_request_and_invalid_issued_batch_fail_closed(host, producer):
    mutated = host.request.model_copy(
        update={"scope": producer.scope.model_copy(update={"process": ""})}
    )
    with pytest.raises(ValidationError):
        host.workflow.execute(PRINCIPAL, mutated)
    assert host.queries == []
    with pytest.raises(ValidationError):
        capture(producer.batch.model_copy(update={"predictions": ()}))


def test_unexpected_dependency_failure_never_publishes_false_success(host, monkeypatch):
    def unavailable(*_, **__):
        raise OSError("private path /tenant/secret")

    with monkeypatch.context() as patch:
        patch.setattr(
            "taqamind.analytics.prediction_consumer.PredictionConsumer.estimate_waste", unavailable
        )
        broken = host.workflow.execute(PRINCIPAL, host.request)
    assert broken.status == broken.valuation.status == Outcome.FAILED
    assert broken.prediction.status == Outcome.COMPLETED and broken.forecast is not None
    assert broken.indicative_estimate is None and "private path" not in repr(broken)
    retry = host.workflow.execute(PRINCIPAL, host.request)
    assert retry.status == Outcome.COMPLETED and not retry.replayed
    assert retry.dependencies.sha256 == broken.dependencies.sha256


def test_bounded_capacity_and_in_flight_duplicate_do_not_rerun_stage(host):
    entered, proceed = Event(), Event()
    original_lookup = host.dependencies["resolve_issuance"]
    results = []

    def gated_lookup(scope, key):
        entered.set()
        if not proceed.wait(5):
            raise TimeoutError("Test coordination")
        return original_lookup(scope, key)

    host.dependencies["resolve_issuance"] = gated_lookup
    workflow = WasteValuationWorkflow(**host.dependencies, replay_capacity=1)
    first = Thread(target=lambda: results.append(workflow.execute(PRINCIPAL, host.request)))
    first.start()
    try:
        assert entered.wait(5)
        concurrent = workflow.execute(PRINCIPAL, host.request)
        assert concurrent.prediction.reason == "WORKFLOW_IN_PROGRESS"
        new = workflow.execute(PRINCIPAL, host.request.model_copy(update={"request_id": uuid4()}))
        assert new.prediction.reason == "LOCAL_REPLAY_CAPACITY_REACHED"
    finally:
        proceed.set()
        first.join(timeout=5)
    assert not first.is_alive() and results[0].status == Outcome.COMPLETED
    assert [q[0] for q in host.queries].count("issuance") == 1


@pytest.fixture
def monitoring(producer):
    _, issued = producer.issuance.resolve()
    task = producer.task
    c = task.dataset_contract
    target = MonitoringTarget(
        scope=producer.scope,
        task_version=task.version,
        contract_version=c.version,
        contract_sha256=calculate_contract_fingerprint(c),
        target_id=c.target.target_id,
        target_version=c.target.version,
        grain=c.target.definition.granularity,
        boundary="synthetic independently released bakery waste weighing",
        unit="kg",
        evidence_mode=EvidenceMode.SYNTHETIC_REFERENCE,
    )
    at = issued.issued_at + timedelta(hours=2)
    h = SimpleNamespace(
        now=at + timedelta(minutes=3),
        records={producer.batch.prediction_id: producer.issuance},
        calls=[],
        eligible=True,
        measurements={},
        events=[],
        expected_events=None,
        population_ref="released synthetic event inventory",
        support=MonitoringSupportPolicy(
            policy_ref="synthetic monitoring support",
            minimum_samples=1,
            minimum_coverage="0.25",
            late_grace_seconds=600,
        ),
    )
    h.window = MonitoringWindow(
        target=target,
        model_version_id=issued.model.model_version_id,
        start=at - timedelta(minutes=1),
        end=at + timedelta(hours=1),
        as_of=h.now,
        owner_policy_ref=h.support.policy_ref,
        forecast_selection="unique_eligible_per_event_v1",
        measurement_selection="latest_visible_linear_revision_v1",
    )
    for index, row in enumerate(producer.batch.predictions):
        event_id = uuid4()
        h.events.append(
            PhysicalEvent(
                event_id=event_id,
                event_at=at,
                cutoff_at=at - timedelta(hours=1),
                published_at=at,
                prospective=True,
                authority_ref="synthetic independently assigned bakery event mapping",
                forecasts=(
                    ForecastLink(
                        prediction_id=issued.prediction_id,
                        row_position=row.row_position,
                        observation_id=row.observation_id,
                        record_id=row.record_id,
                    ),
                ),
            )
        )
        # Independently specified, not derived from any forecast.
        amount = (26, 35, 41, 0)[index]
        h.measurements[event_id] = ActualMeasurement(
            target=target,
            event_id=event_id,
            measurement_id=uuid4(),
            revision_id=uuid4(),
            quantity=amount,
            origin="measured",
            quality="valid",
            unit="kg",
            source_ref=f"synthetic manual outcome {index}",
            instrument_ref="synthetic scale reference",
            observed_at=at + timedelta(seconds=10),
            available_at=at + timedelta(minutes=1),
        )

    def authorize(principal, _):
        return h.eligible and principal == PRINCIPAL

    def resolve(scope, key):
        h.calls.append((scope, key))
        return h.records.get(key)

    h.store = ActualOutcomeAuthority(
        authorize=authorize,
        resolve_task=lambda _: task,
        clock=lambda: h.now,
        approve=lambda m: MeasurementApproval(
            measurement_sha256=m.content_sha256,
            evidence_mode="synthetic_reference",
            authority_ref="independent synthetic measurement approval",
        ),
    )
    h.matcher_args = dict(
        resolve_issuance=resolve,
        resolve_task=lambda _: task,
        models=producer.model_registry,
        observations=producer.observations,
    )

    def monitor(matcher=None):
        return PerformanceMonitor(
            authorize=authorize,
            actuals=h.store,
            matcher=matcher or VerifiedPredictionMatcher(**h.matcher_args),
            resolve_support=lambda _: h.support,
            resolve_population=lambda window: MonitoringPopulation(
                window_sha256=window.sha256,
                population_ref=h.population_ref,
                events=tuple(h.events),
                expected_events=h.expected_events,
            ),
        )

    h.monitor = monitor
    return h


def test_genuine_producer_to_complete_and_partial_monitoring(monitoring, producer, record_property):
    h = monitoring
    for event in h.events[:3]:
        assert (
            h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status
            == AdmissionStatus.ADMITTED
        )
    partial = h.monitor().project(PRINCIPAL, h.window)
    assert partial.coverage.eligible_predictions == 4
    assert partial.coverage.matched_usable_actuals == 3
    assert partial.coverage.matched_fraction == Decimal("0.75")
    assert any(e.status == MatchStatus.AWAITING_ACTUAL for e in partial.events)
    original_ids = {
        e.event.event_id: e.contribution.contribution_id for e in partial.events if e.contribution
    }
    last = h.measurements[h.events[3].event_id]
    h.now += timedelta(minutes=1)
    assert h.store.admit(PRINCIPAL, last).status == AdmissionStatus.ADMITTED
    complete = h.monitor().project(PRINCIPAL, h.window.model_copy(update={"as_of": h.now}))
    assert complete.coverage.matched_fraction == 1
    assert complete.coverage.matched_usable_actuals == 4
    assert complete.qualification == ScientificQualification.SYNTHETIC_REFERENCE
    actual = [26, 35, 41, 0]
    forecast = [r.predicted_value for r in producer.batch.predictions]
    errors = [p - a for p, a in zip(forecast, actual, strict=True)]
    average = sum(actual) / 4
    expected = dict(
        mae=sum(map(abs, errors)) / 4,
        rmse=(sum(e * e for e in errors) / 4) ** 0.5,
        wape=sum(map(abs, errors)) / sum(actual),
        bias=sum(errors) / 4,
        r2=1 - sum(e * e for e in errors) / sum((a - average) ** 2 for a in actual),
    )
    assert {p.name: p.value for p in complete.metrics} == pytest.approx(expected)
    for e in complete.events:
        contribution = e.contribution
        if e.event.event_id in original_ids:
            assert original_ids[e.event.event_id] == contribution.contribution_id
        issue = contribution.forecast.issuance
        assert issue.prediction_id == producer.batch.prediction_id
        assert issue.request_revision_id != issue.engineered_revision_id
        assert issue.issued_at < e.event.cutoff_at <= contribution.actual.actual.observed_at
        assert issue.model.model_version_id == producer.batch.model.model_version_id
    assert h.monitor().project(PRINCIPAL, h.window).result_sha256 == partial.result_sha256
    for k, v in dict(
        synthetic_reference=True,
        genuine_prediction_id=str(producer.batch.prediction_id),
        complete_pairs=4,
        partial_pairs=3,
        complete_coverage="1",
        partial_coverage="0.75",
        actual_quantities="26;35;41;0",
        predicted_quantities=";".join(map(str, forecast)),
        **expected,
    ).items():
        record_property(k, str(v))


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("wrong_row", MatchStatus.INCOMPATIBLE),
        ("no_cutoff", MatchStatus.INELIGIBLE_TIME),
        ("historical", MatchStatus.INELIGIBLE_TIME),
        ("late_issue", MatchStatus.INELIGIBLE_TIME),
        ("wrong_model", MatchStatus.INCOMPATIBLE),
        ("other_mode", MatchStatus.INCOMPATIBLE),
        ("missing_registry", MatchStatus.UNAVAILABLE),
        ("orphan", MatchStatus.ORPHAN_ACTUAL),
        ("rejected", MatchStatus.REJECTED_PREDICTION),
        ("bad_measurement", MatchStatus.INVALID_MEASUREMENT),
    ],
)
def test_monitoring_rejects_invalid_links_and_preserves_distinct_outcomes(
    monitoring, producer, kind, expected
):
    h = monitoring
    event = h.events[0]
    link = event.forecasts[0]
    window = h.window
    matcher = None
    if kind == "wrong_row":
        event = event.model_copy(
            update={"forecasts": (link.model_copy(update={"observation_id": uuid4()}),)}
        )
    elif kind == "no_cutoff":
        event = event.model_copy(update={"cutoff_at": None})
    elif kind == "historical":
        event = event.model_copy(update={"prospective": False})
    elif kind == "late_issue":
        record = h.measurements[event.event_id]
        assert h.store.admit(PRINCIPAL, record).status == AdmissionStatus.ADMITTED
        h.records[link.prediction_id] = PredictionIssuance.capture(
            IssuedPrediction(producer.batch, "authorized_waste"),
            issuer_id="synthetic late issuance",
            issued_at=record.available_at + timedelta(seconds=1),
            synthetic_reference=True,
        )
    elif kind == "wrong_model":
        window = window.model_copy(update={"model_version_id": uuid4()})
    elif kind == "other_mode":
        window = window.model_copy(
            update={
                "target": window.target.model_copy(
                    update={
                        "evidence_mode": EvidenceMode.OPERATIONAL,
                    }
                )
            }
        )
    elif kind == "missing_registry":

        def missing(**_):
            raise RegistryNotFoundError("private registry path")

        matcher = VerifiedPredictionMatcher(
            **(
                h.matcher_args
                | {
                    "observations": SimpleNamespace(
                        get_prediction_observations=missing,
                    )
                }
            )
        )
    elif kind == "orphan":
        event = event.model_copy(update={"forecasts": ()})
        assert (
            h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status
            == AdmissionStatus.ADMITTED
        )
    elif kind == "rejected":
        rows = list(producer.batch.predictions)
        rows[0] = rows[0].model_copy(
            update={
                "status": PredictionStatus.REJECTED,
                "predicted_value": None,
                "derived_rate": None,
                "rejection_reason": "CONTROLLED_SYNTHETIC_REJECTION",
            }
        )
        h.records[link.prediction_id] = capture(
            producer.batch.model_copy(update={"predictions": tuple(rows)})
        )
    else:
        missing_actual = h.measurements[event.event_id].model_copy(
            update={
                "quantity": None,
                "quality": MeasurementQuality.MISSING,
            }
        )
        assert h.store.admit(PRINCIPAL, missing_actual).status == AdmissionStatus.UNAVAILABLE
    h.events = [event]
    projection = h.monitor(matcher).project(PRINCIPAL, window)
    (match,) = projection.events
    reason = match.assessments[0].status if kind == "late_issue" else match.status
    assert reason == expected
    assert projection.coverage.matched_usable_actuals == 0
    assert all(p.availability == ResultAvailability.UNAVAILABLE for p in projection.metrics)


def test_ambiguous_forecasts_do_not_choose_latest_and_count_all_eligible(monitoring, producer):
    h = monitoring
    event = h.events[0]
    alternative = producer.batch.model_copy(update={"prediction_id": uuid4()})
    h.records[alternative.prediction_id] = capture(alternative)
    alternative_link = event.forecasts[0].model_copy(
        update={"prediction_id": alternative.prediction_id}
    )
    h.events = [event.model_copy(update={"forecasts": (*event.forecasts, alternative_link)})]
    assert (
        h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status == AdmissionStatus.ADMITTED
    )
    actual = h.monitor().project(PRINCIPAL, h.window)
    assert actual.events[0].status == MatchStatus.AMBIGUOUS
    assert actual.coverage.eligible_predictions == 2
    assert actual.coverage.matched_usable_actuals == 0


def test_ambiguous_actual_series_are_never_selected_by_arrival_time(monitoring):
    h = monitoring
    event = h.events[0]
    h.events = [event]
    reading = h.measurements[event.event_id]
    assert h.store.admit(PRINCIPAL, reading).status == AdmissionStatus.ADMITTED
    duplicate = reading.model_copy(update={"revision_id": uuid4(), "measurement_id": uuid4()})
    assert h.store.admit(PRINCIPAL, duplicate).status == AdmissionStatus.ADMITTED
    result = h.monitor().project(PRINCIPAL, h.window)
    assert result.events[0].status == MatchStatus.AMBIGUOUS
    assert result.coverage.eligible_predictions == 1 and result.coverage.matched_fraction == 0


def test_conflicting_duplicate_links_and_exact_duplicates(monitoring):
    h = monitoring
    event = h.events[0]
    assert (
        h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status == AdmissionStatus.ADMITTED
    )
    h.events = [event]
    original = h.monitor().project(PRINCIPAL, h.window)
    h.events = [event.model_copy(update={"forecasts": event.forecasts * 2})]
    duplicate = h.monitor().project(PRINCIPAL, h.window)
    assert duplicate.result_sha256 == original.result_sha256
    assert duplicate.coverage.matched_usable_actuals == 1
    h.events = [event, event.model_copy(update={"event_id": uuid4()})]
    conflict = h.monitor().project(PRINCIPAL, h.window)
    assert all(e.assessments[0].status == MatchStatus.CONFLICT for e in conflict.events)
    assert conflict.coverage.matched_usable_actuals == 0


def test_late_actual_and_correction_keep_old_projection_and_contribution_identity(monitoring):
    h = monitoring
    e = h.events[0]
    h.events = [e]
    earlier = h.monitor().project(PRINCIPAL, h.window)
    assert earlier.events[0].status == MatchStatus.AWAITING_ACTUAL
    h.now += timedelta(hours=2)
    actual = h.measurements[e.event_id]
    assert h.store.admit(PRINCIPAL, actual).status == AdmissionStatus.ADMITTED
    late_window = h.window.model_copy(update={"as_of": h.now})
    late = h.monitor().project(PRINCIPAL, late_window)
    assert (
        late.events[0].status == MatchStatus.LATE_ACTUAL and late.coverage.late_contributions == 1
    )
    h.now += timedelta(hours=1)
    correction = actual.model_copy(
        update=dict(
            revision_id=uuid4(),
            quantity=Decimal(31),
            supersedes_revision_id=actual.revision_id,
            correction_ref="independent correction",
            available_at=h.now - timedelta(minutes=1),
        )
    )
    assert h.store.admit(PRINCIPAL, correction).status == AdmissionStatus.ADMITTED
    corrected = h.monitor().project(PRINCIPAL, h.window.model_copy(update={"as_of": h.now}))
    assert corrected.events[0].status == MatchStatus.CORRECTED_ACTUAL
    assert (
        corrected.coverage.corrected_contributions == corrected.coverage.matched_usable_actuals == 1
    )
    previous, current = late.events[0].contribution, corrected.events[0].contribution
    assert previous.contribution_id == current.contribution_id
    assert previous.revision_sha256 != current.revision_sha256
    assert h.monitor().project(PRINCIPAL, late_window).result_sha256 == late.result_sha256
    assert h.monitor().project(PRINCIPAL, h.window).result_sha256 == earlier.result_sha256


@pytest.mark.parametrize(
    "threshold,reason",
    [
        ({"minimum_samples": 2}, "OWNER_MINIMUM_SAMPLE_COUNT_NOT_MET"),
        ({"minimum_coverage": Decimal("0.75")}, "OWNER_MINIMUM_COVERAGE_NOT_MET"),
    ],
)
def test_owner_threshold_preserves_coverage_without_releasing_error(monitoring, threshold, reason):
    h = monitoring
    assert (
        h.store.admit(PRINCIPAL, h.measurements[h.events[0].event_id]).status
        == AdmissionStatus.ADMITTED
    )
    h.support = h.support.model_copy(update=threshold)
    result = h.monitor().project(PRINCIPAL, h.window)
    assert result.coverage.matched_fraction == Decimal("0.25")
    assert {p.reason for p in result.metrics} == {reason}
    assert result.qualification == ScientificQualification.UNCONFIRMED


def test_unauthorized_monitoring_touches_no_scoped_issuance(monitoring):
    h = monitoring
    with pytest.raises(PermissionError, match="MONITORING_NOT_AUTHORIZED"):
        h.monitor().project("unauthorized", h.window)
    assert h.calls == []


def test_wp04_entry_r04_unresolved_reference_cannot_look_complete(monitoring):
    h = monitoring
    event, other = h.events[:2]
    key = other.forecasts[0].model_copy(update={"prediction_id": uuid4()})
    h.events = [event, other.model_copy(update={"forecasts": (key,)})]
    assert (
        h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status == AdmissionStatus.ADMITTED
    )
    result = h.monitor().project(PRINCIPAL, h.window)
    assert result.coverage.matched_fraction == 1
    assert getattr(result.coverage, "unresolved_forecast_references", 0) == 1
    assert not result.coverage.population_complete


def test_wp04_entry_r05_unlisted_actual_is_disclosed_not_an_orphan(monitoring):
    h = monitoring
    _, unlisted = h.events[:2]
    assert (
        h.store.admit(PRINCIPAL, h.measurements[unlisted.event_id]).status
        == AdmissionStatus.ADMITTED
    )
    h.events = h.events[:1]
    result = h.monitor().project(PRINCIPAL, h.window)
    assert result.coverage.orphan_actual_events == 0
    assert getattr(result.coverage, "unlisted_actual_events", 0) == 1


@pytest.mark.parametrize("changed", ["policy", "population"])
def test_wp04_entry_r06_same_logical_snapshot_cannot_be_replaced(monitoring, changed):
    h = monitoring
    monitor = h.monitor()
    before = monitor.project(PRINCIPAL, h.window)
    if changed == "policy":
        h.support = h.support.model_copy(update={"minimum_samples": 2})
    else:
        h.events = h.events[:1]
    with pytest.raises(ValueError, match="CONFLICTING_MONITORING"):
        monitor.project(PRINCIPAL, h.window)
    assert monitor.replay(PRINCIPAL, h.window, before.result_sha256) == before
    h.eligible = False
    with pytest.raises(PermissionError, match="MONITORING_NOT_AUTHORIZED"):
        monitor.replay(PRINCIPAL, h.window, before.result_sha256)


def _declare_event_inventory(h):
    h.expected_events = tuple(
        ExpectedEvent(event_id=event.event_id, forecast_rows=len(event.forecasts))
        for event in h.events
    )


def test_wp04_new_population_version_and_old_as_of_reference_are_distinct(monitoring):
    h = monitoring
    _declare_event_inventory(h)
    monitor = h.monitor()
    prior = monitor.project(PRINCIPAL, h.window)
    h.population_ref = "second host population release"
    h.events = h.events[:1]
    successor = monitor.project(PRINCIPAL, h.window)
    assert successor.coverage.missing_events == 3
    assert successor.result_sha256 != prior.result_sha256
    assert monitor.replay(PRINCIPAL, h.window, prior.result_sha256) == prior
    wrong_window = h.window.model_copy(update={"as_of": h.window.as_of - timedelta(seconds=1)})
    with pytest.raises(LookupError, match="MONITORING_PROJECTION_UNAVAILABLE"):
        monitor.replay(PRINCIPAL, wrong_window, prior.result_sha256)


@pytest.mark.parametrize("absent", ["event", "forecast"])
def test_wp04_expected_population_supplement_never_changes_eligible_denominator(monitoring, absent):
    h = monitoring
    h.events = h.events[:2]
    _declare_event_inventory(h)
    first, omitted = h.events
    for event in h.events:
        assert (
            h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status
            == AdmissionStatus.ADMITTED
        )
    h.events = (
        [first]
        if absent == "event"
        else [
            first,
            omitted.model_copy(update={"forecasts": ()}),
        ]
    )
    coverage = h.monitor().project(PRINCIPAL, h.window).coverage
    assert coverage.matched_fraction == 1
    assert coverage.expected_events == coverage.expected_forecast_references == 2
    assert coverage.missing_events == int(absent == "event")
    assert coverage.forecast_inventory_mismatches == int(absent == "forecast")
    assert coverage.expected_actual_events_without_event_evidence == int(absent == "event")
    assert coverage.orphan_actual_events == 0
    assert not coverage.population_complete


@pytest.mark.parametrize("admitted_count", [0, 2, 4])
def test_wp04_genuine_waste_decision_preserves_independent_results(
    host,
    monitoring,
    admitted_count,
    record_property,
):
    h = monitoring
    _declare_event_inventory(h)
    for event in h.events[4 - admitted_count :]:
        assert (
            h.store.admit(PRINCIPAL, h.measurements[event.event_id]).status
            == AdmissionStatus.ADMITTED
        )
    workflow = CustomerDecisionWorkflow(
        authorize=lambda principal, _: principal == PRINCIPAL,
        valuation=host.workflow,
        monitoring=h.monitor(),
    )
    command = CustomerDecisionRequest(valuation=host.request, monitoring_window=h.window)
    result = workflow.execute(PRINCIPAL, command)
    assert result.valuation.forecast.value_origin == ValueOrigin.PREDICTED
    estimate = result.valuation.indicative_estimate
    assert estimate is not None and estimate.amount.amount > 0
    assert (
        result.approved_accounting_cost
        is result.potential_savings
        is result.realized_savings
        is None
    )
    assert result.monitoring.coverage.population_complete
    assert result.monitoring.coverage.matched_usable_actuals == admitted_count
    assert len(result.monitoring.matched_actuals) == admitted_count
    assert result.status == (Outcome.COMPLETED if admitted_count == 4 else Outcome.PARTIAL)
    if admitted_count:
        last = h.measurements[h.events[-1].event_id]
        assert last.quantity == 0
        assert any(
            p.measurement_revision_id == last.revision_id for p in result.monitoring.matched_actuals
        )
    h.population_ref = "successor release"
    replay = workflow.execute(PRINCIPAL, command)
    assert replay.replayed and replay.evidence_sha256 == result.evidence_sha256
    assert replay.monitoring == result.monitoring
    changed = command.model_copy(
        update={"monitoring_result_sha256": result.monitoring.result_sha256}
    )
    assert workflow.execute(PRINCIPAL, changed).status == Outcome.REJECTED
    h.eligible = False
    denied = workflow.execute(PRINCIPAL, command)
    assert denied.monitoring is None and denied.monitoring_stage.status == Outcome.REJECTED
    assert denied.valuation.indicative_estimate == estimate
    record_property("matched_actuals", str(admitted_count))
    record_property("decision_sha256", result.evidence_sha256)
    record_property("monitoring_sha256", result.monitoring.result_sha256)
    record_property("waste_estimate", str(estimate.amount.amount))


def test_wp04_incomplete_population_withholds_customer_metric_claim(host, monitoring):
    h = monitoring
    _declare_event_inventory(h)
    first = h.events[0]
    assert (
        h.store.admit(PRINCIPAL, h.measurements[first.event_id]).status == AdmissionStatus.ADMITTED
    )
    h.events = [first]
    workflow = CustomerDecisionWorkflow(
        authorize=lambda *_: True,
        valuation=host.workflow,
        monitoring=h.monitor(),
    )
    request = CustomerDecisionRequest(valuation=host.request, monitoring_window=h.window)
    result = workflow.execute(PRINCIPAL, request)
    assert result.monitoring.coverage.matched_fraction == 1
    assert result.monitoring_stage.reason == "MONITORING_POPULATION_INCOMPLETE"
    assert result.monitoring.cohort_metrics == ()
    assert result.monitoring.qualification == ScientificQualification.UNCONFIRMED
    assert result.valuation.indicative_estimate.amount is not None


def _reference_scenario():
    process_scope = dict(
        factory_id=FACTORY,
        sector=SectorId.FOOD_BEVERAGE,
        process="bakery",
        currency="CUR",
        period_start=START - timedelta(days=30),
        period_end=START,
    )
    baseline = CostScenarioBaseline(
        **process_scope,
        baseline_id="reference-baseline",
        production_basis_quantity=Decimal(100),
        production_basis_unit="kg",
        energy_kwh=Decimal(100),
        energy_rate_per_kwh=Decimal(2),
        source_provenance=("synthetic benchmark baseline",),
    )
    assumptions = ScenarioAssumptionInput(
        **process_scope,
        baseline_id=baseline.baseline_id,
        scenario_id="reference-saving",
        energy_reduction_fraction=Decimal("0.15"),
        assumptions_description="synthetic scenario",
        source_provenance=("independent synthetic assumption",),
    )
    return baseline, assumptions


def test_wp04_financial_scenario_remains_hypothetical_and_binds_dependency_content(
    host, monitoring
):
    baseline, assumptions = _reference_scenario()
    state = [assumptions]
    workflow = CustomerDecisionWorkflow(
        authorize=lambda principal, _: principal == PRINCIPAL,
        valuation=host.workflow,
        monitoring=monitoring.monitor(),
        resolve_economics=lambda principal, scope, scope_name, ref: ScopedEconomics(
            scope,
            scope_name,
            ref,
            scenario_baseline=baseline,
            scenario_assumptions=state[0],
        ),
    )
    request = CustomerDecisionRequest(
        valuation=host.request, economic_evidence_ref="approved scenario source"
    )
    result = workflow.execute(PRINCIPAL, request)
    assert result.status == Outcome.COMPLETED
    assert result.approved_accounting_cost is result.realized_savings is None
    assert result.potential_savings.amount == Decimal("30.00")
    assert (
        result.hypothetical_scenario.financial_authority == FinancialAuthorityStatus.SCENARIO_ONLY
    )
    assert result.hypothetical_scenario.value_origin == ValueOrigin.SCENARIO
    assert result.valuation.forecast.value_origin == ValueOrigin.PREDICTED
    state[0] = assumptions.model_copy(update={"energy_reduction_fraction": Decimal("0.25")})
    assert workflow.execute(PRINCIPAL, request).status == Outcome.REJECTED


def test_wp04_foreign_model_monitoring_leaves_approved_indicative_estimate_available(
    host, monitoring
):
    h = monitoring
    workflow = CustomerDecisionWorkflow(
        authorize=lambda *_: True,
        valuation=host.workflow,
        monitoring=h.monitor(),
    )
    wrong = h.window.model_copy(update={"model_version_id": uuid4()})
    result = workflow.execute(
        PRINCIPAL, CustomerDecisionRequest(valuation=host.request, monitoring_window=wrong)
    )
    assert result.status == Outcome.PARTIAL
    assert result.monitoring_stage.reason == "MONITORING_MODEL_OR_ORIGIN_MISMATCH"
    assert result.valuation.indicative_estimate.amount is not None
    assert result.monitoring is None and not h.calls


@pytest.mark.parametrize("fraction", ["0.25", "0.15000001"])
def test_wp04_a_f01_economic_conflict_preserves_independent_evidence(host, monitoring, fraction):
    h = monitoring
    _declare_event_inventory(h)
    first = h.events[0]
    assert (
        h.store.admit(PRINCIPAL, h.measurements[first.event_id]).status == AdmissionStatus.ADMITTED
    )
    baseline, assumptions = _reference_scenario()
    state = [assumptions]
    workflow = CustomerDecisionWorkflow(
        authorize=lambda *_: True,
        valuation=host.workflow,
        monitoring=h.monitor(),
        resolve_economics=lambda principal, scope, scope_name, ref: ScopedEconomics(
            scope,
            scope_name,
            ref,
            scenario_baseline=baseline,
            scenario_assumptions=state[0],
        ),
    )
    request = CustomerDecisionRequest(
        valuation=host.request,
        monitoring_window=h.window,
        economic_evidence_ref="scenario version 1",
    )
    original = workflow.execute(PRINCIPAL, request)
    assert original.monitoring is not None and original.potential_savings.amount == Decimal("30.00")
    state[0] = assumptions.model_copy(update={"energy_reduction_fraction": Decimal(fraction)})
    retry = workflow.execute(PRINCIPAL, request)
    assert retry.economics_stage.reason == "CONFLICTING_DECISION_DEPENDENCIES"
    assert retry.valuation.forecast == original.valuation.forecast
    assert retry.monitoring == original.monitoring
    assert retry.potential_savings is None and not retry.replayed
    state[0] = assumptions
    assert workflow.execute(PRINCIPAL, request).evidence_sha256 == original.evidence_sha256


def test_wp04_a_f01_missing_economics_cannot_replace_an_already_issued_projection(host, monitoring):
    h = monitoring
    _declare_event_inventory(h)
    baseline, assumptions = _reference_scenario()
    economics_available = False

    def economics(principal, scope, scope_name, ref):
        if economics_available:
            return ScopedEconomics(
                scope, scope_name, ref, scenario_baseline=baseline, scenario_assumptions=assumptions
            )
        return None

    workflow = CustomerDecisionWorkflow(
        authorize=lambda *_: True,
        valuation=host.workflow,
        monitoring=h.monitor(),
        resolve_economics=economics,
    )
    request = CustomerDecisionRequest(
        valuation=host.request,
        monitoring_window=h.window,
        economic_evidence_ref="scenario version 1",
    )
    first = workflow.execute(PRINCIPAL, request)
    assert first.monitoring is not None and first.potential_savings is None
    h.population_ref = "later population"
    h.events = h.events[:1]
    economics_available = True
    retry = workflow.execute(PRINCIPAL, request)
    assert retry.monitoring == first.monitoring
    assert retry.potential_savings.amount == Decimal("30.00")


@pytest.mark.parametrize("boundary", ["valuation", "decision"])
def test_wp04_a_f02_unresolved_issuance_does_not_consume_completed_capacity(
    host, monitoring, boundary
):
    valuation = WasteValuationWorkflow(**host.dependencies, replay_capacity=1)
    unknown = host.request.model_copy(update={"request_id": uuid4(), "prediction_id": uuid4()})
    if boundary == "valuation":
        assert valuation.execute(PRINCIPAL, unknown).status == Outcome.REJECTED
        assert valuation.execute(PRINCIPAL, host.request).status == Outcome.COMPLETED
    else:
        valuation = WasteValuationWorkflow(**host.dependencies)
        decision = CustomerDecisionWorkflow(
            authorize=lambda *_: True,
            valuation=valuation,
            monitoring=monitoring.monitor(),
            capacity=1,
        )
        assert (
            decision.execute(PRINCIPAL, CustomerDecisionRequest(valuation=unknown)).status
            == Outcome.REJECTED
        )
        assert (
            decision.execute(PRINCIPAL, CustomerDecisionRequest(valuation=host.request)).status
            == Outcome.COMPLETED
        )


def test_wp04_a_f03_missing_projection_replay_does_not_freeze_measurement_admission(monitoring):
    h = monitoring
    monitor = h.monitor()
    with pytest.raises(LookupError, match="MONITORING_PROJECTION_UNAVAILABLE"):
        monitor.replay(PRINCIPAL, h.window, "0" * 64)
    event = h.events[0]
    admission = h.store.admit(PRINCIPAL, h.measurements[event.event_id])
    assert admission.status == AdmissionStatus.ADMITTED


def test_wp04_a_f04_monitoring_survives_price_authority_failure(host, monitoring):
    def fail(_):
        raise RuntimeError("reference price authority unavailable")

    valuation = WasteValuationWorkflow(**(host.dependencies | {"prices_for": fail}))
    workflow = CustomerDecisionWorkflow(
        authorize=lambda *_: True, valuation=valuation, monitoring=monitoring.monitor()
    )
    result = workflow.execute(
        PRINCIPAL,
        CustomerDecisionRequest(valuation=host.request, monitoring_window=monitoring.window),
    )
    assert result.status == Outcome.FAILED
    assert result.valuation.forecast is not None and result.valuation.indicative_estimate is None
    assert result.monitoring is not None


def test_wp05_genuine_waste_valuation_monitoring_and_optional_optimization(
    host, monitoring, monkeypatch, record_property
):
    from dataclasses import replace

    from tests.integration.cross_engine.test_cei_wp05_planning import (
        build_workflow,
        food_plan,
        price_book,
        request_for,
    )

    _declare_event_inventory(monitoring)
    event = monitoring.events[0]
    assert (
        monitoring.store.admit(PRINCIPAL, monitoring.measurements[event.event_id]).status
        == AdmissionStatus.ADMITTED
    )
    decision = CustomerDecisionWorkflow(
        authorize=lambda principal, _: principal == PRINCIPAL,
        valuation=host.workflow,
        monitoring=monitoring.monitor(),
    )
    plan = replace(food_plan(host.request.scope), contract_version=host.request.contract_version)
    workflow, consumer = build_workflow(
        plan,
        prices=lambda _: price_book(factory=plan.scope.factory_id),
        customer_decision=decision,
        authorization=lambda principal, scope: principal == PRINCIPAL and scope == plan.scope,
    )
    request = request_for(
        plan,
        customer_decision=CustomerDecisionRequest(
            valuation=host.request, monitoring_window=monitoring.window
        ),
    )
    original = consumer.run_single_objective

    def unavailable(*args, **kwargs):
        raise OSError("controlled native backend failure")

    monkeypatch.setattr(consumer, "run_single_objective", unavailable)
    failed = workflow.execute(PRINCIPAL, request)
    assert failed.stage.status == Outcome.FAILED and failed.candidate is None
    assert failed.customer.valuation.indicative_estimate.amount.amount == Decimal("74.55")
    assert failed.customer.monitoring.coverage.matched_usable_actuals == 1
    issued = failed.customer.valuation.issuance_evidence
    assert issued is not None and issued.synthetic_reference

    monkeypatch.setattr(consumer, "run_single_objective", original)
    complete = workflow.execute(PRINCIPAL, request)
    assert complete.stage.status == Outcome.COMPLETED
    assert complete.candidate.payload["recomputed_objective"] == Decimal("30")
    assert complete.customer.valuation.issuance_evidence == issued
    assert complete.customer.monitoring == failed.customer.monitoring
    assert complete.human_approval_required
    record_property("predicted_rows", len(complete.customer.valuation.forecast.rows))
    record_property("indicative_valuation", "74.55 CUR")
    record_property("or_objective", "30 CUR")
    record_property("matched_actuals", complete.customer.monitoring.coverage.matched_usable_actuals)
    record_property("dependency_sha256", complete.dependency_sha256)
