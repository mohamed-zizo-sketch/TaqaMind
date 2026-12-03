"""Bounded C4 residual authority probes and D residual closure tests."""

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

import taqamind.core.workflow as workflow_module
from taqamind.core.contracts import (
    ConfirmationStatus,
    TargetConfirmation,
)
from taqamind.core.interfaces import (
    AcceptancePolicy,
    DataAccessDeniedError,
    EvaluationDecision,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
    TrainingMode,
)
from taqamind.core.interfaces.data_access import validate_active_model_access
from taqamind.core.interfaces.model_registry import build_promotion_comparison_from_evaluation
from taqamind.core.interfaces.preparation_identity import build_preparation_descriptor
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.validation import ContractSemanticValidator
from taqamind.core.workflow import DatasetPreparationBlocked
from taqamind.domains.energy import (
    SyntheticFixtureProvenance,
    SyntheticWorkspaceInfo,
    default_synthetic_training_configuration,
)
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.energy_pipeline import FoodBeverageEnergyPipelineService
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from taqamind.domains.iron_manufacturing.energy_pipeline import IronEnergyPipelineService
from tests.domains.food_beverage.conftest import (
    make_synthetic_bakery_dataframe,
    make_synthetic_target_confirmation,
)
from tests.integration.test_wp10_c4_energy import (
    FACTORY,
    SECTORS,
    TASKS,
    read_preparation,
    synthetic_frame,
)


@pytest.mark.parametrize("factory", [FoodBeverageEnergyPipelineService, IronEnergyPipelineService])
def test_synthetic_core_is_not_the_caller_selected_collection_store(tmp_path, factory):
    root = tmp_path / "collection"
    collection = factory(root)
    first = factory(root, synthetic_verification=True)
    second = factory(root, synthetic_verification=True)
    assert Path(first._core.root_dir).resolve() != Path(collection._core.root_dir).resolve()
    assert Path(first._core.root_dir).resolve() != Path(second._core.root_dir).resolve()
    first.close_synthetic_workspace()
    second.close_synthetic_workspace()


def test_energy_descriptor_binds_observation_and_transforms(tmp_path):
    service = IronEnergyPipelineService(tmp_path / "collection")
    first = service._services("eaf_meltshop")
    repeated = service._services("eaf_meltshop")
    other = service._services("rebar_hot_rolling")
    assert first.validator.preparation_descriptor().policy["required_operational_observations"] == (
        "planned_utilization_pct",
    )
    assert build_preparation_descriptor(first) == build_preparation_descriptor(repeated)
    assert build_preparation_descriptor(first) != build_preparation_descriptor(other)


def test_synthetic_workspace_metadata_provenance_and_safe_disposal(tmp_path: Path) -> None:
    """C4-R01: Ephemeral workspace, declared provenance, restart boundary, and safe close."""
    root = tmp_path / "collection"
    collection = IronEnergyPipelineService(root)
    assert collection.synthetic_workspace is None
    assert not collection.close_synthetic_workspace()

    unconfirmed = TargetConfirmation(status=ConfirmationStatus.UNCONFIRMED)
    with pytest.raises(ValueError, match="CONFIRMED"):
        from taqamind.domains.energy import EnergyPipelineService

        EnergyPipelineService(
            core=collection._core,
            domain=collection.domain,
            measurement_profile="iron",
            derived_specs=collection._specs,
            forbidden_prediction_columns=collection._forbidden_prediction_columns,
            synthetic_confirmation=unconfirmed,
        )

    sector, process, task_id = TASKS[3]
    task = collection.domain.get_task(process, task_id)
    csv_path = tmp_path / "eaf.csv"
    synthetic_frame(task, 24).to_csv(csv_path, index=False)

    collected = collection.prepare_collection(
        process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
    )
    assert collected.fixture_provenance is None

    with IronEnergyPipelineService(root, synthetic_verification=True) as synth_a:
        ws = synth_a.synthetic_workspace
        assert isinstance(ws, SyntheticWorkspaceInfo)
        assert ws.ephemeral is True
        assert ws.restart_recoverable is False
        assert ws.domain_id == "iron_manufacturing"
        assert ws.measurement_profile == "iron"
        assert ws.parent_collection_root.resolve() == root.resolve()
        assert ws.workspace_root.resolve() != root.resolve()
        assert ws.workspace_root.exists()

        with pytest.raises(ValueError, match="non-blank origin"):
            synth_a.prepare_synthetic_training(
                process_id=process,
                task_id=task_id,
                csv_path=csv_path,
                factory_id=FACTORY,
                fixture_origin="   ",
            )

        prepared_a = synth_a.prepare_synthetic_training(
            process_id=process,
            task_id=task_id,
            csv_path=csv_path,
            factory_id=FACTORY,
            fixture_origin="synthetic_fixture_audit",
            fixture_id="eaf-fixture-01",
        )
        prov = prepared_a.fixture_provenance
        assert isinstance(prov, SyntheticFixtureProvenance)
        assert prov.origin_declaration == "synthetic_fixture_audit"
        assert prov.fixture_id == "eaf-fixture-01"
        assert prov.content_sha256 == prepared_a.raw.reference.content_sha256
        assert prov.workspace_id == ws.workspace_id
        assert prov.confirmation_status == ConfirmationStatus.CONFIRMED
        assert "do not prove synthetic origin" in prov.disclaimer
        assert "not restart-recoverable" in prov.disclaimer

        # Separate instance represents a fresh restart: clean store and refuses foreign fixture.
        with IronEnergyPipelineService(root, synthetic_verification=True) as synth_b:
            assert synth_b.synthetic_workspace is not None
            assert synth_b.synthetic_workspace.workspace_id != ws.workspace_id
            scope = ModelScope(
                factory_id=FACTORY, domain="iron_manufacturing", process=process, task_id=task_id
            )
            assert synth_b._core.model_registry.list_versions(scope=scope) == ()
            with pytest.raises(ValueError, match="different workspace"):
                synth_b.train_synthetic(prepared_a)

        workspace_dir = ws.workspace_root

    # Exiting context closes ephemeral workspace cleanly while preserving ordinary collection store.
    assert not workspace_dir.exists()
    assert root.exists()
    assert not synth_a.close_synthetic_workspace()
    with pytest.raises(ValueError, match="closed and is not restart-recoverable"):
        synth_a.prepare_synthetic_training(
            process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
        )
    # Ordinary collection remains unaffected and operational on collection store.
    collected_after = collection.prepare_collection(
        process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
    )
    assert (
        collected_after.artifact.reference.content_sha256
        == collected.artifact.reference.content_sha256
    )


@pytest.mark.parametrize(("sector", "process", "task_id"), [TASKS[1], TASKS[4]])
def test_energy_synthetic_retraining_promotion_rollback_and_waste_isolation(
    tmp_path: Path, sector: str, process: str, task_id: str
) -> None:
    """C4-R02: Energy retraining, promotion, rollback, prediction continuity & Waste isolation."""
    root = tmp_path / f"store_{sector}_{process}"
    collection = SECTORS[sector](root)
    with SECTORS[sector](root, synthetic_verification=True) as service:
        task = service.domain.get_task(process, task_id)
        scope = ModelScope(
            factory_id=FACTORY, domain=service.domain.domain_id, process=process, task_id=task_id
        )
        base_cfg = default_synthetic_training_configuration()
        challenger_cfg = base_cfg.model_copy(update={"candidates": base_cfg.candidates[:2]})
        policy = AcceptancePolicy(
            minimum_improvement_pct=1.0,
            justification="Challenger Ridge must beat Dummy baseline.",
            created_at=datetime(2026, 1, 1, tzinfo=UTC),
        )

        # Food cross-module check: Waste model stays untouched during Energy lifecycle.
        waste_pipe = None
        waste_before = None
        if sector == "food":
            waste_pipe = FoodBeveragePipeline(
                storage_config=FoodBeverageStorageConfig(root_dir=root)
            )
            waste_csv = tmp_path / "waste-bakery.csv"
            make_synthetic_bakery_dataframe(
                factory_id=FACTORY, n_rows=60, include_target=True
            ).to_csv(waste_csv, index=False)
            waste_out = waste_pipe.train_model(
                csv_path=waste_csv,
                factory_id=FACTORY,
                process_id="bakery",
                target_confirmation=make_synthetic_target_confirmation(),
                training_config=challenger_cfg,
            )
            waste_before = waste_pipe.model_registry.get_active_snapshot(
                scope=waste_out.registry_entry.version.scope
            )

        train_csv = tmp_path / f"{process}_v1.csv"
        synthetic_frame(task, 80, offset=0).to_csv(train_csv, index=False)
        prep_v1 = service.prepare_synthetic_training(
            process_id=process, task_id=task_id, csv_path=train_csv, factory_id=FACTORY
        )
        run_v1 = service.train_synthetic(prep_v1, configuration=challenger_cfg, policy=policy)
        eval_v1 = service.evaluate_synthetic(
            factory_id=FACTORY,
            process_id=process,
            task_id=task_id,
            training_run_id=run_v1.run.training_run_id,
        )
        assert eval_v1.evaluation.decision == EvaluationDecision.ACCEPTED
        entry_v1 = service.transition_synthetic(
            ModelTransitionRequest(
                scope=scope,
                target_model_version_id=eval_v1.entry.version.model_version_id,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                requested_by="d-residual-qa",
                reason="Activate initial baseline Energy model",
            )
        )
        v1_id = entry_v1.version.model_version_id
        assert entry_v1.status == ModelStatus.ACTIVE

        pred_csv = tmp_path / f"{process}_future.csv"
        synthetic_frame(task, 4, offset=200, include_target=False).to_csv(pred_csv, index=False)
        pred_v1 = service.predict_synthetic(
            process_id=process, task_id=task_id, csv_path=pred_csv, factory_id=FACTORY
        )
        assert pred_v1.model.model_version_id == v1_id

        # Retrain on shifted rows with Ridge challenger enabled, then promote and inspect v2.
        retrain_csv = tmp_path / f"{process}_v2.csv"
        retrain_df = synthetic_frame(task, 80, offset=300)
        retrain_df[task.dataset_contract.target.feature.name] *= 3
        retrain_df.to_csv(retrain_csv, index=False)
        prep_v2 = service.prepare_synthetic_training(
            process_id=process, task_id=task_id, csv_path=retrain_csv, factory_id=FACTORY
        )
        run_v2 = service.train_synthetic(
            prep_v2,
            configuration=challenger_cfg,
            policy=policy,
            mode=TrainingMode.RETRAINING,
        )
        assert run_v2.disposition == "trained"
        assert (
            service._core.model_registry.get_active(scope=scope).version.model_version_id == v1_id
        )
        eval_v2 = service.evaluate_synthetic(
            factory_id=FACTORY,
            process_id=process,
            task_id=task_id,
            training_run_id=run_v2.run.training_run_id,
        )
        assert eval_v2.entry.version.previous_model_version_id == v1_id
        assert eval_v2.evaluation.decision == EvaluationDecision.ACCEPTED
        comparison = build_promotion_comparison_from_evaluation(
            scope=scope,
            active_model_version_id=v1_id,
            challenger_model_version_id=eval_v2.entry.version.model_version_id,
            evaluation=eval_v2.evaluation,
        )
        entry_v2 = service.transition_synthetic(
            ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.PROMOTION,
                target_model_version_id=eval_v2.entry.version.model_version_id,
                expected_active_model_version_id=v1_id,
                comparison=comparison,
                requested_by="d-residual-qa",
                reason="Promote winning Energy challenger",
            )
        )
        v2_id = entry_v2.version.model_version_id
        assert entry_v2.status == ModelStatus.ACTIVE
        pred_v2 = service.predict_synthetic(
            process_id=process, task_id=task_id, csv_path=pred_csv, factory_id=FACTORY
        )
        assert pred_v2.model.model_version_id == v2_id

        # Rollback from v2 back to v1 and check active access authority + continuity.
        rolled_back = service.transition_synthetic(
            ModelTransitionRequest(
                scope=scope,
                action=ModelTransitionAction.ROLLBACK,
                target_model_version_id=v1_id,
                expected_active_model_version_id=v2_id,
                requested_by="d-residual-qa",
                reason="Rollback Energy model to verified v1 baseline",
            )
        )
        assert rolled_back.status == ModelStatus.ACTIVE
        assert rolled_back.version.model_version_id == v1_id
        assert rolled_back.version.contract_sha256 == calculate_contract_fingerprint(
            prep_v1.task.dataset_contract
        )
        pred_after_rb = service.predict_synthetic(
            process_id=process, task_id=task_id, csv_path=pred_csv, factory_id=FACTORY
        )
        assert pred_after_rb.model.model_version_id == v1_id
        assert [p.predicted_value for p in pred_after_rb.predictions] == pytest.approx(
            [p.predicted_value for p in pred_v1.predictions], rel=1e-12, abs=1e-12
        )

        # Retired v2 entry must fail validate_active_model_access.
        retired_v2 = service._core.model_registry.get(scope=scope, model_version_id=v2_id)
        with pytest.raises(DataAccessDeniedError, match="active registered model"):
            validate_active_model_access(
                context=pred_after_rb.context.model_copy(update={"model_version_id": v2_id}),
                entry=retired_v2,
                contract=prep_v2.task.dataset_contract,
            )

        assert collection._core.model_registry.get_active(scope=scope) is None
        if waste_pipe is not None and waste_before is not None:
            assert (
                waste_pipe.model_registry.get_active_snapshot(
                    scope=waste_before.entry.version.scope
                )
                == waste_before
            )


def test_energy_cutoff_unit_aliases_missing_util_and_prep_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4-R03: Post-production cutoff, source units, missing utilization, and prep mismatch."""
    sector, process, task_id = TASKS[0]
    collection_root = tmp_path / "s"
    collection = SECTORS[sector](collection_root)
    with SECTORS[sector](collection_root, synthetic_verification=True) as service:
        task = service.domain.get_task(process, task_id)
        scope = ModelScope(
            factory_id=FACTORY, domain=service.domain.domain_id, process=process, task_id=task_id
        )
        base_cfg = default_synthetic_training_configuration()
        cfg = base_cfg.model_copy(update={"candidates": base_cfg.candidates[:2]})
        train_csv = tmp_path / "train.csv"
        synthetic_frame(task, 80).to_csv(train_csv, index=False)
        prep = service.prepare_synthetic_training(
            process_id=process,
            task_id=task_id,
            csv_path=train_csv,
            factory_id=FACTORY,
            source_units={
                "machine_rated_power_kw": "kW",
                "planned_operating_duration_hr": "hr",
            },
        )
        run = service.train_synthetic(prep, configuration=cfg)
        ready = service.evaluate_synthetic(
            factory_id=FACTORY,
            process_id=process,
            task_id=task_id,
            training_run_id=run.run.training_run_id,
        )
        service.transition_synthetic(
            ModelTransitionRequest(
                scope=scope,
                target_model_version_id=ready.entry.version.model_version_id,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                requested_by="d-residual-qa",
                reason="Activate Food bakery synthetic Energy model",
            )
        )

        # Collection preserves missing utilization as NaN, while synthetic training blocks it.
        missing_util = synthetic_frame(task, 4)
        missing_util.loc[0, "planned_utilization_pct"] = None
        missing_csv = tmp_path / "missing-util.csv"
        missing_util.to_csv(missing_csv, index=False)
        collected = service.prepare_collection(
            process_id=process, task_id=task_id, csv_path=missing_csv, factory_id=FACTORY
        )
        assert pd.isna(
            read_preparation(collection, collected).loc[0, "theoretical_nameplate_energy_kwh"]
        )
        with pytest.raises(DatasetPreparationBlocked) as exc_info:
            service.prepare_synthetic_training(
                process_id=process, task_id=task_id, csv_path=missing_csv, factory_id=FACTORY
            )
        assert any(
            issue.code == "REQUIRED_OPERATIONAL_OBSERVATION_MISSING"
            for issue in exc_info.value.result.report.issues
        )

        # Prediction with explicit compatible unit approvals succeeds.
        future = synthetic_frame(task, 4, offset=200, include_target=False)
        pred_csv = tmp_path / "pred.csv"
        future.to_csv(pred_csv, index=False)
        pred_ok = service.predict_synthetic(
            process_id=process,
            task_id=task_id,
            csv_path=pred_csv,
            factory_id=FACTORY,
            source_units={
                "machine_rated_power_kw": "kW",
                "planned_operating_duration_hr": "hr",
            },
        )
        assert pred_ok.successful_count == 4

        # Prediction containing post-cutoff column fails (reject_post_cutoff=True).
        post_cutoff = future.copy()
        post_cutoff["actual_operating_duration_hr"] = 2.0
        post_cutoff_csv = tmp_path / "post-cutoff.csv"
        post_cutoff.to_csv(post_cutoff_csv, index=False)
        with pytest.raises(ValueError, match="post-production"):
            service.predict_synthetic(
                process_id=process,
                task_id=task_id,
                csv_path=post_cutoff_csv,
                factory_id=FACTORY,
            )

        # Mutated preparation validator fails PREDICTION_PREPARATION_INCOMPATIBLE.
        orig_services = service._services

        def drifted_services(process_id: str, *, collection: bool = False):
            composed = orig_services(process_id, collection=collection)
            return replace(
                composed,
                validator=ContractSemanticValidator(
                    composed.dataset_storage,
                    resource_policy=composed.internal_csv_policy,
                    required_observations=(),
                ),
            )

        with monkeypatch.context() as mp:
            mp.setattr(service, "_services", drifted_services)
            with pytest.raises(DataAccessDeniedError, match="PREDICTION_PREPARATION_INCOMPATIBLE"):
                service.predict_synthetic(
                    process_id=process, task_id=task_id, csv_path=pred_csv, factory_id=FACTORY
                )


def test_energy_interrupted_preview_recovery_and_in_instance_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """C4-R03: Interrupted synthetic Energy preview recovers and reuses within instance."""
    sector, process, task_id = TASKS[3]
    with SECTORS[sector](tmp_path / "s", synthetic_verification=True) as service:
        task = service.domain.get_task(process, task_id)
        train_csv = tmp_path / "eaf-recovery.csv"
        synthetic_frame(task, 80).to_csv(train_csv, index=False)
        base_cfg = default_synthetic_training_configuration()
        cfg = base_cfg.model_copy(update={"candidates": base_cfg.candidates[:2]})

        baseline = service.prepare_synthetic_training(
            process_id=process, task_id=task_id, csv_path=train_csv, factory_id=FACTORY
        )
        atomic_orig = workflow_module.atomic_write_text

        def fail_on_request(destination: Path, contents: str) -> None:
            if destination.suffix == ".request":
                raise OSError("Simulated interruption after prep descriptor write")
            return atomic_orig(destination, contents)

        with monkeypatch.context() as mp:
            mp.setattr(workflow_module, "atomic_write_text", fail_on_request)
            with pytest.raises(OSError, match="Simulated interruption"):
                service.prepare_synthetic_training(
                    process_id=process, task_id=task_id, csv_path=train_csv, factory_id=FACTORY
                )

        assert list(service._core.root_dir.rglob("*.prep.json"))
        recovered = service.prepare_synthetic_training(
            process_id=process, task_id=task_id, csv_path=train_csv, factory_id=FACTORY
        )
        assert (
            recovered.artifact.reference.content_sha256
            == baseline.artifact.reference.content_sha256
        )
        trained = service.train_synthetic(recovered, configuration=cfg)
        assert trained.disposition == "trained"
        with patch.object(
            service._core.trainer, "train", side_effect=AssertionError("Must reuse without fit")
        ) as spy:
            reused = service.train_synthetic(baseline, configuration=cfg)
            assert reused.disposition == "reused"
            assert reused.run == trained.run
            spy.assert_not_called()


def test_synthetic_workspace_failed_disposal_closes_access_and_retries_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """WP10-D-R02: Failed/partial workspace cleanup blocks execution and retries safely."""
    import taqamind.domains.energy as energy_module

    collection_root = tmp_path / "collection"
    collection = IronEnergyPipelineService(collection_root)
    sector, process, task_id = TASKS[3]
    task = collection.domain.get_task(process, task_id)
    csv_path = tmp_path / "eaf-lock.csv"
    synthetic_frame(task, 16).to_csv(csv_path, index=False)
    collected = collection.prepare_collection(
        process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
    )

    service = IronEnergyPipelineService(collection_root, synthetic_verification=True)
    ws = service.synthetic_workspace
    assert ws is not None
    prepared = service.prepare_synthetic_training(
        process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
    )
    assert ws.workspace_root.exists()

    orig_rmtree = energy_module.rmtree
    attempts = {"count": 0}

    def failing_rmtree(path: Path, *args: object, **kwargs: object) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            # Simulate partial deletion leaving the workspace root on disk.
            raise PermissionError("Simulated locked file preventing workspace cleanup")
        orig_rmtree(path, *args, **kwargs)

    with monkeypatch.context() as mp:
        mp.setattr(energy_module, "rmtree", failing_rmtree)
        with pytest.raises(PermissionError, match="Simulated locked file"):
            service.close_synthetic_workspace()

        assert attempts["count"] == 1
        assert ws.workspace_root.exists()
        with pytest.raises(ValueError, match="closed and is not restart-recoverable"):
            service.prepare_synthetic_training(
                process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
            )
        with pytest.raises(ValueError, match="closed and is not restart-recoverable"):
            service.train_synthetic(prepared)

        # Retry after lock release completes cleanup, preserves collection, and stays idempotent.
        assert service.close_synthetic_workspace() is True
        assert attempts["count"] == 2
        assert not ws.workspace_root.exists()
        assert service.close_synthetic_workspace() is False
        assert attempts["count"] == 2

    assert collection_root.exists()
    collected_after = collection.prepare_collection(
        process_id=process, task_id=task_id, csv_path=csv_path, factory_id=FACTORY
    )
    assert (
        collected_after.artifact.reference.content_sha256
        == collected.artifact.reference.content_sha256
    )
