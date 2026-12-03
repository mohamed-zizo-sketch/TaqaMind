"""Bounded electricity tariff, demand charge, tax, and billing reconciliation authority."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Self
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from taqamind.core.interfaces.artifacts import SHA256Digest, calculate_bytes_sha256

from .contracts import (
    FinancialAuthorityStatus,
    ResultAvailability,
    SectorId,
    ValueOrigin,
    ensure_valid_model,
)
from .financial import CurrencyAmount
from .numeric import (
    canonical_decimal_str,
    exact_decimal_compare,
    isolated_financial_context,
    parse_financial_decimal,
    quantize_currency_amount,
    validate_currency_code,
)
from .units import AnalyticsUnitAuthority


class EnergyEvidenceKind(StrEnum):
    """Strict separation between metered, allocated, predicted, nameplate, and scenario energy."""

    MEASURED_ACTIVE_KWH = "measured_active_kwh"
    ALLOCATED_KWH = "allocated_kwh"
    PREDICTED_KWH = "predicted_kwh"
    THEORETICAL_NAMEPLATE_KWH = "theoretical_nameplate_kwh"
    SCENARIO_KWH = "scenario_kwh"


class EnergyChargeBasis(StrEnum):
    """Supported energy pricing structures."""

    FLAT = "flat"
    TOU = "tou"
    TIERED = "tiered"


class DemandBillingBasis(StrEnum):
    """Supported billing demand measurement bases."""

    KW = "kW"
    KVA = "kVA"


class TaxableBaseKind(StrEnum):
    """Statutory taxable base selector preventing double-taxation or unsupported bases."""

    ENERGY_ONLY = "energy_only"
    ENERGY_AND_DEMAND = "energy_and_demand"
    PRE_TAX_SUBTOTAL = "pre_tax_subtotal"


class TierBlockRule(BaseModel):
    """Single monotonic tiered energy block (progressive block or cumulative slab)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    block_id: str = Field(min_length=1)
    upper_bound_kwh: Decimal | None = None
    rate_per_kwh: Decimal

    @field_validator("upper_bound_kwh", mode="before")
    @classmethod
    def _val_bound(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False, allow_zero=False)

    @field_validator("rate_per_kwh", mode="before")
    @classmethod
    def _val_rate(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)


class DemandChargeRule(BaseModel):
    """Configured billing demand charge parameters."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rule_id: str = Field(min_length=1)
    basis: DemandBillingBasis = DemandBillingBasis.KW
    integration_window_min: int = Field(default=15, ge=1, le=120)
    rate_per_unit: Decimal
    contractual_minimum_units: Decimal = Decimal(0)
    ratchet_floor_units: Decimal = Decimal(0)
    avoidable_on_kwh_reduction: bool = False

    @field_validator(
        "rate_per_unit", "contractual_minimum_units", "ratchet_floor_units", mode="before"
    )
    @classmethod
    def _val_dec(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)


class FixedChargeComponent(BaseModel):
    """Fixed account/connection fee (not automatically avoidable on kWh savings)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    component_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    amount: Decimal
    avoidable_on_kwh_reduction: bool = False

    @field_validator("amount", mode="before")
    @classmethod
    def _val_amt(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)


class OtherChargeComponent(BaseModel):
    """Documented non-tax utility surcharge or rebate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    component_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    amount: Decimal

    @field_validator("amount", mode="before")
    @classmethod
    def _val_amt(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=True)


class TaxComponentRule(BaseModel):
    """Explicit tax/levy rule anchored to one taxable base."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tax_id: str = Field(min_length=1)
    rate_fraction: Decimal
    taxable_base: TaxableBaseKind

    @field_validator("rate_fraction", mode="before")
    @classmethod
    def _val_rate(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)


class TariffSchedule(BaseModel):
    """Immutable source-grounded electricity tariff schedule contract."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tariff_id: str = Field(min_length=1)
    tariff_version: str = Field(min_length=1)
    factory_id: UUID
    billing_scope: str = Field(min_length=1)
    currency: str
    timezone_name: str = Field(min_length=1)
    effective_start: datetime
    effective_end: datetime
    charge_basis: EnergyChargeBasis
    flat_rate_per_kwh: Decimal | None = None
    tou_rates_per_kwh: tuple[tuple[str, Decimal], ...] = ()
    tiered_blocks: tuple[TierBlockRule, ...] = ()
    demand_rule: DemandChargeRule | None = None
    fixed_charges: tuple[FixedChargeComponent, ...] = ()
    other_charges: tuple[OtherChargeComponent, ...] = ()
    taxes: tuple[TaxComponentRule, ...] = ()
    supersedes_tariff_id: str | None = None
    source_authority: str = Field(min_length=1)
    approval_ref: str = Field(min_length=1)
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.APPROVED
    value_origin: ValueOrigin = ValueOrigin.MEASURED

    @field_validator("currency")
    @classmethod
    def _val_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @field_validator("flat_rate_per_kwh", mode="before")
    @classmethod
    def _val_flat(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_tariff_structure(self) -> Self:
        for dt, lbl in (
            (self.effective_start, "effective_start"),
            (self.effective_end, "effective_end"),
        ):
            if dt.utcoffset() is None:
                raise ValueError(f"TIMESTAMP_MUST_BE_TIMEZONE_AWARE:{lbl}")
        if self.effective_start >= self.effective_end:
            raise ValueError("INVALID_TARIFF_EFFECTIVE_WINDOW")
        try:
            ZoneInfo(self.timezone_name)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"INVALID_BILLING_TIMEZONE:{self.timezone_name}") from exc

        if self.charge_basis == EnergyChargeBasis.FLAT:
            if self.flat_rate_per_kwh is None:
                raise ValueError("FLAT_TARIFF_REQUIRES_FLAT_RATE")
        elif self.charge_basis == EnergyChargeBasis.TOU:
            if not self.tou_rates_per_kwh:
                raise ValueError("TOU_TARIFF_REQUIRES_BAND_RATES")
            band_names = [b for b, _ in self.tou_rates_per_kwh]
            if len(band_names) != len(set(band_names)):
                raise ValueError("DUPLICATE_TOU_BAND_NAME")
            for band, rate in self.tou_rates_per_kwh:
                if not band.strip():
                    raise ValueError("EMPTY_TOU_BAND_NAME")
                parse_financial_decimal(rate, allow_negative=False)
        elif self.charge_basis == EnergyChargeBasis.TIERED:
            if not self.tiered_blocks:
                raise ValueError("TIERED_TARIFF_REQUIRES_BLOCKS")
            prev_bound = Decimal(0)
            for idx, blk in enumerate(self.tiered_blocks):
                ensure_valid_model(blk, TierBlockRule)
                if idx < len(self.tiered_blocks) - 1:
                    if blk.upper_bound_kwh is None:
                        raise ValueError("OPEN_ENDED_TIER_MUST_BE_LAST")
                    if exact_decimal_compare(blk.upper_bound_kwh, prev_bound) <= 0:
                        raise ValueError("TIER_UPPER_BOUNDS_MUST_BE_STRICTLY_INCREASING")
                    prev_bound = blk.upper_bound_kwh
                elif blk.upper_bound_kwh is not None and (
                    exact_decimal_compare(blk.upper_bound_kwh, prev_bound) <= 0
                ):
                    raise ValueError("TIER_UPPER_BOUNDS_MUST_BE_STRICTLY_INCREASING")

        # Validate unique IDs across fixed, other, and tax components.
        all_comp_ids = (
            [c.component_id for c in self.fixed_charges]
            + [c.component_id for c in self.other_charges]
            + [t.tax_id for t in self.taxes]
        )
        if len(all_comp_ids) != len(set(all_comp_ids)):
            raise ValueError("DUPLICATE_BILLING_COMPONENT_ID_IN_TARIFF")
        return self


class TariffScheduleBook:
    """Effective-dated tariff resolver forbidding overlapping windows."""

    def __init__(self, schedules: list[TariffSchedule] | tuple[TariffSchedule, ...]) -> None:
        by_scope: dict[tuple[UUID, str], list[TariffSchedule]] = {}
        seen_keys: set[tuple[str, str]] = set()
        for raw in schedules:
            spec = ensure_valid_model(raw, TariffSchedule)
            tkey = (spec.tariff_id, spec.tariff_version)
            if tkey in seen_keys:
                raise ValueError(f"DUPLICATE_TARIFF_ID_VERSION:{tkey}")
            seen_keys.add(tkey)
            bucket = by_scope.setdefault((spec.factory_id, spec.billing_scope), [])
            for other in bucket:
                if (
                    spec.effective_start < other.effective_end
                    and other.effective_start < spec.effective_end
                ):
                    raise ValueError(
                        f"AMBIGUOUS_OVERLAPPING_TARIFF_WINDOW:{spec.tariff_id}:{other.tariff_id}"
                    )
            bucket.append(spec)
        self._by_scope = by_scope

    def resolve(
        self,
        *,
        factory_id: UUID,
        billing_scope: str,
        at: datetime,
    ) -> TariffSchedule | None:
        """Return active tariff at `at` or None when unavailable (no nearest guess)."""

        if at.utcoffset() is None:
            raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:at")
        matches = [
            s
            for s in self._by_scope.get((factory_id, billing_scope), [])
            if s.effective_start <= at < s.effective_end
        ]
        if len(matches) != 1:
            return None
        return matches[0]


class EnergyBillingInput(BaseModel):
    """Typed energy and demand usage evidence for tariff evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    factory_id: UUID
    sector: SectorId
    process: str = Field(min_length=1)
    billing_scope: str = Field(min_length=1)
    period_start: datetime
    period_end: datetime
    as_of: datetime
    evidence_kind: EnergyEvidenceKind
    total_energy_quantity: Decimal | None = None
    energy_unit: str = "kWh"
    tou_band_quantities: tuple[tuple[str, Decimal], ...] = ()
    measured_billing_demand: Decimal | None = None
    demand_unit: DemandBillingBasis = DemandBillingBasis.KW
    tou_population_complete: bool = True
    tou_total_tolerance_kwh: Decimal = Decimal("0.001")
    source_provenance: tuple[str, ...] = Field(min_length=1)

    @field_validator(
        "total_energy_quantity",
        "measured_billing_demand",
        "tou_total_tolerance_kwh",
        mode="before",
    )
    @classmethod
    def _val_dec(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @model_validator(mode="after")
    def _validate_billing_input(self) -> Self:
        for dt, lbl in (
            (self.period_start, "period_start"),
            (self.period_end, "period_end"),
            (self.as_of, "as_of"),
        ):
            if dt.utcoffset() is None:
                raise ValueError(f"TIMESTAMP_MUST_BE_TIMEZONE_AWARE:{lbl}")
        if self.period_start > self.period_end:
            raise ValueError("INVALID_PERIOD_RANGE:period_start_after_period_end")
        if (
            self.evidence_kind
            in {
                EnergyEvidenceKind.PREDICTED_KWH,
                EnergyEvidenceKind.THEORETICAL_NAMEPLATE_KWH,
            }
            and not self.source_provenance
        ):
            raise ValueError("SOURCE_PROVENANCE_REQUIRED")
        if self.tou_band_quantities:
            bands = [b for b, _ in self.tou_band_quantities]
            if len(bands) != len(set(bands)):
                raise ValueError("DUPLICATE_TOU_BAND_INPUT")
            for _, q in self.tou_band_quantities:
                parse_financial_decimal(q, allow_negative=False)
        return self


class ElectricityBillResult(BaseModel):
    """Reconciled electricity bill or truthful unavailable/incomplete estimate."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    factory_id: UUID
    billing_scope: str
    tariff_id: str | None = None
    tariff_version: str | None = None
    currency: str | None = None
    availability: ResultAvailability
    is_complete_bill: bool
    value_origin: ValueOrigin
    financial_authority: FinancialAuthorityStatus
    energy_charge: CurrencyAmount | None = None
    demand_charge: CurrencyAmount | None = None
    fixed_charge: CurrencyAmount | None = None
    other_charges: CurrencyAmount | None = None
    tax_charge: CurrencyAmount | None = None
    rounding_adjustment: CurrencyAmount | None = None
    total_amount: CurrencyAmount | None = None
    raw_unrounded_total: Decimal | None = None
    billed_kwh: Decimal | None = None
    effective_demand_units: Decimal | None = None
    reason_codes: tuple[str, ...] = ()
    content_sha256: SHA256Digest | None = None


def _bill_digest(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    return calculate_bytes_sha256(raw)


def _compute_tiered_charge(total_kwh: Decimal, blocks: tuple[TierBlockRule, ...]) -> Decimal:
    with isolated_financial_context():
        remaining = total_kwh
        prev_cap = Decimal(0)
        total_cost = Decimal(0)
        for blk in blocks:
            if exact_decimal_compare(remaining, Decimal(0)) <= 0:
                break
            if blk.upper_bound_kwh is None:
                slice_kwh = remaining
            else:
                band_width = blk.upper_bound_kwh - prev_cap
                slice_kwh = (
                    remaining if exact_decimal_compare(remaining, band_width) <= 0 else band_width
                )
                prev_cap = blk.upper_bound_kwh
            total_cost += slice_kwh * blk.rate_per_kwh
            remaining -= slice_kwh
        if exact_decimal_compare(remaining, Decimal(0)) > 0:
            raise ValueError("TIERED_TARIFF_DOES_NOT_COVER_TOTAL_CONSUMPTION")
        return total_cost


def evaluate_electricity_bill(
    *,
    billing_input: EnergyBillingInput,
    tariff: TariffSchedule | None,
    unit_authority: AnalyticsUnitAuthority | None = None,
) -> ElectricityBillResult:
    """Evaluate electricity billing components strictly from admitted evidence and tariff."""

    valid_in = ensure_valid_model(billing_input, EnergyBillingInput)
    auth = unit_authority or AnalyticsUnitAuthority()

    # Preserve non-metered provenance strictly; never stamp predicted/nameplate as measured actuals.
    origin_map = {
        EnergyEvidenceKind.MEASURED_ACTIVE_KWH: ValueOrigin.MEASURED,
        EnergyEvidenceKind.ALLOCATED_KWH: ValueOrigin.ALLOCATED,
        EnergyEvidenceKind.PREDICTED_KWH: ValueOrigin.PREDICTED,
        EnergyEvidenceKind.THEORETICAL_NAMEPLATE_KWH: ValueOrigin.DESCRIPTIVE_PROXY,
        EnergyEvidenceKind.SCENARIO_KWH: ValueOrigin.SCENARIO,
    }
    res_origin = origin_map[valid_in.evidence_kind]

    if tariff is None:
        return ElectricityBillResult(
            factory_id=valid_in.factory_id,
            billing_scope=valid_in.billing_scope,
            availability=ResultAvailability.UNAVAILABLE,
            is_complete_bill=False,
            value_origin=res_origin,
            financial_authority=FinancialAuthorityStatus.MISSING_AUTHORITY,
            reason_codes=("MISSING_APPLICABLE_TARIFF",),
        )

    valid_tariff = ensure_valid_model(tariff, TariffSchedule)
    if valid_tariff.factory_id != valid_in.factory_id:
        raise ValueError("TARIFF_FACTORY_MISMATCH")
    if valid_tariff.billing_scope != valid_in.billing_scope:
        raise ValueError("TARIFF_BILLING_SCOPE_MISMATCH")
    if (
        valid_in.period_start < valid_tariff.effective_start
        or valid_in.period_end > valid_tariff.effective_end
    ):
        return ElectricityBillResult(
            factory_id=valid_in.factory_id,
            billing_scope=valid_in.billing_scope,
            tariff_id=valid_tariff.tariff_id,
            tariff_version=valid_tariff.tariff_version,
            currency=valid_tariff.currency,
            availability=ResultAvailability.UNAVAILABLE,
            is_complete_bill=False,
            value_origin=res_origin,
            financial_authority=valid_tariff.financial_authority,
            reason_codes=("BILLING_PERIOD_OUTSIDE_TARIFF_EFFECTIVE_WINDOW",),
        )

    if valid_in.evidence_kind in {
        EnergyEvidenceKind.PREDICTED_KWH,
        EnergyEvidenceKind.THEORETICAL_NAMEPLATE_KWH,
    }:
        fin_auth = FinancialAuthorityStatus.UNAPPROVED
    elif valid_in.evidence_kind == EnergyEvidenceKind.SCENARIO_KWH:
        fin_auth = FinancialAuthorityStatus.SCENARIO_ONLY
    else:
        fin_auth = valid_tariff.financial_authority

    curr = valid_tariff.currency

    # Resolve variable energy charge strictly according to charge basis
    if valid_tariff.charge_basis == EnergyChargeBasis.TOU:
        if not valid_in.tou_band_quantities:
            return ElectricityBillResult(
                factory_id=valid_in.factory_id,
                billing_scope=valid_in.billing_scope,
                tariff_id=valid_tariff.tariff_id,
                tariff_version=valid_tariff.tariff_version,
                currency=curr,
                availability=ResultAvailability.UNAVAILABLE,
                is_complete_bill=False,
                value_origin=res_origin,
                financial_authority=fin_auth,
                reason_codes=("MISSING_TOU_BAND_CONSUMPTION_BREAKDOWN",),
            )
        if not valid_in.tou_population_complete:
            return ElectricityBillResult(
                factory_id=valid_in.factory_id,
                billing_scope=valid_in.billing_scope,
                tariff_id=valid_tariff.tariff_id,
                tariff_version=valid_tariff.tariff_version,
                currency=curr,
                availability=ResultAvailability.UNAVAILABLE,
                is_complete_bill=False,
                value_origin=res_origin,
                financial_authority=fin_auth,
                reason_codes=("INCOMPLETE_TOU_POPULATION_COVERAGE",),
            )
        rate_map = dict(valid_tariff.tou_rates_per_kwh)
        in_map = dict(valid_in.tou_band_quantities)
        unknown_bands = sorted(set(in_map) - set(rate_map))
        if unknown_bands:
            raise ValueError(f"UNKNOWN_TOU_BANDS:{unknown_bands}")
        missing_bands = sorted(set(rate_map) - set(in_map))
        if missing_bands:
            return ElectricityBillResult(
                factory_id=valid_in.factory_id,
                billing_scope=valid_in.billing_scope,
                tariff_id=valid_tariff.tariff_id,
                tariff_version=valid_tariff.tariff_version,
                currency=curr,
                availability=ResultAvailability.UNAVAILABLE,
                is_complete_bill=False,
                value_origin=res_origin,
                financial_authority=fin_auth,
                reason_codes=(f"INCOMPLETE_TOU_BAND_DATA:{missing_bands}",),
            )
        with isolated_financial_context():
            billed_kwh = Decimal(0)
            energy_raw = Decimal(0)
            for b, qty in in_map.items():
                conv_q = auth.convert(
                    qty, source_unit=valid_in.energy_unit, target_unit="kWh"
                ).converted_value
                billed_kwh += conv_q
                energy_raw += conv_q * rate_map[b]
            if valid_in.total_energy_quantity is not None:
                expected_total_kwh = auth.convert(
                    valid_in.total_energy_quantity,
                    source_unit=valid_in.energy_unit,
                    target_unit="kWh",
                ).converted_value
                if (
                    exact_decimal_compare(
                        (billed_kwh - expected_total_kwh).copy_abs(),
                        valid_in.tou_total_tolerance_kwh,
                    )
                    > 0
                ):
                    raise ValueError(
                        f"TOU_BANDS_TOTAL_MISMATCH:bands={billed_kwh}:total={expected_total_kwh}"
                    )
    else:
        if valid_in.tou_band_quantities:
            raise ValueError(
                f"UNEXPECTED_TOU_BANDS_FOR_NON_TOU_TARIFF:{valid_tariff.charge_basis.value}"
            )
        if valid_in.total_energy_quantity is None:
            return ElectricityBillResult(
                factory_id=valid_in.factory_id,
                billing_scope=valid_in.billing_scope,
                tariff_id=valid_tariff.tariff_id,
                tariff_version=valid_tariff.tariff_version,
                currency=curr,
                availability=ResultAvailability.UNAVAILABLE,
                is_complete_bill=False,
                value_origin=res_origin,
                financial_authority=fin_auth,
                reason_codes=("MISSING_ENERGY_QUANTITY",),
            )
        billed_kwh = auth.convert(
            valid_in.total_energy_quantity, source_unit=valid_in.energy_unit, target_unit="kWh"
        ).converted_value
        if valid_tariff.charge_basis == EnergyChargeBasis.FLAT:
            if valid_tariff.flat_rate_per_kwh is None:
                raise ValueError("FLAT_TARIFF_MISSING_RATE")
            with isolated_financial_context():
                energy_raw = billed_kwh * valid_tariff.flat_rate_per_kwh
        else:
            energy_raw = _compute_tiered_charge(billed_kwh, valid_tariff.tiered_blocks)

    # Demand charge: never infer demand from kWh / elapsed hours
    eff_demand: Decimal | None = None
    demand_raw = Decimal(0)
    if valid_tariff.demand_rule is not None:
        if valid_in.measured_billing_demand is None:
            return ElectricityBillResult(
                factory_id=valid_in.factory_id,
                billing_scope=valid_in.billing_scope,
                tariff_id=valid_tariff.tariff_id,
                tariff_version=valid_tariff.tariff_version,
                currency=curr,
                availability=ResultAvailability.UNAVAILABLE,
                is_complete_bill=False,
                value_origin=res_origin,
                financial_authority=fin_auth,
                reason_codes=("MISSING_DEMAND_MEASUREMENT",),
            )
        if valid_in.demand_unit != valid_tariff.demand_rule.basis:
            raise ValueError(
                f"DEMAND_BASIS_MISMATCH:{valid_in.demand_unit.value}:"
                f"{valid_tariff.demand_rule.basis.value}"
            )
        with isolated_financial_context():
            eff_demand = max(
                valid_in.measured_billing_demand,
                valid_tariff.demand_rule.contractual_minimum_units,
                valid_tariff.demand_rule.ratchet_floor_units,
            )
            demand_raw = eff_demand * valid_tariff.demand_rule.rate_per_unit

    with isolated_financial_context():
        fixed_raw = sum((c.amount for c in valid_tariff.fixed_charges), Decimal(0))
        other_raw = sum((c.amount for c in valid_tariff.other_charges), Decimal(0))

        tax_raw = Decimal(0)
        for tr in valid_tariff.taxes:
            if tr.taxable_base == TaxableBaseKind.ENERGY_ONLY:
                base = energy_raw
            elif tr.taxable_base == TaxableBaseKind.ENERGY_AND_DEMAND:
                base = energy_raw + demand_raw
            else:
                base = energy_raw + demand_raw + fixed_raw + other_raw
            tax_raw += base * tr.rate_fraction

        total_raw = energy_raw + demand_raw + fixed_raw + other_raw + tax_raw

    is_complete = (
        valid_in.as_of >= valid_in.period_end
        and valid_in.evidence_kind == EnergyEvidenceKind.MEASURED_ACTIVE_KWH
        and valid_tariff.financial_authority == FinancialAuthorityStatus.APPROVED
    )
    reasons = ("OK",) if is_complete else ("NON_FINAL_OR_ESTIMATED_BILLING_RESULT",)

    with isolated_financial_context():
        e_amt = CurrencyAmount(amount=quantize_currency_amount(energy_raw, curr), currency=curr)
        d_amt = CurrencyAmount(amount=quantize_currency_amount(demand_raw, curr), currency=curr)
        f_amt = CurrencyAmount(amount=quantize_currency_amount(fixed_raw, curr), currency=curr)
        o_amt = CurrencyAmount(amount=quantize_currency_amount(other_raw, curr), currency=curr)
        t_amt = CurrencyAmount(amount=quantize_currency_amount(tax_raw, curr), currency=curr)
        tot_amt = CurrencyAmount(amount=quantize_currency_amount(total_raw, curr), currency=curr)
        component_sum = e_amt.amount + d_amt.amount + f_amt.amount + o_amt.amount + t_amt.amount
        round_adj_amt = CurrencyAmount(
            amount=quantize_currency_amount(tot_amt.amount - component_sum, curr),
            currency=curr,
        )

    digest = _bill_digest(
        {
            "factory_id": str(valid_in.factory_id),
            "sector": valid_in.sector.value,
            "process": valid_in.process,
            "billing_scope": valid_in.billing_scope,
            "period_start": valid_in.period_start.isoformat(),
            "period_end": valid_in.period_end.isoformat(),
            "as_of": valid_in.as_of.isoformat(),
            "evidence_kind": valid_in.evidence_kind.value,
            "source_provenance": list(valid_in.source_provenance),
            "tariff_id": valid_tariff.tariff_id,
            "tariff_version": valid_tariff.tariff_version,
            "tariff_approval_ref": valid_tariff.approval_ref,
            "tariff_source_authority": valid_tariff.source_authority,
            "charge_basis": valid_tariff.charge_basis.value,
            "financial_authority": fin_auth.value,
            "currency": curr,
            "taxes": [
                {
                    "tax_id": t.tax_id,
                    "rate": canonical_decimal_str(t.rate_fraction),
                    "base": t.taxable_base.value,
                }
                for t in valid_tariff.taxes
            ],
            "demand_rule": (
                {
                    "rule_id": valid_tariff.demand_rule.rule_id,
                    "basis": valid_tariff.demand_rule.basis.value,
                    "rate": canonical_decimal_str(valid_tariff.demand_rule.rate_per_unit),
                }
                if valid_tariff.demand_rule is not None
                else None
            ),
            "measured_billing_demand": (
                canonical_decimal_str(valid_in.measured_billing_demand)
                if valid_in.measured_billing_demand is not None
                else None
            ),
            "effective_demand_units": (
                canonical_decimal_str(eff_demand) if eff_demand is not None else None
            ),
            "energy": canonical_decimal_str(e_amt.amount),
            "demand": canonical_decimal_str(d_amt.amount),
            "fixed": canonical_decimal_str(f_amt.amount),
            "other": canonical_decimal_str(o_amt.amount),
            "tax": canonical_decimal_str(t_amt.amount),
            "rounding_adjustment": canonical_decimal_str(round_adj_amt.amount),
            "total": canonical_decimal_str(tot_amt.amount),
            "raw_unrounded_total": canonical_decimal_str(total_raw),
            "billed_kwh": canonical_decimal_str(billed_kwh),
            "origin": res_origin.value,
            "calculation_policy": "electricity_bill_v1",
        }
    )

    return ElectricityBillResult(
        factory_id=valid_in.factory_id,
        billing_scope=valid_in.billing_scope,
        tariff_id=valid_tariff.tariff_id,
        tariff_version=valid_tariff.tariff_version,
        currency=curr,
        availability=(
            ResultAvailability.AVAILABLE
            if valid_in.as_of >= valid_in.period_end
            else ResultAvailability.PARTIAL
        ),
        is_complete_bill=is_complete,
        value_origin=res_origin,
        financial_authority=fin_auth,
        energy_charge=e_amt,
        demand_charge=d_amt,
        fixed_charge=f_amt,
        other_charges=o_amt,
        tax_charge=t_amt,
        rounding_adjustment=round_adj_amt,
        total_amount=tot_amt,
        raw_unrounded_total=total_raw,
        billed_kwh=billed_kwh,
        effective_demand_units=eff_demand,
        reason_codes=reasons,
        content_sha256=digest,
    )
