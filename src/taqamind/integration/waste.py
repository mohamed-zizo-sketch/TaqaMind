"""Compose issued forecasts with Shared BA indicative valuation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from threading import Lock
from uuid import UUID

from taqamind.analytics.contracts import ResultAvailability
from taqamind.analytics.energy_tariff import EnergyChargeBasis, TariffSchedule, TariffScheduleBook
from taqamind.analytics.financial import (
    EffectivePriceBook,
    EffectivePriceResolution,
    EffectivePriceSpec,
    PriceBasisKind,
)
from taqamind.analytics.prediction_consumer import Forecast, ForecastEstimate, PredictionConsumer
from taqamind.core.contracts import IndustrialTaskContract, PlatformModule
from taqamind.core.interfaces.dataset_registry import (
    PredictionObservationRegistry,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.model_registry import ModelRegistry, ModelScope
from taqamind.core.interfaces.prediction import PredictionBatchStatus
from taqamind.core.mapping.unit_conversion import IncompatibleUnitError, UnknownUnitError

from .contracts import (
    ApprovedDisposition,
    DependencyBinding,
    EnergyValuationRequest,
    IssuanceEvidence,
    Outcome,
    StageOutcome,
    ValuationRequest,
    WasteValuationRequest,
    WasteValuationResult,
    fingerprint,
)
from .issuance import PredictionIssuance

_NOT_RUN = StageOutcome(Outcome.NOT_RUN, "DEPENDENCY_NOT_ADMITTED")
_PRIVATE_REJECTION = StageOutcome(Outcome.REJECTED, "PREDICTION_NOT_AVAILABLE")
_WASTE_PRICES = frozenset(
    {
        PriceBasisKind.MATERIAL_UNIT,
        PriceBasisKind.RECOVERY_UNIT,
        PriceBasisKind.DISPOSAL_RATE,
    }
)
_BA_OUTCOMES = {
    ResultAvailability.AVAILABLE: Outcome.COMPLETED,
    ResultAvailability.PARTIAL: Outcome.PARTIAL,
    ResultAvailability.UNAVAILABLE: Outcome.UNAVAILABLE,
}


@dataclass(slots=True)
class _Attempt:
    request_sha256: str
    busy: bool = True
    dependency_sha256: str | None = None
    result: WasteValuationResult | None = None
    issuance_sha256: str | None = None


class WasteValuationWorkflow:
    """Synchronous, process-local composition. Create it at the trusted host boundary.

    The host owns authentication, entitlements including accounting scope, trusted issuer
    selection, and approved disposition and price sources. Its resolver must read an issuance
    record admitted from the ML producer, never register request-supplied content as trusted.
    """

    def __init__(
        self,
        *,
        authorize: Callable[[object, ValuationRequest], bool],
        resolve_issuance: Callable[[ModelScope, UUID], PredictionIssuance | None],
        resolve_task: Callable[[ModelScope], IndustrialTaskContract],
        models: ModelRegistry,
        observations: PredictionObservationRegistry,
        prices_for: Callable[[WasteValuationRequest], EffectivePriceBook],
        resolve_disposition: Callable[[WasteValuationRequest], ApprovedDisposition | None],
        tariffs_for: Callable[[EnergyValuationRequest], TariffScheduleBook] | None = None,
        replay_capacity: int = 256,
    ) -> None:
        if type(replay_capacity) is not int or replay_capacity < 1:
            raise ValueError("REPLAY_CAPACITY_MUST_BE_POSITIVE")
        self._authorize = authorize
        self._resolve_issuance = resolve_issuance
        self._resolve_task = resolve_task
        self._models = models
        self._observations = observations
        self._prices_for = prices_for
        self._resolve_disposition = resolve_disposition
        self._tariffs_for = tariffs_for
        self._capacity = replay_capacity
        self._lock = Lock()
        self._attempts: dict[tuple[UUID, str, str, str, UUID], _Attempt] = {}

    def execute(self, principal: object, request: ValuationRequest) -> WasteValuationResult:
        """Authorize before any dependency access, and reauthorize each exact replay."""
        if not isinstance(request, (WasteValuationRequest, EnergyValuationRequest)):
            raise TypeError("REFERENCE_ONLY_WORKFLOW_REQUEST_REQUIRED")
        request = request.validated()
        try:
            authorized = self._authorize(principal, request) is True
        except Exception:
            return self._stopped(
                request, StageOutcome(Outcome.FAILED, "AUTHORIZATION_CHECK_FAILED")
            )
        if not authorized:
            return self._stopped(request, _PRIVATE_REJECTION)

        scope = request.scope
        key = (scope.factory_id, scope.domain, scope.process, scope.task_id, request.request_id)
        request_hash = request.request_sha256
        with self._lock:
            entry = self._attempts.get(key)
            if entry is None:
                if len(self._attempts) >= self._capacity:
                    return self._stopped(
                        request, StageOutcome(Outcome.UNAVAILABLE, "LOCAL_REPLAY_CAPACITY_REACHED")
                    )
                entry = _Attempt(request_hash)
                self._attempts[key] = entry
            else:
                if entry.request_sha256 != request_hash:
                    return self._stopped(
                        request, StageOutcome(Outcome.REJECTED, "CONFLICTING_WORKFLOW_REQUEST")
                    )
                if entry.busy:
                    return self._stopped(
                        request, StageOutcome(Outcome.UNAVAILABLE, "WORKFLOW_IN_PROGRESS")
                    )
                entry.busy = True
        try:
            return self._execute_authorized(request, entry)
        finally:
            with self._lock:
                if entry.issuance_sha256 is None:
                    del self._attempts[key]
                else:
                    entry.busy = False

    @staticmethod
    def _stopped(request: ValuationRequest, stage: StageOutcome) -> WasteValuationResult:
        return WasteValuationResult(request.request_id, stage.status, stage, _NOT_RUN)

    def _execute_authorized(
        self, request: ValuationRequest, entry: _Attempt
    ) -> WasteValuationResult:
        energy = isinstance(request, EnergyValuationRequest)
        if energy and (request.scope.domain == "textile" or request.mode == "operational"):
            reason = (
                "TEXTILE_ENERGY_COLLECTION_ONLY"
                if request.scope.domain == "textile"
                else "OPERATIONAL_ENERGY_PREDICTION_NOT_AUTHORIZED"
            )
            return self._stopped(request, StageOutcome(Outcome.UNSUPPORTED, reason))
        try:
            record = self._resolve_issuance(request.scope, request.prediction_id)
        except (RegistryNotFoundError, RegistryScopeError):
            return self._stopped(request, _PRIVATE_REJECTION)
        except Exception:
            return self._stopped(request, StageOutcome(Outcome.FAILED, "ISSUANCE_LOOKUP_FAILED"))
        if not isinstance(record, PredictionIssuance):
            return self._stopped(request, _PRIVATE_REJECTION)
        try:
            issued, evidence = record.resolve()
        except (TypeError, ValueError):
            return self._stopped(request, _PRIVATE_REJECTION)
        except Exception:
            return self._stopped(
                request, StageOutcome(Outcome.FAILED, "ISSUANCE_VERIFICATION_FAILED")
            )
        if (
            evidence.prediction_id != request.prediction_id
            or ModelScope.from_identity(evidence.model) != request.scope
            or evidence.model.contract_version != request.contract_version
            or (energy and not evidence.synthetic_reference)
        ):
            return self._stopped(request, _PRIVATE_REJECTION)

        try:
            task = self._resolve_task(request.scope)
            if not isinstance(task, IndustrialTaskContract):
                raise TypeError("INVALID_TRUSTED_TASK_RESULT")
            task = IndustrialTaskContract.model_validate(task.model_dump(warnings="error"))
            required_module = (
                PlatformModule.ENERGY_EFFICIENCY if energy else PlatformModule.WASTE_MANAGEMENT
            )
            if task.module != required_module:
                return self._stopped(
                    request,
                    StageOutcome(
                        Outcome.UNSUPPORTED,
                        f"{'ENERGY' if energy else 'WASTE'}_PREDICTION_REQUIRED",
                    ),
                )
            consumer = PredictionConsumer(
                resolve_result=lambda scope, key: (
                    issued if scope == request.scope and key == request.prediction_id else None
                ),
                resolve_task=lambda _: task,
                models=self._models,
                observations=self._observations,
            )
            forecast = consumer.load(request.scope, request.prediction_id)
        except RegistryNotFoundError:
            return self._stopped(
                request, StageOutcome(Outcome.UNAVAILABLE, "PREDICTION_REGISTRY_EVIDENCE_MISSING")
            )
        except (RegistryScopeError, ValueError):
            return self._stopped(request, _PRIVATE_REJECTION)
        except Exception:
            return self._stopped(
                request, StageOutcome(Outcome.FAILED, "PREDICTION_VERIFICATION_FAILED")
            )

        if entry.issuance_sha256 not in {None, evidence.receipt_sha256}:
            return self._stopped(
                request, StageOutcome(Outcome.REJECTED, "CONFLICTING_ADMITTED_DEPENDENCIES")
            )
        entry.issuance_sha256 = evidence.receipt_sha256
        engine_status = issued.result.status
        if engine_status == PredictionBatchStatus.REJECTED:
            prediction = StageOutcome(
                Outcome.REJECTED, "PRODUCER_REJECTED_PREDICTIONS", engine_status.value
            )
        elif engine_status == PredictionBatchStatus.PARTIAL:
            prediction = StageOutcome(
                Outcome.PARTIAL, "PRODUCER_PARTIAL_SUPPORT", engine_status.value
            )
        else:
            prediction = StageOutcome(
                Outcome.COMPLETED, "VERIFIED_ISSUED_PREDICTION", engine_status.value
            )
        if isinstance(request, EnergyValuationRequest):
            return self._value_energy(request, entry, evidence, forecast, prediction, consumer)
        return self._value(request, entry, evidence, forecast, prediction, consumer)

    def _replay_or_bind(
        self,
        request: ValuationRequest,
        entry: _Attempt,
        binding: DependencyBinding,
    ) -> WasteValuationResult | None:
        if entry.dependency_sha256 is not None and entry.dependency_sha256 != binding.sha256:
            return self._stopped(
                request, StageOutcome(Outcome.REJECTED, "CONFLICTING_ADMITTED_DEPENDENCIES")
            )
        if entry.result is not None:
            return replace(entry.result, replayed=True)
        entry.dependency_sha256 = binding.sha256
        return None

    def _value_energy(
        self,
        request: EnergyValuationRequest,
        entry: _Attempt,
        evidence: IssuanceEvidence,
        forecast: Forecast,
        prediction: StageOutcome,
        consumer: PredictionConsumer,
    ) -> WasteValuationResult:
        selection = dict(
            factory_id=request.scope.factory_id,
            billing_scope=request.billing_scope,
            at=request.as_of,
        )
        tariff = None
        try:
            if self._tariffs_for is not None and prediction.status != Outcome.REJECTED:
                tariff = self._tariffs_for(request).resolve(**selection)
            if tariff is not None:
                tariff = TariffSchedule.model_validate(tariff.model_dump(warnings="error"))
                if TariffScheduleBook([tariff]).resolve(**selection) != tariff:
                    raise ValueError("MISMATCHED_TARIFF_AUTHORITY")
            tariff_sha = fingerprint("admitted_tariff", tariff.model_dump()) if tariff else None
            binding = DependencyBinding(
                issuance=evidence,
                effective_price_id=None,
                price_policy_version=None,
                price_content_sha256=None,
                price_resolution_reason=None,
                currency=tariff.currency if tariff else None,
                approved_disposition=None,
                sha256=fingerprint(
                    "energy_valuation_dependencies",
                    {
                        "request": request.request_sha256,
                        "issuance": evidence.receipt_sha256,
                        "tariff": tariff_sha,
                    },
                ),
                tariff=tariff,
                tariff_content_sha256=tariff_sha,
            )
        except Exception:
            return WasteValuationResult(
                request.request_id,
                Outcome.FAILED,
                prediction,
                StageOutcome(Outcome.FAILED, "TARIFF_AUTHORITY_FAILED"),
                forecast,
                verified_issuance=evidence,
            )
        replay = self._replay_or_bind(request, entry, binding)
        if replay is not None:
            return replay
        estimate = None
        status = Outcome.PARTIAL
        if prediction.status == Outcome.REJECTED:
            status, stage = Outcome.REJECTED, _NOT_RUN
        elif tariff is None:
            stage = StageOutcome(Outcome.UNAVAILABLE, "NO_APPLICABLE_ENERGY_TARIFF")
        elif tariff.charge_basis != EnergyChargeBasis.FLAT:
            stage = StageOutcome(Outcome.UNSUPPORTED, "NO_APPLICABLE_FLAT_ENERGY_RATE")
        else:
            try:
                estimate = consumer.estimate_energy(
                    request.scope,
                    request.prediction_id,
                    tariffs=TariffScheduleBook([tariff]),
                    billing_scope=request.billing_scope,
                    at=request.as_of,
                )
                if estimate.forecast != forecast:
                    raise RuntimeError("Prediction authority changed between verified reads.")
                availability = _BA_OUTCOMES[estimate.availability]
                stage = StageOutcome(availability, estimate.reason, estimate.availability.value)
            except Exception:
                return WasteValuationResult(
                    request.request_id,
                    Outcome.FAILED,
                    prediction,
                    StageOutcome(Outcome.FAILED, "BA_VALUATION_FAILED"),
                    forecast,
                    dependencies=binding,
                )
            if prediction.status == stage.status == Outcome.COMPLETED:
                status = Outcome.COMPLETED
        result = WasteValuationResult(
            request.request_id,
            status,
            prediction,
            stage,
            forecast,
            estimate,
            binding,
            financial_limitations=(
                "INDICATIVE_FLAT_KWH_COMPONENT_ONLY",
                "DEMAND_TIME_OF_USE_FIXED_FEES_AND_TAXES_NOT_ESTIMATED",
                "NO_COMPLETE_BILL_OR_ACCOUNTING_POSTING",
            ),
        )
        entry.result = result
        return result

    def _value(
        self,
        request: WasteValuationRequest,
        entry: _Attempt,
        evidence: IssuanceEvidence,
        forecast: Forecast,
        prediction: StageOutcome,
        consumer: PredictionConsumer,
    ) -> WasteValuationResult:
        def composed(
            status: Outcome,
            valuation: StageOutcome,
            *,
            estimate: ForecastEstimate | None = None,
            binding: DependencyBinding | None = None,
        ) -> WasteValuationResult:
            return WasteValuationResult(
                request.request_id,
                status,
                prediction,
                valuation,
                forecast,
                estimate,
                binding,
                verified_issuance=evidence if binding is None else None,
            )

        resolution = None
        disposition = None
        try:
            if prediction.status != Outcome.REJECTED and request.price_kind in _WASTE_PRICES:
                resolution, disposition = self._financial_inputs(request)
            binding = self._bind(request, evidence, resolution, disposition)
        except Exception:
            return composed(
                Outcome.FAILED, StageOutcome(Outcome.FAILED, "FINANCIAL_AUTHORITY_FAILED")
            )

        replay = self._replay_or_bind(request, entry, binding)
        if replay is not None:
            return replay

        if prediction.status == Outcome.REJECTED:
            result = composed(Outcome.REJECTED, _NOT_RUN, binding=binding)
        elif resolution is None:
            result = composed(
                Outcome.PARTIAL,
                StageOutcome(Outcome.UNSUPPORTED, "UNSUPPORTED_PREDICTED_WASTE_VALUATION"),
                binding=binding,
            )
        elif resolution.spec is None:
            result = composed(
                Outcome.PARTIAL,
                StageOutcome(
                    Outcome.UNAVAILABLE, resolution.reason_code, resolution.availability.value
                ),
                binding=binding,
            )
        else:
            try:
                estimate = consumer.estimate_waste(
                    request.scope,
                    request.prediction_id,
                    prices=EffectivePriceBook([resolution.spec]),
                    accounting_scope=request.accounting_scope,
                    material_code=request.material_code,
                    price_kind=request.price_kind,
                    at=request.as_of,
                    eligible_fraction=disposition.eligible_fraction if disposition else None,
                    disposition_policy_ref=disposition.policy_ref if disposition else None,
                )
                if estimate.forecast != forecast:
                    raise RuntimeError("Prediction authority changed between verified reads.")
                valuation_status = _BA_OUTCOMES[estimate.availability]
            except (IncompatibleUnitError, UnknownUnitError) as exc:
                result = composed(
                    Outcome.PARTIAL,
                    StageOutcome(
                        Outcome.UNSUPPORTED, "INCOMPATIBLE_VALUATION_UNIT", type(exc).__name__
                    ),
                    binding=binding,
                )
            except Exception:
                return composed(
                    Outcome.FAILED,
                    StageOutcome(Outcome.FAILED, "BA_VALUATION_FAILED"),
                    binding=binding,
                )
            else:
                status = (
                    Outcome.COMPLETED
                    if prediction.status == valuation_status == Outcome.COMPLETED
                    else Outcome.PARTIAL
                )
                result = composed(
                    status,
                    StageOutcome(valuation_status, estimate.reason, estimate.availability.value),
                    estimate=estimate,
                    binding=binding,
                )
        entry.result = result
        return result

    def _financial_inputs(
        self, request: WasteValuationRequest
    ) -> tuple[EffectivePriceResolution, ApprovedDisposition | None]:
        book = self._prices_for(request)
        selection = dict(
            factory_id=request.scope.factory_id,
            accounting_scope=request.accounting_scope,
            material_or_scrap_code=request.material_code,
            price_kind=request.price_kind,
            at=request.as_of,
        )
        resolution = book.resolve(**selection)
        resolution = EffectivePriceResolution.model_validate(
            resolution.model_dump(warnings="error")
        )
        if resolution.spec is not None:
            spec = EffectivePriceSpec.model_validate(resolution.spec.model_dump(warnings="error"))
            if (
                resolution.availability != ResultAvailability.AVAILABLE
                or EffectivePriceBook([spec]).resolve(**selection).spec != spec
            ):
                raise ValueError("MISMATCHED_PRICE_AUTHORITY")
        elif resolution.availability != ResultAvailability.UNAVAILABLE:
            raise ValueError("MISMATCHED_PRICE_AVAILABILITY")

        disposition = None
        if request.disposition_policy_ref is not None:
            if request.price_kind == PriceBasisKind.MATERIAL_UNIT:
                raise ValueError("UNEXPECTED_DISPOSITION_FOR_MATERIAL_PRICE")
            supplied = self._resolve_disposition(request)
            if supplied is not None:
                disposition = ApprovedDisposition.model_validate(
                    supplied.model_dump(warnings="error")
                )
                if disposition.policy_ref != request.disposition_policy_ref:
                    raise ValueError("MISMATCHED_DISPOSITION_AUTHORITY")
        return resolution, disposition

    @staticmethod
    def _bind(
        request: WasteValuationRequest,
        evidence: IssuanceEvidence,
        resolution: EffectivePriceResolution | None,
        disposition: ApprovedDisposition | None,
    ) -> DependencyBinding:
        price = resolution.spec if resolution else None
        price_sha = fingerprint("effective_price", price.model_dump()) if price else None
        reason = resolution.reason_code if resolution else None
        payload = dict(
            request_sha256=request.request_sha256,
            issuance_sha256=evidence.receipt_sha256,
            price_sha256=price_sha,
            price_resolution=reason,
            disposition=disposition.model_dump() if disposition else None,
        )
        return DependencyBinding(
            issuance=evidence,
            effective_price_id=price.price_id if price else None,
            price_policy_version=price.policy_version if price else None,
            price_content_sha256=price_sha,
            price_resolution_reason=reason,
            currency=price.currency if price else None,
            approved_disposition=disposition,
            sha256=fingerprint("waste_valuation_dependencies", payload),
        )
