"""Plant-local Iron recorded-component diagnostics S03 and S04."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import StringConstraints, field_validator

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
    Identifier,
    ReportingWindow,
    SectorEvent,
    admit_events,
    bind_window,
    evidence_digest,
    issue_metric,
)

Digest = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
_METRICS = frozenset({"S03.FINITE", "S03.ZERO", "S04.MEDIAN", "S04.MAD"})


class SupplierStratum(EvidenceModel):
    """Identifiers for one local, comparable receiving and measurement stratum."""

    receiving_scope: Identifier
    supplier_id: Identifier
    grade_id: Identifier
    delivery_mode: Identifier
    weight_band: Identifier
    method_id: Identifier
    moisture_basis: Identifier


class SourceRowInventory(ReportingWindow):
    """Independent published inventory of physical source-row keys."""

    dataset_revision: Identifier
    dataset_sha256: Digest
    inventory_authority_ref: Identifier
    stratum: SupplierStratum
    expected_row_ids: frozenset[Identifier]


class RecordedComponent(EvidenceModel):
    """A raw recorded component with its declared input unit, including missing tokens."""

    token: str | None
    unit: Identifier

    @field_validator("token", mode="before")
    @classmethod
    def _record_token(cls, value: object) -> str | None:
        if value is None:
            return None
        if isinstance(value, (str, int, float, Decimal)):
            return str(value)
        raise ValueError("UNSUPPORTED_RECORDED_COMPONENT_TOKEN")


class SupplierSourceRow(SectorEvent):
    dataset_revision: Identifier
    dataset_sha256: Digest
    stratum: SupplierStratum
    lot_id: Identifier
    soil: RecordedComponent
    water: RecordedComponent
    other: RecordedComponent
    zero_meaning: Literal["measured", "coded", "unresolved"] = "unresolved"


def _median(values: list[Decimal]) -> Decimal:
    ordered = sorted(values)
    right = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[right]
    return (ordered[right - 1] + ordered[right]) / 2


def compute_iron_supplier_metric(
    *,
    ctx: KPICalculationContext,
    inventory: SourceRowInventory,
    rows: tuple[SupplierSourceRow, ...],
) -> AnalyticsResultEnvelope:
    """Calculate recorded-row support and plant-local empirical distribution diagnostics."""

    inventory = ensure_valid_model(inventory, SourceRowInventory)
    expected = len(inventory.expected_row_ids)
    ctx = bind_window(ctx, inventory, expected)
    if ctx.metric_id not in _METRICS:
        raise ValueError("UNSUPPORTED_IRON_SUPPLIER_METRIC")
    admitted, duplicates, provenance = admit_events(ctx, rows, SupplierSourceRow)
    units = AnalyticsUnitAuthority()
    sums: list[Decimal] = []
    all_zero_count = measured_zero_count = rejected = invalid = nonfinite = missing = 0
    with isolated_financial_context():
        for row in admitted:
            if row.record_id not in inventory.expected_row_ids:
                raise ValueError("UNKNOWN_EXPECTED_SOURCE_ROW")
            if (
                row.dataset_revision != inventory.dataset_revision
                or row.dataset_sha256 != inventory.dataset_sha256
                or row.stratum != inventory.stratum
            ):
                raise ValueError("INCOMPATIBLE_SOURCE_DATASET_OR_SUPPLIER_STRATUM")
            values = []
            missing_component = invalid_component = nonfinite_component = False
            for component in (row.soil, row.water, row.other):
                if units.classify_unit(component.unit)[1] != QuantityKind.MASS:
                    raise ValueError("RECORDED_COMPONENT_REQUIRES_MASS_UNIT")
                if component.token is None or not component.token.strip():
                    missing_component = True
                    continue
                try:
                    parsed = Decimal(component.token)
                except InvalidOperation:
                    invalid_component = True
                    continue
                if not parsed.is_finite():
                    nonfinite_component = True
                    continue
                try:
                    amount = admit_physical_to_decimal(parsed)
                except ValueError:
                    invalid_component = True
                    continue
                values.append(
                    units.convert(
                        amount, source_unit=component.unit, target_unit="kg"
                    ).converted_value
                )
            if invalid_component or missing_component or nonfinite_component:
                rejected += invalid_component or nonfinite_component
                invalid += invalid_component
                nonfinite += nonfinite_component
                missing += missing_component
                continue
            sums.append(sum(values, Decimal(0)))
            if all(value.is_zero() for value in values):
                all_zero_count += 1
                measured_zero_count += row.zero_meaning == "measured"

        observed = len(sums)
        numerator = denominator = None
        value = None
        reason = "OK"
        if ctx.metric_id == "S03.FINITE":
            numerator, denominator = Decimal(observed), Decimal(expected)
        elif ctx.metric_id == "S03.ZERO":
            numerator, denominator = Decimal(all_zero_count), Decimal(observed)
        elif observed:
            median = _median(sums)
            value = (
                median
                if ctx.metric_id == "S04.MEDIAN"
                else _median([(amount - median).copy_abs() for amount in sums])
            )

        if numerator is not None and denominator:
            value = 100 * numerator / denominator
        if value is None:
            availability = ResultAvailability.UNDEFINED
            reason = "EMPTY_EXPECTED_POPULATION" if not expected else "NO_FINITE_COMPONENT_COHORT"
        elif observed < expected:
            availability = ResultAvailability.PARTIAL
            reason = "PARTIAL_FINITE_SOURCE_ROW_SUPPORT"
        else:
            availability = ResultAvailability.AVAILABLE

    percentage = ctx.metric_id.startswith("S03.")
    return issue_metric(
        ctx,
        kind=QuantityKind.DIMENSIONLESS_RATIO if percentage else QuantityKind.MASS,
        unit="%" if percentage else "kg",
        value=value,
        availability=availability,
        expected=expected,
        submitted=len(admitted),
        observed=observed,
        duplicate_count=duplicates,
        measured_zeros=measured_zero_count,
        rejected_count=rejected,
        provenance=(f"source_inventory:{evidence_digest(inventory)}", *provenance),
        policy="iron_recorded_component_source_rows_v1",
        reasons=(
            reason,
            f"ROWS_WITH_INVALID_COMPONENTS:{invalid}",
            f"ROWS_WITH_NONFINITE_COMPONENTS:{nonfinite}",
            f"ROWS_WITH_MISSING_COMPONENTS:{missing}",
            f"RECORDED_ALL_ZERO_ROWS:{all_zero_count}",
            "RECORDED_COMPONENT_PROXY_NO_METALLURGICAL_OR_SUPPLIER_RANKING_AUTHORITY",
        ),
        numerator=numerator,
        denominator=denominator,
        origin=ValueOrigin.DESCRIPTIVE_PROXY,
        qualification=ScientificQualification.NON_DECISION_PROXY,
    )
