"""Shared physical KPI & material valuation ratio primitives (BA-WP02 + F06-F09 Closure)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .contracts import (
    AnalyticsResultEnvelope,
    CoverageSupport,
    FinancialAuthorityStatus,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    SectorId,
    ValueOrigin,
    ensure_valid_model,
    issue_authoritative_result,
)
from .numeric import (
    admit_physical_to_decimal,
    canonical_decimal_str,
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    quantize_currency_amount,
    validate_currency_code,
)
from .units import AnalyticsUnitAuthority, DensitySpec, FabricConversionSpec

_QUALIFICATION_RANK: dict[ScientificQualification, int] = {
    ScientificQualification.QUALIFIED: 0,
    ScientificQualification.SYNTHETIC_REFERENCE: 1,
    ScientificQualification.UNCONFIRMED: 2,
    ScientificQualification.COLLECTION_ONLY: 3,
    ScientificQualification.NON_DECISION_PROXY: 4,
    ScientificQualification.BLOCKED: 5,
}

_PRODUCTION_DENOMINATOR_KINDS = frozenset(
    {
        QuantityKind.MASS,
        QuantityKind.VOLUME,
        QuantityKind.LENGTH,
        QuantityKind.AREA,
        QuantityKind.COUNT,
    }
)


class ObservationPair(BaseModel):
    """Single observation record aligned to grain/scope prior to KPI aggregation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    record_id: str = Field(min_length=1)
    source_event_id: str | None = None
    observed_at: datetime | None = None
    factory_id: UUID
    sector: SectorId
    process: str = Field(min_length=1)
    measurement_grain: str = Field(min_length=1)
    population_id: str = Field(min_length=1)
    numerator: Decimal | None = None
    numerator_unit: str = Field(min_length=1)
    denominator: Decimal | None = None
    denominator_unit: str | None = None
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.UNCONFIRMED

    @field_validator("numerator", "denominator", mode="before")
    @classmethod
    def _validate_nums(cls, v: Any) -> Decimal | None:
        if v is None:
            return None
        return admit_physical_to_decimal(v, allow_negative=True)

    @model_validator(mode="after")
    def _validate_observation_invariants(self) -> Self:
        if self.observed_at is not None and self.observed_at.utcoffset() is None:
            raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:observed_at")
        if self.source_event_id is not None and not self.source_event_id.strip():
            raise ValueError("EMPTY_SOURCE_EVENT_ID")
        if (
            self.origin == ValueOrigin.PREDICTED
            and self.qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("PREDICTED_OBSERVATION_CANNOT_BE_MEASURED_QUALIFIED")
        if (
            self.origin == ValueOrigin.SCENARIO
            and self.qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("SCENARIO_OBSERVATION_CANNOT_BE_SCIENTIFICALLY_QUALIFIED")
        if (
            self.origin == ValueOrigin.DESCRIPTIVE_PROXY
            and self.qualification == ScientificQualification.QUALIFIED
        ):
            raise ValueError("PROXY_OBSERVATION_CANNOT_BE_SCIENTIFICALLY_QUALIFIED")
        return self

    def content_digest(self) -> str:
        """Canonical payload digest for exact vs conflicting duplicate detection."""

        body = {
            "record_id": self.record_id,
            "source_event_id": self.source_event_id,
            "observed_at": None if self.observed_at is None else self.observed_at.isoformat(),
            "factory_id": str(self.factory_id),
            "sector": self.sector.value,
            "process": self.process,
            "measurement_grain": self.measurement_grain,
            "population_id": self.population_id,
            "numerator": None if self.numerator is None else canonical_decimal_str(self.numerator),
            "numerator_unit": self.numerator_unit,
            "denominator": (
                None if self.denominator is None else canonical_decimal_str(self.denominator)
            ),
            "denominator_unit": self.denominator_unit,
            "origin": self.origin.value,
            "qualification": self.qualification.value,
        }
        raw = json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
            "utf-8"
        )
        return hashlib.sha256(raw).hexdigest()


class KPICalculationContext(BaseModel):
    """Explicit scope & temporal boundary for shared KPI aggregation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    factory_id: UUID
    sector: SectorId
    process: str = Field(min_length=1)
    measurement_grain: str = Field(min_length=1)
    population_id: str = Field(min_length=1)
    period_start: datetime
    period_end: datetime
    as_of: datetime
    metric_id: str = Field(min_length=1)
    metric_version: str = Field(default="1.0.0", min_length=1)
    expected_count: int | None = Field(default=None, ge=0)
    expected_denominator_quantity: Decimal | None = None
    require_closed_period: bool = True
    calculation_policy: str = Field(default="ratio_of_sums_v1", min_length=1)

    @field_validator("expected_denominator_quantity", mode="before")
    @classmethod
    def _validate_exp_den(cls, v: Any) -> Decimal | None:
        if v is None:
            return None
        return admit_physical_to_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_temporal_bounds(self) -> Self:
        for dt, name in (
            (self.period_start, "period_start"),
            (self.period_end, "period_end"),
            (self.as_of, "as_of"),
        ):
            if dt.utcoffset() is None:
                raise ValueError(f"TIMESTAMP_MUST_BE_TIMEZONE_AWARE:{name}")
        if self.period_start > self.period_end:
            raise ValueError("INVALID_PERIOD_RANGE:period_start_after_period_end")
        return self


class MixNormalizationResult(BaseModel):
    """Fixed-weight mix-normalization decomposition (Iron D13 / E07.MIX & Food R02)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    availability: ResultAvailability
    observed_aggregate: Decimal | None = None
    matched_cohort_aggregate: Decimal | None = None
    fixed_weight_standardized: Decimal | None = None
    mix_effect: Decimal | None = None
    within_group_delta: Decimal | None = None
    excluded_groups: tuple[str, ...] = ()
    unit: str
    reason_code: str = "OK"


def _validate_scope_and_time(obs: ObservationPair, ctx: KPICalculationContext) -> None:
    if obs.factory_id != ctx.factory_id:
        raise ValueError(f"CROSS_FACTORY_AGGREGATION_FORBIDDEN:{obs.record_id}")
    if obs.sector != ctx.sector or obs.process != ctx.process:
        raise ValueError(f"SECTOR_OR_PROCESS_MISMATCH:{obs.record_id}")
    if obs.measurement_grain != ctx.measurement_grain:
        raise ValueError(f"MEASUREMENT_GRAIN_MISMATCH:{obs.record_id}")
    if obs.population_id != ctx.population_id:
        raise ValueError(f"POPULATION_IDENTITY_MISMATCH:{obs.record_id}")
    if obs.observed_at is not None:
        if obs.observed_at < ctx.period_start or obs.observed_at > ctx.period_end:
            raise ValueError(f"OBSERVATION_OUTSIDE_REPORTING_PERIOD:{obs.record_id}")
        if obs.observed_at > ctx.as_of:
            raise ValueError(f"OBSERVATION_AFTER_AS_OF_CUTOFF:{obs.record_id}")


def _admit_cohort_observations(
    ctx: KPICalculationContext,
    observations: list[ObservationPair] | tuple[ObservationPair, ...],
    *,
    deduplicate_exact: bool = False,
) -> tuple[list[ObservationPair], int, tuple[str, ...]]:
    """Shared cohort admission preventing silent duplicates and conflicting physical events."""

    seen_records: dict[str, str] = {}
    seen_physical_events: dict[str, str] = {}
    admitted: list[ObservationPair] = []
    duplicate_ignored = 0
    provenances: list[str] = []

    for raw_obs in observations:
        obs = ensure_valid_model(raw_obs, ObservationPair)
        _validate_scope_and_time(obs, ctx)
        digest = obs.content_digest()

        if obs.record_id in seen_records:
            if seen_records[obs.record_id] != digest:
                raise ValueError(f"CONFLICTING_DUPLICATE_OBSERVATION_IDENTITY:{obs.record_id}")
            if not deduplicate_exact:
                raise ValueError(f"DUPLICATE_OBSERVATION_IDENTITY:{obs.record_id}")
            duplicate_ignored += 1
            continue

        if obs.source_event_id is not None:
            if obs.source_event_id in seen_physical_events:
                raise ValueError(
                    f"DUPLICATE_PHYSICAL_SOURCE_EVENT:{obs.source_event_id}:{obs.record_id}"
                )
            seen_physical_events[obs.source_event_id] = obs.record_id

        seen_records[obs.record_id] = digest
        admitted.append(obs)
        provenances.append(obs.record_id)

    return admitted, duplicate_ignored, tuple(provenances) or ("empty_cohort",)


def _resolve_cohort_origin_and_qualification(
    observations: list[ObservationPair] | tuple[ObservationPair, ...],
) -> tuple[ValueOrigin, ScientificQualification]:
    """Derive truthful conservative origin and qualification from admitted observation inputs."""

    if not observations:
        return ValueOrigin.MEASURED, ScientificQualification.UNCONFIRMED

    origins = {obs.origin for obs in observations}
    non_actual_origins = origins & {
        ValueOrigin.PREDICTED,
        ValueOrigin.SCENARIO,
        ValueOrigin.DESCRIPTIVE_PROXY,
    }
    if non_actual_origins and len(origins) > 1:
        raise ValueError(f"INCOMPATIBLE_VALUE_ORIGINS_MIXED:{sorted(o.value for o in origins)}")
    resolved_origin = next(iter(origins)) if len(origins) == 1 else ValueOrigin.ALLOCATED

    resolved_qual = max(
        (obs.qualification for obs in observations),
        key=lambda q: _QUALIFICATION_RANK[q],
    )
    if (
        resolved_origin
        in {ValueOrigin.PREDICTED, ValueOrigin.SCENARIO, ValueOrigin.DESCRIPTIVE_PROXY}
        and resolved_qual == ScientificQualification.QUALIFIED
    ):
        resolved_qual = ScientificQualification.UNCONFIRMED
    return resolved_origin, resolved_qual


def _validate_ratio_dimensions(
    *,
    unit_authority: AnalyticsUnitAuthority,
    canonical_numerator_unit: str,
    canonical_denominator_unit: str,
    output_unit: str,
    output_quantity_kind: QuantityKind,
    percentage: bool,
) -> None:
    """Enforce source-grounded dimensional compatibility between inputs and output ratio."""

    num_sym, num_kind = unit_authority.classify_unit(canonical_numerator_unit)
    den_sym, den_kind = unit_authority.classify_unit(canonical_denominator_unit)
    expected_compound = f"{num_sym}/{den_sym}"

    if num_kind == den_kind:
        if output_quantity_kind != QuantityKind.DIMENSIONLESS_RATIO:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:same_kind_{num_kind.value}_"
                f"requires_dimensionless_ratio_got_{output_quantity_kind.value}"
            )
        if percentage:
            if output_unit != "%":
                raise ValueError(
                    f"INVALID_RATIO_DIMENSIONAL_CLAIM:percentage_ratio_requires_%_got_{output_unit}"
                )
        elif output_unit not in {"ratio", expected_compound}:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:expected_ratio_or_{expected_compound}_got_{output_unit}"
            )
        return

    if percentage:
        raise ValueError(
            f"INVALID_RATIO_DIMENSIONAL_CLAIM:cannot_apply_percentage_to_cross_kind_"
            f"{num_kind.value}_over_{den_kind.value}"
        )

    if num_kind == QuantityKind.ELECTRICAL_ENERGY and den_kind in _PRODUCTION_DENOMINATOR_KINDS:
        if output_quantity_kind != QuantityKind.SPECIFIC_ELECTRICAL_ENERGY:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:electrical_over_{den_kind.value}_"
                f"requires_specific_electrical_energy_got_{output_quantity_kind.value}"
            )
        if output_unit != expected_compound:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:expected_{expected_compound}_got_{output_unit}"
            )
        return

    if num_kind == QuantityKind.THERMAL_ENERGY and den_kind in _PRODUCTION_DENOMINATOR_KINDS:
        if output_quantity_kind != QuantityKind.SPECIFIC_THERMAL_ENERGY:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:thermal_over_{den_kind.value}_"
                f"requires_specific_thermal_energy_got_{output_quantity_kind.value}"
            )
        if output_unit != expected_compound:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:expected_{expected_compound}_got_{output_unit}"
            )
        return

    if num_kind in _PRODUCTION_DENOMINATOR_KINDS and den_kind == QuantityKind.TIME:
        if output_quantity_kind != QuantityKind.THROUGHPUT_RATE:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:production_over_time_"
                f"requires_throughput_rate_got_{output_quantity_kind.value}"
            )
        if output_unit != expected_compound:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:expected_{expected_compound}_got_{output_unit}"
            )
        return

    if num_kind in _PRODUCTION_DENOMINATOR_KINDS and den_kind in _PRODUCTION_DENOMINATOR_KINDS:
        if output_quantity_kind != QuantityKind.PHYSICAL_INTENSITY:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:cross_production_intensity_"
                f"requires_physical_intensity_got_{output_quantity_kind.value}"
            )
        if output_unit != expected_compound:
            raise ValueError(
                f"INVALID_RATIO_DIMENSIONAL_CLAIM:expected_{expected_compound}_got_{output_unit}"
            )
        return

    raise ValueError(
        f"UNSUPPORTED_RATIO_DIMENSIONAL_COMBINATION:{num_kind.value}_over_{den_kind.value}"
    )


def _period_closure_state(ctx: KPICalculationContext) -> tuple[bool, bool]:
    """Return (withhold_unclosed_period, is_provisional_open_period)."""

    if ctx.as_of < ctx.period_end:
        if ctx.require_closed_period:
            return True, False
        return False, True
    return False, False


def _build_coverage(
    *,
    expected_count: int | None,
    observed_count: int,
    missing_count: int,
    submitted_count: int,
    duplicate_ignored_count: int,
    measured_zero_count: int,
    is_provisional_open_period: bool,
    rejected_count: int = 0,
    expected_quantity: Decimal | None = None,
    observed_quantity: Decimal | None = None,
) -> CoverageSupport:
    absent = 0 if expected_count is None else max(0, expected_count - submitted_count)
    return CoverageSupport(
        expected_count=expected_count,
        observed_count=observed_count,
        missing_count=missing_count,
        submitted_count=submitted_count,
        absent_expected_count=absent,
        duplicate_ignored_count=duplicate_ignored_count,
        measured_zero_count=measured_zero_count,
        is_provisional_open_period=is_provisional_open_period,
        rejected_count=rejected_count,
        expected_quantity=expected_quantity,
        observed_quantity=observed_quantity,
    )


def compute_support_coverage(
    *,
    ctx: KPICalculationContext,
    observations: list[ObservationPair] | tuple[ObservationPair, ...],
    canonical_denominator_unit: str | None = None,
    unit_authority: AnalyticsUnitAuthority | None = None,
    deduplicate_exact: bool = False,
) -> AnalyticsResultEnvelope:
    """Compute support coverage ratio preserving absent-expected vs missing-value semantics."""

    valid_ctx = ensure_valid_model(ctx, KPICalculationContext)
    auth = unit_authority or AnalyticsUnitAuthority()
    admitted, dup_ignored, provenances = _admit_cohort_observations(
        valid_ctx, observations, deduplicate_exact=deduplicate_exact
    )
    resolved_origin, resolved_qual = _resolve_cohort_origin_and_qualification(admitted)
    withhold_unclosed, is_provisional = _period_closure_state(valid_ctx)

    observed_count = 0
    missing_count = 0
    measured_zero_count = 0
    observed_den_qty = Decimal(0)

    for obs in admitted:
        if obs.numerator is None:
            missing_count += 1
            continue
        observed_count += 1
        if obs.numerator.is_zero():
            measured_zero_count += 1
        if obs.denominator is not None and canonical_denominator_unit and obs.denominator_unit:
            conv = auth.convert(
                obs.denominator,
                source_unit=obs.denominator_unit,
                target_unit=canonical_denominator_unit,
            )
            with isolated_financial_context():
                observed_den_qty += conv.converted_value

    expected_count = (
        valid_ctx.expected_count if valid_ctx.expected_count is not None else len(admitted)
    )
    coverage = _build_coverage(
        expected_count=expected_count,
        observed_count=observed_count,
        missing_count=missing_count,
        submitted_count=len(admitted),
        duplicate_ignored_count=dup_ignored,
        measured_zero_count=measured_zero_count,
        is_provisional_open_period=is_provisional,
        expected_quantity=valid_ctx.expected_denominator_quantity,
        observed_quantity=(
            observed_den_qty if exact_decimal_compare(observed_den_qty, Decimal(0)) > 0 else None
        ),
    )

    if withhold_unclosed:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons: tuple[str, ...] = ("PERIOD_NOT_CLOSED_AS_OF_CUTOFF",)
        num_out = None
        den_out = None
    elif expected_count == 0:
        avail = ResultAvailability.UNDEFINED
        val = None
        reasons = ("EMPTY_EXPECTED_POPULATION",)
        num_out = Decimal(observed_count)
        den_out = Decimal(expected_count)
    else:
        with isolated_financial_context():
            val = (Decimal(observed_count) / Decimal(expected_count)) * Decimal(100)
        num_out = Decimal(observed_count)
        den_out = Decimal(expected_count)
        if is_provisional:
            avail = ResultAvailability.PARTIAL
            reasons = ("PROVISIONAL_OPEN_PERIOD",)
        elif observed_count < expected_count or missing_count > 0:
            avail = ResultAvailability.PARTIAL
            reasons = ("PARTIAL_OBSERVED_COVERAGE",)
        else:
            avail = ResultAvailability.AVAILABLE
            reasons = ("OK",)

    return issue_authoritative_result(
        factory_id=valid_ctx.factory_id,
        sector=valid_ctx.sector,
        process=valid_ctx.process,
        measurement_grain=valid_ctx.measurement_grain,
        population_id=valid_ctx.population_id,
        period_start=valid_ctx.period_start,
        period_end=valid_ctx.period_end,
        as_of=valid_ctx.as_of,
        metric_id=valid_ctx.metric_id,
        metric_version=valid_ctx.metric_version,
        quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
        unit="%",
        currency=None,
        value_origin=resolved_origin,
        availability=avail,
        scientific_qualification=resolved_qual,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=val,
        numerator=num_out,
        denominator=den_out,
        coverage=coverage,
        source_provenance=provenances,
        calculation_policy="distinct_expected_coverage",
        reason_codes=reasons,
    )


def aggregate_physical_sum(
    *,
    ctx: KPICalculationContext,
    observations: list[ObservationPair] | tuple[ObservationPair, ...],
    canonical_unit: str,
    allow_negative: bool = False,
    unit_authority: AnalyticsUnitAuthority | None = None,
    density: DensitySpec | None = None,
    fabric_spec: FabricConversionSpec | None = None,
    deduplicate_exact: bool = False,
) -> AnalyticsResultEnvelope:
    """Sum homogeneous physical quantities enforcing temporal closure & qualification honesty."""

    valid_ctx = ensure_valid_model(ctx, KPICalculationContext)
    auth = unit_authority or AnalyticsUnitAuthority()
    canon_sym, target_kind = auth.classify_unit(canonical_unit)
    admitted, dup_ignored, provenances = _admit_cohort_observations(
        valid_ctx, observations, deduplicate_exact=deduplicate_exact
    )
    resolved_origin, resolved_qual = _resolve_cohort_origin_and_qualification(admitted)
    withhold_unclosed, is_provisional = _period_closure_state(valid_ctx)

    total = Decimal(0)
    observed_count = 0
    missing_count = 0
    measured_zero_count = 0

    for obs in admitted:
        if obs.numerator is None:
            missing_count += 1
            continue
        if not allow_negative and exact_decimal_compare(obs.numerator, Decimal(0)) < 0:
            raise ValueError(f"NEGATIVE_PHYSICAL_VALUE_NOT_ALLOWED:{obs.record_id}")
        conv = auth.convert(
            obs.numerator,
            source_unit=obs.numerator_unit,
            target_unit=canon_sym,
            density=density,
            fabric_spec=fabric_spec,
        )
        with isolated_financial_context():
            total += conv.converted_value
        observed_count += 1
        if conv.converted_value.is_zero():
            measured_zero_count += 1

    expected_count = (
        valid_ctx.expected_count if valid_ctx.expected_count is not None else len(admitted)
    )
    coverage = _build_coverage(
        expected_count=expected_count,
        observed_count=observed_count,
        missing_count=missing_count,
        submitted_count=len(admitted),
        duplicate_ignored_count=dup_ignored,
        measured_zero_count=measured_zero_count,
        is_provisional_open_period=is_provisional,
    )

    if withhold_unclosed:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons: tuple[str, ...] = ("PERIOD_NOT_CLOSED_AS_OF_CUTOFF",)
    elif observed_count == 0:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons = ("NO_QUALIFIED_PHYSICAL_OBSERVATIONS",)
    elif is_provisional:
        avail = ResultAvailability.PARTIAL
        val = total
        reasons = ("PROVISIONAL_OPEN_PERIOD",)
    elif expected_count is not None and observed_count < expected_count:
        avail = ResultAvailability.PARTIAL
        val = total
        reasons = (
            ("PARTIAL_PERIOD_SUPPORT",) if valid_ctx.require_closed_period else ("PARTIAL_COHORT",)
        )
    else:
        avail = ResultAvailability.AVAILABLE
        val = total
        reasons = ("OK",)

    return issue_authoritative_result(
        factory_id=valid_ctx.factory_id,
        sector=valid_ctx.sector,
        process=valid_ctx.process,
        measurement_grain=valid_ctx.measurement_grain,
        population_id=valid_ctx.population_id,
        period_start=valid_ctx.period_start,
        period_end=valid_ctx.period_end,
        as_of=valid_ctx.as_of,
        metric_id=valid_ctx.metric_id,
        metric_version=valid_ctx.metric_version,
        quantity_kind=target_kind,
        unit=canon_sym,
        currency=None,
        value_origin=resolved_origin,
        availability=avail,
        scientific_qualification=resolved_qual,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=val,
        numerator=val,
        denominator=None,
        coverage=coverage,
        source_provenance=provenances,
        calculation_policy="scoped_nonoverlapping_sum",
        reason_codes=reasons,
    )


def compute_ratio_kpi(
    *,
    ctx: KPICalculationContext,
    observations: list[ObservationPair] | tuple[ObservationPair, ...],
    canonical_numerator_unit: str,
    canonical_denominator_unit: str,
    output_unit: str,
    output_quantity_kind: QuantityKind = QuantityKind.DIMENSIONLESS_RATIO,
    percentage: bool = False,
    allow_negative_numerator: bool = False,
    bound_numerator_le_denominator: bool = False,
    unit_authority: AnalyticsUnitAuthority | None = None,
    density: DensitySpec | None = None,
    fabric_spec: FabricConversionSpec | None = None,
    deduplicate_exact: bool = False,
) -> AnalyticsResultEnvelope:
    """Compute dimensionally verified ratio of sums preserving origin, qual, and cutoff state."""

    valid_ctx = ensure_valid_model(ctx, KPICalculationContext)
    auth = unit_authority or AnalyticsUnitAuthority()
    _validate_ratio_dimensions(
        unit_authority=auth,
        canonical_numerator_unit=canonical_numerator_unit,
        canonical_denominator_unit=canonical_denominator_unit,
        output_unit=output_unit,
        output_quantity_kind=output_quantity_kind,
        percentage=percentage,
    )

    admitted, dup_ignored, provenances = _admit_cohort_observations(
        valid_ctx, observations, deduplicate_exact=deduplicate_exact
    )
    resolved_origin, resolved_qual = _resolve_cohort_origin_and_qualification(admitted)
    withhold_unclosed, is_provisional = _period_closure_state(valid_ctx)

    num_sum = Decimal(0)
    den_sum = Decimal(0)
    observed_count = 0
    missing_count = 0
    measured_zero_count = 0

    for obs in admitted:
        if obs.numerator is None or obs.denominator is None or obs.denominator_unit is None:
            missing_count += 1
            continue
        if not allow_negative_numerator and exact_decimal_compare(obs.numerator, Decimal(0)) < 0:
            raise ValueError(f"NEGATIVE_NUMERATOR_NOT_ALLOWED:{obs.record_id}")
        if exact_decimal_compare(obs.denominator, Decimal(0)) < 0:
            raise ValueError(f"NEGATIVE_DENOMINATOR_NOT_ALLOWED:{obs.record_id}")

        conv_n = auth.convert(
            obs.numerator,
            source_unit=obs.numerator_unit,
            target_unit=canonical_numerator_unit,
            density=density,
            fabric_spec=fabric_spec,
        ).converted_value
        conv_d = auth.convert(
            obs.denominator,
            source_unit=obs.denominator_unit,
            target_unit=canonical_denominator_unit,
            density=density,
            fabric_spec=fabric_spec,
        ).converted_value

        if bound_numerator_le_denominator and exact_decimal_compare(conv_n, conv_d) > 0:
            raise ValueError(
                f"BOUNDED_RATIO_VIOLATION_NUMERATOR_EXCEEDS_DENOMINATOR:{obs.record_id}"
            )

        with isolated_financial_context():
            num_sum += conv_n
            den_sum += conv_d
        observed_count += 1
        if conv_n.is_zero():
            measured_zero_count += 1

    expected_count = (
        valid_ctx.expected_count if valid_ctx.expected_count is not None else len(admitted)
    )
    coverage = _build_coverage(
        expected_count=expected_count,
        observed_count=observed_count,
        missing_count=missing_count,
        submitted_count=len(admitted),
        duplicate_ignored_count=dup_ignored,
        measured_zero_count=measured_zero_count,
        is_provisional_open_period=is_provisional,
        expected_quantity=valid_ctx.expected_denominator_quantity,
        observed_quantity=(den_sum if observed_count > 0 else None),
    )

    if withhold_unclosed:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons: tuple[str, ...] = ("PERIOD_NOT_CLOSED_AS_OF_CUTOFF",)
        num_out = None
        den_out = None
    elif observed_count == 0:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons = ("NO_QUALIFIED_COMPLETE_PAIRS",)
        num_out = None
        den_out = None
    elif den_sum.is_zero():
        avail = ResultAvailability.UNDEFINED
        val = None
        reasons = ("ZERO_DENOMINATOR_UNDEFINED",)
        num_out = num_sum
        den_out = den_sum
    else:
        with isolated_financial_context():
            scale = Decimal(100) if percentage else Decimal(1)
            val = (num_sum / den_sum) * scale
        num_out = num_sum
        den_out = den_sum
        if is_provisional:
            avail = ResultAvailability.PARTIAL
            reasons = ("PROVISIONAL_OPEN_PERIOD",)
        elif (expected_count is not None and observed_count < expected_count) or missing_count > 0:
            avail = ResultAvailability.PARTIAL
            reasons = ("PARTIAL_QUALIFIED_POPULATION",)
        else:
            avail = ResultAvailability.AVAILABLE
            reasons = ("OK",)

    return issue_authoritative_result(
        factory_id=valid_ctx.factory_id,
        sector=valid_ctx.sector,
        process=valid_ctx.process,
        measurement_grain=valid_ctx.measurement_grain,
        population_id=valid_ctx.population_id,
        period_start=valid_ctx.period_start,
        period_end=valid_ctx.period_end,
        as_of=valid_ctx.as_of,
        metric_id=valid_ctx.metric_id,
        metric_version=valid_ctx.metric_version,
        quantity_kind=output_quantity_kind,
        unit=output_unit,
        currency=None,
        value_origin=resolved_origin,
        availability=avail,
        scientific_qualification=resolved_qual,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=val,
        numerator=num_out,
        denominator=den_out,
        coverage=coverage,
        source_provenance=provenances,
        calculation_policy=valid_ctx.calculation_policy,
        reason_codes=reasons,
    )


def compute_cost_per_qualified_output(
    *,
    ctx: KPICalculationContext,
    total_eligible_cost: Decimal,
    currency: str,
    financial_authority: FinancialAuthorityStatus,
    qualified_outputs: list[ObservationPair] | tuple[ObservationPair, ...],
    canonical_output_unit: str,
    unit_authority: AnalyticsUnitAuthority | None = None,
    deduplicate_exact: bool = False,
) -> AnalyticsResultEnvelope:
    """Compute approved cost per unit of deduplicated QUALIFIED production output (C04/KPI-W11)."""

    valid_ctx = ensure_valid_model(ctx, KPICalculationContext)
    auth = unit_authority or AnalyticsUnitAuthority()
    canon_sym, _ = auth.classify_unit(canonical_output_unit)
    cost_dec = parse_financial_decimal(total_eligible_cost, allow_negative=True)
    curr = validate_currency_code(currency)
    if financial_authority != FinancialAuthorityStatus.APPROVED:
        raise ValueError("COST_INTENSITY_REQUIRES_APPROVED_FINANCIAL_AUTHORITY")

    admitted, dup_ignored, provenances = _admit_cohort_observations(
        valid_ctx, qualified_outputs, deduplicate_exact=deduplicate_exact
    )
    resolved_origin, resolved_qual = _resolve_cohort_origin_and_qualification(admitted)
    if admitted and (
        resolved_origin not in {ValueOrigin.MEASURED, ValueOrigin.ALLOCATED}
        or resolved_qual != ScientificQualification.QUALIFIED
    ):
        raise ValueError(
            f"COST_INTENSITY_REQUIRES_QUALIFIED_ACTUAL_OUTPUTS:"
            f"{resolved_origin.value}:{resolved_qual.value}"
        )

    withhold_unclosed, is_provisional = _period_closure_state(valid_ctx)

    out_sum = Decimal(0)
    observed_count = 0
    missing_count = 0
    measured_zero_count = 0

    for obs in admitted:
        if obs.numerator is None:
            missing_count += 1
            continue
        if exact_decimal_compare(obs.numerator, Decimal(0)) < 0:
            raise ValueError(f"NEGATIVE_OUTPUT_NOT_ALLOWED:{obs.record_id}")
        conv = auth.convert(
            obs.numerator,
            source_unit=obs.numerator_unit,
            target_unit=canon_sym,
        )
        with isolated_financial_context():
            out_sum += conv.converted_value
        observed_count += 1
        if conv.converted_value.is_zero():
            measured_zero_count += 1

    expected_count = (
        valid_ctx.expected_count if valid_ctx.expected_count is not None else len(admitted)
    )
    coverage = _build_coverage(
        expected_count=expected_count,
        observed_count=observed_count,
        missing_count=missing_count,
        submitted_count=len(admitted),
        duplicate_ignored_count=dup_ignored,
        measured_zero_count=measured_zero_count,
        is_provisional_open_period=is_provisional,
    )

    if withhold_unclosed:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons: tuple[str, ...] = ("PERIOD_NOT_CLOSED_AS_OF_CUTOFF",)
        num_out = None
        den_out = None
    elif observed_count == 0:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons = ("NO_QUALIFIED_OUTPUT_OBSERVATIONS",)
        num_out = None
        den_out = None
    elif out_sum.is_zero():
        avail = ResultAvailability.UNDEFINED
        val = None
        reasons = ("ZERO_QUALIFIED_OUTPUT_DENOMINATOR",)
        num_out = cost_dec
        den_out = out_sum
    else:
        with isolated_financial_context():
            val = quantize_currency_amount(cost_dec / out_sum, curr)
        num_out = cost_dec
        den_out = out_sum
        if is_provisional:
            avail = ResultAvailability.PARTIAL
            reasons = ("PROVISIONAL_OPEN_PERIOD",)
        elif observed_count < expected_count or missing_count > 0:
            avail = ResultAvailability.PARTIAL
            reasons = ("PARTIAL_OUTPUT_COVERAGE",)
        else:
            avail = ResultAvailability.AVAILABLE
            reasons = ("OK",)

    return issue_authoritative_result(
        factory_id=valid_ctx.factory_id,
        sector=valid_ctx.sector,
        process=valid_ctx.process,
        measurement_grain=valid_ctx.measurement_grain,
        population_id=valid_ctx.population_id,
        period_start=valid_ctx.period_start,
        period_end=valid_ctx.period_end,
        as_of=valid_ctx.as_of,
        metric_id=valid_ctx.metric_id,
        metric_version=valid_ctx.metric_version,
        quantity_kind=QuantityKind.CURRENCY_PER_UNIT,
        unit=f"{curr}/{canon_sym}",
        currency=curr,
        value_origin=resolved_origin,
        availability=avail,
        scientific_qualification=resolved_qual,
        financial_authority=financial_authority,
        value=val,
        numerator=num_out,
        denominator=den_out,
        coverage=coverage,
        source_provenance=provenances,
        calculation_policy="financial_ratio_to_qualified_output",
        reason_codes=reasons,
    )


def compute_mix_standardized_intensity_delta(
    *,
    current_groups: dict[str, tuple[object, object]],
    ref_intensities: dict[str, object],
    ref_weights: dict[str, object],
    unit: str,
    policy: str = "complete_population",
) -> MixNormalizationResult:
    """Compute mix-standardized intensity comparison preserving zero-denom & missing rules."""

    if policy not in {"complete_population", "matched_cohort"}:
        return MixNormalizationResult(
            availability=ResultAvailability.INVALID,
            unit=unit,
            reason_code=f"UNKNOWN_POLICY:{policy}",
        )
    if not ref_weights or set(ref_weights) != set(ref_intensities):
        return MixNormalizationResult(
            availability=ResultAvailability.INVALID,
            unit=unit,
            reason_code="INVALID_REFERENCE_BASE",
        )

    clean_w: dict[str, Decimal] = {}
    clean_r: dict[str, Decimal] = {}
    try:
        for grp in ref_weights:
            clean_w[grp] = admit_physical_to_decimal(ref_weights[grp], allow_negative=False)
            clean_r[grp] = admit_physical_to_decimal(ref_intensities[grp], allow_negative=False)
    except ValueError as exc:
        return MixNormalizationResult(
            availability=ResultAvailability.INVALID,
            unit=unit,
            reason_code=str(exc),
        )

    with isolated_financial_context():
        w_sum = sum(clean_w.values(), Decimal(0))
        if exact_decimal_compare((w_sum - Decimal(1)).copy_abs(), Decimal("1e-6")) > 0:
            return MixNormalizationResult(
                availability=ResultAvailability.INVALID,
                unit=unit,
                reason_code="WEIGHTS_MUST_SUM_TO_1",
            )

    clean_cur: dict[str, tuple[Decimal, Decimal]] = {}
    try:
        for grp, (num, den) in current_groups.items():
            fn = admit_physical_to_decimal(num, allow_negative=False)
            fd = admit_physical_to_decimal(den, allow_negative=False)
            if fd.is_zero():
                return MixNormalizationResult(
                    availability=ResultAvailability.UNDEFINED,
                    unit=unit,
                    reason_code=f"ZERO_DENOMINATOR:{grp}",
                )
            clean_cur[grp] = (fn, fd)
    except ValueError as exc:
        return MixNormalizationResult(
            availability=ResultAvailability.INVALID,
            unit=unit,
            reason_code=str(exc),
        )

    missing = sorted(set(clean_w) - set(clean_cur))
    if missing:
        return MixNormalizationResult(
            availability=ResultAvailability.UNAVAILABLE,
            unit=unit,
            reason_code=f"MISSING_COMPARISON_GROUPS:{missing}",
        )

    extra = tuple(sorted(set(clean_cur) - set(clean_w)))
    if policy == "complete_population" and extra:
        return MixNormalizationResult(
            availability=ResultAvailability.INVALID,
            excluded_groups=extra,
            unit=unit,
            reason_code=f"EXTRA_GROUPS_IN_COMPLETE_POPULATION:{list(extra)}",
        )

    with isolated_financial_context():
        full_num = sum((v[0] for v in clean_cur.values()), Decimal(0))
        full_den = sum((v[1] for v in clean_cur.values()), Decimal(0))
        matched_num = sum((clean_cur[g][0] for g in clean_w), Decimal(0))
        matched_den = sum((clean_cur[g][1] for g in clean_w), Decimal(0))
        if full_den.is_zero() or matched_den.is_zero():
            return MixNormalizationResult(
                availability=ResultAvailability.UNDEFINED,
                excluded_groups=extra,
                unit=unit,
                reason_code="ZERO_AGGREGATE_DENOMINATOR",
            )
        full_agg = full_num / full_den
        matched_agg = matched_num / matched_den
        std_cur = sum(clean_w[g] * (clean_cur[g][0] / clean_cur[g][1]) for g in clean_w)
        ref_agg = sum(clean_w[g] * clean_r[g] for g in clean_w)
        mix_effect = matched_agg - std_cur
        within_delta = std_cur - ref_agg

    return MixNormalizationResult(
        availability=ResultAvailability.AVAILABLE,
        observed_aggregate=full_agg,
        matched_cohort_aggregate=matched_agg,
        fixed_weight_standardized=std_cur,
        mix_effect=mix_effect,
        within_group_delta=within_delta,
        excluded_groups=extra,
        unit=unit,
        reason_code="OK",
    )


class DemandIntervalWindow(BaseModel):
    """Coincident electrical interval energy and elapsed duration for peak & load factor."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    window_id: str = Field(min_length=1)
    channel_kwh: tuple[Decimal, ...] = Field(min_length=1)
    elapsed_hours: Decimal
    origin: ValueOrigin = ValueOrigin.MEASURED
    qualification: ScientificQualification = ScientificQualification.UNCONFIRMED
    factory_id: UUID | None = None
    measurement_boundary: str | None = None
    interval_start: datetime | None = None
    interval_end: datetime | None = None
    channel_ids: tuple[str, ...] = ()

    @field_validator("elapsed_hours", mode="before")
    @classmethod
    def _val_hrs(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False, allow_zero=False)

    @field_validator("channel_kwh", mode="before")
    @classmethod
    def _val_kwh(cls, v: object) -> tuple[Decimal, ...]:
        if not isinstance(v, (list, tuple)) or not v:
            raise ValueError("DEMAND_WINDOW_REQUIRES_AT_LEAST_ONE_CHANNEL")
        return tuple(parse_financial_decimal(item, allow_negative=False) for item in v)

    @model_validator(mode="after")
    def _validate_window_metadata(self) -> Self:
        if (self.interval_start is None) != (self.interval_end is None):
            raise ValueError("DEMAND_WINDOW_REQUIRES_BOTH_INTERVAL_BOUNDS")
        if self.interval_start is not None and self.interval_end is not None:
            if self.interval_start.utcoffset() is None or self.interval_end.utcoffset() is None:
                raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:demand_interval")
            if self.interval_start >= self.interval_end:
                raise ValueError("INVALID_DEMAND_INTERVAL_RANGE")
            actual_hours = Decimal(
                str((self.interval_end - self.interval_start).total_seconds())
            ) / Decimal(3600)
            diff_hrs = (actual_hours - self.elapsed_hours).copy_abs()
            if exact_decimal_compare(diff_hrs, Decimal("1e-9")) > 0:
                raise ValueError(
                    f"DEMAND_WINDOW_ELAPSED_HOURS_MISMATCH:"
                    f"actual={actual_hours}:declared={self.elapsed_hours}"
                )
        if self.channel_ids:
            if len(self.channel_ids) != len(self.channel_kwh):
                raise ValueError("DEMAND_WINDOW_CHANNEL_IDS_LENGTH_MISMATCH")
            if len(self.channel_ids) != len(set(self.channel_ids)):
                raise ValueError("DUPLICATE_CHANNEL_ID_IN_DEMAND_WINDOW")
        return self


def compute_specific_energy_consumption(
    *,
    ctx: KPICalculationContext,
    observations: list[ObservationPair] | tuple[ObservationPair, ...],
    canonical_energy_unit: str = "kWh",
    canonical_output_unit: str = "kg",
    unit_authority: AnalyticsUnitAuthority | None = None,
    density: DensitySpec | None = None,
    fabric_spec: FabricConversionSpec | None = None,
    deduplicate_exact: bool = False,
) -> AnalyticsResultEnvelope:
    """Compute dimensionally verified Specific Energy Consumption (KPI-E03 / E02.* / MET-ENG-01)."""

    auth = unit_authority or AnalyticsUnitAuthority()
    e_sym, _ = auth.classify_unit(canonical_energy_unit)
    o_sym, _ = auth.classify_unit(canonical_output_unit)
    return compute_ratio_kpi(
        ctx=ctx,
        observations=observations,
        canonical_numerator_unit=e_sym,
        canonical_denominator_unit=o_sym,
        output_unit=f"{e_sym}/{o_sym}",
        output_quantity_kind=QuantityKind.SPECIFIC_ELECTRICAL_ENERGY,
        percentage=False,
        allow_negative_numerator=False,
        unit_authority=auth,
        density=density,
        fabric_spec=fabric_spec,
        deduplicate_exact=deduplicate_exact,
    )


def _validate_and_resolve_demand_windows(
    ctx: KPICalculationContext,
    windows: list[DemandIntervalWindow],
) -> tuple[ValueOrigin, ScientificQualification, tuple[str, ...]]:
    """Enforce consistent factory/boundary/non-overlap and unified mixed-origin checks."""

    seen_ids: set[str] = set()
    provenances: list[str] = []
    boundaries: set[str] = set()
    timed_ranges: list[tuple[datetime, datetime, str]] = []

    for w in windows:
        if w.window_id in seen_ids:
            raise ValueError(f"DUPLICATE_DEMAND_WINDOW_ID:{w.window_id}")
        seen_ids.add(w.window_id)
        provenances.append(w.window_id)
        if w.factory_id is not None and w.factory_id != ctx.factory_id:
            raise ValueError(f"DEMAND_WINDOW_FACTORY_MISMATCH:{w.window_id}")
        if w.measurement_boundary is not None:
            boundaries.add(w.measurement_boundary)
        if w.interval_start is not None and w.interval_end is not None:
            if w.interval_start < ctx.period_start or w.interval_end > ctx.period_end:
                raise ValueError(f"DEMAND_WINDOW_OUTSIDE_PERIOD:{w.window_id}")
            for prev_start, prev_end, prev_id in timed_ranges:
                if w.interval_start < prev_end and prev_start < w.interval_end:
                    raise ValueError(f"OVERLAPPING_DEMAND_INTERVAL_WINDOWS:{prev_id}:{w.window_id}")
            timed_ranges.append((w.interval_start, w.interval_end, w.window_id))

    if len(boundaries) > 1:
        raise ValueError(f"INCOMPATIBLE_DEMAND_WINDOW_BOUNDARIES:{sorted(boundaries)}")

    if not windows:
        return ValueOrigin.MEASURED, ScientificQualification.UNCONFIRMED, ("empty_windows",)

    origins = {w.origin for w in windows}
    if len(origins) > 1 and origins & {
        ValueOrigin.PREDICTED,
        ValueOrigin.SCENARIO,
        ValueOrigin.DESCRIPTIVE_PROXY,
    }:
        raise ValueError("INCOMPATIBLE_DEMAND_WINDOW_ORIGINS")
    resolved_origin = next(iter(origins)) if len(origins) == 1 else ValueOrigin.ALLOCATED
    resolved_qual = max(
        (w.qualification for w in windows),
        key=lambda q: _QUALIFICATION_RANK[q],
    )
    return resolved_origin, resolved_qual, tuple(provenances)


def compute_coincident_demand_peak(
    *,
    ctx: KPICalculationContext,
    windows: list[DemandIntervalWindow] | tuple[DemandIntervalWindow, ...],
) -> AnalyticsResultEnvelope:
    """Compute coincident demand peak kW strictly from elapsed-hour intervals (E04/MET-ENG-02)."""

    valid_ctx = ensure_valid_model(ctx, KPICalculationContext)
    valid_wins = [ensure_valid_model(w, DemandIntervalWindow) for w in windows]
    withhold_unclosed, is_provisional = _period_closure_state(valid_ctx)
    resolved_origin, resolved_qual, provenances = _validate_and_resolve_demand_windows(
        valid_ctx, valid_wins
    )

    window_demands: list[Decimal] = []
    for w in valid_wins:
        with isolated_financial_context():
            coincident_kwh = sum(w.channel_kwh, Decimal(0))
            window_demands.append(coincident_kwh / w.elapsed_hours)

    expected_count = (
        valid_ctx.expected_count if valid_ctx.expected_count is not None else len(valid_wins)
    )
    coverage = _build_coverage(
        expected_count=expected_count,
        observed_count=len(valid_wins),
        missing_count=0,
        submitted_count=len(valid_wins),
        duplicate_ignored_count=0,
        measured_zero_count=sum(1 for d in window_demands if d.is_zero()),
        is_provisional_open_period=is_provisional,
    )

    if withhold_unclosed:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons: tuple[str, ...] = ("PERIOD_NOT_CLOSED_AS_OF_CUTOFF",)
    elif not window_demands:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons = ("NO_QUALIFIED_DEMAND_WINDOWS",)
    else:
        val = max(window_demands)
        if is_provisional:
            avail = ResultAvailability.PARTIAL
            reasons = ("PROVISIONAL_OPEN_PERIOD",)
        elif expected_count is not None and len(valid_wins) < expected_count:
            avail = ResultAvailability.PARTIAL
            reasons = ("PARTIAL_DEMAND_WINDOW_COVERAGE",)
        else:
            avail = ResultAvailability.AVAILABLE
            reasons = ("OK",)

    return issue_authoritative_result(
        factory_id=valid_ctx.factory_id,
        sector=valid_ctx.sector,
        process=valid_ctx.process,
        measurement_grain=valid_ctx.measurement_grain,
        population_id=valid_ctx.population_id,
        period_start=valid_ctx.period_start,
        period_end=valid_ctx.period_end,
        as_of=valid_ctx.as_of,
        metric_id=valid_ctx.metric_id,
        metric_version=valid_ctx.metric_version,
        quantity_kind=QuantityKind.POWER,
        unit="kW",
        currency=None,
        value_origin=resolved_origin,
        availability=avail,
        scientific_qualification=resolved_qual,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=val,
        coverage=coverage,
        source_provenance=provenances,
        calculation_policy="coincident_interval_peak_kw",
        reason_codes=reasons,
    )


def compute_observed_electrical_load_factor(
    *,
    ctx: KPICalculationContext,
    windows: list[DemandIntervalWindow] | tuple[DemandIntervalWindow, ...],
) -> AnalyticsResultEnvelope:
    """Compute observed load factor (%) from disjoint energy/hour windows (E06 / MET-ENG-03)."""

    valid_ctx = ensure_valid_model(ctx, KPICalculationContext)
    valid_wins = [ensure_valid_model(w, DemandIntervalWindow) for w in windows]
    withhold_unclosed, is_provisional = _period_closure_state(valid_ctx)
    resolved_origin, resolved_qual, provenances = _validate_and_resolve_demand_windows(
        valid_ctx, valid_wins
    )

    total_e = Decimal(0)
    total_h = Decimal(0)
    peaks: list[Decimal] = []

    for w in valid_wins:
        with isolated_financial_context():
            win_e = sum(w.channel_kwh, Decimal(0))
            total_e += win_e
            total_h += w.elapsed_hours
            peaks.append(win_e / w.elapsed_hours)

    expected_count = (
        valid_ctx.expected_count if valid_ctx.expected_count is not None else len(valid_wins)
    )
    coverage = _build_coverage(
        expected_count=expected_count,
        observed_count=len(valid_wins),
        missing_count=0,
        submitted_count=len(valid_wins),
        duplicate_ignored_count=0,
        measured_zero_count=sum(1 for p in peaks if p.is_zero()),
        is_provisional_open_period=is_provisional,
    )

    if withhold_unclosed:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons: tuple[str, ...] = ("PERIOD_NOT_CLOSED_AS_OF_CUTOFF",)
        num_out = None
        den_out = None
    elif not peaks:
        avail = ResultAvailability.UNAVAILABLE
        val = None
        reasons = ("NO_QUALIFIED_LOAD_FACTOR_WINDOWS",)
        num_out = None
        den_out = None
    else:
        max_peak = max(peaks)
        with isolated_financial_context():
            denom = total_h * max_peak
        if denom.is_zero():
            avail = ResultAvailability.UNDEFINED
            val = None
            reasons = ("ZERO_PEAK_LOAD_FACTOR_UNDEFINED",)
            num_out = total_e
            den_out = denom
        else:
            with isolated_financial_context():
                val = (total_e / denom) * Decimal(100)
            num_out = total_e
            den_out = denom
            if is_provisional:
                avail = ResultAvailability.PARTIAL
                reasons = ("PROVISIONAL_OPEN_PERIOD",)
            elif expected_count is not None and len(valid_wins) < expected_count:
                avail = ResultAvailability.PARTIAL
                reasons = ("PARTIAL_LOAD_FACTOR_COVERAGE",)
            else:
                avail = ResultAvailability.AVAILABLE
                reasons = ("OK",)

    return issue_authoritative_result(
        factory_id=valid_ctx.factory_id,
        sector=valid_ctx.sector,
        process=valid_ctx.process,
        measurement_grain=valid_ctx.measurement_grain,
        population_id=valid_ctx.population_id,
        period_start=valid_ctx.period_start,
        period_end=valid_ctx.period_end,
        as_of=valid_ctx.as_of,
        metric_id=valid_ctx.metric_id,
        metric_version=valid_ctx.metric_version,
        quantity_kind=QuantityKind.DIMENSIONLESS_RATIO,
        unit="%",
        currency=None,
        value_origin=resolved_origin,
        availability=avail,
        scientific_qualification=resolved_qual,
        financial_authority=FinancialAuthorityStatus.NOT_APPLICABLE,
        value=val,
        numerator=num_out,
        denominator=den_out,
        coverage=coverage,
        source_provenance=provenances,
        calculation_policy="observed_electrical_load_factor_pct",
        reason_codes=reasons,
    )
