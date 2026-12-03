"""Scoped consumption of predictions issued by a trusted Shared ML integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from taqamind.core.contracts import IndustrialTaskContract, PlatformModule
from taqamind.core.interfaces.dataset_registry import PredictionObservationRegistry
from taqamind.core.interfaces.lineage import RecordScope
from taqamind.core.interfaces.model_registry import ModelRegistry, ModelScope
from taqamind.core.interfaces.prediction import DerivedRatePrediction, PredictionBatchResult
from taqamind.core.interfaces.training_registry import calculate_contract_fingerprint

from .contracts import ResultAvailability, ScientificQualification, ValueOrigin, ensure_valid_model
from .energy_tariff import EnergyChargeBasis, TariffScheduleBook
from .financial import CurrencyAmount, EffectivePriceBook, PriceBasisKind, value_physical_quantity
from .numeric import admit_physical_to_decimal, isolated_financial_context


@dataclass(frozen=True, slots=True)
class IssuedPrediction:
    """Returned only by the integration's trusted result resolver, never from request data."""

    result: PredictionBatchResult
    execution_scope: Literal["authorized_waste", "synthetic_engineering"]


@dataclass(frozen=True, slots=True)
class ForecastRow:
    record_id: UUID | None
    observation_id: UUID | None
    quantity: Decimal | None
    physical_ratio: DerivedRatePrediction | None
    warnings: tuple[str, ...]
    rejection_reason: str | None


@dataclass(frozen=True, slots=True)
class Forecast:
    prediction_id: UUID
    execution_id: UUID
    dataset_revision_id: UUID
    observation_revision_id: UUID
    model_version_id: UUID
    scope: ModelScope
    module: PlatformModule
    unit: str
    contract_sha256: str
    cutoff: str
    execution_scope: Literal["authorized_waste", "synthetic_engineering"]
    rows: tuple[ForecastRow, ...]
    value_origin: ValueOrigin = ValueOrigin.PREDICTED
    qualification: ScientificQualification = ScientificQualification.UNCONFIRMED


@dataclass(frozen=True, slots=True)
class ForecastEstimate:
    forecast: Forecast
    amount: CurrencyAmount | None
    availability: ResultAvailability
    policy_reference: str | None
    reason: str
    disposition_policy_ref: str | None = None


class PredictionConsumer:
    """Producer-side adapter. Configure lookup dependencies at a trusted boundary."""

    def __init__(
        self,
        *,
        resolve_result: Callable[[ModelScope, UUID], IssuedPrediction | None],
        resolve_task: Callable[[ModelScope], IndustrialTaskContract],
        models: ModelRegistry,
        observations: PredictionObservationRegistry,
    ) -> None:
        self._resolve_result = resolve_result
        self._resolve_task = resolve_task
        self._models = models
        self._observations = observations

    def load(self, scope: ModelScope, prediction_id: UUID) -> Forecast:
        """Resolve an issued batch by ID and bind its exact scoped provenance."""
        issued = self._resolve_result(scope, prediction_id)
        if issued is None:
            raise ValueError("NO_AUTHORIZED_PREDICTION_RESULT")
        batch = ensure_valid_model(issued.result, PredictionBatchResult)
        if batch.prediction_id != prediction_id or ModelScope.from_identity(batch.model) != scope:
            raise ValueError("PREDICTION_RESULT_SCOPE_MISMATCH")

        task = self._resolve_task(scope)
        registered = task.dataset_contract
        if (registered.domain, registered.process, task.task_id) != (
            scope.domain,
            scope.process,
            scope.task_id,
        ) or task.version != batch.model.task_version:
            raise ValueError("PREDICTION_TASK_SCOPE_MISMATCH")

        # A model is allowed to bind an explicit confirmation of the registered contract.
        target = batch.contract.target.model_copy(
            update={"confirmation": registered.target.confirmation}
        )
        base_contract = batch.contract.model_copy(update={"target": target})
        if calculate_contract_fingerprint(base_contract) != calculate_contract_fingerprint(
            registered
        ):
            raise ValueError("PREDICTION_REGISTERED_CONTRACT_MISMATCH")
        if batch.contract.prediction_context.prediction_stage.value != "pre_production":
            raise ValueError("PREDICTION_CUTOFF_NOT_SUPPORTED")
        unit = batch.target_unit
        if unit is None:
            raise ValueError("PREDICTION_PHYSICAL_UNIT_REQUIRED")
        if task.module == PlatformModule.ENERGY_EFFICIENCY:
            if scope.domain == "textile":
                raise ValueError("TEXTILE_ENERGY_COLLECTION_ONLY")
            if issued.execution_scope != "synthetic_engineering" or unit != "kWh":
                raise ValueError("ENERGY_PREDICTION_REQUIRES_SYNTHETIC_KWH_SCOPE")
        elif (
            task.module != PlatformModule.WASTE_MANAGEMENT
            or issued.execution_scope != "authorized_waste"
        ):
            raise ValueError("UNSUPPORTED_ANALYTICS_PREDICTION_SCOPE")

        digest = calculate_contract_fingerprint(batch.contract)
        version = self._models.get(
            scope=scope, model_version_id=batch.model.model_version_id
        ).version
        if version.identity != batch.model or version.contract_sha256 != digest:
            raise ValueError("PREDICTION_MODEL_ATTRIBUTION_MISMATCH")
        record_scope = RecordScope(
            factory_id=scope.factory_id,
            domain=scope.domain,
            process=scope.process,
            dataset_id=registered.dataset_id,
            identity_namespace="production_record",
        )
        lineage = self._observations.get_prediction_observations(
            scope=record_scope,
            dataset_revision_id=batch.input_artifact.metadata.revision_id,
        )
        if (
            lineage.scope != record_scope
            or lineage.prediction_dataset_revision_id != batch.input_artifact.metadata.revision_id
        ):
            raise ValueError("PREDICTION_OBSERVATION_SCOPE_MISMATCH")
        by_position = lineage.observations_by_row_position

        result = []
        for row in batch.predictions:
            if row.predicted_value is not None or row.observation_id is not None:
                observation = by_position.get(row.row_position)
                if (
                    observation is None
                    or row.observation_id != observation.observation_id
                    or row.record_id != observation.known_record_id
                ):
                    raise ValueError("PREDICTION_OBSERVATION_ATTRIBUTION_MISMATCH")
            result.append(
                ForecastRow(
                    record_id=row.record_id,
                    observation_id=row.observation_id,
                    quantity=None
                    if row.predicted_value is None
                    else admit_physical_to_decimal(
                        row.predicted_value,
                        allow_negative=False,
                    ),
                    physical_ratio=row.derived_rate,
                    warnings=row.warnings,
                    rejection_reason=row.rejection_reason,
                )
            )
        return Forecast(
            prediction_id=prediction_id,
            execution_id=batch.context.execution_id,
            dataset_revision_id=batch.context.dataset_revision_id,
            observation_revision_id=batch.input_artifact.metadata.revision_id,
            model_version_id=version.model_version_id,
            scope=scope,
            module=task.module,
            unit=unit,
            contract_sha256=digest,
            cutoff=batch.contract.prediction_context.prediction_stage.value,
            execution_scope=issued.execution_scope,
            rows=tuple(result),
        )

    def estimate_waste(
        self,
        scope: ModelScope,
        prediction_id: UUID,
        *,
        prices: EffectivePriceBook,
        accounting_scope: str,
        material_code: str,
        price_kind: PriceBasisKind,
        at: datetime,
        eligible_fraction: Decimal | None = None,
        disposition_policy_ref: str | None = None,
    ) -> ForecastEstimate:
        """Compute an effective-dated indicative amount without opening a ledger."""
        if price_kind not in {
            PriceBasisKind.MATERIAL_UNIT,
            PriceBasisKind.RECOVERY_UNIT,
            PriceBasisKind.DISPOSAL_RATE,
        }:
            raise ValueError("UNSUPPORTED_PREDICTED_WASTE_VALUATION")
        forecast = self.load(scope, prediction_id)
        if forecast.module != PlatformModule.WASTE_MANAGEMENT:
            raise ValueError("WASTE_PREDICTION_REQUIRED")
        price = prices.resolve(
            factory_id=scope.factory_id,
            accounting_scope=accounting_scope,
            material_or_scrap_code=material_code,
            price_kind=price_kind,
            at=at,
        )
        quantity, availability = _sum_supported(forecast)
        if price.spec is None or quantity is None:
            reason = price.reason_code if price.spec is None else "NO_SUPPORTED_PREDICTIONS"
            return ForecastEstimate(forecast, None, ResultAvailability.UNAVAILABLE, None, reason)
        if price_kind in {PriceBasisKind.RECOVERY_UNIT, PriceBasisKind.DISPOSAL_RATE}:
            if (
                eligible_fraction is None
                or not disposition_policy_ref
                or not disposition_policy_ref.strip()
            ):
                return ForecastEstimate(
                    forecast,
                    None,
                    ResultAvailability.UNAVAILABLE,
                    price.spec.price_id,
                    "MISSING_APPROVED_DISPOSITION_BASIS",
                )
            share = admit_physical_to_decimal(eligible_fraction, allow_negative=False)
            if share > 1:
                raise ValueError("DISPOSITION_FRACTION_MUST_NOT_EXCEED_ONE")
            with isolated_financial_context():
                quantity *= share
        elif eligible_fraction is not None or disposition_policy_ref is not None:
            raise ValueError("UNEXPECTED_DISPOSITION_BASIS_FOR_MATERIAL_VALUATION")
        amount = value_physical_quantity(
            quantity=quantity,
            quantity_unit=forecast.unit,
            price_spec=price.spec,
        ).quantized()
        return ForecastEstimate(
            forecast,
            amount,
            availability,
            price.spec.price_id,
            price_kind.value,
            disposition_policy_ref,
        )

    def estimate_energy(
        self,
        scope: ModelScope,
        prediction_id: UUID,
        *,
        tariffs: TariffScheduleBook,
        billing_scope: str,
        at: datetime,
    ) -> ForecastEstimate:
        """Estimate only the flat energy component for an issued synthetic forecast."""
        forecast = self.load(scope, prediction_id)
        if forecast.module != PlatformModule.ENERGY_EFFICIENCY:
            raise ValueError("ENERGY_PREDICTION_REQUIRED")
        tariff = tariffs.resolve(factory_id=scope.factory_id, billing_scope=billing_scope, at=at)
        quantity, availability = _sum_supported(forecast)
        if (
            tariff is None
            or tariff.charge_basis != EnergyChargeBasis.FLAT
            or tariff.flat_rate_per_kwh is None
        ):
            return ForecastEstimate(
                forecast,
                None,
                ResultAvailability.UNAVAILABLE,
                None,
                "NO_APPLICABLE_FLAT_ENERGY_RATE",
            )
        if quantity is None:
            return ForecastEstimate(
                forecast, None, ResultAvailability.UNAVAILABLE, None, "NO_SUPPORTED_PREDICTIONS"
            )
        with isolated_financial_context():
            amount = CurrencyAmount(
                amount=quantity * tariff.flat_rate_per_kwh, currency=tariff.currency
            ).quantized()
        return ForecastEstimate(
            forecast, amount, availability, tariff.tariff_id, "FLAT_ENERGY_COMPONENT_ONLY"
        )


def _sum_supported(forecast: Forecast) -> tuple[Decimal | None, ResultAvailability]:
    quantities = [row.quantity for row in forecast.rows if row.quantity is not None]
    if not quantities:
        return None, ResultAvailability.UNAVAILABLE
    availability = (
        ResultAvailability.AVAILABLE
        if len(quantities) == len(forecast.rows)
        else ResultAvailability.PARTIAL
    )
    with isolated_financial_context():
        return sum(quantities, Decimal(0)), availability
