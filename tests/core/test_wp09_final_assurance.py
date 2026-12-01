"""Final Assurance production-boundary regressions."""

import json
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core.contracts.dataset import DatasetPurpose
from taqamind.core.interfaces.dataset_registry import RegistryConflictError, RegistryError
from taqamind.core.interfaces.model_registry import ModelTransitionAction, ModelTransitionRequest
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.registry import _json_store
from taqamind.core.workflow import MappingApproval
from tests.core.test_wp09_workflow import _command, _evaluate, _raw


@pytest.fixture(scope="module")
def published(tmp_path_factory):
    services = CorePlatformServices.create_local(tmp_path_factory.mktemp("wp09-fa"))
    command = _command(services)
    run = services.workflow().train(command).run
    return services, command, run


def test_exact_training_replay_requires_registered_split(published):
    services, command, run = published
    path = next(
        (services.root_dir / "split_registry").rglob(f"{run.development_split.split_id}.json")
    )
    original = path.read_bytes()
    path.unlink()
    try:
        with pytest.raises(RegistryError):
            services.workflow().train(command)
    finally:
        path.write_bytes(original)


def test_lost_request_binding_cannot_adopt_prepared_stages(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    command = _command(services)
    workflow = services.workflow()
    with patch.object(type(services.trainer), "train", side_effect=OSError("interrupted")):
        with pytest.raises(OSError, match="interrupted"):
            workflow.train(command)
    workflow._execution_file(command.intent.context).unlink()
    with patch.object(type(services.trainer), "train", side_effect=AssertionError("unbound fit")):
        with pytest.raises(RegistryError):
            workflow.train(command)


def test_prediction_rejects_changed_csv_policy(published):
    services, command, run = published
    workflow = services.workflow()
    candidate = _evaluate(workflow, command, run)
    version = candidate.entry.version
    workflow.transition(
        ModelTransitionRequest(
            scope=version.scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=version.model_version_id,
            requested_by="qa",
            reason="FA",
        )
    )
    context = command.intent.context.model_copy(
        update={
            "purpose": DatasetPurpose.PREDICTION,
            "dataset_revision_id": uuid4(),
            "execution_id": uuid4(),
            "model_version_id": version.model_version_id,
        }
    )
    options = dict(
        context=context,
        contract=command.contract,
        model=version.identity,
        mapping=MappingApproval(
            approved_by="qa",
            confirmed_source_columns=("run_id", "lot_id", "run_ts", "planned_mass_kg", "line_code"),
            source_units={"planned_mass_kg": "kg"},
        ),
        raw_artifact=_raw(
            services,
            context,
            (
                b"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
                b"P1,PL1,2026-08-01T00:00:00+00:00,200,L1\n"
            ),
        ),
    )
    workflow.predict(**options)
    raw_policy = replace(services.raw_csv_policy, max_rows=services.raw_csv_policy.max_rows - 1)
    changed = CorePlatformServices.create_local(services.root_dir, raw_csv_policy=raw_policy)
    with pytest.raises(RegistryConflictError):
        changed.workflow().predict(**options)


@pytest.mark.parametrize(
    "mode",
    ["missing_artifact", "corrupt_artifact", "corrupt_result", "missing_reuse", "wrong_execution"],
)
def test_published_integrity_on_exact_and_compatible_replay(published, mode):
    services, command, run = published
    workflow = services.workflow()
    context = command.intent.context
    registry = services.training_registry
    equivalent = command.model_copy(
        update={
            "intent": command.intent.model_copy(
                update={
                    "context": context.model_copy(update={"execution_id": uuid4()}),
                }
            )
        }
    )
    assert workflow.train(equivalent).run == run
    execution = registry._execution_path(
        factory_id=context.factory_id, execution_id=context.execution_id
    )
    if mode.endswith("artifact"):
        reference = run.best_challenger.model_reference
        path = services.model_storage.base_dir / reference.storage_key
    elif mode == "corrupt_result":
        path = registry._result_path(
            factory_id=context.factory_id, training_run_id=run.training_run_id
        )
    elif mode == "missing_reuse":
        pointer = json.loads(execution.read_text(encoding="utf-8"))
        path = registry._reuse_path(
            factory_id=context.factory_id, fingerprint=pointer["reuse_fingerprint"]
        )
    else:
        path = execution
    original = path.read_bytes()
    if mode.startswith("missing"):
        path.unlink()
    elif mode == "wrong_execution":
        pointer = json.loads(original)
        pointer["training_run_id"] = str(uuid4())
        path.write_text(json.dumps(pointer), encoding="utf-8")
    else:
        path.write_bytes(b"corrupt")
    try:
        with patch.object(
            type(services.trainer), "train", side_effect=AssertionError("unexpected fit")
        ):
            for retry in (command, equivalent):
                with pytest.raises((RegistryError, ValueError, OSError)):
                    workflow.train(retry)
    finally:
        path.write_bytes(original)


def test_reuse_receipt_survives_post_replace_directory_flush_failure(published):
    services, command, run = published
    workflow = services.workflow()
    context = command.intent.context.model_copy(update={"execution_id": uuid4()})
    equivalent = command.model_copy(
        update={"intent": command.intent.model_copy(update={"context": context})}
    )
    receipt = workflow._execution_file(context).with_suffix(".reuse")
    original = _json_store.fsync_directory

    def fail_after_replace(directory):
        if not receipt.is_file():
            return original(directory)
        raise OSError("reuse receipt directory flush")

    with patch.object(_json_store, "fsync_directory", fail_after_replace):
        with pytest.raises(OSError, match="reuse receipt directory flush"):
            workflow.train(equivalent)
    assert receipt.is_file()
    with patch.object(
        type(services.trainer), "train", side_effect=AssertionError("unexpected fit")
    ):
        assert workflow.train(equivalent).run == run
        assert workflow.train(equivalent).run == run
