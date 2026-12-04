"""Compose independently authorized physical, financial and monitoring evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from uuid import UUID

from pydantic import model_validator

from taqamind.analytics.contracts import (
    AnalyticsResultEnvelope,
    FinancialAuthorityStatus,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    ValueOrigin,
    revalidate_result_envelope,
)
from taqamind.analytics.financial import CurrencyAmount
from taqamind.analytics.scenario import (
    CostScenarioBaseline,
    ScenarioAssumptionInput,
    ScenarioComparisonResult,
    evaluate_counterfactual_scenario,
)
from taqamind.core.interfaces.model_registry import ModelScope

from .contracts import (
    EnergyValuationRequest,
    Label,
    Outcome,
    StageOutcome,
    ValuationRequest,
    WasteValuationResult,
    fingerprint,
)
from .matching import MonitoringWindow
from .measurements import Digest, EvidenceMode, FrozenEvidence
from .monitoring import CohortCoverage, MetricPoint, MonitoringResult, PerformanceMonitor
from .waste import WasteValuationWorkflow

_NOT_REQUESTED = StageOutcome(Outcome.NOT_RUN, "STAGE_NOT_REQUESTED")


class CustomerDecisionRequest(FrozenEvidence):
    valuation: ValuationRequest
    monitoring_window: MonitoringWindow | None = None
    monitoring_result_sha256: Digest | None = None
    economic_evidence_ref: Label | None = None

    @model_validator(mode="after")
    def _validate_references(self) -> CustomerDecisionRequest:
        window = self.monitoring_window
        if window is None and self.monitoring_result_sha256 is not None:
            raise ValueError("MONITORING_WINDOW_REQUIRED_FOR_REFERENCE")
        if window is not None and (
            window.target.scope != self.valuation.scope
            or window.target.contract_version != self.valuation.contract_version
        ):
            raise ValueError("MONITORING_SCOPE_OR_CONTRACT_MISMATCH")
        return self


@dataclass(frozen=True, slots=True)
class ScopedEconomics:
    """Already admitted by the host for this exact task, accounting scope and reference."""

    scope: ModelScope
    accounting_scope: str
    reference: str
    approved_accounting_cost: AnalyticsResultEnvelope | None = None
    scenario_baseline: CostScenarioBaseline | None = None
    scenario_assumptions: ScenarioAssumptionInput | None = None


@dataclass(frozen=True, slots=True)
class MatchedActualReference:
    event_id: UUID
    measurement_revision_id: UUID
    observation_id: UUID
    row_position: int
    receipt_sha256: str


@dataclass(frozen=True, slots=True)
class CustomerMonitoring:
    result_sha256: str
    coverage: CohortCoverage
    metric_protocol: str
    qualification: ScientificQualification
    cohort_metrics: tuple[MetricPoint, ...]
    matched_actuals: tuple[MatchedActualReference, ...]


@dataclass(frozen=True, slots=True)
class CustomerDecisionResult:
    status: Outcome
    valuation: WasteValuationResult | None
    monitoring_stage: StageOutcome
    economics_stage: StageOutcome
    monitoring: CustomerMonitoring | None = None
    approved_accounting_cost: AnalyticsResultEnvelope | None = None
    hypothetical_scenario: ScenarioComparisonResult | None = None
    evidence_sha256: str | None = None
    replayed: bool = False

    @property
    def potential_savings(self) -> CurrencyAmount | None:
        scenario = self.hypothetical_scenario
        return (
            scenario.potential_savings
            if scenario and scenario.availability == ResultAvailability.AVAILABLE
            else None
        )

    @property
    def realized_savings(self) -> None:
        """An independently governed realized-savings result is outside this workflow."""
        return None


@dataclass(slots=True)
class _DecisionBinding:
    request_sha256: str
    projection_sha256: str | None = None
    evidence_sha256: str | None = None
    economics_sha256: str | None = None
    issuance_admitted: bool = False
    busy: bool = True


@dataclass(frozen=True, slots=True)
class _EconomicOutcome:
    stage: StageOutcome
    accounting: AnalyticsResultEnvelope | None = None
    scenario: ScenarioComparisonResult | None = None
    sha256: str | None = None


class CustomerDecisionWorkflow:
    """Reference-only composition. Host entitlements cover each independent authority."""

    def __init__(
        self,
        *,
        authorize: Callable[[object, CustomerDecisionRequest], bool],
        valuation: WasteValuationWorkflow,
        monitoring: PerformanceMonitor,
        resolve_economics: Callable[[object, ModelScope, str, str], ScopedEconomics | None]
        | None = None,
        capacity: int = 256,
    ) -> None:
        if type(capacity) is not int or capacity < 1:
            raise ValueError("DECISION_CAPACITY_MUST_BE_POSITIVE")
        self._authorize = authorize
        self._valuation = valuation
        self._monitoring = monitoring
        self._resolve_economics = resolve_economics
        self._capacity = capacity
        self._lock = Lock()
        self._bindings: dict[tuple[ModelScope, UUID], _DecisionBinding] = {}

    @staticmethod
    def _stopped(status: Outcome, reason: str) -> CustomerDecisionResult:
        return CustomerDecisionResult(status, None, StageOutcome(status, reason), _NOT_REQUESTED)

    def execute(
        self, principal: object, request: CustomerDecisionRequest
    ) -> CustomerDecisionResult:
        if not isinstance(request, CustomerDecisionRequest):
            raise TypeError("CUSTOMER_DECISION_REFERENCE_REQUIRED")
        request = request.validated()
        try:
            authorized = self._authorize(principal, request) is True
        except Exception:
            return self._stopped(Outcome.FAILED, "DECISION_AUTHORIZATION_FAILED")
        if not authorized:
            return self._stopped(Outcome.REJECTED, "DECISION_NOT_AVAILABLE")
        key = (request.valuation.scope, request.valuation.request_id)
        digest = fingerprint("customer_decision_request", request.model_dump())
        with self._lock:
            entry = self._bindings.get(key)
            if entry is None:
                if len(self._bindings) >= self._capacity:
                    return self._stopped(Outcome.UNAVAILABLE, "DECISION_CAPACITY_REACHED")
                entry = self._bindings[key] = _DecisionBinding(digest)
            else:
                if entry.request_sha256 != digest:
                    return self._stopped(Outcome.REJECTED, "CONFLICTING_DECISION_REQUEST")
                if entry.busy:
                    return self._stopped(Outcome.UNAVAILABLE, "DECISION_IN_PROGRESS")
                entry.busy = True
        try:
            return self._compose(principal, request, entry)
        finally:
            with self._lock:
                if not entry.issuance_admitted:
                    del self._bindings[key]
                else:
                    entry.busy = False

    def _compose(
        self,
        principal: object,
        request: CustomerDecisionRequest,
        entry: _DecisionBinding,
    ) -> CustomerDecisionResult:
        valuation = self._valuation.execute(principal, request.valuation)
        issue = valuation.issuance_evidence
        if issue is not None:
            entry.issuance_admitted = True
        if issue is None or valuation.prediction.status not in {
            Outcome.COMPLETED,
            Outcome.PARTIAL,
        }:
            return CustomerDecisionResult(
                valuation.status, valuation, _NOT_REQUESTED, _NOT_REQUESTED
            )
        monitoring_stage, monitoring = self._project(principal, request, entry, valuation)
        if monitoring is not None:
            entry.projection_sha256 = monitoring.result_sha256
        economics = self._economics(principal, request, valuation)
        if economics.sha256 is not None:
            if entry.economics_sha256 not in {None, economics.sha256}:
                return CustomerDecisionResult(
                    Outcome.REJECTED,
                    valuation,
                    monitoring_stage,
                    StageOutcome(Outcome.REJECTED, "CONFLICTING_DECISION_DEPENDENCIES"),
                    monitoring,
                )
            entry.economics_sha256 = economics.sha256
        references = {
            "request": entry.request_sha256,
            "valuation": valuation.dependencies.sha256 if valuation.dependencies else None,
            "monitoring": monitoring.result_sha256 if monitoring else None,
            "economics": economics.sha256,
        }
        digest = fingerprint("customer_decision_evidence", references)
        # Independent stage failures can be retried. Only admitted dependencies become historical.
        stable = (
            valuation.status != Outcome.FAILED
            and monitoring_stage.status in {Outcome.NOT_RUN, Outcome.COMPLETED, Outcome.PARTIAL}
            and economics.stage.status in {Outcome.NOT_RUN, Outcome.COMPLETED}
        )
        replayed = False
        if stable:
            if entry.evidence_sha256 is not None and digest != entry.evidence_sha256:
                return self._stopped(Outcome.REJECTED, "CONFLICTING_DECISION_DEPENDENCIES")
            replayed = entry.evidence_sha256 is not None
            entry.evidence_sha256 = digest
        outcome = valuation.status
        stages = (monitoring_stage.status, economics.stage.status)
        if Outcome.FAILED in stages:
            outcome = Outcome.FAILED
        elif outcome == Outcome.COMPLETED and any(
            s not in {Outcome.NOT_RUN, Outcome.COMPLETED} for s in stages
        ):
            outcome = Outcome.PARTIAL
        return CustomerDecisionResult(
            outcome,
            valuation,
            monitoring_stage,
            economics.stage,
            monitoring,
            economics.accounting,
            economics.scenario,
            digest if stable else None,
            replayed,
        )

    def _project(
        self,
        principal: object,
        request: CustomerDecisionRequest,
        entry: _DecisionBinding,
        valuation: WasteValuationResult,
    ) -> tuple[StageOutcome, CustomerMonitoring | None]:
        window = request.monitoring_window
        issue = valuation.issuance_evidence
        if window is None or issue is None:
            return _NOT_REQUESTED, None
        if (
            window.model_version_id != issue.model.model_version_id
            or (window.target.evidence_mode == EvidenceMode.SYNTHETIC_REFERENCE)
            != issue.synthetic_reference
        ):
            return StageOutcome(Outcome.REJECTED, "MONITORING_MODEL_OR_ORIGIN_MISMATCH"), None
        ref = entry.projection_sha256 or request.monitoring_result_sha256
        try:
            result = (
                self._monitoring.project(principal, window)
                if ref is None
                else self._monitoring.replay(principal, window, ref)
            )
        except PermissionError:
            return StageOutcome(Outcome.REJECTED, "MONITORING_NOT_AVAILABLE"), None
        except LookupError:
            return StageOutcome(Outcome.UNAVAILABLE, "MONITORING_PROJECTION_UNAVAILABLE"), None
        except ValueError:
            return StageOutcome(Outcome.REJECTED, "MONITORING_EVIDENCE_REJECTED"), None
        except Exception:
            return StageOutcome(Outcome.FAILED, "MONITORING_AUTHORITY_FAILED"), None
        return _customer_monitoring(result, issue.receipt_sha256)

    def _economics(
        self,
        principal: object,
        request: CustomerDecisionRequest,
        valuation: WasteValuationResult,
    ) -> _EconomicOutcome:
        ref = request.economic_evidence_ref
        if ref is None:
            return _EconomicOutcome(_NOT_REQUESTED)
        if self._resolve_economics is None:
            return _EconomicOutcome(
                StageOutcome(Outcome.UNAVAILABLE, "ECONOMIC_AUTHORITY_UNAVAILABLE")
            )
        command = request.valuation
        scope_name = (
            command.billing_scope
            if isinstance(command, EnergyValuationRequest)
            else command.accounting_scope
        )
        try:
            evidence = self._resolve_economics(principal, command.scope, scope_name, ref)
            if evidence is None:
                return _EconomicOutcome(
                    StageOutcome(Outcome.UNAVAILABLE, "ECONOMIC_EVIDENCE_UNAVAILABLE"),
                )
            if (evidence.scope, evidence.accounting_scope, evidence.reference) != (
                command.scope,
                scope_name,
                ref,
            ):
                raise ValueError("ECONOMIC_EVIDENCE_SCOPE_MISMATCH")
            accounting = evidence.approved_accounting_cost
            if accounting is not None:
                issue = valuation.issuance_evidence
                accounting = revalidate_result_envelope(
                    accounting, require_internal_engine_provenance=True
                )
                if (
                    (accounting.factory_id, accounting.sector.value, accounting.process)
                    != (command.scope.factory_id, command.scope.domain, command.scope.process)
                    or accounting.as_of > command.as_of
                    or accounting.quantity_kind != QuantityKind.CURRENCY
                    or accounting.value_origin != ValueOrigin.MEASURED
                    or accounting.financial_authority != FinancialAuthorityStatus.APPROVED
                    or accounting.availability != ResultAvailability.AVAILABLE
                    or issue is None
                    or issue.synthetic_reference
                ):
                    raise ValueError("RECOGNIZED_ACCOUNTING_EVIDENCE_REQUIRED")
            scenario = None
            baseline, assumptions = evidence.scenario_baseline, evidence.scenario_assumptions
            if baseline is not None or assumptions is not None:
                if baseline is None or assumptions is None:
                    raise ValueError("SCOPED_SCENARIO_EVIDENCE_REQUIRED")
                baseline = CostScenarioBaseline.model_validate(
                    baseline.model_dump(warnings="error")
                )
                assumptions = ScenarioAssumptionInput.model_validate(
                    assumptions.model_dump(warnings="error")
                )
                if (baseline.factory_id, baseline.sector.value, baseline.process) != (
                    command.scope.factory_id,
                    command.scope.domain,
                    command.scope.process,
                ) or baseline.period_end > command.as_of:
                    raise ValueError("SCOPED_SCENARIO_EVIDENCE_REQUIRED")
                scenario = evaluate_counterfactual_scenario(baseline=baseline, scenario=assumptions)
        except (PermissionError, ValueError):
            return _EconomicOutcome(
                StageOutcome(Outcome.REJECTED, "ECONOMIC_EVIDENCE_NOT_ADMITTED")
            )
        except Exception:
            return _EconomicOutcome(StageOutcome(Outcome.FAILED, "ECONOMIC_AUTHORITY_FAILED"))
        if accounting is None and scenario is None:
            return _EconomicOutcome(
                StageOutcome(Outcome.UNAVAILABLE, "ECONOMIC_EVIDENCE_UNAVAILABLE")
            )
        dependency_sha = fingerprint(
            "admitted_economics",
            {
                "accounting": accounting.content_sha256 if accounting else None,
                "baseline": baseline.model_dump() if baseline else None,
                "assumptions": assumptions.model_dump() if assumptions else None,
                "result": scenario.content_sha256 if scenario else None,
            },
        )
        return _EconomicOutcome(
            StageOutcome(Outcome.COMPLETED, "INDEPENDENT_BA_EVIDENCE"),
            accounting,
            scenario,
            dependency_sha,
        )


def _customer_monitoring(
    result: MonitoringResult,
    issuance_sha256: str,
) -> tuple[StageOutcome, CustomerMonitoring | None]:
    if not any(
        row.verified is not None and row.verified.issuance.receipt_sha256 == issuance_sha256
        for event in result.events
        for row in event.assessments
    ):
        return StageOutcome(
            Outcome.UNAVAILABLE, "ISSUED_PREDICTION_NOT_VERIFIED_IN_PROJECTION"
        ), None
    actuals = tuple(
        MatchedActualReference(
            event.event.event_id,
            pair.actual.actual.revision_id,
            pair.forecast.link.observation_id,
            pair.forecast.link.row_position,
            pair.actual.receipt_sha256,
        )
        for event in result.events
        if (pair := event.contribution) is not None
        and pair.forecast.issuance.receipt_sha256 == issuance_sha256
    )
    coverage = result.coverage
    metrics = result.metrics if coverage.population_complete else ()
    if not coverage.population_complete:
        stage = StageOutcome(Outcome.PARTIAL, "MONITORING_POPULATION_INCOMPLETE")
    elif not any(metric.availability == ResultAvailability.AVAILABLE for metric in metrics):
        stage = StageOutcome(Outcome.PARTIAL, "MONITORING_METRIC_SUPPORT_UNAVAILABLE")
    elif coverage.unmatched_predictions:
        stage = StageOutcome(Outcome.PARTIAL, "PARTIAL_MATCHED_ACTUAL_SUPPORT")
    else:
        stage = StageOutcome(Outcome.COMPLETED, "OWNER_SUPPORTED_MATCHED_COHORT")
    return stage, CustomerMonitoring(
        result.result_sha256,
        coverage,
        result.metric_protocol,
        result.qualification if metrics else ScientificQualification.UNCONFIRMED,
        metrics,
        actuals,
    )
