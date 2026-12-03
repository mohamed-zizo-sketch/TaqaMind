"""Iron S07 physical and recognized financial inventory turns."""

from __future__ import annotations

from decimal import Decimal
from typing import Literal, Self

from pydantic import field_validator, model_validator

from ..contracts import (
    AnalyticsResultEnvelope,
    FinancialAuthorityStatus,
    QuantityKind,
    ResultAvailability,
    ensure_valid_model,
)
from ..financial import CurrencyAmount, ValuationMethod
from ..kpi_engine import KPICalculationContext
from ..numeric import admit_physical_to_decimal, isolated_financial_context, validate_currency_code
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

Basis = Literal["physical_issue", "recognized_cogs"]


class InventoryBoundary(EvidenceModel):
    material_id: Identifier
    owned_stock_scope: Identifier


class AccountingBasis(EvidenceModel):
    accounting_scope: Identifier
    valuation_policy_id: Identifier
    method: ValuationMethod
    approval_ref: Identifier
    status: FinancialAuthorityStatus
    currency: Identifier
    effective_from: EvidenceTime
    effective_until: EvidenceTime

    @field_validator("currency")
    @classmethod
    def _currency_code(cls, value: str) -> str:
        return validate_currency_code(value)

    @model_validator(mode="after")
    def _validate_period(self) -> Self:
        if self.effective_until <= self.effective_from:
            raise ValueError("INVALID_ACCOUNTING_EFFECTIVE_INTERVAL")
        return self


class InventoryLedgerWindow(ReportingWindow):
    boundary: InventoryBoundary
    ledger_authority_ref: Identifier
    expected_flow_ids: frozenset[Identifier]
    accounting: AccountingBasis | None = None


class InventoryAmount(EvidenceModel):
    mass: Decimal | None = None
    mass_unit: Identifier | None = None
    money: CurrencyAmount | None = None
    accounting: AccountingBasis | None = None

    @field_validator("mass", mode="before")
    @classmethod
    def _mass_value(cls, value: object) -> Decimal | None:
        return None if value is None else admit_physical_to_decimal(value, allow_negative=False)

    @model_validator(mode="after")
    def _validate_basis(self) -> Self:
        if (
            self.mass is not None
            and self.mass_unit
            and self.money is None
            and self.accounting is None
        ):
            return self
        if self.mass is None and self.mass_unit is None and self.money and self.accounting:
            if self.money.amount < 0 or self.money.currency != self.accounting.currency:
                raise ValueError("INCOMPATIBLE_RECOGNIZED_MONEY")
            return self
        raise ValueError("EXACTLY_ONE_INVENTORY_AMOUNT_BASIS_REQUIRED")


class OwnedStockExposure(SectorEvent):
    """Exposure starts at observed_at, using a stock snapshot effective at that instant."""

    boundary: InventoryBoundary
    snapshot_at: EvidenceTime
    exposure_end: EvidenceTime
    amount: InventoryAmount

    @model_validator(mode="after")
    def _validate_exposure(self) -> Self:
        if self.snapshot_at > self.observed_at or self.exposure_end <= self.observed_at:
            raise ValueError("INVALID_STOCK_EXPOSURE")
        return self


class RecognizedInventoryFlow(SectorEvent):
    """An explicitly classified source-ledger movement at its recognition timestamp."""

    boundary: InventoryBoundary
    kind: Literal["physical_issue", "recognized_cogs", "purchase", "scenario", "transfer"]
    recognized: bool
    recognition_ref: Identifier
    amount: InventoryAmount


def _normalized_amount(
    amount: InventoryAmount, accounting: AccountingBasis | None, units: AnalyticsUnitAuthority
) -> Decimal:
    if accounting is None and amount.mass is not None and amount.mass_unit:
        return units.convert(
            amount.mass, source_unit=amount.mass_unit, target_unit="t"
        ).converted_value
    if accounting is not None and amount.money is not None and amount.accounting == accounting:
        return amount.money.amount
    raise ValueError("INVENTORY_AMOUNT_OR_ACCOUNTING_BASIS_MISMATCH")


def compute_iron_inventory_turnover(
    *,
    ctx: KPICalculationContext,
    ledger: InventoryLedgerWindow,
    exposures: tuple[OwnedStockExposure, ...],
    flows: tuple[RecognizedInventoryFlow, ...],
) -> AnalyticsResultEnvelope:
    """Use complete owned-stock exposure and recognized matching flows for the stated period."""

    ledger = ensure_valid_model(ledger, InventoryLedgerWindow)
    expected = len(ledger.expected_flow_ids)
    ctx = bind_window(ctx, ledger, expected)
    if ctx.metric_id not in {"S07.MASS", "S07.VALUE"}:
        raise ValueError("UNSUPPORTED_IRON_INVENTORY_METRIC")
    basis: Basis = "physical_issue" if ctx.metric_id == "S07.MASS" else "recognized_cogs"
    accounting = ledger.accounting
    if basis == "physical_issue" and accounting is not None:
        raise ValueError("MASS_TURNS_REQUIRE_PHYSICAL_LEDGER")
    if basis == "recognized_cogs" and (
        accounting is None
        or accounting.status != FinancialAuthorityStatus.APPROVED
        or accounting.effective_from > ledger.period_start
        or accounting.effective_until < ledger.period_end
    ):
        raise ValueError("APPROVED_EFFECTIVE_ACCOUNTING_BASIS_REQUIRED")

    stock, stock_duplicates, stock_refs = admit_events(ctx, exposures, OwnedStockExposure)
    issues, issue_duplicates, issue_refs = admit_events(ctx, flows, RecognizedInventoryFlow)
    if {row.source_event_id for row in stock} & {row.source_event_id for row in issues}:
        raise ValueError("STOCK_AND_FLOW_SOURCE_EVENT_COLLISION")
    units = AnalyticsUnitAuthority()
    cursor = ledger.period_start
    complete = True
    flow_total = weighted_total = Decimal(0)
    with isolated_financial_context():
        for row in sorted(stock, key=lambda item: item.observed_at):
            if row.boundary != ledger.boundary:
                raise ValueError("INVENTORY_BOUNDARY_MISMATCH")
            if row.observed_at < cursor or row.exposure_end > ledger.period_end:
                raise ValueError("OVERLAPPING_OR_OUT_OF_PERIOD_EXPOSURE")
            if row.observed_at != ledger.period_start and row.snapshot_at != row.observed_at:
                raise ValueError("IN_PERIOD_EXPOSURE_REQUIRES_EFFECTIVE_SNAPSHOT")
            if accounting and row.snapshot_at < accounting.effective_from:
                raise ValueError("STOCK_SNAPSHOT_PRECEDES_EFFECTIVE_ACCOUNTING_BASIS")
            complete = complete and row.observed_at == cursor
            cursor = row.exposure_end
            value = _normalized_amount(row.amount, accounting, units)
            weighted_total += value * duration_microseconds(row.observed_at, row.exposure_end)
        complete = complete and cursor == ledger.period_end

        for row in issues:
            if row.record_id not in ledger.expected_flow_ids or row.boundary != ledger.boundary:
                raise ValueError("UNKNOWN_OR_FOREIGN_INVENTORY_FLOW")
            if row.observed_at >= ledger.period_end:
                raise ValueError("INVENTORY_FLOW_OUTSIDE_HALF_OPEN_PERIOD")
            if not row.recognized or row.kind != basis:
                raise ValueError("INELIGIBLE_INVENTORY_FLOW_RECOGNITION")
            flow_total += _normalized_amount(row.amount, accounting, units)

        period_us = duration_microseconds(ledger.period_start, ledger.period_end)
        avg = weighted_total / period_us if complete else None
        if not complete or len(issues) != expected:
            value, availability, reason = (
                None,
                ResultAvailability.UNAVAILABLE,
                "INCOMPLETE_INVENTORY_EVIDENCE",
            )
        elif not avg:
            value, availability, reason = (
                None,
                ResultAvailability.UNDEFINED,
                "ZERO_AVERAGE_OWNED_STOCK",
            )
        else:
            value = flow_total * period_us / weighted_total
            availability, reason = ResultAvailability.AVAILABLE, "OK"

    amount_unit = accounting.currency if accounting else "t"
    return issue_metric(
        ctx,
        kind=QuantityKind.DIMENSIONLESS_RATIO,
        unit="turns/period",
        value=value,
        availability=availability,
        expected=expected,
        submitted=len(issues),
        observed=len(issues),
        duplicate_count=stock_duplicates + issue_duplicates,
        measured_zeros=0,
        provenance=(f"inventory_ledger:{evidence_digest(ledger)}", *stock_refs, *issue_refs),
        policy=f"iron_time_weighted_owned_stock_v1:{basis}:{amount_unit}",
        reasons=(reason,),
        numerator=flow_total if len(issues) == expected else None,
        denominator=avg,
        financial=FinancialAuthorityStatus.APPROVED
        if accounting
        else FinancialAuthorityStatus.NOT_APPLICABLE,
    )
