"""Independent references for the bounded monitoring foundation."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib import import_module, util
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from taqamind.analytics.contracts import ResultAvailability
from taqamind.core.interfaces import ModelScope
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.domains.food_beverage.domain import build_food_beverage_domain
from taqamind.domains.textile.domain import build_textile_domain_contract
from taqamind.integration.measurements import (
    ActualMeasurement,
    ActualOutcomeAuthority,
    AdmissionStatus,
    EvidenceMode,
    MeasurementApproval,
    MeasurementOrigin,
    MeasurementQuality,
    MonitoringTarget,
)
from taqamind.integration.monitoring import regression_points

SINCE = datetime(2026, 1, 1, tzinfo=UTC)


def test_actual_outcome_contract_keeps_measured_zero_distinct_from_missing():
    assert util.find_spec("taqamind.integration.measurements") is not None
    api = import_module("taqamind.integration.measurements")
    target = api.MonitoringTarget(
        scope=ModelScope(
            factory_id=UUID(int=1),
            domain="food_beverage",
            process="bakery",
            task_id="pre_production_waste_kg",
        ),
        task_version="1.0.0",
        contract_version="1.0.0",
        contract_sha256="a" * 64,
        target_id="waste",
        target_version="1.0.0",
        grain="batch",
        boundary="approved-weighing",
        unit="kg",
        evidence_mode="synthetic_reference",
    )
    zero = api.ActualMeasurement(
        target=target,
        event_id=UUID(int=2),
        measurement_id=UUID(int=3),
        revision_id=UUID(int=4),
        origin="measured",
        quality="valid",
        quantity=0,
        unit="kg",
        source_ref="fixture-reading",
        instrument_ref="fixture-scale",
        observed_at=SINCE,
        available_at=SINCE + timedelta(seconds=1),
    )
    missing = zero.model_copy(update={"quantity": None, "quality": api.MeasurementQuality.MISSING})
    assert zero.quantity == Decimal(0) and missing.validated().quantity is None
    assert zero.content_sha256 != missing.content_sha256


def test_independent_ml_metric_reference():
    assert util.find_spec("taqamind.integration.monitoring") is not None
    monitor = import_module("taqamind.integration.monitoring")
    metrics = {
        p.name: p.value
        for p in monitor.regression_points((110.0, 100.0, 90.0), (100.0, 120.0, 80.0), unit="kg")
    }
    assert metrics["mae"] == pytest.approx(40 / 3)
    assert metrics["rmse"] == pytest.approx(200**0.5)
    assert metrics["wape"] == pytest.approx(40 / 300)
    assert metrics["r2"] == pytest.approx(-2)
    assert metrics["bias"] == pytest.approx(0)


def authority_target(task, scope, *, mode="synthetic_reference"):
    c = task.dataset_contract
    return MonitoringTarget(
        scope=scope,
        task_version=task.version,
        contract_version=c.version,
        contract_sha256=calculate_contract_fingerprint(c),
        target_id=c.target.target_id,
        target_version=c.target.version,
        grain=c.target.definition.granularity,
        boundary="approved-synthetic-boundary",
        unit=c.target.feature.unit,
        evidence_mode=mode,
    )


@pytest.fixture
def measurements():
    task = build_food_beverage_domain().get_task("bakery", "pre_production_waste_kg")
    scope = ModelScope(
        factory_id=uuid4(), domain="food_beverage", process="bakery", task_id=task.task_id
    )
    target = authority_target(task, scope)
    actual = ActualMeasurement(
        target=target,
        event_id=uuid4(),
        measurement_id=uuid4(),
        revision_id=uuid4(),
        quantity=100,
        unit="kg",
        origin="measured",
        quality="valid",
        source_ref="meter-reading",
        instrument_ref="approved-balance",
        observed_at=SINCE,
        available_at=SINCE + timedelta(minutes=1),
    )
    fixture = SimpleNamespace(
        now=SINCE + timedelta(minutes=5),
        allow=True,
        approve=True,
        actual=actual,
        target=target,
        conversion=None,
        approved_mode=target.evidence_mode,
    )

    def approve(reading):
        if not fixture.approve or reading.target.boundary != target.boundary:
            return None
        return MeasurementApproval(
            measurement_sha256=reading.content_sha256,
            evidence_mode=fixture.approved_mode,
            authority_ref="synthetic measurement owner",
            conversion_ref=fixture.conversion,
        )

    fixture.store = ActualOutcomeAuthority(
        authorize=lambda p, item: (
            p == "owner" and fixture.allow and item.scope.factory_id == scope.factory_id
        ),
        resolve_task=lambda _: task,
        approve=approve,
        clock=lambda: fixture.now,
    )
    return fixture


def test_approval_validated_and_measured_zero_admitted(measurements):
    fixture = measurements
    actual = fixture.actual.model_copy(update={"quantity": Decimal(0)})
    admitted = fixture.store.admit("owner", actual)
    assert admitted.status == AdmissionStatus.ADMITTED
    assert admitted.revision.normalized_quantity == 0
    assert admitted.revision.approval.measurement_sha256 == actual.content_sha256
    same = fixture.store.admit("owner", actual)
    assert same.status == AdmissionStatus.REPLAYED and same.revision == admitted.revision


@pytest.mark.parametrize("origin", ["predicted", "theoretical", "allocated", "thermal"])
def test_reject_non_measured_origin(measurements, origin):
    record = measurements.actual.model_copy(update={"origin": MeasurementOrigin(origin)})
    assert measurements.store.admit("owner", record).status == AdmissionStatus.REJECTED


@pytest.mark.parametrize(
    "field,value",
    [
        ("process", "dairy"),
        ("task_id", "wrong_task"),
        ("target_id", "unknown"),
        ("target_version", "2.0.0"),
        ("contract_version", "2.0.0"),
        ("grain", "another_grain"),
        ("unit", "L"),
        ("contract_sha256", "b" * 64),
    ],
)
def test_actual_rejects_scientific_contract_mismatch(measurements, field, value):
    fixture = measurements
    if field in {"process", "task_id"}:
        target = fixture.target.model_copy(
            update={"scope": fixture.target.scope.model_copy(update={field: value})}
        )
    else:
        target = fixture.target.model_copy(update={field: value})
    result = fixture.store.admit("owner", fixture.actual.model_copy(update={"target": target}))
    assert result.reason == "SCIENTIFIC_TARGET_MISMATCH"


def test_unconfirmed_or_unentitled_measurements_never_become_actuals(measurements):
    fixture = measurements
    fixture.approve = False
    assert fixture.store.admit("owner", fixture.actual).reason == "MEASUREMENT_APPROVAL_UNAVAILABLE"
    fixture.approve = True
    counterfeit = fixture.actual.model_copy(
        update={
            "target": fixture.target.model_copy(
                update={
                    "boundary": "unauthorized-new-boundary",
                }
            )
        }
    )
    assert fixture.store.admit("owner", counterfeit).status == AdmissionStatus.UNAVAILABLE
    assert fixture.store.admit("foreign", fixture.actual).status == AdmissionStatus.REJECTED
    with pytest.raises(PermissionError):
        fixture.store.visible("foreign", fixture.target, as_of=fixture.now)
    assert fixture.store.visible("owner", fixture.target, as_of=fixture.now) == ()


def test_qualified_authority_cannot_mix_synthetic_approval_with_operational_target(measurements):
    target = measurements.target.model_copy(update={"evidence_mode": EvidenceMode.OPERATIONAL})
    result = measurements.store.admit(
        "owner", measurements.actual.model_copy(update={"target": target})
    )
    assert result.reason == "MEASUREMENT_APPROVAL_MISMATCH"


def test_invalid_unit_unsupported_conversion_and_approved_supported_conversion(measurements):
    fixture = measurements
    assert (
        fixture.store.admit("owner", fixture.actual.model_copy(update={"unit": "kWh"})).status
        == AdmissionStatus.REJECTED
    )
    source = fixture.actual.model_copy(update={"unit": "g", "quantity": Decimal(1000)})
    assert fixture.store.admit("owner", source).reason == "UNIT_CONVERSION_APPROVAL_REQUIRED"
    fixture.conversion = "approved grams to kilograms"
    result = fixture.store.admit("owner", source)
    assert result.revision.normalized_quantity == 1
    assert result.revision.conversion.source_unit == "g"
    assert result.revision.approval.conversion_ref == fixture.conversion


def test_missing_quantity_remains_visible_and_non_numeric(measurements):
    fixture = measurements
    missing = fixture.actual.model_copy(
        update={"quantity": None, "quality": MeasurementQuality.MISSING}
    )
    admit = fixture.store.admit("owner", missing)
    assert admit.status == AdmissionStatus.UNAVAILABLE
    (visible,) = fixture.store.visible("owner", fixture.target, as_of=fixture.now)
    assert (
        visible.normalized_quantity is None and visible.actual.quality == MeasurementQuality.MISSING
    )


def test_correction_preserves_earlier_as_of_and_counts_only_latest_linear_revision(measurements):
    fixture = measurements
    before = fixture.now
    original = fixture.store.admit("owner", fixture.actual).revision
    assert fixture.store.visible("owner", fixture.target, as_of=before) == (original,)
    changed = fixture.actual.model_copy(
        update=dict(
            revision_id=uuid4(),
            quantity=Decimal(113),
            correction_ref="approved scale correction",
            supersedes_revision_id=fixture.actual.revision_id,
            available_at=SINCE + timedelta(minutes=4),
        )
    )
    assert fixture.store.admit("owner", changed).reason == "ACTUAL_ADMISSION_CLOCK_NOT_READY"
    fixture.now += timedelta(minutes=1)
    admitted = fixture.store.admit("owner", changed).revision
    assert fixture.store.visible("owner", fixture.target, as_of=before) == (original,)
    assert fixture.store.visible("owner", fixture.target, as_of=fixture.now) == (admitted,)
    assert admitted.actual.available_at < admitted.admitted_at


@pytest.mark.parametrize(
    "kind", ["same_id", "other_event", "different_series", "missing_predecessor", "fork"]
)
def test_invalid_correction_or_conflicting_duplicate_does_not_replace_original(measurements, kind):
    fixture = measurements
    original = fixture.store.admit("owner", fixture.actual).revision
    correction = fixture.actual.model_copy(
        update=dict(
            revision_id=uuid4(),
            quantity=Decimal(113),
            correction_ref="approved correction",
            supersedes_revision_id=fixture.actual.revision_id,
            available_at=SINCE + timedelta(minutes=3),
        )
    )
    updated = {
        "same_id": fixture.actual.model_copy(update={"quantity": Decimal(12)}),
        "other_event": correction.model_copy(update={"event_id": uuid4()}),
        "different_series": correction.model_copy(update={"measurement_id": uuid4()}),
        "missing_predecessor": correction.model_copy(update={"supersedes_revision_id": uuid4()}),
        "fork": correction.model_copy(update={"revision_id": uuid4()}),
    }
    expected = original
    if kind == "fork":
        expected = fixture.store.admit("owner", correction).revision
    rejected = fixture.store.admit("owner", updated[kind])
    assert rejected.status == AdmissionStatus.CONFLICT
    assert fixture.store.visible("owner", fixture.target, as_of=fixture.now) == (expected,)


def test_invalid_model_copy_is_revalidated(measurements):
    invalid = measurements.actual.model_copy(update={"quantity": Decimal("NaN")})
    with pytest.raises(ValidationError):
        measurements.store.admit("owner", invalid)


@pytest.mark.parametrize(
    "actual,pred,metric,reason",
    [
        ((0.0, 0.0), (1.0, 2.0), "wape", "ZERO_ACTUAL_SUM"),
        ((2.0, 2.0), (1.0, 2.0), "r2", "CONSTANT_TARGET_VALUES"),
        ((2.0,), (1.0,), "r2", "INSUFFICIENT_SAMPLES_FOR_R2"),
        ((), (), "mae", "NO_VALID_PAIRS"),
    ],
)
def test_undefined_regression_points(actual, pred, metric, reason):
    point = next(p for p in regression_points(actual, pred, unit="kg") if p.name == metric)
    assert point.value is None and point.reason == reason
    assert point.availability == (
        ResultAvailability.UNAVAILABLE if not actual else ResultAvailability.UNDEFINED
    )


def test_collection_only_textile_and_operational_energy_observation_meter_requirements():
    owner = "owner"
    for task, domain, process, reason in (
        (
            build_textile_domain_contract().get_task("weaving", "weaving_energy_regression"),
            "textile",
            "weaving",
            "TEXTILE_ENERGY_COLLECTION_ONLY",
        ),
        (
            build_food_beverage_domain().get_task("bakery", "bakery_energy_regression"),
            "food_beverage",
            "bakery",
            "METER_APPROVAL_REQUIRED",
        ),
    ):
        scope = ModelScope(factory_id=uuid4(), domain=domain, process=process, task_id=task.task_id)
        target = authority_target(task, scope, mode="operational")
        record = ActualMeasurement(
            target=target,
            event_id=uuid4(),
            measurement_id=uuid4(),
            revision_id=uuid4(),
            quantity=50,
            unit="kWh",
            origin="measured",
            quality="valid",
            source_ref="meter",
            instrument_ref="electrical-channel",
            observed_at=SINCE,
            available_at=SINCE,
        )
        current = SimpleNamespace(meter_ref=None)
        store = ActualOutcomeAuthority(
            authorize=lambda *_: True,
            resolve_task=lambda _, task=task: task,
            approve=lambda reading, current=current: MeasurementApproval(
                measurement_sha256=reading.content_sha256,
                evidence_mode="operational",
                authority_ref="reference approved channel",
                meter_approval_ref=current.meter_ref,
            ),
            clock=lambda: SINCE + timedelta(minutes=10),
        )
        assert store.admit(owner, record).reason == reason
        if domain == "food_beverage":
            current.meter_ref = "approved direct electrical channel"
            assert store.admit(owner, record).status == AdmissionStatus.ADMITTED
            invalid = record.model_copy(update={"unit": "MJ", "revision_id": uuid4()})
            assert store.admit(owner, invalid).reason == "INCOMPATIBLE_MEASUREMENT_UNIT_OR_VALUE"
