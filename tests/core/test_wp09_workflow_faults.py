"""Supplemental boundary probes using the tested production Shared Core entry points."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

import pytest

from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.model_registry import (
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.pipeline import CorePlatformServices
from tests.core.test_wp09_workflow import _command, _evaluate


@pytest.mark.parametrize("boundary", ["before_exposure", "after_exposure"])
def test_shared_exposure_boundary(tmp_path, boundary):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    run = workflow.train(command).run
    with pytest.raises(OSError, match=boundary):
        if boundary == "before_exposure":
            provider = type(services.protected_test_data_provider)
            with patch.object(provider, "prepare", side_effect=OSError(boundary)):
                _evaluate(workflow, command, run)
        else:
            with patch.object(
                ProtectedFinalEvaluator, "_score_fitted", side_effect=OSError(boundary)
            ):
                _evaluate(workflow, command, run)
    if boundary == "before_exposure":
        outcome = _evaluate(workflow, command, run)
        assert outcome.entry.status == ModelStatus.VALIDATED
        assert outcome.evaluation.evidence.exposed_at
    else:
        with patch.object(
            ProtectedFinalEvaluator, "_score_fitted", side_effect=AssertionError("rescored")
        ):
            with pytest.raises(DataAccessDeniedError, match="already exposed"):
                _evaluate(workflow, command, run)


def test_transition_response_loss_replays_through_facade(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    candidate = _evaluate(workflow, command, workflow.train(command).run)
    scope = candidate.entry.version.scope
    request = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=candidate.entry.version.model_version_id,
        requested_by="audit",
        reason="fault boundary",
    )
    registry_type = type(services.model_registry)
    transition = registry_type.transition

    def lose_response(self, **kwargs):
        transition(self, **kwargs)
        raise OSError("activation response lost")

    with patch.object(registry_type, "transition", lose_response):
        with pytest.raises(OSError, match="activation response lost"):
            workflow.transition(request)
    assert services.model_registry.get_active_snapshot(scope=scope).active_generation == 1
    assert workflow.transition(request).status == ModelStatus.ACTIVE
    assert services.model_registry.get_active_snapshot(scope=scope).active_generation == 1
    assert len(services.model_registry.list_transitions(scope=scope)) == 1


def test_independent_factories_reach_training_concurrently(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    commands = (_command(services), _command(services))
    barrier = Barrier(2)
    trainer_type = type(services.trainer)
    train = trainer_type.train

    def synchronize(self, **kwargs):
        barrier.wait(timeout=20)
        return train(self, **kwargs)

    with (
        patch.object(trainer_type, "train", synchronize),
        ThreadPoolExecutor(max_workers=2) as pool,
    ):
        results = list(pool.map(workflow.train, commands))
    assert all(result.disposition == "trained" for result in results)
    assert {result.run.development_split.context.factory_id for result in results} == {
        command.intent.context.factory_id for command in commands
    }
