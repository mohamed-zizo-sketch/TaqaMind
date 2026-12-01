"""Additional Shared Core lineage, leakage and transition boundary probes."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core.contracts.dataset import DatasetPurpose
from taqamind.core.interfaces.data_access import DataAccessDeniedError
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
)
from taqamind.core.interfaces.model_registry import (
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.prediction import prediction_engine
from taqamind.core.workflow import MappingApproval
from tests.core.test_wp09_workflow import _command, _evaluate, _raw


def test_first_activation_race_and_observation_failure_recovery(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    candidate = _evaluate(workflow, command, workflow.train(command).run)
    version = candidate.entry.version
    request = ModelTransitionRequest(
        scope=version.scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=version.model_version_id,
        requested_by="audit",
        reason="activation",
    )
    barrier = Barrier(2)

    def activate(item):
        barrier.wait(timeout=15)
        try:
            return workflow.transition(item).status
        except RegistryConflictError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        observed = list(
            pool.map(activate, (request, request.model_copy(update={"request_id": uuid4()})))
        )
    assert set(observed) == {ModelStatus.ACTIVE, "conflict"}
    assert services.model_registry.get_active_snapshot(scope=version.scope).active_generation == 1

    context = command.intent.context.model_copy(
        update={
            "purpose": DatasetPurpose.PREDICTION,
            "dataset_revision_id": uuid4(),
            "execution_id": uuid4(),
            "model_version_id": version.model_version_id,
        }
    )
    raw = _raw(
        services,
        context,
        b"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
        b"P2,LOT_P2,2026-08-01T00:00:00+00:00,200,L1\n",
    )
    options = {
        "context": context,
        "raw_artifact": raw,
        "contract": command.contract,
        "mapping": MappingApproval(
            approved_by="audit",
            confirmed_source_columns=(
                "run_id",
                "lot_id",
                "run_ts",
                "planned_mass_kg",
                "line_code",
            ),
            source_units={"planned_mass_kg": "kg"},
        ),
        "model": version.identity,
    }
    lineage = type(services.lineage_registry)
    register = lineage.register_prediction_observations

    def fail_observation(self, *, scope, batch, verified_registration=None):
        raise RegistryConsistencyError("before observation publication")

    with patch.object(lineage, "register_prediction_observations", fail_observation):
        with pytest.raises(DataAccessDeniedError, match="before observation publication"):
            workflow.predict(**options)

    recorded = []

    def capture(self, *, scope, batch, verified_registration=None):
        result = register(
            self, scope=scope, batch=batch, verified_registration=verified_registration
        )
        recorded.append(result)
        return result

    with patch.object(lineage, "register_prediction_observations", capture):
        with patch.object(
            prediction_engine, "bundle_prediction", side_effect=OSError("after observation")
        ):
            with pytest.raises(OSError, match="after observation"):
                workflow.predict(**options)
        result = workflow.predict(**options)
    assert len(recorded) == 1
    assert result.predictions[0].observation_id == recorded[0].observations[0].observation_id


def test_exposed_cohort_blocks_new_training_without_reuse(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    _evaluate(workflow, command, workflow.train(command).run)
    intent = command.intent.model_copy(
        update={
            "context": command.intent.context.model_copy(update={"execution_id": uuid4()}),
        }
    )
    different = command.model_copy(
        update={
            "intent": intent,
            "configuration": command.configuration.model_copy(update={"random_seed": 43}),
        }
    )
    with patch.object(
        type(services.trainer), "train", side_effect=AssertionError("unexpected fit")
    ):
        with pytest.raises(ValueError, match="does not permit production training"):
            workflow.train(different)
