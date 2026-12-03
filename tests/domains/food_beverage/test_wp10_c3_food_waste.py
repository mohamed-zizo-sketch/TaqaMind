"""Verify the Food Waste facade and authority wiring across the three accepted tasks."""

from datetime import UTC, datetime, timedelta
from time import perf_counter
from unittest.mock import patch

import pandas as pd
import pytest

from taqamind.core.contracts import DatasetPurpose
from taqamind.core.interfaces import (
    AcceptancePolicy,
    EvaluationDecision,
    ModelStatus,
    RecordScope,
    RecordUsageRole,
    TrainingMode,
)
from taqamind.core.interfaces.dataset_registry import RegistryConflictError
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint
from taqamind.core.mapping.unit_conversion import (
    IncompatibleUnitError,
    UnitConverter,
    UnknownUnitError,
)
from taqamind.domains.food_beverage.domain import make_synthetic_target_confirmation
from taqamind.domains.food_beverage.pipeline import default_training_configuration
from tests.domains.food_beverage.conftest import FACTORY_A

FINGERPRINTS = {
    "bakery": "3058a11c5102092f9e00e93ffb0fcc06b1db65599760936d36ff8a69ac4e4f05",
    "dairy": "9d7fc326da4046e55f5bd39e571edb153653025c0c595d6a98b4e63f55adda33",
    "beverage": "80a53c9a62a15e7cfcace6ba876b8a306b0cbf39786dc6350e262b5c0cc70003",
}


def synthetic_csv(directory, process, offset, rows=60, *, coefficient=0.035, training=True):
    denominator = "planned_batch_volume_l" if process == "beverage" else "planned_batch_quantity_kg"
    target = "waste_quantity_l" if process == "beverage" else "waste_quantity_kg"
    out = []
    for index in range(rows):
        quantity = 500 + (index * 97 % 1400)
        row = {
            "factory_id": str(FACTORY_A),
            "batch_id": f"{process}-{offset + index}",
            "production_timestamp": (
                datetime(2025, 1, 1, tzinfo=UTC) + timedelta(hours=offset + index)
            ).isoformat(),
            "production_line_id": f"LINE-{index % 2}",
            "product_category": f"SKU-{index % 3}",
            denominator: quantity,
            "planned_processing_temp_c": 186 if process == "bakery" else 78,
            "planned_processing_duration_min": 30 + index % 5,
        }
        if process == "bakery":
            row.update(planned_raw_material_kg=quantity * 1.12, planned_shift="morning")
        if process == "beverage":
            row["target_ph_level"] = 4.2
        if training:
            row[target] = quantity * coefficient + index % 2
        out.append(row)
    path = directory / f"{process}-{offset}.csv"
    pd.DataFrame(out).to_csv(path, index=False)
    return path


def configuration():
    accepted = default_training_configuration()
    return accepted.model_copy(update={"candidates": accepted.candidates[:2]})


@pytest.mark.parametrize("process", ["bakery", "dairy", "beverage"])
def test_food_waste_core_authority_prepares_trains_replays_reuses_and_predicts(
    tmp_pipeline, tmp_path, process
):
    pipe = tmp_pipeline
    assert calculate_contract_fingerprint(pipe.get_contract(process)) == FINGERPRINTS[process]
    confirm = make_synthetic_target_confirmation()
    policy = AcceptancePolicy(
        minimum_improvement_pct=1.0, justification="Synthetic Waste contract check"
    )
    options = dict(factory_id=FACTORY_A, process_id=process, target_confirmation=confirm)
    train_path = synthetic_csv(tmp_path, process, 0)
    started = perf_counter()
    prepared = pipe.prepare_dataset(csv_path=train_path, purpose=DatasetPurpose.TRAINING, **options)
    preparation_time = perf_counter() - started
    cfg = configuration()
    started = perf_counter()
    first = pipe.train_prepared(prepared, training_config=cfg, acceptance_policy=policy)
    initial_time = perf_counter() - started
    assert first.evaluation.decision == EvaluationDecision.ACCEPTED
    assert first.registry_entry.status == ModelStatus.ACTIVE
    protected_scope = RecordScope(
        factory_id=FACTORY_A,
        domain=prepared.contract.domain,
        process=process,
        dataset_id=prepared.contract.dataset_id,
        identity_namespace="production_record",
    )
    usage = pipe._services.usage_registry
    protected = tuple(first.split_manifest.test.record_ids)
    history = usage.get_history(scope=protected_scope, record_ids=protected)
    assert len([u for u in history if u.role == RecordUsageRole.PROTECTED_TEST]) == len(protected)
    future = synthetic_csv(tmp_path, process, 500, rows=4, training=False)
    timings = {}
    with patch.object(pipe.trainer, "train", side_effect=AssertionError("unexpected fit")) as spy:
        started = perf_counter()
        replay = pipe.train_prepared(prepared, training_config=cfg, acceptance_policy=policy)
        timings["exact_replay_s"] = perf_counter() - started
        started = perf_counter()
        reuse = pipe.train_model(
            csv_path=train_path, training_config=cfg, acceptance_policy=policy, **options
        )
        timings["compatible_reuse_s"] = perf_counter() - started
        assert replay.reused_existing and reuse.reused_existing
        assert first.training_run == replay.training_run == reuse.training_run
        assert first.evaluation == replay.evaluation == reuse.evaluation
        with pytest.raises(RegistryConflictError, match="execution|Execution"):
            pipe.train_prepared(
                prepared,
                training_config=cfg.model_copy(update={"random_seed": 99}),
                acceptance_policy=policy,
            )
        assert (
            first.registry_entry.version
            == replay.registry_entry.version
            == reuse.registry_entry.version
        )
        assert usage.get_history(scope=protected_scope, record_ids=protected) == history
        observations = []
        for label in ("prediction_1_s", "prediction_2_s"):
            started = perf_counter()
            batch = pipe.predict(csv_path=future, factory_id=FACTORY_A, process_id=process)
            timings[label] = perf_counter() - started
            assert batch.successful_count == 4
            assert batch.model.model_version_id == first.registry_entry.version.model_version_id
            assert all(
                p.derived_rate is not None and p.observation_id is not None
                for p in batch.predictions
            )
            observations.append(batch)
        assert observations[0].prediction_id != observations[1].prediction_id
        assert [p.predicted_value for p in observations[0].predictions] == [
            p.predicted_value for p in observations[1].predictions
        ]
        assert {p.observation_id for p in observations[0].predictions}.isdisjoint(
            p.observation_id for p in observations[1].predictions
        )
        spy.assert_not_called()
    print(
        process,
        dict(
            rows=60,
            forecast_rows=4,
            preparation_s=preparation_time,
            initial_training_and_final_evaluation_s=initial_time,
            **timings,
            unexpected_fits=0,
        ),
    )


def test_food_retraining_governed_promotion_and_rollback(tmp_pipeline, tmp_path):
    pipe = tmp_pipeline
    process = "bakery"
    cfg = configuration()
    conf = make_synthetic_target_confirmation()

    def train(offset, coefficient, intent, threshold):
        policy = AcceptancePolicy(
            minimum_improvement_pct=threshold, justification="Synthetic lifecycle"
        )
        return pipe.train_model(
            csv_path=synthetic_csv(tmp_path, process, offset, coefficient=coefficient),
            factory_id=FACTORY_A,
            process_id=process,
            target_confirmation=conf,
            training_config=cfg,
            acceptance_policy=policy,
            intent=intent,
        )

    first = train(0, 0.015, TrainingMode.INITIAL, 1.0)
    rejected = train(200, 0.05, TrainingMode.RETRAINING, 99.99)
    assert rejected.evaluation.decision == EvaluationDecision.REJECTED
    assert rejected.registry_entry.status == ModelStatus.REJECTED
    challenger = train(400, 0.085, TrainingMode.RETRAINING, 1.0)
    assert challenger.registry_entry.status == ModelStatus.VALIDATED
    scope = first.registry_entry.version.scope
    active = pipe.model_registry.get_active_snapshot(scope=scope)
    assert active.entry.version == first.registry_entry.version
    assert (
        challenger.evaluation.evidence.active.model_version_id
        == first.registry_entry.version.model_version_id
    )
    with pytest.raises(ValueError, match="Caller-supplied active_model_mae"):
        pipe.promote_model(
            factory_id=FACTORY_A,
            process_id=process,
            challenger_result=challenger,
            active_model_mae=1e9,
        )
    assert pipe.model_registry.get_active_snapshot(scope=scope) == active
    promoted = pipe.promote_model(
        factory_id=FACTORY_A, process_id=process, challenger_result=challenger
    )
    assert promoted.status == ModelStatus.ACTIVE
    assert (
        pipe.model_registry.get_active_snapshot(scope=scope).active_generation
        == active.active_generation + 1
    )
    rollback = pipe.rollback_model(
        factory_id=FACTORY_A,
        process_id=process,
        model_version_id=first.registry_entry.version.model_version_id,
        requested_by="regression",
        reason="Rollback to previously verified Waste version",
    )
    assert rollback.version == first.registry_entry.version


def test_food_physical_units_are_scoped():
    base = UnitConverter()
    food = UnitConverter(food_measurements=True)
    assert base.rules_sha256() == "982e8f62bc8050218a590e970027039b5da7725d277bd89db575fa0b8cf1db8a"
    with pytest.raises(UnknownUnitError):
        base.resolve(source_unit="hL", canonical_unit="L")
    assert food.resolve(source_unit="hL", canonical_unit="L").scale == 100
    assert food.resolve(source_unit="ton", canonical_unit="kg").scale == 1000
    assert food.resolve(source_unit="C", canonical_unit="degC").is_identity
    with pytest.raises(IncompatibleUnitError):
        food.resolve(source_unit="kg", canonical_unit="L")
