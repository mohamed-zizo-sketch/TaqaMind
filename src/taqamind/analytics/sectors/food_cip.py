"""Measured Food cleaning and changeover metrics for qualified completed events."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, Self
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator

from ..contracts import (
    AnalyticsResultEnvelope,
    QuantityKind,
    ResultAvailability,
    ScientificQualification,
    ValueOrigin,
    ensure_valid_model,
)
from ..kpi_engine import KPICalculationContext
from ..numeric import admit_physical_to_decimal, isolated_financial_context
from ..units import AnalyticsUnitAuthority
from ._metric_evidence import (
    EvidenceModel,
    EvidenceTime,
    Identifier,
    ReportingWindow,
    SectorEvent,
    admit_events,
    bind_window,
    duration_microseconds,
    evidence_digest,
    issue_metric,
)

_CIP_METRICS = {
    "MET-CIP-00A": (QuantityKind.COUNT, "count"),
    "MET-CIP-00B": (QuantityKind.THROUGHPUT_RATE, "cycles/day"),
    "MET-CIP-01A": (QuantityKind.VOLUME, "L"),
    "MET-CIP-01C": (QuantityKind.MASS, "kg"),
    "MET-CIP-02A": (QuantityKind.PHYSICAL_INTENSITY, "min/cycle"),
}
_CHANGEOVER_METRIC = "MET-CIP-02B"


class CompletedEventInventory(ReportingWindow):
    """Released inventory of expected qualified completions from a skid or line authority."""

    event_kind: Literal["cip_cycle", "changeover"]
    authority_ref: Identifier
    equipment_ids: frozenset[Identifier] = Field(min_length=1)
    expected_completed_ids: frozenset[Identifier]


class OperatingCalendar(ReportingWindow):
    """Approved production calendar labels for the exact reporting window."""

    calendar_ref: Identifier
    facility_timezone: Identifier
    operating_dates: frozenset[date]

    @model_validator(mode="after")
    def _validate_dates(self) -> Self:
        tz = ZoneInfo(self.facility_timezone)
        first = self.period_start.astimezone(tz).date()
        last = (self.period_end - timedelta(microseconds=1)).astimezone(tz).date()
        if any(day < first or day > last for day in self.operating_dates):
            raise ValueError("OPERATING_DAY_OUTSIDE_CALENDAR_WINDOW")
        return self


class ConsumptionReading(EvidenceModel):
    reading_id: Identifier
    instrument_approval_ref: Identifier
    boundary: Literal["cip_fresh_intake", "cip_dosing"]
    value: Decimal
    unit: Identifier

    @field_validator("value", mode="before")
    @classmethod
    def _physical_value(cls, value: object) -> Decimal:
        return admit_physical_to_decimal(value, allow_negative=False)


class _OperationalEvent(SectorEvent):
    """observed_at is completion time for completed events and status time otherwise."""

    equipment_id: Identifier
    status: Literal["completed", "in_progress", "cancelled", "failed"]
    started_at: EvidenceTime | None = None
    qualification: ScientificQualification = ScientificQualification.UNCONFIRMED
    origin: ValueOrigin = ValueOrigin.MEASURED
    completion_authority_ref: Identifier | None = None
    timing_authority_ref: Identifier | None = None

    @model_validator(mode="after")
    def _validate_times(self) -> Self:
        if self.started_at is not None and self.started_at > self.observed_at:
            raise ValueError("INVALID_EVENT_TIME_ORDER")
        if self.status == "completed" and self.started_at == self.observed_at:
            raise ValueError("NONPOSITIVE_COMPLETED_EVENT_DURATION")
        return self


class CIPCycle(_OperationalEvent):
    """One CIP skid cycle, optionally linked to individual fresh-water and dosing readings."""

    water: ConsumptionReading | None = None
    chemical: ConsumptionReading | None = None


class ChangeoverEvent(_OperationalEvent):
    """One separate MES line changeover, with its own start and completion evidence."""


def _measured_duration(event: _OperationalEvent) -> Decimal | None:
    if event.started_at is None or event.timing_authority_ref is None:
        return None
    return Decimal(duration_microseconds(event.started_at, event.observed_at))


def _calculate[T: _OperationalEvent](
    ctx: KPICalculationContext,
    inventory: CompletedEventInventory,
    events: tuple[T, ...],
    event_type: type[T],
    calendar: OperatingCalendar | None,
) -> AnalyticsResultEnvelope:
    inventory = ensure_valid_model(inventory, CompletedEventInventory)
    expected = len(inventory.expected_completed_ids)
    ctx = bind_window(ctx, inventory, expected)
    changeover = event_type is ChangeoverEvent
    is_frequency = ctx.metric_id == "MET-CIP-00B"
    is_count = ctx.metric_id in {"MET-CIP-00A", "MET-CIP-00B"}
    is_water = ctx.metric_id == "MET-CIP-01A"
    is_consumption = ctx.metric_id in {"MET-CIP-01A", "MET-CIP-01C"}
    if changeover:
        if ctx.metric_id != _CHANGEOVER_METRIC or inventory.event_kind != "changeover":
            raise ValueError("CHANGEOVER_METRIC_OR_EVENT_AUTHORITY_MISMATCH")
        kind, unit = QuantityKind.PHYSICAL_INTENSITY, "min/event"
    else:
        if ctx.metric_id not in _CIP_METRICS or inventory.event_kind != "cip_cycle":
            raise ValueError("CIP_METRIC_OR_EVENT_AUTHORITY_MISMATCH")
        kind, unit = _CIP_METRICS[ctx.metric_id]
    if calendar is not None:
        calendar = ensure_valid_model(calendar, OperatingCalendar)
        if not is_frequency:
            raise ValueError("OPERATING_CALENDAR_ONLY_APPLIES_TO_FREQUENCY")
        bind_window(ctx, calendar, expected)

    admitted, duplicates, provenance = admit_events(ctx, events, event_type)
    if calendar is not None:
        provenance += (f"operating_calendar:{evidence_digest(calendar)}",)
    values = []
    submitted = 0
    synthetic = False
    seen_readings: set[str] = set()
    unit_authority = AnalyticsUnitAuthority()
    facility_tz = ZoneInfo(calendar.facility_timezone) if calendar is not None else None
    with isolated_financial_context():
        for event in admitted:
            if event.equipment_id not in inventory.equipment_ids:
                raise ValueError("EVENT_EQUIPMENT_OUTSIDE_AUTHORIZED_BOUNDARY")
            if event.observed_at >= inventory.period_end:
                raise ValueError("EVENT_OUTSIDE_HALF_OPEN_REPORTING_PERIOD")
            expected_event = event.record_id in inventory.expected_completed_ids
            submitted += expected_event
            if (
                event.status != "completed"
                or event.origin != ValueOrigin.MEASURED
                or event.qualification
                not in {
                    ScientificQualification.QUALIFIED,
                    ScientificQualification.SYNTHETIC_REFERENCE,
                }
                or event.completion_authority_ref is None
            ):
                continue
            if not expected_event:
                raise ValueError("QUALIFIED_COMPLETION_OUTSIDE_EXPECTED_INVENTORY")
            synthetic |= event.qualification == ScientificQualification.SYNTHETIC_REFERENCE
            if calendar is not None and facility_tz is not None:
                day = event.observed_at.astimezone(facility_tz).date()
                if day not in calendar.operating_dates and calendar.operating_dates:
                    raise ValueError("CYCLE_OUTSIDE_APPROVED_OPERATING_DAYS")
            if is_count:
                values.append(Decimal(1))
            elif is_consumption:
                if not isinstance(event, CIPCycle):
                    raise ValueError("CONSUMPTION_REQUIRES_CIP_CYCLE")
                reading = event.water if is_water else event.chemical
                if reading is None:
                    continue
                boundary = "cip_fresh_intake" if is_water else "cip_dosing"
                if reading.boundary != boundary:
                    raise ValueError("CIP_CONSUMPTION_BOUNDARY_MISMATCH")
                if reading.reading_id in seen_readings:
                    raise ValueError("DUPLICATE_CIP_CONSUMPTION_READING")
                seen_readings.add(reading.reading_id)
                values.append(
                    unit_authority.convert(
                        reading.value, source_unit=reading.unit, target_unit=unit
                    ).converted_value
                )
            elif (duration := _measured_duration(event)) is not None:
                values.append(duration)

        value = numerator = denominator = None
        if len(values) != expected or (is_frequency and calendar is None):
            availability, reason = (
                ResultAvailability.UNAVAILABLE,
                "REQUIRED_EVENT_OR_MEASUREMENT_MISSING",
            )
        else:
            numerator = sum(values, Decimal(0))
            if is_frequency and calendar is not None:
                denominator = Decimal(len(calendar.operating_dates))
            elif not (is_count or is_consumption):
                numerator /= 60_000_000
                denominator = Decimal(len(values))
            if denominator is not None and denominator.is_zero():
                availability, reason = (
                    ResultAvailability.UNDEFINED,
                    "ZERO_OPERATING_DAY_OR_EVENT_DENOMINATOR",
                )
            else:
                value = numerator if denominator is None else numerator / denominator
                availability, reason = ResultAvailability.AVAILABLE, "OK"

    return issue_metric(
        ctx,
        kind=kind,
        unit=unit,
        value=value,
        availability=availability,
        expected=expected,
        submitted=submitted,
        observed=len(values),
        duplicate_count=duplicates,
        measured_zeros=sum(value.is_zero() for value in values),
        provenance=(f"completed_event_inventory:{evidence_digest(inventory)}", *provenance),
        numerator=numerator,
        denominator=denominator,
        policy="food_measured_completed_events_v1",
        reasons=(reason, "OWNER_AND_INSTRUMENT_APPROVAL_REQUIRED_FOR_OPERATIONAL_USE"),
        qualification=(
            ScientificQualification.SYNTHETIC_REFERENCE
            if synthetic
            else ScientificQualification.UNCONFIRMED
        ),
    )


def compute_food_cip_metric(
    *,
    ctx: KPICalculationContext,
    inventory: CompletedEventInventory,
    cycles: tuple[CIPCycle, ...],
    calendar: OperatingCalendar | None = None,
) -> AnalyticsResultEnvelope:
    """Calculate one of the five Dairy or Beverage CIP metrics."""

    return _calculate(ctx, inventory, cycles, CIPCycle, calendar)


def compute_food_changeover_duration(
    *,
    ctx: KPICalculationContext,
    inventory: CompletedEventInventory,
    events: tuple[ChangeoverEvent, ...],
) -> AnalyticsResultEnvelope:
    """Calculate mean independently evidenced completed changeover duration."""

    return _calculate(ctx, inventory, events, ChangeoverEvent, None)
