"""Workflow-level competing retraining and pinned prediction during rollback."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core.contracts.dataset import DatasetPurpose
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.model_registry import (
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    build_promotion_comparison_from_evaluation,
)
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.prediction import prediction_engine
from taqamind.core.workflow import MappingApproval
from tests.core.test_wp09_workflow import _command, _evaluate, _raw


def test_competing_retrains_and_prediction_during_rollback(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    initial = _command(services)
    first = _evaluate(workflow, initial, workflow.train(initial).run)
    v1, scope = first.entry.version.model_version_id, first.entry.version.scope

    def transition(action, target, expected=None, comparison=None):
        return ModelTransitionRequest(
            scope=scope,
            action=action,
            target_model_version_id=target,
            expected_active_model_version_id=expected,
            comparison=comparison,
            requested_by="audit",
            reason="shared concurrency probe",
        )

    workflow.transition(transition(ModelTransitionAction.FIRST_ACTIVATION, v1))
    requests = [
        _command(
            services,
            factory_id=scope.factory_id,
            shift=shift,
            previous=v1,
            generation=1,
            target_noise=0,
        )
        for shift in (100, 200)
    ]
    barrier = Barrier(2)
    trainer_type = type(services.trainer)
    train = trainer_type.train

    def reach_training(self, **kwargs):
        barrier.wait(timeout=20)
        return train(self, **kwargs)

    with (
        patch.object(trainer_type, "train", reach_training),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        outputs = list(pool.map(workflow.train, requests))
    assert len({item.run.training_run_id for item in outputs}) == 2
    assert services.model_registry.get_active_snapshot(scope=scope).active_generation == 1

    second = _evaluate(workflow, requests[0], outputs[0].run)
    identity = second.entry.version.identity
    v2 = identity.model_version_id
    assert second.entry.status == ModelStatus.VALIDATED
    promotion = transition(
        ModelTransitionAction.PROMOTION,
        v2,
        v1,
        build_promotion_comparison_from_evaluation(
            scope=scope,
            active_model_version_id=v1,
            challenger_model_version_id=v2,
            evaluation=second.evaluation,
        ),
    )
    workflow.transition(promotion)

    context = initial.intent.context.model_copy(
        update={
            "purpose": DatasetPurpose.PREDICTION,
            "dataset_revision_id": uuid4(),
            "execution_id": uuid4(),
            "model_version_id": v2,
        }
    )
    options = dict(
        context=context,
        raw_artifact=_raw(
            services,
            context,
            (
                b"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
                b"P3,LOT_P3,2026-08-01T00:00:00+00:00,200,L1\n"
            ),
        ),
        contract=initial.contract,
        model=identity,
        mapping=MappingApproval(
            approved_by="audit",
            confirmed_source_columns=("run_id", "lot_id", "run_ts", "planned_mass_kg", "line_code"),
            source_units={"planned_mass_kg": "kg"},
        ),
    )
    infer = prediction_engine.bundle_prediction
    rollback = transition(ModelTransitionAction.ROLLBACK, v1, v2)

    def rollback_during_score(*args, **kwargs):
        workflow.transition(rollback)
        return infer(*args, **kwargs)

    with patch.object(prediction_engine, "bundle_prediction", rollback_during_score):
        output = workflow.predict(**options)
    assert output.model.model_version_id == v2
    assert services.model_registry.get_active_snapshot(scope=scope).active_generation == 3
    with pytest.raises(DataAccessDeniedError, match="currently active model"):
        workflow.predict(**options)
