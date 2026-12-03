"""CRITICAL ACCEPTANCE TEST: Prove zero retraining/fitting during repeated predictions."""

from __future__ import annotations

from functools import wraps
from pathlib import Path
from time import perf_counter
from unittest.mock import patch
from uuid import uuid4

import pandas as pd
import pytest
from sklearn.base import BaseEstimator

from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import (
    AcceptancePolicy,
    DataAccessDeniedError,
    ModelScope,
    PredictionStatus,
)
from taqamind.core.prediction import prediction_engine as prediction_module
from taqamind.core.preprocessing import TabularPreprocessor
from taqamind.domains.textile.config import build_default_training_configuration
from taqamind.domains.textile.pipeline import TextilePipelineService
from taqamind.domains.textile.weaving import (
    build_synthetic_weaving_confirmation,
    build_weaving_dataset_contract,
    generate_synthetic_weaving_prediction_frame,
    generate_synthetic_weaving_training_frame,
)


def test_repeated_predictions_never_retrain_or_fit(tmp_path: Path) -> None:
    store_dir = tmp_path / "store"
    service = TextilePipelineService(store_dir)
    contract = build_weaving_dataset_contract(confirmation=build_synthetic_weaving_confirmation())
    factory_id = uuid4()

    train_df = generate_synthetic_weaving_training_frame(
        num_orders=28, batches_per_order=3, seed=42, zero_inflation_prob=0.25
    )
    train_csv = tmp_path / "train.csv"
    train_df.to_csv(train_csv, index=False)

    policy = AcceptancePolicy(minimum_improvement_pct=0.5, justification="No-retrain test.")
    started = perf_counter()
    prepared = service.ingest_and_prepare(
        factory_id=factory_id,
        process_id="weaving",
        csv_path=train_csv,
        purpose=DatasetPurpose.TRAINING,
        contract=contract,
    )
    prep_seconds = perf_counter() - started
    started = perf_counter()
    cfg = build_default_training_configuration(include_heavy=True)
    train_res = service.train(
        factory_id=factory_id,
        process_id="weaving",
        prepared=prepared,
        contract=contract,
        training_config=cfg,
        policy=policy,
    )
    train_seconds = perf_counter() - started
    assert train_res.activated
    assert train_res.model_version is not None
    active_version_id = train_res.model_version.model_version_id
    active_sha256 = train_res.model_version.artifact.content_sha256

    # Prepare 3 separate prediction CSVs: new batch 1, mixed old+new, and new batch 2 after reload.
    pred_1 = generate_synthetic_weaving_prediction_frame(num_batches=4, seed=101, start_index=1)
    pred_2 = pd.concat(
        [
            pred_1.iloc[:2],
            generate_synthetic_weaving_prediction_frame(num_batches=3, seed=102, start_index=20),
        ],
        ignore_index=True,
    )
    pred_3 = generate_synthetic_weaving_prediction_frame(num_batches=5, seed=103, start_index=50)

    p1_csv = tmp_path / "pred1.csv"
    p2_csv = tmp_path / "pred2.csv"
    p3_csv = tmp_path / "pred3.csv"
    pred_1.to_csv(p1_csv, index=False)
    pred_2.to_csv(p2_csv, index=False)
    pred_3.to_csv(p3_csv, index=False)

    fit_calls: list[str] = []

    def _forbidden_fit(*args, **kwargs):  # type: ignore[no-untyped-def]
        fit_calls.append("called")
        raise AssertionError("Fitting/retraining is strictly forbidden during prediction!")

    metric = {"bundle_opens": 0, "score_calls": 0, "observation_rows": 0}
    provider = type(service.stores.active_model_provider)
    lineage = type(service.stores.lineage_registry)
    open_bundle = provider.open_bundle
    score = prediction_module.bundle_prediction
    register = lineage.register_prediction_observations

    def count_open(self, *args, **kwargs):
        metric["bundle_opens"] += 1
        return open_bundle(self, *args, **kwargs)

    def count_score(*args, **kwargs):
        metric["score_calls"] += 1
        return score(*args, **kwargs)

    @wraps(register)
    def count_observations(self, *args, **kwargs):
        result = register(self, *args, **kwargs)
        metric["observation_rows"] += kwargs["batch"].row_count
        return result

    with (
        patch.object(ControlledAutoMLTrainer, "train", side_effect=_forbidden_fit),
        patch.object(TabularPreprocessor, "fit", side_effect=_forbidden_fit),
        patch.object(TabularPreprocessor, "fit_transform", side_effect=_forbidden_fit),
        patch.object(BaseEstimator, "fit", side_effect=_forbidden_fit, create=True),
        patch.object(provider, "open_bundle", count_open),
        patch.object(prediction_module, "bundle_prediction", count_score),
        patch.object(lineage, "register_prediction_observations", count_observations),
    ):
        started = perf_counter()
        replay = service.train(
            factory_id=factory_id,
            process_id="weaving",
            prepared=prepared,
            contract=contract,
            training_config=cfg,
            policy=policy,
        )
        replay_seconds = perf_counter() - started
        assert replay.training_run.training_run_id == train_res.training_run.training_run_id
        assert replay.evaluation.evaluation_id == train_res.evaluation.evaluation_id
        assert replay.model_version == train_res.model_version
        assert replay.reused and replay.activated

        preview = service.ingest_and_prepare(
            factory_id=factory_id,
            process_id="weaving",
            csv_path=p1_csv,
            purpose=DatasetPurpose.PREDICTION,
            contract=contract,
            model_version_id=active_version_id,
        )
        before = metric.copy()
        with pytest.raises(DataAccessDeniedError, match="PREDICTION_EXECUTION_MISMATCH"):
            service.stores.prediction_engine.predict(
                context=preview.context.model_copy(update={"execution_id": uuid4()}),
                artifact=preview.engineered_artifact,
                contract=contract,
                model=train_res.model_version.identity,
                preparation_semantic_sha256=train_res.model_version.preparation_semantic_sha256,
            )
        assert metric == before
        with pytest.raises(DataAccessDeniedError, match="PREDICTION_PREPARATION_INCOMPATIBLE"):
            service.stores.prediction_engine.predict(
                context=preview.context,
                artifact=preview.engineered_artifact,
                contract=contract,
                model=train_res.model_version.identity,
                preparation_semantic_sha256="0" * 64,
            )
        assert metric == before
        started = perf_counter()
        b1 = service.predict(
            factory_id=factory_id, process_id="weaving", csv_path=p1_csv, contract=contract
        )
        b2 = service.predict(
            factory_id=factory_id, process_id="weaving", csv_path=p2_csv, contract=contract
        )
        reloaded_service = TextilePipelineService(store_dir)
        b3 = reloaded_service.predict(
            factory_id=factory_id, process_id="weaving", csv_path=p3_csv, contract=contract
        )
        predict_seconds = perf_counter() - started
        assert metric["bundle_opens"] - before["bundle_opens"] == 3
        assert metric["score_calls"] - before["score_calls"] == 3
        assert metric["observation_rows"] - before["observation_rows"] == 14
        print(
            "C1_METRICS",
            {
                "prepare_seconds": prep_seconds,
                "train_seconds": train_seconds,
                "replay_seconds": replay_seconds,
                "three_predictions_seconds": predict_seconds,
                "bundle_opens": 3,
                "score_calls": 3,
                "new_observations": 14,
                "trainer_calls_during_replay_prediction": len(fit_calls),
                "foreign_execution_bundle_opens": 0,
                "foreign_execution_score_calls": 0,
                "foreign_execution_observation_rows": 0,
            },
        )

    assert fit_calls == []
    for batch in (b1, b2, b3):
        assert batch.model.model_version_id == active_version_id
        assert all(p.status == PredictionStatus.SUCCEEDED for p in batch.predictions)

    assert len({b1.context.execution_id, b2.context.execution_id, b3.context.execution_id}) == 3

    scope = ModelScope(
        factory_id=factory_id,
        domain="textile",
        process="weaving",
        task_id="weaving_waste_regression",
    )
    current_active = reloaded_service.stores.model_registry.get_active(scope=scope)
    assert current_active is not None
    assert current_active.version.model_version_id == active_version_id
    assert current_active.version.artifact.content_sha256 == active_sha256
