"""Producer-side BA reads of real Shared ML synthetic prediction results."""

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from taqamind.analytics.contracts import ResultAvailability, ValueOrigin
from taqamind.analytics.energy_tariff import EnergyChargeBasis, TariffSchedule, TariffScheduleBook
from taqamind.analytics.financial import EffectivePriceBook, EffectivePriceSpec, PriceBasisKind
from taqamind.analytics.prediction_consumer import IssuedPrediction, PredictionConsumer
from taqamind.core.interfaces import (
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.domains.energy import default_synthetic_training_configuration
from taqamind.domains.food_beverage.config import FoodBeverageStorageConfig
from taqamind.domains.food_beverage.energy_pipeline import FoodBeverageEnergyPipelineService
from taqamind.domains.food_beverage.pipeline import FoodBeveragePipeline
from tests.domains.food_beverage.conftest import make_synthetic_target_confirmation
from tests.domains.food_beverage.test_wp10_c3_food_waste import configuration, synthetic_csv
from tests.integration.test_wp10_c4_energy import FACTORY, synthetic_frame

START = datetime(2026, 1, 1, tzinfo=UTC)
END = datetime(2027, 1, 1, tzinfo=UTC)


def test_waste_prediction_valuation_is_indicative_and_scope_bound(tmp_path: Path) -> None:
    pipeline = FoodBeveragePipeline(
        storage_config=FoodBeverageStorageConfig(root_dir=tmp_path / "s")
    )
    options = dict(
        factory_id=FACTORY,
        process_id="bakery",
        target_confirmation=make_synthetic_target_confirmation(),
    )
    train = synthetic_csv(tmp_path, "bakery", 0)
    pipeline.train_model(**options, csv_path=train, training_config=configuration())
    forecast_csv = synthetic_csv(tmp_path, "bakery", 500, rows=4, training=False)
    batch = pipeline.predict(**options, csv_path=forecast_csv)
    scope = ModelScope.from_identity(batch.model)
    task = pipeline._domain.get_task(scope.process, scope.task_id)
    consumer = PredictionConsumer(
        resolve_result=lambda _, key: (
            IssuedPrediction(batch, "authorized_waste") if key == batch.prediction_id else None
        ),
        resolve_task=lambda _: task,
        models=pipeline.model_registry,
        observations=pipeline._services.lineage_registry,
    )
    price = EffectivePriceSpec(
        price_id="approved-analysis",
        factory_id=FACTORY,
        accounting_scope="estimate",
        material_or_scrap_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        unit_price=Decimal("2"),
        currency="CUR",
        denominator_unit="kg",
        effective_start=START,
        effective_end=END,
        source_identity="synthetic-price",
        approval_ref="reference-approval",
        policy_version="1.0",
    )
    no_basis = consumer.estimate_waste(
        scope,
        batch.prediction_id,
        prices=EffectivePriceBook([price]),
        accounting_scope="estimate",
        material_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        at=START,
    )
    assert no_basis.amount is None and no_basis.reason == "MISSING_APPROVED_DISPOSITION_BASIS"
    estimate = consumer.estimate_waste(
        scope,
        batch.prediction_id,
        prices=EffectivePriceBook([price]),
        accounting_scope="estimate",
        material_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        at=START,
        eligible_fraction=Decimal("0.4"),
        disposition_policy_ref="approved-synthetic-disposal-mix",
    )
    assert estimate.amount is not None and estimate.amount.amount > 0
    assert estimate.forecast.value_origin == ValueOrigin.PREDICTED
    assert estimate.availability == ResultAvailability.AVAILABLE
    assert all(row.observation_id for row in estimate.forecast.rows)
    with pytest.raises(ValueError, match="NO_AUTHORIZED_PREDICTION_RESULT"):
        consumer.load(scope, uuid4())
    with pytest.raises(ValueError, match="PREDICTION_RESULT_SCOPE_MISMATCH"):
        consumer.load(scope.model_copy(update={"factory_id": uuid4()}), batch.prediction_id)
    missing = consumer.estimate_waste(
        scope,
        batch.prediction_id,
        prices=EffectivePriceBook([price]),
        accounting_scope="estimate",
        material_code="bakery-waste",
        price_kind=PriceBasisKind.DISPOSAL_RATE,
        at=END,
    )
    assert missing.amount is None and missing.availability == ResultAvailability.UNAVAILABLE


def test_synthetic_energy_estimate_uses_only_flat_kwh_component(tmp_path: Path) -> None:
    with FoodBeverageEnergyPipelineService(tmp_path / "s", synthetic_verification=True) as service:
        options = dict(factory_id=FACTORY, process_id="bakery", task_id="bakery_energy_regression")
        task = service.domain.get_task(options["process_id"], options["task_id"])
        train = tmp_path / "train.csv"
        future = tmp_path / "future.csv"
        synthetic_frame(task, 80).to_csv(train, index=False)
        synthetic_frame(task, 4, offset=130, include_target=False).to_csv(future, index=False)
        prep = service.prepare_synthetic_training(**options, csv_path=train)
        cfg = default_synthetic_training_configuration()
        run = service.train_synthetic(
            prep, configuration=cfg.model_copy(update={"candidates": cfg.candidates[:2]})
        ).run
        evaluation = service.evaluate_synthetic(**options, training_run_id=run.training_run_id)
        version = evaluation.entry.version
        result = service.transition_synthetic(
            ModelTransitionRequest(
                scope=version.scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=version.model_version_id,
                requested_by="reference",
                reason="Authorized scoped synthetic demonstration",
            )
        )
        assert result.status == ModelStatus.ACTIVE
        batch = service.predict_synthetic(**options, csv_path=future)
        consumer = PredictionConsumer(
            resolve_result=lambda _, key: (
                IssuedPrediction(batch, "synthetic_engineering")
                if key == batch.prediction_id
                else None
            ),
            resolve_task=lambda _: task,
            models=service._core.model_registry,
            observations=service._core.lineage_registry,
        )
        flat = TariffSchedule(
            tariff_id="flat",
            tariff_version="1.0",
            factory_id=FACTORY,
            billing_scope="synthetic",
            currency="CUR",
            timezone_name="UTC",
            effective_start=START,
            effective_end=END,
            charge_basis=EnergyChargeBasis.FLAT,
            flat_rate_per_kwh=Decimal("0.1"),
            source_authority="reference",
            approval_ref="reference",
        )
        estimate = consumer.estimate_energy(
            version.scope,
            batch.prediction_id,
            tariffs=TariffScheduleBook([flat]),
            billing_scope="synthetic",
            at=START,
        )
        assert estimate.amount is not None and estimate.amount.amount > 0
        assert estimate.reason == "FLAT_ENERGY_COMPONENT_ONLY"
        assert (
            estimate.forecast.unit == "kWh"
            and estimate.forecast.execution_scope == "synthetic_engineering"
        )
        unsupported = TariffSchedule.model_validate(
            flat.model_dump()
            | {
                "charge_basis": EnergyChargeBasis.TOU,
                "flat_rate_per_kwh": None,
                "tou_rates_per_kwh": (("peak", Decimal("0.5")),),
            }
        )
        no_bill = consumer.estimate_energy(
            version.scope,
            batch.prediction_id,
            tariffs=TariffScheduleBook([unsupported]),
            billing_scope="synthetic",
            at=START,
        )
        assert no_bill.amount is None and no_bill.availability == ResultAvailability.UNAVAILABLE
