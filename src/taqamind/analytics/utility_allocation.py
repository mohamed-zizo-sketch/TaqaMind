"""Conserved shared utility allocation authority (auxiliaries, compressed air, cooling)."""

from __future__ import annotations

from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .contracts import ResultAvailability, SectorId, ValueOrigin, ensure_valid_model
from .financial import CurrencyAmount
from .numeric import (
    exact_decimal_compare,
    isolated_financial_context,
    normalize_decimal_zero,
    parse_financial_decimal,
    quantize_currency_amount,
    validate_currency_code,
)
from .units import AnalyticsUnitAuthority

_SHARE_CONSERVATION_TOLERANCE = Decimal("1e-9")


class UtilityPoolType(StrEnum):
    """Supported shared utility pool categories."""

    SHARED_ELECTRICITY_METER = "shared_electricity_meter"
    COMPRESSED_AIR = "compressed_air"
    COOLING_REFRIGERATION = "cooling_refrigeration"
    AUXILIARY_EQUIPMENT = "auxiliary_equipment"


class AllocationDriverKind(StrEnum):
    """Explicitly required physical/engineering allocation driver."""

    METERED_SUB_SHARE = "metered_sub_share"
    ACTIVE_RUN_HOURS = "active_run_hours"
    PRODUCTION_OUTPUT = "production_output"
    ENGINEERING_WEIGHT = "engineering_weight"


class UtilityRecipientShare(BaseModel):
    """Individual downstream consumer share inside a conserved utility pool."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    consumer_id: str = Field(min_length=1)
    measurement_boundary: str = Field(min_length=1)
    share_weight: Decimal | None = None
    driver_quantity: Decimal | None = None

    @field_validator("share_weight", "driver_quantity", mode="before")
    @classmethod
    def _val_dec(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)


class SharedUtilityAllocationRequest(BaseModel):
    """Typed shared utility allocation request preventing parent/child double counting."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pool_id: str = Field(min_length=1)
    parent_meter_id: str = Field(min_length=1)
    pool_type: UtilityPoolType
    allocation_driver: AllocationDriverKind
    factory_id: UUID
    sector: SectorId
    measurement_boundary: str = Field(min_length=1)
    period_start: datetime
    period_end: datetime
    source_utility_quantity: Decimal
    source_unit: str = "kWh"
    source_billing_amount: CurrencyAmount | None = None
    driver_total_denominator: Decimal | None = None
    normalize_within_tolerance: bool = False
    recipients: tuple[UtilityRecipientShare, ...] = Field(min_length=1)

    @field_validator("source_utility_quantity", "driver_total_denominator", mode="before")
    @classmethod
    def _val_qty(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_request(self) -> Self:
        if self.period_start.utcoffset() is None or self.period_end.utcoffset() is None:
            raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:period")
        if self.period_start > self.period_end:
            raise ValueError("INVALID_PERIOD_RANGE")
        if self.source_billing_amount is not None:
            ensure_valid_model(self.source_billing_amount, CurrencyAmount)
        return self


class AllocatedRecipientItem(BaseModel):
    """Allocated share, physical quantity, and optional cost per recipient."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    consumer_id: str
    origin: ValueOrigin
    share_fraction: Decimal
    allocated_kwh: Decimal
    allocated_amount: CurrencyAmount | None = None


class SharedUtilityAllocationResult(BaseModel):
    """Conserved shared utility allocation output distinguishing measured source vs residual."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pool_id: str
    parent_meter_id: str
    availability: ResultAvailability
    source_kwh: Decimal
    allocated_items: tuple[AllocatedRecipientItem, ...]
    total_allocated_share: Decimal
    original_share_sum: Decimal | None = None
    normalization_applied: bool = False
    total_allocated_kwh: Decimal
    unallocated_residual_kwh: Decimal
    physical_rounding_residual_kwh: Decimal | None = None
    residual_note: str = (
        "ALLOCATED_LOSS_RESIDUAL:arithmetic_unallocated_remainder_not_confirmed_leakage"
    )
    allocated_amount_total: CurrencyAmount | None = None
    unallocated_residual_amount: CurrencyAmount | None = None
    currency_rounding_residual: CurrencyAmount | None = None
    reason_codes: tuple[str, ...] = ()


def allocate_shared_utility(
    *,
    request: SharedUtilityAllocationRequest,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> SharedUtilityAllocationResult:
    """Allocate shared utility energy & cost with strict conservation and duplicate rejection."""

    valid_req = ensure_valid_model(request, SharedUtilityAllocationRequest)
    auth = unit_authority or AnalyticsUnitAuthority()
    source_kwh = auth.convert(
        valid_req.source_utility_quantity,
        source_unit=valid_req.source_unit,
        target_unit="kWh",
    ).converted_value

    seen_consumers: set[str] = set()
    resolved_shares: list[tuple[UtilityRecipientShare, Decimal]] = []

    for raw_r in valid_req.recipients:
        rec = ensure_valid_model(raw_r, UtilityRecipientShare)
        if rec.consumer_id == valid_req.parent_meter_id:
            raise ValueError(f"DOUBLE_COUNT_PARENT_AND_CHILD_ENERGY_FORBIDDEN:{rec.consumer_id}")
        if rec.consumer_id in seen_consumers:
            raise ValueError(f"DUPLICATE_CONSUMER_IDENTIFIER:{rec.consumer_id}")
        seen_consumers.add(rec.consumer_id)

        if rec.measurement_boundary != valid_req.measurement_boundary:
            raise ValueError(
                f"INCOMPATIBLE_MEASUREMENT_BOUNDARY:{rec.consumer_id}:"
                f"{rec.measurement_boundary}!={valid_req.measurement_boundary}"
            )

        if rec.share_weight is not None:
            if (
                exact_decimal_compare(rec.share_weight, Decimal(0)) < 0
                or exact_decimal_compare(rec.share_weight, Decimal(1)) > 0
            ):
                raise ValueError(f"INVALID_ALLOCATION_SHARE:{rec.consumer_id}")
            share = rec.share_weight
        elif rec.driver_quantity is not None:
            if valid_req.driver_total_denominator is None or (
                valid_req.driver_total_denominator.is_zero()
            ):
                return SharedUtilityAllocationResult(
                    pool_id=valid_req.pool_id,
                    parent_meter_id=valid_req.parent_meter_id,
                    availability=ResultAvailability.UNAVAILABLE,
                    source_kwh=source_kwh,
                    allocated_items=(),
                    total_allocated_share=Decimal(0),
                    total_allocated_kwh=Decimal(0),
                    unallocated_residual_kwh=source_kwh,
                    reason_codes=("MISSING_DRIVER_TOTAL_DENOMINATOR",),
                )
            with isolated_financial_context():
                share = rec.driver_quantity / valid_req.driver_total_denominator
            if (
                exact_decimal_compare(share, Decimal(0)) < 0
                or exact_decimal_compare(share, Decimal(1)) > 0
            ):
                raise ValueError(f"INVALID_DRIVER_ALLOCATION_SHARE:{rec.consumer_id}")
        else:
            # Never allocate missing weights with arbitrary equal shares.
            return SharedUtilityAllocationResult(
                pool_id=valid_req.pool_id,
                parent_meter_id=valid_req.parent_meter_id,
                availability=ResultAvailability.UNAVAILABLE,
                source_kwh=source_kwh,
                allocated_items=(),
                total_allocated_share=Decimal(0),
                total_allocated_kwh=Decimal(0),
                unallocated_residual_kwh=source_kwh,
                reason_codes=(f"MISSING_ALLOCATION_DRIVER_FOR_CONSUMER:{rec.consumer_id}",),
            )
        resolved_shares.append((rec, share))

    with isolated_financial_context():
        share_sum = sum((s for _, s in resolved_shares), Decimal(0))
        max_allowed = Decimal(1) + _SHARE_CONSERVATION_TOLERANCE
        if exact_decimal_compare(share_sum, max_allowed) > 0:
            raise ValueError(f"ALLOCATION_CONSERVATION_VIOLATED:share_sum={share_sum}")

        normalization_applied = False
        effective_shares: list[tuple[UtilityRecipientShare, Decimal]] = resolved_shares
        if exact_decimal_compare(share_sum, Decimal(1)) > 0:
            if not valid_req.normalize_within_tolerance:
                raise ValueError(f"ALLOCATION_OVER_ALLOCATION_FORBIDDEN:share_sum={share_sum}")
            effective_shares = [(rec, s / share_sum) for rec, s in resolved_shares]
            normalization_applied = True
            eff_share_sum = sum((s for _, s in effective_shares), Decimal(0))
            if exact_decimal_compare(eff_share_sum, Decimal(1)) > 0:
                eff_share_sum = Decimal(1)
        else:
            eff_share_sum = share_sum

        res_share = normalize_decimal_zero(Decimal(1) - eff_share_sum)

    items: list[AllocatedRecipientItem] = []
    curr = valid_req.source_billing_amount.currency if valid_req.source_billing_amount else None
    src_amt = valid_req.source_billing_amount.amount if valid_req.source_billing_amount else None
    if curr is not None:
        validate_currency_code(curr)

    with isolated_financial_context():
        quantized_entries: list[
            tuple[UtilityRecipientShare, Decimal, Decimal, CurrencyAmount | None]
        ] = []
        total_alloc_kwh = Decimal(0)
        total_alloc_amt = Decimal(0)
        for rec, s in effective_shares:
            alloc_kwh = normalize_decimal_zero(
                (source_kwh * s).quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
            )
            total_alloc_kwh += alloc_kwh
            alloc_curr_amt: CurrencyAmount | None = None
            if curr is not None and src_amt is not None:
                q_amt = quantize_currency_amount(src_amt * s, curr)
                total_alloc_amt += q_amt
                alloc_curr_amt = CurrencyAmount(amount=q_amt, currency=curr)
            quantized_entries.append((rec, s, alloc_kwh, alloc_curr_amt))

        # Verify strict physical conservation without ever hiding negative over-allocation.
        res_kwh_raw = normalize_decimal_zero(source_kwh - total_alloc_kwh)
        if exact_decimal_compare(res_kwh_raw, Decimal(0)) < 0:
            overshoot = -res_kwh_raw
            if not valid_req.normalize_within_tolerance or (
                exact_decimal_compare(overshoot, Decimal("0.00001")) > 0
            ):
                raise ValueError(
                    f"ALLOCATION_OVER_ALLOCATION_FORBIDDEN:allocated={total_alloc_kwh}:source={source_kwh}"
                )
            # Reconcile quantized rounding overshoot within 1e-5 kWh onto largest consumer cleanly.
            largest_idx = max(range(len(quantized_entries)), key=lambda i: quantized_entries[i][2])
            l_rec, l_s, l_kwh, l_amt = quantized_entries[largest_idx]
            if exact_decimal_compare(l_kwh, overshoot) < 0:
                raise ValueError(
                    f"ALLOCATION_OVER_ALLOCATION_FORBIDDEN:allocated={total_alloc_kwh}:source={source_kwh}"
                )
            quantized_entries[largest_idx] = (
                l_rec,
                l_s,
                normalize_decimal_zero(l_kwh - overshoot),
                l_amt,
            )
            total_alloc_kwh = normalize_decimal_zero(total_alloc_kwh - overshoot)
            res_kwh_raw = normalize_decimal_zero(source_kwh - total_alloc_kwh)
            normalization_applied = True

        for rec, s, alloc_kwh, alloc_curr_amt in quantized_entries:
            items.append(
                AllocatedRecipientItem(
                    consumer_id=rec.consumer_id,
                    origin=ValueOrigin.ALLOCATED,
                    share_fraction=s,
                    allocated_kwh=alloc_kwh,
                    allocated_amount=alloc_curr_amt,
                )
            )

        res_kwh = res_kwh_raw
        expected_unalloc_raw = source_kwh * res_share
        phys_rounding_res = normalize_decimal_zero(res_kwh - expected_unalloc_raw)

        alloc_amt_obj: CurrencyAmount | None = None
        unalloc_amt_obj: CurrencyAmount | None = None
        rounding_res_obj: CurrencyAmount | None = None
        if curr is not None and src_amt is not None:
            unalloc_q = quantize_currency_amount(src_amt * res_share, curr)
            rounding_diff = quantize_currency_amount(src_amt - (total_alloc_amt + unalloc_q), curr)
            alloc_amt_obj = CurrencyAmount(
                amount=quantize_currency_amount(total_alloc_amt, curr), currency=curr
            )
            unalloc_amt_obj = CurrencyAmount(amount=unalloc_q, currency=curr)
            rounding_res_obj = CurrencyAmount(amount=rounding_diff, currency=curr)

    return SharedUtilityAllocationResult(
        pool_id=valid_req.pool_id,
        parent_meter_id=valid_req.parent_meter_id,
        availability=ResultAvailability.AVAILABLE,
        source_kwh=source_kwh,
        allocated_items=tuple(items),
        total_allocated_share=eff_share_sum,
        original_share_sum=share_sum,
        normalization_applied=normalization_applied,
        total_allocated_kwh=total_alloc_kwh,
        unallocated_residual_kwh=res_kwh,
        physical_rounding_residual_kwh=phys_rounding_res,
        allocated_amount_total=alloc_amt_obj,
        unallocated_residual_amount=unalloc_amt_obj,
        currency_rounding_residual=rounding_res_obj,
        reason_codes=(("OK_NORMALIZED_WITHIN_TOLERANCE",) if normalization_applied else ("OK",)),
    )
