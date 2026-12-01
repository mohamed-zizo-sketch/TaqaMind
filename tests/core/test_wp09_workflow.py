"""Regression scenarios for the Shared Core production workflow."""

import multiprocessing
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core.automl.trainer import ControlledAutoMLTrainer
from taqamind.core.contracts.dataset import DatasetPurpose
from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator
from taqamind.core.interfaces.artifacts import (
    ArtifactFormat,
    ArtifactReference,
    calculate_bytes_sha256,
)
from taqamind.core.interfaces.context import PipelineContext
from taqamind.core.interfaces.dataset import DatasetArtifact, DatasetMetadata
from taqamind.core.interfaces.dataset_registry import (
    RegistryConflictError,
    RegistryConsistencyError,
)
from taqamind.core.interfaces.evaluation import AcceptancePolicy
from taqamind.core.interfaces.model_registry import (
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    build_promotion_comparison_from_evaluation,
)
from taqamind.core.interfaces.splitting import SplitConfiguration, SplitStrategy
from taqamind.core.interfaces.training import (
    CandidateConfiguration,
    CandidateRole,
    ModelFamily,
    TrainingConfiguration,
)
from taqamind.core.interfaces.training_registry import TrainingIntent, TrainingMode
from taqamind.core.pipeline import CorePlatformServices
from taqamind.core.workflow import MappingApproval, TrainingCommand
from tests.core.test_wp08_model_lifecycle import (
    _build_contract,
    _prepare_training_bundle,
    _register_and_validate_next,
)


def test_shared_workflow_entry_point(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    assert callable(services.workflow().train)


def test_authoritative_evaluation_application_replay(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    entry, evaluation = _register_and_validate_next(
        services, factory_id=uuid4(), contract=_build_contract(), seed=42, version_number=1
    )
    replay = services.model_registry.apply_evaluation(
        scope=entry.version.scope,
        model_version_id=entry.version.model_version_id,
        evaluation=evaluation,
    )
    assert replay == entry


def test_low_level_training_reproduces_concurrent_duplicate_compute(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    contract = _build_contract()
    requests = []
    original = ControlledAutoMLTrainer.train

    def capture(self, **kwargs):
        requests.append(kwargs)
        return original(self, **kwargs)

    with patch.object(ControlledAutoMLTrainer, "train", capture):
        *_, result, selection, key = _prepare_training_bundle(
            services, factory_id=uuid4(), contract=contract, seed=42, version_number=1
        )

    barrier = Barrier(2)

    def fit():
        barrier.wait(timeout=15)
        return services.trainer.train(**requests[0])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _: fit(), range(2)))
    assert len({result.training_run_id, first.training_run_id, second.training_run_id}) == 3
    assert services.training_registry.find_reusable_result(key=key) == result


def _raw(services, context, payload):
    reference = ArtifactReference(
        factory_id=context.factory_id,
        format=ArtifactFormat.CSV,
        content_sha256=calculate_bytes_sha256(payload),
        size_bytes=len(payload),
    )
    services.dataset_storage.put(
        factory_id=context.factory_id, reference=reference, stream=BytesIO(payload)
    )
    return DatasetArtifact(
        metadata=DatasetMetadata.create_raw(context, reference.content_sha256),
        reference=reference,
    )


def _command(
    services,
    *,
    rows=36,
    factory_id=None,
    shift=0,
    previous=None,
    generation=None,
    bad_target=False,
    target_noise=6,
):
    contract = _build_contract()
    created_at = datetime.now(UTC)
    context = PipelineContext(
        factory_id=factory_id or uuid4(),
        dataset_revision_id=uuid4(),
        domain=contract.domain,
        process=contract.process,
        task_id=contract.target.target_id,
        dataset_id=contract.dataset_id,
        contract_version=contract.version,
        task_version="1.0.0",
        target_version="1.0.0",
        purpose=DatasetPurpose.TRAINING,
        created_at=created_at,
    )
    columns = ("run_id", "lot_id", "run_ts", "planned_mass_kg", "line_code", "scrap_kg")
    lines = [",".join(columns)]
    base = datetime(2026, 1, 1, tzinfo=UTC)
    for i in range(rows):
        mass = 100 + i % 7 * 50
        line, bias = ("L1", 2) if i % 2 == 0 else ("L2", 12)
        noise = target_noise if i % 3 == 0 else -target_noise * 0.5
        value = "invalid" if bad_target else str(mass * 0.05 + bias + noise)
        number = i + shift
        when = (base + timedelta(hours=number)).isoformat()
        lines.append(f"R{number},LOT{number // 2},{when},{mass},{line},{value}")
    intent = TrainingIntent(
        context=context,
        mode=TrainingMode.INITIAL if previous is None else TrainingMode.RETRAINING,
        requested_by="audit",
        reason="checkpoint B software verification",
        previous_model_version_id=previous,
    )
    return TrainingCommand(
        intent=intent,
        raw_artifact=_raw(services, context, ("\n".join(lines) + "\n").encode()),
        contract=contract,
        mapping=MappingApproval(
            approved_by="audit",
            confirmed_source_columns=columns,
            source_units={"planned_mass_kg": "kg", "scrap_kg": "kg"},
        ),
        split=SplitConfiguration(
            strategy=SplitStrategy.GROUP_TEMPORAL,
            train_ratio=0.70,
            validation_ratio=0.15,
            test_ratio=0.15,
            random_seed=42,
            justification="audit",
        ),
        configuration=TrainingConfiguration(
            random_seed=42,
            justification="audit",
            candidates=(
                CandidateConfiguration(
                    family=ModelFamily.DUMMY_REGRESSOR, role=CandidateRole.BASELINE
                ),
                CandidateConfiguration(family=ModelFamily.RIDGE, role=CandidateRole.CHALLENGER),
            ),
        ),
        policy=AcceptancePolicy(
            minimum_improvement_pct=1,
            maximum_test_mae=25,
            justification="audit",
            created_at=created_at - timedelta(minutes=1),
        ),
        expected_active_generation=generation,
    )


def _evaluate(workflow, command, run):
    return workflow.evaluate_candidate(
        factory_id=command.intent.context.factory_id,
        training_run_id=run.training_run_id,
        contract=command.contract,
    )


def test_shared_end_to_end_and_concurrent_replay(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    initial = _command(services)
    barrier = Barrier(2)

    def submit(_):
        barrier.wait(timeout=10)
        return workflow.train(initial)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(submit, range(2)))
    assert {first.disposition, second.disposition} == {"trained", "replayed"}
    assert first.run == second.run
    assert sum("fit" in item.execution.phases for item in first.run.results) == 2

    altered = initial.model_copy(
        update={"configuration": initial.configuration.model_copy(update={"random_seed": 99})}
    )
    with pytest.raises(RegistryConflictError, match="Conflicting payload"):
        workflow.train(altered)

    wrong_revision = initial.model_copy(
        update={
            "intent": initial.intent.model_copy(
                update={
                    "context": initial.intent.context.model_copy(
                        update={"dataset_revision_id": uuid4()}
                    ),
                }
            ),
        }
    )
    with pytest.raises(ValueError, match="revision mismatch"):
        workflow.train(wrong_revision)

    registry_type = type(services.model_registry)
    register = registry_type.register_candidate

    def lose_registration_response(self, **kwargs):
        register(self, **kwargs)
        raise OSError("registration response lost")

    with patch.object(registry_type, "register_candidate", lose_registration_response):
        with pytest.raises(OSError, match="registration response lost"):
            _evaluate(workflow, initial, first.run)
    evaluated = _evaluate(workflow, initial, first.run)
    entry = evaluated.entry
    scope = entry.version.scope
    v1 = entry.version.model_version_id
    assert entry.status == ModelStatus.VALIDATED
    assert _evaluate(workflow, initial, first.run) == evaluated
    assert len(services.model_registry.list_versions(scope=scope)) == 1
    activation = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.FIRST_ACTIVATION,
        target_model_version_id=v1,
        requested_by="audit",
        reason="first activation",
    )
    assert workflow.transition(activation) == workflow.transition(activation)
    active = services.model_registry.get_active_snapshot(scope=scope)
    assert active.active_generation == 1
    assert _evaluate(workflow, initial, first.run).entry == active.entry

    ctx = initial.intent.context.model_copy(
        update={
            "purpose": DatasetPurpose.PREDICTION,
            "dataset_revision_id": uuid4(),
            "execution_id": uuid4(),
            "model_version_id": v1,
        }
    )
    raw = _raw(
        services,
        ctx,
        b"run_id,lot_id,run_ts,planned_mass_kg,line_code\n"
        b"P1,LOT_P1,2026-08-01T00:00:00+00:00,200,L1\n",
    )
    options = {
        "context": ctx,
        "raw_artifact": raw,
        "contract": initial.contract,
        "mapping": MappingApproval(
            approved_by="audit",
            confirmed_source_columns=("run_id", "lot_id", "run_ts", "planned_mass_kg", "line_code"),
            source_units={"planned_mass_kg": "kg"},
        ),
        "model": entry.version.identity,
    }
    with patch.object(ControlledAutoMLTrainer, "train", side_effect=AssertionError("implicit fit")):
        first_prediction = workflow.predict(**options)
        repeated_prediction = workflow.predict(**options)
    assert first_prediction.prediction_id != repeated_prediction.prediction_id
    assert first_prediction.predictions == repeated_prediction.predictions


@pytest.mark.parametrize("kind", ["invalid", "small", "no-active", "stale"])
def test_shared_preconditions_stop_before_fitting(tmp_path, kind):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    kwargs = {
        "invalid": {"bad_target": True},
        "small": {"rows": 4},
        "no-active": {"previous": uuid4(), "generation": 1},
        "stale": {"previous": uuid4(), "generation": 2},
    }[kind]
    command = _command(services, **kwargs)
    expected = RegistryConflictError if kind in {"no-active", "stale"} else ValueError
    with patch.object(
        ControlledAutoMLTrainer, "train", side_effect=AssertionError("unexpected fit")
    ):
        with pytest.raises(expected):
            workflow.train(command)


def test_explicit_retraining_promotion_and_historical_replay(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    initial = _command(services)
    first = _evaluate(workflow, initial, workflow.train(initial).run)
    scope = first.entry.version.scope
    v1 = first.entry.version.model_version_id
    workflow.transition(
        ModelTransitionRequest(
            scope=scope,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            target_model_version_id=v1,
            requested_by="audit",
            reason="initial",
        )
    )
    retrain = _command(
        services,
        factory_id=scope.factory_id,
        shift=100,
        previous=v1,
        generation=1,
        target_noise=0,
    )
    stale = retrain.model_copy(update={"expected_active_generation": 2})
    with patch.object(
        ControlledAutoMLTrainer, "train", side_effect=AssertionError("unexpected fit")
    ):
        with pytest.raises(RegistryConflictError, match="generation"):
            workflow.train(stale)
    trained = workflow.train(retrain)
    candidate = _evaluate(workflow, retrain, trained.run)
    v2 = candidate.entry.version.model_version_id
    assert candidate.entry.status == ModelStatus.VALIDATED
    assert (
        services.model_registry.get_active_snapshot(scope=scope).entry.version.model_version_id
        == v1
    )
    comparison = build_promotion_comparison_from_evaluation(
        scope=scope,
        active_model_version_id=v1,
        challenger_model_version_id=v2,
        evaluation=candidate.evaluation,
    )
    promote = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.PROMOTION,
        target_model_version_id=v2,
        expected_active_model_version_id=v1,
        requested_by="audit",
        reason="promotion",
        comparison=comparison,
    )

    def race_promotion(request):
        try:
            return workflow.transition(request).status
        except RegistryConflictError:
            return "conflict"

    competing = promote.model_copy(update={"request_id": uuid4()})
    with ThreadPoolExecutor(max_workers=2) as pool:
        decisions = list(pool.map(race_promotion, (promote, competing)))
    assert set(decisions) == {ModelStatus.ACTIVE, "conflict"}
    assert workflow.train(retrain).run == trained.run
    snapshot = services.model_registry.get_active_snapshot(scope=scope)
    assert snapshot.entry.version.model_version_id == v2
    assert snapshot.active_generation == 2
    events = services.model_registry.list_transitions(scope=scope)
    assert _evaluate(workflow, retrain, trained.run).entry == snapshot.entry
    historical = _evaluate(workflow, initial, first.evaluation.selection.training_run)
    assert historical.entry.status == ModelStatus.ARCHIVED
    assert services.model_registry.get_active_snapshot(scope=scope) == snapshot
    assert services.model_registry.list_transitions(scope=scope) == events
    rollback = ModelTransitionRequest(
        scope=scope,
        action=ModelTransitionAction.ROLLBACK,
        target_model_version_id=v1,
        expected_active_model_version_id=v2,
        requested_by="audit",
        reason="rollback",
    )
    workflow.transition(rollback)
    assert services.model_registry.get_active_snapshot(scope=scope).active_generation == 3
    after_rollback = services.model_registry.get_active_snapshot(scope=scope)
    events = services.model_registry.list_transitions(scope=scope)
    assert (
        _evaluate(workflow, initial, first.evaluation.selection.training_run).entry
        == after_rollback.entry
    )
    assert _evaluate(workflow, retrain, trained.run).entry.status == ModelStatus.ARCHIVED
    assert services.model_registry.get_active_snapshot(scope=scope) == after_rollback
    assert services.model_registry.list_transitions(scope=scope) == events
    with pytest.raises((RegistryConflictError, RegistryConsistencyError, ValueError)):
        workflow.transition(promote.model_copy(update={"request_id": uuid4()}))
    rejected = _command(
        services,
        factory_id=scope.factory_id,
        shift=200,
        previous=v1,
        generation=3,
        target_noise=0,
    )
    rejected = rejected.model_copy(
        update={"policy": rejected.policy.model_copy(update={"maximum_test_mae": 0.000001})}
    )
    denied = _evaluate(workflow, rejected, workflow.train(rejected).run)
    assert denied.entry.status == ModelStatus.REJECTED
    assert _evaluate(workflow, rejected, denied.evaluation.selection.training_run) == denied
    assert (
        services.model_registry.get_active_snapshot(scope=scope).entry.version.model_version_id
        == v1
    )


def test_training_publication_response_loss_and_semantic_reuse(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    registry = type(services.training_registry)
    publish = registry.register_result
    published = []

    def lose_response(self, **kwargs):
        publish(self, **kwargs)
        published.append(kwargs["result"])
        raise OSError("training result response lost")

    with patch.object(registry, "register_result", lose_response):
        with pytest.raises(OSError, match="training result response lost"):
            workflow.train(command)
    equivalent = command.model_copy(
        update={
            "intent": command.intent.model_copy(
                update={
                    "context": command.intent.context.model_copy(update={"execution_id": uuid4()}),
                }
            ),
        }
    )
    with patch.object(
        ControlledAutoMLTrainer, "train", side_effect=AssertionError("unexpected fit")
    ):
        assert workflow.train(command).run == published[0]
        assert workflow.train(equivalent).disposition == "reused"
        assert workflow.train(equivalent).run == published[0]


def _process_train(root, encoded, ready, start, output):
    try:
        services = CorePlatformServices.create_local(root)
        command = TrainingCommand.model_validate_json(encoded)
        ready.put(True)
        if not start.wait(20):
            raise TimeoutError("Parent did not release workflow workers.")
        result = services.workflow().train(command)
        output.put((result.disposition, str(result.run.training_run_id)))
    except Exception:
        output.put(("error", traceback.format_exc()))


def test_workflow_claim_cross_process(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    command = _command(services)
    ctx = multiprocessing.get_context("spawn")
    ready, output, start = ctx.Queue(), ctx.Queue(), ctx.Event()
    workers = [
        ctx.Process(
            target=_process_train,
            args=(
                tmp_path,
                command.model_dump_json(),
                ready,
                start,
                output,
            ),
        )
        for _ in range(2)
    ]
    try:
        for worker in workers:
            worker.start()
        for _ in workers:
            assert ready.get(timeout=20)
        start.set()
        results = [output.get(timeout=75) for _ in workers]
        assert {kind for kind, _ in results} == {"trained", "replayed"}, results
        assert len({run_id for _, run_id in results}) == 1
    finally:
        start.set()
        for worker in workers:
            if worker.pid is not None:
                worker.join(timeout=5)
                if worker.is_alive():
                    worker.terminate()
                    worker.join(timeout=5)
        ready.close()
        output.close()


def test_evaluation_response_loss_and_application_response_loss(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    run = workflow.train(command).run
    evaluator_type = ProtectedFinalEvaluator
    evaluate = evaluator_type.evaluate

    def lose_evaluation(self, **kwargs):
        evaluate(self, **kwargs)
        raise OSError("evaluation response lost")

    with patch.object(evaluator_type, "evaluate", lose_evaluation):
        with pytest.raises(OSError, match="evaluation response lost"):
            _evaluate(workflow, command, run)
    registry_type = type(services.model_registry)
    apply = registry_type.apply_evaluation
    committed = []

    def lose_application(self, **kwargs):
        committed.append(apply(self, **kwargs))
        raise OSError("application response lost")

    with patch.object(evaluator_type, "_evaluate_owned", side_effect=AssertionError("rescored")):
        with patch.object(registry_type, "apply_evaluation", lose_application):
            with pytest.raises(OSError, match="application response lost"):
                _evaluate(workflow, command, run)
        result = _evaluate(workflow, command, run)
    assert result.entry == committed[0]
    assert len(services.model_registry.list_versions(scope=result.entry.version.scope)) == 1
    assert (
        services.model_registry.get_active_snapshot(
            scope=result.entry.version.scope
        ).active_generation
        == 0
    )


def test_training_interruption_before_publication_reuses_original_split(tmp_path):
    services = CorePlatformServices.create_local(tmp_path)
    workflow = services.workflow()
    command = _command(services)
    with patch.object(
        type(services.training_registry),
        "register_result",
        side_effect=OSError("before result publication"),
    ) as failure:
        with pytest.raises(OSError, match="before result publication"):
            workflow.train(command)
    first = failure.call_args.kwargs["result"]
    with patch.object(type(services.splitter), "split", side_effect=AssertionError("new split")):
        retried = workflow.train(command)
    assert retried.disposition == "trained"
    assert retried.run.training_run_id != first.training_run_id
    assert retried.run.development_split == first.development_split
