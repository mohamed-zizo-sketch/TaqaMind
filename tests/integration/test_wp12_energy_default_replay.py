"""Regression coverage for execution-scoped Energy default training identities."""

from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import pytest

from taqamind.core.automl.candidate_bundle import read_verified_model_payload
from taqamind.core.evaluation.evaluator import ProtectedFinalEvaluator
from taqamind.core.interfaces import (
    EvaluationDecision,
    ModelParameter,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    RegistryConflictError,
)
from taqamind.core.workflow import CorePipelineWorkflow
from taqamind.domains.energy import default_synthetic_training_configuration
from tests.integration.test_wp10_c4_energy import (
    FACTORY,
    OTHER_FACTORY,
    SECTORS,
    TASKS,
    synthetic_frame,
)


def test_scrap_energy_default_replays_without_fit_or_rescoring(tmp_path: Path) -> None:
    sector, process, task_id = TASKS[5]
    collection = tmp_path / "collection"
    with SECTORS[sector](collection, synthetic_verification=True) as service:
        workspace = service.synthetic_workspace
        assert workspace is not None
        task = service.domain.get_task(process, task_id)
        train_csv = tmp_path / "training.csv"
        forecast_csv = tmp_path / "forecast.csv"
        synthetic_frame(task, 80).to_csv(train_csv, index=False)
        synthetic_frame(task, 4, offset=130, include_target=False).to_csv(forecast_csv, index=False)
        scope_args = dict(factory_id=FACTORY, process_id=process, task_id=task_id)
        train_args = dict(**scope_args, csv_path=train_csv)
        prepared = service.prepare_synthetic_training(**train_args)

        trained = service.train_synthetic(prepared)
        assert trained.disposition == "trained"
        run = trained.run
        configuration = run.configuration
        assert [item.family.value for item in configuration.candidates] == [
            "dummy_regressor",
            "ridge",
            "hist_gradient_boosting",
        ]
        assert len(run.results) == 3
        assert all(result.status.value == "succeeded" for result in run.results)
        evaluated = service.evaluate_synthetic(**scope_args, training_run_id=run.training_run_id)
        assert evaluated.evaluation.decision == EvaluationDecision.ACCEPTED

        with (
            patch.object(
                service._core.trainer, "train", side_effect=AssertionError("repeat fit")
            ) as fit,
            patch.object(
                ProtectedFinalEvaluator,
                "_evaluate_owned",
                side_effect=AssertionError("repeat scoring"),
            ) as score,
        ):
            replay = service.train_synthetic(prepared)
            assert replay.disposition == "replayed"
            assert replay.run == run
            assert replay.run.configuration == configuration
            explicit = service.train_synthetic(prepared, configuration=configuration)
            assert explicit.disposition == "replayed"
            assert explicit.run == run

            changed_budget = configuration.model_copy(
                update={
                    "budget": configuration.budget.model_copy(
                        update={
                            "max_training_seconds": configuration.budget.max_training_seconds + 1
                        }
                    )
                }
            )
            baseline, ridge, histogram = configuration.candidates
            changed_parameters = configuration.model_copy(
                update={
                    "candidates": (
                        baseline,
                        ridge.model_copy(
                            update={"parameters": (ModelParameter(name="alpha", value=2.0),)}
                        ),
                        histogram,
                    )
                }
            )
            changed_id = configuration.model_copy(update={"configuration_id": uuid4()})
            for conflict in (changed_budget, changed_parameters, changed_id):
                with pytest.raises(RegistryConflictError, match="Conflicting payload"):
                    service.train_synthetic(prepared, configuration=conflict)

            compatible = service.prepare_synthetic_training(**train_args)
            assert compatible.context.execution_id != prepared.context.execution_id
            reused = service.train_synthetic(compatible)
            assert reused.disposition == "reused"
            assert reused.run == run
            assert (
                service.evaluate_synthetic(
                    **scope_args, training_run_id=run.training_run_id
                ).evaluation
                == evaluated.evaluation
            )

            scope = ModelScope(
                domain=service.domain.domain_id,
                factory_id=FACTORY,
                process=process,
                task_id=task_id,
            )
            version = evaluated.entry.version
            active = service.transition_synthetic(
                ModelTransitionRequest(
                    scope=scope,
                    action=ModelTransitionAction.FIRST_ACTIVATION,
                    target_model_version_id=version.model_version_id,
                    requested_by="energy_replay_regression",
                    reason="Activate accepted synthetic fixture model.",
                )
            )
            assert active.status == ModelStatus.ACTIVE
            reference = active.version.artifact
            with service._core.model_storage.open_verified(
                factory_id=FACTORY, reference=reference
            ) as stream:
                assert (
                    len(read_verified_model_payload(stream, reference=reference))
                    == reference.size_bytes
                )
            predicted = service.predict_synthetic(**scope_args, csv_path=forecast_csv)
            assert predicted.successful_count == 4
            assert predicted.target_unit == "kWh"
            assert predicted.model.model_version_id == version.model_version_id
            with pytest.raises(ValueError, match="No active synthetic Energy model"):
                service.predict_synthetic(
                    factory_id=OTHER_FACTORY,
                    process_id=process,
                    task_id=task_id,
                    csv_path=forecast_csv,
                )

            fit.assert_not_called()
            score.assert_not_called()

        other_factory = service.prepare_synthetic_training(
            **{**train_args, "factory_id": OTHER_FACTORY}
        )
        _, other_process, other_task_id = TASKS[3]
        other_task = service.domain.get_task(other_process, other_task_id)
        other_csv = tmp_path / "other-task.csv"
        synthetic_frame(other_task, 80).to_csv(other_csv, index=False)
        other_scope = service.prepare_synthetic_training(
            factory_id=FACTORY, process_id=other_process, task_id=other_task_id, csv_path=other_csv
        )
        with patch.object(
            service._core.trainer,
            "train",
            side_effect=RuntimeError("fresh scope requires training"),
        ) as fresh:
            for other in (other_factory, other_scope):
                with pytest.raises(RuntimeError, match="fresh scope requires training"):
                    service.train_synthetic(other)
        assert fresh.call_count == 2
        contexts = [
            call.kwargs["authorization"].development_split.context for call in fresh.call_args_list
        ]
        assert (contexts[0].factory_id, contexts[0].task_id) == (OTHER_FACTORY, task_id)
        assert (contexts[1].factory_id, contexts[1].task_id) == (FACTORY, other_task_id)

    assert not workspace.workspace_root.exists()
    assert collection.exists()


def test_food_energy_preserves_default_and_explicit_command_ids(tmp_path: Path) -> None:
    sector, process, task_id = TASKS[2]
    with SECTORS[sector](tmp_path / "collection", synthetic_verification=True) as service:
        task = service.domain.get_task(process, task_id)
        path = tmp_path / "training.csv"
        synthetic_frame(task, 4).to_csv(path, index=False)
        options = dict(factory_id=FACTORY, process_id=process, task_id=task_id, csv_path=path)
        prepared = service.prepare_synthetic_training(**options)
        distinct = service.prepare_synthetic_training(**options)
        explicit = default_synthetic_training_configuration()
        with patch.object(CorePipelineWorkflow, "train", autospec=True) as submit:
            service.train_synthetic(prepared)
            service.train_synthetic(prepared)
            service.train_synthetic(distinct)
            service.train_synthetic(prepared, configuration=explicit)
            service.train_synthetic(prepared, configuration=explicit)

        original, replay, other, caller, caller_retry = [
            call.args[1] for call in submit.call_args_list
        ]
        assert replay == original
        assert other.intent.context.execution_id != original.intent.context.execution_id
        assert other.configuration.configuration_id != original.configuration.configuration_id
        assert {candidate.candidate_id for candidate in other.configuration.candidates}.isdisjoint(
            candidate.candidate_id for candidate in original.configuration.candidates
        )
        assert caller.configuration == explicit
        assert caller_retry == caller
