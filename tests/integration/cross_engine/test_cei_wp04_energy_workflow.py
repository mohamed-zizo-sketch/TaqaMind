"""A bounded genuine Energy producer and the Shared BA flat-component authority."""

from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

import pytest

from taqamind.analytics.energy_tariff import EnergyChargeBasis, TariffSchedule, TariffScheduleBook
from taqamind.analytics.financial import EffectivePriceBook
from taqamind.analytics.prediction_consumer import IssuedPrediction
from taqamind.core.interfaces import (
    ModelScope,
    ModelStatus,
    ModelTransitionAction,
    ModelTransitionRequest,
)
from taqamind.domains.energy import default_synthetic_training_configuration
from taqamind.domains.food_beverage.energy_pipeline import FoodBeverageEnergyPipelineService
from taqamind.integration import (
    EnergyValuationRequest,
    Outcome,
    PredictionIssuance,
    WasteValuationWorkflow,
)
from tests.integration.test_wp10_c4_energy import FACTORY, synthetic_frame

START = datetime(2026, 1, 1, tzinfo=UTC)
END = datetime(2027, 1, 1, tzinfo=UTC)


def test_wp04_genuine_synthetic_energy_tariff_scope_and_replay(tmp_path, record_property):
    with FoodBeverageEnergyPipelineService(
        tmp_path / "isolated", synthetic_verification=True
    ) as service:
        options = dict(factory_id=FACTORY, process_id="bakery", task_id="bakery_energy_regression")
        task = service.domain.get_task(options["process_id"], options["task_id"])
        train, future = tmp_path / "train.csv", tmp_path / "future.csv"
        synthetic_frame(task, 80).to_csv(train, index=False)
        synthetic_frame(task, 4, offset=130, include_target=False).to_csv(future, index=False)
        prepared = service.prepare_synthetic_training(**options, csv_path=train)
        config = default_synthetic_training_configuration()
        trained = service.train_synthetic(
            prepared, configuration=config.model_copy(update={"candidates": config.candidates[:2]})
        )
        evaluated = service.evaluate_synthetic(
            **options, training_run_id=trained.run.training_run_id
        )
        version = evaluated.entry.version
        activated = service.transition_synthetic(
            ModelTransitionRequest(
                scope=version.scope,
                action=ModelTransitionAction.FIRST_ACTIVATION,
                target_model_version_id=version.model_version_id,
                requested_by="reference-engineer",
                reason="Separate authorized synthetic fixture activation",
            )
        )
        assert activated.status == ModelStatus.ACTIVE
        batch = service.predict_synthetic(**options, csv_path=future)
        issuance = PredictionIssuance.capture(
            IssuedPrediction(batch, "synthetic_engineering"),
            issuer_id="reference-energy-producer",
            issued_at=batch.timing.finished_at + timedelta(microseconds=1),
            synthetic_reference=True,
        )
        tariff = TariffSchedule(
            tariff_id="flat-engineering-reference",
            tariff_version="1.0",
            factory_id=FACTORY,
            billing_scope="reference-bill",
            currency="CUR",
            timezone_name="UTC",
            effective_start=START,
            effective_end=END,
            charge_basis=EnergyChargeBasis.FLAT,
            flat_rate_per_kwh=Decimal("0.10"),
            source_authority="synthetic tariff reference",
            approval_ref="engineering-reference-only",
        )
        schedules = [tariff]
        workflow = WasteValuationWorkflow(
            authorize=lambda principal, request: (
                principal == "reference" and request.scope == version.scope
            ),
            resolve_issuance=lambda scope, key: (
                issuance if (scope == version.scope and key == batch.prediction_id) else None
            ),
            resolve_task=lambda _: task,
            models=service._core.model_registry,
            observations=service._core.lineage_registry,
            prices_for=lambda _: EffectivePriceBook([]),
            resolve_disposition=lambda _: None,
            tariffs_for=lambda _: TariffScheduleBook(schedules),
        )
        command = EnergyValuationRequest(
            request_id=uuid4(),
            scope=version.scope,
            prediction_id=batch.prediction_id,
            contract_version=batch.model.contract_version,
            billing_scope="reference-bill",
            as_of=START,
            mode="synthetic_reference",
        )
        first = workflow.execute("reference", command)
        assert first.status == Outcome.COMPLETED
        assert first.forecast.unit == "kWh" and first.dependencies.issuance.synthetic_reference
        assert first.dependencies.issuance.model.model_version_id == version.model_version_id
        assert first.dependencies.issuance.request_revision_id == batch.context.dataset_revision_id
        assert (
            first.dependencies.issuance.engineered_revision_id
            == batch.input_artifact.metadata.revision_id
        )
        assert first.dependencies.tariff == tariff and first.dependencies.tariff_content_sha256
        estimate = first.indicative_estimate
        kwh = sum(Decimal(str(row.predicted_value)) for row in batch.predictions)
        assert estimate.amount.amount == (kwh * Decimal("0.10")).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        assert estimate.reason == "FLAT_ENERGY_COMPONENT_ONLY"
        assert "NO_COMPLETE_BILL_OR_ACCOUNTING_POSTING" in first.financial_limitations
        assert workflow.execute("reference", command).replayed
        assert workflow.execute("revoked", command).status == Outcome.REJECTED
        schedules[:] = [tariff.model_copy(update={"flat_rate_per_kwh": Decimal("0.11")})]
        assert (
            workflow.execute("reference", command).prediction.reason
            == "CONFLICTING_ADMITTED_DEPENDENCIES"
        )
        schedules.clear()
        missing = workflow.execute("reference", command.model_copy(update={"request_id": uuid4()}))
        assert (
            missing.valuation.status == Outcome.UNAVAILABLE and missing.indicative_estimate is None
        )
        schedules[:] = [
            TariffSchedule.model_validate(
                tariff.model_dump()
                | {
                    "charge_basis": EnergyChargeBasis.TOU,
                    "flat_rate_per_kwh": None,
                    "tou_rates_per_kwh": (("peak", Decimal("1")),),
                }
            )
        ]
        tou = workflow.execute("reference", command.model_copy(update={"request_id": uuid4()}))
        assert tou.forecast == first.forecast
        assert tou.valuation.status == Outcome.UNSUPPORTED and tou.indicative_estimate is None
        record_property("synthetic_reference", "true")
        record_property("forecast_kwh", str(kwh))
        record_property("flat_estimate", str(estimate.amount.amount))
        record_property("model_version_id", str(version.model_version_id))
        record_property("issuance_receipt", first.dependencies.issuance.receipt_sha256)
        record_property("tariff_sha256", first.dependencies.tariff_content_sha256)


@pytest.mark.parametrize(
    ("domain", "mode", "reason"),
    [
        ("food_beverage", "operational", "OPERATIONAL_ENERGY_PREDICTION_NOT_AUTHORIZED"),
        ("textile", "synthetic_reference", "TEXTILE_ENERGY_COLLECTION_ONLY"),
    ],
)
def test_wp04_unsupported_energy_paths_stop_before_dependencies(domain, mode, reason):
    def prohibited(*_):
        pytest.fail("A restricted Energy request attempted a dependency lookup.")

    workflow = WasteValuationWorkflow(
        authorize=lambda *_: True,
        resolve_issuance=prohibited,
        resolve_task=prohibited,
        models=None,
        observations=None,
        prices_for=prohibited,
        resolve_disposition=prohibited,
        tariffs_for=prohibited,
    )
    result = workflow.execute(
        "host",
        EnergyValuationRequest(
            request_id=uuid4(),
            scope=ModelScope(
                factory_id=FACTORY,
                domain=domain,
                process="bakery" if domain == "food_beverage" else "weaving",
                task_id="bakery_energy_regression"
                if domain == "food_beverage"
                else "weaving_energy_regression",
            ),
            prediction_id=uuid4(),
            contract_version="1.0.0",
            billing_scope="reference",
            as_of=START,
            mode=mode,
        ),
    )
    assert result.status == Outcome.UNSUPPORTED and result.prediction.reason == reason
    assert result.forecast is None and result.indicative_estimate is None
