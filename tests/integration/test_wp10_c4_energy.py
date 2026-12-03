"""Exercise Energy collection, measurement boundaries and Core-backed synthetic operations."""

from datetime import UTC, datetime, timedelta
from time import perf_counter
from unittest.mock import patch
from uuid import UUID

import pandas as pd
import pytest

from taqamind.core.contracts import (
    DatasetPurpose,
    DataType,
    FeatureOrigin,
    FeatureRole,
    PlatformModule,
)
from taqamind.core.interfaces import (
    EvaluationDecision,
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.workflow import DatasetPreparationBlocked
from taqamind.domains.energy import default_synthetic_training_configuration
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.energy_pipeline import FoodBeverageEnergyPipelineService
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from taqamind.domains.iron_manufacturing.energy_pipeline import IronEnergyPipelineService
from taqamind.domains.textile.energy_pipeline import TextileEnergyPipelineService
from tests.domains.food_beverage.conftest import (
    make_synthetic_bakery_dataframe,
    make_synthetic_target_confirmation,
)

FACTORY = UUID("2903fe51-8f2f-4c30-a17a-7f417aaaa081")
OTHER_FACTORY = UUID("2903fe51-8f2f-4c30-a17a-7f417aaaa082")
SECTORS = {
    "food": FoodBeverageEnergyPipelineService,
    "iron": IronEnergyPipelineService,
    "textile": TextileEnergyPipelineService,
}
TASKS = (
    ("food", "bakery", "bakery_energy_regression"),
    ("food", "dairy", "dairy_energy_regression"),
    ("food", "beverage", "beverage_energy_regression"),
    ("iron", "eaf_meltshop", "eaf_electrical_energy_regression"),
    ("iron", "rebar_hot_rolling", "rebar_electrical_energy_regression"),
    ("iron", "scrap_yard_reception", "scrap_yard_electrical_energy_regression"),
    ("textile", "weaving", "weaving_energy_regression"),
    ("textile", "knitting", "knitting_energy_regression"),
)
POWER_FIELDS = ("rated_kw", "machine_rated_power_kw")
DURATION_FIELDS = ("planned_duration_hr", "planned_operating_duration_hr")


def synthetic_frame(task, rows, *, offset=0, include_target=True):
    """Generate deterministic test-only measurements and disjoint temporal groups."""
    contract = task.dataset_contract
    columns = {}
    for feature in contract.features:
        name = feature.name
        if feature.origin == FeatureOrigin.DERIVED:
            continue
        if not feature.required and feature.role != FeatureRole.PREDICTOR:
            continue
        values = []
        for index in range(offset, offset + rows):
            when = datetime(2025, 1, 1, tzinfo=UTC) + timedelta(days=index)
            bounds = feature.constraints
            if feature.data_type == DataType.DATE:
                value = when.date().isoformat()
            elif feature.data_type == DataType.DATETIME:
                value = when.isoformat()
            elif name in contract.grouping_columns:
                value = f"group-{index // 4:04}"
            elif name in contract.business_keys:
                value = f"record-{index:04}"
            elif feature.data_type in {DataType.CATEGORY, DataType.STRING}:
                allowed = bounds.allowed_values if bounds else ()
                value = allowed[index % len(allowed)] if allowed else f"value-{index % 3}"
            elif name in POWER_FIELDS:
                value = 100 + index % 20 * 16
            elif name in DURATION_FIELDS:
                value = 2.0
            elif name == "planned_utilization_pct":
                value = 60.0
            elif feature.data_type in {DataType.FLOAT, DataType.INTEGER}:
                minimum = bounds.minimum if bounds and bounds.minimum is not None else 0
                value = minimum + 1
            else:
                raise AssertionError(f"Unexpected required synthetic feature '{name}'.")
            values.append(value)
        columns[name] = values
    if include_target:
        columns[contract.target.feature.name] = [
            (100 + index % 20 * 16) * 3.5 + index % 2 for index in range(offset, offset + rows)
        ]
    return pd.DataFrame(columns)


def read_preparation(service, result):
    with service._core.dataset_storage.open_verified(
        factory_id=result.context.factory_id, reference=result.artifact.reference
    ) as stream:
        return pd.read_csv(stream)


@pytest.mark.parametrize(("sector", "process", "task_id"), TASKS)
def test_energy_collection_preserves_measurement_origins(tmp_path, sector, process, task_id):
    service = SECTORS[sector](tmp_path / "s")
    task = service.domain.get_task(process, task_id)
    contract = task.dataset_contract
    assert task.module == PlatformModule.ENERGY_EFFICIENCY
    assert contract.target.feature.origin == FeatureOrigin.MEASURED
    assert contract.target.feature.unit == "kWh"
    assert not contract.target.is_confirmed
    feature = contract.column_map["theoretical_nameplate_energy_kwh"]
    assert feature.origin == FeatureOrigin.DERIVED
    measured = contract.target.feature.name
    frame = synthetic_frame(task, 4)
    frame.loc[0, measured] = 0.0
    frame.loc[1, "planned_utilization_pct"] = None
    path = tmp_path / "collection.csv"
    frame.to_csv(path, index=False)
    args = dict(factory_id=FACTORY, process_id=process, task_id=task_id, csv_path=path)
    started = perf_counter()
    prepared = service.prepare_collection(**args)
    elapsed = perf_counter() - started
    assert prepared.context.purpose == DatasetPurpose.RESEARCH
    assert prepared.task == task
    observed = read_preparation(service, prepared)
    assert observed.loc[0, measured] == 0
    assert observed.loc[0, feature.name] == pytest.approx(120.0)
    assert pd.isna(observed.loc[1, feature.name])
    assert pd.isna(observed.loc[1, "planned_utilization_pct"])
    assert observed.loc[2, measured] != observed.loc[2, feature.name]
    frame.drop(columns=["planned_utilization_pct", measured]).to_csv(path, index=False)
    unknown = read_preparation(service, service.prepare_collection(**args))
    assert unknown[feature.name].isna().all()
    assert measured not in unknown or unknown[measured].isna().all()
    with pytest.raises(ValueError, match="collection-only"):
        service.prepare_synthetic_training(**args)
    print("c4_collection", sector, process, len(frame), elapsed)


def test_energy_approval_refuses_apparent_power_and_operational_missing_values(tmp_path):
    sector, process, task_id = TASKS[0]
    service = SECTORS[sector](tmp_path / "s", synthetic_verification=True)
    task = service.domain.get_task(process, task_id)
    frame = synthetic_frame(task, 4)
    power = "machine_rated_power_kw"
    path = tmp_path / "input.csv"
    frame.to_csv(path, index=False)
    args = dict(factory_id=FACTORY, process_id=process, task_id=task_id, csv_path=path)
    for incompatible in ("kWh", "kVA"):
        with pytest.raises(DatasetPreparationBlocked):
            service.prepare_collection(**args, source_units={power: incompatible})
    with pytest.raises(KeyError, match="Unknown task"):
        service.prepare_collection(**dict(args, task_id="unknown_energy"))
    with pytest.raises(ValueError, match="outside the Energy module"):
        service.prepare_collection(**dict(args, task_id="pre_production_waste_kg"))
    for drop_column in (True, False):
        inputs = frame.copy()
        if drop_column:
            inputs = inputs.drop(columns="planned_utilization_pct")
        else:
            inputs.loc[0, "planned_utilization_pct"] = None
        inputs.to_csv(path, index=False)
        with pytest.raises(DatasetPreparationBlocked) as observed:
            service.prepare_synthetic_training(**args)
        assert any(
            issue.code == "REQUIRED_OPERATIONAL_OBSERVATION_MISSING"
            for issue in observed.value.result.report.issues
        )
    frame.loc[0, "planned_utilization_pct"] = 0
    frame.to_csv(path, index=False)
    with pytest.raises(DatasetPreparationBlocked):
        service.prepare_synthetic_training(**args)


def test_energy_collection_keeps_factory_and_task_revisions_separate(tmp_path):
    service = FoodBeverageEnergyPipelineService(tmp_path / "s")
    task = service.domain.get_task("bakery", "bakery_energy_regression")
    path = tmp_path / "same-bytes.csv"
    synthetic_frame(task, 4).to_csv(path, index=False)
    results = [
        service.prepare_collection(
            process_id="bakery", task_id=task.task_id, csv_path=path, factory_id=factory
        )
        for factory in (FACTORY, OTHER_FACTORY)
    ]
    assert results[0].raw.reference.content_sha256 == results[1].raw.reference.content_sha256
    assert results[0].artifact.metadata.revision_id != results[1].artifact.metadata.revision_id
    assert results[0].artifact.metadata.factory_id != results[1].artifact.metadata.factory_id
    assert results[0].context.factory_task_key != results[1].context.factory_task_key


def test_iron_synthetic_training_refuses_post_production_inputs(tmp_path):
    sector, process, task_id = TASKS[3]
    service = SECTORS[sector](tmp_path / "s", synthetic_verification=True)
    task = service.domain.get_task(process, task_id)
    frame = synthetic_frame(task, 4)
    frame["actual_peak_demand_kw"] = 1
    path = tmp_path / "post-production.csv"
    frame.to_csv(path, index=False)
    with pytest.raises(ValueError, match="forbidden post-production"):
        service.prepare_synthetic_training(
            factory_id=FACTORY, process_id=process, task_id=task_id, csv_path=path
        )


@pytest.mark.parametrize("sector, process, task_id", [TASKS[0], TASKS[3]])
def test_synthetic_energy_uses_scoped_training_evaluation_and_prediction(
    tmp_path, sector, process, task_id
):
    root = tmp_path / "s"
    service = SECTORS[sector](root, synthetic_verification=True)
    task = service.domain.get_task(process, task_id)
    if sector == "food":
        waste = FoodBeveragePipeline(storage_config=FoodBeverageStorageConfig(root_dir=root))
        waste_path = tmp_path / "waste.csv"
        make_synthetic_bakery_dataframe(factory_id=FACTORY, n_rows=60, include_target=True).to_csv(
            waste_path, index=False
        )
        waste_cfg = default_synthetic_training_configuration()
        waste_outcome = waste.train_model(
            csv_path=waste_path,
            factory_id=FACTORY,
            process_id=process,
            target_confirmation=make_synthetic_target_confirmation(),
            training_config=waste_cfg.model_copy(update={"candidates": waste_cfg.candidates[:2]}),
        )
        assert waste_outcome.registry_entry.status == ModelStatus.ACTIVE
        waste_before = waste.model_registry.get_active_snapshot(
            scope=waste_outcome.registry_entry.version.scope
        )
        assert waste_before.entry is not None
    path = tmp_path / "training.csv"
    synthetic_frame(task, 80).to_csv(path, index=False)
    args = dict(factory_id=FACTORY, process_id=process, task_id=task_id)
    options = dict(args, csv_path=path)
    base = default_synthetic_training_configuration()
    config = base.model_copy(update={"candidates": base.candidates[:2]})
    started = perf_counter()
    first = service.prepare_synthetic_training(**options)
    preview_seconds = perf_counter() - started
    assert not task.dataset_contract.target.is_confirmed
    assert first.task.dataset_contract.target.is_confirmed
    scope = ModelScope(
        factory_id=FACTORY, domain=service.domain.domain_id, process=process, task_id=task_id
    )
    assert service._core.model_registry.get_active(scope=scope) is None
    started = perf_counter()
    trained = service.train_synthetic(first, configuration=config)
    training_seconds = perf_counter() - started
    assert trained.disposition == "trained"
    ready = service.evaluate_synthetic(**args, training_run_id=trained.run.training_run_id)
    assert ready.evaluation.decision == EvaluationDecision.ACCEPTED
    active = service.transition_synthetic(
        ModelTransitionRequest(
            scope=scope,
            target_model_version_id=ready.entry.version.model_version_id,
            action=ModelTransitionAction.FIRST_ACTIVATION,
            requested_by="synthetic",
            reason="Activate controlled verification candidate",
        )
    )
    assert active.status == ModelStatus.ACTIVE
    assert active.version.contract_sha256 == calculate_contract_fingerprint(
        first.task.dataset_contract
    )
    assert active.version.contract_sha256 != calculate_contract_fingerprint(task.dataset_contract)
    industrial_store = SECTORS[sector](root)
    assert industrial_store._core.model_registry.get_active(scope=scope) is None
    if sector == "food":
        assert (
            waste.model_registry.get_active_snapshot(scope=waste_before.entry.version.scope)
            == waste_before
        )
        assert active.version.model_version_id != waste_before.entry.version.model_version_id
        waste_prediction_path = tmp_path / "waste-prediction.csv"
        make_synthetic_bakery_dataframe(
            factory_id=FACTORY, n_rows=4, include_target=False, batch_offset=700
        ).to_csv(waste_prediction_path, index=False)
        waste_prediction = waste.predict(
            csv_path=waste_prediction_path, factory_id=FACTORY, process_id=process
        )
        assert (
            waste_prediction.model.model_version_id == waste_before.entry.version.model_version_id
        )
        assert waste_prediction.context.task_id == waste_before.entry.version.scope.task_id
    future = tmp_path / "prediction.csv"
    synthetic_frame(task, 4, offset=100, include_target=False).to_csv(future, index=False)
    with patch.object(
        service._core.trainer, "train", side_effect=AssertionError("Unintended training")
    ) as spy:
        started = perf_counter()
        replay = service.train_synthetic(first, configuration=config)
        replay_seconds = perf_counter() - started
        assert replay.disposition == "replayed" and replay.run == trained.run
        assert (
            service.evaluate_synthetic(
                **args, training_run_id=trained.run.training_run_id
            ).evaluation
            == ready.evaluation
        )
        new = service.prepare_synthetic_training(**options)
        started = perf_counter()
        reused = service.train_synthetic(new, configuration=config)
        reuse_seconds = perf_counter() - started
        assert reused.disposition == "reused" and reused.run == trained.run
        started = perf_counter()
        predicted = service.predict_synthetic(**dict(args, csv_path=future))
        repeated = service.predict_synthetic(**dict(args, csv_path=future))
        prediction_seconds = perf_counter() - started
        assert predicted.successful_count == repeated.successful_count == 4
        assert predicted.model.model_version_id == active.version.model_version_id
        assert predicted.context.task_id == task_id
        assert all(row.observation_id for row in predicted.predictions)
        assert predicted.prediction_id != repeated.prediction_id
        labeled = synthetic_frame(task, 4, offset=100)
        labeled.to_csv(future, index=False)
        with pytest.raises(ValueError, match="must not include the target"):
            service.predict_synthetic(**dict(args, csv_path=future))
        with pytest.raises(ValueError, match="No active synthetic Energy model"):
            service.predict_synthetic(**dict(args, factory_id=OTHER_FACTORY, csv_path=future))
        spy.assert_not_called()
    print(
        "c4_synthetic",
        sector,
        process,
        80,
        preview_seconds,
        training_seconds,
        replay_seconds,
        reuse_seconds,
        prediction_seconds,
        0,
    )


def test_accepted_textile_waste_fingerprint_transcription(tmp_path):
    domain = TextileEnergyPipelineService(tmp_path / "s").domain
    (task,) = domain.get_process("knitting").get_tasks_by_module(PlatformModule.WASTE_MANAGEMENT)
    assert calculate_contract_fingerprint(task.dataset_contract) == (
        "ddcc82b1d5cf59728759b0d1b607bd9ddd17e14ea6ee9012df25d08aa1f2eb84"
    )
