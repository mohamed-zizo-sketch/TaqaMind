"""Regression tests for WP07 authority and numerical correctness."""

from uuid import uuid4

import numpy as np
import pytest

from taqamind.core.automl._metrics import compute_regression_metrics
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.training import RegressionMetric
from taqamind.core.interfaces.training_registry import EvaluationReservation
from tests.core.test_automl_and_evaluation import _setup_split_and_registries


@pytest.mark.parametrize(
    ("metric", "actual", "predicted", "expected"),
    [
        (RegressionMetric.WAPE, [1e308, 1e308], [1e308, 9e307], 0.05),
        (RegressionMetric.R2, [1e155, 2e155], [0, 0], -9),
        (RegressionMetric.RMSE, [1e155], [0], 1e155),
        (RegressionMetric.MAE, [1.5e308, 0], [-1.5e308, 0], 1.5e308),
    ],
)
def test_finite_representable_metrics_do_not_overflow(metric, actual, predicted, expected):
    with np.errstate(all="ignore"):
        (computed,) = compute_regression_metrics(
            y_true=np.array(actual),
            y_pred=np.array(predicted),
            metrics=(metric,),
        )
    assert computed.value == pytest.approx(expected)


def test_unregistered_subset_cannot_be_reserved(tmp_path):
    _, context, _, membership, split, *_, registry = _setup_split_and_registries(tmp_path)
    reservation = EvaluationReservation(
        scope=membership.scope,
        execution_id=context.execution_id,
        split_id=split.split_id,
        selection_id=uuid4(),
        test_record_ids=split.test.record_ids[:1],
    )
    with pytest.raises(DataAccessDeniedError):
        registry.reserve_test_access(factory_id=context.factory_id, reservation=reservation)


def test_authority_rejects_policy_and_contract_before_data_access(tmp_path, monkeypatch):
    from taqamind.core.contracts.dataset import DatasetContract
    from tests.core.wp07_fixtures import prepared_evaluation

    flow = prepared_evaluation(tmp_path)

    def no_materialization(**kwargs):
        pytest.fail("Invalid authority reached protected materialization.")

    monkeypatch.setattr(flow.provider, "prepare", no_materialization)
    monkeypatch.setattr(flow.provider, "open_test", no_materialization)
    wrong_policy = flow.selection.policy.model_copy(update={"minimum_improvement_pct": 80.0})
    altered = flow.selection.model_copy(update={"policy": wrong_policy})
    with pytest.raises(DataAccessDeniedError, match="training authority"):
        flow.evaluator.evaluate(selection=altered, manifest=flow.manifest)

    from taqamind.core.interfaces.candidates import TrainingRunResult

    legacy_payload = flow.selection.training_run.model_dump()
    legacy_payload["provenance"] = None
    legacy_payload["execution"] = None
    for result in legacy_payload["results"]:
        result["execution"] = None
    legacy = TrainingRunResult.model_validate(legacy_payload)
    stripped = flow.selection.model_copy(update={"training_run": legacy})
    with pytest.raises(DataAccessDeniedError, match="training authority"):
        flow.evaluator.evaluate(selection=stripped, manifest=flow.manifest)

    wrong_contract = flow.contract.model_dump()
    wrong_contract["target"]["derived_rate"] = None
    wrong_contract["target"]["feature"]["unit"] = "t"
    monkeypatch.setattr(flow.evaluator, "_contract", DatasetContract.model_validate(wrong_contract))
    with pytest.raises(DataAccessDeniedError, match="contract content"):
        flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)

    reservation = EvaluationReservation.from_selection(
        scope=flow.members.scope,
        selection=flow.selection,
        manifest=flow.manifest,
    )
    from taqamind.core.automl.data_access import LocalProtectedTestDataProvider

    with pytest.raises(DataAccessDeniedError, match="No live authorized"):
        LocalProtectedTestDataProvider.prepare(
            flow.provider,
            reservation=reservation,
            selection=flow.selection,
            contract=flow.contract,
        )
    assert not flow.provider._projections
    assert not flow.usage.get_history(
        scope=flow.members.scope, record_ids=flow.manifest.test.record_ids
    )


def test_artifact_preflight_failure_is_retryable_without_exposure(tmp_path, monkeypatch):
    from taqamind.core.interfaces.storage import ArtifactIntegrityError
    from tests.core.wp07_fixtures import prepared_evaluation

    flow = prepared_evaluation(tmp_path)
    with monkeypatch.context() as fault:

        def corrupt(**kwargs):
            raise ArtifactIntegrityError("synthetic fitted digest mismatch")

        fault.setattr(flow.models, "open_verified", corrupt)
        with pytest.raises(ArtifactIntegrityError):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    assert not flow.provider._projections
    assert not flow.usage.get_history(
        scope=flow.members.scope, record_ids=flow.manifest.test.record_ids
    )
    result = flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    assert result.evidence.coverage.rows == len(flow.manifest.test.record_ids)
    assert result.evidence.coverage.independent_groups == 2
    with pytest.raises(DataAccessDeniedError, match="Caller-created"):
        flow.registry.register_evaluation(
            factory_id=flow.factory,
            reservation_id=result.evidence.reservation_id,
            evaluation=result.model_copy(update={"evaluation_id": uuid4()}),
        )
    assert (
        flow.registry.get_authoritative_evaluation(
            factory_id=flow.factory,
            evaluation_id=result.evaluation_id,
        )
        == result
    )
    with monkeypatch.context() as replay:

        def no_materialization(**kwargs):
            pytest.fail("Replay attempted to read protected bytes.")

        replay.setattr(flow.provider, "prepare", no_materialization)
        assert flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest) == result
        assert flow.evaluator.evaluate(selection=result.selection, manifest=flow.manifest) == result


def test_authoritative_evaluation_requires_registered_training(tmp_path, monkeypatch):
    from taqamind.core.interfaces.dataset_registry import RegistryNotFoundError
    from tests.core.wp07_fixtures import prepared_evaluation

    flow = prepared_evaluation(tmp_path, register=False)

    def no_materialization(**kwargs):
        pytest.fail("Unregistered training reached protected data.")

    monkeypatch.setattr(flow.provider, "prepare", no_materialization)
    with pytest.raises((DataAccessDeniedError, RegistryNotFoundError), match="Training run"):
        flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)


@pytest.mark.parametrize("fault_phase", ["exposed", "complete"])
def test_exposure_and_completion_recover_across_atomic_replace_faults(
    tmp_path,
    monkeypatch,
    fault_phase,
):
    from taqamind.core.automl import training_registry
    from tests.core.wp07_fixtures import prepared_evaluation

    flow = prepared_evaluation(tmp_path)
    atomic = training_registry.atomic_write_text
    triggered = False

    def interrupt(path, content):
        nonlocal triggered
        if (
            path.parent.name == "operations"
            and f'"phase": "{fault_phase}"' in content
            and not triggered
        ):
            triggered = True
            if fault_phase == "complete":
                atomic(path, content)
            raise OSError("synthetic publication interruption")
        atomic(path, content)

    with monkeypatch.context() as fault:
        fault.setattr(training_registry, "atomic_write_text", interrupt)
        with pytest.raises(OSError, match="synthetic publication"):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    assert triggered
    history = flow.usage.get_history(
        scope=flow.members.scope, record_ids=flow.manifest.test.record_ids
    )
    assert len(history) == len(flow.manifest.test.record_ids)
    assert not flow.provider._projections
    if fault_phase == "complete":
        recovered = flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
        assert recovered.evidence.reservation_id
    else:
        with pytest.raises(DataAccessDeniedError, match="already exposed"):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)


def test_current_active_comparison_scores_its_own_verified_artifact(tmp_path):
    from unittest.mock import Mock

    from taqamind.core.interfaces.model_registry import (
        ModelFeatureSpecification,
        ModelRegistry,
        ModelRegistryEntry,
        ModelStatus,
    )
    from tests.core.interfaces.test_model_registry import make_version
    from tests.core.wp07_fixtures import prepared_evaluation

    older = prepared_evaluation(tmp_path, prefix="old")
    previous = older.evaluator.evaluate(selection=older.selection, manifest=older.manifest)
    assert previous.eligible_for_registry_validation
    version = make_version(
        previous,
        feature_specification=ModelFeatureSpecification(
            feature_names=older.contract.predictor_names,
            target_name=older.contract.target.feature.name,
            target_unit=older.contract.target.feature.unit,
        ),
        contract_sha256=previous.selection.authority.contract_sha256,
        implementation_sha256=previous.selection.training_run.provenance.implementation_sha256,
    )
    active = ModelRegistryEntry(
        version=version, status=ModelStatus.ACTIVE, evaluation_id=previous.evaluation_id
    )
    newer = prepared_evaluation(tmp_path, factory_id=older.factory, prefix="new")
    model_registry = Mock(spec=ModelRegistry)
    model_registry.get_active.return_value = active
    newer.evaluator._model_registry = model_registry
    result = newer.evaluator.evaluate(selection=newer.selection, manifest=newer.manifest)
    comparison = result.evidence.active
    assert comparison.unavailable_reason is None
    assert comparison.model_version_id == active.version.model_version_id
    assert comparison.artifact_id == active.version.artifact.artifact_id
    assert comparison.artifact_id not in (
        result.baseline_result.model_artifact_id,
        result.selected_result.model_artifact_id,
    )
    assert comparison.result.record_ids == result.selected_result.record_ids
    assert comparison.result.metrics == result.selected_result.metrics
    assert not newer.provider._projections


def test_historical_result_and_selection_remain_readable_without_current_authority(tmp_path):
    from taqamind.core.automl.training_registry import LocalEvaluationRegistry
    from taqamind.core.interfaces.dataset_registry import RegistryNotFoundError
    from taqamind.core.registry._json_store import atomic_write_text, dump_json_model
    from tests.core.interfaces.test_evaluation import make_evaluation

    *_, registry = _setup_split_and_registries(tmp_path)
    old = make_evaluation()
    factory = old.split_manifest.context.factory_id
    atomic_write_text(
        registry._evaluation_path(factory_id=factory, evaluation_id=old.evaluation_id),
        dump_json_model(old),
    )
    atomic_write_text(
        registry._root / str(factory) / "selections" / f"{old.selection.selection_id}.json",
        dump_json_model(old.selection),
    )
    assert isinstance(registry, LocalEvaluationRegistry)
    assert registry.get_evaluation(factory_id=factory, evaluation_id=old.evaluation_id) == old
    assert (
        registry.get_selection(factory_id=factory, selection_id=old.selection.selection_id)
        == old.selection
    )
    with pytest.raises(RegistryNotFoundError):
        registry.get_authoritative_evaluation(factory_id=factory, evaluation_id=old.evaluation_id)


def test_contested_lease_and_unexposed_recovery(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from tests.core.wp07_fixtures import prepared_evaluation

    flow = prepared_evaluation(tmp_path)
    entered, release = Event(), Event()

    def reserve():
        with flow.registry._evaluation_operation(
            selection=flow.selection,
            manifest=flow.manifest,
            contract=flow.contract,
        ):
            entered.set()
            assert release.wait(10)

    with ThreadPoolExecutor(max_workers=2) as executor:
        owner = executor.submit(reserve)
        assert entered.wait(5)
        waiting = executor.submit(
            flow.evaluator.evaluate, selection=flow.selection, manifest=flow.manifest
        )
        release.set()
        owner.result(timeout=10)
        result = waiting.result(timeout=10)
    history = flow.usage.get_history(
        scope=flow.members.scope, record_ids=flow.manifest.test.record_ids
    )
    assert len(history) == len(flow.manifest.test.record_ids)
    assert result.evidence.reservation_id


@pytest.mark.parametrize(("phase", "status"), [("reserved", 71), ("exposed", 72)])
def test_worker_death_releases_lease_without_reopening_exposed_data(tmp_path, phase, status):
    from multiprocessing import get_context

    from tests.core.wp07_fixtures import interrupted_evaluation, prepared_evaluation

    flow = prepared_evaluation(tmp_path)
    process = get_context("spawn").Process(
        target=interrupted_evaluation,
        args=(
            str(tmp_path),
            flow.selection.model_dump_json(),
            flow.manifest.model_dump_json(),
            flow.contract.model_dump_json(),
            phase,
        ),
    )
    process.start()
    try:
        process.join(30)
        assert process.exitcode == status
    finally:
        if process.is_alive():
            process.terminate()
            process.join(10)
        process.close()
    if phase == "reserved":
        assert flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest).evidence
    else:
        with pytest.raises(DataAccessDeniedError, match="already exposed"):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)


@pytest.mark.parametrize(
    ("targets", "groups", "required_notes"),
    [
        ([0.0], 1, {"SINGLE_GROUP", "NO_POSITIVE_TARGETS", "ALL_ZERO_TARGETS"}),
        ([0.0, 0.0, 0.0, 1.0], 2, {"STATISTICAL_SUFFICIENCY_NOT_ASSESSED"}),
        ([0.0, 1.0], None, {"GROUP_COVERAGE_UNAVAILABLE", "TEMPORAL_COVERAGE_UNAVAILABLE"}),
    ],
)
def test_coverage_reports_small_cohort_and_rare_target_support(targets, groups, required_notes):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator

    ids = tuple(uuid4() for _ in targets)
    time_start = datetime(2026, 1, 1, tzinfo=UTC) if groups == 2 else None
    time_end = time_start + timedelta(days=1) if time_start else None
    access = object()
    evaluator = ProtectedFinalEvaluator(
        contract=None,
        evaluation_registry=None,
        test_data_provider=SimpleNamespace(
            coverage_metadata=lambda _: (groups, time_start, time_end)
        ),
        model_storage=None,
    )
    operation = SimpleNamespace(
        reservation=SimpleNamespace(test_record_ids=ids),
        membership=SimpleNamespace(
            memberships=tuple(
                SimpleNamespace(record_id=rid, record_version_id=uuid4()) for rid in ids
            )
        ),
    )
    values = np.asarray(targets)
    coverage = evaluator._coverage(operation, access, values)
    assert coverage.rows == coverage.records == coverage.record_versions == len(targets)
    assert coverage.positive_targets == np.count_nonzero(values > 0)
    assert coverage.zero_targets == np.count_nonzero(values == 0)
    assert required_notes <= set(coverage.support_notes)
    assert coverage.time_start == time_start
    assert coverage.time_end == time_end


def test_stable_metrics_require_vector_shape_and_retain_undefined_reasons():
    with pytest.raises(ValueError, match="aligned vectors"):
        compute_regression_metrics(
            y_true=np.zeros((2, 1)),
            y_pred=np.zeros((2, 1)),
            metrics=(RegressionMetric.MAE,),
        )
    wape, r2 = compute_regression_metrics(
        y_true=np.zeros(1),
        y_pred=np.zeros(1),
        metrics=(RegressionMetric.WAPE, RegressionMetric.R2),
    )
    assert wape.value is None and wape.undefined_reason == "ZERO_ACTUAL_SUM"
    assert r2.value is None and r2.undefined_reason == "INSUFFICIENT_SAMPLES_FOR_R2"
    (r2,) = compute_regression_metrics(
        y_true=np.full(2, 1e308),
        y_pred=np.array([1e308, 9e307]),
        metrics=(RegressionMetric.R2,),
    )
    assert r2.value is None and r2.undefined_reason == "CONSTANT_TARGET_VALUES"
