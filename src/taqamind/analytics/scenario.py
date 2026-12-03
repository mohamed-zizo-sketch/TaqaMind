"""Counterfactual scenario evaluation and sensitivity analysis primitives (BA-WP03)."""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from taqamind.core.interfaces.artifacts import SHA256Digest, calculate_bytes_sha256

from .contracts import (
    FinancialAuthorityStatus,
    ResultAvailability,
    ScientificQualification,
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

MANDATORY_SCENARIO_LIMITATIONS: tuple[str, ...] = (
    "COUNTERFACTUAL_SCENARIO_ONLY_NOT_REALIZED_SAVINGS",
    "UNCHANGED_FIXED_CHARGES_NOT_ASSUMED_AVOIDABLE",
)


class CostScenarioBaseline(BaseModel):
    """Comparable baseline snapshot used solely for counterfactual delta evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    baseline_id: str = Field(min_length=1)
    factory_id: UUID
    sector: SectorId
    process: str = Field(min_length=1)
    currency: str
    period_start: datetime
    period_end: datetime
    production_basis_quantity: Decimal
    production_basis_unit: str = Field(min_length=1)
    energy_kwh: Decimal
    energy_rate_per_kwh: Decimal
    demand_charge_amount: Decimal = Decimal(0)
    fixed_charge_amount: Decimal = Decimal(0)
    material_cost_amount: Decimal = Decimal(0)
    other_cost_amount: Decimal = Decimal(0)
    tax_rate_fraction: Decimal = Decimal(0)
    source_provenance: tuple[str, ...] = Field(min_length=1)

    @field_validator(
        "energy_kwh",
        "energy_rate_per_kwh",
        "demand_charge_amount",
        "fixed_charge_amount",
        "material_cost_amount",
        "other_cost_amount",
        "tax_rate_fraction",
        mode="before",
    )
    @classmethod
    def _val_dec(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("production_basis_quantity", mode="before")
    @classmethod
    def _val_prod_qty(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=False, allow_zero=False)

    @field_validator("currency")
    @classmethod
    def _val_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @model_validator(mode="after")
    def _val_period(self) -> Self:
        if self.period_start.utcoffset() is None or self.period_end.utcoffset() is None:
            raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:period")
        if self.period_start > self.period_end:
            raise ValueError("INVALID_PERIOD_RANGE")
        return self


class ScenarioAssumptionInput(BaseModel):
    """Explicit counterfactual parameter overrides for What-If cost evaluation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    scenario_id: str = Field(min_length=1)
    baseline_id: str = Field(min_length=1)
    factory_id: UUID
    sector: SectorId
    process: str = Field(min_length=1)
    currency: str
    period_start: datetime
    period_end: datetime
    production_basis_quantity: Decimal | None = None
    energy_kwh_override: Decimal | None = None
    energy_reduction_fraction: Decimal | None = None
    energy_rate_override: Decimal | None = None
    material_cost_override: Decimal | None = None
    incremental_operating_cost: Decimal = Decimal(0)
    explicit_fixed_charge_override: Decimal | None = None
    fixed_charge_change_approval_ref: str | None = None
    explicit_demand_charge_override: Decimal | None = None
    demand_charge_change_approval_ref: str | None = None
    assumptions_description: str = Field(min_length=1)
    limitations: tuple[str, ...] = (
        "COUNTERFACTUAL_SCENARIO_ONLY_NOT_REALIZED_SAVINGS",
        "UNCHANGED_FIXED_CHARGES_NOT_ASSUMED_AVOIDABLE",
    )
    source_provenance: tuple[str, ...] = Field(min_length=1)

    @field_validator(
        "production_basis_quantity",
        "energy_kwh_override",
        "energy_rate_override",
        "material_cost_override",
        "explicit_fixed_charge_override",
        "explicit_demand_charge_override",
        mode="before",
    )
    @classmethod
    def _val_opt_nonneg(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=False)

    @field_validator("incremental_operating_cost", mode="before")
    @classmethod
    def _val_inc(cls, v: object) -> Decimal:
        return parse_financial_decimal(v, allow_negative=True)

    @field_validator("energy_reduction_fraction", mode="before")
    @classmethod
    def _val_red(cls, v: object) -> Decimal | None:
        if v is None:
            return None
        return parse_financial_decimal(v, allow_negative=True)

    @field_validator("currency")
    @classmethod
    def _val_curr(cls, v: str) -> str:
        return validate_currency_code(v)

    @model_validator(mode="after")
    def _validate_assumptions(self) -> Self:
        if self.period_start.utcoffset() is None or self.period_end.utcoffset() is None:
            raise ValueError("TIMESTAMP_MUST_BE_TIMEZONE_AWARE:period")
        if self.period_start > self.period_end:
            raise ValueError("INVALID_PERIOD_RANGE")
        if self.energy_kwh_override is not None and self.energy_reduction_fraction is not None:
            raise ValueError("AMBIGUOUS_BOTH_KWH_OVERRIDE_AND_REDUCTION_FRACTION")
        if (
            self.explicit_fixed_charge_override is not None
            and not self.fixed_charge_change_approval_ref
        ):
            raise ValueError("FIXED_CHARGE_OVERRIDE_REQUIRES_EXPLICIT_APPROVAL_REF")
        if (
            self.explicit_demand_charge_override is not None
            and not self.demand_charge_change_approval_ref
        ):
            raise ValueError("DEMAND_CHARGE_OVERRIDE_REQUIRES_EXPLICIT_APPROVAL_REF")
        return self


class ScenarioComparisonResult(BaseModel):
    """Counterfactual cost comparison result preserving signed potential savings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    baseline_id: str
    scenario_id: str
    availability: ResultAvailability
    value_origin: ValueOrigin = ValueOrigin.SCENARIO
    scientific_qualification: ScientificQualification = ScientificQualification.SYNTHETIC_REFERENCE
    financial_authority: FinancialAuthorityStatus = FinancialAuthorityStatus.SCENARIO_ONLY
    baseline_energy_charge: CurrencyAmount
    scenario_energy_charge: CurrencyAmount
    comparable_baseline_cost: CurrencyAmount
    comparable_scenario_cost: CurrencyAmount
    potential_savings: CurrencyAmount
    rounding_adjustment: CurrencyAmount | None = None
    physical_energy_effect: CurrencyAmount
    tariff_rate_effect: CurrencyAmount
    scenario_kwh: Decimal
    uncertainty_not_quantified: bool = True
    limitations: tuple[str, ...]
    content_sha256: SHA256Digest | None = None


def _scenario_digest(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
    return calculate_bytes_sha256(raw)


def evaluate_counterfactual_scenario(
    *,
    baseline: CostScenarioBaseline,
    scenario: ScenarioAssumptionInput,
) -> ScenarioComparisonResult:
    """Evaluate counterfactual cost delta cleanly without modifying measured baselines."""

    b = ensure_valid_model(baseline, CostScenarioBaseline)
    s = ensure_valid_model(scenario, ScenarioAssumptionInput)

    if b.factory_id != s.factory_id or b.sector != s.sector or b.process != s.process:
        raise ValueError("SCENARIO_SCOPE_MISMATCH_AGAINST_BASELINE")
    if b.baseline_id != s.baseline_id:
        raise ValueError("SCENARIO_BASELINE_ID_MISMATCH")
    if b.currency != s.currency:
        raise ValueError(f"MIXED_CURRENCY_SCENARIO_FORBIDDEN:{b.currency}:{s.currency}")
    if b.period_start != s.period_start or b.period_end != s.period_end:
        raise ValueError("SCENARIO_PERIOD_MUST_MATCH_BASELINE")
    if (
        s.production_basis_quantity is not None
        and exact_decimal_compare(s.production_basis_quantity, b.production_basis_quantity) != 0
    ):
        raise ValueError("INCOMPARABLE_PRODUCTION_BASIS_VOLUME_WITHOUT_NORMALIZATION")

    curr = b.currency
    with isolated_financial_context():
        tax_mult = Decimal(1) + b.tax_rate_fraction
        b_energy_pre = b.energy_kwh * b.energy_rate_per_kwh
        b_energy_incl_tax_raw = b_energy_pre * tax_mult
        b_total_raw = (
            b_energy_pre
            + b.demand_charge_amount
            + b.fixed_charge_amount
            + b.material_cost_amount
            + b.other_cost_amount
        ) * tax_mult

        if s.energy_kwh_override is not None:
            s_kwh = s.energy_kwh_override
        elif s.energy_reduction_fraction is not None:
            s_kwh = b.energy_kwh * (Decimal(1) - s.energy_reduction_fraction)
            if s_kwh < Decimal(0):
                raise ValueError("SCENARIO_ENERGY_REDUCTION_EXCEEDS_100_PCT")
        else:
            s_kwh = b.energy_kwh

        s_rate = (
            s.energy_rate_override if s.energy_rate_override is not None else b.energy_rate_per_kwh
        )
        s_fixed = (
            s.explicit_fixed_charge_override
            if s.explicit_fixed_charge_override is not None
            else b.fixed_charge_amount
        )
        s_demand = (
            s.explicit_demand_charge_override
            if s.explicit_demand_charge_override is not None
            else b.demand_charge_amount
        )
        s_mat = (
            s.material_cost_override
            if s.material_cost_override is not None
            else b.material_cost_amount
        )
        s_energy_pre = s_kwh * s_rate
        s_energy_incl_tax_raw = s_energy_pre * tax_mult
        s_total_raw = (
            s_energy_pre
            + s_demand
            + s_fixed
            + s_mat
            + b.other_cost_amount
            + s.incremental_operating_cost
        ) * tax_mult

        # Decompose physical energy saving vs tariff rate delta sequentially (no double count).
        qty_effect_raw = (b.energy_kwh - s_kwh) * b.energy_rate_per_kwh * tax_mult
        rate_effect_raw = s_kwh * (b.energy_rate_per_kwh - s_rate) * tax_mult
        pot_savings_raw = b_total_raw - s_total_raw

        b_energy_q = quantize_currency_amount(b_energy_incl_tax_raw, curr)
        s_energy_q = quantize_currency_amount(s_energy_incl_tax_raw, curr)
        b_cost_q = quantize_currency_amount(b_total_raw, curr)
        s_cost_q = quantize_currency_amount(s_total_raw, curr)
        pot_sav_q = quantize_currency_amount(pot_savings_raw, curr)
        rounding_adj_q = quantize_currency_amount((b_cost_q - s_cost_q) - pot_sav_q, curr)
        qty_eff_q = quantize_currency_amount(qty_effect_raw, curr)
        rate_eff_q = quantize_currency_amount(rate_effect_raw, curr)

    # Mandatory counterfactual guardrail limitations cannot be stripped by caller input.
    merged_limits: list[str] = list(MANDATORY_SCENARIO_LIMITATIONS)
    for item in s.limitations:
        cleaned = item.strip()
        if cleaned and cleaned not in merged_limits:
            merged_limits.append(cleaned)
    final_limits = tuple(merged_limits)

    digest = _scenario_digest(
        {
            "baseline_id": b.baseline_id,
            "scenario_id": s.scenario_id,
            "factory_id": str(b.factory_id),
            "sector": b.sector.value,
            "process": b.process,
            "currency": curr,
            "period_start": b.period_start.isoformat(),
            "period_end": b.period_end.isoformat(),
            "production_basis_quantity": canonical_decimal_str(b.production_basis_quantity),
            "production_basis_unit": b.production_basis_unit,
            "baseline_energy_charge": canonical_decimal_str(b_energy_q),
            "scenario_energy_charge": canonical_decimal_str(s_energy_q),
            "comparable_baseline_cost": canonical_decimal_str(b_cost_q),
            "comparable_scenario_cost": canonical_decimal_str(s_cost_q),
            "potential_savings": canonical_decimal_str(pot_sav_q),
            "rounding_adjustment": canonical_decimal_str(rounding_adj_q),
            "physical_energy_effect": canonical_decimal_str(qty_eff_q),
            "tariff_rate_effect": canonical_decimal_str(rate_eff_q),
            "scenario_kwh": canonical_decimal_str(s_kwh),
            "assumptions_description": s.assumptions_description,
            "limitations": list(final_limits),
            "source_provenance": list(b.source_provenance) + list(s.source_provenance),
            "calculation_policy": "counterfactual_scenario_v1",
        }
    )

    return ScenarioComparisonResult(
        baseline_id=b.baseline_id,
        scenario_id=s.scenario_id,
        availability=ResultAvailability.AVAILABLE,
        baseline_energy_charge=CurrencyAmount(amount=b_energy_q, currency=curr),
        scenario_energy_charge=CurrencyAmount(amount=s_energy_q, currency=curr),
        comparable_baseline_cost=CurrencyAmount(amount=b_cost_q, currency=curr),
        comparable_scenario_cost=CurrencyAmount(amount=s_cost_q, currency=curr),
        potential_savings=CurrencyAmount(amount=pot_sav_q, currency=curr),
        rounding_adjustment=CurrencyAmount(amount=rounding_adj_q, currency=curr),
        physical_energy_effect=CurrencyAmount(amount=qty_eff_q, currency=curr),
        tariff_rate_effect=CurrencyAmount(amount=rate_eff_q, currency=curr),
        scenario_kwh=s_kwh,
        limitations=final_limits,
        content_sha256=digest,
    )


class SensitivityPoint(BaseModel):
    """Single point on a parameter sensitivity sweep."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    parameter_name: str
    parameter_value: Decimal
    scenario_cost: CurrencyAmount
    potential_savings: CurrencyAmount


def run_single_parameter_sensitivity(
    *,
    baseline: CostScenarioBaseline,
    parameter_name: str,
    values: tuple[Decimal, ...] | list[Decimal],
    scenario_prefix: str = "SENS",
) -> tuple[SensitivityPoint, ...]:
    """Run one-at-a-time sweep over energy_kwh, energy_rate_per_kwh, or reduction fraction."""

    supported = {"energy_kwh", "energy_rate_per_kwh", "energy_reduction_fraction"}
    if parameter_name not in supported:
        raise ValueError(f"UNSUPPORTED_SENSITIVITY_PARAMETER:{parameter_name}")
    valid_base = ensure_valid_model(baseline, CostScenarioBaseline)
    points: list[SensitivityPoint] = []
    for idx, raw_v in enumerate(values):
        val = parse_financial_decimal(raw_v, allow_negative=True)
        kwargs: dict[str, object] = {}
        if parameter_name == "energy_kwh":
            kwargs["energy_kwh_override"] = val
        elif parameter_name == "energy_rate_per_kwh":
            kwargs["energy_rate_override"] = val
        else:
            kwargs["energy_reduction_fraction"] = val

        spec = ScenarioAssumptionInput(
            scenario_id=f"{scenario_prefix}-{idx}",
            baseline_id=valid_base.baseline_id,
            factory_id=valid_base.factory_id,
            sector=valid_base.sector,
            process=valid_base.process,
            currency=valid_base.currency,
            period_start=valid_base.period_start,
            period_end=valid_base.period_end,
            assumptions_description=f"Sensitivity point {parameter_name}={val}",
            source_provenance=("sensitivity_sweep",),
            **kwargs,  # type: ignore[arg-type]
        )
        comp = evaluate_counterfactual_scenario(baseline=valid_base, scenario=spec)
        points.append(
            SensitivityPoint(
                parameter_name=parameter_name,
                parameter_value=val,
                scenario_cost=comp.comparable_scenario_cost,
                potential_savings=comp.potential_savings,
            )
        )
    return tuple(points)
