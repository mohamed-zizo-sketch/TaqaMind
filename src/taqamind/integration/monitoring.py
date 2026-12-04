"""Bounded monitoring cohorts and ML-authoritative matched regression metrics."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields
from decimal import Decimal
from math import fsum
from threading import Lock
from uuid import UUID

import numpy as np
from pydantic import Field, field_validator

from taqamind.analytics.contracts import ResultAvailability, ScientificQualification
from taqamind.analytics.numeric import isolated_financial_context, parse_financial_decimal
from taqamind.core.automl._metrics import METRIC_PROTOCOL, compute_regression_metrics
from taqamind.core.interfaces.training import RegressionMetric

from .contracts import Label, fingerprint
from .matching import (
    ForecastAssessment,
    MatchStatus,
    MonitoringPopulation,
    MonitoringWindow,
    PhysicalEvent,
    VerifiedForecast,
    VerifiedPredictionMatcher,
)
from .measurements import ActualOutcomeAuthority, AdmittedMeasurement, EvidenceMode, FrozenEvidence

_METRICS = tuple(RegressionMetric)


class MonitoringSupportPolicy(FrozenEvidence):
    """Monitoring denominator and minimum support are set by the authorized owner."""

    policy_ref: Label
    minimum_samples: int = Field(ge=1, strict=True)
    minimum_coverage: Decimal
    late_grace_seconds: int = Field(ge=0, strict=True)

    @field_validator("minimum_coverage", mode="before")
    @classmethod
    def _coverage_fraction(cls, value: object) -> Decimal:
        amount = parse_financial_decimal(value, allow_negative=False)
        if amount > 1:
            raise ValueError("COVERAGE_THRESHOLD_MUST_BE_FRACTION")
        return amount


@dataclass(frozen=True, slots=True)
class MetricPoint:
    name: str
    unit: str
    value: float | None
    availability: ResultAvailability
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class MatchedContribution:
    contribution_id: str
    revision_sha256: str
    forecast: VerifiedForecast
    actual: AdmittedMeasurement
    late: bool
    corrected: bool


@dataclass(frozen=True, slots=True)
class EventMatch:
    event: PhysicalEvent
    assessments: tuple[ForecastAssessment, ...]
    status: MatchStatus
    eligible_count: int
    visible_actuals: tuple[AdmittedMeasurement, ...]
    contribution: MatchedContribution | None = None


@dataclass(frozen=True, slots=True)
class CohortCoverage:
    eligible_predictions: int
    matched_usable_actuals: int
    unmatched_predictions: int
    rejected_predictions: int
    ineligible_prediction_references: int
    invalid_measurements: int
    ambiguous_events: int
    orphan_actual_events: int
    late_contributions: int
    corrected_contributions: int
    matched_fraction: Decimal | None
    expected_events: int | None
    expected_forecast_references: int | None
    missing_events: int
    forecast_inventory_mismatches: int
    unresolved_forecast_references: int
    unlisted_actual_events: int
    expected_actual_events_without_event_evidence: int
    population_complete: bool


@dataclass(frozen=True, slots=True)
class MonitoringResult:
    window: MonitoringWindow
    population_sha256: str
    result_sha256: str
    events: tuple[EventMatch, ...]
    coverage: CohortCoverage
    metrics: tuple[MetricPoint, ...]
    qualification: ScientificQualification
    metric_protocol: str = METRIC_PROTOCOL


def _metric_unit(metric: str, unit: str) -> str:
    return "ratio" if metric in {"wape", "r2"} else unit


def _unavailable(unit: str, reason: str) -> tuple[MetricPoint, ...]:
    return tuple(
        MetricPoint(
            str(metric),
            _metric_unit(str(metric), unit),
            None,
            ResultAvailability.UNAVAILABLE,
            reason,
        )
        for metric in (*_METRICS, "bias")
    )


def regression_points(
    actual: tuple[float, ...],
    predicted: tuple[float, ...],
    *,
    unit: str,
) -> tuple[MetricPoint, ...]:
    """Use Core's regression reducer; bias means prediction minus observation."""
    if not actual and not predicted:
        return _unavailable(unit, "NO_VALID_PAIRS")
    basic = compute_regression_metrics(
        y_true=np.asarray(actual, dtype=float),
        y_pred=np.asarray(predicted, dtype=float),
        metrics=_METRICS,
    )
    result = [
        MetricPoint(
            row.metric.value,
            _metric_unit(row.metric.value, unit),
            row.value,
            ResultAvailability.UNDEFINED if row.value is None else ResultAvailability.AVAILABLE,
            row.undefined_reason,
        )
        for row in basic
    ]
    # Each actual is admitted by the physical unit authority. Reduce mean residual
    # with scaled finite terms and let Core decide domain-specific undefined metrics.
    n = len(actual)
    bias = fsum(p / n - a / n for p, a in zip(predicted, actual, strict=True))
    result.append(MetricPoint("bias", unit, bias, ResultAvailability.AVAILABLE))
    return tuple(result)


class PerformanceMonitor:
    """Project bounded, authorized as-of evidence without mutating either engine."""

    def __init__(
        self,
        *,
        authorize: Callable[[object, MonitoringWindow], bool],
        resolve_population: Callable[[MonitoringWindow], MonitoringPopulation],
        resolve_support: Callable[[MonitoringWindow], MonitoringSupportPolicy],
        actuals: ActualOutcomeAuthority,
        matcher: VerifiedPredictionMatcher,
        projection_capacity: int = 256,
    ) -> None:
        if type(projection_capacity) is not int or projection_capacity < 1:
            raise ValueError("MONITORING_PROJECTION_CAPACITY_MUST_BE_POSITIVE")
        self._authorize = authorize
        self._resolve_population = resolve_population
        self._resolve_support = resolve_support
        self._actuals = actuals
        self._matcher = matcher
        self._capacity = projection_capacity
        self._lock = Lock()
        self._policies: dict[tuple[str, str], str] = {}
        self._projections: dict[tuple[str, str], MonitoringResult] = {}
        self._references: dict[str, MonitoringResult] = {}

    def _authorized_window(self, principal: object, window: MonitoringWindow) -> MonitoringWindow:
        if not isinstance(window, MonitoringWindow):
            raise TypeError("MONITORING_WINDOW_REQUIRED")
        window = window.validated()
        if self._authorize(principal, window) is not True:
            raise PermissionError("MONITORING_NOT_AUTHORIZED")
        return window

    def replay(
        self, principal: object, window: MonitoringWindow, result_sha256: str
    ) -> MonitoringResult:
        """Return exact historical evidence after rechecking both read entitlements."""
        window = self._authorized_window(principal, window)
        self._actuals.check_read(principal, window.target)
        with self._lock:
            result = self._references.get(result_sha256)
        if result is None or result.window.sha256 != window.sha256:
            raise LookupError("MONITORING_PROJECTION_UNAVAILABLE")
        return result

    def project(self, principal: object, window: MonitoringWindow) -> MonitoringResult:
        window = self._authorized_window(principal, window)
        policy = self._resolve_support(window).validated()
        if policy.policy_ref != window.owner_policy_ref:
            raise ValueError("MONITORING_OWNER_POLICY_MISMATCH")
        population = self._resolve_population(window).validated()
        actuals: dict[UUID, list[AdmittedMeasurement]] = {}
        for revision in self._actuals.visible(principal, window.target, as_of=window.as_of):
            actuals.setdefault(revision.actual.event_id, []).append(revision)
        policy_key = (
            fingerprint("monitoring_target", window.target.model_dump()),
            policy.policy_ref,
        )
        policy_sha = fingerprint("monitoring_support_policy", policy.model_dump())
        population_sha = population.sha256
        projection_key = (window.sha256, population.population_ref)
        with self._lock:
            prior = self._projections.get(projection_key)
            self._check_binding(policy_key, policy_sha, prior, population_sha)
            if prior is not None:
                return prior
        assessed = self._matcher.assess(window, population)
        expected = {row.event_id: row.forecast_rows for row in population.expected_events or ()}
        events = tuple(
            _match_event(
                window,
                policy,
                event,
                predictions,
                tuple(actuals.get(event.event_id, ())),
                inventory_complete=expected.get(event.event_id, len(predictions))
                == len(predictions),
            )
            for event, predictions in assessed
        )
        visible_in_window = {
            event_id
            for event_id, revisions in actuals.items()
            if any(
                window.start <= revision.actual.observed_at < window.end for revision in revisions
            )
        }
        coverage = _coverage(events, population, visible_in_window)
        metrics = _project_metrics(window, policy, events, coverage)
        if not any(point.availability == ResultAvailability.AVAILABLE for point in metrics):
            qualification = ScientificQualification.UNCONFIRMED
        elif window.target.evidence_mode == EvidenceMode.SYNTHETIC_REFERENCE:
            qualification = ScientificQualification.SYNTHETIC_REFERENCE
        else:
            qualification = ScientificQualification.QUALIFIED
        digest = fingerprint(
            "monitoring_result",
            {
                "window_sha256": window.sha256,
                "population_sha256": population_sha,
                "support": policy.model_dump(),
                "metric_protocol": METRIC_PROTOCOL,
                "coverage": {
                    field.name: getattr(coverage, field.name) for field in fields(coverage)
                },
                "events": [
                    {
                        "event": row.event.event_id,
                        "event_status": row.status,
                        "predictions": [
                            {
                                "row": a.link.model_dump(),
                                "status": a.status,
                                "reason": a.reason,
                                "receipt": a.verified.issuance.receipt_sha256
                                if a.verified
                                else None,
                            }
                            for a in row.assessments
                        ],
                        "visible_actuals": [r.receipt_sha256 for r in row.visible_actuals],
                        "matched_revision": row.contribution.revision_sha256
                        if row.contribution
                        else None,
                    }
                    for row in events
                ],
            },
        )
        result = MonitoringResult(
            window, population_sha, digest, events, coverage, metrics, qualification
        )
        with self._lock:
            prior = self._projections.get(projection_key)
            self._check_binding(policy_key, policy_sha, prior, population_sha)
            if prior is not None:
                return prior
            self._policies[policy_key] = policy_sha
            self._projections[projection_key] = result
            self._references[digest] = result
        return result

    def _check_binding(
        self,
        policy_key: tuple[str, str],
        policy_sha: str,
        prior: MonitoringResult | None,
        population_sha: str,
    ) -> None:
        if self._policies.get(policy_key, policy_sha) != policy_sha:
            raise ValueError("CONFLICTING_MONITORING_OWNER_POLICY")
        if prior is not None and prior.population_sha256 != population_sha:
            raise ValueError("CONFLICTING_MONITORING_POPULATION")
        if prior is None and len(self._projections) >= self._capacity:
            raise ValueError("MONITORING_PROJECTION_CAPACITY_REACHED")


def _match_event(
    window: MonitoringWindow,
    policy: MonitoringSupportPolicy,
    event: PhysicalEvent,
    assessments: tuple[ForecastAssessment, ...],
    actuals: tuple[AdmittedMeasurement, ...],
    *,
    inventory_complete: bool,
) -> EventMatch:
    eligible = [a.verified for a in assessments if a.verified is not None]

    def outcome(status: MatchStatus, contribution: MatchedContribution | None = None) -> EventMatch:
        return EventMatch(event, assessments, status, len(eligible), actuals, contribution)

    if len(eligible) > 1 or (eligible and len(actuals) > 1):
        return outcome(MatchStatus.AMBIGUOUS)
    if not eligible:
        if actuals and inventory_complete and not any(_unresolved(a, event) for a in assessments):
            return outcome(MatchStatus.ORPHAN_ACTUAL)
        return outcome(assessments[0].status if assessments else MatchStatus.UNAVAILABLE)
    if not actuals:
        return outcome(MatchStatus.AWAITING_ACTUAL)
    forecast, actual = eligible[0], actuals[0]
    if actual.actual.record_id is not None and actual.actual.record_id != forecast.link.record_id:
        return outcome(MatchStatus.INCOMPATIBLE)
    if actual.normalized_quantity is None or actual.actual.observed_at < event.event_at:
        return outcome(MatchStatus.INVALID_MEASUREMENT)
    if actual.actual.available_at <= forecast.issuance.issued_at:
        return outcome(MatchStatus.INELIGIBLE_TIME)
    late = (actual.admitted_at - event.event_at).total_seconds() > policy.late_grace_seconds
    corrected = actual.actual.supersedes_revision_id is not None
    logical = fingerprint(
        "monitoring_contribution",
        {
            "target": window.target.model_dump(),
            "model_version_id": window.model_version_id,
            "forecast_selection": window.forecast_selection,
            "event_id": event.event_id,
            "forecast": forecast.link.model_dump(),
            "issued_receipt_sha": forecast.issuance.receipt_sha256,
        },
    )
    revision = fingerprint(
        "monitoring_contribution_revision",
        {
            "contribution_id": logical,
            "actual_receipt_sha": actual.receipt_sha256,
            "event_authority": event.authority_ref,
            "event_at": event.event_at,
            "cutoff": event.cutoff_at,
        },
    )
    status = (
        MatchStatus.CORRECTED_ACTUAL
        if corrected
        else (MatchStatus.LATE_ACTUAL if late else MatchStatus.MATCHED)
    )
    return outcome(
        status, MatchedContribution(logical, revision, forecast, actual, late, corrected)
    )


def _unresolved(assessment: ForecastAssessment, event: PhysicalEvent) -> bool:
    return assessment.status in {
        MatchStatus.UNAVAILABLE,
        MatchStatus.INCOMPATIBLE,
        MatchStatus.CONFLICT,
    } or (
        assessment.status == MatchStatus.INELIGIBLE_TIME
        and event.prospective
        and event.cutoff_at is None
    )


def _coverage(
    events: tuple[EventMatch, ...], population: MonitoringPopulation, visible_actuals: set[UUID]
) -> CohortCoverage:
    eligible = sum(event.eligible_count for event in events)
    contributions = [event.contribution for event in events if event.contribution is not None]
    size = len(contributions)
    rejected = sum(
        a.status == MatchStatus.REJECTED_PREDICTION for e in events for a in e.assessments
    )
    total = sum(len(e.assessments) for e in events)
    present = {event.event.event_id: len(event.assessments) for event in events}
    expected = {event.event_id: event.forecast_rows for event in population.expected_events or ()}
    declared = population.expected_events is not None
    missing = expected.keys() - present.keys()
    mismatches = sum(
        expected[event_id] != present[event_id] for event_id in expected.keys() & present.keys()
    )
    unresolved = sum(_unresolved(a, e.event) for e in events for a in e.assessments)
    ambiguous = sum(e.status == MatchStatus.AMBIGUOUS for e in events)
    with isolated_financial_context():
        fraction = Decimal(size) / eligible if eligible else None
    return CohortCoverage(
        eligible,
        size,
        eligible - size,
        rejected,
        total - eligible - rejected,
        sum(e.status == MatchStatus.INVALID_MEASUREMENT for e in events),
        ambiguous,
        sum(e.status == MatchStatus.ORPHAN_ACTUAL for e in events),
        sum(c.late for c in contributions),
        sum(c.corrected for c in contributions),
        fraction,
        len(expected) if declared else None,
        sum(expected.values()) if declared else None,
        len(missing),
        mismatches,
        unresolved,
        len(visible_actuals - (expected.keys() if declared else present.keys())),
        len(visible_actuals & missing),
        declared and not (missing or mismatches or unresolved or ambiguous),
    )


def _project_metrics(
    window: MonitoringWindow,
    policy: MonitoringSupportPolicy,
    events: tuple[EventMatch, ...],
    coverage: CohortCoverage,
) -> tuple[MetricPoint, ...]:
    unit = window.target.unit
    pairs = [
        (float(e.contribution.actual.normalized_quantity), e.contribution.forecast.quantity)
        for e in events
        if e.contribution is not None and e.contribution.actual.normalized_quantity is not None
    ]
    if not pairs:
        return _unavailable(unit, "NO_VALID_PAIRS")
    if coverage.matched_usable_actuals < policy.minimum_samples:
        return _unavailable(unit, "OWNER_MINIMUM_SAMPLE_COUNT_NOT_MET")
    if coverage.matched_fraction is None or coverage.matched_fraction < policy.minimum_coverage:
        return _unavailable(unit, "OWNER_MINIMUM_COVERAGE_NOT_MET")
    actual, predicted = zip(*pairs, strict=True)
    return regression_points(actual, predicted, unit=unit)
