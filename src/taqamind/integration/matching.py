"""Resolve exact issued forecast rows against host-approved physical event evidence."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal, Self
from uuid import UUID

from pydantic import Field, model_validator

from taqamind.analytics.prediction_consumer import PredictionConsumer
from taqamind.core.contracts import IndustrialTaskContract, PlatformModule
from taqamind.core.interfaces.dataset_registry import (
    PredictionObservationRegistry,
    RegistryNotFoundError,
    RegistryScopeError,
)
from taqamind.core.interfaces.model_registry import ModelRegistry, ModelScope
from taqamind.core.interfaces.prediction import PredictionStatus, RecordPrediction

from .contracts import IssuanceEvidence, Label, fingerprint
from .issuance import PredictionIssuance
from .measurements import Digest, EvidenceMode, FrozenEvidence, MonitoringTarget, ZonedTime


class MonitoringWindow(FrozenEvidence):
    target: MonitoringTarget
    model_version_id: UUID
    start: ZonedTime
    end: ZonedTime
    as_of: ZonedTime
    owner_policy_ref: Label
    forecast_selection: Literal["unique_eligible_per_event_v1"]
    measurement_selection: Literal["latest_visible_linear_revision_v1"]

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.end <= self.start or self.as_of < self.start:
            raise ValueError("INVALID_MONITORING_WINDOW")
        return self

    @property
    def sha256(self) -> str:
        return fingerprint("monitoring_window", self.model_dump())


class ForecastLink(FrozenEvidence):
    """One exact row linked by an authorized physical-event authority."""

    prediction_id: UUID
    row_position: int = Field(ge=0, strict=True)
    observation_id: UUID
    record_id: UUID | None = None

    @property
    def row_key(self) -> tuple[UUID, int]:
        return self.prediction_id, self.row_position


class PhysicalEvent(FrozenEvidence):
    event_id: UUID
    event_at: ZonedTime
    cutoff_at: ZonedTime | None
    published_at: ZonedTime
    prospective: bool
    authority_ref: Label
    forecasts: tuple[ForecastLink, ...] = Field(max_length=32)

    @model_validator(mode="after")
    def _temporal_reference(self) -> Self:
        if self.cutoff_at is not None and self.cutoff_at > self.event_at:
            raise ValueError("EVENT_CUTOFF_AFTER_PHYSICAL_EVENT")
        return self


class ExpectedEvent(FrozenEvidence):
    """Host inventory of one event and its expected distinct forecast rows."""

    event_id: UUID
    forecast_rows: int = Field(ge=0, le=32, strict=True)


class MonitoringPopulation(FrozenEvidence):
    """Versioned inventory from the trusted event authority, including unmatched predictions."""

    window_sha256: Digest
    population_ref: Label
    events: tuple[PhysicalEvent, ...] = Field(max_length=2048)
    expected_events: tuple[ExpectedEvent, ...] | None = Field(default=None, max_length=2048)

    @model_validator(mode="after")
    def _unique_events(self) -> Self:
        events = {event.event_id for event in self.events}
        if len(events) != len(self.events):
            raise ValueError("DUPLICATE_PHYSICAL_EVENT_IN_POPULATION")
        if self.expected_events is not None:
            expected = {event.event_id for event in self.expected_events}
            if len(expected) != len(self.expected_events) or not events <= expected:
                raise ValueError("CONFLICTING_EXPECTED_EVENT_INVENTORY")
        return self

    @property
    def sha256(self) -> str:
        events = []
        for event in sorted(self.events, key=lambda item: item.event_id):
            forecasts = {
                fingerprint("forecast_link", link.model_dump()): link for link in event.forecasts
            }
            events.append(
                event.model_dump(exclude={"forecasts"})
                | {"forecasts": [forecasts[key].model_dump() for key in sorted(forecasts)]}
            )
        payload = {
            "window": self.window_sha256,
            "population_ref": self.population_ref,
            "events": events,
        }
        if self.expected_events is not None:
            payload["expected_events"] = [
                item.model_dump()
                for item in sorted(self.expected_events, key=lambda row: row.event_id)
            ]
        return fingerprint("authoritative_monitoring_population", payload)


class MatchStatus(StrEnum):
    ELIGIBLE = "eligible_prediction"
    MATCHED = "matched"
    AWAITING_ACTUAL = "prediction_awaiting_actual"
    ORPHAN_ACTUAL = "actual_without_eligible_prediction"
    AMBIGUOUS = "ambiguous_match"
    REJECTED_PREDICTION = "rejected_prediction"
    INVALID_MEASUREMENT = "invalid_measurement_evidence"
    LATE_ACTUAL = "late_actual"
    CORRECTED_ACTUAL = "corrected_actual"
    CONFLICT = "conflicting_duplicate"
    INCOMPATIBLE = "incompatible_scope_or_boundary"
    UNAVAILABLE = "missing_prediction_or_registry_evidence"
    INELIGIBLE_TIME = "prospective_timing_unverified"


@dataclass(frozen=True, slots=True)
class VerifiedForecast:
    link: ForecastLink
    issuance: IssuanceEvidence
    quantity: float


@dataclass(frozen=True, slots=True)
class ForecastAssessment:
    link: ForecastLink
    status: MatchStatus
    reason: str
    verified: VerifiedForecast | None = None


@dataclass(frozen=True, slots=True)
class _Resolved:
    evidence: IssuanceEvidence
    rows: dict[int, RecordPrediction]


class VerifiedPredictionMatcher:
    """Shares WP02 issuance trust and BA's existing model/lineage validation."""

    def __init__(
        self,
        *,
        resolve_issuance: Callable[[ModelScope, UUID], PredictionIssuance | None],
        resolve_task: Callable[[ModelScope], IndustrialTaskContract],
        models: ModelRegistry,
        observations: PredictionObservationRegistry,
    ) -> None:
        self._resolve_issuance = resolve_issuance
        self._resolve_task = resolve_task
        self._models = models
        self._observations = observations

    def _resolve(
        self,
        window: MonitoringWindow,
        prediction_id: UUID,
    ) -> _Resolved | tuple[MatchStatus, str]:
        target = window.target
        try:
            record = self._resolve_issuance(target.scope, prediction_id)
            if not isinstance(record, PredictionIssuance):
                return MatchStatus.UNAVAILABLE, "ISSUANCE_UNAVAILABLE"
            issued, evidence = record.resolve()
            if (
                evidence.prediction_id != prediction_id
                or ModelScope.from_identity(evidence.model) != target.scope
                or evidence.model.model_version_id != window.model_version_id
                or evidence.model.contract_version != target.contract_version
                or evidence.model.task_version != target.task_version
                or evidence.model.target_version != target.target_version
            ):
                return MatchStatus.INCOMPATIBLE, "ISSUED_SCOPE_MODEL_OR_CONTRACT_MISMATCH"
            synthetic = target.evidence_mode == EvidenceMode.SYNTHETIC_REFERENCE
            if synthetic != evidence.synthetic_reference:
                return MatchStatus.INCOMPATIBLE, "SYNTHETIC_AND_OPERATIONAL_EVIDENCE_MISMATCH"
            task = self._resolve_task(target.scope)
            target.validate_catalog(task)
            if task.module == PlatformModule.ENERGY_EFFICIENCY and not synthetic:
                return MatchStatus.INCOMPATIBLE, "OPERATIONAL_ENERGY_PREDICTION_NOT_AUTHORIZED"
            consumer = PredictionConsumer(
                resolve_result=lambda scope, key: (
                    issued if scope == target.scope and key == prediction_id else None
                ),
                resolve_task=lambda _: task,
                models=self._models,
                observations=self._observations,
            )
            consumer.load(target.scope, prediction_id)
            if issued.result.target_unit != target.unit or evidence.cutoff != "pre_production":
                return MatchStatus.INCOMPATIBLE, "ISSUED_UNIT_OR_STAGE_MISMATCH"
            return _Resolved(
                evidence,
                {
                    row.row_position: row
                    for row in issued.result.predictions
                    if row.row_position is not None
                },
            )
        except RegistryNotFoundError:
            return MatchStatus.UNAVAILABLE, "PREDICTION_REGISTRY_EVIDENCE_MISSING"
        except (TypeError, ValueError, RegistryScopeError):
            return MatchStatus.INCOMPATIBLE, "ISSUANCE_OR_REGISTRY_VERIFICATION_REJECTED"

    def assess(
        self,
        window: MonitoringWindow,
        population: MonitoringPopulation,
    ) -> tuple[tuple[PhysicalEvent, tuple[ForecastAssessment, ...]], ...]:
        """The calling monitoring host must authorize the window and admit the population."""
        window = window.validated()
        population = population.validated()
        if population.window_sha256 != window.sha256:
            raise ValueError("MONITORING_POPULATION_SCOPE_MISMATCH")
        cached: dict[UUID, _Resolved | tuple[MatchStatus, str]] = {}
        owner_keys: dict[tuple[UUID, int], set[tuple[UUID, ForecastLink]]] = {}
        for event in population.events:
            if not window.start <= event.event_at < window.end or event.event_at > window.as_of:
                raise ValueError("PHYSICAL_EVENT_OUTSIDE_MONITORING_WINDOW")
            if event.published_at > window.as_of:
                raise ValueError("PHYSICAL_EVENT_NOT_AVAILABLE_AS_OF")
            for link in event.forecasts:
                owner_keys.setdefault(link.row_key, set()).add((event.event_id, link))
        conflicts = {key for key, bindings in owner_keys.items() if len(bindings) != 1}
        result = []
        for event in sorted(population.events, key=lambda value: value.event_id):
            assessments = []
            for link in sorted(
                set(event.forecasts),
                key=lambda row: (row.row_key, row.observation_id, str(row.record_id)),
            ):
                if link.row_key in conflicts:
                    assessments.append(
                        ForecastAssessment(link, MatchStatus.CONFLICT, "CONFLICTING_EVENT_ROW_LINK")
                    )
                    continue
                if link.prediction_id not in cached:
                    cached[link.prediction_id] = self._resolve(window, link.prediction_id)
                assessments.append(
                    self._assess_row(window, event, link, cached[link.prediction_id])
                )
            result.append((event, tuple(assessments)))
        return tuple(result)

    @staticmethod
    def _assess_row(
        window: MonitoringWindow,
        event: PhysicalEvent,
        link: ForecastLink,
        resolved: _Resolved | tuple[MatchStatus, str],
    ) -> ForecastAssessment:
        if isinstance(resolved, tuple):
            return ForecastAssessment(link, *resolved)
        evidence = resolved.evidence
        if evidence.issued_at > window.as_of:
            return ForecastAssessment(link, MatchStatus.UNAVAILABLE, "ISSUANCE_NOT_AVAILABLE_AS_OF")
        row = resolved.rows.get(link.row_position)
        if (
            row is None
            or row.observation_id != link.observation_id
            or row.record_id != link.record_id
        ):
            return ForecastAssessment(
                link, MatchStatus.INCOMPATIBLE, "PRODUCER_ROW_IDENTITY_MISMATCH"
            )
        if row.status != PredictionStatus.SUCCEEDED or row.predicted_value is None:
            return ForecastAssessment(
                link, MatchStatus.REJECTED_PREDICTION, row.rejection_reason or "REJECTED"
            )
        if (
            not event.prospective
            or event.cutoff_at is None
            or not evidence.producer_finished_at <= evidence.issued_at < event.cutoff_at
        ):
            return ForecastAssessment(
                link, MatchStatus.INELIGIBLE_TIME, "PROSPECTIVE_EVENT_CUTOFF_NOT_PROVEN"
            )
        return ForecastAssessment(
            link,
            MatchStatus.ELIGIBLE,
            "VERIFIED_PROSPECTIVE_ROW",
            VerifiedForecast(link, evidence, row.predicted_value),
        )
