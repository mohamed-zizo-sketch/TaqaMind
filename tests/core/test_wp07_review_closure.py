"""Independent review regressions for WP07 evaluation evidence."""

import json
import math
from decimal import Decimal, localcontext
from uuid import uuid4

import numpy as np
import pytest

from taqamind.core.automl._metrics import compute_regression_metrics
from taqamind.core.interfaces.dataset_registry import RegistryConsistencyError
from taqamind.core.interfaces.training import RegressionMetric
from tests.core.wp07_fixtures import prepared_evaluation


def reference(actual, predicted, metric):
    with localcontext() as context:
        context.prec = 1800
        true, pred = (list(map(Decimal.from_float, values)) for values in (actual, predicted))
        residual = [a - p for a, p in zip(true, pred, strict=True)]
        if metric == RegressionMetric.MAE:
            return float(sum(map(abs, residual)) / len(true))
        if metric == RegressionMetric.RMSE:
            return float((sum(x * x for x in residual) / len(true)).sqrt())
        if metric == RegressionMetric.WAPE:
            return float(sum(map(abs, residual)) / sum(map(abs, true)))
        mean = sum(true) / len(true)
        return float(1 - sum(x * x for x in residual) / sum((x - mean) ** 2 for x in true))


@pytest.mark.parametrize(
    ("metric", "actual", "predicted"),
    [
        (RegressionMetric.MAE, [0.0, math.ulp(0.0)], [0.0, 0.0]),
        (RegressionMetric.RMSE, [2e-162], [0.0]),
        (RegressionMetric.WAPE, [1e300, math.ulp(0.0)], [1e300, 0.0]),
        (RegressionMetric.R2, [1e150, math.nextafter(1e150, math.inf)], [1e150, 1e150]),
        (RegressionMetric.MAE, [1.5e308, 1e-250], [-1.5e308, 0.0]),
    ],
)
def test_metrics_agree_with_high_precision_reference(metric, actual, predicted):
    expected = reference(actual, predicted, metric)
    (result,) = compute_regression_metrics(
        y_true=np.asarray(actual),
        y_pred=np.asarray(predicted),
        metrics=(metric,),
    )
    assert result.value == pytest.approx(expected, rel=2e-15, abs=0)
    assert result.undefined_reason is None


def _usage_file(flow):
    folder = flow.usage._scope_dir(flow.members.scope)
    for file in folder.glob("*.json"):
        if json.loads(file.read_text(encoding="utf-8"))["role"] == "protected_test":
            return file
    raise AssertionError("Protected usage was never persisted")


@pytest.mark.parametrize("fault", ["missing", "wrong_version", "wrong_execution"])
def test_completed_authority_requires_exact_usage_receipt(tmp_path, monkeypatch, fault):
    """Simulate a trusted-store inconsistency, then use normal consumer APIs."""

    flow = prepared_evaluation(tmp_path)
    result = flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    path = _usage_file(flow)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if fault == "missing":
        path.unlink()
    else:
        payload["record_version_id" if fault == "wrong_version" else "execution_id"] = str(uuid4())
        path.write_text(json.dumps(payload), encoding="utf-8")

    def no_access(**kwargs):
        pytest.fail("Inconsistent replay attempted protected materialization.")

    monkeypatch.setattr(flow.provider, "prepare", no_access)
    with pytest.raises(RegistryConsistencyError):
        flow.registry.get_authoritative_evaluation(
            factory_id=flow.factory,
            evaluation_id=result.evaluation_id,
        )
    with pytest.raises(RegistryConsistencyError):
        flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)


def test_scoring_failure_is_preserved_when_discard_also_fails(tmp_path, monkeypatch):
    flow = prepared_evaluation(tmp_path)
    original = flow.provider.discard

    def broken_scoring(*args):
        raise OSError("synthetic scoring infrastructure failure")

    def broken_cleanup(access):
        original(access)
        raise RuntimeError("synthetic cleanup failure")

    monkeypatch.setattr(flow.evaluator, "_score_fitted", broken_scoring)
    monkeypatch.setattr(flow.provider, "discard", broken_cleanup)
    with pytest.raises(OSError, match="scoring infrastructure") as info:
        flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    assert any("RuntimeError" in note for note in info.value.__notes__)
    assert len(
        flow.usage.get_history(
            scope=flow.members.scope,
            record_ids=flow.manifest.test.record_ids,
        )
    ) == len(flow.manifest.test.record_ids)


@pytest.mark.parametrize("case", ["missing_intent", "stale_before_open", "stale_after_score"])
def test_active_comparison_requires_original_registered_training_authority(tmp_path, case):
    from unittest.mock import Mock

    from taqamind.core.interfaces.model_registry import (
        ModelFeatureSpecification,
        ModelRegistry,
        ModelRegistryEntry,
        ModelStatus,
    )
    from tests.core.interfaces.test_model_registry import make_version

    older = prepared_evaluation(tmp_path, prefix="before")
    prior = older.evaluator.evaluate(selection=older.selection, manifest=older.manifest)
    version = make_version(
        prior,
        feature_specification=ModelFeatureSpecification(
            feature_names=older.contract.predictor_names,
            target_name=older.contract.target.feature.name,
            target_unit=older.contract.target.feature.unit,
        ),
        contract_sha256=prior.selection.authority.contract_sha256,
        implementation_sha256=prior.selection.training_run.provenance.implementation_sha256,
    )
    active = ModelRegistryEntry(
        version=version, status=ModelStatus.ACTIVE, evaluation_id=prior.evaluation_id
    )
    newer = prepared_evaluation(tmp_path, factory_id=older.factory, prefix="after")
    registry = Mock(spec=ModelRegistry)
    registry.get_active.return_value = active
    newer.evaluator._model_registry = registry

    if case == "missing_intent":
        intent = older.training._intent_path(
            factory_id=older.factory,
            execution_id=older.context.execution_id,
        )
        intent.unlink()
    elif case == "stale_before_open":
        registry.get_active.side_effect = [active, None]
    else:
        registry.get_active.side_effect = [active, active, None]
    result = newer.evaluator.evaluate(selection=newer.selection, manifest=newer.manifest)
    expected = "UNKNOWN_PROVENANCE" if case == "missing_intent" else "STALE_ACTIVE_MODEL"
    assert result.evidence.active.unavailable_reason == expected
    assert result.evidence.active.artifact_id == version.artifact.artifact_id
    assert result.evidence.active.source_evaluation_id == prior.evaluation_id
    assert result.evidence.active.result is None


def test_cleanup_failure_after_publication_keeps_exact_replay(tmp_path, monkeypatch):
    flow = prepared_evaluation(tmp_path)
    original = flow.provider.discard

    def broken_cleanup(access):
        original(access)
        raise RuntimeError("synthetic cleanup after publication")

    monkeypatch.setattr(flow.provider, "discard", broken_cleanup)
    with pytest.raises(RuntimeError, match="cleanup after publication"):
        flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    ids = flow.manifest.test.record_ids
    history = flow.usage.get_history(scope=flow.members.scope, record_ids=ids)
    assert len(history) == len(ids)

    def no_access(**kwargs):
        pytest.fail("Durable replay attempted protected materialization.")

    monkeypatch.setattr(flow.provider, "prepare", no_access)
    recovered = flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    assert recovered == flow.registry.get_authoritative_evaluation(
        factory_id=flow.factory,
        evaluation_id=recovered.evaluation_id,
    )
    assert flow.usage.get_history(scope=flow.members.scope, record_ids=ids) == history


@pytest.mark.parametrize("fault", ["receipt", "selection_digest", "split"])
def test_malformed_persisted_completion_is_not_authoritative(tmp_path_factory, fault):
    flow, result = _complete_operation(tmp_path_factory)
    path = flow.registry._operation_path(flow.factory, result.evaluation_id)
    original = path.read_bytes()
    payload = json.loads(original)
    if fault == "receipt":
        payload["exposed_at"] = None
    elif fault == "selection_digest":
        payload["result"]["evidence"]["selection_sha256"] = "0" * 64
    else:
        payload["reservation"]["split_id"] = str(uuid4())
    try:
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(RegistryConsistencyError):
            flow.registry.get_authoritative_evaluation(
                factory_id=flow.factory,
                evaluation_id=result.evaluation_id,
            )
        with pytest.raises(RegistryConsistencyError):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    finally:
        path.write_bytes(original)


def _complete_operation(tmp_path_factory):
    root = tmp_path_factory.mktemp("wp07-receipt")
    flow = prepared_evaluation(root)
    return flow, flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)


def test_resource_limits_reject_before_exposure(tmp_path, monkeypatch):
    from dataclasses import replace

    from taqamind.core.automl.candidate_preprocessing import CandidatePreprocessor
    from taqamind.core.evaluation.evaluator import EvaluationResourcePolicy
    from taqamind.core.interfaces.storage import ArtifactSizeLimitError

    flow = prepared_evaluation(tmp_path)

    def no_access(**kwargs):
        pytest.fail("Over-budget evaluation attempted materialization.")

    monkeypatch.setattr(flow.provider, "prepare", no_access)
    default = flow.evaluator._resource_bounds
    for controls in (
        EvaluationResourcePolicy(artifact_bytes=1),
        EvaluationResourcePolicy(retained_artifact_bytes=1),
        EvaluationResourcePolicy(matrix_bytes=1),
    ):
        monkeypatch.setattr(flow.evaluator, "_resource_bounds", controls)
        with pytest.raises(ArtifactSizeLimitError):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    monkeypatch.setattr(flow.evaluator, "_resource_bounds", default)
    with monkeypatch.context() as patch:
        patch.setattr(
            flow.evaluator,
            "_resource_policy",
            replace(flow.evaluator._resource_policy, max_cells=2),
        )
        with pytest.raises(ArtifactSizeLimitError):
            flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    monkeypatch.setattr(
        flow.evaluator, "_resource_bounds", EvaluationResourcePolicy(matrix_bytes=2048)
    )
    monkeypatch.setattr(CandidatePreprocessor, "estimate_bytes", lambda *_: 4096)
    with pytest.raises(ArtifactSizeLimitError, match="matrix"):
        flow.evaluator.evaluate(selection=flow.selection, manifest=flow.manifest)
    assert not flow.usage.get_history(
        scope=flow.members.scope,
        record_ids=flow.manifest.test.record_ids,
    )


def test_large_utf8_projection_obeys_byte_guard_and_preserves_buffer():
    from taqamind.core.automl.data_access import _ProjectionWriter
    from taqamind.core.interfaces.data_access import DataAccessDeniedError

    text = "أ" * 1000
    encoded = text.encode("utf-8")
    with _ProjectionWriter(len(encoded)) as projection:
        projection.write(encoded)
        with pytest.raises(DataAccessDeniedError, match="byte limit"):
            projection.write(b"x")
        assert projection.getvalue() == encoded


def test_metric_protocol_carries_distinct_training_identity_without_rehashing():
    from taqamind.core.automl._metrics import METRIC_PROTOCOL
    from taqamind.core.automl.candidate_preprocessing import current_execution_fingerprint

    namespace = "a" * 64
    current = current_execution_fingerprint(namespace, xgboost=False)
    assert current == current_execution_fingerprint(
        namespace,
        xgboost=False,
        metric_protocol=METRIC_PROTOCOL,
    )
    assert current != current_execution_fingerprint(
        namespace,
        xgboost=False,
        metric_protocol="stable_regression_v2",
    )
    assert current != current_execution_fingerprint(namespace, xgboost=False, stable_metrics=False)
