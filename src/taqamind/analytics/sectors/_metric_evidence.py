"""Cohort admission and result issuance for the bounded WP05 sector extensions."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    StringConstraints,
    model_validator,
)

from ..contracts import (
    AnalyticsResultEnvelope,
    FinancialAuthorityStatus,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
    ensure_valid_model,
    issue_authoritative_result,
)
from ..kpi_engine import (
    KPICalculationContext,
    ObservationPair,
    _admit_cohort_observations,
    _build_coverage,
)
from ..numeric import MIN_FINANCIAL_EXPONENT, canonical_decimal_str, isolated_financial_context
from .applicability import assert_metric_applicable

Identifier = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


EvidenceTime = Annotated[AwareDatetime, AfterValidator(_utc)]


def duration_microseconds(start: datetime, end: datetime) -> int:
    delta = end - start
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


class EvidenceModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, revalidate_instances="always", allow_inf_nan=False
    )


class EvidenceScope(EvidenceModel):
    factory_id: UUID
    sector: SectorId
    process: Identifier
    measurement_grain: Identifier
    population_id: Identifier


class ReportingWindow(EvidenceModel):
    scope: EvidenceScope
    period_start: EvidenceTime
    period_end: EvidenceTime
    released_at: EvidenceTime

    @model_validator(mode="after")
    def _validate_window(self) -> Self:
        if self.period_start >= self.period_end or self.released_at < self.period_end:
            raise ValueError("INVALID_CLOSED_EVIDENCE_WINDOW")
        return self


class SectorEvent(EvidenceModel):
    scope: EvidenceScope
    record_id: Identifier
    source_event_id: Identifier
    observed_at: EvidenceTime


def bind_window(
    ctx: KPICalculationContext, window: ReportingWindow, expected_count: int
) -> KPICalculationContext:
    ctx = ensure_valid_model(ctx, KPICalculationContext)
    ctx = ctx.model_copy(
        update={
            "period_start": _utc(ctx.period_start),
            "period_end": _utc(ctx.period_end),
            "as_of": _utc(ctx.as_of),
        }
    )
    spec = assert_metric_applicable(metric_id=ctx.metric_id, sector=ctx.sector, process=ctx.process)
    if ctx.measurement_grain != spec.required_grain:
        raise ValueError("METRIC_GRAIN_MISMATCH")
    if window.scope.model_dump() != ctx.model_dump(include=set(EvidenceScope.model_fields)):
        raise ValueError("COHORT_SCOPE_MISMATCH")
    if (ctx.period_start, ctx.period_end) != (window.period_start, window.period_end):
        raise ValueError("COHORT_REPORTING_WINDOW_MISMATCH")
    if ctx.expected_count is not None and ctx.expected_count != expected_count:
        raise ValueError("COHORT_EXPECTED_COUNT_MISMATCH")
    if ctx.expected_denominator_quantity is not None:
        raise ValueError("UNSUPPORTED_EXTERNAL_EXPECTED_QUANTITY")
    if ctx.as_of < window.released_at:
        raise ValueError("COHORT_AUTHORITY_NOT_RELEASED_AS_OF")
    return ctx


def _canonical(value: object) -> object:
    if isinstance(value, Decimal):
        return canonical_decimal_str(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, dict):
        return {key: _canonical(item) for key, item in value.items()}
    if isinstance(value, (frozenset, set)):
        return sorted(value)
    if isinstance(value, (tuple, list)):
        return [_canonical(item) for item in value]
    return value


def evidence_digest(model: BaseModel) -> str:
    body = json.dumps(_canonical(model.model_dump()), sort_keys=True, default=str, allow_nan=False)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def admit_events[T: SectorEvent](
    ctx: KPICalculationContext, rows: tuple[T, ...], row_type: type[T]
) -> tuple[list[T], int, tuple[str, ...]]:
    by_id: dict[str, T] = {}
    digests: dict[str, str] = {}
    pairs = []
    for raw in rows:
        row = ensure_valid_model(raw, row_type)
        digest = evidence_digest(row)
        if row.record_id in digests and digests[row.record_id] != digest:
            raise ValueError(f"CONFLICTING_DUPLICATE_OBSERVATION_IDENTITY:{row.record_id}")
        digests[row.record_id] = digest
        by_id[row.record_id] = row
        pairs.append(
            ObservationPair(
                **row.scope.model_dump(),
                record_id=row.record_id,
                source_event_id=row.source_event_id,
                observed_at=row.observed_at,
                numerator_unit="count",
            )
        )
    admitted, duplicates, _ = _admit_cohort_observations(ctx, pairs, deduplicate_exact=True)
    keys = sorted(pair.record_id for pair in admitted)
    return (
        [by_id[key] for key in keys],
        duplicates,
        tuple(f"row:{key}:{digests[key]}" for key in keys),
    )


def _envelope_decimal(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    if value.is_zero():
        return Decimal(0)
    exponent = value.as_tuple().exponent
    if isinstance(exponent, int) and exponent < MIN_FINANCIAL_EXPONENT:
        with isolated_financial_context():
            rounded = value.quantize(Decimal((0, (1,), MIN_FINANCIAL_EXPONENT)))
        if rounded.is_zero():
            raise ValueError("METRIC_VALUE_BELOW_ENVELOPE_PRECISION")
        return rounded
    return value


def issue_metric(
    ctx: KPICalculationContext,
    *,
    kind: QuantityKind,
    unit: str,
    value: Decimal | None,
    availability: ResultAvailability,
    expected: int,
    submitted: int,
    observed: int,
    duplicate_count: int,
    measured_zeros: int,
    provenance: tuple[str, ...],
    policy: str,
    reasons: tuple[str, ...],
    numerator: Decimal | None = None,
    denominator: Decimal | None = None,
    origin: ValueOrigin = ValueOrigin.MEASURED,
    qualification: ScientificQualification = ScientificQualification.UNCONFIRMED,
    financial: FinancialAuthorityStatus = FinancialAuthorityStatus.NOT_APPLICABLE,
    rejected_count: int = 0,
) -> AnalyticsResultEnvelope:
    scope_fields = set(EvidenceScope.model_fields)
    coverage = _build_coverage(
        expected_count=expected,
        observed_count=observed,
        missing_count=submitted - observed - rejected_count,
        submitted_count=submitted,
        duplicate_ignored_count=duplicate_count,
        measured_zero_count=measured_zeros,
        is_provisional_open_period=False,
        rejected_count=rejected_count,
    )
    return issue_authoritative_result(
        **ctx.model_dump(include=scope_fields),
        period_start=ctx.period_start,
        period_end=ctx.period_end,
        as_of=ctx.as_of,
        metric_id=ctx.metric_id,
        metric_version=ctx.metric_version,
        quantity_kind=kind,
        unit=unit,
        currency=None,
        value_origin=origin,
        availability=availability,
        scientific_qualification=qualification,
        financial_authority=financial,
        value=_envelope_decimal(value),
        coverage=coverage,
        source_provenance=provenance,
        calculation_policy=policy,
        reason_codes=reasons,
        numerator=_envelope_decimal(numerator),
        denominator=_envelope_decimal(denominator),
    )
